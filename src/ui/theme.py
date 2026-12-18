"""Single UI configuration: colors, fonts, logo path, client-title prefix, global QSS.

Everything visual lives here; pages/widgets import tokens, never hard-code colors.
Classic theme: flat, dark, high contrast: no gradients, no shadows, no decorative animation.
Liquid Glass 3D (v1.1.2, opt-in): the same layout and tokens with layered translucent "glass" surfaces appended as a
second QSS block (see `glass_qss`); the native Windows backdrop is handled by `src.ui.dwm`.
"""
from __future__ import annotations

from pathlib import Path

from src.client_registry import TITLE_PREFIX as CLIENT_TITLE_PREFIX  # shown in previews; real value lives in settings

APP_NAME = "Erebus"

# ---- paths (replace assets/logo.svg or assets/logo.png with your own logo) ----
import sys

# Dev: repo root. Frozen (PyInstaller): sys._MEIPASS.
ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
ASSETS = ROOT / "assets"
UI_ASSETS = ASSETS / "ui"
LOGO_CANDIDATES = (ASSETS / "logo.png", ASSETS / "logo.svg")
ICON_PATH = ASSETS / "icon.ico"


def asset_path(name: str) -> Path:
    """assets/<name>, valid both in dev and inside a PyInstaller bundle."""
    return ASSETS / name

# ---- palette: warm-deep carbon scale, hairline borders ----
SIDEBAR_BG = "#0D0F12"        # sidebar / titlebar
SIDEBAR_BORDER = "#222630"
BG = "#121419"                # main canvas
CARD = "#181B22"              # raised surface / panel
CARD_BORDER = "#222630"       # 1px hairline divider
DIVIDER = CARD_BORDER
INPUT_BG = "#101217"          # inputs / fields
INPUT_BORDER = "#262A34"
INPUT_BG_IN_CARD = INPUT_BG
HOVER = "#1E222B"
ACTIVE_BG = "#1A1E26"         # selected nav item
BTN_BG = "#1B1F27"            # secondary buttons
BTN_BORDER = "#2E3340"
TEXT = "#ECEEF2"
TEXT_MUTED = "#9CA3AF"        # secondary text, always readable on BG / CARD
TEXT_FAINT = "#6B7280"        # disabled / placeholder only
SECTION = "#8B94A5"           # uppercase section labels
OK = "#3DD68C"
WARN = "#F0B429"
ERR = "#F25F5C"
DIFF_CYAN = "#38BDF8"         # changed vs previous frame
DIFF_AMBER = "#F59E0B"        # changed vs baseline

# Accent presets (Settings -> Appearance, stored as `ui_accent`).
# accent = focus rings / active nav bar / icons; primary_* = the filled button of a view (white text, >= 4.5:1).
ACCENT_PRESETS = {
    "steel": dict(label="Steel", accent="#3B82F6", hover="#60A5FA", primary="#2563EB", primary_hover="#3B82F6",
                  primary_pressed="#1D4ED8", primary_fg="#FFFFFF", primary_border="#2563EB"),
    "crimson": dict(label="Crimson", accent="#EF4444", hover="#F87171", primary="#DC2626", primary_hover="#EF4444",
                    primary_pressed="#B91C1C", primary_fg="#FFFFFF", primary_border="#DC2626"),
    "emerald": dict(label="Emerald", accent="#10B981", hover="#34D399", primary="#047857", primary_hover="#059669",
                    primary_pressed="#065F46", primary_fg="#FFFFFF", primary_border="#047857"),
    "graphite": dict(label="Graphite", accent="#A1A8B8", hover="#C3C8D4", primary="#272A33", primary_hover="#323643",
                     primary_pressed="#1E2028", primary_fg="#F3F4F6", primary_border="#4A5060"),
}
ACCENT_ALIASES = {"obsidian": "steel", "violet": "steel"}      # presets from earlier builds
DEFAULT_ACCENT = "steel"
ACCENT = ACCENT_HOVER = PRIMARY = PRIMARY_HOVER = PRIMARY_PRESSED = PRIMARY_FG = PRIMARY_BORDER = ""
ACCENT_NAME = DEFAULT_ACCENT


def resolve_accent(name) -> str:
    """Canonical preset key for a stored value (old names map to their successor, unknown -> default)."""
    name = ACCENT_ALIASES.get(str(name), str(name))
    return name if name in ACCENT_PRESETS else DEFAULT_ACCENT


def set_accent(name: str) -> str:
    """Switch the accent preset (unknown names fall back to the default). Returns the applied name.
    Callers re-apply build_qss() / retint icons afterwards."""
    global ACCENT, ACCENT_HOVER, PRIMARY, PRIMARY_HOVER, PRIMARY_PRESSED, PRIMARY_FG, PRIMARY_BORDER, ACCENT_NAME
    name = resolve_accent(name)
    a = ACCENT_PRESETS[name]
    ACCENT, ACCENT_HOVER = a["accent"], a["hover"]
    PRIMARY, PRIMARY_HOVER, PRIMARY_PRESSED = a["primary"], a["primary_hover"], a["primary_pressed"]
    PRIMARY_FG, PRIMARY_BORDER = a["primary_fg"], a["primary_border"]
    ACCENT_NAME = name
    return name


WORLD_PALETTE: dict | None = None      # v1.2.0 Dynamic Chameleon: world palette over the user's preset (glass only)


def apply_palette(p: dict | None) -> None:
    """Dynamic Chameleon: paint the accent / primary tokens (and the glass tint) with a world palette, or restore the
    user's own preset with None. `ACCENT_NAME` always stays the user's preset. Callers restyle afterwards."""
    global ACCENT, ACCENT_HOVER, PRIMARY, PRIMARY_HOVER, PRIMARY_PRESSED, PRIMARY_FG, PRIMARY_BORDER, WORLD_PALETTE
    if not p:
        WORLD_PALETTE = None
        set_accent(ACCENT_NAME)
        return
    WORLD_PALETTE = dict(p)
    ACCENT, ACCENT_HOVER = p["accent"], p["hover"]
    PRIMARY, PRIMARY_HOVER, PRIMARY_PRESSED = p["primary"], p["primary_hover"], p["primary_pressed"]
    PRIMARY_FG, PRIMARY_BORDER = p["primary_fg"], p["primary_border"]


def current_palette() -> dict:
    """The accent / primary tokens in use (palette dict shape; tint = the glass tint colour)."""
    return {"accent": ACCENT, "hover": ACCENT_HOVER, "primary": PRIMARY, "primary_hover": PRIMARY_HOVER,
            "primary_pressed": PRIMARY_PRESSED, "primary_fg": PRIMARY_FG, "primary_border": PRIMARY_BORDER,
            "tint": glass_tint(), "world": (WORLD_PALETTE or {}).get("world", ""),
            "label": (WORLD_PALETTE or {}).get("label", "")}


def _lum(hex_rgb: str) -> float:
    h = hex_rgb.lstrip("#")
    c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    c = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def contrast_ratio(a: str, b: str) -> float:
    """WCAG contrast ratio between two '#RRGGBB' colours (1..21)."""
    hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


set_accent(DEFAULT_ACCENT)

# ---- UI themes (Settings -> Appearance, stored as `ui_theme`, applied live) ----
THEMES = {"classic": "Classic dark", "liquid_glass": "Liquid Glass 3D"}
DEFAULT_THEME = "classic"
GLASS_TINTS = ("accent", "neutral", "cool", "warm")
_TINT_HEX = {"neutral": "#9CA3AF", "cool": "#38BDF8", "warm": "#F59E0B"}
GLASS_INTENSITY_RANGE = (0.2, 1.0)
DEFAULT_GLASS_INTENSITY = 0.6
DEFAULT_GLASS_TINT = "accent"
THEME_NAME = DEFAULT_THEME
GLASS_INTENSITY = DEFAULT_GLASS_INTENSITY
GLASS_TINT = DEFAULT_GLASS_TINT


def resolve_theme(name) -> str:
    name = str(name or "").strip().lower().replace(" ", "_").replace("-", "_")
    return name if name in THEMES else DEFAULT_THEME


def clamp_glass_intensity(v) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return DEFAULT_GLASS_INTENSITY
    if f != f:
        return DEFAULT_GLASS_INTENSITY
    lo, hi = GLASS_INTENSITY_RANGE
    return round(min(hi, max(lo, f)), 2)


def resolve_tint(name) -> str:
    return name if name in GLASS_TINTS else DEFAULT_GLASS_TINT


CLASSIC_TEXT_MUTED = "#9CA3AF"
GLASS_TEXT_MUTED = "#B4BAC5"           # glass surfaces are lighter: secondary text one step brighter (>= 4.5:1)


def set_theme(name, intensity=None, tint=None) -> str:
    """Switch the UI theme (unknown -> classic). Callers re-apply build_qss() (restyle) and the DWM backdrop."""
    global THEME_NAME, GLASS_INTENSITY, GLASS_TINT, TEXT_MUTED
    THEME_NAME = resolve_theme(name)
    TEXT_MUTED = GLASS_TEXT_MUTED if THEME_NAME == "liquid_glass" else CLASSIC_TEXT_MUTED
    if intensity is not None:
        GLASS_INTENSITY = clamp_glass_intensity(intensity)
    if tint is not None:
        GLASS_TINT = resolve_tint(tint)
    return THEME_NAME


def is_glass() -> bool:
    return THEME_NAME == "liquid_glass"


def _rgb(hex_rgb: str) -> tuple[int, int, int]:
    h = hex_rgb.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _hex(rgb) -> str:
    return "#" + "".join(f"{max(0, min(255, int(round(c)))):02X}" for c in rgb)


def mix(a: str, b: str, k: float) -> str:
    """'#RRGGBB' a blended towards b by k (0..1)."""
    ra, rb = _rgb(a), _rgb(b)
    return _hex(tuple(x + (y - x) * k for x, y in zip(ra, rb)))


def over(top: str, alpha: float, below: str) -> str:
    """Opaque colour of `top` at `alpha` composited over `below` (contrast checks of translucent surfaces)."""
    return mix(below, top, alpha)


def glass_tint() -> str:
    if WORLD_PALETTE:                                  # v1.2.0: the world tints the glass reflections too
        return WORLD_PALETTE.get("tint") or ACCENT
    return ACCENT if GLASS_TINT == "accent" else _TINT_HEX[GLASS_TINT]


def glass_tokens(intensity: float | None = None) -> dict:
    """Colours / alphas of the glass block for an intensity (0.2..1). Alphas are 0..255 ints."""
    i = clamp_glass_intensity(GLASS_INTENSITY if intensity is None else intensity)
    tint = glass_tint()
    return {
        "i": i,
        "bg_top": mix("#06080F", tint, 0.04 + 0.05 * i),
        "bg_bottom": mix("#0E1322", tint, 0.05 + 0.06 * i),
        "surface": int(6 + 10 * i),                 # white veil of a glass card
        "surface_hi": int(12 + 18 * i),             # specular top of the card gradient
        "edge_hi": int(55 + 80 * i),                # top / left rim (light catching the glass thickness)
        "edge_lo": int(90 + 70 * i),                # bottom / right rim (shadow side)
        "side": int(120 + 70 * i),                  # sidebar / header dark glass
        "input": int(70 + 60 * i),                  # inset fields (darker than the card)
        "tint": tint,
    }


def glass_card_hex(intensity: float | None = None) -> str:
    """Brightest opaque colour a glass card can show (its specular top over the lighter background stop)."""
    g = glass_tokens(intensity)
    return over("#FFFFFF", g["surface_hi"] / 255, g["bg_bottom"])


def glass_qss() -> str:
    """Liquid Glass 3D overrides, appended after the classic rules (same selectors, later wins). Border radius stays
    <= 10 px; text colours are the classic ones (contrast is checked against `glass_card_hex`)."""
    g = glass_tokens()
    a, hi, ehi, elo, side, inp = g["surface"], g["surface_hi"], g["edge_hi"], g["edge_lo"], g["side"], g["input"]
    tr, tg, tb = _rgb(g["tint"])
    glass = (f"qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(255,255,255,{hi}), stop:0.45 rgba(255,255,255,{a}),"
             f" stop:1 rgba(255,255,255,{max(4, a // 2)}))")
    bevel = (f"border-top: 1px solid rgba(255,255,255,{ehi}); border-left: 1px solid rgba(255,255,255,{ehi // 2});"
             f" border-bottom: 1px solid rgba(0,0,0,{elo}); border-right: 1px solid rgba(0,0,0,{elo // 2});")
    btn = (f"qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(255,255,255,{hi + 10}), stop:1 rgba(255,255,255,{a}))")
    btn_hover = (f"qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba({tr},{tg},{tb},{60 + int(50 * g['i'])}),"
                 f" stop:1 rgba(255,255,255,{a + 10}))")
    prim = (f"qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {PRIMARY_HOVER}, stop:0.5 {PRIMARY}, stop:1 {PRIMARY_PRESSED})")
    return f"""
/* ---- Liquid Glass 3D ---- */
QWidget#Root, QMainWindow, QDialog {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {g['bg_top']}, stop:1 {g['bg_bottom']}); }}
QWidget#Content, QFrame#Pane {{ background: transparent; }}
QFrame#Sidebar {{ background: rgba(6,9,18,{side}); border: none; border-right: 1px solid rgba(255,255,255,{ehi // 2}); }}
QWidget#TopHeader {{ background: rgba(6,9,18,{side // 2}); border-bottom: 1px solid rgba(255,255,255,{ehi // 3}); }}
QPushButton#Nav:hover {{ background: rgba(255,255,255,{a + 14}); color: {TEXT}; }}
QPushButton#Nav:checked {{ background: {glass}; color: {TEXT}; border-left: 2px solid {ACCENT}; }}
QFrame#Group {{ background: transparent; border: none; border-top: 1px solid rgba(255,255,255,{ehi // 2}); }}
QFrame#Card, QFrame#SyncBar, QFrame#HealthTile, QFrame#CopyRow {{ background: {glass}; {bevel} border-radius: 10px; }}
QFrame#SyncBar {{ border-left: 3px solid {ACCENT}; }}
QFrame#UpdateBanner {{ background: {glass}; border-bottom: 1px solid {ACCENT}; }}
QFrame#PaneHead, QFrame#Toolbar {{ background: rgba(6,9,18,{side // 2}); border-color: rgba(255,255,255,{ehi // 3}); }}
QFrame#EmptyState {{ background: rgba(255,255,255,{a // 2}); border: 1px dashed rgba(255,255,255,{ehi}); border-radius: 10px; }}
QPushButton#Btn {{ background: {btn}; {bevel} border-radius: 7px; color: {TEXT}; }}
QPushButton#Btn:hover {{ background: {btn_hover}; border-top: 1px solid rgba(255,255,255,{min(255, ehi + 40)}); color: {TEXT}; }}
QPushButton#Btn:pressed {{ background: rgba(0,0,0,{inp}); border-top: 1px solid rgba(0,0,0,{elo}); border-bottom: 1px solid rgba(255,255,255,{ehi // 2}); color: {TEXT}; }}
QPushButton#Btn:checked {{ background: {btn_hover}; border: 1px solid {ACCENT}; color: {TEXT}; }}
QPushButton#BtnPrimary, QPushButton[primary="true"] {{ background: {prim}; border: 1px solid {PRIMARY_BORDER}; border-top: 1px solid rgba(255,255,255,{ehi}); border-radius: 7px; color: {PRIMARY_FG}; }}
QPushButton#BtnPrimary:hover, QPushButton[primary="true"]:hover {{ background: {PRIMARY_HOVER}; border-top: 1px solid rgba(255,255,255,{min(255, ehi + 50)}); color: {PRIMARY_FG}; }}
QPushButton#BtnPrimary:pressed, QPushButton[primary="true"]:pressed {{ background: {PRIMARY_PRESSED}; color: {PRIMARY_FG}; }}
QPushButton#Btn:disabled, QPushButton#BtnPrimary:disabled, QPushButton[primary="true"]:disabled {{ background: rgba(255,255,255,{a // 2}); border: 1px solid rgba(255,255,255,{a}); color: {TEXT_FAINT}; }}
QPushButton#Seg {{ background: rgba(0,0,0,{inp // 2}); border: 1px solid rgba(255,255,255,{ehi // 2}); }}
QPushButton#Seg:hover {{ background: rgba(255,255,255,{a + 14}); color: {TEXT}; }}
QPushButton#Seg:checked {{ background: {prim}; border-color: {PRIMARY_BORDER}; color: {PRIMARY_FG}; }}
QLineEdit, QComboBox, QDoubleSpinBox, QSpinBox, QPlainTextEdit, QTextEdit {{ background: rgba(0,0,0,{inp});
    border: 1px solid rgba(255,255,255,{ehi // 3}); border-top: 1px solid rgba(0,0,0,{elo}); border-bottom: 1px solid rgba(255,255,255,{ehi // 2}); }}
QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus, QSpinBox:focus {{ border: 1px solid {ACCENT}; }}
QFrame#Card QLineEdit, QFrame#Card QComboBox, QFrame#Card QSpinBox, QFrame#Card QDoubleSpinBox {{ background: rgba(0,0,0,{inp}); }}
QComboBox QAbstractItemView, QMenu, QToolTip {{ background: {mix(g['bg_bottom'], '#FFFFFF', 0.06)}; border: 1px solid rgba(255,255,255,{ehi}); }}
QTableWidget, QTreeWidget {{ background: rgba(0,0,0,{inp // 2}); alternate-background-color: transparent; }}
QTableWidget::item:selected, QTreeWidget::item:selected {{ background: rgba({tr},{tg},{tb},{50 + int(40 * g['i'])}); }}
QHeaderView::section {{ background: rgba(6,9,18,{side}); border-bottom: 1px solid rgba(255,255,255,{ehi // 2}); }}
QLabel#Badge, QLabel#StatusBadge {{ background: rgba(255,255,255,{a}); border: 1px solid rgba(255,255,255,{ehi // 2}); }}
QProgressBar {{ background: rgba(0,0,0,{inp}); border: 1px solid rgba(255,255,255,{ehi // 3}); }}
QProgressBar::chunk {{ background: {prim}; }}
QCheckBox::indicator {{ background: rgba(0,0,0,{inp}); border: 1px solid rgba(255,255,255,{ehi // 2}); }}
QCheckBox::indicator:checked {{ background: {prim}; border: 1px solid {PRIMARY_BORDER}; }}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{ background: rgba(255,255,255,{ehi // 2}); }}
QSplitter::handle {{ background: rgba(255,255,255,{ehi // 3}); }}
"""

# ---- metrics ----
SIDEBAR_W = 200
TITLEBAR_H = 38
RADIUS = 6                    # panels
RADIUS_SM = 4                 # buttons / inputs
ICON = 16
CONTROL_H = 30

# ---- fonts (first installed family wins; QSS keeps the whole stack as fallback) ----
UI_FONT_STACK = ("Segoe UI", "Segoe UI Variable Text", "Inter")
MONO_FONT_STACK = ("Cascadia Mono", "JetBrains Mono", "Consolas")
UI_FONT = UI_FONT_STACK[0]
MONO_FONT = MONO_FONT_STACK[2]
FONT_PX = 13
FONT_PT = 9.75                # ~13px at 96 dpi (QFont users)


def resolve_fonts() -> None:
    """Pick the first installed family of each stack (needs a QGuiApplication; silently keeps defaults otherwise)."""
    global UI_FONT, MONO_FONT
    try:
        from PyQt6.QtGui import QFontDatabase, QGuiApplication
        if QGuiApplication.instance() is None:
            return
        have = set(QFontDatabase.families())
        UI_FONT = next((f for f in UI_FONT_STACK if f in have), UI_FONT_STACK[0])
        MONO_FONT = next((f for f in MONO_FONT_STACK if f in have), MONO_FONT_STACK[2])
    except Exception:
        pass


def _stack(first: str, stack: tuple, generic: str) -> str:
    names = [first] + [f for f in stack if f != first]
    return ", ".join(f'"{n}"' for n in names) + f", {generic}"


HOOK_COLORS = {"ok": OK, "pending": WARN, "launching": WARN, "failed": ERR,
               "unhooked": TEXT_FAINT, "unknown": TEXT_FAINT}
HOOK_TEXT = {"ok": "Hook active", "pending": "Hooking", "launching": "Launching", "failed": "Hook failed",
             "unhooked": "Not hooked", "unknown": "Unknown"}


def legacy_theme_dict() -> dict:
    """Maps this palette onto the legacy theme keys so hosted legacy pages match the shell."""
    return {"bg_color": BG, "alt_bg": CARD, "text_color": TEXT, "button_color": ACCENT,
            "stroke_color": TEXT_MUTED, "titlebar_bg": SIDEBAR_BG}


QSS_BEGIN, QSS_END = "/*SH-BEGIN*/", "/*SH-END*/"


def restyle(current: str) -> str:
    """Replace the shell's own QSS segment inside an application stylesheet (live accent switch)."""
    new = build_qss()
    if QSS_BEGIN in current and QSS_END in current:
        head, rest = current.split(QSS_BEGIN, 1)
        _old, tail = rest.split(QSS_END, 1)
        return head + new + tail
    return current + new


def _url(name: str) -> str:
    return f'url("{(UI_ASSETS / name).as_posix()}")'


def app_font():
    """Application font: Segoe UI 9pt (Segoe UI Variable Text as fallback)."""
    from PyQt6.QtGui import QFont
    f = QFont(UI_FONT, 9)
    f.setFamilies(list(UI_FONT_STACK))
    return f


def setup_app(app) -> None:
    """Fusion base style (no Win32 artifacts) + explicit font. Call before applying the stylesheet."""
    app.setStyle("Fusion")
    resolve_fonts()
    app.setFont(app_font())


def build_qss() -> str:
    resolve_fonts()
    ui, mono = _stack(UI_FONT, UI_FONT_STACK, "sans-serif"), _stack(MONO_FONT, MONO_FONT_STACK, "monospace")
    H = CONTROL_H
    chk, dn, up = _url("check.svg"), _url("chevron_down.svg"), _url("chevron_up.svg")
    return f"""{QSS_BEGIN}
* {{ font-family: {ui}; font-size: {FONT_PX}px; color: {TEXT}; }}
QWidget#Root {{ background: {BG}; border: none; }}
QPushButton#IconBtn {{ background: transparent; border: 1px solid transparent; border-radius: {RADIUS_SM}px; min-width: 28px; max-width: 28px; height: 28px; }}
QPushButton#IconBtn:hover {{ background: {HOVER}; border-color: {CARD_BORDER}; }}
QWidget#Content {{ background: {BG}; }}
QLabel {{ background: transparent; }}
QWidget#Bare {{ background: transparent; }}
QLabel#PageTitle {{ font-size: 18px; font-weight: 600; }}
QLabel#PageSub, QLabel#Muted {{ color: {TEXT_MUTED}; }}
QLabel#Hint {{ color: {TEXT_MUTED}; font-size: 12px; }}
QLabel#Section {{ color: {SECTION}; font-size: 11px; font-weight: 600; letter-spacing: 0.4px; }}
QLabel#Mono {{ font-family: {mono}; color: {TEXT_MUTED}; font-size: 12px; }}
QLabel#VersionTag {{ font-family: {mono}; color: {TEXT_FAINT}; font-size: 11px; }}
QFrame#Hairline {{ background: {DIVIDER}; border: none; min-height: 1px; max-height: 1px; }}

/* sidebar */
QFrame#Sidebar {{ background: {SIDEBAR_BG}; border: none; border-right: 1px solid {SIDEBAR_BORDER}; }}
QLabel#Brand {{ font-size: 13px; font-weight: 600; }}
QLabel#NavGroup {{ color: {SECTION}; font-size: 11px; font-weight: 600; letter-spacing: 0.4px; padding: 10px 16px 4px 16px; }}
QFrame#NavDivider {{ background: {SIDEBAR_BORDER}; border: none; min-height: 1px; max-height: 1px; margin: 6px 12px 0 12px; }}
QPushButton#Nav {{ background: transparent; border: none; border-left: 2px solid transparent; border-radius: 0;
    text-align: left; padding: 0 12px 0 14px; height: 30px; color: {TEXT_MUTED}; }}
QPushButton#Nav:hover {{ background: {HOVER}; color: {TEXT}; }}
QPushButton#Nav:checked {{ background: {ACTIVE_BG}; color: {TEXT}; border-left: 2px solid {ACCENT}; }}
QFrame#SidebarStatus {{ background: transparent; border: none; border-top: 1px solid {SIDEBAR_BORDER}; }}

/* titlebar (custom one is only used in legacy/frameless mode) */
QFrame#Titlebar {{ background: {SIDEBAR_BG}; border: none; border-bottom: 1px solid {SIDEBAR_BORDER}; }}
QLabel#TitlebarText {{ color: {TEXT_MUTED}; }}
QPushButton#WinBtn, QPushButton#WinClose {{ background: transparent; border: none; border-radius: 0; min-width: 44px; max-width: 44px; height: {TITLEBAR_H - 1}px; }}
QPushButton#WinBtn:hover {{ background: {HOVER}; }}
QPushButton#WinClose:hover {{ background: {ERR}; }}

/* flat groups (settings / tool pages): hairline on top, no box */
QFrame#Group {{ background: transparent; border: none; border-top: 1px solid {DIVIDER}; }}
QFrame#Group QLabel {{ background: transparent; }}
/* list rows (client cards): the only boxed surface */
QFrame#Card {{ background: {CARD}; border: 1px solid {CARD_BORDER}; border-radius: {RADIUS}px; }}
QFrame#Card QLabel {{ background: transparent; }}
QFrame#HealthTile {{ background: {INPUT_BG}; border: 1px solid {CARD_BORDER}; border-radius: 8px; }}
QFrame#HealthTile QLabel {{ background: transparent; }}
QFrame#UpdateBanner {{ background: {ACTIVE_BG}; border-bottom: 1px solid {ACCENT}; }}
QFrame#UpdateBanner QLabel {{ background: transparent; }}
/* multi-client sync bar (Workspace): boxed, accent edge, always at the top of the page */
QFrame#SyncBar {{ background: {CARD}; border: 1px solid {CARD_BORDER}; border-left: 3px solid {ACCENT}; border-radius: {RADIUS}px; }}
QFrame#SyncBar QLabel {{ background: transparent; }}
QFrame#SyncBar QWidget#Bare {{ background: transparent; }}
QLabel#SyncCount {{ color: {TEXT_MUTED}; border: 1px solid {CARD_BORDER}; border-radius: {RADIUS_SM}px; padding: 1px 8px; }}
QLabel#SyncCount[ready="true"] {{ color: {TEXT}; border-color: {ACCENT}; }}
QLabel#Strong {{ font-weight: 600; color: {TEXT}; }}
QFrame#Card QLineEdit, QFrame#Card QComboBox, QFrame#Card QSpinBox, QFrame#Card QDoubleSpinBox {{ background: {INPUT_BG}; }}
QFrame#CopyRow {{ background: {CARD}; border: 1px solid {CARD_BORDER}; border-radius: 5px; }}
QFrame#CopyRow QLabel {{ background: transparent; }}
QFrame#EmptyState {{ background: transparent; border: 1px dashed {INPUT_BORDER}; border-radius: {RADIUS}px; }}
QFrame#EmptyState QLabel {{ background: transparent; }}
QLabel#CardTitle {{ font-size: 14px; font-weight: 600; }}
QLabel#Badge {{ background: {INPUT_BG}; border: 1px solid {CARD_BORDER}; border-radius: 4px;
    color: {TEXT_MUTED}; padding: 1px 6px; font-size: 11px; font-family: {mono}; }}
QLabel#StatusBadge {{ background: {CARD}; border: 1px solid {CARD_BORDER}; border-radius: 10px;
    color: {TEXT_MUTED}; padding: 2px 10px; font-size: 12px; }}
QLabel#ErrorText {{ color: {ERR}; font-size: 12px; }}

/* flat panes / toolbars (RE Studio) */
QFrame#Pane {{ background: {BG}; border: none; }}
QFrame#PaneHead {{ background: {SIDEBAR_BG}; border: none; border-bottom: 1px solid {CARD_BORDER}; }}
QFrame#Toolbar {{ background: {SIDEBAR_BG}; border: none; border-top: 1px solid {CARD_BORDER}; border-bottom: 1px solid {CARD_BORDER}; }}
QFrame#Toolbar QPushButton {{ padding: 0 10px; }}
QFrame#VSep {{ background: {CARD_BORDER}; border: none; min-width: 1px; max-width: 1px; }}
QFrame#TabStrip {{ background: transparent; border: none; border-bottom: 1px solid {CARD_BORDER}; }}
QPushButton#TabBtn {{ background: transparent; border: none; border-bottom: 2px solid transparent; border-radius: 0;
    padding: 0 14px; height: {H + 2}px; color: {TEXT_MUTED}; }}
QPushButton#TabBtn:hover {{ color: {TEXT}; }}
QPushButton#TabBtn:checked {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; }}
QSplitter::handle {{ background: {CARD_BORDER}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QSplitter::handle:vertical {{ height: 1px; }}

/* buttons: explicit colour in every state so no global rule can override the label */
QPushButton#Btn {{ background: {BTN_BG}; border: 1px solid {BTN_BORDER}; border-radius: {RADIUS_SM}px;
    padding: 0 14px; height: {H}px; color: {TEXT}; }}
QPushButton#Btn:hover {{ background: {HOVER}; border-color: {TEXT_FAINT}; color: {TEXT}; }}
QPushButton#Btn:pressed {{ background: {INPUT_BG}; color: {TEXT}; }}
QPushButton#Btn:checked {{ background: {HOVER}; border-color: {ACCENT}; color: {TEXT}; }}
QPushButton#BtnPrimary, QPushButton[primary="true"] {{ background: {PRIMARY}; border: 1px solid {PRIMARY_BORDER}; border-radius: {RADIUS_SM}px;
    padding: 0 14px; height: {H}px; color: {PRIMARY_FG}; font-weight: 600; }}
QPushButton#BtnPrimary:hover, QPushButton[primary="true"]:hover {{ background: {PRIMARY_HOVER}; border-color: {PRIMARY_HOVER}; color: {PRIMARY_FG}; }}
QPushButton#BtnPrimary:pressed, QPushButton[primary="true"]:pressed {{ background: {PRIMARY_PRESSED}; border-color: {PRIMARY_PRESSED}; color: {PRIMARY_FG}; }}
QPushButton#BtnPrimary:focus, QPushButton[primary="true"]:focus {{ color: {PRIMARY_FG}; }}
QPushButton#Seg {{ background: {INPUT_BG}; border: 1px solid {BTN_BORDER}; padding: 0 14px; height: {H}px; color: {TEXT_MUTED}; border-radius: 0; }}
QPushButton#Seg:hover {{ color: {TEXT}; background: {HOVER}; }}
QPushButton#Seg:checked {{ background: {PRIMARY}; border-color: {PRIMARY_BORDER}; color: {PRIMARY_FG}; font-weight: 600; }}
QLineEdit {{ background: {INPUT_BG}; border: 1px solid {INPUT_BORDER}; border-radius: {RADIUS_SM}px;
    padding: 0 10px; height: {H}px; selection-background-color: {ACCENT}; }}
QLineEdit:focus {{ border-color: {ACCENT}; }}

QTableWidget {{ background: {BG}; border: none; gridline-color: transparent; alternate-background-color: {BG};
    selection-background-color: {HOVER}; selection-color: {TEXT}; outline: none; }}
QTableWidget::item {{ padding: 0 8px; border: none; }}
QTableWidget::item:selected {{ background: {HOVER}; border-left: 2px solid {ACCENT}; }}
QTreeWidget {{ background: {BG}; border: none; outline: none;
    selection-background-color: {HOVER}; selection-color: {TEXT}; }}
QTreeWidget::item {{ padding: 3px 4px; }}
QTreeWidget::item:selected {{ background: {HOVER}; border-left: 2px solid {ACCENT}; }}
QHeaderView::section {{ background: {SIDEBAR_BG}; color: {TEXT_MUTED}; border: none; border-bottom: 1px solid {CARD_BORDER};
    padding: 6px 8px; font-size: 11px; font-weight: 600; }}
QPlainTextEdit, QTextEdit {{ background: {INPUT_BG}; border: 1px solid {INPUT_BORDER}; border-radius: {RADIUS_SM}px; padding: 4px 8px;
    font-family: {mono}; font-size: 12px; selection-background-color: {ACCENT}; }}
QComboBox, QDoubleSpinBox, QSpinBox {{ background: {INPUT_BG}; border: 1px solid {INPUT_BORDER}; border-radius: {RADIUS_SM}px;
    padding: 0 10px; height: {H}px; selection-background-color: {ACCENT}; }}
QComboBox:focus, QDoubleSpinBox:focus, QSpinBox:focus {{ border-color: {ACCENT}; }}
QComboBox {{ padding-right: 26px; combobox-popup: 0; }}
QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: center right; border: none; width: 24px; }}
QComboBox::down-arrow {{ image: {dn}; width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{ background: {CARD}; border: 1px solid {CARD_BORDER}; selection-background-color: {HOVER}; selection-color: {TEXT}; outline: none; padding: 2px; }}
QDoubleSpinBox, QSpinBox {{ padding-right: 22px; }}
QDoubleSpinBox::up-button, QSpinBox::up-button {{ subcontrol-origin: border; subcontrol-position: top right; width: 18px; border: none; background: transparent; }}
QDoubleSpinBox::down-button, QSpinBox::down-button {{ subcontrol-origin: border; subcontrol-position: bottom right; width: 18px; border: none; background: transparent; }}
QDoubleSpinBox::up-arrow, QSpinBox::up-arrow {{ image: {up}; width: 9px; height: 9px; }}
QDoubleSpinBox::down-arrow, QSpinBox::down-arrow {{ image: {dn}; width: 9px; height: 9px; }}
QProgressBar {{ background: {INPUT_BG}; border: 1px solid {CARD_BORDER}; border-radius: 3px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 3px; }}
QPushButton#UpdateBadge {{ background: transparent; border: 1px solid {ACCENT}; border-radius: {RADIUS_SM}px; color: {ACCENT_HOVER};
    padding: 3px 8px; text-align: left; font-size: 12px; }}
QPushButton#UpdateBadge:hover {{ background: {HOVER}; }}
QDialog {{ background: {BG}; }}
QMenu {{ background: {CARD}; border: 1px solid {CARD_BORDER}; padding: 4px; }}
QMenu::item {{ padding: 5px 18px; border-radius: 4px; }}
QMenu::item:selected {{ background: {HOVER}; }}
QMenu::item:disabled {{ color: {TEXT_FAINT}; }}
QCheckBox {{ color: {TEXT}; spacing: 8px; background: transparent; }}
QCheckBox:disabled {{ color: {TEXT_FAINT}; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {BTN_BORDER}; border-radius: 4px; background: {INPUT_BG}; }}
QCheckBox::indicator:hover {{ border-color: {ACCENT}; }}
QCheckBox::indicator:checked {{ background: {PRIMARY}; border: 1px solid {PRIMARY_BORDER}; image: {chk}; }}
QCheckBox::indicator:checked:hover {{ background: {PRIMARY_HOVER}; }}
QCheckBox::indicator:disabled {{ background: {BG}; border-color: {CARD_BORDER}; }}
QPushButton#Btn:disabled, QPushButton#BtnPrimary:disabled, QPushButton[primary="true"]:disabled {{ background: {BTN_BG}; border-color: {CARD_BORDER}; color: {TEXT_FAINT}; }}

QScrollArea {{ background: transparent; border: none; }}
QScrollBar:vertical {{ width: 8px; background: transparent; margin: 0; }}
QScrollBar::handle:vertical {{ background: {BTN_BORDER}; border-radius: 4px; min-height: 24px; }}
QScrollBar::handle:vertical:hover {{ background: {TEXT_FAINT}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QScrollBar:horizontal {{ height: 8px; background: transparent; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {BTN_BORDER}; border-radius: 4px; min-width: 24px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
QToolTip {{ background: {CARD}; color: {TEXT}; border: 1px solid {CARD_BORDER}; padding: 4px 6px; }}
{glass_qss() if is_glass() else ""}{QSS_END}"""
