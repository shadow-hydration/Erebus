"""Remappable global key that shows / hides the app window (`overlay_hotkey` setting, default `Insert`).

Pure helpers (no Qt, no Win32): normalise a spec, convert a captured Keycode binding, detect collisions."""
from __future__ import annotations

import re

DEFAULT = "Insert"
FIXED_RESERVED = {f"Ctrl+Alt+{i}": n for i, n in enumerate(("Questing", "Farming", "Pet"), start=1)}  # profile hotkeys

_MOD_ORDER = (("ctrl", "Ctrl"), ("alt", "Alt"), ("shift", "Shift"), ("win", "Win"))
_MOD_ALIAS = {"ctrl": "ctrl", "control": "ctrl", "alt": "alt", "shift": "shift", "win": "win"}
# canonical spec name -> wizwalker Keycode name (the naming used by the stored action bindings)
_NAMED = {"Insert": "INSERT", "Delete": "DELETE", "Home": "HOME", "End": "END", "Pause": "PAUSE",
          "ScrollLock": "SCROLL", "PageUp": "PRIOR", "PageDown": "NEXT", "Space": "SPACE", "Tab": "TAB"}
_NAMED_LOWER = {k.lower(): k for k in _NAMED}
_KC_TO_SPEC = {v: k for k, v in _NAMED.items()}
_DIGITS = ["ZERO", "ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX", "SEVEN", "EIGHT", "NINE"]
_BARE_OK = set(_NAMED) - {"Space", "Tab"}          # may be used with no modifier (F-keys too)


class HotkeyError(ValueError):
    """`code` is one of: empty, invalid, needs_modifier, conflict."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail = code, detail


def _split(spec: str) -> tuple[list[str], str]:
    parts = [p.strip() for p in (spec or "").split("+") if p.strip()]
    if not parts:
        raise HotkeyError("empty")
    mods: list[str] = []
    key = ""
    for p in parts:
        low = p.lower()
        if low in _MOD_ALIAS:
            if _MOD_ALIAS[low] not in mods:
                mods.append(_MOD_ALIAS[low])
        elif key:
            raise HotkeyError("invalid", spec)
        elif low in _NAMED_LOWER:
            key = _NAMED_LOWER[low]
        elif re.fullmatch(r"f([1-9]|1[0-9]|2[0-4])", low):
            key = low.upper()
        elif len(low) == 1 and low.isalnum() and low.isascii():
            key = low.upper()
        else:
            raise HotkeyError("invalid", p)
    if not key:
        raise HotkeyError("invalid", spec)
    return mods, key


def normalize(spec: str) -> str:
    """'ctrl+shift+f5' -> 'Ctrl+Shift+F5'. Raises HotkeyError (empty / invalid / needs_modifier)."""
    mods, key = _split(spec)
    if not mods and not (key in _BARE_OK or re.fullmatch(r"F\d+", key)):
        raise HotkeyError("needs_modifier", key)       # a bare letter / digit / Space would eat normal typing
    return "+".join([label for m, label in _MOD_ORDER if m in mods] + [key])


def from_capture(key: str | None, mods: list[str] | None) -> str:
    """HotkeyCapture result (Keycode name + ['SHIFT', 'CTRL', 'ALT']) -> spec string (not validated)."""
    if not key:
        raise HotkeyError("empty")
    k = str(key).upper()
    name = _KC_TO_SPEC.get(k) or (str(_DIGITS.index(k)) if k in _DIGITS else k)
    return "+".join([*(str(m).capitalize() for m in (mods or [])), name])


def _binding_sig(binding: dict) -> tuple[frozenset, str]:
    return (frozenset(_MOD_ALIAS.get(str(m).lower(), str(m).lower()) for m in binding.get("modifiers") or []),
            str(binding.get("key", "")).strip().upper())


def _spec_sig(spec: str) -> tuple[frozenset, str]:
    mods, key = _split(spec)
    if key in _NAMED:
        kc = _NAMED[key]
    elif key.isdigit():
        kc = _DIGITS[int(key)]
    else:
        kc = key
    return frozenset(mods), kc


def find_conflict(spec: str, hotkeys: dict | None, reserved: dict | None = None) -> str | None:
    """Action id (or reserved label) already using this combination, else None. `reserved` = {spec: label} of the
    other global keys (window key <-> Mini-Map key)."""
    sig = _spec_sig(spec)
    for aid, b in (hotkeys or {}).items():
        if b and _binding_sig(b) == sig:
            return aid
    canon = normalize(spec)
    for other, label in (reserved or {}).items():
        try:
            if other and normalize(other) == canon:
                return label
        except HotkeyError:
            continue
    return FIXED_RESERVED.get(canon)


def validate(spec: str, hotkeys: dict | None, reserved: dict | None = None) -> str:
    """Canonical spec, or raises HotkeyError (empty / invalid / needs_modifier / conflict)."""
    canon = normalize(spec)
    other = find_conflict(canon, hotkeys, reserved)
    if other:
        raise HotkeyError("conflict", other)
    return canon


def conflicts_with_action_binding(overlay_spec: str, key: str | None, mods: list[str] | None) -> bool:
    """True if binding an action to (key, mods) would collide with the current overlay key."""
    if not key:
        return False
    try:
        return _spec_sig(overlay_spec) == _binding_sig({"key": key, "modifiers": mods or []})
    except HotkeyError:
        return False


SLOT = "overlay"
MINIMAP_SLOT = "minimap"
MINIMAP_DEFAULT = "Alt+M"        # free in the default action bindings, the window key and the Ctrl+Alt+1-3 profiles


def apply(native, spec: str | None, cb, logger=None, *, slot: str = SLOT, default: str = DEFAULT) -> bool:
    """(Re)register a global hotkey slot (window key, Mini-Map key) on a GlobalHotkeys-like `native`. The slot swap
    releases the previous key first, so repeated calls never stack callbacks; on failure the previous key stays."""
    try:
        canon = normalize(spec or default)
        ok = bool(native.register(canon, cb, slot=slot))
        if not ok and logger:
            logger.warning(f"{slot} hotkey '{canon}' is already in use by another application")
        return ok
    except ValueError as e:
        if logger:
            logger.warning(f"{slot} hotkey ignored: {e}")
        return False
