import pytest

from src import client_registry as cr


@pytest.fixture
def reg(monkeypatch):
    titles = {1: "Wizard101(IT)", 2: "Wizard101(IT)", 3: "p1"}
    pids = {1: 100, 2: 200, 3: 300}
    writes = []
    monkeypatch.setattr(cr, "_get_title", lambda h: titles[h])
    monkeypatch.setattr(cr, "_set_title", lambda h, t: (titles.__setitem__(h, t), writes.append((h, t))))
    monkeypatch.setattr(cr, "_pid_of", lambda h: pids[h])
    monkeypatch.setattr(cr.user32, "IsWindow", lambda h: h in titles)
    r = cr.ClientRegistry()
    r.titles, r.writes, r.alive = titles, writes, titles
    return r


def test_index_stable_and_order_independent_of_call_order(reg):
    reg.assign_many([2, 1])                       # sorted by (pid, hwnd), not call order
    assert reg.get(1).index == 1 and reg.get(2).index == 2
    reg.assign(2); reg.assign(1)
    assert (reg.get(1).index, reg.get(2).index) == (1, 2)


def test_title_written_once(reg):
    reg.assign(1)
    n = len(reg.writes)
    for _ in range(5):
        reg.assign(1)
    assert len(reg.writes) == n and reg.titles[1] == "Erebus-1"


def test_original_never_saved_as_renamed_title(reg):
    e = reg.assign(3)                              # already "p1" from an earlier session
    assert e.original_title == cr.DEFAULT_ORIGINAL_TITLE


def test_restore_all_puts_original_back(reg):
    reg.assign_many([1, 2])
    reg.restore_all()
    assert reg.titles[1] == reg.titles[2] == "Wizard101(IT)"


def test_closed_window_frees_index(reg):
    reg.assign_many([1, 2])
    del reg.alive[1]
    reg.prune()
    assert reg.get(1) is None and reg.get(2).index == 2


def test_backoff_stops_after_max_attempts(reg, monkeypatch):
    reg.assign(1)
    results = [reg.hook_failed_attempt(1, "boom") for _ in range(cr.HOOK_MAX_ATTEMPTS)]
    assert results[:-1] == [True] * (cr.HOOK_MAX_ATTEMPTS - 1) and results[-1] is False
    assert reg.get(1).hook_state == "failed" and not reg.may_try_hook(1)
    reg.reset_hook(1)
    assert reg.may_try_hook(1)


def test_title_modes_live_and_idempotent(reg):
    reg.assign(1)
    reg.set_title_mode("original")
    assert reg.titles[1] == "Wizard101(IT)"
    reg.set_title_mode("character")                     # no name yet -> prefix fallback
    assert reg.titles[1] == "Erebus-1"
    assert reg.set_character(1, "Ana") is True
    assert reg.titles[1] == "Erebus-1 \u2014 Ana"
    n = len(reg.writes)
    assert reg.set_character(1, "Ana") is False         # unchanged -> no write
    reg.set_title_mode("character", show_prefix=False)
    assert reg.titles[1] == "Ana" and reg.label(1) == "P1"
    reg.set_character(1, "")                            # back to char select -> fallback
    assert reg.titles[1] == "Erebus-1"
    reg.set_title_mode("prefix")
    reg.set_character(1, "Bo")                          # not shown outside character mode
    assert reg.titles[1] == "Erebus-1"
    reg.restore_all()
    assert reg.titles[1] == "Wizard101(IT)"


def test_character_name_validation():
    from src.character_name import looks_like_name
    assert looks_like_name("Player1 Frostwind") and looks_like_name("Player2")
    for bad in ("", "Player Object", "Wizard101", "x", "a/b", "12345", None, "Player"):
        assert not looks_like_name(bad), bad
