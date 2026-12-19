"""v1.2.5 fix: `mass clickwindow` works per client (one client with the window hidden / missing never stops or
cancels the others, every client gets a result line), and teleports never spam: invalid XYZ is not written, the
friend-list TP has limited tries, backoff and a cooldown, the online-friends cycling is bounded. Friend TP default key
is Ctrl+8 since v1.3.0 (1.2.5: Ctrl+B; old plain 8 / untouched Ctrl+B moved once). Fake clients only, fictional names."""
from __future__ import annotations

import asyncio
import ctypes
import json
import math
import types
from pathlib import Path

import pytest
from loguru import logger

from src import tp_guard as TG
from src import window_click as WC
from src.erebus_core import XYZ, Rectangle
from src.erebus_core import mouse_handler as MHm
from src.erebus_core.memory.hooks import MouselessCursorMoveHook as M
from src.settings_manager import DEFAULT_HOTKEYS, HOTKEY_MIGRATIONS, SettingsManager

ROOT = Path(__file__).resolve().parents[1]
run = asyncio.run
DOWN = 0x201


# ------------------------------------------------------------------ fakes
class Win:
    def __init__(self, name, rect=(300, 400, 380, 440), visible=True, kids=()):
        self._n, self.vis, self.rect, self.kids, self._p = name, visible, rect, list(kids), None
        for k in self.kids:
            k._p = self

    async def name(self): return self._n
    async def is_visible(self): return self.vis
    async def parent(self): return self._p
    async def children(self): return self.kids
    async def scale_to_client(self): return Rectangle(*self.rect)
    async def window_rectangle(self): return Rectangle(*self.rect)
    async def get_windows_with_name(self, n): return []


class HH:
    def __init__(self): self.active = set()
    def _check_if_hook_active(self, c): return c in self.active
    async def activate_mouseless_cursor_hook(self): self.active.add(M)
    async def deactivate_mouseless_cursor_hook(self): self.active.discard(M)
    async def write_mouse_position(self, x, y): pass


class Client:
    n = 0

    def __init__(self, button=None, extra=()):
        Client.n += 1
        self.title = f"Wizard-{Client.n}"
        self.window_handle = 0x7000 + Client.n
        self.hook_handler = HH()
        kids = ([button] if button is not None else []) + list(extra)
        self.root_window = Win("Root", (0, 0, 800, 600), kids=[Win("WorldView", (0, 0, 800, 600), kids=kids)])
        self.render_context = types.SimpleNamespace(ui_scale=self._s)
        self.quest_xyz = XYZ(100.0, 200.0, 0.0)
        self.teleports = []
        self.quest_position = types.SimpleNamespace(position=self._qp)

    async def _s(self): return 1.0
    async def _qp(self): return self.quest_xyz
    async def is_loading(self): return False
    async def zone_name(self): return "Fictional/Commons"
    async def teleport(self, xyz, yaw=None): self.teleports.append(xyz)

    @property
    def downs(self): return self.mouse_handler.sent.count(DOWN)


@pytest.fixture
def mk(monkeypatch):
    monkeypatch.setattr(ctypes.windll.shcore, "SetProcessDpiAwareness", lambda *_: 0, raising=False)
    monkeypatch.setattr(MHm.MouseHandler, "_to_screen", lambda self, x, y: (x, y))
    monkeypatch.setattr(MHm, "CROWN_CHECK_TTL_S", 0.0)

    def make(**kw):
        c = Client(**kw)
        mh = MHm.MouseHandler(c)
        mh.click_predelay = 0
        mh.sent = []
        mh._send = lambda method, msg, w, l: mh.sent.append(msg)
        c.mouse_handler = mh
        return c
    return make


@pytest.fixture
def logs():
    out = []
    sid = logger.add(lambda m: out.append(m.record["message"]), level="DEBUG", format="{message}")
    yield out
    logger.remove(sid)


PATH = ["WorldView", "btnOk"]
LEGACY = "mass clickwindow ['WorldView', 'btnOk']"


def three(mk):
    """client with the button, client without it, client with it hidden"""
    return [mk(button=Win("btnOk")), mk(), mk(button=Win("btnOk", visible=False))]


# ------------------------------------------------------------------ mass clickwindow
def test_mass_click_window_one_found_one_missing_one_hidden(mk, logs):
    cs = three(mk)
    res = run(WC.mass_click_window(cs, PATH))
    assert [r.status for r in res] == [WC.CLICKED, WC.NOT_FOUND, WC.REFUSED]
    assert [c.downs for c in cs] == [1, 0, 0]
    text = "\n".join(logs)
    assert f"{cs[0].title}: clicked WorldView/btnOk" in text
    assert f"{cs[1].title}: window not found WorldView/btnOk" in text
    assert f"{cs[2].title}: found WorldView/btnOk, click refused" in text and "hidden" in text
    assert "clicked on 1/3 client(s)" in text


def test_missing_first_does_not_stop_the_others(mk):
    cs = [mk(), mk(button=Win("btnOk", visible=False)), mk(button=Win("btnOk")), mk(button=Win("btnOk"))]
    res = run(WC.mass_click_window(cs, PATH))
    assert [c.downs for c in cs] == [0, 0, 1, 1] and sum(r.ok for r in res) == 2


def test_legacy_bot_line_mass_clickwindow(mk):
    from src.command_parser import parse_command
    cs = three(mk)
    run(parse_command(cs, LEGACY))                       # no exception: the bot goes on
    assert [c.downs for c in cs] == [1, 0, 0]


def test_legacy_bot_line_single_client(mk):
    from src.command_parser import parse_command
    cs = [mk(button=Win("btnOk")), mk(button=Win("btnOk"))]
    cs[0].title, cs[1].title = "p1", "p2"
    run(parse_command(cs, "p2 clickwindow ['WorldView', 'btnOk']"))
    assert [c.downs for c in cs] == [0, 1]


def _run_vm(clients, line):
    from src.bot_runner import compile_script
    from src.shadowlang.vm import VM
    v = VM(clients)
    v.program = compile_script(f"###shadow_expertmode\n{line}\n")
    v.running = True

    async def go():
        for _ in range(50):
            if not v.running:
                break
            await v.step()
    run(go())


def test_shadowlang_mass_clickwindow_hidden_client_cancels_nobody(mk):
    cs = [mk(button=Win("btnOk", visible=False)), mk(button=Win("btnOk")), mk()]
    sent = [c.mouse_handler.sent for c in cs]                # the VM swaps the class of its clients (upgrade_clients)
    _run_vm(cs, "mass clickwindow ['WorldView', 'btnOk']")   # was: ExceptionGroup + the click on client 2 cancelled
    assert [s.count(DOWN) for s in sent] == [0, 1, 0]


def test_a_click_error_on_one_client_is_reported_not_raised(mk, logs):
    good, bad = mk(button=Win("btnOk")), mk(button=Win("btnOk"))

    async def boom(*a, **k):
        raise OSError("memory read failed")
    bad.mouse_handler.click_window = boom
    res = run(WC.mass_click_window([bad, good], PATH))
    assert [r.status for r in res] == [WC.ERROR, WC.CLICKED] and good.downs == 1
    assert "memory read failed" in "\n".join(logs)


def test_a_hung_client_times_out_and_the_others_still_click(mk):
    hung, good = mk(button=Win("btnOk")), mk(button=Win("btnOk"))

    async def never(*a, **k):
        await asyncio.sleep(3600)
    hung.mouse_handler.click_window = never
    res = run(WC.mass_click_window([hung, good], PATH, timeout=0.05))
    assert res[0].status == WC.ERROR and "timed out" in res[0].detail and good.downs == 1


def test_visible_sibling_with_the_same_name_is_used(mk):
    c = mk(button=Win("btnOk", rect=(10, 10, 12, 12), visible=False), extra=[Win("btnOk", rect=(300, 300, 360, 330))])
    res = run(WC.mass_click_window([c], PATH))
    assert res[0].ok and c.downs == 1                    # the old search took the first (hidden) one


def test_tolerant_names_and_path_formats(mk):
    c = mk(button=Win("btnOk"))
    for path in ([" worldview ", "BTNOK"], "WorldView/btnOk", "['WorldView', 'btnOk']", ("WorldView", "btnOk")):
        assert run(WC.click_window_report(c, path)).ok, path
    assert c.downs == 4


def test_extra_container_level_found_by_unique_search(mk):
    c = mk(extra=[Win("ContainerNew", (0, 0, 800, 600), kids=[Win("btnOk")])])
    r = run(WC.click_window_report(c, PATH))
    assert r.ok and r.how == "search" and c.downs == 1


def test_top_level_must_match_no_blind_search(mk):
    c = mk(button=Win("btnOk"))
    r = run(WC.click_window_report(c, ["WrongTop", "btnOk"]))
    assert r.status == WC.NOT_FOUND and "'WrongTop' not found under 'root'" in r.detail and c.downs == 0


def test_ambiguous_search_is_not_clicked(mk):
    c = mk(extra=[Win("A", kids=[Win("btnOk")]), Win("B", kids=[Win("btnOk")])])
    r = run(WC.click_window_report(c, PATH))
    assert r.status == WC.NOT_FOUND and "ambiguous" in r.detail and c.downs == 0


def test_crown_shop_corner_still_guarded(mk):
    c = mk(button=Win("btnOk", rect=(20, 20, 80, 60)))
    r = run(WC.click_window_report(c, PATH))
    assert r.status == WC.REFUSED and "Crown Shop" in r.detail and c.downs == 0


def test_window_names_are_not_localized():
    assert WC.normalize_path("WorldView / btnOk ") == ["WorldView", "btnOk"]
    assert WC.normalize_path(None) == [] and WC.normalize_path([]) == []


def test_empty_selection_and_empty_path(mk, logs):
    assert run(WC.mass_click_window([], PATH)) == []
    r = run(WC.click_window_report(mk(button=Win("btnOk")), []))
    assert r.status == WC.NOT_FOUND and r.detail == "empty path"


def test_legacy_click_xy_parses_both_numbers(mk):
    from src.command_parser import parse_command
    c = mk()
    run(parse_command([c], f"{c.title} click 400 300"))     # was int('400', base=300) -> ValueError
    assert c.downs == 1


# ------------------------------------------------------------------ teleport: invalid XYZ
@pytest.mark.parametrize("xyz,word", [
    (None, "no target"), (XYZ(0.0, 0.0, 0.0), "(0, 0, 0)"), (XYZ(math.nan, 1.0, 1.0), "invalid"),
    (XYZ(math.inf, 1.0, 1.0), "invalid"), (XYZ(5e7, 1.0, 1.0), "out of range"), ("xyz", "not a position")])
def test_xyz_problem(xyz, word):
    assert word in TG.xyz_problem(xyz)


def test_xyz_ok():
    assert TG.xyz_problem(XYZ(-1200.5, 3400.0, -12.0)) is None


def test_legacy_quest_tp_without_quest_target_teleports_nobody(mk, logs):
    from src.command_parser import parse_command
    cs = [mk(), mk()]
    cs[0].quest_xyz = XYZ(0.0, 0.0, 0.0)
    run(parse_command(cs, "mass tp quest"))
    assert all(not c.teleports for c in cs) and "teleport skipped - no target position (0, 0, 0)" in "\n".join(logs)
    cs[0].quest_xyz = XYZ(10.0, 20.0, 30.0)
    run(parse_command(cs, "mass tp quest"))
    assert all(len(c.teleports) == 1 for c in cs)


def test_shadowlang_teleport_to_missing_client_is_a_clear_error(mk):
    from src.bot_runner import format_diagnostic
    with pytest.raises(BaseExceptionGroup) as ei:
        _run_vm([mk(), mk()], "mass tp p5")
    diag = format_diagnostic("bot.txt", ei.value, "mass tp p5", 1)
    assert diag.startswith("bot.txt:1: VMError: teleport to p5: there is no client p5")


def test_bot_diagnostic_unwraps_a_failed_friend_tp():
    from src.bot_runner import format_diagnostic
    eg = ExceptionGroup("unhandled errors in a TaskGroup", [TG.TeleportFailed("Friend TP P2 -> X failed after 1 try"),
                                                             TG.TeleportFailed("Friend TP P3 -> X failed after 1 try")])
    d = format_diagnostic("bot.txt", eg, "a\nmass friendtp X", 2)
    assert d.startswith("bot.txt:2: TeleportFailed: Friend TP P2 -> X failed after 1 try (+1 more)")
    assert d.endswith("> mass friendtp X")


# ------------------------------------------------------------------ friend TP guard
class Clock:
    def __init__(self): self.t = 1000.0
    def __call__(self): return self.t


def guard():
    clock, sleeps = Clock(), []

    async def sleep(s):
        sleeps.append(s)
        clock.t += s
    return TG.FriendTpGuard(clock=clock, sleep=sleep, timeout=0.2), clock, sleeps


def fake_tp(errors):
    calls = []

    async def tp(client, *, name=None, icon_list=None, icon_index=None):
        calls.append((name, icon_list, icon_index))
        e = errors[min(len(calls) - 1, len(errors) - 1)] if errors else None
        if e == "hang":
            await asyncio.sleep(3600)
        if e:
            raise e
    return tp, calls


def test_friend_tp_no_contact_fails_once_then_cooldown_no_spam(mk):
    g, clock, sleeps = guard()
    tp, calls = fake_tp([ValueError("No friends online")])
    c = mk()
    with pytest.raises(TG.TeleportFailed, match="No friends online") as ei:
        run(TG.friend_teleport(c, name="Fictional Leader", guard=g, teleport=tp))
    assert len(calls) == 1 and sleeps == [] and ei.value.retry_in == 15.0       # not retried: cannot succeed
    for _ in range(20):                                                           # a loop calling it again and again
        with pytest.raises(TG.TeleportFailed, match="skipped"):
            run(TG.friend_teleport(c, name="Fictional Leader", guard=g, teleport=tp))
    assert len(calls) == 1                                                        # zero new clicks
    assert c.hook_handler.active == set()                                         # mouseless released


def test_friend_tp_not_in_list_is_final(mk):
    g, _, _ = guard()
    tp, calls = fake_tp([ValueError("Could not find friend with icon None icon list None and/or name Nobody")])
    with pytest.raises(TG.TeleportFailed):
        run(TG.friend_teleport(mk(), name="Nobody", guard=g, teleport=tp))
    assert len(calls) == 1


def test_friend_tp_transient_errors_limited_tries_with_backoff(mk):
    g, clock, sleeps = guard()
    tp, calls = fake_tp([RuntimeError("window not ready")])
    with pytest.raises(TG.TeleportFailed, match="after 3 tries: window not ready") as ei:
        run(TG.friend_teleport(mk(), name="Fictional Leader", guard=g, teleport=tp))
    assert len(calls) == 3 and sleeps == [1.0, 2.0] and ei.value.attempts == 3


def test_friend_tp_cooldown_grows_and_expires(mk):
    g, clock, _ = guard()
    tp, calls = fake_tp([ValueError("No friends online")])
    c = mk()
    waits = []
    for _ in range(5):
        with pytest.raises(TG.TeleportFailed) as ei:
            run(TG.friend_teleport(c, name="X", guard=g, teleport=tp))
        waits.append(ei.value.retry_in)
        clock.t += ei.value.retry_in + 0.1                                        # wait out the cooldown
    assert waits == [15.0, 30.0, 60.0, 120.0, 120.0] and len(calls) == 5


def test_friend_tp_success_after_retry_clears_failures(mk):
    g, _, sleeps = guard()
    tp, calls = fake_tp([RuntimeError("busy"), None])
    c = mk()
    assert run(TG.friend_teleport(c, name="X", guard=g, teleport=tp)) == 2
    assert g.blocked_for((c.window_handle, "x")) == 0


def test_friend_tp_hang_is_bounded(mk):
    g, _, _ = guard()
    tp, calls = fake_tp(["hang"])
    with pytest.raises(TG.TeleportFailed, match="no answer"):
        run(TG.friend_teleport(mk(), name="X", guard=g, teleport=tp))
    assert len(calls) == 3


def test_friend_tp_refused_click_is_not_retried(mk):
    g, _, _ = guard()
    tp, calls = fake_tp([MHm.CrownShopOpen("Crown Shop open")])
    with pytest.raises(TG.TeleportFailed, match="Crown Shop open"):
        run(TG.friend_teleport(mk(), name="X", guard=g, teleport=tp))
    assert len(calls) == 1


def test_friend_tp_empty_name_and_other_targets_independent(mk):
    g, _, _ = guard()
    tp, calls = fake_tp([ValueError("No friends online")])
    c = mk()
    with pytest.raises(TG.TeleportFailed, match="empty friend name"):
        run(TG.friend_teleport(c, name="  ", guard=g, teleport=tp))
    assert calls == []
    with pytest.raises(TG.TeleportFailed):
        run(TG.friend_teleport(c, name="A", guard=g, teleport=tp))
    with pytest.raises(TG.TeleportFailed, match="No friends online"):             # another target: own budget
        run(TG.friend_teleport(c, icon_list=1, icon_index=50, guard=g, teleport=tp))
    assert len(calls) == 2


def test_teleport_failed_is_a_value_error():
    assert issubclass(TG.TeleportFailed, ValueError)


# ------------------------------------------------------------------ friend list cycling bounded
class Label:
    def __init__(self, seq): self.seq, self.i = seq, 0
    async def maybe_text(self): return self.seq[min(self.i, len(self.seq) - 1)]


@pytest.mark.parametrize("label", ["Online Friends", "<center>Amici online</center>", "Amici Online", "Amici in linea"])
def test_online_label_localized(label):
    from src.erebus_core.scripting.utils import is_online_friends_label
    assert is_online_friends_label(label.replace("<center>", "").replace("</center>", ""))


@pytest.mark.parametrize("label", ["Friends", "Amici", "Ignored", "Offline Friends", "", None])
def test_not_online_label(label):
    from src.erebus_core.scripting.utils import is_online_friends_label
    assert not is_online_friends_label(label)


def test_cycle_to_online_friends_gives_up(monkeypatch):
    from src.erebus_core.scripting import utils as SU
    lab = Label(["Friends", "Ignored"] * 50)
    clicks = []

    async def named(parent, name):
        return lab if name == "lblFriendsList" else Win(name)

    async def click(w):
        clicks.append(w)
        lab.i += 1

    async def no_wait(*a, **k):
        return None
    monkeypatch.setattr(SU, "_maybe_get_named_window", named)
    monkeypatch.setattr(SU, "maybe_wait_for_value_with_timeout", no_wait)
    client = types.SimpleNamespace(mouse_handler=types.SimpleNamespace(click_window=click))
    with pytest.raises(ValueError, match="Online friends list not found"):
        run(SU._cycle_to_online_friends(client, object()))
    assert len(clicks) == SU.ONLINE_LIST_MAX_CLICKS                                  # was: forever


def test_cycle_to_online_friends_italian_client(monkeypatch):
    from src.erebus_core.scripting import utils as SU
    lab = Label(["Amici", "Amici online"])
    clicks = []

    async def named(parent, name):
        return lab if name == "lblFriendsList" else Win(name)

    async def click(w):
        clicks.append(w)
        lab.i += 1

    async def no_wait(*a, **k):
        return None
    monkeypatch.setattr(SU, "_maybe_get_named_window", named)
    monkeypatch.setattr(SU, "maybe_wait_for_value_with_timeout", no_wait)
    run(SU._cycle_to_online_friends(types.SimpleNamespace(mouse_handler=types.SimpleNamespace(click_window=click)), object()))
    assert len(clicks) == 1


def test_click_window_until_closed_is_bounded(monkeypatch):
    from src import utils as U
    clicks = []

    async def visible(c, p): return True
    async def click(c, p): clicks.append(p)
    async def nap(s): pass

    class MH:
        async def __aenter__(self): pass
        async def __aexit__(self, *a): pass
    monkeypatch.setattr(U, "is_visible_by_path", visible)
    monkeypatch.setattr(U, "click_window_by_path", click)
    c = types.SimpleNamespace(title="Wizard-X", mouse_handler=MH())
    assert run(U.click_window_until_closed(c, ["A", "B"], max_clicks=5, interval=0)) is True
    assert len(clicks) == 5                                                          # was: forever, no sleep


def test_questing_has_no_unbounded_click_or_hang_loops():
    src = (ROOT / "src" / "questing.py").read_text(encoding="utf-8")
    assert "while await is_visible_by_path(c, friend_is_busy_and_dungeon_reset_path)" not in src
    assert "while True:\n                                        await asyncio.sleep(1.0)" not in src
    assert src.count("_tp_guard.friend_teleport(") == 2
    assert "await teleport_to_friend_from_list(" not in src


def test_every_bot_path_uses_the_guards():
    cp = (ROOT / "src" / "command_parser.py").read_text(encoding="utf-8")
    vm = (ROOT / "src" / "shadowlang" / "vm.py").read_text(encoding="utf-8")
    eb = (ROOT / "erebus.py").read_text(encoding="utf-8")
    assert "mass_click_window(clients, split_command[2])" in cp and "click_window_by_path(client, split_command[2]" not in cp
    assert "click_window_report(client, path)" in vm
    assert "await teleport_to_friend_from_list(" not in cp and "await teleport_to_friend_from_list(" not in vm
    assert "_tp_guard.friend_tp_to_leader(p, leader_name)" in eb          # v1.3.0: p1 by name, then icon 1/50


# ------------------------------------------------------------------ Friend TP key: Ctrl+8 (v1.3.0; 1.2.5 had Ctrl+B)
CTRL8 = {"key": "EIGHT", "modifiers": ["CTRL"]}


def test_friend_tp_default_is_ctrl_8_not_a_typing_key():
    from src import hotkey_bindings as hb
    b = DEFAULT_HOTKEYS["friend_tp"]
    assert b == CTRL8 and not hb.is_typing_key(b)
    assert hb.describe(b) == "CTRL+EIGHT"


def _settings(tmp_path, hotkeys, settings=None):
    p = tmp_path / "settings.json"
    p.write_text(json.dumps({"hotkeys": hotkeys, "settings": settings or {}}), encoding="utf-8")
    return p


def test_old_plain_8_moved_to_ctrl_8_once(tmp_path):
    p = _settings(tmp_path, {"friend_tp": {"key": "eight", "modifiers": []}})
    sm = SettingsManager(str(p))
    assert sm.get_hotkeys()["friend_tp"] == CTRL8
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["settings"]["friend_tp_hotkey_migrated"] is True
    assert data["settings"]["friend_tp_hotkey_migrated_v130"] is True
    sm.set_hotkey("friend_tp", "EIGHT", [])                     # the user goes back to 8 on purpose
    assert SettingsManager(str(p)).get_hotkeys()["friend_tp"] == {"key": "EIGHT", "modifiers": []}


def test_untouched_v125_ctrl_b_moved_to_ctrl_8_once(tmp_path):
    p = _settings(tmp_path, {"friend_tp": {"key": "B", "modifiers": ["CTRL"]}}, {"friend_tp_hotkey_migrated": True})
    sm = SettingsManager(str(p))
    assert sm.get_hotkeys()["friend_tp"] == CTRL8
    sm.set_hotkey("friend_tp", "B", ["CTRL"])                   # chosen again on purpose: kept from now on
    assert SettingsManager(str(p)).get_hotkeys()["friend_tp"] == {"key": "B", "modifiers": ["CTRL"]}


def test_custom_friend_tp_key_kept(tmp_path):
    p = _settings(tmp_path, {"friend_tp": {"key": "F12", "modifiers": []}})
    assert SettingsManager(str(p)).get_hotkeys()["friend_tp"] == {"key": "F12", "modifiers": []}


def test_ctrl_8_already_used_by_another_action_is_not_taken(tmp_path):
    p = _settings(tmp_path, {"friend_tp": {"key": "EIGHT", "modifiers": []},
                             "xyz_sync": dict(CTRL8)})
    hk = SettingsManager(str(p)).get_hotkeys()
    assert hk["friend_tp"] == {"key": "EIGHT", "modifiers": []} and hk["xyz_sync"] == CTRL8


def test_new_install_gets_ctrl_8(tmp_path):
    sm = SettingsManager(str(tmp_path / "fresh.json"))
    assert sm.get_hotkeys()["friend_tp"] == CTRL8


def test_migration_table():
    assert [m[0] for m in HOTKEY_MIGRATIONS] == ["friend_tp", "friend_tp"]
    assert all(m[2] == CTRL8 for m in HOTKEY_MIGRATIONS)
