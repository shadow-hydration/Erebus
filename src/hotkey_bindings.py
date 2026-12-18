"""Register / unregister the configured hotkeys on a wizwalker HotkeyListener (shared by the backend and tests)."""
from __future__ import annotations

import asyncio

from loguru import logger
from src.erebus_core import Keycode, ModifierKeys


def modifier_flags(binding: dict) -> ModifierKeys:
    mods = ModifierKeys.NOREPEAT
    for m in binding.get("modifiers") or []:
        mods |= ModifierKeys[str(m).upper()]
    return mods


def keycode_of(binding: dict) -> Keycode:
    """'F1' / 'f1' / ' F1 ' -> Keycode.F1 (config files written by hand are not always upper case)."""
    return Keycode[str(binding["key"]).strip().upper()]


def describe(binding: dict) -> str:
    return "+".join([*(binding.get("modifiers") or []), str(binding.get("key"))])


_last_map = None

_TYPING_NAMES = {"ZERO", "ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX", "SEVEN", "EIGHT", "NINE", "SPACEBAR",
                 "MULTIPLY", "ADD", "SEPARATOR", "SUBTRACT", "DECIMAL", "DIVIDE"}


def is_typing_key(binding: dict) -> bool:
    """True when the binding is a plain typing key (letter, digit, space, numpad; optionally with Shift).
    Those are NEVER registered with RegisterHotKey (it swallows the key system-wide): they are polled instead."""
    if not binding:
        return False
    key = str(binding.get("key", "")).strip().upper()
    mods = {str(m).strip().upper() for m in binding.get("modifiers") or []}
    if mods - {"SHIFT"}:
        return False
    return (len(key) == 1 and key.isalpha()) or key in _TYPING_NAMES or key.startswith("NUMERIC_PAD_")


class TypingKeyPoller:
    """Non-suppressing hotkeys for typing keys: edge-detects GetAsyncKeyState at ~60 Hz, only while `gate()` is true
    (a Wizard101 window is in the foreground). Never blocks or consumes a key press."""

    INTERVAL = 1 / 60

    def __init__(self, gate, key_state=None):
        self._gate, self._items, self._down, self._task = gate, {}, {}, None
        self._state = key_state or self._win_state

    @staticmethod
    def _win_state(vk: int) -> bool:
        import ctypes
        return bool(ctypes.windll.user32.GetAsyncKeyState(int(vk)) & 0x8000)

    def add(self, action_id: str, binding: dict, callback) -> None:
        self._items[action_id] = (int(keycode_of(binding).value), "SHIFT" in {str(m).upper() for m in binding.get("modifiers") or []},
                                  callback)
        self._down.setdefault(action_id, False)

    def remove(self, action_id: str) -> None:
        self._items.pop(action_id, None)
        self._down.pop(action_id, None)

    def __contains__(self, action_id) -> bool:
        return action_id in self._items

    def tick(self) -> list:
        """One poll step; returns the action ids fired (rising edge, modifier match, gate open)."""
        fired = []
        if not self._items:
            return fired
        open_ = bool(self._gate())
        ctrl_alt = self._state(0x11) or self._state(0x12) or self._state(0x5B) or self._state(0x5C)
        shift = self._state(0x10)
        for aid, (vk, want_shift, cb) in list(self._items.items()):
            pressed = bool(self._state(vk) and (shift == want_shift) and not ctrl_alt)   # physical state, gate aside
            if open_ and pressed and not self._down.get(aid):
                fired.append(aid)
                try:
                    res = cb()
                    if asyncio.iscoroutine(res):
                        asyncio.ensure_future(res)
                except Exception as e:
                    logger.warning(f"[hotkeys] polled key {aid} failed: {e!r}")
            self._down[aid] = pressed
        return fired

    async def _run(self):
        while True:
            self.tick()
            await asyncio.sleep(self.INTERVAL)

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self._run())

    def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None


async def register_all(listener, hotkeys: dict, make_callback, skip=(), exclude=(), poller=None) -> dict:
    """Register every non-empty binding; returns {action_id: binding} of those that took effect.
    Failures are logged as warnings (they used to be silent) and never stop the others."""
    active = {}
    for action_id, binding in hotkeys.items():
        if binding is None or action_id in skip or action_id in exclude:
            continue
        try:
            if is_typing_key(binding):                                  # typing keys never go through RegisterHotKey
                if poller is None:
                    logger.warning(f"[hotkeys] {describe(binding)} ({action_id}) is a typing key: not registered")
                    continue
                keycode_of(binding)
                poller.add(action_id, binding, make_callback(action_id))
                poller.start()
            else:
                await listener.add_hotkey(keycode_of(binding), make_callback(action_id), modifiers=modifier_flags(binding))
            active[action_id] = binding
        except Exception as e:
            logger.warning(f"[hotkeys] could not register {binding} for {action_id}: {e!r} "
                           f"(unknown key name, or already used by another program)")
    global _last_map
    if active:
        text = ", ".join(f"{describe(b)}={a}" for a, b in sorted(active.items()))
        (logger.debug if text == _last_map else logger.info)("[hotkeys] active bindings: " + text)   # focus flips are quiet
        _last_map = text
    else:
        logger.warning("[hotkeys] no hotkey could be registered")
    return active


async def unregister_all(listener, active: dict, skip=(), poller=None) -> None:
    for action_id, binding in list(active.items()):
        if action_id in skip:
            continue
        try:
            if poller is not None and action_id in poller:
                poller.remove(action_id)
            else:
                await listener.remove_hotkey(keycode_of(binding), modifiers=modifier_flags(binding))
            del active[action_id]
        except Exception as e:
            logger.warning(f"[hotkeys] could not remove {binding} for {action_id}: {e!r}")
