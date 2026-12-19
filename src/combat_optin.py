"""Combat module: strictly opt-in (v1.2.5 fix).

Field report: entering a battle with no script / bot / module on, the status bar showed `modules combat` and once the
Crown Shop opened. The logs show `[hotkey] triggered NINE -> toggle_combat`: the default Combat toggle was the plain
`9` key, polled while a Wizard101 window is focused (so a stray 9, e.g. next to the `8` Friend-TP key, switched the
Combat bot on and it started clicking cards). Now:
  * the default Combat hotkey is Ctrl+9 (not a typing key); a stored *untouched* old default (plain 9) is moved to it
    once, a key the user chose is kept;
  * `COMBAT` is the one switch the backend flips: only an explicit source (hotkey, GUI toggle, preset, profile, bot
    script, or the opt-in `combat_auto_start` setting) turns it on, every change is logged with its source;
  * `combat_auto_start` (Settings -> Combat, default OFF) starts Combat when a client enters a battle; only a real
    `True` counts, and any value stored before this fix (or a legacy auto-start key) is reset to OFF once;
  * every click issued from inside the Combat worker carries the owner "combat" (a context variable): the mouse
    handler refuses it while the switch is off, so a cancelled / stale worker can never click."""
from __future__ import annotations

import contextvars
import time
from typing import Callable, Optional

from loguru import logger

OLD_DEFAULT_HOTKEY = {"key": "NINE", "modifiers": []}
DEFAULT_HOTKEY = {"key": "NINE", "modifiers": ["CTRL"]}
AUTO_START_KEY = "combat_auto_start"
MIGRATED_KEY = "combat_optin_migrated"
LEGACY_AUTO_START_KEYS = ("auto_combat", "auto_start_combat", "combat_autostart", "auto_combat_on_battle")
EXPLICIT_SOURCES = ("hotkey", "gui", "preset", "profile", "script", "auto_start", "resume")

CLICK_OWNER: contextvars.ContextVar[str] = contextvars.ContextVar("erebus_click_owner", default="")


class CombatSwitch:
    """On / off state of the Combat module with the source of the last change (never on without a source)."""

    def __init__(self):
        self.enabled = False
        self.source = ""
        self.changed_at = 0.0
        self.history: list[tuple[bool, str]] = []

    def enable(self, source: str) -> bool:
        if source not in EXPLICIT_SOURCES:
            raise ValueError(f"combat can only be enabled explicitly, not by {source!r}")
        changed = not self.enabled
        self.enabled, self.source, self.changed_at = True, source, time.monotonic()
        self.history.append((True, source))
        if changed:
            logger.info(f"[combat] module ON (source: {source})")
        return changed

    def disable(self, source: str = "") -> bool:
        changed = self.enabled
        self.enabled, self.source, self.changed_at = False, source, time.monotonic()
        self.history.append((False, source))
        if changed:
            logger.info(f"[combat] module OFF ({source or 'stopped'})")
        return changed

    def reset(self):
        self.__init__()


COMBAT = CombatSwitch()


def auto_start_enabled(get: Callable[[str], object]) -> bool:
    """Only a real boolean True opts in; strings, numbers, None or a read error are OFF."""
    try:
        return get(AUTO_START_KEY) is True
    except Exception:
        return False


def should_auto_start(get: Callable[[str], object], *, running: bool, frozen: bool, entered: bool) -> bool:
    """Start Combat on a battle entry only when the user opted in, it is not running yet and freecam is off."""
    return bool(entered and not running and not frozen and auto_start_enabled(get))


def settings_migration(get: Callable[[str], object], hotkeys: dict) -> tuple[dict, dict]:
    """(settings changes, hotkey changes) to apply once: auto-start back to OFF, legacy auto-start keys cleared, the
    untouched old plain-9 Combat hotkey moved to Ctrl+9. Empty dicts when already migrated."""
    if get(MIGRATED_KEY) is True:
        return {}, {}
    st = {MIGRATED_KEY: True, AUTO_START_KEY: False}
    for k in LEGACY_AUTO_START_KEYS:
        if get(k) is not None:
            st[k] = None
    hk = {}
    cur = (hotkeys or {}).get("toggle_combat")
    if _same_binding(cur, OLD_DEFAULT_HOTKEY):
        hk["toggle_combat"] = dict(DEFAULT_HOTKEY)
    return st, hk


def _same_binding(a, b) -> bool:
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    norm = lambda d: (str(d.get("key", "")).strip().upper(), sorted(str(m).strip().upper() for m in d.get("modifiers") or []))
    return norm(a) == norm(b)


def click_block_reason() -> Optional[str]:
    """Why a click must be refused for its owner, or None. A click from the Combat worker while the module is off."""
    if CLICK_OWNER.get() == "combat" and not COMBAT.enabled:
        return "combat module is not enabled"
    return None
