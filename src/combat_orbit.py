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

    def __post_init__(self):
        self.radius = _clamp(float(self.radius), MIN_RADIUS, MAX_RADIUS)
        self.height = _clamp(float(self.height), MIN_HEIGHT, MAX_HEIGHT)
        self.angle = float(self.angle) % math.tau

    def step(self, dt: float):
        if self.auto_rotate:
            self.angle = (self.angle + math.radians(self.speed_deg) * dt) % math.tau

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
                        ("speed", lambda v: setattr(self, "speed_deg", _clamp(float(v), -180.0, 180.0))),
                        ("auto_rotate", lambda v: setattr(self, "auto_rotate", bool(v)))):
            if key in cfg:
                try:
                    fn(cfg[key])
                except (TypeError, ValueError):
                    pass


def pose_for(center, state: OrbitState):
    """(x, y, z, yaw, pitch): camera position on the orbit circle and the orientation that looks at `center`."""
    x = center.x + state.radius * math.sin(state.angle)
    y = center.y + state.radius * math.cos(state.angle)
    z = center.z + state.height
    cam = _P(x, y, z)
    return x, y, z, calculate_yaw(cam, center), calculate_pitch(cam, center)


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

    def configure(self, cfg: dict):
        self.state.configure(cfg)
        if "auto_off" in cfg:
            self.auto_off = bool(cfg["auto_off"])

    async def toggle(self, source: str = "gui") -> bool:
        return await (self.stop(source) if self.on else self.start(source))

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
