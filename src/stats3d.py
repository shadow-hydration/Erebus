"""Stats 3D (v1.1.3): pure math behind the Stats page's 3D chart (no Qt, no game access, unit tested).

Data: only what the engine already read for the duel roster (`duel_roster.build_member` -> member["calc"]): per-school
damage / resist / pierce / crit maps (universal part under ''), accuracy and power-pip chance, and the outgoing /
incoming charms and wards visible on the participant. A value that was not read stays None and is drawn as "n/a":
nothing is invented or defaulted to 0.

Geometry: a small orbit camera (yaw around the vertical axis, pitch above the ground plane, orthographic with a slight
perspective) projects chart points to widget pixels. Two layouts:
  * radar  - one spoke per stat on the ground plane, each participant a closed polygon (value = distance from the
             centre, normalised per stat), participants stacked at different heights;
  * columns - one 3D bar per (stat, participant) on a ground grid, height = normalised value."""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Iterable

# (key, unit, nominal max) - the nominal max is the scale a stat is drawn against unless a shown value exceeds it
AXES: tuple[tuple[str, str, float], ...] = (
    ("damage", "%", 200.0),
    ("resist", "%", 100.0),
    ("accuracy", "%", 100.0),
    ("critical", "", 1000.0),          # crit rating (not a percent)
    ("pierce", "%", 60.0),
    ("power_pip", "%", 100.0),
    ("outgoing", "%", 100.0),          # blades / auras on the participant
    ("incoming", "%", 100.0),          # traps / shields (negative = shield): drawn by magnitude, tooltip keeps the sign
)
AXIS_KEYS = tuple(k for k, _u, _m in AXES)

YAW_DEFAULT, PITCH_DEFAULT = math.radians(-35.0), math.radians(28.0)
PITCH_MIN, PITCH_MAX = math.radians(5.0), math.radians(85.0)
YAW_PER_PX, PITCH_PER_PX = 0.012, 0.008
MODES = ("radar", "columns")


# ====================================================================== data
def _num(v) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if math.isfinite(f) else None


def _school_value(m, school: str, read: bool = True) -> float | None:
    """School value + universal ('' key) of a per-school map (the roster drops zero entries, so a read map without the
    school is a real 0); None when the stats were not read at all."""
    if not read or not isinstance(m, dict):
        return None
    vals = [_num(m.get(school)) if school else None, _num(m.get(""))]
    return round(sum(v for v in vals if v is not None), 2)


def _mods(mods, kind: str, school: str, read: bool = True) -> float | None:
    if not read or not isinstance(mods, list):
        return None
    total = 0.0
    for m in mods:
        if not isinstance(m, dict) or m.get("kind") != kind:
            continue
        ms = str(m.get("school") or "")
        if ms and school and ms != school:
            continue                                   # a Fire blade does not boost a Storm hit
        v = _num(m.get("percent"))
        if v is not None:
            total += v
    return round(total, 2)


def member_metrics(member: dict | None, school: str = "") -> dict[str, float | None]:
    """{axis key: value | None} for one roster member; `school` '' = the member's own school."""
    if not isinstance(member, dict):
        return {k: None for k in AXIS_KEYS}
    calc = member.get("calc") if isinstance(member.get("calc"), dict) else None
    school = school or str(member.get("school") or "")
    if calc is None:
        return {k: None for k in AXIS_KEYS}
    st, md = calc.get("stats_read", True) is not False, calc.get("mods_read", True) is not False
    return {
        "damage": _school_value(calc.get("damage"), school, st),
        "resist": _school_value(calc.get("resist"), school, st),
        "accuracy": _num(calc.get("accuracy")),
        "critical": _school_value(calc.get("crit"), school, st),
        "pierce": _school_value(calc.get("pierce"), school, st),
        "power_pip": _num(calc.get("power_pip")),
        "outgoing": _mods(calc.get("mods"), "outgoing", school, md),
        "incoming": _mods(calc.get("mods"), "incoming", school, md),
    }


@dataclass(frozen=True)
class Series:
    name: str
    side: str                       # allies | enemies
    school: str
    values: dict                    # axis key -> float | None


def series_for(roster: dict | None, picks: Iterable[tuple[str, int]], school: str = "") -> list[Series]:
    """Series for the picked (side, index) roster members (missing / dead slots skipped)."""
    out = []
    for side, idx in picks:
        lst = (roster or {}).get(side) or []
        if not (0 <= idx < len(lst)) or not isinstance(lst[idx], dict):
            continue
        m = lst[idx]
        sch = school or str(m.get("school") or "")
        out.append(Series(str(m.get("name") or "?"), side, sch, member_metrics(m, sch)))
    return out


def axis_scales(series: list[Series]) -> dict[str, float]:
    """Per-axis drawing scale: the nominal max, raised (to a round 10) when a shown magnitude exceeds it."""
    out = {}
    for key, _unit, nominal in AXES:
        peak = max((abs(s.values.get(key)) for s in series if s.values.get(key) is not None), default=0.0)
        out[key] = max(nominal, math.ceil(peak / 10.0) * 10.0 if peak > nominal else nominal)
    return out


def normalized(value: float | None, scale: float) -> float | None:
    """0..1 magnitude of a value on its axis scale, None stays None."""
    if value is None or scale <= 0:
        return None
    return max(0.0, min(1.0, abs(value) / scale))


def format_value(key: str, value: float | None) -> str:
    unit = next((u for k, u, _m in AXES if k == key), "")
    if value is None:
        return "n/a"
    txt = f"{value:+.0f}" if key in ("outgoing", "incoming") else f"{value:.0f}"
    return txt + unit


# ====================================================================== camera
@dataclass(frozen=True)
class View3D:
    cx: float
    cy: float
    scale: float                    # pixels per chart unit
    yaw: float = YAW_DEFAULT
    pitch: float = PITCH_DEFAULT
    perspective: float = 0.18       # 0 = orthographic

    def rotate(self, dx_px: float, dy_px: float) -> "View3D":
        """Mouse drag: horizontal = yaw (wraps), vertical = pitch (clamped)."""
        yaw = math.remainder(self.yaw + dx_px * YAW_PER_PX, math.tau)
        pitch = max(PITCH_MIN, min(PITCH_MAX, self.pitch + dy_px * PITCH_PER_PX))
        return replace(self, yaw=yaw, pitch=pitch)

    def reset(self) -> "View3D":
        return replace(self, yaw=YAW_DEFAULT, pitch=PITCH_DEFAULT)

    def project(self, x: float, y: float, z: float) -> tuple[float, float, float]:
        """Chart point (x, y on the ground, z up) -> (screen x, screen y, depth); larger depth = farther away."""
        cy_, sy_ = math.cos(self.yaw), math.sin(self.yaw)
        rx = x * cy_ - y * sy_
        ry = x * sy_ + y * cy_                           # towards the viewer's "forward" on the ground
        cp, sp = math.cos(self.pitch), math.sin(self.pitch)
        up = z * cp + ry * sp
        depth = ry * cp - z * sp
        f = 1.0 / (1.0 + self.perspective * depth) if self.perspective else 1.0
        if f <= 0.05:
            f = 0.05
        return self.cx + rx * self.scale * f, self.cy - up * self.scale * f, depth


FIT = {"radar": (1.42, 0.82), "columns": (1.3, 1.0)}     # half extents (x, y) in chart units incl. labels


def fit_scale(width: float, height: float, mode: str = "radar") -> float:
    """Pixels per chart unit so the chart (labels included) fills the widget without being cut."""
    ex, ey = FIT.get(mode, FIT["radar"])
    return max(10.0, min(width / (2.0 * ex), height / (2.0 * ey)))


# ====================================================================== layouts
LAYER_GAP = 0.32                    # radar: height between two stacked participants


def spoke_angle(i: int, n: int) -> float:
    return math.pi / 2 - math.tau * i / max(n, 1)


def radar_points(s: Series, scales: dict, layer: int = 0) -> list[tuple[str, tuple[float, float, float], float | None]]:
    """[(axis key, 3D point, raw value)] of one participant's polygon. Unknown values sit at the centre (and are flagged
    by the raw None) so the polygon stays closed without pretending a value."""
    n = len(AXES)
    out = []
    for i, (key, _u, _m) in enumerate(AXES):
        r = normalized(s.values.get(key), scales.get(key, 1.0)) or 0.0
        a = spoke_angle(i, n)
        out.append((key, (r * math.cos(a), r * math.sin(a), layer * LAYER_GAP), s.values.get(key)))
    return out


def spokes(n: int = len(AXES), radius: float = 1.0) -> list[tuple[tuple[float, float, float], tuple[float, float, float]]]:
    return [((0.0, 0.0, 0.0), (radius * math.cos(spoke_angle(i, n)), radius * math.sin(spoke_angle(i, n)), 0.0))
            for i in range(n)]


def ring(level: float, n: int = len(AXES)) -> list[tuple[float, float, float]]:
    return [(level * math.cos(spoke_angle(i, n)), level * math.sin(spoke_angle(i, n)), 0.0) for i in range(n + 1)]


BAR_W = 0.16                        # columns: bar footprint (chart units)
BAR_MAX_H = 1.2


def column_layout(series: list[Series], scales: dict) -> list[dict]:
    """One bar per (axis, participant): {key, series, x, y, h, value}. Axes run along x, participants along y; h is None
    for an unread value (drawn as a flat dashed footprint)."""
    n, m = len(AXES), max(1, len(series))
    xs = [(i - (n - 1) / 2) * 0.28 for i in range(n)]
    ys = [(j - (m - 1) / 2) * 0.34 for j in range(m)]
    out = []
    for j, s in enumerate(series):
        for i, (key, _u, _mx) in enumerate(AXES):
            v = s.values.get(key)
            h = normalized(v, scales.get(key, 1.0))
            out.append({"key": key, "series": j, "x": xs[i], "y": ys[j], "h": None if h is None else h * BAR_MAX_H,
                        "value": v})
    return out


def box_faces(x: float, y: float, h: float, w: float = BAR_W) -> list[tuple[str, list[tuple[float, float, float]]]]:
    """Visible-candidate faces of a bar: (name, 4 corners). The painter sorts them by depth."""
    d = w / 2
    x0, x1, y0, y1 = x - d, x + d, y - d, y + d
    return [
        ("top", [(x0, y0, h), (x1, y0, h), (x1, y1, h), (x0, y1, h)]),
        ("south", [(x0, y0, 0), (x1, y0, 0), (x1, y0, h), (x0, y0, h)]),
        ("north", [(x0, y1, 0), (x1, y1, 0), (x1, y1, h), (x0, y1, h)]),
        ("west", [(x0, y0, 0), (x0, y1, 0), (x0, y1, h), (x0, y0, h)]),
        ("east", [(x1, y0, 0), (x1, y1, 0), (x1, y1, h), (x1, y0, h)]),
    ]


def face_shade(name: str) -> float:
    """Light factor per face (top brightest): keeps bars readable in both themes."""
    return {"top": 1.0, "south": 0.78, "north": 0.62, "west": 0.7, "east": 0.86}.get(name, 0.8)


def projected_faces(view: View3D, bars: list[dict]) -> list[tuple[float, dict, str, list[tuple[float, float]]]]:
    """(depth, bar, face, screen polygon) for every face of every bar that has a value, far to near."""
    out = []
    for b in bars:
        if b["h"] is None:
            continue
        for name, pts in box_faces(b["x"], b["y"], max(b["h"], 0.004)):
            pr = [view.project(*p) for p in pts]
            depth = sum(p[2] for p in pr) / 4
            out.append((depth, b, name, [(p[0], p[1]) for p in pr]))
    out.sort(key=lambda t: -t[0])
    return out


def point_in_poly(x: float, y: float, poly: list[tuple[float, float]]) -> bool:
    inside, n = False, len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xi = x1 + (y - y1) * (x2 - x1) / ((y2 - y1) or 1e-12)
            if x < xi:
                inside = not inside
    return inside


def hit_bar(view: View3D, bars: list[dict], sx: float, sy: float):
    """Nearest bar whose projected faces contain the screen point (None when none)."""
    best, best_depth = None, None
    for depth, b, _name, poly in projected_faces(view, bars):
        if point_in_poly(sx, sy, poly) and (best_depth is None or depth < best_depth):
            best, best_depth = b, depth
    return best


def hit_vertex(view: View3D, points: list[tuple[int, str, tuple[float, float, float], float | None]], sx: float,
               sy: float, radius_px: float = 10.0):
    """(series index, axis key, raw value) of the radar vertex drawn closest to the screen point, else None."""
    best, best_d = None, radius_px
    for j, key, p, raw in points:
        px, py, _d = view.project(*p)
        d = math.hypot(px - sx, py - sy)
        if d <= best_d:
            best, best_d = (j, key, raw), d
    return best
