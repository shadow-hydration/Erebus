"""MouselessCursorMoveHook on IT: bool_one resolves, bool_two is optional (absent on IT) -> no PatternFailed."""
import asyncio
import re
import types
from pathlib import Path

import pytest

from src.erebus_core.errors import PatternFailed
from src.erebus_core.memory import hooks as H
from src.erebus_core.mouse_handler import MouseHandler

run = asyncio.run
IT_EXE = Path(r"C:\ProgramData\KingsIsle Entertainment\Wizard101(IT)\Bin\WizardGraphicalClient.exe")
M = H.MouselessCursorMoveHook


def test_it_binary_bool_one_unique_bool_two_absent():
    if not IT_EXE.is_file():
        pytest.skip("IT client not installed")
    blob = IT_EXE.read_bytes()
    assert len(list(re.finditer(M.BOOL_ONE_PATTERN, blob, re.DOTALL))) == 1
    assert len(list(re.finditer(M.BOOL_TWO_PATTERN, blob, re.DOTALL))) == 0


class _Hook(M):
    def __init__(self, bool_two_ok):
        self.cache, self.writes, self.bool_two_ok = {}, [], bool_two_ok

    def _is_cached(self, k): return k in self.cache
    def _cache(self, k, v): self.cache[k] = v
    def _get_cached(self, k): return self.cache[k]

    async def pattern_scan(self, pattern, module=None):
        if pattern == M.BOOL_ONE_PATTERN:
            return 0x1000
        if self.bool_two_ok:
            return 0x2000
        raise PatternFailed("bool_two")

    async def get_address_from_symbol(self, dll, name): return 0x3000
    async def read_bytes(self, a, n): return b"\x00" * n
    async def write_bytes(self, a, b): self.writes.append((a, b))


def test_posthook_without_bool_two_does_not_fail():
    h = _Hook(False)
    run(h.posthook())
    assert h.toggle_bool_addrs == (0x1000,)
    assert (0x1000, b"\x01") in h.writes and (0x3000, b"\xC3" + b"\x90" * 5) in h.writes


def test_posthook_with_bool_two_keeps_us_behaviour():
    h = _Hook(True)
    run(h.posthook())
    assert h.toggle_bool_addrs == (0x1000, 0x2006)


def test_mouse_handler_context_enters_and_exits(monkeypatch):
    import ctypes
    monkeypatch.setattr(ctypes.windll.shcore, "SetProcessDpiAwareness", lambda *_: 0, raising=False)
    calls, active = [], set()

    class HH:
        def _check_if_hook_active(self, c): return c in active
        async def activate_mouseless_cursor_hook(self): calls.append("on"); active.add(M)
        async def deactivate_mouseless_cursor_hook(self): calls.append("off"); active.discard(M)

    mh = MouseHandler(types.SimpleNamespace(hook_handler=HH()))

    async def go():
        async with mh:
            async with mh:
                pass
            assert calls == ["on"]
    run(go())
    assert calls == ["on", "off"]
