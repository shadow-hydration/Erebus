"""RE Studio Offset & AOB Health must always finish; list / ancestor walkers are bounded."""
import asyncio
import struct
import types

import pytest

from src.erebus_core.memory import resolve as R
from src.erebus_core.memory.memory_object import DynamicMemoryObject
from src.re_studio import readers
from src.re_studio.service import REService

run = asyncio.run
MGR = 0x5000_0000


def _mem(monkeypatch, mem):
    reads = {"n": 0}

    async def rb(self, addr, n):
        reads["n"] += 1
        for base, blob in mem.items():
            if base <= addr < base + max(len(blob), 0x400):
                return blob[addr - base:addr - base + n].ljust(n, b"\0")
        raise OSError(hex(addr))
    monkeypatch.setattr(DynamicMemoryObject, "read_bytes", rb)
    return reads


def _mgr(head, size):
    return struct.pack("<QQQQQQQ", 0, 0, 0, 0, 0, head, size).ljust(0x40, b"\0")


HH = types.SimpleNamespace(process=None)


def test_circular_list_terminates(monkeypatch):
    a, b, lhead = 0x6300_0000, 0x6400_0000, 0x6200_0000
    mem = {MGR: _mgr(lhead, 2), lhead: struct.pack("<Q", a),
           a: struct.pack("<QQQ", b, lhead, 0x7000_0000).ljust(0x28, b"\0"),
           b: struct.pack("<QQQ", a, a, 0x7100_0000).ljust(0x28, b"\0")}      # b -> a: cycle that never reaches the sentinel
    reads = _mem(monkeypatch, mem)
    assert run(asyncio.wait_for(R.walk_duel_list(HH, MGR), 2)) == [0x7000_0000, 0x7100_0000]
    assert reads["n"] < 20


@pytest.mark.parametrize("head,size", [(0, 3), (0x6200_0001, 3), (0x6200_0000, 0), (0x6200_0000, 5000), (0x10, 3)])
def test_list_header_invalid_exits_without_walking(monkeypatch, head, size):
    reads = _mem(monkeypatch, {MGR: _mgr(head, size)})
    assert run(R.walk_duel_list(HH, MGR)) == []
    assert reads["n"] == 1                                  # only the {head, size} header was read


def test_corrupt_sentinel_unaligned_and_null_next(monkeypatch):
    lhead, a = 0x6200_0000, 0x6300_0000
    mem = {MGR: _mgr(lhead, 1), lhead: struct.pack("<Q", a),
           a: struct.pack("<QQQ", 0x6400_0003, lhead, 0x7000_0000).ljust(0x28, b"\0")}    # unaligned next
    _mem(monkeypatch, mem)
    assert run(R.walk_duel_list(HH, MGR)) == [0x7000_0000]
    mem[a] = struct.pack("<QQQ", 0, lhead, 0x7000_0000).ljust(0x28, b"\0")                # null next
    assert run(R.walk_duel_list(HH, MGR)) == [0x7000_0000]


def test_very_long_list_is_capped(monkeypatch):
    lhead = 0x6200_0000
    mem = {MGR: _mgr(lhead, 999), lhead: struct.pack("<Q", 0x6300_0000)}
    for i in range(600):
        nxt = 0x6300_0000 + (i + 1) * 0x1000
        mem[0x6300_0000 + i * 0x1000] = struct.pack("<QQQ", nxt, 0, 0x7000_0000 + i * 0x10).ljust(0x28, b"\0")
    _mem(monkeypatch, mem)
    assert len(run(R.walk_duel_list(HH, MGR))) <= R.LIST_MAX_NODES


def test_effective_visible_cycle_and_depth():
    class W:
        def __init__(self, addr): self.addr, self.p = addr, None
        async def is_visible(self): return True
        async def read_base_address(self): return self.addr
        async def parent(self): return self.p
    a, b = W(0x1000), W(0x2000)
    a.p, b.p = b, a                                          # circular parent chain
    assert run(asyncio.wait_for(R.effective_visible(a), 2)) is True
    chain = [W(0x1000 + i * 8) for i in range(100)]
    for x, y in zip(chain, chain[1:]):
        x.p = y
    assert run(R.effective_visible(chain[0])) is True        # stops at max_depth 32


# ---------------------------------------------------------------- health never blocks
class _Client:
    process_id = 5
    title = "c"
    hook_handler = types.SimpleNamespace(_active_hooks={})


def _patch(monkeypatch, slow=(), bad=()):
    async def mod(client): return {"base": 0x1000, "size": 0x1000}

    async def maybe(*a, **k):
        return []

    async def hang(*a, **k):
        await asyncio.sleep(3600)

    async def boom(*a, **k):
        raise RuntimeError("kaput")
    monkeypatch.setattr(readers, "module_info", mod)
    monkeypatch.setattr(readers, "HEALTH_TIMEOUT", 0.2)
    monkeypatch.setattr(readers, "HEAVY_TIMEOUT", 0.2)
    for name in ("combat_diagnostics", "gameclient_rtti_rows", "build_match_rows", "combat_ui_chain_rows"):
        monkeypatch.setattr(readers, name, hang if name in slow else boom if name in bad else maybe)


def test_health_check_times_out_one_group_and_returns_the_rest(monkeypatch):
    _patch(monkeypatch, slow=("combat_diagnostics",), bad=("build_match_rows",))
    flushed = []
    rows = run(asyncio.wait_for(readers.health_check(_Client(), scan=False, on_rows=flushed.append), 30))
    names = {r["name"]: r for r in rows}
    assert names["Combat diagnostics"]["status"] == "WARN" and "timed out" in names["Combat diagnostics"]["detail"]
    assert names["Build match (DuelManager / camera)"]["status"] == "FAIL" and "kaput" in names["Build match (DuelManager / camera)"]["detail"]
    assert "BaseAddress" in names and "RootWindow" in names and "Camera / Freecam" in names
    assert len(flushed) >= 5 and len(flushed[0]) < len(flushed[-1])         # progressive flush


def test_service_health_streams_partials_then_final(monkeypatch):
    _patch(monkeypatch, slow=("gameclient_rtti_rows",))
    out = []
    svc = REService(lambda: [_Client()], out.append)
    run(asyncio.wait_for(svc.handle({"id": 7, "op": "health", "pid": 5, "scan": False}), 30))
    assert out[-1]["ok"] and not out[-1].get("partial") and out[-1]["data"]["rows"]
    assert any(o.get("partial") for o in out[:-1])
    assert sum(1 for o in out if not o.get("partial")) == 1


def test_service_health_total_timeout_is_an_error_reply(monkeypatch):
    from src.re_studio import service

    async def hang(*a, **k): await asyncio.sleep(3600)
    monkeypatch.setattr(readers, "health_check", hang)
    monkeypatch.setattr(service, "HEALTH_TOTAL_TIMEOUT", 0.2)
    out = []
    run(REService(lambda: [_Client()], out.append).handle({"id": 8, "op": "health", "pid": 5}))
    assert out[-1]["ok"] is False and "Timeout" in out[-1]["error"]
