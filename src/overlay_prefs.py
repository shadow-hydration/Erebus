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
# v1.2.5: the Mini-Map's right edge sits 340 px left of the game window's right edge. v1.2.4 used 270 px, and in game
# the map still touched the left border of the open Friends list (~250-270 px wide from the right edge with its
# frame); v1.1.1-1.2.3 used 16 px, on top of the Friends button. The 70 px leave a clear gap at any resolution.
# `minimap_offset_x` / `minimap_offset_y` (Settings -> Overlays, applied live) move it.
MINIMAP_DEFAULT_OFFSET = (340, 48)          # (px from the RIGHT edge to the map's right edge, px from the TOP edge)
V124_MINIMAP_OFFSET_X = 270                 # v1.2.4 default: a stored copy (Reset button) is migrated once to the new one
LEGACY_MINIMAP_OFFSET = (16, 48)            # v1.1.1-1.2.3 default
FRIENDS_RESERVE = 250                       # right-hand strip of the game window: Friends button + open Friends list
FRIENDS_LIST_EDGE = 270                     # left border of the open Friends list (frame included), from the right edge
MINIMAP_FRIENDS_GAP = 60                    # minimum clear air between the default Mini-Map and that border
MINIMAP_OFFSET_X_RANGE = (0, 1600)
MINIMAP_OFFSET_Y_RANGE = (0, 900)
OPACITY_RANGE = (0.25, 1.0)
# v1.2.5: Mini-Map background (square + border + rings) opacity, separate from the window opacity of the markers.
# 0 (default) = no background, no border, no rings: only the dots / arrows / stars and N over the game.
MINIMAP_BG_DEFAULT = 0.0
MINIMAP_BG_FILL_ALPHA = 235                 # alpha of the background square at 100 %
MINIMAP_BG_BORDER_ALPHA = 80
MINIMAP_BG_GRID_ALPHA = 50
# v1.2.4 Boss Rules popup (top centre of the game window)
BOSS_POPUP_TOP = 44                         # below the HUD bar (y 8, ~24 px tall)
BOSS_POPUP_GAP = 8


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


def clamp_bg_opacity(v) -> float:
    """`minimap_bg_opacity` -> 0.0 .. 1.0 (anything malformed / a bool -> the default 0 = dots only)."""
    if isinstance(v, bool):
        return MINIMAP_BG_DEFAULT
    return round(min(1.0, max(0.0, _num(v, MINIMAP_BG_DEFAULT))), 2)


def minimap_bg_alphas(v) -> dict:
    """{fill, border, grid} alpha (0..255) of the Mini-Map background for `minimap_bg_opacity` `v`. All 0 at 0 %: the
    painter then draws no square, no border and no distance rings / cross-hair, only the markers."""
    op = clamp_bg_opacity(v)
    return {"fill": int(round(MINIMAP_BG_FILL_ALPHA * op)), "border": int(round(MINIMAP_BG_BORDER_ALPHA * op)),
            "grid": int(round(MINIMAP_BG_GRID_ALPHA * op))}


def minimap_offset_migration(get) -> dict:
    """Settings to write once at start (v1.2.5): a stored `minimap_offset_x` equal to the v1.2.4 default (270, written
    by its Reset button) is a default, not a choice, so it moves to the new default. Other values are kept."""
    if get("minimap_offset_migrated") is True:
        return {}
    out = {"minimap_offset_migrated": True}
    x = get("minimap_offset_x")
    if not isinstance(x, bool) and isinstance(x, (int, float)) and int(x) == V124_MINIMAP_OFFSET_X:
        out["minimap_offset_x"] = MINIMAP_DEFAULT_OFFSET[0]
    return out


def clamp_zoom(v, levels: int) -> int:
    return int(min(levels - 1, max(0, _num(v, 3))))


def minimap_offset_xy(x=None, y=None) -> tuple[int, int]:
    """`minimap_offset_x` / `minimap_offset_y` clamped to the Settings ranges; a missing one = the default."""
    return (_clamp(MINIMAP_DEFAULT_OFFSET[0] if x is None else x, MINIMAP_OFFSET_X_RANGE, MINIMAP_DEFAULT_OFFSET[0]),
            _clamp(MINIMAP_DEFAULT_OFFSET[1] if y is None else y, MINIMAP_OFFSET_Y_RANGE, MINIMAP_DEFAULT_OFFSET[1]))


def minimap_offset_from_settings(get) -> tuple[int, int]:
    """`get(key)` -> stored value or None (SettingsManager.get_setting / Controller.setting)."""
    return minimap_offset_xy(get("minimap_offset_x"), get("minimap_offset_y"))


def minimap_position(anchor: Rect, size: tuple[int, int], offset=MINIMAP_DEFAULT_OFFSET) -> tuple[int, int]:
    """Top-left of a (w, h) Mini-Map whose RIGHT edge is offset[0] px left of the anchor's right edge and whose top is
    offset[1] px below the anchor's top, kept inside the anchor (a small window keeps it fully visible)."""
    ax, ay, aw, ah = anchor
    w, h = size
    dx, dy = minimap_offset_xy(*offset)
    x = ax + aw - w - dx
    y = ay + dy
    x = max(ax, min(x, ax + aw - w)) if w <= aw else ax
    y = max(ay, min(y, ay + ah - h)) if h <= ah else ay
    return x, y


def minimap_offset_from_rect(anchor: Rect, rect: Rect) -> tuple[int, int]:
    """Offsets to store after the user dragged the Mini-Map to `rect` (clamped to the Settings ranges)."""
    ax, ay, aw, _ah = anchor
    x, y, w, _h = rect
    return minimap_offset_xy(ax + aw - (x + w), y - ay)


def minimap_default_geometry(anchor: Rect, size: int = MINIMAP_DEFAULT_SIZE, offset=MINIMAP_DEFAULT_OFFSET) -> Rect:
    """Top-right area of the game window, left of the Friends button / Friends list column with a clear gap (v1.2.5),
    below the caption bar."""
    ax, ay, aw, ah = anchor
    s = min(size, max(MINIMAP_MIN_SIZE, min(aw, ah) // 2))
    x, y = minimap_position(anchor, (s, s), offset)
    return x, y, s, s


def _sane_size(stored) -> tuple[int, int] | None:
    if not isinstance(stored, (list, tuple)) or len(stored) != 4:
        return None
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or abs(v) > 1e6 for v in stored):
        return None
    return (min(MINIMAP_MAX_SIZE, max(MINIMAP_MIN_SIZE, int(stored[2]))),
            min(MINIMAP_MAX_SIZE, max(MINIMAP_MIN_SIZE, int(stored[3]))))


def minimap_rect(get, anchor: Rect, screens: list[Rect] | None = None) -> Rect:
    """Where the Mini-Map goes (v1.2.4). With `minimap_offset_x` / `minimap_offset_y` (or neither nor a stored
    geometry) the map is anchored to the game window's top-right by those offsets, sized by the stored geometry's
    w / h. A v1.1.1-1.2.3 dragged `minimap_geometry` without offsets keeps its absolute place (a user choice)."""
    stored = get("minimap_geometry")
    ox, oy = get("minimap_offset_x"), get("minimap_offset_y")
    if ox is None and oy is None and stored:
        return minimap_geometry(stored, screens or [anchor], anchor)
    size = _sane_size(stored)
    if size is None:
        ax, ay, aw, ah = anchor
        s = min(MINIMAP_DEFAULT_SIZE, max(MINIMAP_MIN_SIZE, min(aw, ah) // 2))
        size = (s, s)
    x, y = minimap_position(anchor, size, minimap_offset_xy(ox, oy))
    return x, y, size[0], size[1]


def rects_overlap(a: Rect | None, b: Rect | None, gap: int = 0) -> bool:
    if not a or not b:
        return False
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return ax < bx + bw + gap and bx < ax + aw + gap and ay < by + bh + gap and by < ay + ah + gap


def boss_popup_position(anchor: Rect, size: tuple[int, int], hud: Rect | None = None,
                        minimap: Rect | None = None) -> tuple[int, int]:
    """Top-left of the Boss Rules popup: centred at the top of the game window, below the HUD bar, and moved left of
    (or, when it cannot fit there, below) a visible Mini-Map so the two never overlap."""
    ax, ay, aw, ah = anchor
    w, h = size
    x = ax + (aw - w) // 2
    y = ay + BOSS_POPUP_TOP
    if hud and rects_overlap((x, y, w, h), hud, BOSS_POPUP_GAP // 2):
        y = hud[1] + hud[3] + BOSS_POPUP_GAP
    if minimap and rects_overlap((x, y, w, h), minimap, BOSS_POPUP_GAP // 2):
        left = minimap[0] - BOSS_POPUP_GAP - w
        if left >= ax and not (hud and rects_overlap((left, y, w, h), hud, BOSS_POPUP_GAP // 2)):
            x = left
        else:
            y = minimap[1] + minimap[3] + BOSS_POPUP_GAP
    x = max(ax, min(x, ax + aw - w)) if w <= aw else ax
    y = max(ay, min(y, ay + ah - h)) if h <= ah else ay
    return x, y


def boss_popup_opacity(hud_bg) -> float:
    """Window opacity of the Boss Rules popup from the HUD background opacity (0 .. 0.6): 0.88 .. 1.0, so it follows
    the HUD look but always stays readable over the game."""
    try:
        v = float(hud_bg)
    except (TypeError, ValueError):
        v = 0.0
    v = 0.0 if v != v else max(0.0, min(0.6, v))
    return round(0.88 + 0.12 * v / 0.6, 2)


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
