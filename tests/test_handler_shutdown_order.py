"""HookHandler.close(): jumps first, grace, free, autobot last; atexit never touches a closed handler."""
import asyncio

from src.erebus_core.memory import handler as h
from src.erebus_core.memory.hooks import SimpleHook


class _Proc:
    process_id = 4343


EVENTS: list = []


class _FakeHook(SimpleHook):
    exports = [("buf", 8)]

    def __init__(self, name):
        self.name = name
        self.jump_address = 0x1000
        self.jump_original_bytecode = b"\x90"
        self.buf = 0x2000 + len(name)

    async def write_bytes(self, addr, data):
        EVENTS.append(f"jump:{self.name}")

    async def free(self, addr):
        EVENTS.append(f"free:{self.name}")


def _handler(names):
    EVENTS.clear()
    hh = h.HookHandler.__new__(h.HookHandler)
    hh.process = _Proc()
    hh.CLOSE_GRACE = 0.01
    hh._autobot_address = 0x5000
    hh._autobot_pos = 10
    hh._original_autobot_bytes = b"orig"
    hh._base_addrs = {}
    hh._active_hooks = {type(n, (_FakeHook,), {}): _FakeHook(n) for n in names}
    for t, hook in list(hh._active_hooks.items()):
        pass

    mem = {"b": b"\x00" * 4}

    async def read_bytes(addr, n):
        return mem["b"] if addr == 0x5000 else b"\x00" * n

    async def write_bytes(addr, data):
        EVENTS.append("autobot")
        if addr == 0x5000:
            mem["b"] = bytes(data)

    hh.ensure_handle = lambda: True
    hh.read_bytes, hh.write_bytes = read_bytes, write_bytes
    return hh


def test_close_order_jumps_then_free_then_autobot(monkeypatch):
    monkeypatch.setattr(h, "_clear_dirty", lambda pid, *a: EVENTS.append("clear"))
    hh = _handler(["a", "b"])
    asyncio.run(hh.close())
    jumps = [i for i, e in enumerate(EVENTS) if e.startswith("jump:")]
    frees = [i for i, e in enumerate(EVENTS) if e.startswith("free:")]
    assert len(jumps) == 2 and len(frees) == 2
    assert max(jumps) < min(frees) < EVENTS.index("autobot") < EVENTS.index("clear")
    assert hh._autobot_address is None and hh._active_hooks == {}


def test_second_close_and_atexit_do_not_touch_closed_handler(monkeypatch):
    monkeypatch.setattr(h, "_clear_dirty", lambda pid, *a: None)
    hh = _handler(["a"])
    asyncio.run(hh.close())
    EVENTS.clear()
    asyncio.run(hh.close())
    monkeypatch.setitem(h._SHARED, 4343, (1, hh))
    try:
        h.restore_all_autobots()
    finally:
        h._SHARED.pop(4343, None)
    assert EVENTS == []


def test_atexit_unhooks_before_autobot_when_still_hooked(monkeypatch):
    monkeypatch.setattr(h, "_clear_dirty", lambda pid, *a: None)
    hh = _handler(["a"])
    monkeypatch.setitem(h._SHARED, 4343, (1, hh))
    try:
        h.restore_all_autobots()
    finally:
        h._SHARED.pop(4343, None)
    assert EVENTS.index("jump:a") < EVENTS.index("free:a") < EVENTS.index("autobot")


def test_reentrant_close_is_noop(monkeypatch):
    monkeypatch.setattr(h, "_clear_dirty", lambda pid, *a: None)
    hh = _handler(["a"])
    hh._closing = True
    asyncio.run(hh.close())
    assert EVENTS == []
