"""Combat Orbit Cam ("Arena view"): the free camera sits above and behind the duel circle, looks down at its centre and
orbits it through 360 degrees (auto-rotate or manual angle), with adjustable radius and height.

Pure math (`OrbitState`, `pose_for`, `circle_center`) is separate from the runner (`CombatOrbit`) so it can be tested
without a game. The runner rides on `FreecamController`: it enables freecam if needed and, on stop, hands back the
standard elastic camera through the same controller (so the movement unpatch / is_freecam reset stay in one place)."""
from __future__ import annotations

import asyncio
import math
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Iterable, Optional

from loguru import logger

from src.teleport_math import calculate_pitch, calculate_yaw

MIN_RADIUS, MAX_RADIUS = 200.0, 4000.0
MIN_HEIGHT, MAX_HEIGHT = 100.0, 4000.0
DEFAULT_RADIUS, DEFAULT_HEIGHT = 900.0, 700.0
DEFAULT_SPEED_DEG = 12.0                 # auto-rotate, degrees / second
MIN_LIFT, MAX_LIFT = -200.0, 600.0       # aim point above the circle centre (Low Hero looks up at the duelists)
BLEND_RATE = 3.5                         # 1/s: preset changes glide instead of snapping (~95% after 0.85 s)

# Cinematic presets: radius / height / aim lift / auto-rotate speed. "free" leaves the freecam to the user.
PRESETS: dict[str, dict] = {
    "arena":   {"radius": 900.0, "height": 700.0, "lift": 0.0, "speed": 12.0, "auto_rotate": True},
    "topdown": {"radius": 200.0, "height": 2200.0, "lift": 0.0, "speed": 0.0, "auto_rotate": False},
    "lowhero": {"radius": 650.0, "height": 110.0, "lift": 230.0, "speed": 6.0, "auto_rotate": True},
    "free":    {},
}
TICK = 0.02
CENTER_EVERY = 1.5
MAX_FAILS = 25
COORD_LIMIT = 1e6


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _sane(v) -> bool:
    return isinstance(v, (int, float)) and math.isfinite(v) and abs(v) < COORD_LIMIT


@dataclass
class _P:
    x: float
    y: float
    z: float


def circle_center(points: Iterable, fallback=None):
    """Mean of the readable participant positions (objects with .x/.y/.z); `fallback` (the player) when fewer than two are
    believable or any of them lies absurdly far from the others (a stale read must not drag the camera away)."""
    pts = [p for p in points if p is not None and all(_sane(getattr(p, a, None)) for a in "xyz")]
    if len(pts) < 2:
        return fallback
    n = len(pts)
    cx, cy, cz = (sum(getattr(p, a) for p in pts) / n for a in "xyz")
    if any(math.hypot(p.x - cx, p.y - cy) > 3000 for p in pts):
        return fallback
    return _P(cx, cy, cz)


@dataclass
class OrbitState:
    angle: float = 0.0                    # radians, 0 = camera on the +Y side of the centre
    radius: float = DEFAULT_RADIUS        # horizontal distance to the centre
    height: float = DEFAULT_HEIGHT        # above the centre
    speed_deg: float = DEFAULT_SPEED_DEG  # auto-rotate (deg/s)
    auto_rotate: bool = True
    lift: float = 0.0                     # aim point height above the centre
    preset: str = ""
    targets: dict = field(default_factory=dict)   # radius / height / lift the state glides to (preset change)
    reverse: bool = False                 # v1.1.3: clockwise instead of counter-clockwise

    def __post_init__(self):
        self.radius = _clamp(float(self.radius), MIN_RADIUS, MAX_RADIUS)
        self.height = _clamp(float(self.height), MIN_HEIGHT, MAX_HEIGHT)
        self.lift = _clamp(float(self.lift), MIN_LIFT, MAX_LIFT)
        self.angle = float(self.angle) % math.tau

    def angular_speed(self) -> float:
        """Signed rotation speed in rad/s actually applied (0 = fixed framing)."""
        if not self.auto_rotate:
            return 0.0
        return math.radians(self.speed_deg) * (-1.0 if self.reverse else 1.0)

    def step(self, dt: float):
        w = self.angular_speed()
        if w:
            self.angle = (self.angle + w * dt) % math.tau
        if self.targets and dt > 0:
            k = 1.0 - math.exp(-BLEND_RATE * dt)
            for name, goal in list(self.targets.items()):
                cur = getattr(self, name)
                nxt = cur + (goal - cur) * k
                if abs(goal - nxt) < 0.5:
                    nxt = goal
                    del self.targets[name]
                setattr(self, name, nxt)

    def apply_preset(self, name: str, *, snap: bool = False) -> bool:
        """Glide to a cinematic preset (unknown -> False). 'free' only stops the auto rotation."""
        cfg = PRESETS.get(name)
        if cfg is None:
            return False
        self.preset = name
        if not cfg:
            self.auto_rotate = False
            self.targets.clear()
            return True
        goals = {"radius": _clamp(cfg["radius"], MIN_RADIUS, MAX_RADIUS),
                 "height": _clamp(cfg["height"], MIN_HEIGHT, MAX_HEIGHT),
                 "lift": _clamp(cfg["lift"], MIN_LIFT, MAX_LIFT)}
        if snap:
            for k, v in goals.items():
                setattr(self, k, v)
            self.targets.clear()
        else:
            self.targets.update(goals)
        self.speed_deg = float(cfg["speed"])
        self.auto_rotate = bool(cfg["auto_rotate"])
        return True

    def set_angle_deg(self, deg: float):
        self.angle = math.radians(float(deg)) % math.tau

    def nudge(self, d_angle_deg: float = 0.0, d_radius: float = 0.0, d_height: float = 0.0):
        self.angle = (self.angle + math.radians(d_angle_deg)) % math.tau
        self.radius = _clamp(self.radius + d_radius, MIN_RADIUS, MAX_RADIUS)
        self.height = _clamp(self.height + d_height, MIN_HEIGHT, MAX_HEIGHT)

    def configure(self, cfg: dict):
        """Apply a GUI settings dict (radius / height / angle / speed / auto_rotate); unknown or invalid values are ignored."""
        for key, fn in (("radius", lambda v: setattr(self, "radius", _clamp(float(v), MIN_RADIUS, MAX_RADIUS))),
                        ("height", lambda v: setattr(self, "height", _clamp(float(v), MIN_HEIGHT, MAX_HEIGHT))),
                        ("angle", lambda v: self.set_angle_deg(v)),
                        ("lift", lambda v: setattr(self, "lift", _clamp(float(v), MIN_LIFT, MAX_LIFT))),
                        ("speed", lambda v: setattr(self, "speed_deg", _clamp(float(v), -180.0, 180.0))),
                        ("reverse", lambda v: setattr(self, "reverse", bool(v))),
                        ("auto_rotate", lambda v: setattr(self, "auto_rotate", bool(v)))):
            if key in cfg:
                try:
                    fn(cfg[key])
                    self.targets.pop(key, None)            # a live slider wins over a running preset glide
                except (TypeError, ValueError):
                    pass


def pose_for(center, state: OrbitState):
    """(x, y, z, yaw, pitch): camera position on the orbit circle and the orientation that looks at `center`."""
    x = center.x + state.radius * math.sin(state.angle)
    y = center.y + state.radius * math.cos(state.angle)
    z = center.z + state.height
    cam = _P(x, y, z)
    aim = _P(center.x, center.y, center.z + getattr(state, "lift", 0.0))
    return x, y, z, calculate_yaw(cam, aim), calculate_pitch(cam, aim)


class CombatOrbit:
    """Runs the orbit on the freecam client. All game access is injected:
    get_camera(client) -> free camera controller (write_position / update_orientation / roll)
    get_center(client) -> centre of the duel circle (or None)"""

    def __init__(self, *, freecam, get_camera: Callable[[object], Awaitable], get_center: Callable[[object], Awaitable],
                 in_battle: Optional[Callable[[object], Awaitable[bool]]] = None, notify: Callable[[bool], None] = lambda on: None,
                 state: Optional[OrbitState] = None, auto_off: bool = False, make_orient: Optional[Callable] = None):
        self.freecam, self._get_camera, self._get_center = freecam, get_camera, get_center
        self._in_battle, self._notify = in_battle, notify
        self.state = state or OrbitState()
        self.auto_off = auto_off
        self.on = False
        self._owns_freecam = False
        self._task: Optional[asyncio.Task] = None
        self._make_orient = make_orient
        self.center = None
        self.last_pose: Optional[tuple] = None

    def radar_info(self) -> Optional[dict]:
        """Orbit circle + camera position for the Radar overlay (v1.1.3), None while the orbit is off."""
        return radar_info(self.on, self.center, self.state, self.last_pose)

    def configure(self, cfg: dict):
        self.state.configure(cfg)
        if "auto_off" in cfg:
            self.auto_off = bool(cfg["auto_off"])

    async def toggle(self, source: str = "gui") -> bool:
        return await (self.stop(source) if self.on else self.start(source))

    async def apply_preset(self, name: str, source: str = "gui") -> bool:
        """Cinematic preset in one click: starts the orbit if needed and glides to the preset. 'free' stops the
        orbit but keeps the freecam on, so the user can fly from where the orbit left the camera."""
        if not self.state.apply_preset(name, snap=not self.on):
            logger.warning(f"[orbit] unknown preset {name!r}")
            return self.on
        if name == "free":
            if self.on:
                await self.stop(f"{source}-free", restore=False)
            logger.info("[orbit] preset free: freecam left to the user")
            return False
        logger.info(f"[orbit] preset {name}")
        return await self.start(f"{source}-{name}")

    async def set_auto_orbit(self, on: bool, source: str = "gui") -> bool:
        """Auto-Orbit: slow 360 degrees rotation around the circle. Off always hands back the elastic camera, even
        when the freecam was already on before the orbit started."""
        if on:
            self.state.auto_rotate = True
            if not self.state.speed_deg:
                self.state.speed_deg = DEFAULT_SPEED_DEG
            return await self.start(f"{source}-auto")
        self.state.auto_rotate = False
        await self.stop(f"{source}-auto", restore=True)
        if self.freecam.on:
            await self.freecam.toggle(f"orbit-{source}-auto-off")     # FreecamController restores ElasticCamController
        return False

    async def start(self, source: str = "gui") -> bool:
        if self.on:
            return True
        self._owns_freecam = False
        if not self.freecam.on:
            await self.freecam.toggle(f"orbit-{source}")
            if not self.freecam.on:
                logger.info("[orbit] freecam could not be enabled; orbit stays off")
                self._notify(False)
                return False
            self._owns_freecam = True
        self.on = True
        self._task = asyncio.ensure_future(self._loop())
        logger.info(f"[orbit] ON (radius={self.state.radius:.0f} height={self.state.height:.0f})")
        self._notify(True)
        return True

    async def stop(self, source: str = "gui", *, restore: bool = True) -> bool:
        was_on = self.on
        self.on = False
        task, self._task = self._task, None
        if task is not None and task is not asyncio.current_task():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        if restore and self._owns_freecam and self.freecam.on:
            await self.freecam.toggle(f"orbit-{source}-off")           # elastic camera is restored by the freecam controller
        self._owns_freecam = False
        if was_on:
            logger.info("[orbit] OFF")
        self._notify(False)
        return False

    async def _refresh_center(self, client):
        try:
            c = await self._get_center(client)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.debug(f"[orbit] center unreadable: {type(e).__name__}: {e}")
            c = None
        if c is not None and all(_sane(getattr(c, a, None)) for a in "xyz"):
            self.center = c

    async def tick(self, client, dt: float):
        """One frame: advance the angle, write position + orientation. Raises on camera write errors."""
        self.state.step(dt)
        if self.center is None:
            return False
        x, y, z, yaw, pitch = pose_for(self.center, self.state)
        self.last_pose = (x, y, z)
        cam = await self._get_camera(client)
        from src.erebus_core import XYZ, Orient
        await cam.write_position(XYZ(x, y, z))
        roll = 0.0
        await cam.update_orientation((self._make_orient or Orient)(pitch, roll, yaw))
        return True

    async def _loop(self):
        fails, last_center, loop = 0, -1e9, asyncio.get_running_loop()
        last = loop.time()
        try:
            while self.on:
                await asyncio.sleep(TICK)
                now = loop.time()
                dt, last = now - last, now
                client = self.freecam.client
                if not self.freecam.on or client is None:                  # freecam was switched off from the UI / F1
                    break
                if now - last_center >= CENTER_EVERY:
                    last_center = now
                    await self._refresh_center(client)
                    if self.auto_off and self._in_battle is not None:
                        try:
                            if not await self._in_battle(client):
                                logger.info("[orbit] duel ended: leaving the arena view")
                                break
                        except asyncio.CancelledError:
                            raise
                        except Exception:
                            pass
                try:
                    await self.tick(client, dt)
                    fails = 0
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    fails += 1
                    if fails == 1:
                        logger.warning(f"[orbit] camera write failed: {type(e).__name__}: {e}")
                    if fails >= MAX_FAILS:
                        logger.warning("[orbit] too many camera write failures: stopping")
                        break
        except asyncio.CancelledError:
            return
        # natural end (not via stop()): hand the camera back
        if self.on:
            self._task = None
            await self.stop("auto")


# ====================================================================== v1.1.3: preferences, radar overlay, combat mode
PREF_KEYS = ("radius", "height", "speed", "reverse")
MIN_SPEED, MAX_SPEED = 0.0, 60.0                 # GUI slider: 0 = fixed framing; the direction is the `reverse` flag


def sanitize_prefs(d) -> dict:
    """Saved orbit preferences (`orbit_prefs` setting) -> clean dict; unknown keys / bad values are dropped."""
    out: dict = {}
    if not isinstance(d, dict):
        return out
    for key, lo, hi in (("radius", MIN_RADIUS, MAX_RADIUS), ("height", MIN_HEIGHT, MAX_HEIGHT),
                        ("speed", MIN_SPEED, MAX_SPEED)):
        try:
            v = float(d[key])
        except (KeyError, TypeError, ValueError):
            continue
        if math.isfinite(v):
            out[key] = round(_clamp(v, lo, hi), 1)
    if "reverse" in d:
        out["reverse"] = bool(d["reverse"])
    return out


def prefs_of(state: OrbitState) -> dict:
    return {"radius": round(state.radius, 1), "height": round(state.height, 1),
            "speed": round(_clamp(abs(state.speed_deg), MIN_SPEED, MAX_SPEED), 1), "reverse": bool(state.reverse)}


def radar_info(on: bool, center, state: OrbitState, cam_pos=None) -> Optional[dict]:
    """{cx, cy, cz, radius, x, y, angle}: duel centre, orbit circle and camera ground position for the Radar."""
    if not on or center is None or not all(_sane(getattr(center, a, None)) for a in "xyz"):
        return None
    if cam_pos is None:
        x, y, _z, _yaw, _pitch = pose_for(center, state)
    else:
        x, y = float(cam_pos[0]), float(cam_pos[1])
    return {"cx": float(center.x), "cy": float(center.y), "cz": float(center.z), "radius": float(state.radius),
            "x": x, "y": y, "angle": round(math.degrees(state.angle) % 360.0, 1)}


COMBAT_MODES = ("free", "spectator")             # Camera page: Free freecam (normal) | Spectator orbit (arena view)


class CombatCamGuard:
    """Pure rules of the in-combat freecam mode selector.

    * the mode can be picked only while the selected client is in a duel (`request` refuses otherwise);
    * `observe` is fed the selected client every poll and answers "stop" when a running Spectator orbit must end:
      duel over, zone change, another client selected or the client gone. The mode then falls back to "free"."""

    def __init__(self):
        self.mode = "free"
        self.in_battle = False
        self.client = ""
        self.zone = ""

    def can_select(self) -> bool:
        return self.in_battle

    def request(self, mode: str) -> bool:
        if mode not in COMBAT_MODES or not self.in_battle:
            return False
        self.mode = mode
        return True

    def observe(self, *, client: str, in_battle: bool, zone: str) -> str:
        stop = self.mode == "spectator" and (
            not in_battle or not client or client != self.client or bool(self.zone and zone and zone != self.zone))
        if stop or not in_battle:
            self.mode = "free"
        self.in_battle, self.client, self.zone = bool(in_battle), client or "", zone or ""
        return "stop" if stop else ""

    def status(self, orbit_on: bool) -> dict:
        return {"in_battle": self.in_battle, "client": self.client, "mode": self.mode, "orbit": bool(orbit_on),
                "can_select": self.can_select()}


class CombatCamWatcher:
    """Runs `CombatCamGuard` on the backend: polls the selected client (in_battle / zone), starts the Spectator orbit on
    request and stops it - handing back the normal camera - as soon as the duel ends or the client changes zone /
    selection. Every change is reported with `notify(status)` (CombatCamStatus)."""

    def __init__(self, *, orbit: "CombatOrbit", get_client: Callable[[], object],
                 in_battle: Callable[[object], Awaitable[bool]], zone_of: Callable[[object], Awaitable[str]],
                 notify: Callable[[dict], None], key_of: Optional[Callable[[object], str]] = None,
                 interval: float = 0.75):
        if key_of is None:
            from src.multi_sync import client_key as key_of       # same client identity as the Sync Bar
        self.orbit, self._client, self._in_battle, self._zone = orbit, get_client, in_battle, zone_of
        self._notify, self._key, self.interval = notify, key_of, interval
        self.guard = CombatCamGuard()
        self._last: Optional[dict] = None
        self._busy = False
        self.task: Optional[asyncio.Task] = None

    async def _read(self):
        c = self._client()
        if c is None:
            return "", False, ""
        try:
            fight = bool(await asyncio.wait_for(self._in_battle(c), 2.0))
        except asyncio.CancelledError:
            raise
        except Exception:
            fight = False                       # unknown = no orbit (the camera is never left stuck)
        try:
            zone = await asyncio.wait_for(self._zone(c), 2.0) or ""
        except asyncio.CancelledError:
            raise
        except Exception:
            zone = self.guard.zone
        return self._key(c), fight, zone

    def _emit(self, force: bool = False):
        st = self.guard.status(self.orbit.on)
        if force or st != self._last:
            self._last = st
            self._notify(dict(st))

    async def poll(self, *, emit: bool = True) -> dict:
        key, fight, zone = await self._read()
        if self.guard.observe(client=key, in_battle=fight, zone=zone) == "stop" and self.orbit.on:
            logger.info("[orbit] spectator mode: duel over / zone or client changed, restoring the camera")
            await self.orbit.stop("combat-end", restore=True)
        elif self.guard.mode == "spectator" and not self.orbit.on and not self._busy:
            self.guard.mode = "free"            # orbit stopped elsewhere (F11, freecam off): the selector follows
        if emit:
            self._emit()
        return self.guard.status(self.orbit.on)

    async def set_mode(self, mode: str, source: str = "gui") -> dict:
        self._busy = True
        try:
            await self.poll(emit=False)
            if not self.guard.request(mode):
                logger.info(f"[orbit] combat mode {mode!r} refused: the selected client is not in a duel")
                self._emit(force=True)
                return self.guard.status(self.orbit.on)
            if mode == "spectator":
                self.orbit.state.auto_rotate = True          # speed 0 = fixed framing
                if not await self.orbit.start(f"{source}-spectator"):
                    self.guard.mode = "free"
            elif self.orbit.on:
                await self.orbit.stop(f"{source}-free", restore=False)   # free: the user flies from here
            logger.info(f"[orbit] combat mode -> {self.guard.mode}")
        finally:
            self._busy = False
        self._emit(force=True)
        return self.guard.status(self.orbit.on)

    async def run(self):
        try:
            while True:
                try:
                    if not self._busy:
                        await self.poll()
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    logger.debug(f"[orbit] combat watcher: {type(e).__name__}: {e}")
                await asyncio.sleep(self.interval)
        except asyncio.CancelledError:
            pass

    def start(self):
        if self.task is None or self.task.done():
            self.task = asyncio.ensure_future(self.run())
        return self.task


async def read_circle_center(client):
    """Centre of the duel circle: mean position of the participants' entities (read-only, bounded); the player's own
    position when fewer than two are readable. None when even the player's position is unreadable."""
    player = None
    try:
        player = await asyncio.wait_for(client.body.position(), 2.0)
    except asyncio.CancelledError:
        raise
    except Exception:
        pass
    pts = []
    try:
        from src.erebus_core.combat import CombatHandler
        owners = set()
        for m in await asyncio.wait_for(CombatHandler(client).get_members(), 3.0):
            try:
                owners.add(await m.owner_id())
            except asyncio.CancelledError:
                raise
            except Exception:
                continue
        if owners:
            for e in await asyncio.wait_for(client.get_base_entity_list(), 3.0):
                try:
                    if await e.global_id_full() in owners:
                        pts.append(await e.location())
                except asyncio.CancelledError:
                    raise
                except Exception:
                    continue
    except asyncio.CancelledError:
        raise
    except Exception as e:
        logger.debug(f"[orbit] participants unreadable: {type(e).__name__}: {e}")
    return circle_center(pts, fallback=player)
