import asyncio
import json

import pytest

from src.erebus_core.errors import HookStateError, PatternFailed
from src.erebus_core.memory import handler as h


def prologue() -> bytes:
    """Bytes that satisfy HookHandler.AUTOBOT_PATTERN (the real function prologue shape)."""
    f = b"\x11"
    return (b"\x48\x89\x5C\x24" + f + b"\x48\x89\x74\x24" + f + b"\x48\x89\x7C\x24" + f
            + b"\x55\x41\x54\x41\x55\x41\x56\x41\x57" + b"\x48\x8D\xAC\x24" + f * 4 + b"\x48\x81\xEC" + f * 4
            + b"\x48\x8B\x05" + f * 4 + b"\x48\x33\xC4\x48\x89\x85" + f * 4 + b"\x4C\x8B\xF1" + f * 7
            + b"\x80" + f * 6 + b"\x0F\x84" + f * 4)


class _Proc:
    process_id = 4242


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("EREBUS_HOME", str(tmp_path))
    monkeypatch.delenv("EREBUS_NO_HOOK", raising=False)
    monkeypatch.setattr(h, "_proc_create_time", lambda pid: 777 if pid == 4242 else None)
    monkeypatch.setattr(h, "RECOVERY_GRACE", 0)


def make_handler(scans):
    hh = h.HookHandler.__new__(h.HookHandler)
    hh.process = _Proc()
    hh._autobot_address = None
    hh._active_hooks = h._HookRegistry(hh)
    hh.writes = []

    async def write_code(addr, data):
        hh.writes.append((addr, bytes(data)))
    hh._write_code = write_code
    hh._module_range = lambda: (0x1000, 0x200000)
    it = iter(scans)

    async def scan(*a, **k):
        r = next(it)
        if r is PatternFailed:
            raise PatternFailed(b"x")
        return r
    hh.pattern_scan = scan
    return hh


def test_state_file_is_complete_and_written_atomically(tmp_path, monkeypatch):
    h._mark_dirty(4242, 0x5000, prologue(), jump_size=5, alloc_address=0x5000)
    rec = json.loads((tmp_path / "autobot_dirty.json").read_text())["4242"]
    assert rec["pid"] == 4242 and rec["process_create_time"] == 777 and rec["create_time"] == 777
    assert rec["patch_address"] == 0x5000 and rec["alloc_address"] == 0x5000 and rec["jump_size"] == 5
    assert bytes.fromhex(rec["original_bytes"]) == prologue()
    assert not list(tmp_path.glob("*.tmp"))
    # a crash between write and replace must leave the previous valid file untouched
    before = (tmp_path / "autobot_dirty.json").read_text()
    def boom(*a, **k): raise OSError("disk")
    monkeypatch.setattr(h.os, "replace", boom)
    h._mark_dirty(4242, 0x9999, b"zz")
    assert (tmp_path / "autobot_dirty.json").read_text() == before
    json.loads(before)


def test_stale_record_matches_pid_create_time_and_address(monkeypatch):
    h._mark_dirty(4242, 0x5000, prologue())
    assert h._stale_record(4242)["patch_address"] == 0x5000
    assert h._stale_record(4242, 0x5000) is not None
    assert h._stale_record(4242, 0x6000) is None                       # different patch address
    assert h._stale_record(1111) is None                               # other pid
    monkeypatch.setattr(h, "_proc_create_time", lambda pid: 888)       # pid reused by a new process
    assert h._stale_record(4242) is None and not h._was_dirty(4242)


def test_recovery_restores_hooks_then_original_bytes_then_scan_succeeds():
    h._mark_dirty(4242, 0x5000, prologue(), hooks=[{"address": 0x2000, "original_bytes": "e9aabbccdd"},
                                                   {"address": 0x3000, "original_bytes": "e911223344"}])
    hh = make_handler([PatternFailed, 0x5000])
    asyncio.run(hh._get_autobot_address())
    assert hh.writes == [(0x3000, bytes.fromhex("e911223344")), (0x2000, bytes.fromhex("e9aabbccdd")),
                         (0x5000, prologue())]                          # hooks (reverse order) first, autobot last
    assert hh._autobot_address == 0x5000


def test_no_backup_refuses_hook_and_writes_nothing():
    h._mark_dirty(4242, 0x5000)                                         # legacy-style record: no original bytes
    hh = make_handler([PatternFailed])
    with pytest.raises(HookStateError, match="no backup"):
        asyncio.run(hh._get_autobot_address())
    assert hh.writes == []


def test_invalid_backup_or_foreign_address_is_refused_without_writes():
    h._mark_dirty(4242, 0x5000, b"\x00" * len(prologue()))
    hh = make_handler([PatternFailed])
    with pytest.raises(HookStateError, match="prologue"):
        asyncio.run(hh._get_autobot_address())
    h._mark_dirty(4242, 0x900000, prologue())                           # outside WizardGraphicalClient.exe
    hh = make_handler([PatternFailed])
    with pytest.raises(HookStateError, match="outside the game module"):
        asyncio.run(hh._get_autobot_address())
    assert hh.writes == []


def test_pattern_still_missing_after_recovery_and_unrelated_failure():
    h._mark_dirty(4242, 0x5000, prologue())
    hh = make_handler([PatternFailed, PatternFailed])
    with pytest.raises(HookStateError, match="still missing"):
        asyncio.run(hh._get_autobot_address())
    h._clear_dirty(4242)
    hh = make_handler([PatternFailed])
    with pytest.raises(HookStateError, match="pattern not found"):    # not dirty: other tool / other build
        asyncio.run(hh._get_autobot_address())
    assert hh.writes == []


def test_write_failure_during_recovery_is_reported():
    h._mark_dirty(4242, 0x5000, prologue())
    hh = make_handler([PatternFailed])
    async def bad(addr, data): raise OSError("access denied")
    hh._write_code = bad
    with pytest.raises(HookStateError, match="recovery failed"):
        asyncio.run(hh._get_autobot_address())


def test_hook_registry_mirrors_jumps_into_state_file():
    h._mark_dirty(4242, 0x5000, prologue())
    hh = make_handler([])
    hh._autobot_address = 0x5000

    class Hook:
        jump_address, jump_original_bytecode = 0x2000, b"\x48\x8b\x05\x01\x02"
    hh._active_hooks[int] = Hook()
    rec = json.loads(h._state_file().read_text())["4242"]
    assert rec["hooks"] == [{"address": 0x2000, "original_bytes": "488b050102"}] and rec["jump_size"] == 5
    hh._active_hooks.pop(int)
    assert json.loads(h._state_file().read_text())["4242"]["hooks"] == []


def test_prune_removes_dead_and_reused_pids():
    h._mark_dirty(4242, 0x5000, prologue())
    d = json.loads(h._state_file().read_text())
    d["31337"] = {"pid": 31337, "create_time": 5, "addr": 1}            # process gone
    h._write_dirty(d)
    h._prune_dirty()
    assert set(json.loads(h._state_file().read_text())) == {"4242"}


def test_no_hook_env_blocks_shared_handler(monkeypatch):
    monkeypatch.setenv("EREBUS_NO_HOOK", "1")
    with pytest.raises(HookStateError, match="no-hook"):
        h.get_shared_handler(_Proc(), None)


# ---------------------------------------------------------------- shutdown with an invalid handle (WinError 6)
def _closing_handler(read_state, fail_writes=0):
    """HookHandler with no hooks, a patched autobot at 0x5000 and a scripted memory."""
    hh = make_handler([])
    hh._autobot_address = 0x5000
    hh._autobot_pos = 4
    hh._original_autobot_bytes = prologue()
    hh._base_addrs = {}
    hh.CLOSE_GRACE = 0
    mem = {"b": b"\x00" * len(prologue()), "fails": fail_writes}

    async def read_bytes(addr, n):
        return mem["b"][:n]

    async def write_bytes(addr, data):
        if mem["fails"] > 0:
            mem["fails"] -= 1
            raise OSError("Error writing memory: 6")
        mem["b"] = bytes(data)
    hh.read_bytes, hh.write_bytes = read_bytes, write_bytes
    hh.ensure_handle = lambda: read_state["alive"]
    hh.mem = mem
    return hh


def _records(tmp_path):
    return json.loads((tmp_path / "autobot_dirty.json").read_text())


def test_close_restores_verifies_then_clears_record(tmp_path):
    h._mark_dirty(4242, 0x5000, prologue(), jump_size=5)
    hh = _closing_handler({"alive": True})
    asyncio.run(hh.close())
    assert hh.mem["b"] == prologue() and hh._autobot_address is None
    assert "4242" not in _records(tmp_path)


def test_write_error_6_keeps_backup_in_state_file(tmp_path):
    h._mark_dirty(4242, 0x5000, prologue(), jump_size=5)
    hh = _closing_handler({"alive": True}, fail_writes=99)           # every write -> invalid handle
    asyncio.run(hh.close())                                          # must not raise
    assert "4242" in _records(tmp_path)                              # backup survives the failed unhook
    assert hh._autobot_address == 0x5000                             # atexit / next close can retry
    assert bytes.fromhex(_records(tmp_path)["4242"]["original_bytes"]) == prologue()


def test_single_failed_write_is_retried_then_cleared(tmp_path):
    h._mark_dirty(4242, 0x5000, prologue(), jump_size=5)
    hh = _closing_handler({"alive": True}, fail_writes=1)
    asyncio.run(hh.close())
    assert hh.mem["b"] == prologue() and "4242" not in _records(tmp_path)


def test_process_really_gone_clears_record(tmp_path):
    h._mark_dirty(4242, 0x5000, prologue(), jump_size=5)
    hh = _closing_handler({"alive": False})
    asyncio.run(hh.close())
    assert "4242" not in _records(tmp_path)


def test_invalid_handle_is_reopened_with_vm_rights(monkeypatch):
    opened = []
    monkeypatch.setattr(h, "_handle_alive", lambda handle: handle == 222)
    monkeypatch.setattr(h, "_open_process", lambda pid: (opened.append(pid), 222)[1])

    class P:
        process_id = 4242
        process_handle = 111                                          # closed / invalid
    p = P()
    assert h.ensure_process_handle(p) is True and p.process_handle == 222 and opened == [4242]
    assert h.PROC_RIGHTS == 0x0008 | 0x0010 | 0x0020 | 0x0400
    monkeypatch.setattr(h, "_open_process", lambda pid: None)
    p.process_handle = 111
    assert h.ensure_process_handle(p) is False                        # process gone


def test_client_close_reopens_handle_instead_of_skipping_unhook():
    from src.erebus_core.client import Client
    c = Client.__new__(Client)
    calls = []

    class HH:
        process = type("P", (), {"process_handle": 5})()
        def ensure_handle(self): calls.append("ensure"); return True
        async def close(self): calls.append("close")
    c.hook_handler = HH()
    c._pymem = type("PM", (), {"process_handle": 1})()
    c.is_running = lambda: False                                      # invalid handle looks like "not running"

    async def noop(): calls.append("unpatch")
    c._unpatch_movement_update = noop
    asyncio.run(c.close())
    assert calls == ["ensure", "unpatch", "close"] and c._pymem.process_handle == 5


# ---------------------------------------------------------------- persistence
def test_state_file_is_absolute_and_never_cwd_relative(monkeypatch, tmp_path):
    f = h._state_file()
    assert f.is_absolute() and f == tmp_path / "autobot_dirty.json"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EREBUS_HOME", "rel_home")           # relative override is refused
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    g = h._state_file()
    assert g.is_absolute() and g == tmp_path / "appdata" / "erebus" / "autobot_dirty.json"
    monkeypatch.chdir(tmp_path.parent)
    assert h._state_file() == g                                       # cwd change does not move it


def test_prune_keeps_record_when_create_time_unreadable_but_process_exists(tmp_path, monkeypatch):
    h._mark_dirty(4242, 0x5000, prologue(), jump_size=5)
    monkeypatch.setattr(h, "_proc_create_time", lambda pid: None)     # transient failure
    monkeypatch.setattr(h, "_open_process", lambda pid: 99)
    monkeypatch.setattr(h, "_k32", lambda: type("K", (), {"CloseHandle": staticmethod(lambda x: 1)})())
    h._prune_dirty()
    assert "4242" in _records(tmp_path)
    monkeypatch.setattr(h, "_open_process", lambda pid: None)         # now really gone
    h._prune_dirty()
    assert "4242" not in _records(tmp_path)


def test_state_file_events_are_logged(tmp_path):
    from loguru import logger
    msgs = []
    sid = logger.add(lambda m: msgs.append(str(m)), level="DEBUG")
    try:
        assert h._stale_record(4242) is None                          # no file
        h._mark_dirty(4242, 0x5000, prologue(), jump_size=5)
        assert h._stale_record(4242, patch_address=0x9999) is None    # wrong address
        assert h._stale_record(4242) is not None
    finally:
        logger.remove(sid)
    text = "\n".join(msgs)
    assert "file absent" in text and "recording backup" in text and "patch_address" in text and "usable record" in text


def test_next_start_recovers_after_failed_unhook(tmp_path):
    h._mark_dirty(4242, 0x5000, prologue(), jump_size=5)
    hh = _closing_handler({"alive": True}, fail_writes=99)
    asyncio.run(hh.close())                                           # session 1: unhook failed, record kept
    nxt = make_handler([PatternFailed, 0x5000])                       # session 2: region still patched
    asyncio.run(nxt._get_autobot_address())
    assert nxt.writes[-1] == (0x5000, prologue()) and nxt._autobot_address == 0x5000
