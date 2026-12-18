"""Choreographed multi-client formations (v1.2.0): pure maths, no game access (unit tested).

`offsets(kind, n, yaw, spacing, t)` -> one world-space (dx, dy, dz) per follower, relative to the leader's position, for:
  * stack      classic Erebus placement: a small ring around the leader (followers never land on top of each other);
  * v          a V behind the leader, alternating left / right, each pair one step further back and out;
  * bodyguard  at the leader's sides (left / right, further pairs slightly behind);
  * file       single file behind the leader, opposite to where the leader faces;
  * orbit      evenly spaced on a circle that turns slowly with time `t` (ORBIT_DEG_S degrees per second).
Facing comes from the leader's yaw with the same convention as the Radar (`radar.heading`): forward = (-sin, -cos)."""
from __future__ import annotations

import math

FORMATIONS = ("stack", "v", "bodyguard", "file", "orbit")
DEFAULT_FORMATION = "stack"
MIN_SPACING, MAX_SPACING, DEFAULT_SPACING = 40.0, 400.0, 90.0
ORBIT_DEG_S = 18.0                      # orbit formation: slow turn (one lap in 20 s)
ORBIT_TICK_S = 0.5                      # follow interval while orbiting (the others are re-placed this often)
SLOT_DRIFT = 300.0                      # follow: a follower further than this from its slot is placed again


def resolve(kind) -> str:
    k = str(kind or "").strip().lower()
    return k if k in FORMATIONS else DEFAULT_FORMATION


def clamp_spacing(v) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return DEFAULT_SPACING
    if not math.isfinite(f):
        return DEFAULT_SPACING
    return max(MIN_SPACING, min(MAX_SPACING, f))


def basis(yaw: float | None) -> tuple[tuple[float, float], tuple[float, float]]:
    """(forward, right) world unit vectors of a body with this yaw (radar.heading convention)."""
    y = float(yaw or 0.0) if math.isfinite(float(yaw or 0.0)) else 0.0
    fx, fy = -math.sin(y), -math.cos(y)
    return (fx, fy), (fy, -fx)                     # right = forward turned 90 degrees clockwise (seen from above)


def _ring(n: int, spacing: float) -> list[tuple[float, float]]:
    """The classic ring (multi_sync.formation): 6 per ring, every other ring rotated by 30 degrees."""
    out = []
    for i in range(n):
        ring, slot = divmod(i, 6)
        per = min(6, n - ring * 6)
        a = 2 * math.pi * slot / max(per, 1) + (math.pi / 6 if ring % 2 else 0.0)
        r = spacing * (ring + 1)
        out.append((r * math.cos(a), r * math.sin(a)))
    return out


def local_offsets(kind: str, n: int, spacing: float, t: float = 0.0) -> list[tuple[float, float]]:
    """(back, side) in the leader's frame: back > 0 = behind, side > 0 = to the right. Stack / orbit are world-fixed
    and returned as (x, y) world offsets instead (see `offsets`)."""
    kind, s = resolve(kind), clamp_spacing(spacing)
    out = []
    for i in range(max(0, int(n))):
        rank, left = divmod(i, 2)
        sign = -1.0 if left == 0 else 1.0           # first follower on the left, then right, alternating
        if kind == "v":
            out.append(((rank + 1) * s * 0.85, sign * (rank + 1) * s * 0.75))
        elif kind == "bodyguard":
            out.append((rank * s * 0.6, sign * s * (1.0 + 0.35 * rank)))
        elif kind == "file":
            out.append(((i + 1) * s, 0.0))
    return out


def offsets(kind, n: int, yaw: float | None = 0.0, spacing: float = DEFAULT_SPACING, t: float = 0.0,
            orbit_deg_s: float = ORBIT_DEG_S) -> list[tuple[float, float, float]]:
    """World (dx, dy, dz) per follower for the leader's yaw (dz always 0: same height as the leader)."""
    kind, s, n = resolve(kind), clamp_spacing(spacing), max(0, int(n))
    if kind == "stack":
        return [(dx, dy, 0.0) for dx, dy in _ring(n, s)]
    if kind == "orbit":
        r = s * (1.0 + 0.25 * max(0, n - 2))        # more followers: a wider circle so they keep their distance
        phase = math.radians(orbit_deg_s) * float(t)
        return [(r * math.cos(phase + math.tau * i / max(n, 1)), r * math.sin(phase + math.tau * i / max(n, 1)), 0.0)
                for i in range(n)]
    (fx, fy), (rx, ry) = basis(yaw)
    out = []
    for back, side in local_offsets(kind, n, s, t):
        out.append((-fx * back + rx * side, -fy * back + ry * side, 0.0))
    return out


def slots(kind, leader_pos: tuple, n: int, yaw: float | None = 0.0, spacing: float = DEFAULT_SPACING,
          t: float = 0.0) -> list[tuple[float, float, float]]:
    """Absolute landing points for n followers."""
    x, y, z = leader_pos
    return [(x + dx, y + dy, z + dz) for dx, dy, dz in offsets(kind, n, yaw, spacing, t)]


def needs_move(kind: str, follower_pos, slot, leader_pos, *, threshold: float) -> bool:
    """Follow mode: stack keeps the classic rule (pulled back when it drifts `threshold` from the leader), the shaped
    formations re-place a follower that left its slot by SLOT_DRIFT, the orbit re-places every tick (it turns)."""
    kind = resolve(kind)
    if follower_pos is None:
        return False
    if kind == "orbit":
        return True
    if kind == "stack":
        return math.dist(follower_pos, leader_pos) > threshold
    return math.dist(follower_pos[:2], slot[:2]) > SLOT_DRIFT


def follow_interval(kind: str, default: float) -> float:
    return ORBIT_TICK_S if resolve(kind) == "orbit" else default
