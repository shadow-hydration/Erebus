"""Radar 3D (v1.1.2): orbit camera + perspective projection of world (x, y, z) onto the Radar page canvas.

Pure math (no Qt, no game access), drawn by `src.ui.radar3d_view.Radar3DCanvas` from the same `RadarFeed` snapshots
as the 2D map. World axes as in `src.radar`: x / y horizontal, z up.

Camera model: it looks at `target` (the player while following, a fixed point after a pan) from `azimuth` (screen-up
direction on the ground, radians clockwise from world +y, so 0 = north-up like the 2D map) and `pitch` (elevation above
the ground, degrees, clamped 15..85: 90 would be the 2D top-down view). `scale` = pixels per world unit at the target
(the 2D zoom levels); `perspective` 0 = orthographic / isometric, 1 = a mild perspective."""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Iterable

from src import radar as R

PITCH_MIN, PITCH_MAX = 15.0, 85.0
DEFAULT_PITCH = 50.0
DEFAULT_PERSPECTIVE = 1.0
ORBIT_RAD_PER_PX = 0.01            # horizontal drag -> azimuth
PITCH_DEG_PER_PX = 0.35            # vertical drag -> pitch
NEAR = 0.1                         # points closer than this fraction of the camera distance are not drawn
Z_DROP_MIN = 25.0                  # world units of height difference before an entity gets a drop-line


def clamp_pitch(deg: float) -> float:
    try:
        deg = float(deg)
    except (TypeError, ValueError):
        return DEFAULT_PITCH
    if not math.isfinite(deg):
        return DEFAULT_PITCH
    return min(PITCH_MAX, max(PITCH_MIN, deg))


def wrap_angle(a: float) -> float:
    """Radians into (-pi, pi]."""
    a = math.fmod(a, 2 * math.pi)
    if a <= -math.pi:
        a += 2 * math.pi
    elif a > math.pi:
        a -= 2 * math.pi
    return a


def heading_azimuth(yaw: float) -> float:
    """Azimuth that puts a body with this yaw facing screen-up (same convention as the rotating 2D map)."""
    hx, hy = R.heading(yaw)
    return math.atan2(hx, hy)


@dataclass(frozen=True)
class Projected:
    x: float
    y: float
    depth: float            # world units along the view direction, relative to the target (larger = farther)
    factor: float           # perspective size factor (1 at the target plane)


@dataclass(frozen=True)
class Camera3D:
    cx: float
    cy: float
    scale: float
    target: tuple[float, float, float]
    azimuth: float = 0.0
    pitch: float = DEFAULT_PITCH
    perspective: float = DEFAULT_PERSPECTIVE

    # ---- basis ----
    def _trig(self):
        a, p = self.azimuth, math.radians(clamp_pitch(self.pitch))
        return math.cos(a), math.sin(a), math.cos(p), math.sin(p)

    def distance(self) -> float:
        """Camera distance from the target in world units (sets how strong the perspective is)."""
        span = max(50.0, min(self.cx, self.cy)) / max(self.scale, 1e-9)
        return span * (2.6 / max(self.perspective, 1e-3))

    def _view(self, x: float, y: float, z: float):
        ca, sa, cp, sp = self._trig()
        dx, dy, dz = x - self.target[0], y - self.target[1], z - self.target[2]
        right = dx * ca - dy * sa
        fwd = dx * sa + dy * ca                 # ground distance along the screen-up direction
        up = fwd * sp + dz * cp
        depth = fwd * cp - dz * sp
        return right, up, depth

    # ---- world -> screen ----
    def project(self, x: float, y: float, z: float) -> Projected | None:
        """Screen point of a world point, None when it is behind / too close to the camera."""
        right, up, depth = self._view(x, y, z)
        f = 1.0
        if self.perspective > 0:
            d = self.distance()
            if d + depth <= d * NEAR:
                return None
            f = d / (d + depth)
        return Projected(self.cx + right * self.scale * f, self.cy - up * self.scale * f, depth, f)

    # ---- screen -> ground plane (z = target z) ----
    def to_ground(self, sx: float, sy: float) -> tuple[float, float] | None:
        """World (x, y) on the target's height plane under a screen point; None above the horizon."""
        ca, sa, cp, sp = self._trig()
        u = (sx - self.cx) / self.scale
        v = (self.cy - sy) / self.scale
        if self.perspective > 0:
            d = self.distance()
            den = d * sp - v * cp
            if den <= 1e-9:
                return None
            fwd = v * d / den
            f = d / (d + fwd * cp)
            if f <= 0:
                return None
            right = u / f
        else:
            fwd = v / sp
            right = u
        dx = right * ca + fwd * sa
        dy = -right * sa + fwd * ca
        return self.target[0] + dx, self.target[1] + dy

    def screen_heading(self, yaw: float) -> float:
        """Screen angle (0 = up, clockwise) of the ground direction a body with this yaw faces."""
        hx, hy = R.heading(yaw)
        a = self.project(*self.target)
        b = self.project(self.target[0] + hx * 50, self.target[1] + hy * 50, self.target[2])
        if a is None or b is None:
            return 0.0
        return math.atan2(b.x - a.x, -(b.y - a.y))


# ====================================================================== camera state (interaction)
@dataclass
class OrbitState:
    """What the user did to the 3D camera. `follow` = target on the player (default); a pan sets `center`."""
    follow: bool = True
    center: tuple[float, float] = (0.0, 0.0)
    azimuth: float = 0.0
    pitch: float = DEFAULT_PITCH
    zoom: int = R.DEFAULT_ZOOM
    follow_heading: bool = False

    def orbit(self, dx_px: float, dy_px: float):
        """Left drag: horizontal = azimuth, vertical = pitch (clamped)."""
        if not self.follow_heading:
            self.azimuth = wrap_angle(self.azimuth + dx_px * ORBIT_RAD_PER_PX)
        self.pitch = clamp_pitch(self.pitch + dy_px * PITCH_DEG_PER_PX)

    def zoom_by(self, wheel_delta: int) -> int:
        self.zoom = R.zoom_step(self.zoom, wheel_delta)
        return self.zoom

    def recenter(self):
        """Follow the player again with the default angles (Recenter button / Home / C / double click)."""
        self.follow = True
        self.azimuth = 0.0
        self.pitch = DEFAULT_PITCH

    def camera(self, cx: float, cy: float, player: tuple[float, float, float, float] | None,
               perspective: float = DEFAULT_PERSPECTIVE) -> Camera3D:
        """player = (x, y, z, yaw) or None. Panned: target = `center` at the player's height."""
        px, py, pz, yaw = player if player is not None else (0.0, 0.0, 0.0, 0.0)
        tx, ty = (px, py) if self.follow else self.center
        az = heading_azimuth(yaw) if self.follow_heading else self.azimuth
        return Camera3D(cx, cy, R.ZOOM_LEVELS[self.zoom], (tx, ty, pz), az, self.pitch, perspective)


def pan_center(cam_at_press: Camera3D, press: tuple[float, float], now: tuple[float, float]) -> tuple[float, float] | None:
    """New target (x, y) after dragging from screen point `press` to `now`: the ground point grabbed at the press
    stays under the cursor. None when either point is above the horizon."""
    a = cam_at_press.to_ground(*press)
    b = cam_at_press.to_ground(*now)
    if a is None or b is None:
        return None
    return cam_at_press.target[0] + (a[0] - b[0]), cam_at_press.target[1] + (a[1] - b[1])


def zoom_center(cam: Camera3D, new_scale: float, sx: float, sy: float) -> tuple[float, float] | None:
    """Target (x, y) for `new_scale` that keeps the ground point under (sx, sy) in place."""
    g = cam.to_ground(sx, sy)
    if g is None:
        return None
    at_new = replace(cam, scale=new_scale)
    g2 = at_new.to_ground(sx, sy)
    if g2 is None:
        return None
    return cam.target[0] + (g[0] - g2[0]), cam.target[1] + (g[1] - g2[1])


def pick(ents: Iterable[R.RadarEntity], cam: Camera3D, sx: float, sy: float, radius_px: float = 10.0):
    """Entity drawn closest to the screen point (within `radius_px`); ties go to the one nearer the camera."""
    best, best_key = None, None
    for e in ents:
        if e.category == R.PLAYER:
            continue
        pr = cam.project(e.x, e.y, e.z)
        if pr is None:
            continue
        d = math.hypot(pr.x - sx, pr.y - sy)
        if d > radius_px:
            continue
        key = (round(d, 1), pr.depth)
        if best_key is None or key < best_key:
            best, best_key = e, key
    return best


DROP_MIN_PX = 3.0                  # v1.1.3: at wide zoom a drop-line shorter than this is noise, not information


def needs_drop_line(z: float, base_z: float, scale: float | None = None) -> bool:
    dz = abs(z - base_z)
    return dz >= Z_DROP_MIN and (scale is None or dz * scale >= DROP_MIN_PX)


def clip_segment(cam: Camera3D, a: tuple[float, float, float], b: tuple[float, float, float]):
    """Screen segment of the world segment a-b, cut where it passes too close to / behind the camera; None when
    nothing of it is in front. View depth is linear along a world segment, so the cut is exact."""
    if cam.perspective <= 0:
        pa, pb = cam.project(*a), cam.project(*b)
        return None if pa is None or pb is None else ((pa.x, pa.y), (pb.x, pb.y))
    d = cam.distance()
    lim = d * NEAR * 1.5 - d                       # keep points with depth > lim (a margin over the NEAR cut)
    da, db = cam._view(*a)[2], cam._view(*b)[2]
    if da <= lim and db <= lim:
        return None
    if da <= lim or db <= lim:
        k = (lim - da) / (db - da)
        cut = tuple(a[i] + (b[i] - a[i]) * k for i in range(3))
        if da <= lim:
            a = cut
        else:
            b = cut
    pa, pb = cam.project(*a), cam.project(*b)
    if pa is None or pb is None:
        return None
    return (pa.x, pa.y), (pb.x, pb.y)


def grid_lines(cam: Camera3D, step: float, extent: float) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    """Screen segments of a square ground grid at the target height, `extent` world units around the target (lines
    passing behind the camera are clipped, not dropped)."""
    tx, ty, tz = cam.target
    n = max(1, min(40, int(extent // max(step, 1e-6))))
    ox, oy = round(tx / step) * step, round(ty / step) * step
    out = []
    for i in range(-n, n + 1):
        for a, b in (((ox + i * step, oy - n * step), (ox + i * step, oy + n * step)),
                     ((ox - n * step, oy + i * step), (ox + n * step, oy + i * step))):
            seg = clip_segment(cam, (a[0], a[1], tz), (b[0], b[1], tz))
            if seg is not None:
                out.append(seg)
    return out


def ring_step(scale: float) -> float:
    """Ground grid spacing: same 'round' steps as the 2D rings (v1.1.3: up to 200k at the widest zoom)."""
    return R.ring_step(scale)


def depth_sorted(ents: Iterable[R.RadarEntity], cam: Camera3D) -> list[tuple[R.RadarEntity, Projected]]:
    """(entity, projection) far to near, so nearer markers are painted on top."""
    out = []
    for e in ents:
        pr = cam.project(e.x, e.y, e.z)
        if pr is not None:
            out.append((e, pr))
    out.sort(key=lambda t: -t[1].depth)
    return out


# ====================================================================== static zone outlines (optional)
MAX_OUTLINES = 150                 # nearest footprints only: <= 2400 projected points (~5 ms) per camera change
MAX_OUTLINE_POINTS = 16


def simplify_ring(points: list[tuple[float, float]], max_points: int = MAX_OUTLINE_POINTS) -> list[tuple[float, float]]:
    if len(points) <= max_points:
        return list(points)
    step = len(points) / max_points
    return [points[int(i * step)] for i in range(max_points)]


def cached_outlines(zone: str, near: tuple[float, float] | None = None, radius: float = 4000.0) -> list:
    """[(z, [(x, y), ...])] of the zone's static collision footprints, ONLY if `src.entity_collision` already built
    them (the backend pre-warms them on zone entry); never builds anything, never blocks. [] when unavailable."""
    import sys
    EC = sys.modules.get("src.entity_collision")         # never imported from here (katsuba / shapely are heavy)
    try:
        placed = EC._resolver._zone_static_cache.get(zone) if EC is not None else None
    except Exception:
        return []
    if not placed:
        return []
    found = []
    for z, shape in list(placed):
        try:
            pts = list(shape.exterior.coords)
        except Exception:
            continue
        if not pts:
            continue
        d = 0.0
        if near is not None:
            cx = sum(p[0] for p in pts) / len(pts)
            cy = sum(p[1] for p in pts) / len(pts)
            d = math.hypot(cx - near[0], cy - near[1])
            if d > radius:
                continue
        found.append((d, float(z), pts))
    found.sort(key=lambda t: t[0])
    return [(z, simplify_ring([(float(p[0]), float(p[1])) for p in pts])) for _d, z, pts in found[:MAX_OUTLINES]]
