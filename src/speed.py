"""Speedhack multiplier helpers shared by the UI slider and the backend."""
from __future__ import annotations

SPEED_MIN, SPEED_MAX, SPEED_STEP, SPEED_DEFAULT = 1.0, 10.0, 0.25, 2.0
PRESETS = (1, 2, 3, 5)


def clamp_speed(v, lo: float = SPEED_MIN, hi: float = SPEED_MAX, snap: bool = True) -> float:
    """Float in [lo, hi] (snapped to SPEED_STEP unless snap=False); unusable input -> SPEED_DEFAULT."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return SPEED_DEFAULT
    if x != x:
        return SPEED_DEFAULT
    x = min(max(x, lo), hi)
    if snap:
        x = round(x / SPEED_STEP) * SPEED_STEP
    return min(max(x, lo), hi)


def speed_to_raw(multiplier) -> int:
    """Game value for client_object.write_speed_multiplier (int16): 1.0x -> 0, 2.0x -> 100, 2.25x -> 125."""
    raw = int(round((float(multiplier) - 1.0) * 100))
    return max(-32768, min(32767, raw))
