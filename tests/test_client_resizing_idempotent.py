import asyncio
from types import SimpleNamespace

from src import client_resizing as crz


def test_manager_leaves_clients_alone_without_force(monkeypatch):
    calls = []
    monkeypatch.setattr(crz.user32, "IsWindow", lambda h: True)
    monkeypatch.setattr(crz.user32, "SetWindowLongPtrW", lambda *a: calls.append(("style", a)))
    monkeypatch.setattr(crz.user32, "SetWindowPos", lambda *a: calls.append(("pos", a)))
    m = crz.ClientResizingManager()
    client = SimpleNamespace(window_handle=42, process_id=7)
    for _ in range(5):
        asyncio.run(m.tick([client], True, False))
    assert calls == []


def test_pattern_failure_trips_breaker_once(monkeypatch):
    m = crz.ClientResizingManager()
    client = SimpleNamespace(window_handle=42, process_id=7)

    class PatternFailed(Exception):
        pass

    m._record_failure(client, 42, "resolution", PatternFailed("x"))
    assert (42, 7, "resolution") in m._failed
    m.reset_failures(42)
    assert not m._failed


def test_style_fight_trips_after_three_rewrites():
    m = crz.ClientResizingManager()
    assert [m._style_fight(1) for _ in range(5)] == [False, False, False, True, True]
