"""Combat Cam (v1.2.5, v1.3.0): smooth 60-120 Hz spectator camera + dynamic cinematic direction for duels.

Why the v1.1.3-1.2.4 orbit stuttered: its single asyncio loop slept `asyncio.sleep(0.02)` on the backend event loop
(Windows timer granularity ~15.6 ms -> ~32 Hz with uneven steps, shared with every bot task), and every 1.5 s, inside
that same loop, walked the whole UI window tree + the zone entity list to find the duel centre (hundreds of ms of
stall), then snapped the camera to the new centre with no smoothing. The game draws the free camera at its own frame
rate, so a pose written at an irregular ~30 Hz is seen as judder.

Now the work is split in two halves that never mix:

* State Poller (asyncio, ~10 Hz, `DuelReader.read`): duel phase, round, circle centre, every participant's team / HP /
  max HP / pips, the player's position, and every few seconds the participants' positions. Read only.
* Camera Motion Loop (its own thread, 60 / 90 / 120 Hz, `CameraMotionLoop`): no memory READ at all. It turns the
  latest state into a pose (`CameraRig` = `CinematicCombatDirector` + critically damped springs + exponential angle
  smoothing + `CameraShake` + safety clamps) and writes it with two WriteProcessMemory calls (`RawCameraSink`:
  position + pitch/roll/yaw in one 24-byte block, then the view matrix). Timed with time.perf_counter(), dt clamped to
  MAX_DT. ctypes releases the GIL during the writes, so a busy backend loop no longer stalls the camera.

The native camera is held by the freecam path that already existed: `is_freecam` = 1, the selected camera controller
swapped to the free one, and the movement-update call NOP-patched. The game then does not move the free camera by
itself (only the user's own freecam keys / mouse would), so our writes are not fought frame by frame.

The radar circle is published from the motion loop at most RADAR_HZ times per second (`RateLimiter`), so the PyQt6
main thread never sees the 60-120 Hz rate.

v1.3.0, the micro-stutter still seen at 90-120 Hz had four causes, all fixed here:
1. beat between two clocks: the pose was written at the Smoothness rate (60-120 Hz) while the game draws at its own
   frame rate, so successive game frames saw 1, 2, 1, 2... updates. The loop now writes at `loop_rate` (an integer
   multiple of the setting, >= 240 Hz): every drawn frame gets a pose at most ~4 ms old.
2. hard safety projections: a duelist's model or the floor was enforced by moving the spring state in one frame (a
   speed kink at every contact; two duelists side by side even flipped it to the other side, ~200 units). Duelists
   now only lift the camera along a C1 dome (`model_floor`), limits are C1 soft knees (`soft_min`) on the written
   pose, the spring state is only held at the inner edge of the knee.
3. geometry steps: every 3-s position scan and every flip of the duel centre between the circle and the duelists'
   mean moved the springs' targets in one frame. `GeometryFilter` glides them; shot changes blend their targets with a
   smootherstep from where the old ones were (`arc_blend` around the arena for long moves, never over the aim point).
4. timing / tearing: the wait ends with a pure perf_counter spin (`precise_wait`, no sleep(0)), the thread runs above
   normal priority with a 1 ms GIL switch interval, and the two WriteProcessMemory calls are issued back to back
   (both payloads built first). dt is the real elapsed time, clamped.
Cast detection for every duelist (0-pip spells included) is in src.combat_cast.

Everything above the sinks is pure and unit-tested (tests/test_v125_features.py, tests/test_v130_combat_cam.py)."""
from __future__ import annotations

import asyncio
import math
import random
import struct
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, NamedTuple, Optional

from loguru import logger

# ---------------------------------------------------------------------------------------------------- settings
PRESETS = ("orbit", "cinematic", "extreme")      # Fluid orbit | Cinematic direction | Extreme action
DEFAULT_PRESET = "cinematic"
DEFAULT_SHAKE = 0.6                              # 0..1 (0 = never shakes)
HZ_CHOICES = (60, 90, 120)
DEFAULT_HZ = 90
RADAR_HZ = 20                                    # radar / Mini-Map circle updates per second, at most
MAX_DT = 0.1                                     # s: a late frame never jumps more than this
POLL_S = 0.1                                     # State Poller period (~10 Hz)
POSITIONS_EVERY = 3.0                            # s between two participant position scans (they stand still)
DUEL_ADDR_EVERY = 2.0                            # s between two duel object re-resolutions
SINK_REFRESH = 2.0                               # s between two camera address re-resolutions
SINK_STALE_FAILS = 3                             # consecutive failed writes -> addresses re-resolved
MAX_FAILS = 90                                   # consecutive failed writes -> the camera is released

# ---------------------------------------------------------------------------------------------------- safety
MIN_CLEARANCE = 60.0                             # camera never lower than this above the arena floor
MODEL_CLEARANCE = 110.0                          # horizontal distance kept from a duelist (below MODEL_HEIGHT)
MODEL_HEIGHT = 260.0
SAFE_MAX_RADIUS = 4500.0                         # camera never farther than this from the duel centre
MIN_AIM_DIST = 40.0                              # camera never right above / on its aim point (degenerate look-at)
PITCH_LIMIT = (math.radians(-75.0), math.radians(85.0))
ORIENT_STIFFNESS = 18.0                          # 1/s: yaw / pitch follow the look-at (removes residual jitter)

EXEC_PHASES = ("pre_execution", "execution", "resolution")
PLAN_PHASES = ("starting", "pre_planning", "planning")
END_PHASES = ("victory", "ended")
FINALE_TIME = 2.6                                # s of ascending spiral at the end of a duel

PRESET_TUNING: dict[str, dict] = {
    # events: react to casts / hits; shake: multiplier of the user's intensity; omegas: spring speeds (1/s)
    # v1.3.0 "orbit": `events` False = no coverage repertoire / shake, but with `follow_casts` (default ON) every cast is
    # still followed with soft, slower shots (caster -> target), then the camera glides back into the orbit.
    "orbit": {"events": False, "shake": 0.0, "plan_speed": 1.0, "wide_speed": 1.0, "breathe_r": 0.06,
              "breathe_h": 0.12, "pos": 2.2, "aim": 2.8, "cast_time": 1.6, "anim_time": 2.8, "hang": 0.8,
              "cast_dist": (480.0, 340.0), "cast_h": 95.0, "cast_aim": 110.0, "anim_scale": 0.8,
              "impact_dist": 420.0, "whip": 0.7, "omega_mult": 0.85},
    "cinematic": {"events": True, "shake": 1.0, "plan_speed": 0.5, "wide_speed": 0.8, "breathe_r": 0.07,
                  "breathe_h": 0.14, "pos": 2.4, "aim": 3.0, "cast_time": 1.4, "anim_time": 3.2, "hang": 0.9,
                  "cast_dist": (430.0, 270.0), "cast_h": 75.0, "cast_aim": 120.0, "anim_scale": 1.0,
                  "impact_dist": 360.0, "whip": 1.0, "omega_mult": 1.0},
    "extreme": {"events": True, "shake": 1.5, "plan_speed": 0.7, "wide_speed": 1.1, "breathe_r": 0.10,
                "breathe_h": 0.20, "pos": 3.0, "aim": 3.8, "cast_time": 1.1, "anim_time": 2.6, "hang": 1.1,
                "cast_dist": (360.0, 200.0), "cast_h": 45.0, "cast_aim": 150.0, "anim_scale": 1.35,
                "impact_dist": 300.0, "whip": 1.5, "omega_mult": 1.35},
}


DEFAULT_FOLLOW_CASTS = True                      # v1.3.0: Fluid orbit follows every cast (caster -> target), then orbits
CASTER_HOLD = 1.0                                # s on the caster before an early impact is shown (land seen at once)
BEAT_MIN = 3.0                                   # s: caster + impact of one spell stay framed at least this long


def sanitize_cam_cfg(d) -> dict:
    """{preset, shake, hz, follow_casts} from settings / GUI: unknown keys dropped, values clamped (hz -> nearest
    choice)."""
    out: dict = {}
    if not isinstance(d, dict):
        return out
    p = d.get("preset")
    if isinstance(p, str) and p in PRESETS:
        out["preset"] = p
    fc = d.get("follow_casts")
    if isinstance(fc, bool):
        out["follow_casts"] = fc
    if "shake" in d and not isinstance(d["shake"], bool):
        try:
            v = float(d["shake"])
            if math.isfinite(v):
                out["shake"] = round(min(1.0, max(0.0, v)), 2)
        except (TypeError, ValueError):
            pass
    if "hz" in d and not isinstance(d["hz"], bool):
        try:
            v = float(d["hz"])
            if math.isfinite(v):
                out["hz"] = min(HZ_CHOICES, key=lambda h: abs(h - v))
        except (TypeError, ValueError):
            pass
    return out


def config_from_settings(get) -> dict:
    """`get(key)` -> stored value or None. Missing / bad values take the defaults."""
    cfg = {"preset": DEFAULT_PRESET, "shake": DEFAULT_SHAKE, "hz": DEFAULT_HZ, "follow_casts": DEFAULT_FOLLOW_CASTS}
    cfg.update(sanitize_cam_cfg({"preset": get("combat_cam_preset"), "shake": get("combat_cam_shake"),
                                 "hz": get("combat_cam_hz"), "follow_casts": get("combat_cam_follow_casts")}))
    return cfg


# ---------------------------------------------------------------------------------------------------- smoothing
def wrap_pi(a: float) -> float:
    """Angle in [-pi, pi)."""
    return (a + math.pi) % math.tau - math.pi


def angle_diff(a: float, b: float) -> float:
    """Shortest signed turn from a to b (radians): -179 deg -> +179 deg is -2 deg, never +358 deg."""
    return wrap_pi(b - a)


def smooth_factor(stiffness: float, dt: float) -> float:
    """Frame-rate independent blend 1 - exp(-stiffness * dt) (dt clamped to [0, MAX_DT])."""
    dt = min(MAX_DT, max(0.0, dt))
    if stiffness <= 0 or dt <= 0:
        return 0.0
    return 1.0 - math.exp(-stiffness * dt)


def damp(cur: float, target: float, stiffness: float, dt: float) -> float:
    return cur + (target - cur) * smooth_factor(stiffness, dt)


def damp_angle(cur: float, target: float, stiffness: float, dt: float) -> float:
    """Exponential smoothing along the shortest arc. The result stays continuous (it is NOT wrapped), so a yaw crossing
    +-180 deg keeps moving the same way instead of spinning back through 0."""
    return cur + angle_diff(cur, target) * smooth_factor(stiffness, dt)


class Spring3:
    """Critically damped spring on a 3D point (exact solution: stepping 120 x 1/120 s or 60 x 1/60 s ends in the same
    place, no overshoot, velocity continuous when the target jumps)."""

    __slots__ = ("pos", "vel")

    def __init__(self, pos):
        self.pos = [float(v) for v in pos]
        self.vel = [0.0, 0.0, 0.0]

    def step(self, target, omega: float, dt: float):
        dt = min(MAX_DT, max(0.0, dt))
        if dt <= 0 or omega <= 0:
            return self.pos
        e = math.exp(-omega * dt)
        for i in range(3):
            x = self.pos[i] - target[i]
            tmp = (self.vel[i] + omega * x) * dt
            self.vel[i] = (self.vel[i] - omega * tmp) * e
            self.pos[i] = target[i] + (x + tmp) * e
        return self.pos

    def snap(self, pos):
        self.pos = [float(v) for v in pos]
        self.vel = [0.0, 0.0, 0.0]


def look_at(cam, aim) -> tuple[float, float]:
    """(yaw, pitch) of a camera at `cam` looking at `aim`: same convention as teleport_math.calculate_yaw / _pitch
    (positive pitch = looking down)."""
    dx, dy, dz = aim[0] - cam[0], aim[1] - cam[1], aim[2] - cam[2]
    yaw = math.atan2(-dx, -dy)
    pitch = -math.atan2(dz, math.hypot(dx, dy))
    return yaw, min(PITCH_LIMIT[1], max(PITCH_LIMIT[0], pitch))


def ease(u: float) -> float:
    u = min(1.0, max(0.0, u))
    return u * u * (3.0 - 2.0 * u)


def _norm2(x: float, y: float, fallback=(0.0, 1.0)) -> tuple[float, float]:
    d = math.hypot(x, y)
    return (x / d, y / d) if d > 1e-6 else fallback


def _rot2(v, a: float) -> tuple[float, float]:
    c, s = math.cos(a), math.sin(a)
    return (v[0] * c - v[1] * s, v[0] * s + v[1] * c)


# ---------------------------------------------------------------------------------------------------- shake
class CameraShake:
    """Procedural shake: short high-frequency offsets with exponential decay, sized by the damage % of an impact.
    Hits under DEADZONE of max HP are imperceptible (0); FULL and above give the full amplitude. Intensity 0 = off."""
    DEADZONE = 0.03
    FULL = 0.40
    TAU = 0.35                     # s: amplitude e-folding time
    MAX_POS = 22.0                 # world units at amplitude 1
    MAX_ANG = math.radians(1.8)
    FREQS = (17.0, 23.3, 13.1)     # Hz, incommensurate -> no visible pattern

    def __init__(self):
        self.amp = 0.0
        self.t0 = 0.0
        self.phase = 0.0

    @classmethod
    def amplitude_for(cls, pct: float, intensity: float) -> float:
        try:
            pct, intensity = float(pct), float(intensity)
        except (TypeError, ValueError):
            return 0.0
        if not (math.isfinite(pct) and math.isfinite(intensity)) or intensity <= 0 or pct <= cls.DEADZONE:
            return 0.0
        x = min(1.0, (pct - cls.DEADZONE) / (cls.FULL - cls.DEADZONE))
        return min(2.0, intensity) * x ** 1.3

    def level(self, now: float) -> float:
        if self.amp <= 0:
            return 0.0
        lv = self.amp * math.exp(-max(0.0, now - self.t0) / self.TAU)
        if lv < 1e-3:
            self.amp = 0.0
            return 0.0
        return lv

    def trigger(self, pct: float, intensity: float, now: float) -> float:
        a = self.amplitude_for(pct, intensity)
        if a > self.level(now):
            self.amp, self.t0 = a, now
            self.phase = (self.phase + 1.7) % math.tau
        return a

    def stop(self):
        self.amp = 0.0

    def sample(self, now: float) -> tuple[float, float, float, float, float]:
        """(dx, dy, dz, dyaw, dpitch) to add to the pose now."""
        lv = self.level(now)
        if lv <= 0:
            return (0.0, 0.0, 0.0, 0.0, 0.0)
        t = now - self.t0
        f1, f2, f3 = self.FREQS
        p = self.phase
        n1 = math.sin(math.tau * f1 * t + p)
        n2 = math.sin(math.tau * f2 * t + 2.1 * p + 0.7)
        n3 = math.sin(math.tau * f3 * t + 0.5 * p + 1.9)
        return (lv * self.MAX_POS * n1, lv * self.MAX_POS * n2, lv * self.MAX_POS * 0.6 * n3,
                lv * self.MAX_ANG * n2, lv * self.MAX_ANG * 0.7 * n1)


# ---------------------------------------------------------------------------------------------------- safety
SOFT_CLEARANCE = 45.0                            # width of the C1 soft margin of the clamps used on the written pose


def soft_min(v: float, lo: float, k: float = 0.0) -> float:
    """max(v, lo) with a C1-continuous knee of half-width k: identical to v above lo + k, exactly lo below lo - k, a
    quadratic in between (value AND slope continuous). Never below lo, so a soft clamp is as safe as the hard one, but a
    camera sliding into the limit decelerates instead of being stopped in one frame (v1.3.0 micro-stutter)."""
    if k <= 0:
        return max(v, lo)
    if v >= lo + k:
        return v
    if v <= lo - k:
        return lo
    return lo + (v - (lo - k)) ** 2 / (4.0 * k)


def soft_max(v: float, hi: float, k: float = 0.0) -> float:
    return -soft_min(-v, -hi, k)


DOME_W = 220.0                                   # width of the slope around a duelist's no-fly cylinder


def model_floor(x: float, y: float, obstacles=()) -> float:
    """Lowest camera height allowed at (x, y) by the duelists (v1.3.0): their model top (oz + MODEL_HEIGHT) within
    MODEL_CLEARANCE, then a C1 slope (smoothstep) down to nothing over DOME_W. The camera passes OVER a duelist it
    would cross; v1.2.5 pushed it sideways, which jumps to the other side when two duelists' discs overlap."""
    zmin = -math.inf
    for o in obstacles or ():
        if o is None:
            continue
        d = math.hypot(x - o[0], y - o[1])
        if d >= MODEL_CLEARANCE + DOME_W:
            continue
        f = 1.0 if d <= MODEL_CLEARANCE else 1.0 - ease((d - MODEL_CLEARANCE) / DOME_W)
        zmin = max(zmin, o[2] + MODEL_HEIGHT * f)
    return zmin


def clamp_safe(pos, aim, center, floor_z: float, obstacles=(), soft: float = 0.0,
               margin: float = 0.0) -> tuple[float, float, float]:
    """Keep the camera inside SAFE_MAX_RADIUS of the duel centre, above the arena floor, above any duelist it is within
    MODEL_CLEARANCE of (and on a smooth slope around it), never right on top of its aim point. Only z is changed for
    the floor / duelists, x / y only for the radius, so the result is continuous in `pos`. `soft` > 0: the limits are
    soft_min knees (C1); `margin` > 0 loosens floor / radius by that much (the rig's inner bound on the spring)."""
    x, y, z = (float(v) for v in pos)
    if center is not None:
        dx, dy = x - center[0], y - center[1]
        d = math.hypot(dx, dy)
        nd = soft_max(d, SAFE_MAX_RADIUS + margin, soft)
        if nd != d and d > 1e-9:
            x, y = center[0] + dx / d * nd, center[1] + dy / d * nd
    lo = max(floor_z + MIN_CLEARANCE - margin, model_floor(x, y, obstacles))
    if aim is not None:                                 # never on top of the aim point: a small dome above it
        d = math.hypot(x - aim[0], y - aim[1])
        if d < 2.0 * MIN_AIM_DIST:
            lo = max(lo, aim[2] + MIN_AIM_DIST * (1.0 - ease((d - MIN_AIM_DIST) / MIN_AIM_DIST)))
    z = soft_min(z, lo, soft)
    return x, y, z


class RateLimiter:
    """At most `hz` True answers per second (radar / Mini-Map throttling)."""

    def __init__(self, hz: float):
        self.period = 1.0 / max(0.1, float(hz))
        self.next = -math.inf

    def ready(self, now: float) -> bool:
        if now >= self.next:
            self.next = now + self.period
            return True
        return False


# ---------------------------------------------------------------------------------------------------- duel state
@dataclass
class Fighter:
    key: str                                    # owner id (stable in the duel)
    team: int = -1
    hp: Optional[int] = None
    max_hp: Optional[int] = None
    pips: Optional[int] = None                  # normal + power + shadow (a drop = a card being cast)
    me: bool = False                            # the freecam client's own wizard
    pos: Optional[tuple] = None                 # (x, y, z) when known
    effects: Optional[dict] = None              # v1.3.0: hanging effects + auras {address: good | bad | both}
    stunned: bool = False                       # v1.3.0: cannot act this round
    seat: Optional[int] = None                  # v1.3.0: subcircle (execution order inside the team)


@dataclass
class DuelState:
    phase: str = ""                             # DuelPhase name: planning, execution, victory, ended, ...
    round: int = 0
    center: Optional[tuple] = None              # duel circle position (Duel +148), None when not believable
    fighters: list = field(default_factory=list)
    ts: float = 0.0
    first_team: Optional[int] = None            # v1.3.0: Duel +184 (team that acts first this round)
    global_sig: Optional[int] = None            # v1.3.0: combat resolver's global effect (bubble) address


def _sane(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and abs(v) < 1e6


def _sane3(p) -> bool:
    return p is not None and len(p) == 3 and all(_sane(v) for v in p)


def detect_events(prev: dict, fighters, phase: str) -> list[dict]:
    """Events between two polls, from real values only:
    * cast: a participant's pips dropped during the execution phases (pips are spent when the card plays);
    * hit / heal: a participant's HP dropped / rose (a poll where its max HP changed is skipped), with pct of max HP.
    `prev` = {key: (hp, max_hp, pips)} of the previous poll."""
    out: list[dict] = []
    for f in fighters or []:
        p = prev.get(f.key)
        if p is None:
            continue
        php, pmax, ppips = p
        if phase in EXEC_PHASES and isinstance(f.pips, int) and isinstance(ppips, int) and f.pips < ppips:
            out.append({"kind": "cast", "key": f.key, "spent": ppips - f.pips, "me": f.me})
        if isinstance(f.hp, int) and isinstance(php, int) and isinstance(f.max_hp, int) and f.max_hp > 0 \
                and pmax == f.max_hp:
            d = php - f.hp
            if d > 0:
                out.append({"kind": "hit", "key": f.key, "pct": min(1.0, d / f.max_hp), "me": f.me})
            elif d < 0:
                out.append({"kind": "heal", "key": f.key, "pct": min(1.0, -d / f.max_hp), "me": f.me})
    return out


def fallback_positions(center, fighters) -> dict:
    """{key: (x, y, z)}: known positions as they are; the others placed on the circle, allies on the side of the known
    ally (the player), enemies opposite, spread 26 deg apart. Used until the slow position scan answers."""
    out = {f.key: tuple(f.pos) for f in fighters if _sane3(f.pos)}
    if center is None:
        return out
    cx, cy, cz = center
    me = next((f for f in fighters if f.me), None)
    ref = out.get(me.key) if me is not None else None
    if ref is None and out:
        ref = next(iter(out.values()))
    if ref is not None:
        u = _norm2(ref[0] - cx, ref[1] - cy)
        rad = max(150.0, math.hypot(ref[0] - cx, ref[1] - cy))
    else:
        u, rad = (0.0, -1.0), 250.0
    my_team = me.team if me is not None else None
    per_side: dict = {True: 1 if me is not None and me.key in out else 0, False: 0}   # slot 0 of our side = us
    for f in fighters:
        if f.key in out:
            continue
        ally = my_team is not None and f.team == my_team
        side = u if ally else (-u[0], -u[1])
        i = per_side.get(ally, 0)
        per_side[ally] = i + 1
        k = (i + 1) // 2 * (1 if i % 2 else -1)              # 0, +1, -1, +2, -2 ...
        d = _rot2(side, math.radians(26.0) * k)
        out[f.key] = (cx + d[0] * rad, cy + d[1] * rad, cz)
    return out


# ---------------------------------------------------------------------------------------------------- director
class Pose(NamedTuple):
    x: float
    y: float
    z: float
    yaw: float
    pitch: float
    roll: float = 0.0


@dataclass
class Geometry:
    center: tuple
    floor: float
    positions: dict
    radius: float
    height: float
    lift: float


def smootherstep(u: float) -> float:
    """C2-continuous easing (zero velocity AND acceleration at both ends): shot-to-shot blends start and stop softly."""
    u = min(1.0, max(0.0, u))
    return u * u * u * (u * (u * 6.0 - 15.0) + 10.0)


def _lerp3(a, b, s: float) -> tuple:
    return (a[0] + (b[0] - a[0]) * s, a[1] + (b[1] - a[1]) * s, a[2] + (b[2] - a[2]) * s)


def _centroid(pts) -> tuple:
    n = max(1, len(pts))
    return (sum(p[0] for p in pts) / n, sum(p[1] for p in pts) / n, sum(p[2] for p in pts) / n)


def arc_blend(a, b, center, radius: float, s: float, span: float) -> tuple:
    """Camera point of a LONG shot-to-shot move (shot -> reverse shot, coverage -> far cast) at blend fraction s: it
    swings around the arena centre (polar interpolation along the shorter arc, pushed outwards and up in the middle)
    instead of a straight line through the duelists and over its own aim point (where the view direction spins)."""
    cx, cy = center[0], center[1]
    a0, a1 = math.atan2(a[0] - cx, a[1] - cy), math.atan2(b[0] - cx, b[1] - cy)
    ang = a0 + angle_diff(a0, a1) * s
    r0, r1 = math.hypot(a[0] - cx, a[1] - cy), math.hypot(b[0] - cx, b[1] - cy)
    bump = math.sin(math.pi * s)
    r = r0 + (r1 - r0) * s + 0.3 * radius * bump
    z = a[2] + (b[2] - a[2]) * s + 0.12 * span * bump
    return (cx + r * math.sin(ang), cy + r * math.cos(ang), z)


class CinematicCombatDirector:
    """State machine of the shots (v1.3.0). Fed `observe(DuelState)` by the poller (via the rig), ticked every frame.

    Every spell of every duelist (player, allies, NPCs, 0-pip spells included) is a beat of two shots, from the events of
    `src.combat_cast.CastTracker`:
        CAST       on the caster: over-the-shoulder towards the target, or a dynamic low three-quarter (alternating);
        ANIMATION  caster -> target move while the spell plays (crane | S / figure-8 | fly-by, never twice in a row);
        IMPACT     on the result: single target = soft whip (+ shake on damage, close-up on our wizard for a heavy hit);
                   AoE / global = wide lateral pan across every target; buff / heal / shield = beneficiary shot.
    A pip cast is known when it starts; a 0-pip spell only when it lands, so in the execution phase the camera goes to
    the duelist expected to act next (`CastTracker.predict_next`, execution order) and is corrected by what lands.
    Casts arriving while a shot plays are queued (never dropped, stale ones expire), a 2+ backlog plays faster.
    Planning / waiting: a repertoire of coverage shots that alternate (slow lateral dolly, low heroic shot behind the
    team, high diagonal wide shot, shot / reverse shot on the two teams, slow zoom on our wizard on a critical turn,
    breathing orbit), never the same twice in a row. Victory / end -> FINALE (ascending spiral) -> done.
    Every shot or coverage change bumps `revision`: the rig blends from the old targets with a smootherstep curve and
    the springs, so no change is ever a cut. Preset "orbit": breathing orbit, no shake, no coverage repertoire; v1.3.0,
    with `follow_casts` (default ON) every cast is still followed (soft caster -> target shots) and the camera glides
    back into the orbit after the impact; `follow_casts` OFF = the old pure orbit (no cuts at all).
    v1.3.0 timing: an impact seen less than CASTER_HOLD s after its caster's shot started (the game moved HP at the
    card reveal) waits until the caster had that long on screen, and the impact hangs until the whole beat lasted
    BEAT_MIN s, so caster -> target stays framed for the spell animation instead of a flash of the caster."""

    IDLE, PLANNING, WIDE, CAST, ANIMATION, IMPACT, FINALE = (
        "idle", "planning", "wide", "cast", "animation", "impact", "finale")
    VARIANTS = ("crane", "figure8", "flyby")
    SOFT_VARIANTS = ("crane", "flyby")                 # Fluid orbit following a cast: no S-curve
    COVERAGE = ("orbit", "dolly", "hero_low", "wide_diag", "reverse")
    CAST_STYLES = ("shoulder", "three_quarter")
    QUEUE_MAX = 6
    QUEUE_STALE = 12.0                                 # s: a queued caster older than this is skipped
    CRIT_HP = 0.35                                     # our wizard at or under this share of max HP = critical turn

    def __init__(self, preset: str = DEFAULT_PRESET, seed: Optional[int] = None,
                 follow_casts: bool = DEFAULT_FOLLOW_CASTS):
        from src.combat_cast import CastTracker
        self.preset = preset if preset in PRESETS else DEFAULT_PRESET
        self.follow_casts = bool(follow_casts)
        self.beat_t0 = 0.0                             # start of the current cast beat (caster shot)
        self.beat_caster: Optional[str] = None
        self.pending_land: Optional[dict] = None       # an early land held until the caster had CASTER_HOLD s
        self.beat_log: dict = {}                       # how the beats were found (pips / blades / order ...) per duel
        self.shot = self.IDLE
        self.since = 0.0
        self.subject: Optional[str] = None             # caster (cast / animation) or main target (impact)
        self.target: Optional[str] = None              # guessed target of the cast / animation
        self.kind = ""                                 # impact kind: hit | heal | buff | debuff | global
        self.pct = 0.0
        self.variant = ""
        self.side = 1.0
        self.turns = 0
        self.phase = ""
        self.round = 0
        self.fighters: dict[str, Fighter] = {}
        self.tracker = CastTracker()
        self.queue: list[tuple[str, float]] = []       # confirmed casters waiting for their beat (key, time)
        self.confirmed = False                         # current CAST seen (pips / land) vs expected (execution order)
        self.caster: Optional[str] = None              # caster of the current IMPACT
        self.targets: list[str] = []                   # every target of the current IMPACT
        self.mode = ""                                 # IMPACT framing: single | aoe | ally | self
        self.cast_style = self.CAST_STYLES[1]
        self.coverage = ""
        self.cover_since = 0.0
        self.cover_time = 6.0
        self._cover_next: Optional[str] = None
        self.crit_round = None
        self.revision = 0
        self.done = False
        self.history: list[str] = []                   # shot names entered (tests / logs)
        self.beats: list[tuple[str, str]] = []         # (caster, how) of every cast beat started (tests / logs)
        self._rng = random.Random(seed)
        self._enter_cam = None
        self.finale_angle = 0.0
        self._now = 0.0

    @property
    def tuning(self) -> dict:
        return PRESET_TUNING[self.preset]

    @property
    def events_on(self) -> bool:
        """Casts / hits drive the camera: cinematic + extreme always, Fluid orbit when `follow_casts` is on."""
        return bool(self.tuning["events"]) or (self.preset == "orbit" and self.follow_casts)

    def set_follow_casts(self, on: bool):
        on = bool(on)
        if on != self.follow_casts:
            self.follow_casts = on
            if not self.events_on and self.shot in (self.CAST, self.ANIMATION, self.IMPACT, self.WIDE):
                self.pending_land = None
                self._enter(self.PLANNING, self._now)

    def set_preset(self, name: str):
        if name in PRESETS and name != self.preset:
            self.preset = name
            if not self.events_on and self.shot in (self.CAST, self.ANIMATION, self.IMPACT, self.WIDE):
                self.pending_land = None
                self._enter(self.PLANNING, self._now)
            elif self.shot in (self.PLANNING, self.WIDE):
                self._pick_coverage(self._now)
                self.revision += 1

    def _enter(self, shot: str, now: float, cam=None):
        self._now = now
        if shot != self.shot:
            self.history.append(shot)
            if len(self.history) > 64:
                del self.history[:32]
        self.shot, self.since = shot, now
        self._enter_cam = cam
        self.revision += 1
        if shot in (self.PLANNING, self.WIDE):
            self._pick_coverage(now)

    def _orbit_shot(self) -> str:
        return self.WIDE if self.phase in EXEC_PHASES and self.events_on else self.PLANNING

    def _me(self) -> Optional[Fighter]:
        return next((f for f in self.fighters.values() if f.me), None)

    def _guess_target(self, caster: str) -> Optional[str]:
        c = self.fighters.get(caster)
        if c is None:
            return None
        alive = [f for f in self.fighters.values() if f.key != caster and (f.hp is None or f.hp > 0)]
        foes = [f for f in alive if f.team != c.team]
        if c.me or not any(f.me for f in foes):
            return foes[0].key if foes else (alive[0].key if alive else None)
        return next(f.key for f in foes if f.me)

    def _next_variant(self) -> str:
        pool = self.SOFT_VARIANTS if self.preset == "orbit" else self.VARIANTS
        options = [v for v in pool if v != self.variant] or list(pool)
        return self._rng.choice(options)

    def _pace(self) -> float:
        """Backlog: beats play faster while casters wait, so the camera never lags far behind the duel."""
        n = len(self.queue)
        return 1.0 if n == 0 else (0.7 if n < 3 else 0.5)

    # ---- coverage repertoire ----
    def _pick_coverage(self, now: float):
        if not self.tuning["events"]:                  # Fluid orbit (following casts or not): planning stays an orbit
            self.coverage = "orbit"
        elif self._cover_next:
            self.coverage, self._cover_next = self._cover_next, None
        else:
            me = self._me()
            crit = (me is not None and isinstance(me.hp, int) and isinstance(me.max_hp, int) and me.max_hp > 0
                    and 0 < me.hp <= self.CRIT_HP * me.max_hp)
            if crit and self.crit_round != self.round and self.shot == self.PLANNING:
                self.crit_round = self.round
                self.coverage = "crit_zoom"
            else:
                base = "reverse" if self.coverage.startswith("reverse") else self.coverage
                c = self._rng.choice([x for x in self.COVERAGE if x != base])
                if c == "reverse":
                    c, self._cover_next = "reverse_a", "reverse_b"
                self.coverage = c
        self.cover_since = now
        tt = 6.5 if self.shot == self.PLANNING else 5.0
        if self.preset == "extreme":
            tt *= 0.75
        if self.coverage.startswith("reverse"):
            tt *= 0.6
        elif self.coverage == "orbit":
            tt *= 1.4
        self.cover_time = tt

    # ---- beats ----
    def _start_cast(self, key: str, now: float, cam=None, confirmed: bool = True):
        if self.shot in (self.CAST, self.ANIMATION) and self.subject == key:
            self._confirm(key, confirmed)
            return
        self.turns += 1
        self.side = -self.side
        self.subject, self.target = key, self._guess_target(key)
        self.confirmed = confirmed
        self.beat_t0, self.beat_caster = now, key
        self.pending_land = None
        self.cast_style = self.CAST_STYLES[self.turns % 2]
        self.queue = [q for q in self.queue if q[0] != key]
        self.beats.append((key, "confirmed" if confirmed else "expected"))
        if len(self.beats) > 128:
            del self.beats[:64]
        self._enter(self.CAST, now, cam)

    def _confirm(self, key: str, confirmed: bool):
        """The expected caster really casts (pips): the running beat becomes a confirmed one."""
        if confirmed:
            self.confirmed = True
            if self.beats and self.beats[-1][0] == key:
                self.beats[-1] = (key, "confirmed")

    def _queue(self, key: str, now: float):
        if self.shot in (self.CAST, self.ANIMATION) and key == self.subject:
            return
        if any(k == key for k, _t in self.queue):
            return
        self.queue.append((key, now))
        del self.queue[:-self.QUEUE_MAX]

    def _on_cast(self, key: str, now: float, cam=None):
        if key not in self.fighters:
            return
        if self.shot in (self.CAST, self.ANIMATION) and self.subject == key:
            self._confirm(key, True)
            return
        if self.shot == self.IMPACT and now - self.since < self.tuning["hang"] * 0.5:
            self._queue(key, now)                                   # let the hit breathe first
            return
        if self.shot in (self.CAST, self.ANIMATION) and self.confirmed and now - self.since < 0.6:
            self._queue(key, now)                                   # never cut away from a caster at once
            return
        self._start_cast(key, now, cam, confirmed=True)

    def _on_land(self, e: dict, now: float, cam=None, replay: bool = False):
        effect = e.get("effect", "hit")
        targets = [k for k in (e.get("targets") or []) if k in self.fighters]
        if effect == "global" and not targets:
            targets = list(self.fighters)
        if not targets:
            return
        pcts = e.get("pcts") or {}
        harmful = effect in ("hit", "debuff")
        caster = e.get("caster")
        if not replay:
            src = "merge" if e.get("merge") else str(e.get("source") or "?")
            self.beat_log[src] = self.beat_log.get(src, 0) + 1
        if (not replay and self.shot == self.CAST and caster is not None and caster == self.subject
                and now - self.since < CASTER_HOLD):
            p = self.pending_land                               # v1.3.0: the caster gets its moment first
            if p is not None and p.get("caster") == caster:
                p["targets"] = list(dict.fromkeys(list(p.get("targets") or []) + targets))
                p["pcts"] = {**(p.get("pcts") or {}), **pcts}
                p["pct"] = max(float(p.get("pct") or 0.0), float(e.get("pct") or 0.0))
            else:
                self.pending_land = {**e, "targets": list(targets), "pcts": dict(pcts)}
            if self.target is None or self.target not in targets:
                self.target = max(targets, key=lambda k: pcts.get(k, 0.0)) if harmful else targets[0]
            return
        if e.get("merge") and self.shot == self.IMPACT and self.caster == caster:
            for k in targets:                                       # AoE still landing: widen, no whip back and forth
                if k not in self.targets:
                    self.targets.append(k)
            if len(self.targets) >= 2:
                self.mode = "aoe"
            self.pct = max(self.pct, float(e.get("pct") or 0.0))
            return
        self.caster = caster
        self.queue = [q for q in self.queue if q[0] != caster]
        self.targets = list(targets)
        if effect == "global" or len(targets) >= 2:
            self.mode = "aoe"
        elif harmful:
            self.mode = "single"
        else:
            self.mode = "self" if targets[0] == caster else "ally"
        self.subject = max(targets, key=lambda k: pcts.get(k, 0.0)) if harmful else targets[0]
        self.kind = effect
        self.pct = float(e.get("pct") or 0.0)
        self._enter(self.IMPACT, now, cam)

    def _next_beat(self, now: float, cam=None):
        self.queue = [q for q in self.queue if now - q[1] <= self.QUEUE_STALE and q[0] in self.fighters]
        if self.queue and self.phase in EXEC_PHASES:
            key, _t = self.queue.pop(0)
            self._start_cast(key, now, cam, confirmed=True)
            return
        if self.phase in EXEC_PHASES:
            nxt = self.tracker.predict_next()
            if nxt is not None:
                self._start_cast(nxt, now, cam, confirmed=False)
                return
        self._enter(self._orbit_shot(), now, cam)

    def _hang_time(self) -> float:
        h = self.tuning.get("hang", 0.9)
        h += 1.1 if self.mode == "aoe" else (0.6 if self.kind == "hit" else 0.3)
        if self.shot == self.IMPACT and self.caster is not None and self.caster == self.beat_caster:
            h = max(h, BEAT_MIN - max(0.0, self.since - self.beat_t0))     # the beat lasts the spell animation
        return h

    def observe(self, state: Optional[DuelState], now: float, cam=None) -> list[dict]:
        """New poll. Returns the events found (the rig sizes the shake from the 'hit' ones)."""
        if state is None:
            return []
        self._now = now
        events = self.tracker.observe(state, now)
        self.fighters = {f.key: f for f in (state.fighters or [])}
        was = self.phase
        self.phase = state.phase or ""
        self.round = state.round
        if self.phase in END_PHASES:
            if self.shot != self.FINALE:
                self.queue.clear()
                self.pending_land = None
                self._log_duel_summary()
                self._enter(self.FINALE, now, cam)
            return events
        if self.shot == self.FINALE:                   # a new duel right after the last one
            from src.combat_cast import CastTracker
            self.done = False
            self.tracker = CastTracker()
            self.tracker.observe(state, now)
            self.queue.clear()
            self.beat_log = {}
            self._enter(self.PLANNING, now, cam)
            return []
        if self.shot == self.IDLE:
            self._enter(self._orbit_shot(), now, cam)
        if not self.events_on:
            if self.shot != self.PLANNING:
                self._enter(self.PLANNING, now, cam)
            return events
        execute = self.phase in EXEC_PHASES
        casts = [e for e in events if e["kind"] == "cast"]
        lands = [e for e in events if e["kind"] == "land"]
        if execute and was not in EXEC_PHASES:
            self.queue.clear()
            if not casts and not lands:                # the round starts: on whoever acts first
                nxt = self.tracker.predict_next()
                if nxt is not None:
                    self._start_cast(nxt, now, cam, confirmed=False)
        for e in casts:
            self._on_cast(e["key"], now, cam)
        for e in lands:
            self._on_land(e, now, cam)
        if not execute:
            self.queue.clear()
            if self.shot in (self.CAST, self.ANIMATION, self.WIDE):
                self._enter(self.PLANNING, now, cam)
        elif self.shot == self.PLANNING:
            self._enter(self.WIDE, now, cam)
        return events

    def beat_summary(self) -> str:
        """`beats 9 (pips 3, expected 6) | lands: pips 3, order 4, blades 1, merge 2`: how this duel's spells were
        found. Only `order` / `expected` = the cast signals (pips, effects) never fired: framing came from turn order."""
        conf = sum(1 for _k, how in self.beats if how == "confirmed")
        exp = len(self.beats) - conf
        lands = ", ".join(f"{k} {v}" for k, v in sorted(self.beat_log.items(), key=lambda kv: -kv[1])) or "none"
        return f"beats {len(self.beats)} (pips {conf}, expected {exp}) | lands: {lands}"

    def _log_duel_summary(self):
        try:
            from loguru import logger
            msg = f"[combat-cam] duel over ({self.preset}{', follow casts' if self.events_on else ''}): " \
                  f"{self.beat_summary()}"
            if self.beats and not any(how == "confirmed" for _k, how in self.beats) and \
                    not any(k in self.beat_log for k in ("pips", "blades", "evidence", "self")):
                msg += " - no pip / effect signal fired: shots followed the turn order and HP changes only"
            logger.info(msg)
        except Exception:
            pass

    def update(self, now: float, cam=None):
        """Timers: cast -> animation -> next beat, impact hang -> next beat, coverage rotation, finale -> done."""
        self._now = now
        t = now - self.since
        tu = self.tuning
        pace = self._pace()
        if self.pending_land is not None and (self.shot != self.CAST or t >= CASTER_HOLD):
            e, self.pending_land = self.pending_land, None
            if self.shot in (self.CAST, self.ANIMATION) and self.events_on:
                self._on_land(e, now, cam, replay=True)        # the caster had its moment: now the impact
                return
        if self.shot == self.CAST and t >= tu.get("cast_time", 1.4) * pace:
            self.variant = self._next_variant()
            self._enter(self.ANIMATION, now, cam)
        elif self.shot == self.ANIMATION and t >= tu.get("anim_time", 3.0) * pace * (1.0 if self.confirmed else 0.6):
            if not self.confirmed:
                self.tracker.mark_acted(self.subject)               # nothing landed: a pass / a card we cannot see
            self._next_beat(now, cam)
        elif self.shot == self.IMPACT and t >= self._hang_time() * pace:
            self._next_beat(now, cam)
        elif self.shot == self.FINALE and t >= FINALE_TIME:
            self.done = True
        elif self.shot in (self.PLANNING, self.WIDE) and now - self.cover_since >= self.cover_time:
            self._pick_coverage(now)
            self.revision += 1

    # ---- framing ----
    def blend_time(self) -> float:
        """Seconds of the smootherstep blend from the previous shot's targets to this one's."""
        if self.shot == self.IMPACT:
            return 0.3 if self.mode == "single" and self.kind == "hit" else 0.6
        if self.shot in (self.CAST, self.ANIMATION):
            return 0.55
        if self.shot == self.FINALE:
            return 0.8
        return 1.2

    def omegas(self) -> tuple[float, float]:
        tu = self.tuning
        m = tu.get("omega_mult", 1.0)
        if self.shot == self.CAST:
            return 3.2 * m, 4.0 * m
        if self.shot == self.ANIMATION:
            return 3.0 * m, 3.6 * m
        if self.shot == self.IMPACT:
            if self.mode == "aoe":
                return 2.6 * m, 3.4 * m
            whip = tu.get("whip", 1.0)
            return (4.5 * whip, 9.0 * whip) if self.kind == "hit" else (3.0, 4.5)
        if self.shot == self.FINALE:
            return 2.0, 2.4
        return tu["pos"], tu["aim"]

    def speed_factor(self) -> float:
        """Orbit speed multiplier: 1 outside a duel, slower while the cards are chosen ("orbita lentissima")."""
        tu = self.tuning
        if self.shot == self.IDLE:
            return 1.0
        return tu["wide_speed"] if self.shot == self.WIDE else tu["plan_speed"]

    def _pos(self, geo: Geometry, key) -> tuple:
        p = geo.positions.get(key) if key else None
        return p if p is not None else geo.center

    def _sides(self, geo: Geometry):
        """(our team centroid, enemy centroid, unit axis us -> them, its normal) or None."""
        me = self._me()
        if me is None:
            return None
        a = [geo.positions[k] for k, f in self.fighters.items() if f.team == me.team and k in geo.positions]
        b = [geo.positions[k] for k, f in self.fighters.items() if f.team != me.team and k in geo.positions]
        if not a or not b:
            return None
        A, B = _centroid(a), _centroid(b)
        ax = _norm2(B[0] - A[0], B[1] - A[1])
        return A, B, ax, (-ax[1], ax[0])

    def _orbit_framing(self, now: float, geo: Geometry, angle: float) -> tuple[tuple, tuple]:
        tu = self.tuning
        C, R, H, lift = geo.center, geo.radius, geo.height, geo.lift
        br, bh = tu["breathe_r"], tu["breathe_h"]
        r = R * (1.0 + br * math.sin(math.tau * now / 9.0))
        h = H * (1.0 + bh * math.sin(math.tau * now / 7.0 + 1.3))
        if self.shot == self.WIDE:
            r, h = r * 1.1, h * 1.05
        return ((C[0] + r * math.sin(angle), C[1] + r * math.cos(angle), C[2] + h), (C[0], C[1], C[2] + lift))

    def _coverage_framing(self, now: float, geo: Geometry, angle: float) -> tuple[tuple, tuple]:
        cov = self.coverage if self.shot != self.IDLE else "orbit"
        sides = self._sides(geo) if cov != "orbit" else None
        if sides is None:
            return self._orbit_framing(now, geo, angle)
        A, B, ax, nx = sides
        C, F, R, H, lift = geo.center, geo.floor, geo.radius, geo.height, geo.lift
        e = ease((now - self.cover_since) / max(0.1, self.cover_time))
        s = self.side
        if cov == "dolly":                              # slow lateral dolly along the arena, side-on to both teams
            along = (-0.55 + 1.1 * e) * R * s
            cam = (C[0] + nx[0] * 0.95 * R * s + ax[0] * along, C[1] + nx[1] * 0.95 * R * s + ax[1] * along,
                   C[2] + H * 0.5)
            aim = (C[0] + ax[0] * along * 0.35, C[1] + ax[1] * along * 0.35, C[2] + lift + 40.0)
        elif cov == "hero_low":                         # low heroic shot behind our team, the enemies in front
            back = (0.55 - 0.12 * e) * R
            cam = (A[0] - ax[0] * back + nx[0] * 0.2 * R * s, A[1] - ax[1] * back + nx[1] * 0.2 * R * s,
                   F + 70.0 + 25.0 * e)
            aim = (B[0], B[1], B[2] + 120.0)
        elif cov == "wide_diag":                        # high diagonal wide shot over the whole arena
            d = _rot2(ax, math.radians(140.0 - 18.0 * e) * s)
            cam = (C[0] + d[0] * 1.3 * R, C[1] + d[1] * 1.3 * R, C[2] + H * (1.35 + 0.1 * e))
            aim = (C[0], C[1], C[2] + lift)
        elif cov == "reverse_a":                        # shot: over the enemies' shoulders, on our team
            cam = (B[0] + ax[0] * 0.5 * R + nx[0] * 0.18 * R * s, B[1] + ax[1] * 0.5 * R + nx[1] * 0.18 * R * s,
                   F + 120.0)
            aim = (A[0], A[1], A[2] + 110.0)
        elif cov == "reverse_b":                        # reverse shot: over our shoulders, on the enemies
            cam = (A[0] - ax[0] * 0.5 * R - nx[0] * 0.18 * R * s, A[1] - ax[1] * 0.5 * R - nx[1] * 0.18 * R * s,
                   F + 120.0)
            aim = (B[0], B[1], B[2] + 110.0)
        elif cov == "crit_zoom":                        # critical turn: slow zoom on our wizard
            me = self._me()
            M = self._pos(geo, me.key if me else None)
            v = _rot2(_norm2(C[0] - M[0], C[1] - M[1]), math.radians(25.0) * s)
            dist = 430.0 - 170.0 * e
            cam = (M[0] + v[0] * dist, M[1] + v[1] * dist, F + 100.0)
            aim = (M[0], M[1], M[2] + 105.0)
        else:
            return self._orbit_framing(now, geo, angle)
        return cam, aim

    def _cast_framing(self, t: float, geo: Geometry) -> tuple[tuple, tuple]:
        tu = self.tuning
        C, F = geo.center, geo.floor
        S = self._pos(geo, self.subject)
        T = self._pos(geo, self.target) if self.target else C
        u = ease(t / tu["cast_time"])
        d = _norm2(T[0] - S[0], T[1] - S[1], _norm2(C[0] - S[0], C[1] - S[1]))
        if self.cast_style == "shoulder":               # over the caster's shoulder, towards the target
            n = (-d[1] * self.side, d[0] * self.side)
            back = 260.0 - 60.0 * u
            cam = (S[0] - d[0] * back + n[0] * 95.0, S[1] - d[1] * back + n[1] * 95.0, S[2] + 150.0 - 20.0 * u)
            aim = (S[0] + d[0] * 220.0, S[1] + d[1] * 220.0, S[2] + 95.0)
            return cam, aim
        v = _rot2(d, math.radians(38.0) * self.side)    # dynamic low three-quarter front, slow dolly-in
        dist = tu["cast_dist"][0] + (tu["cast_dist"][1] - tu["cast_dist"][0]) * u
        return ((S[0] + v[0] * dist, S[1] + v[1] * dist, F + tu["cast_h"]), (S[0], S[1], S[2] + tu["cast_aim"]))

    def _impact_framing(self, t: float, geo: Geometry) -> tuple[tuple, tuple]:
        tu = self.tuning
        C, F = geo.center, geo.floor
        u = ease(t / max(0.1, self._hang_time()))
        if self.mode == "aoe":                          # wide lateral pan across every target
            pts = [self._pos(geo, k) for k in self.targets] or [C]
            G = _centroid(pts)
            src = self._pos(geo, self.caster) if self.caster else C
            back = _norm2(src[0] - G[0], src[1] - G[1], _norm2(C[0] - G[0], C[1] - G[1]))
            n = (-back[1], back[0])
            proj = sorted(pts, key=lambda p: (p[0] - G[0]) * n[0] + (p[1] - G[1]) * n[1])
            span = max([abs((p[0] - G[0]) * n[0] + (p[1] - G[1]) * n[1]) for p in pts] + [0.0])
            lat = (-1.0 + 2.0 * u) * (span * 0.8 + 60.0) * self.side
            dist = 1.1 * span + 330.0
            cam = (G[0] + back[0] * dist + n[0] * lat, G[1] + back[1] * dist + n[1] * lat, F + 210.0 + 40.0 * u)
            p0, p1 = (proj[0], proj[-1]) if self.side > 0 else (proj[-1], proj[0])
            aim = (p0[0] + (p1[0] - p0[0]) * u, p0[1] + (p1[1] - p0[1]) * u, G[2] + 90.0)
            return cam, aim
        T = self._pos(geo, self.subject)
        if self.mode in ("ally", "self"):               # the beneficiary of a blade / shield / heal, slow rise
            v = _rot2(_norm2(C[0] - T[0], C[1] - T[1]), math.radians(30.0 + 25.0 * u) * self.side)
            dist = (270.0 if self.mode == "self" else 320.0) - 30.0 * u
            return ((T[0] + v[0] * dist, T[1] + v[1] * dist, F + 120.0 + 50.0 * u), (T[0], T[1], T[2] + 110.0))
        v = _rot2(_norm2(C[0] - T[0], C[1] - T[1]), math.radians(20.0) * self.side)
        f = self.fighters.get(self.subject)
        heavy_me = bool(f.me) if f is not None else False
        heavy_me = heavy_me and self.kind == "hit" and self.pct >= 0.2          # dramatic close-up on our wizard
        dist = 240.0 if heavy_me else tu["impact_dist"]
        z = F + (115.0 if heavy_me else 170.0)
        return ((T[0] + v[0] * dist, T[1] + v[1] * dist, z), (T[0], T[1], T[2] + 95.0))

    def framing(self, now: float, geo: Geometry, angle: float) -> tuple[tuple, tuple]:
        """(camera target, aim target) for the current shot; `angle` = the orbit angle (rad) for orbit shots."""
        tu = self.tuning
        C, F = geo.center, geo.floor
        R, H, lift = geo.radius, geo.height, geo.lift
        t = now - self.since
        if self.shot in (self.IDLE, self.PLANNING, self.WIDE):
            return self._coverage_framing(now, geo, angle)
        if self.shot == self.CAST:
            return self._cast_framing(t, geo)
        if self.shot == self.ANIMATION:
            S = self._pos(geo, self.subject)
            T = self._pos(geo, self.target)
            ax, ay = _norm2(T[0] - S[0], T[1] - S[1], _norm2(C[0] - S[0], C[1] - S[1]))
            nx, ny = -ay * self.side, ax * self.side
            L = max(150.0, math.hypot(T[0] - S[0], T[1] - S[1]))
            M = ((S[0] + T[0]) / 2, (S[1] + T[1]) / 2, (S[2] + T[2]) / 2)
            k = tu["anim_scale"]
            u = min(1.0, t / tu["anim_time"])
            e = ease(u)
            if self.variant == "crane":                         # aerial crane rising over the caster -> target axis
                off = 0.55 * R * k
                cam = (M[0] + nx * off - ax * L * 0.15, M[1] + ny * off - ay * L * 0.15,
                       F + 140.0 + (H * 1.05 * k - 140.0) * e)
                aim = (M[0], M[1], M[2] + 60.0 + 40.0 * e)
            elif self.variant == "figure8":                     # S-curve from behind the caster to past the target
                along = -0.55 * L * math.cos(math.pi * u)
                lat = (0.35 * R + 0.25 * R * math.sin(math.tau * u)) * k
                cam = (M[0] + ax * along + nx * lat, M[1] + ay * along + ny * lat, F + 220.0 + 90.0 * math.sin(math.pi * u))
                aim = (S[0] + (T[0] - S[0]) * e, S[1] + (T[1] - S[1]) * e, S[2] + 90.0)
            else:                                               # grazing fly-by over the arena, low
                along = (-0.75 + 1.5 * e) * L * k
                cam = (M[0] + ax * along + nx * 0.30 * R, M[1] + ay * along + ny * 0.30 * R, F + 90.0)
                w = min(1.0, u * 1.2)
                aim = (S[0] + (T[0] - S[0]) * w, S[1] + (T[1] - S[1]) * w, S[2] + 80.0)
            return cam, aim
        if self.shot == self.IMPACT:
            return self._impact_framing(t, geo)
        # FINALE: ascending spiral
        u = ease(t / FINALE_TIME)
        a = self.finale_angle + 0.9 * t
        r = R * (1.0 + 0.35 * u)
        h = H * (1.0 + 0.9 * u)
        return ((C[0] + r * math.sin(a), C[1] + r * math.cos(a), C[2] + h), (C[0], C[1], C[2] + lift + 60.0 * u))


# ---------------------------------------------------------------------------------------------------- rig
class GeometryFilter:
    """The duel geometry seen by the camera glides (v1.3.0). Centre, floor and duelist positions follow the poller's
    values with a frame-rate independent exponential smoothing, so a 3-s position scan that replaces the guessed seats
    with the real ones, or a centre that flips between the duel circle and the duelists' mean, only moves the
    interpolators' TARGETS, never the camera in one frame. New duelists and a new arena (jump > SNAP_DIST) snap."""
    STIFFNESS = 2.5
    SNAP_DIST = 1500.0

    def __init__(self):
        self.center: Optional[tuple] = None
        self.floor = 0.0
        self.positions: dict = {}

    def step(self, geo: Geometry, dt: float) -> Geometry:
        if self.center is None or math.dist(self.center, geo.center) > self.SNAP_DIST:
            self.center, self.floor, self.positions = tuple(geo.center), float(geo.floor), dict(geo.positions)
        else:
            k = smooth_factor(self.STIFFNESS, dt)
            self.center = _lerp3(self.center, geo.center, k)
            self.floor += (geo.floor - self.floor) * k
            pos = {}
            for key, p in geo.positions.items():
                old = self.positions.get(key)
                pos[key] = tuple(p) if old is None else _lerp3(old, p, k)
            self.positions = pos
        return Geometry(self.center, self.floor, self.positions, geo.radius, geo.height, geo.lift)


class CameraRig:
    """Director + shot blends + springs + angle smoothing + shake + safety, one `frame(now, dt)` per motion tick
    (pure, no I/O). Continuity rules (v1.3.0): the camera position is only ever moved by the springs; new poller data,
    a new shot or a new coverage shot only change the springs' targets, and those targets themselves change through
    a smootherstep blend (`CinematicCombatDirector.blend_time`) from where the previous ones were."""

    def __init__(self, orbit_state, preset: str = DEFAULT_PRESET, shake: float = DEFAULT_SHAKE,
                 seed: Optional[int] = None, follow_casts: bool = DEFAULT_FOLLOW_CASTS):
        self.orbit = orbit_state
        self.director = CinematicCombatDirector(preset, seed=seed, follow_casts=follow_casts)
        self.shake = CameraShake()
        self.intensity = float(shake)
        self.state: Optional[DuelState] = None
        self.fallback_center: Optional[tuple] = None
        self.pos_spring: Optional[Spring3] = None
        self.aim_spring: Optional[Spring3] = None
        self.yaw: Optional[float] = None
        self.pitch: Optional[float] = None
        self._last_shot = ""
        self._rev = -1
        self._cam_t: Optional[tuple] = None
        self._aim_t: Optional[tuple] = None
        self._blend: Optional[tuple] = None             # (from cam, from aim, t0, duration)
        self.geo_filter = GeometryFilter()
        self.last_pose: Optional[Pose] = None
        self.geo: Optional[Geometry] = None

    def configure(self, preset=None, shake=None, follow_casts=None):
        if preset is not None:
            self.director.set_preset(preset)
        if follow_casts is not None:
            self.director.set_follow_casts(follow_casts)
        if shake is not None:
            self.intensity = min(1.0, max(0.0, float(shake)))
            if self.intensity <= 0:
                self.shake.stop()

    def shake_gain(self) -> float:
        return self.intensity * self.director.tuning["shake"]

    def set_center(self, center):
        if center is not None and _sane3(center):
            self.fallback_center = tuple(float(v) for v in center)

    def observe(self, state: Optional[DuelState], now: float) -> list[dict]:
        if state is None:
            return []
        self.state = state
        cam = tuple(self.pos_spring.pos) if self.pos_spring else None
        events = self.director.observe(state, now, cam)
        gain = self.shake_gain()
        if gain > 0 and self.director.events_on:
            for e in events:
                if e["kind"] == "hit":
                    self.shake.trigger(e["pct"], gain, now)
        return events

    def geometry(self) -> Optional[Geometry]:
        st = self.state
        fighters = list(st.fighters) if st is not None else []
        center = st.center if st is not None and _sane3(st.center) else None
        known = [tuple(f.pos) for f in fighters if _sane3(f.pos)]
        if center is None and len(known) >= 2:
            n = len(known)
            mean = tuple(sum(p[i] for p in known) / n for i in range(3))
            if all(math.hypot(p[0] - mean[0], p[1] - mean[1]) <= 3000 for p in known):
                center = mean
        if center is None:
            center = self.fallback_center
        if center is None:
            return None
        floor = min([center[2]] + [p[2] for p in known if abs(p[2] - center[2]) < 400])
        o = self.orbit
        return Geometry(center, floor, fallback_positions(center, fighters), float(o.radius), float(o.height),
                        float(getattr(o, "lift", 0.0)))

    def _reenter_orbit(self, geo: Geometry):
        if self.pos_spring is not None:
            p = self.pos_spring.pos                       # re-enter the orbit where the camera is: no swing across
            self.orbit.angle = math.atan2(p[0] - geo.center[0], p[1] - geo.center[1]) % math.tau

    def frame(self, now: float, dt: float) -> Optional[Pose]:
        dt = min(MAX_DT, max(0.0, dt))
        raw = self.geometry()
        if raw is None:
            return None
        geo = self.geo = self.geo_filter.step(raw, dt)
        d = self.director
        d.update(now, tuple(self.pos_spring.pos) if self.pos_spring else None)
        if d.revision != self._rev:
            self._rev = d.revision
            if d.shot in (d.PLANNING, d.WIDE, d.IDLE) and (d.coverage == "orbit" or d.shot == d.IDLE):
                self._reenter_orbit(geo)
            if d.shot == d.FINALE and d.shot != self._last_shot and self.pos_spring is not None:
                p = self.pos_spring.pos
                d.finale_angle = math.atan2(p[0] - geo.center[0], p[1] - geo.center[1])
            if self._cam_t is not None:
                self._blend = (self._cam_t, self._aim_t, now, max(0.05, d.blend_time()))
            self._last_shot = d.shot
        w = self.orbit.angular_speed() * d.speed_factor()
        if w:
            self.orbit.angle = (self.orbit.angle + w * dt) % math.tau
        if getattr(self.orbit, "targets", None) and hasattr(self.orbit, "step_targets"):
            self.orbit.step_targets(dt)                         # preset glide (radius / height / lift)
        cam_t, aim_t = d.framing(now, geo, self.orbit.angle)
        if self._blend is not None:
            fc, fa, t0, dur = self._blend
            u = (now - t0) / dur
            if u >= 1.0:
                self._blend = None
            else:
                s = smootherstep(u)
                span = math.hypot(cam_t[0] - fc[0], cam_t[1] - fc[1])
                if span > geo.radius * 0.6:
                    cam_t = arc_blend(fc, cam_t, geo.center, geo.radius, s, span)
                else:
                    cam_t = _lerp3(fc, cam_t, s)
                aim_t = _lerp3(fa, aim_t, s)
        obstacles = [p for k, p in geo.positions.items()]
        cam_t = clamp_safe(cam_t, aim_t, geo.center, geo.floor, obstacles)
        self._cam_t, self._aim_t = tuple(cam_t), tuple(aim_t)
        wp, wa = d.omegas()
        if self.pos_spring is None:
            self.pos_spring, self.aim_spring = Spring3(cam_t), Spring3(aim_t)
        else:
            self.pos_spring.step(cam_t, wp, dt)
            self.aim_spring.step(aim_t, wa, dt)
        # v1.3.0: the spring state is only held back (floor / radius) at the INNER edge of the soft margin; the
        # written pose is that state through the soft knees, which are flat there, so reaching a limit is a smooth
        # deceleration, never a kink. Duelists only lift the camera (model_floor), never push it sideways.
        inner = clamp_safe(self.pos_spring.pos, None, geo.center, geo.floor, (), margin=SOFT_CLEARANCE)
        if inner != tuple(self.pos_spring.pos):
            self.pos_spring.pos = list(inner)
        cam = clamp_safe(inner, self.aim_spring.pos, geo.center, geo.floor, obstacles, SOFT_CLEARANCE)
        aim = tuple(self.aim_spring.pos)
        yaw_t, pitch_t = look_at(cam, aim)
        if self.yaw is None:
            self.yaw, self.pitch = yaw_t, pitch_t
        else:
            self.yaw = damp_angle(self.yaw, yaw_t, ORIENT_STIFFNESS, dt)
            self.pitch = damp(self.pitch, pitch_t, ORIENT_STIFFNESS, dt)
        sx, sy, sz, syaw, spitch = self.shake.sample(now)
        if sx or sy or sz:                                      # the shake never pushes into the floor / a model
            x, y, z = clamp_safe((cam[0] + sx, cam[1] + sy, cam[2] + sz), aim, geo.center, geo.floor, obstacles,
                                 SOFT_CLEARANCE)
        else:
            x, y, z = cam
        pitch = min(PITCH_LIMIT[1], max(PITCH_LIMIT[0], self.pitch + spitch))
        self.last_pose = Pose(x, y, z, self.yaw + syaw, pitch, 0.0)
        return self.last_pose

    def radar_info(self, pose: Optional[Pose] = None) -> Optional[dict]:
        pose = pose or self.last_pose
        geo = self.geo
        if pose is None or geo is None:
            return None
        c = geo.center
        return {"on": True, "cx": float(c[0]), "cy": float(c[1]), "cz": float(c[2]), "radius": float(geo.radius),
                "x": float(pose.x), "y": float(pose.y),
                "angle": round(math.degrees(math.atan2(pose.x - c[0], pose.y - c[1])) % 360.0, 1),
                "shot": self.director.shot, "ts": time.monotonic()}


# ---------------------------------------------------------------------------------------------------- sinks
class RawCameraSink:
    """Writes a pose straight into the free camera controller from the motion thread: position + (pitch, roll, yaw) in
    one 24-byte block at +108 (the fields are contiguous), then the 3x3 view matrix at CamView +80 (the same values
    `CameraController.update_orientation` writes). Addresses are resolved on the poller side (`resolve`), so a frame
    costs exactly two WriteProcessMemory calls and no read."""
    POSE_OFFSET = 108
    VIEW_OFFSET = 80

    def __init__(self, write_bytes: Callable[[int, bytes], None], ctl_addr: int, view_addr: int, base_matrix):
        from src.erebus_core.utils import make_ypr_matrix
        self._w, self.ctl_addr, self.view_addr = write_bytes, int(ctl_addr), int(view_addr or 0)
        self.base = list(base_matrix) if base_matrix else None
        self._mat = make_ypr_matrix
        self.stale = False

    def write(self, pose: Pose):
        """Both payloads are built BEFORE the first write, so the two WriteProcessMemory calls land back to back (v1.2.5
        computed the matrix between them: a frame drawn in that gap had the new position with the old view)."""
        block = struct.pack("<6f", pose.x, pose.y, pose.z, pose.pitch, pose.roll, pose.yaw)
        view = None
        if self.view_addr and self.base:
            from src.erebus_core.utils import Orient
            view = struct.pack("<9f", *self._mat(self.base, Orient(pose.pitch, pose.roll, pose.yaw)))
        self._w(self.ctl_addr + self.POSE_OFFSET, block)
        if view is not None:
            self._w(self.view_addr + self.VIEW_OFFSET, view)

    @classmethod
    async def resolve(cls, cam) -> Optional["RawCameraSink"]:
        """From a DynamicFreeCameraController (has hook_handler.process); None for anything else / unreadable."""
        proc = getattr(getattr(cam, "hook_handler", None), "process", None)
        if proc is None or not hasattr(proc, "write_bytes"):
            return None
        addr = await cam.read_base_address()
        if not addr:
            return None
        view_addr, base = 0, None
        gcam = await cam.gamebryo_camera()
        if gcam is not None:
            base = list(await gcam.base_matrix())
            view = await gcam.cam_view()
            view_addr = await view.read_base_address() if view is not None else 0
        if base is not None and (len(base) != 9 or not all(_sane(v) for v in base)):
            base, view_addr = None, 0
        return cls(lambda a, b: proc.write_bytes(a, b), addr, view_addr, base)


class SinkGone(RuntimeError):
    """The sink can never write again (its event loop is closed): the motion loop ends at once."""


class AsyncCamSink:
    """Fallback for camera objects without raw addresses (and test fakes): hands each pose to the backend loop
    (`write_position` + `update_orientation`), one in flight at a time, so the motion thread never blocks."""

    def __init__(self, cam, loop: asyncio.AbstractEventLoop, make_orient: Optional[Callable] = None):
        self.cam, self.loop, self._make_orient = cam, loop, make_orient
        self._fut = None
        self.stale = False

    async def _apply(self, pose: Pose):
        from src.erebus_core import XYZ, Orient
        await self.cam.write_position(XYZ(pose.x, pose.y, pose.z))
        await self.cam.update_orientation((self._make_orient or Orient)(pose.pitch, pose.roll, pose.yaw))

    def write(self, pose: Pose):
        f = self._fut
        if f is not None:
            if not f.done():
                return
            exc = None if f.cancelled() else f.exception()
            self._fut = None
            if exc is not None:
                raise exc
        if self.loop.is_closed():
            raise SinkGone("backend event loop closed")
        coro = self._apply(pose)
        try:
            self._fut = asyncio.run_coroutine_threadsafe(coro, self.loop)
        except RuntimeError as e:                        # closed between the check and the call
            coro.close()
            raise SinkGone(str(e)) from e


# ---------------------------------------------------------------------------------------------------- motion loop
SPIN_S = 0.001                                   # s: final busy-wait window of precise_wait
WRITE_RATE_MIN = 240                             # Hz: the pose is written at least this often (see loop_rate)
GIL_SWITCH_S = 0.001                             # s: interpreter switch interval while the camera thread runs


def loop_rate(hz) -> int:
    """Motion-loop steps per second for a Smoothness setting: an integer multiple of `hz`, at least WRITE_RATE_MIN
    (60 -> 240, 90 -> 270, 120 -> 240). The game draws at its own frame rate and samples whatever pose is in memory:
    with writes at the same ~60-120 Hz the two clocks beat (a frame sees 1, then 2, then 1 update...) and the motion
    judders even with perfect timing. Writing 2-4x per game frame keeps every frame's pose at most ~4 ms old."""
    hz = sanitize_cam_cfg({"hz": hz}).get("hz", DEFAULT_HZ)
    return int(hz * max(1, math.ceil(WRITE_RATE_MIN / hz)))


def precise_wait(target: float, clock=time.perf_counter, sleep=time.sleep, stop: Optional[threading.Event] = None,
                 spin: float = SPIN_S):
    """Hybrid wait until `target` (clock seconds): an OS sleep until `spin` s before it, then a busy spin on `clock`
    (no sleep(0) / thread yield, so no timer granularity: the frame starts within a few microseconds of `target`)."""
    while stop is None or not stop.is_set():
        rem = target - clock()
        if rem <= 0:
            return
        if rem > spin:
            sleep(rem - spin)
            continue
        while clock() < target:
            pass
        return


def _raise_thread_priority():
    """Windows: the camera thread above normal priority, so a busy machine delays its frames less (best effort)."""
    import sys
    if sys.platform != "win32":
        return
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.SetThreadPriority(k32.GetCurrentThread(), 1)      # THREAD_PRIORITY_ABOVE_NORMAL
    except Exception:
        pass


_gil_lock = threading.Lock()
_gil_users = [0, None]                           # [running camera loops, switch interval to restore]


def _gil_acquire():
    import sys
    with _gil_lock:
        if _gil_users[0] == 0:
            _gil_users[1] = sys.getswitchinterval()
            sys.setswitchinterval(min(_gil_users[1], GIL_SWITCH_S))
        _gil_users[0] += 1


def _gil_release():
    import sys
    with _gil_lock:
        if _gil_users[0] <= 0:
            return
        _gil_users[0] -= 1
        if _gil_users[0] == 0 and _gil_users[1] is not None:
            sys.setswitchinterval(_gil_users[1])


class CameraMotionLoop:
    """The high-frequency half: runs `rig.frame` at `hz` on its own thread and writes the pose to the sink. The poller
    hands over state / centre / sink through `push` / `set_sink` (the only shared data, guarded by `lock`)."""

    def __init__(self, rig: CameraRig, *, hz: int = DEFAULT_HZ, publish: Optional[Callable[[dict], None]] = None,
                 radar_hz: float = RADAR_HZ, clock=time.perf_counter, sleep=time.sleep):
        self.rig = rig
        self.lock = threading.RLock()
        self.hz = DEFAULT_HZ
        self.set_hz(hz)
        self._publish = publish
        self.limiter = RateLimiter(radar_hz)
        self._clock, self._sleep = clock, sleep
        self._state: Optional[DuelState] = None
        self._center = None
        self._sink = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.fails = 0
        self.failed = False
        self.frames = 0
        self.last_pose: Optional[Pose] = None
        self._err_logged = False

    # ---- poller side ----
    def set_hz(self, hz):
        cfg = sanitize_cam_cfg({"hz": hz})
        self.hz = cfg.get("hz", self.hz)

    def set_sink(self, sink):
        with self.lock:
            self._sink = sink
            self.fails = 0

    def push(self, state: Optional[DuelState] = None, center=None):
        with self.lock:
            if state is not None:
                self._state = state
            if center is not None:
                self._center = center

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    # ---- motion side ----
    def step(self, now: float, dt: float) -> Optional[Pose]:
        with self.lock:
            state, self._state = self._state, None
            center, self._center = self._center, None
            sink = self._sink
            if center is not None:
                self.rig.set_center(center)
            if state is not None:
                self.rig.observe(state, now)
            pose = self.rig.frame(now, dt)
        if pose is not None and sink is not None:
            try:
                sink.write(pose)
                self.fails = 0
            except SinkGone:
                self.failed = True
                self._stop.set()
            except Exception as e:
                self.fails += 1
                if self.fails == 1:
                    logger.warning(f"[combat-cam] camera write failed: {type(e).__name__}: {e}")
                if self.fails >= SINK_STALE_FAILS:
                    sink.stale = True
                if self.fails >= MAX_FAILS:
                    self.failed = True
        self.last_pose = pose
        self.frames += 1
        if pose is not None and self._publish is not None and self.limiter.ready(now):
            info = self.rig.radar_info(pose)
            if info is not None:
                try:
                    self._publish(info)
                except Exception:
                    pass
        return pose

    @property
    def rate(self) -> int:
        """Steps (pose writes) per second: `hz` oversampled, see loop_rate."""
        return loop_rate(self.hz)

    def _run(self):
        _raise_thread_priority()
        _gil_acquire()
        try:
            self._run_frames()
        finally:
            _gil_release()

    def _run_frames(self):
        clock = self._clock
        last = clock()
        nxt = last
        while not self._stop.is_set():
            now = clock()
            dt, last = now - last, now                   # real elapsed time (clamped in the rig), never the nominal one
            try:
                self.step(now, dt)
            except Exception as e:                       # a bug must not leave a dead camera thread spinning
                if not self._err_logged:
                    self._err_logged = True
                    logger.warning(f"[combat-cam] frame failed: {type(e).__name__}: {e}")
            if self.rig.director.done:
                break
            period = 1.0 / self.rate
            nxt += period
            now = clock()
            if nxt < now - period:                       # fell behind (GIL / system hiccup): resync, no burst
                nxt = now
            precise_wait(nxt, clock, self._sleep, self._stop)

    def start(self):
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="erebus-combat-cam", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 0.5):
        """Stops the thread and waits for it, so no write can land after the camera is handed back."""
        self._stop.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout)
        self._thread = None


# ---------------------------------------------------------------------------------------------------- state poller
async def _safe(coro, default=None, timeout: float = 1.0):
    try:
        return await asyncio.wait_for(coro, timeout)
    except asyncio.CancelledError:
        raise
    except Exception:
        return default


def _xyz(p) -> Optional[tuple]:
    try:
        t = (float(p.x), float(p.y), float(p.z))
    except (AttributeError, TypeError, ValueError):
        return None
    return t if _sane3(t) else None


class DuelReader:
    """Read-only duel snapshot for the Combat Cam (State Poller, ~10 Hz). The duel object is resolved at most every
    DUEL_ADDR_EVERY s (CurrentDuel resolves it from the duel manager at every call otherwise), participant positions
    every POSITIONS_EVERY s (they stand still on the circle). Every read is bounded and may fail alone."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, log=None):
        from src.combat_cast import SignalHealth
        self._clock = clock
        self._client = None
        self._addr = 0
        self._addr_at = -math.inf
        self._me_id = None
        self._pos: dict = {}
        self._pos_at = -math.inf
        self.health = SignalHealth()                     # v1.3.0: which offset works on this client (field logs)
        self._log = log or logger
        self._in_duel = False
        self._seat: dict = {}
        self._disp: dict = {}

    def _reset(self, client):
        self._client, self._addr, self._addr_at, self._me_id = client, 0, -math.inf, None
        self._pos, self._pos_at = {}, -math.inf
        self._seat: dict = {}
        self._disp: dict = {}

    # ---- v1.3.0 diagnostics: every signal read is counted, the first None / failure of a duel is logged ----
    def _note(self, name: str, value=None, error: Optional[BaseException] = None):
        msg = self.health.record(name, value, error)
        if msg:
            try:
                self._log.info(msg)
            except Exception:
                pass

    async def _probe(self, name: str, coro, default=None, timeout: float = 1.0):
        """`_safe` that also records the outcome in `health` (ok / zero / None / error)."""
        try:
            v = await asyncio.wait_for(coro, timeout)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self._note(name, None, e)
            return default
        self._note(name, v)
        return v

    def _duel_over(self, why: str):
        """End of a duel seen by the reader: one summary line of every signal, then fresh counters."""
        if self._in_duel:
            self._in_duel = False
            bad = self.health.never_ok()
            try:
                self._log.info(f"[combat-cam] duel signals ({why}): {self.health.summary()}"
                               + (f" - never usable: {', '.join(bad)}" if bad else ""))
            except Exception:
                pass
        self.health.reset()

    EFFECT_LISTS = (432, 464)                           # CombatParticipant: hanging effects, aura effects (std::list)
    MAX_EFFECTS = 24

    async def _addr_list(self, p, offset: int) -> list:
        """Node addresses of a std::list member (bounded: a torn read never walks garbage for long)."""
        from src.erebus_core.constants import Primitive as P
        head = await self._probe("effects", p.read_value_from_offset(offset, P.int64), 0, 0.3)
        size = await _safe(p.read_value_from_offset(offset + 8, P.int32), 0, 0.3)
        if not head or not isinstance(size, int) or not 0 < size <= self.MAX_EFFECTS:
            return []
        out, node, seen = [], head, set()
        for _ in range(size):
            node = await _safe(p.read_typed(node, P.int64), 0, 0.3)
            if not node or node in seen or node == head:
                break
            seen.add(node)
            out.append(node + 16)
        return out

    async def _effects(self, client, p) -> Optional[dict]:
        """{effect address: good | bad | both} of the hanging effects + auras; dispositions cached per address."""
        from src.erebus_core.memory.memory_objects.spell_effect import DynamicSpellEffect
        out: dict = {}
        for off in self.EFFECT_LISTS:
            for addr in await self._addr_list(p, off):
                disp = self._disp.get(addr)
                if disp is None:
                    d = await self._probe("disposition", DynamicSpellEffect(client.hook_handler, addr).disposition(),
                                          None, 0.3)
                    name = getattr(d, "name", "")
                    disp = {"beneficial": "good", "harmful": "bad"}.get(name, "both")
                    if len(self._disp) > 2048:
                        self._disp.clear()
                    self._disp[addr] = disp
                out[addr] = disp
        self._note("effects_present", len(out))
        return out

    async def _global_sig(self, duel) -> Optional[int]:
        """Address of the combat resolver's global effect (a bubble), 0 when none; None when unreadable."""
        res = await _safe(duel.combat_resolver(), None, 0.5)
        if res is None:
            return None
        from src.erebus_core.constants import Primitive as P
        a = await self._probe("global_effect", res.read_value_from_offset(120, P.int64), None, 0.5)  # global_effect
        return a if isinstance(a, int) and not isinstance(a, bool) else None

    async def _duel(self, client):
        from src.erebus_core.memory.memory_objects.duel import DynamicDuel
        now = self._clock()
        if not self._addr or now - self._addr_at >= DUEL_ADDR_EVERY:
            self._addr_at = now
            self._addr = await _safe(client.duel.read_base_address(), 0, 1.5) or 0
        return DynamicDuel(client.hook_handler, self._addr) if self._addr else None

    async def _positions(self, client, owners: list):
        now = self._clock()
        if not owners or (now - self._pos_at < POSITIONS_EVERY and all(o in self._pos for o in owners)):
            return
        self._pos_at = now
        want = set(owners)
        ents = await _safe(client.get_base_entity_list(), [], 2.0) or []
        found = {}
        for e in ents[:400]:
            gid = await _safe(e.global_id_full(), None, 0.5)
            if gid is None or str(gid) not in want:
                continue
            p = _xyz(await _safe(e.location(), None, 0.5))
            if p is not None:
                found[str(gid)] = p
            if len(found) == len(want):
                break
        self._pos = found

    async def read(self, client) -> Optional[DuelState]:
        if client is not self._client:
            self._reset(client)
        st = DuelState(ts=self._clock())
        me_pos = _xyz(await _safe(client.body.position(), None))
        if self._me_id is None:
            self._me_id = await _safe(client.client_object.global_id_full(), None)
        duel = await self._duel(client)
        if duel is None:
            self._duel_over("duel object gone")
            if me_pos is not None:
                st.fighters = [Fighter("me", me=True, pos=me_pos)]
            return st
        ph = await self._probe("phase", duel.duel_phase(), None)
        if ph is None:
            self._addr = 0                                  # stale duel object: re-resolve on the next poll
            return st
        st.phase = getattr(ph, "name", str(ph))
        if st.phase in END_PHASES:
            self._duel_over(st.phase)
        else:
            self._in_duel = True
        st.round = int(await self._probe("round", duel.round_num(), 0) or 0)
        center = _xyz(await _safe(duel.position(), None))
        if center is not None and me_pos is not None and math.hypot(center[0] - me_pos[0], center[1] - me_pos[1]) > 2500:
            center = None                                   # not this duel's circle: use the participants instead
        st.center = center
        ft = await self._probe("first_team", duel.first_team_to_act(), None, 0.5)
        st.first_team = ft if isinstance(ft, int) and not isinstance(ft, bool) and 0 <= ft < 16 else None
        execute = st.phase in EXEC_PHASES
        if execute:
            st.global_sig = await self._global_sig(duel)
        parts = await self._probe("participants", duel.participant_list(), [], 1.5) or []
        fighters = []
        for p in parts[:16]:
            oid = await _safe(p.owner_id_full(), None, 0.5)
            key = str(oid) if oid is not None else f"slot{len(fighters)}"
            hp = await self._probe("hp", p.player_health(), None, 0.5)
            mx = await self._probe("max_hp", p.max_player_health(), None, 0.5)
            pips = None
            pc = await self._probe("pips", p.pip_count(), None, 0.5)
            if pc is not None:
                vals = [await _safe(getattr(pc, g)(), None, 0.5) for g in ("generic_pips", "power_pips", "shadow_pips")]
                if all(isinstance(v, int) for v in vals):
                    pips = sum(vals)
                else:
                    self._note("pips", None)                # the pip counters themselves are unreadable
            team = await self._probe("team", p.team_id(), -1, 0.5)
            me = oid is not None and oid == self._me_id
            f = Fighter(key, int(team) if isinstance(team, int) else -1,
                        hp if isinstance(hp, int) else None, mx if isinstance(mx, int) else None, pips, me)
            stun = await self._probe("stunned", p.stunned(), 0, 0.5)
            f.stunned = isinstance(stun, int) and 0 < stun < 100
            if key not in self._seat:
                seat = await self._probe("seat", p.subcircle(), None, 0.5)
                self._seat[key] = seat if isinstance(seat, int) and 0 <= seat < 32 else None
            f.seat = self._seat[key]
            if execute:                                     # effects only matter while spells resolve
                f.effects = await self._effects(client, p)
            fighters.append(f)
        await self._positions(client, [f.key for f in fighters if not f.me and not f.key.startswith("slot")])
        for f in fighters:
            f.pos = me_pos if f.me else self._pos.get(f.key)
        if any(not f.me and not f.key.startswith("slot") for f in fighters):
            self._note("positions", sum(1 for f in fighters if not f.me and f.pos is not None))
        st.fighters = fighters
        return st
