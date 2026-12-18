import asyncio
import pytest

from src.erebus_core.errors import HookStateError, PatternFailed
from src.erebus_core.memory import handler as h


class _Proc:
    process_id = 4242


def _handler():
    hh = h.HookHandler.__new__(h.HookHandler)
    hh.process = _Proc()
    return hh


def test_missing_pattern_reports_clear_state_error(monkeypatch, tmp_path):
    monkeypatch.setenv("EREBUS_HOME", str(tmp_path))
    hh = _handler()

    async def fail(*a, **k):
        raise PatternFailed(b"x")
    hh.pattern_scan = fail
    with pytest.raises(HookStateError, match="pattern not found"):
        asyncio.run(hh._get_autobot_address())

    monkeypatch.setattr(h, "_proc_create_time", lambda pid: 1)
    h._mark_dirty(4242, 0x1000)
    with pytest.raises(HookStateError, match="earlier session"):
        asyncio.run(hh._get_autobot_address())
    h._clear_dirty(4242)
    assert not h._was_dirty(4242)
