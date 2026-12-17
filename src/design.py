"""erebus design tokens. Flat, dense, technical. One accent colour."""

BG = "#0D0F12"          # main background
SURFACE = "#14181F"     # panels / inputs
ELEVATED = "#1A202A"    # hover / raised
BORDER = "#222834"      # 1px hard borders
TEXT = "#E5E9F0"
TEXT_MUTED = "#8B949E"
ACCENT = "#4DA3D9"      # active tab, enabled toggle, focus, active state ONLY
OK = "#3FB97A"
WARN = "#D29922"
ERR = "#E05A5A"

UI_FONT = "Segoe UI"
MONO_FONT = "Consolas"
MONO_FALLBACK = f"'{MONO_FONT}', 'JetBrains Mono', monospace"

DEFAULT_THEME = {
    "bg_color": BG,
    "alt_bg": SURFACE,
    "text_color": TEXT,
    "button_color": ACCENT,
    "stroke_color": TEXT_MUTED,
    "titlebar_bg": BG,
}

STATE_COLORS = {"ok": OK, "warn": WARN, "error": ERR, "idle": TEXT_MUTED, "active": ACCENT}
