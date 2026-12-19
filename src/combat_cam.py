"""Combat Cam (v1.2.5): smooth 60-120 Hz spectator camera + dynamic cinematic direction for duels.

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

Everything above the sinks is pure and unit-tested (tests/test_v125_features.py)."""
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
    "orbit": {"events": False, "shake": 0.0, "plan_speed": 1.0, "wide_speed": 1.0, "breathe_r": 0.06,
              "breathe_h": 0.12, "pos": 2.2, "aim": 2.8},
    "cinematic": {"events": True, "shake": 1.0, "plan_speed": 0.5, "wide_speed": 0.8, "breathe_r": 0.07,
                  "breathe_h": 0.14, "pos": 2.4, "aim": 3.0, "cast_time": 1.4, "anim_time": 3.2, "hang": 0.9,
                  "cast_dist": (430.0, 270.0), "cast_h": 75.0, "cast_aim": 120.0, "anim_scale": 1.0,
                  "impact_dist": 360.0, "whip": 1.0, "omega_mult": 1.0},
    "extreme": {"events": True, "shake": 1.5, "plan_speed": 0.7, "wide_speed": 1.1, "breathe_r": 0.10,
                "breathe_h": 0.20, "pos": 3.0, "aim": 3.8, "cast_time": 1.1, "anim_time": 2.6, "hang": 1.1,
                "cast_dist": (360.0, 200.0), "cast_h": 45.0, "cast_aim": 150.0, "anim_scale": 1.35,
                "impact_dist": 300.0, "whip": 1.5, "omega_mult": 1.35},
}


def sanitize_cam_cfg(d) -> dict:
    """{preset, shake, hz} from settings / GUI: unknown keys dropped, values clamped (hz -> nearest choice)."""
    out: dict = {}
    if not isinstance(d, dict):
        return out
    p = d.get("preset")
    if isinstance(p, str) and p in PRESETS:
        out["preset"] = p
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
    cfg = {"preset": DEFAULT_PRESET, "shake": DEFAULT_SHAKE, "hz": DEFAULT_HZ}
    cfg.update(sanitize_cam_cfg({"preset": get("combat_cam_preset"), "shake": get("combat_cam_shake"),
                                 "hz": get("combat_cam_hz")}))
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
def clamp_safe(pos, aim, center, floor_z: float, obstacles=()) -> tuple[float, float, float]:
    """Keep the camera above the arena floor, inside SAFE_MAX_RADIUS of the duel centre, out of the duelists' models and
    never right on top of its aim point."""
    x, y, z = (float(v) for v in pos)
    z = max(z, floor_z + MIN_CLEARANCE)
    if center is not None:
        dx, dy = x - center[0], y - center[1]
        d = math.hypot(dx, dy)
        if d > SAFE_MAX_RADIUS:
            x, y = center[0] + dx / d * SAFE_MAX_RADIUS, center[1] + dy / d * SAFE_MAX_RADIUS
    for o in obstacles or ():
        if o is None:
            continue
        ox, oy, oz = o
        if z >= oz + MODEL_HEIGHT:
            continue
        dx, dy = x - ox, y - oy
        d = math.hypot(dx, dy)
        if d < MODEL_CLEARANCE:
            if center is not None:
                ux, uy = _norm2(dx, dy, _norm2(ox - center[0], oy - center[1]))
            else:
                ux, uy = _norm2(dx, dy)
            x, y = ox + ux * MODEL_CLEARANCE, oy + uy * MODEL_CLEARANCE
    if aim is not None and math.hypot(x - aim[0], y - aim[1]) < MIN_AIM_DIST and abs(z - aim[2]) < MIN_AIM_DIST:
        z = aim[2] + MIN_AIM_DIST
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


@dataclass
class DuelState:
    phase: str = ""                             # DuelPhase name: planning, execution, victory, ended, ...
    round: int = 0
    center: Optional[tuple] = None              # duel circle position (Duel +148), None when not believable
    fighters: list = field(default_factory=list)
    ts: float = 0.0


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


class CinematicCombatDirector:
    """State machine of the shots. Fed `observe(DuelState)` by the poller (via the rig) and ticked every frame:

        planning (slow crane-breathing orbit) --pips spent--> cast (low heroic dolly-in on the caster)
        cast --cast_time--> animation (crane rise | S / figure-8 | grazing fly-by, never the same twice in a row)
        any --HP drop--> impact (soft whip to the target, shake, short hang) --hang--> wide / planning
        victory / ended --> finale (ascending spiral) --FINALE_TIME--> done

    Preset "orbit" never leaves the breathing orbit (no events, no shake)."""

    IDLE, PLANNING, WIDE, CAST, ANIMATION, IMPACT, FINALE = (
        "idle", "planning", "wide", "cast", "animation", "impact", "finale")
    VARIANTS = ("crane", "figure8", "flyby")

    def __init__(self, preset: str = DEFAULT_PRESET, seed: Optional[int] = None):
        self.preset = preset if preset in PRESETS else DEFAULT_PRESET
        self.shot = self.IDLE
        self.since = 0.0
        self.subject: Optional[str] = None             # caster (cast / animation) or hit participant (impact)
        self.target: Optional[str] = None              # guessed target of the animation
        self.kind = ""                                 # impact kind: hit | heal
        self.pct = 0.0
        self.variant = ""
        self.side = 1.0
        self.turns = 0
        self.phase = ""
        self.fighters: dict[str, Fighter] = {}
        self._prev: dict = {}
        self._queued_cast: Optional[str] = None
        self.done = False
        self.history: list[str] = []                   # shot names entered (tests / logs)
        self._rng = random.Random(seed)
        self._enter_cam = None                         # camera position when the current shot started
        self.finale_angle = 0.0
        self._now = 0.0                                # last clock value seen (same clock as the caller's `now`)

    @property
    def tuning(self) -> dict:
        return PRESET_TUNING[self.preset]

    def set_preset(self, name: str):
        if name in PRESETS and name != self.preset:
            self.preset = name
            if not self.tuning["events"] and self.shot in (self.CAST, self.ANIMATION, self.IMPACT, self.WIDE):
                self._enter(self.PLANNING, self._now)

    def _enter(self, shot: str, now: float, cam=None):
        self._now = now
        if shot != self.shot:
            self.history.append(shot)
            if len(self.history) > 64:
                del self.history[:32]
        self.shot, self.since = shot, now
        self._enter_cam = cam

    def _orbit_shot(self) -> str:
        return self.WIDE if self.phase in EXEC_PHASES and self.tuning["events"] else self.PLANNING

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
        options = [v for v in self.VARIANTS if v != self.variant]
        return self._rng.choice(options)

    def _start_cast(self, key: str, now: float, cam=None):
        self.turns += 1
        self.side = -self.side
        self.subject, self.target = key, self._guess_target(key)
        self._queued_cast = None
        self._enter(self.CAST, now, cam)

    def observe(self, state: Optional[DuelState], now: float, cam=None) -> list[dict]:
        """New poll. Returns the events found (the rig sizes the shake from the 'hit' ones)."""
        if state is None:
            return []
        self._now = now
        fighters = list(state.fighters or [])
        events = detect_events(self._prev, fighters, state.phase) if self._prev else []
        self._prev = {f.key: (f.hp, f.max_hp, f.pips) for f in fighters}
        self.fighters = {f.key: f for f in fighters}
        self.phase = state.phase or ""
        if self.phase in END_PHASES:
            if self.shot != self.FINALE:
                self._enter(self.FINALE, now, cam)
            return events
        if self.shot == self.FINALE:                   # a new duel right after the last one
            self.done = False
            self._prev = {f.key: (f.hp, f.max_hp, f.pips) for f in fighters}
            self._enter(self.PLANNING, now, cam)
            return []
        if self.shot == self.IDLE:
            self._enter(self._orbit_shot(), now, cam)
        if not self.tuning["events"]:
            if self.shot != self.PLANNING:
                self._enter(self.PLANNING, now, cam)
            return events
        hits = [e for e in events if e["kind"] == "hit"]
        heals = [e for e in events if e["kind"] == "heal"]
        casts = [e for e in events if e["kind"] == "cast"]
        if hits:
            big = max(hits, key=lambda e: e["pct"])
            if self.shot == self.IMPACT and self.kind == "hit" and now - self.since < 0.35:
                self.pct = max(self.pct, big["pct"])             # multi-hit / AoE: no whip back and forth
            else:
                self.subject, self.kind, self.pct = big["key"], "hit", big["pct"]
                self._enter(self.IMPACT, now, cam)
            if casts:
                self._queued_cast = casts[0]["key"]
        elif casts:
            key = casts[0]["key"]
            if self.shot == self.IMPACT and now - self.since < self.tuning["hang"] * 0.5:
                self._queued_cast = key                             # let the hit breathe first
            else:
                self._start_cast(key, now, cam)
        elif heals and self.shot in (self.WIDE, self.ANIMATION):
            big = max(heals, key=lambda e: e["pct"])
            self.subject, self.kind, self.pct = big["key"], "heal", big["pct"]
            self._enter(self.IMPACT, now, cam)
        elif self.shot in (self.PLANNING, self.WIDE) and self.shot != self._orbit_shot():
            self._enter(self._orbit_shot(), now, cam)
        return events

    def update(self, now: float, cam=None):
        """Timers: cast -> animation -> wide, impact hang -> wide / queued cast, finale -> done."""
        self._now = now
        t = now - self.since
        tu = self.tuning
        if self.shot == self.CAST and t >= tu.get("cast_time", 1.4):
            self.variant = self._next_variant()
            self._enter(self.ANIMATION, now, cam)
        elif self.shot == self.ANIMATION and t >= tu.get("anim_time", 3.0):
            self._enter(self._orbit_shot(), now, cam)
        elif self.shot == self.IMPACT and t >= tu.get("hang", 0.9) + (0.6 if self.kind == "hit" else 0.3):
            if self._queued_cast and self._queued_cast in self.fighters:
                self._start_cast(self._queued_cast, now, cam)
            else:
                self._enter(self._orbit_shot(), now, cam)
        elif self.shot == self.FINALE and t >= FINALE_TIME:
            self.done = True

    # ---- framing ----
    def omegas(self) -> tuple[float, float]:
        tu = self.tuning
        m = tu.get("omega_mult", 1.0)
        if self.shot == self.CAST:
            return 3.2 * m, 4.0 * m
        if self.shot == self.ANIMATION:
            return 3.0 * m, 3.6 * m
        if self.shot == self.IMPACT:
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

    def framing(self, now: float, geo: Geometry, angle: float) -> tuple[tuple, tuple]:
        """(camera target, aim target) for the current shot; `angle` = the orbit angle (rad) for orbit shots."""
        tu = self.tuning
        C, F = geo.center, geo.floor
        R, H, lift = geo.radius, geo.height, geo.lift
        t = now - self.since
        if self.shot in (self.IDLE, self.PLANNING, self.WIDE):
            br, bh = tu["breathe_r"], tu["breathe_h"]
            r = R * (1.0 + br * math.sin(math.tau * now / 9.0))
            h = H * (1.0 + bh * math.sin(math.tau * now / 7.0 + 1.3))
            if self.shot == self.WIDE:
                r, h = r * 1.1, h * 1.05
            return ((C[0] + r * math.sin(angle), C[1] + r * math.cos(angle), C[2] + h), (C[0], C[1], C[2] + lift))
        if self.shot == self.CAST:
            S = self._pos(geo, self.subject)
            u = ease(t / tu["cast_time"])
            v = _rot2(_norm2(C[0] - S[0], C[1] - S[1]), math.radians(24.0) * self.side)
            dist = tu["cast_dist"][0] + (tu["cast_dist"][1] - tu["cast_dist"][0]) * u
            return ((S[0] + v[0] * dist, S[1] + v[1] * dist, F + tu["cast_h"]), (S[0], S[1], S[2] + tu["cast_aim"]))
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
            T = self._pos(geo, self.subject)
            v = _rot2(_norm2(C[0] - T[0], C[1] - T[1]), math.radians(20.0) * self.side)
            me = bool(self.fighters.get(self.subject).me) if self.subject in self.fighters else False
            heavy_me = me and self.kind == "hit" and self.pct >= 0.2           # dramatic close-up on our wizard
            dist = 240.0 if heavy_me else tu["impact_dist"]
            z = F + (115.0 if heavy_me else 170.0)
            return ((T[0] + v[0] * dist, T[1] + v[1] * dist, z), (T[0], T[1], T[2] + 95.0))
        # FINALE: ascending spiral
        u = ease(t / FINALE_TIME)
        a = self.finale_angle + 0.9 * t
        r = R * (1.0 + 0.35 * u)
        h = H * (1.0 + 0.9 * u)
        return ((C[0] + r * math.sin(a), C[1] + r * math.cos(a), C[2] + h), (C[0], C[1], C[2] + lift + 60.0 * u))


# ---------------------------------------------------------------------------------------------------- rig
class CameraRig:
    """Director + springs + angle smoothing + shake + safety, one `frame(now, dt)` per motion tick (pure, no I/O)."""

    def __init__(self, orbit_state, preset: str = DEFAULT_PRESET, shake: float = DEFAULT_SHAKE,
                 seed: Optional[int] = None):
        self.orbit = orbit_state
        self.director = CinematicCombatDirector(preset, seed=seed)
        self.shake = CameraShake()
        self.intensity = float(shake)
        self.state: Optional[DuelState] = None
        self.fallback_center: Optional[tuple] = None
        self.pos_spring: Optional[Spring3] = None
        self.aim_spring: Optional[Spring3] = None
        self.yaw: Optional[float] = None
        self.pitch: Optional[float] = None
        self._last_shot = ""
        self.last_pose: Optional[Pose] = None
        self.geo: Optional[Geometry] = None

    def configure(self, preset=None, shake=None):
        if preset is not None:
            self.director.set_preset(preset)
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
        if gain > 0 and self.director.tuning["events"]:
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

    def frame(self, now: float, dt: float) -> Optional[Pose]:
        dt = min(MAX_DT, max(0.0, dt))
        geo = self.geo = self.geometry()
        if geo is None:
            return None
        d = self.director
        d.update(now, tuple(self.pos_spring.pos) if self.pos_spring else None)
        if d.shot != self._last_shot:
            if d.shot in (d.PLANNING, d.WIDE, d.IDLE) and self.pos_spring is not None:
                p = self.pos_spring.pos                       # re-enter the orbit where the camera is: no swing across
                self.orbit.angle = math.atan2(p[0] - geo.center[0], p[1] - geo.center[1]) % math.tau
            if d.shot == d.FINALE and self.pos_spring is not None:
                p = self.pos_spring.pos
                d.finale_angle = math.atan2(p[0] - geo.center[0], p[1] - geo.center[1])
            self._last_shot = d.shot
        w = self.orbit.angular_speed() * d.speed_factor()
        if w:
            self.orbit.angle = (self.orbit.angle + w * dt) % math.tau
        if getattr(self.orbit, "targets", None) and hasattr(self.orbit, "step_targets"):
            self.orbit.step_targets(dt)                         # preset glide (radius / height / lift)
        cam_t, aim_t = d.framing(now, geo, self.orbit.angle)
        obstacles = [p for k, p in geo.positions.items()]
        cam_t = clamp_safe(cam_t, aim_t, geo.center, geo.floor, obstacles)
        wp, wa = d.omegas()
        if self.pos_spring is None:
            self.pos_spring, self.aim_spring = Spring3(cam_t), Spring3(aim_t)
        else:
            self.pos_spring.step(cam_t, wp, dt)
            self.aim_spring.step(aim_t, wa, dt)
        cam = clamp_safe(self.pos_spring.pos, self.aim_spring.pos, geo.center, geo.floor, obstacles)
        if tuple(cam) != tuple(self.pos_spring.pos):
            self.pos_spring.pos = list(cam)                     # stay outside, do not push into the wall each frame
        aim = tuple(self.aim_spring.pos)
        yaw_t, pitch_t = look_at(cam, aim)
        if self.yaw is None:
            self.yaw, self.pitch = yaw_t, pitch_t
        else:
            self.yaw = damp_angle(self.yaw, yaw_t, ORIENT_STIFFNESS, dt)
            self.pitch = damp(self.pitch, pitch_t, ORIENT_STIFFNESS, dt)
        sx, sy, sz, syaw, spitch = self.shake.sample(now)
        if sx or sy or sz:                                      # the shake never pushes into the floor / a model
            x, y, z = clamp_safe((cam[0] + sx, cam[1] + sy, cam[2] + sz), aim, geo.center, geo.floor, obstacles)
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
        self._w(self.ctl_addr + self.POSE_OFFSET,
                struct.pack("<6f", pose.x, pose.y, pose.z, pose.pitch, pose.roll, pose.yaw))
        if self.view_addr and self.base:
            from src.erebus_core.utils import Orient
            m = self._mat(self.base, Orient(pose.pitch, pose.roll, pose.yaw))
            self._w(self.view_addr + self.VIEW_OFFSET, struct.pack("<9f", *m))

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
def precise_wait(target: float, clock=time.perf_counter, sleep=time.sleep, stop: Optional[threading.Event] = None):
    """Sleep until `target` (clock seconds): coarse sleep, then a short yield-spin for the last ~1.5 ms."""
    while stop is None or not stop.is_set():
        rem = target - clock()
        if rem <= 0:
            return
        sleep(rem - 0.0015 if rem > 0.002 else 0)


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

    def _run(self):
        clock = self._clock
        last = clock()
        nxt = last
        while not self._stop.is_set():
            now = clock()
            dt, last = now - last, now
            try:
                self.step(now, dt)
            except Exception as e:                       # a bug must not leave a dead camera thread spinning
                if not self._err_logged:
                    self._err_logged = True
                    logger.warning(f"[combat-cam] frame failed: {type(e).__name__}: {e}")
            if self.rig.director.done:
                break
            period = 1.0 / self.hz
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

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._client = None
        self._addr = 0
        self._addr_at = -math.inf
        self._me_id = None
        self._pos: dict = {}
        self._pos_at = -math.inf

    def _reset(self, client):
        self._client, self._addr, self._addr_at, self._me_id = client, 0, -math.inf, None
        self._pos, self._pos_at = {}, -math.inf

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
            if me_pos is not None:
                st.fighters = [Fighter("me", me=True, pos=me_pos)]
            return st
        ph = await _safe(duel.duel_phase(), None)
        if ph is None:
            self._addr = 0                                  # stale duel object: re-resolve on the next poll
            return st
        st.phase = getattr(ph, "name", str(ph))
        st.round = int(await _safe(duel.round_num(), 0) or 0)
        center = _xyz(await _safe(duel.position(), None))
        if center is not None and me_pos is not None and math.hypot(center[0] - me_pos[0], center[1] - me_pos[1]) > 2500:
            center = None                                   # not this duel's circle: use the participants instead
        st.center = center
        parts = await _safe(duel.participant_list(), [], 1.5) or []
        fighters = []
        for p in parts[:16]:
            oid = await _safe(p.owner_id_full(), None, 0.5)
            key = str(oid) if oid is not None else f"slot{len(fighters)}"
            hp = await _safe(p.player_health(), None, 0.5)
            mx = await _safe(p.max_player_health(), None, 0.5)
            pips = None
            pc = await _safe(p.pip_count(), None, 0.5)
            if pc is not None:
                vals = [await _safe(getattr(pc, g)(), None, 0.5) for g in ("generic_pips", "power_pips", "shadow_pips")]
                if all(isinstance(v, int) for v in vals):
                    pips = sum(vals)
            team = await _safe(p.team_id(), -1, 0.5)
            me = oid is not None and oid == self._me_id
            fighters.append(Fighter(key, int(team) if isinstance(team, int) else -1,
                                    hp if isinstance(hp, int) else None, mx if isinstance(mx, int) else None, pips, me))
        await self._positions(client, [f.key for f in fighters if not f.me and not f.key.startswith("slot")])
        for f in fighters:
            f.pos = me_pos if f.me else self._pos.get(f.key)
        st.fighters = fighters
        return st
