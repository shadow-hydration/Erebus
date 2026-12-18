"""Placement / preference math for the always-on-top overlays (HUD bar, Mini-Map). Pure: no Qt, no Win32.

Rects are (x, y, w, h) in screen pixels."""
from __future__ import annotations

Rect = tuple[int, int, int, int]

HUD_DEFAULT_OFFSET = (12, 8)
CAPTION_RESERVE = 150             # right-hand strip of a title bar holding the _ / □ / × buttons
MINIMAP_DEFAULT_SIZE = 240
MINIMAP_MIN_SIZE = 120
MINIMAP_MAX_SIZE = 900
OPACITY_RANGE = (0.25, 1.0)


def _num(v, default: float) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return float(default)
    return f if f == f else float(default)                  # NaN -> default


def hud_offset(value) -> tuple[int, int]:
    """Stored `hud_offset` -> (dx, dy); anything malformed -> the default top-left offset."""
    try:
        dx, dy = value
        return int(_num(dx, HUD_DEFAULT_OFFSET[0])), int(_num(dy, HUD_DEFAULT_OFFSET[1]))
    except (TypeError, ValueError):
        return HUD_DEFAULT_OFFSET


def hud_position(anchor: Rect, size: tuple[int, int], offset=HUD_DEFAULT_OFFSET) -> tuple[int, int]:
    """Top-left of the HUD bar: `offset` px from the anchor's TOP-LEFT corner (left aligned, so it never sits on the
    caption buttons at the top right), kept fully inside the anchor."""
    ax, ay, aw, ah = anchor
    w, h = size
    dx, dy = hud_offset(offset)
    x = ax + max(0, min(dx, aw - w)) if w <= aw else ax
    y = ay + max(0, min(dy, ah - h)) if h <= ah else ay
    return x, y


def hud_offset_from_pos(anchor: Rect, pos: tuple[int, int]) -> tuple[int, int]:
    """Offset to store after the user dragged the HUD to `pos`."""
    return int(pos[0] - anchor[0]), int(pos[1] - anchor[1])


def hud_max_text_width(anchor: Rect, offset=HUD_DEFAULT_OFFSET, padding: int = 24) -> int:
    """Widest text the bar may show before eliding: up to the anchor's right edge."""
    dx, _ = hud_offset(offset)
    return max(120, anchor[2] - max(0, dx) - padding)


def clamp_opacity(v) -> float:
    lo, hi = OPACITY_RANGE
    return round(min(hi, max(lo, _num(v, 0.85))), 2)


def clamp_zoom(v, levels: int) -> int:
    return int(min(levels - 1, max(0, _num(v, 3))))


def minimap_default_geometry(anchor: Rect, size: int = MINIMAP_DEFAULT_SIZE, margin: int = 16,
                             top: int = 48) -> Rect:
    """Top-right corner of the game window (the HUD bar now lives at the top-left), below the caption bar."""
    ax, ay, aw, ah = anchor
    s = min(size, max(MINIMAP_MIN_SIZE, min(aw, ah) // 2))
    return ax + aw - s - margin, ay + top, s, s


def minimap_geometry(stored, screens: list[Rect], anchor: Rect) -> Rect:
    """Saved geometry when it is sane and at least partly on a screen, else the default one."""
    if not isinstance(stored, (list, tuple)) or len(stored) != 4:      # None / a 4-letter string / anything else
        return minimap_default_geometry(anchor)
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or abs(v) > 1e6 for v in stored):
        return minimap_default_geometry(anchor)
    x, y, w, h = (int(v) for v in stored)
    w = min(MINIMAP_MAX_SIZE, max(MINIMAP_MIN_SIZE, w))
    h = min(MINIMAP_MAX_SIZE, max(MINIMAP_MIN_SIZE, h))
    for sx, sy, sw, sh in screens or [anchor]:
        visible_w = min(x + w, sx + sw) - max(x, sx)
        visible_h = min(y + h, sy + sh) - max(y, sy)
        if visible_w >= 40 and visible_h >= 40:              # a grabbable part is on this screen
            return x, y, w, h
    return minimap_default_geometry(anchor)
