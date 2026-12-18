"""Liquid Glass 3D "Dynamic Chameleon" (v1.2.0): pure colour logic, no Qt (unit tested).

* `world_of_zone(zone)`  -> canonical world key of a zone path ('Ahmarra/AH_Z07_AkashicCityB' -> 'ahmarra'), '' unknown.
* `palette_for(world)`   -> accent / hover / primary* / tint for that world, every colour checked for contrast:
  the accent (icons, focus rings, links) >= 4.5:1 on the darkest and the brightest glass surface, the white button text
  >= 4.5:1 on the primary fill. Unknown worlds give None: the user's own accent preset stays (graceful fallback).
* `blend(a, b, k)`       -> palette in between (fluid transition, k 0..1).
* `low_hp(hp, max_hp)` / `pulse_alpha(t)` -> the optional low-HP glass rim (red, soft pulse) of a wizard in combat."""
from __future__ import annotations

import math

BG = "#121419"                        # classic canvas: the darkest surface an accent is drawn on
GLASS_LIGHT = "#2F3950"               # brightest glass card (theme.glass_card_hex(1.0)), checked as well
WHITE = "#FFFFFF"
MIN_ACCENT_CONTRAST = 4.5
MIN_TEXT_CONTRAST = 4.5

# Curated base colour per world (the hue the palette is built from). Keys are lower-case world ids as they appear as the
# first part of a zone path; ALIASES maps spellings / zone-code prefixes onto them.
WORLD_BASE: dict[str, tuple[str, str]] = {
    "wizardcity": ("Wizard City", "#4F8CFF"),     # Ravenwood blue
    "krokotopia": ("Krokotopia", "#C98A4B"),      # sandstone
    "marleybone": ("Marleybone", "#C2654A"),      # brick and gas lamps
    "mooshu": ("MooShu", "#2FB38A"),              # jade
    "dragonspyre": ("Dragonspyre", "#F0642E"),    # lava
    "grizzleheim": ("Grizzleheim", "#6FA3B5"),    # fjord
    "celestia": ("Celestia", "#2EC4D6"),          # aqua glass domes
    "wysteria": ("Wysteria", "#B57EDC"),          # wisteria
    "zafaria": ("Zafaria", "#E8963A"),            # savanna sunset
    "avalon": ("Avalon", "#4CAF50"),              # forest
    "azteca": ("Azteca", "#8DB33A"),              # jungle lime
    "khrysalis": ("Khrysalis", "#B05CE6"),        # moth purple
    "polaris": ("Polaris", "#7CC4F5"),            # ice
    "mirage": ("Mirage", "#E07A5F"),              # desert rose
    "empyrea": ("Empyrea", "#7C6CF2"),            # starry violet
    "karamelle": ("Karamelle", "#F472B6"),        # candy
    "lemuria": ("Lemuria", "#38D9C0"),            # lagoon
    "novus": ("Novus", "#A3E635"),                # neon
    "wallaru": ("Wallaru", "#D97706"),            # outback ochre
    "aquila": ("Aquila", "#E5C07B"),              # marble and laurel
    "arcanum": ("Arcanum", "#8B7CF6"),            # arcane
    "darkmoor": ("Darkmoor", "#B8436A"),          # blood moon
    "ahmarra": ("Ahmarra", "#D4AF37"),            # pharaoh gold
}
ALIASES = {
    "dragonspire": "dragonspyre", "wizard_city": "wizardcity", "moo_shu": "mooshu", "krok": "krokotopia",
    "darkmoorcastle": "darkmoor", "castledarkmoor": "darkmoor",
}
# zone-code prefixes seen in zone names (only the unambiguous ones)
PREFIXES = {"wc": "wizardcity", "kt": "krokotopia", "mb": "marleybone", "ms": "mooshu", "ds": "dragonspyre",
            "gh": "grizzleheim", "cl": "celestia", "zf": "zafaria", "av": "avalon", "az": "azteca", "kr": "khrysalis",
            "pl": "polaris", "ah": "ahmarra", "dm": "darkmoor"}


def _norm(s: str) -> str:
    return "".join(ch for ch in str(s or "").lower() if ch.isalnum() or ch == "_")


def world_of_zone(zone: str) -> str:
    """Canonical world key of a zone path, '' when it cannot be told (housing, unknown worlds...)."""
    z = str(zone or "").replace("\\", "/").strip("/")
    if not z:
        return ""
    parts = [p for p in z.split("/") if p]
    head = _norm(parts[0])
    head = ALIASES.get(head, head)
    if head in WORLD_BASE:
        return head
    for p in parts:                                           # 'WC_Hub', 'AH_Z07_...', 'Housing_WC_...' in the path
        if "_" not in p:
            continue
        for code in _norm(p).split("_"):
            if code in PREFIXES:
                return PREFIXES[code]
    return ""


def world_label(world: str) -> str:
    return WORLD_BASE.get(world, ("", ""))[0]


# ------------------------------------------------------------------ colour helpers (same maths as theme.py)
def _rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _hex(rgb) -> str:
    return "#" + "".join(f"{max(0, min(255, int(round(c)))):02X}" for c in rgb)


def mix(a: str, b: str, k: float) -> str:
    ra, rb = _rgb(a), _rgb(b)
    k = max(0.0, min(1.0, float(k)))
    return _hex(tuple(x + (y - x) * k for x, y in zip(ra, rb)))


def _lum(h: str) -> float:
    c = [v / 255 for v in _rgb(h)]
    c = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _lift_until(c: str, ok, toward: str, step: float = 0.04) -> str:
    """Move `c` towards `toward` in small steps until ok(c) (at most fully)."""
    k = 0.0
    out = c
    while not ok(out) and k < 1.0:
        k = min(1.0, k + step)
        out = mix(c, toward, k)
    return out


def derive_palette(base: str) -> dict:
    """Accent preset dict (theme.ACCENT_PRESETS shape) + glass tint from one base colour, contrast guaranteed."""
    accent = _lift_until(base, lambda x: min(contrast(x, BG), contrast(x, GLASS_LIGHT)) >= MIN_ACCENT_CONTRAST, WHITE)
    hover = mix(accent, WHITE, 0.22)
    primary = _lift_until(base, lambda x: contrast(WHITE, x) >= MIN_TEXT_CONTRAST + 0.3, "#000000")
    primary_hover = mix(primary, accent, 0.18)
    if contrast(WHITE, primary_hover) < MIN_TEXT_CONTRAST:
        primary_hover = primary
    pressed = mix(primary, "#000000", 0.2)
    return {"accent": accent, "hover": hover, "primary": primary, "primary_hover": primary_hover,
            "primary_pressed": pressed, "primary_fg": WHITE, "primary_border": primary, "tint": base}


_CACHE: dict[str, dict] = {}


def palette_for(world: str) -> dict | None:
    """Curated, contrast-checked palette of a world; None = unknown (keep the user's accent)."""
    if world not in WORLD_BASE:
        return None
    if world not in _CACHE:
        _CACHE[world] = {**derive_palette(WORLD_BASE[world][1]), "world": world, "label": WORLD_BASE[world][0]}
    return dict(_CACHE[world])


PALETTE_KEYS = ("accent", "hover", "primary", "primary_hover", "primary_pressed", "primary_fg", "primary_border", "tint")


def blend(a: dict, b: dict, k: float) -> dict:
    """Palette between a (k=0) and b (k=1), every colour mixed; labels follow the target."""
    k = max(0.0, min(1.0, float(k)))
    out = {key: mix(a[key], b[key], k) for key in PALETTE_KEYS}
    out["world"], out["label"] = b.get("world", ""), b.get("label", "")
    return out


def ease(k: float) -> float:
    """Smooth-step easing of a 0..1 transition (soft start and end)."""
    k = max(0.0, min(1.0, float(k)))
    return k * k * (3 - 2 * k)


def transition_steps(restyle_ms: float, duration_ms: float = 800.0, frame_ms: float = 60.0) -> int:
    """How many restyles a transition can afford: fluid when the app stylesheet is cheap to apply, never more than ~25 %
    of the transition time spent restyling (a heavy window gets 2-3 visible steps instead of a stutter)."""
    if restyle_ms <= 0:
        return max(2, int(duration_ms / frame_ms))
    return max(2, min(int(duration_ms / frame_ms), int(duration_ms * 0.25 / restyle_ms)))


# ------------------------------------------------------------------ low-HP glass rim
LOW_HP_RATIO = 0.25
PULSE_PERIOD_S = 1.6
PULSE_MIN, PULSE_MAX = 40, 120          # rim alpha range (0..255): a soft red, never a flashing alarm
LOW_HP_RED = "#F25F5C"


def low_hp(hp, max_hp, ratio: float = LOW_HP_RATIO) -> bool:
    """True when a wizard is alive and under `ratio` of its max HP (unreadable / dead / 0 max -> False)."""
    try:
        hp, max_hp = float(hp), float(max_hp)
    except (TypeError, ValueError):
        return False
    if not (math.isfinite(hp) and math.isfinite(max_hp)) or max_hp <= 0 or hp <= 0:
        return False
    return hp / max_hp < ratio


def pulse_alpha(t: float, period: float = PULSE_PERIOD_S) -> int:
    """Rim alpha at time t (s): a slow sine between PULSE_MIN and PULSE_MAX."""
    s = 0.5 - 0.5 * math.cos(math.tau * (float(t) % period) / period)
    return int(round(PULSE_MIN + (PULSE_MAX - PULSE_MIN) * s))
