import asyncio
from types import SimpleNamespace

import pytest

from src import bot_runner
from src.bot_runner import BotRunner, BotState, compile_script, format_diagnostic, DIAG_ERRORS


def test_syntax_error_reports_file_line_and_source():
    text = "###shadow_expertmode\nsleep 1\nfoo bar baz\n"
    with pytest.raises(DIAG_ERRORS) as ei:
        compile_script(text)
    msg = format_diagnostic("my_bot.txt", ei.value, text)
    assert msg.startswith("my_bot.txt:3:") and "foo bar baz" in msg


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def fake_vm(monkeypatch):
    from src.shadowlang import vm
    monkeypatch.setattr(vm, "upgrade_clients", lambda c: c)


def make_runner(clients, events):
    return BotRunner(lambda: clients, lambda k, p: events.append((k, p)))


def test_refuses_to_start_without_clients_and_says_why():
    ev = []
    async def go():
        r = make_runner([], ev)
        assert not await r.start("###shadow_expertmode\nsleep 1\n", "x.txt")
        assert r.status.state == BotState.ERROR
    run(go())
    assert any("no hooked clients" in p.get("msg", "") for k, p in ev if k == "log")


def test_compile_error_is_reported_not_retried():
    ev = []
    async def go():
        r = make_runner([SimpleNamespace(window_handle=1)], ev)
        ok = await r.start("###shadow_expertmode\nbogus command\n", "bad.txt")
        assert not ok and r.status.state == BotState.ERROR and not r.active
        assert r.status.error.startswith("bad.txt:2")
    run(go())


def test_start_pause_resume_stop_lifecycle(fake_vm):
    ev = []
    script = "###shadow_expertmode\nloop {\n  sleep 0.05\n}\n"
    async def go():
        r = make_runner([SimpleNamespace(window_handle=1)], ev)
        assert await r.start(script, "loop.txt")
        await asyncio.sleep(0.3)
        assert r.active and r.status.state == BotState.RUNNING and r.status.line
        r.pause()
        assert r.status.state == BotState.PAUSED
        await asyncio.sleep(0.2)
        line_a = r.status.line
        await asyncio.sleep(0.2)
        assert r.status.line == line_a and r.active
        r.resume()
        assert r.status.state == BotState.RUNNING
        task = r._task
        await r.stop()
        assert task.done() and not r.active and r.status.state == BotState.STOPPED
        assert r._vm is None
        assert asyncio.all_tasks() == {asyncio.current_task()}, "no zombie tasks may remain"
    run(go())


def test_runtime_error_surfaces_with_line(fake_vm, monkeypatch):
    from src.shadowlang import vm
    async def boom(self, *a, **k):
        raise RuntimeError("memory hook not found")
    monkeypatch.setattr(vm.VM, "exec_shadow_call", boom)
    ev = []
    script = "###shadow_expertmode\nsleep 0\nmass sendkey HOME, 0.1\n"
    async def go():
        r = make_runner([SimpleNamespace(window_handle=1)], ev)
        assert await r.start(script, "rt.txt")
        for _ in range(100):
            if not r.active:
                break
            await asyncio.sleep(0.05)
        assert r.status.state == BotState.ERROR
        assert "rt.txt:3" in r.status.error and "RuntimeError" in r.status.error and "memory hook" in r.status.error
    run(go())
