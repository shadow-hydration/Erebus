"""Placement / preference math for the always-on-top overlays (HUD bar, Mini-Map). Pure: no Qt, no Win32.

Rects are (x, y, w, h) in screen pixels."""
from __future__ import annotations

Rect = tuple[int, int, int, int]

# v1.2.1: x 124 keeps the bar clear of Wizard101's Crown Shop button (top-left corner of the game window, ~110 px
# wide with its frame at 800x600 and scaled the same at any resolution the game UI uses); was (12, 8) up to v1.2.0
HUD_DEFAULT_OFFSET = (124, 8)
LEGACY_HUD_OFFSET = (12, 8)       # v1.1.1-1.2.0 default of `hud_offset`: a stored copy of it is not a user choice
HUD_OFFSET_X_RANGE = (0, 600)     # Settings -> Overlays spin boxes (`hud_offset_x`, `hud_offset_y`)
HUD_OFFSET_Y_RANGE = (0, 200)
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


def _clamp(v, rng: tuple[int, int], default: int) -> int:
    if isinstance(v, bool):
        return default
    f = _num(v, default)
    return int(min(rng[1], max(rng[0], round(f))))


def hud_offset_xy(x=None, y=None, legacy=None) -> tuple[int, int]:
    """Offset from the stored settings: `hud_offset_x` / `hud_offset_y` (v1.2.1, clamped to the Settings ranges),
    a missing one taken from a dragged v1.1.1-1.2.0 `hud_offset` (unless that is the old default), else the new
    default that clears the Crown Shop button."""
    bx, by = HUD_DEFAULT_OFFSET
    if legacy is not None and hud_offset(legacy) != LEGACY_HUD_OFFSET:
        bx, by = hud_offset(legacy)
    return (_clamp(bx if x is None else x, HUD_OFFSET_X_RANGE, HUD_DEFAULT_OFFSET[0]),
            _clamp(by if y is None else y, HUD_OFFSET_Y_RANGE, HUD_DEFAULT_OFFSET[1]))


def hud_offset_from_settings(get) -> tuple[int, int]:
    """`get(key)` -> stored value or None (SettingsManager.get_setting / Controller.setting)."""
    return hud_offset_xy(get("hud_offset_x"), get("hud_offset_y"), get("hud_offset"))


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
