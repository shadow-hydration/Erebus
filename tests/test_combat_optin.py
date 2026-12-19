"""v1.2.5 fix: the Combat module is strictly opt-in. Entering a battle with nothing switched on never starts Combat,
never activates the mouseless hook and never clicks; switched on explicitly it plays as before; the first battle tick can
never click inside the Crown Shop corner. Fake clients only, fictional names."""
from __future__ import annotations

import asyncio
import ctypes
import json
import re
import types
from pathlib import Path

import pytest

from src import combat_optin as CO
from src import hotkey_bindings as hb
from src.combat_supervisor import supervise_combat
from src.erebus_core import Rectangle
from src.erebus_core import mouse_handler as MHm
from src.erebus_core.memory.hooks import MouselessCursorMoveHook as M
from src.erebus_core.mouse_handler import MouseHandler, UnsafeClick
from src.settings_manager import DEFAULT_HOTKEYS, DEFAULT_SETTINGS, SettingsManager

ROOT = Path(__file__).resolve().parents[1]
run = asyncio.run


@pytest.fixture(autouse=True)
def _switch_off():
    CO.COMBAT.reset()
    yield
    CO.COMBAT.reset()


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


class HH:
    def __init__(self):
        self.active, self.calls, self.writes = set(), [], []

    def _check_if_hook_active(self, c): return c in self.active
    async def activate_mouseless_cursor_hook(self): self.calls.append("on"); self.active.add(M)
    async def deactivate_mouseless_cursor_hook(self): self.calls.append("off"); self.active.discard(M)
    async def write_mouse_position(self, x, y): self.writes.append((x, y))


class Duel:
    def __init__(self, base=0x5000, phase="planning"):
        self.base, self.phase = base, phase

    async def read_base_address(self): return self.base
    async def duel_phase(self): return types.SimpleNamespace(name=self.phase)


class Client:
    def __init__(self, card=None, scale=1.0):
        self.title = "Wizard-A"
        self.window_handle = 0
        self.hook_handler = HH()
        self.card = card or Win("Card1")
        self.root_window = Win("Root", (0, 0, 800, 600), kids=[self.card])
        self.duel = Duel()
        self.battle = True
        self.scale = scale
        self.render_context = types.SimpleNamespace(ui_scale=self._scale)

    async def _scale(self): return self.scale
    async def in_battle(self): return self.battle
    async def is_loading(self): return False
    async def zone_name(self): return "Fictional/Arena"


@pytest.fixture
def mk(monkeypatch):
    monkeypatch.setattr(ctypes.windll.shcore, "SetProcessDpiAwareness", lambda *_: 0, raising=False)
    monkeypatch.setattr(MHm.MouseHandler, "_to_screen", lambda self, x, y: (x, y))
    monkeypatch.setattr(MHm, "CROWN_CHECK_TTL_S", 0.0)

    def make(**kw):
        c = Client(**kw)
        mh = MouseHandler(c)
        mh.click_predelay = 0
        mh.sent = []
        mh._send = lambda method, msg, w, l: mh.sent.append(msg)
        c.mouse_handler = mh
        return c, mh
    return make


def _consume(f):
    try:
        f.exception()
    except BaseException:
        pass


class Backend:
    """The erebus.py combat wiring in miniature: one switch, one task, `modules` like the status bar, the battle-entry
    hook (`_maybe_auto_start_combat`) and the real supervisor + mouse handler underneath."""

    def __init__(self, clients, settings=None):
        self.clients, self.settings, self.task, self.battles = clients, dict(settings or {}), None, []

    def modules(self):
        return ["combat"] if self.task is not None and not self.task.done() else []

    def running(self):
        return self.task is not None and not self.task.done()

    def start(self, source):
        CO.COMBAT.enable(source)
        self.task = asyncio.ensure_future(asyncio.gather(*[
            supervise_combat(c, lambda _c: True, lambda: False, self._battle, poll=0.01, retry=0.01) for c in self.clients]))
        self.task.add_done_callback(_consume)

    def stop(self, source="toggle"):
        CO.COMBAT.disable(source)
        if self.task is not None:
            self.task.cancel()
            self.task = None

    def battle_entered(self, client):
        if CO.should_auto_start(self.settings.get, running=self.running(), frozen=False, entered=True):
            self.start("auto_start")

    def _battle(self, client):
        backend = self

        class Battle:
            async def handle_combat(self):
                backend.battles.append(client.title)
                await client.mouse_handler.click_window(client.card)
                while await client.in_battle():
                    await asyncio.sleep(0.01)
        return Battle()


# ------------------------------------------------------------------ 1. nothing on: battle entry does nothing
def test_battle_entry_with_everything_off_starts_nothing_and_never_clicks(mk):
    c, mh = mk()

    async def go():
        be = Backend([c])                                       # default settings: auto-start OFF
        c.battle = True
        be.battle_entered(c)
        await asyncio.sleep(0.1)
        assert be.modules() == [] and be.battles == []
        assert not CO.COMBAT.enabled
        # even a Combat worker left behind (e.g. a stale task) cannot play nor click while the switch is off
        ticks = []
        await asyncio.wait_for(supervise_combat(c, lambda _c: True, lambda: False, be._battle, poll=0.005,
                                                stop_after=lambda: ticks.append(1) or len(ticks) > 8), 2)
        assert be.battles == []
    run(go())
    assert mh.sent == [] and c.hook_handler.calls == [] and c.hook_handler.writes == []


def test_auto_start_is_strictly_opt_in():
    assert DEFAULT_SETTINGS["combat_auto_start"] is False
    for v in (None, False, "true", "True", 1, 1.0, [True], {"on": True}):
        assert CO.auto_start_enabled({"combat_auto_start": v}.get) is False, v
    assert CO.auto_start_enabled({"combat_auto_start": True}.get) is True
    assert CO.auto_start_enabled(lambda k: 1 / 0) is False
    on = {"combat_auto_start": True}.get
    assert CO.should_auto_start(on, running=False, frozen=False, entered=True)
    assert not CO.should_auto_start(on, running=True, frozen=False, entered=True)        # already on: no restart
    assert not CO.should_auto_start(on, running=False, frozen=True, entered=True)        # freecam on
    assert not CO.should_auto_start(on, running=False, frozen=False, entered=False)
    assert not CO.should_auto_start({}.get, running=False, frozen=False, entered=True)


def test_switch_never_turns_on_without_an_explicit_source():
    with pytest.raises(ValueError):
        CO.COMBAT.enable("battle_entry")
    with pytest.raises(ValueError):
        CO.COMBAT.enable("")
    assert not CO.COMBAT.enabled and CO.COMBAT.history == []
    assert CO.COMBAT.enable("hotkey") and CO.COMBAT.enabled and CO.COMBAT.source == "hotkey"
    assert CO.COMBAT.disable("toggle") and not CO.COMBAT.enabled


# ------------------------------------------------------------------ 2. explicit: works as before
def test_explicit_combat_plays_and_clicks_then_stops_cleanly(mk):
    c, mh = mk()

    async def go():
        be = Backend([c])
        be.start("gui")
        assert be.modules() == ["combat"]
        for _ in range(100):
            await asyncio.sleep(0.01)
            if mh.sent:
                break
        assert be.battles == ["Wizard-A"]
        assert mh.sent.count(MHm.WM_LBUTTONDOWN) == 1 and mh.sent.count(MHm.WM_LBUTTONDOWN + 1) == 1
        be.stop()
        await asyncio.sleep(0.05)
        assert be.modules() == [] and not CO.COMBAT.enabled
        n = len(mh.sent)
        await asyncio.sleep(0.05)
        assert len(mh.sent) == n
    run(go())


def test_auto_start_on_starts_combat_at_battle_entry(mk):
    c, mh = mk()

    async def go():
        be = Backend([c], {"combat_auto_start": True})
        be.battle_entered(c)
        assert be.modules() == ["combat"] and CO.COMBAT.source == "auto_start"
        for _ in range(100):
            await asyncio.sleep(0.01)
            if mh.sent:
                break
        be.stop()
    run(go())
    assert mh.sent


def test_a_click_from_the_combat_worker_is_refused_once_combat_is_off(mk):
    c, mh = mk()

    async def go():
        token = CO.CLICK_OWNER.set("combat")
        try:
            with pytest.raises(UnsafeClick, match="combat module is not enabled"):
                await mh.click_window(c.card)
            with pytest.raises(UnsafeClick, match="combat module is not enabled"):
                await mh.click(400, 300)
            assert await mh.set_mouse_position(400, 300) is None          # no hover either
            CO.COMBAT.enable("hotkey")
            await mh.click_window(c.card)
        finally:
            CO.CLICK_OWNER.reset(token)
        CO.COMBAT.disable("toggle")
        await mh.click(400, 300)                                          # other owners (bots, scripts) unaffected
    run(go())
    assert mh.sent.count(MHm.WM_LBUTTONDOWN) == 2
    assert c.hook_handler.writes[0] != (400, 300) or len(c.hook_handler.writes) >= 2


# ------------------------------------------------------------------ 3. first battle tick vs the Crown Shop corner
def test_first_tick_low_ui_scale_never_shrinks_the_crown_shop_box(mk):
    assert MHm.crown_box(0.5) == MHm.CROWN_SHOP_BOX and MHm.crown_box(0.25) == MHm.CROWN_SHOP_BOX
    assert MHm.crown_box(True) == MHm.CROWN_SHOP_BOX and MHm.crown_box(1.5) == (0, 0, 172, 150)
    c, mh = mk(card=Win("Card1", rect=(60, 50, 100, 90)), scale=0.5)    # centre (80, 70): inside the real button
    CO.COMBAT.enable("hotkey")

    async def go():
        with pytest.raises(UnsafeClick, match="Crown Shop"):
            await mh.click(80, 70)
        with pytest.raises(UnsafeClick, match="Crown Shop"):
            await mh.click_window(c.card)
    run(go())
    assert mh.sent == [] and c.hook_handler.writes == []


@pytest.mark.parametrize("scale", [0.3, 0.5, 0.8, 1.0, 1.25, 2.0])
def test_no_point_of_the_crown_shop_corner_is_ever_clickable(mk, scale):
    c, mh = mk(scale=scale)
    CO.COMBAT.enable("hotkey")

    async def go():
        for x in range(1, 115, 9):
            for y in range(1, 100, 9):
                with pytest.raises(UnsafeClick):
                    await mh.click(x, y)
    run(go())
    assert mh.sent == []


def test_first_battle_tick_without_a_readable_duel_does_not_play(mk):
    c, mh = mk()
    c.duel = Duel(base=0)                                                 # battle flag up, duel not there yet
    battles = []

    class Battle:
        async def handle_combat(self):
            battles.append(1)
            await c.mouse_handler.click_window(c.card)

    async def go():
        ticks = []
        await supervise_combat(c, lambda _c: True, lambda: False, lambda _c: Battle(), poll=0.001,
                               stop_after=lambda: ticks.append(1) or len(ticks) > 5, is_enabled=lambda: True)
        assert battles == []
        c.duel = Duel(base=0x7000)
        ticks.clear()
        CO.COMBAT.enable("hotkey")
        await supervise_combat(c, lambda _c: True, lambda: False, lambda _c: Battle(), poll=0.001,
                               stop_after=lambda: bool(battles))
    run(go())
    assert battles == [1] and mh.sent


# ------------------------------------------------------------------ 4. hotkey default + migration of old settings
def test_combat_hotkey_is_no_longer_a_typing_key():
    assert DEFAULT_HOTKEYS["toggle_combat"] == {"key": "NINE", "modifiers": ["CTRL"]} == CO.DEFAULT_HOTKEY
    assert not hb.is_typing_key(DEFAULT_HOTKEYS["toggle_combat"])
    assert hb.is_typing_key(CO.OLD_DEFAULT_HOTKEY)


def _write(tmp_path, data):
    p = tmp_path / "settings.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    return p


def test_old_settings_auto_start_true_and_plain_nine_are_reset_once(tmp_path):
    p = _write(tmp_path, {"settings": {"combat_auto_start": True, "auto_combat": True, "auto_start_combat": "yes"},
                          "hotkeys": {**DEFAULT_HOTKEYS, "toggle_combat": {"key": "nine", "modifiers": []}}})
    sm = SettingsManager(str(p))
    assert sm.get_setting("combat_auto_start") is False and sm.get_setting("combat_optin_migrated") is True
    saved = json.loads(p.read_text(encoding="utf-8"))
    assert "auto_combat" not in saved["settings"] and "auto_start_combat" not in saved["settings"]
    assert saved["hotkeys"]["toggle_combat"] == {"key": "NINE", "modifiers": ["CTRL"]}
    sm.set_setting("combat_auto_start", True)                             # an explicit choice afterwards is kept
    sm.set_hotkey("toggle_combat", "NINE", [])
    sm2 = SettingsManager(str(p))
    assert sm2.get_setting("combat_auto_start") is True
    assert sm2.get_hotkeys()["toggle_combat"] == {"key": "NINE", "modifiers": []}


def test_a_custom_combat_hotkey_is_kept_and_new_installs_start_off(tmp_path):
    p = _write(tmp_path, {"hotkeys": {**DEFAULT_HOTKEYS, "toggle_combat": {"key": "F10", "modifiers": []}}})
    sm = SettingsManager(str(p))
    assert sm.get_hotkeys()["toggle_combat"] == {"key": "F10", "modifiers": []}
    fresh = SettingsManager(str(tmp_path / "new.json"))
    assert fresh.get_setting("combat_auto_start") is False
    assert fresh.get_hotkeys()["toggle_combat"] == CO.DEFAULT_HOTKEY
    assert CO.settings_migration({"combat_optin_migrated": True}.get, {}) == ({}, {})


# ------------------------------------------------------------------ 5. UI toggle + backend wiring
def test_settings_combat_card_has_the_auto_start_toggle_default_off():
    from PyQt6.QtWidgets import QApplication, QCheckBox
    from src.ui.controller import MockController
    from src.ui.pages.settings import SettingsPage
    app = QApplication.instance() or QApplication([])
    ctl = MockController()
    p = SettingsPage(ctl)
    p.load()
    box = p.w["combat_auto_start"]
    assert isinstance(box, QCheckBox) and not box.isChecked()
    box.setChecked(True)
    assert p.collect()["combat_auto_start"] is True
    en = json.loads((ROOT / "locales" / "en.json").read_text(encoding="utf-8"))
    it = json.loads((ROOT / "locales" / "it.json").read_text(encoding="utf-8"))
    assert it["settings.combat_auto_start"] == "Auto-avvia in combattimento" and en["settings.combat_auto_start"]
    assert set(en) == set(it)
    del app


def test_backend_starts_combat_only_through_the_explicit_switch():
    src = (ROOT / "erebus.py").read_text(encoding="utf-8")
    starts = [m.start() for m in re.finditer(r"try_task_coro\(combat_loop", src)]
    assert len(starts) == 2                                               # _start_combat + the gated restart
    start_fn = src.index("def _start_combat(")
    assert start_fn < starts[0] < src.index("def _stop_combat(")
    assert "_combat_optin.COMBAT.enabled" in src[starts[1] - 300:starts[1]]
    entry = src.index("now_c = await client.in_battle()")
    assert "_maybe_auto_start_combat(client)" in src[entry:entry + 600]
    assert "await toggle_combat_hotkey(False)\n" not in src                # the SetPlaystyles double toggle is gone
    assert "_combat_optin.should_auto_start(settings.get_setting" in src
