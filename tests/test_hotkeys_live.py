"""Hotkey registration/dispatch (F1-F10 and modifiers), UI switches mirroring backend state, speedhack panel."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import asyncio
import sys
import time

import pytest
from PyQt6.QtWidgets import QApplication

from src import hotkey_bindings as hb
from src.settings_manager import DEFAULT_HOTKEYS
from src.speed import speed_to_raw
from src.ui import theme
from src.ui.controller import MockController
from src.ui.pages.hotkeys import HotkeysPage
from src.erebus_core import Keycode, ModifierKeys

F_ACTIONS = {"F1": "toggle_freecam", "F2": "toggle_sigil", "F3": "toggle_questing", "F4": "toggle_dialogue",
             "F5": "toggle_speed", "F6": "mass_tp", "F7": "quest_tp", "F8": "xyz_sync"}


class FakeListener:
    def __init__(self, reject=()):
        self.added, self.removed, self.reject = {}, [], set(reject)

    async def add_hotkey(self, key, cb, *, modifiers=0):
        if key.name in self.reject:
            raise ValueError("already registered")
        self.added[(key.name, int(modifiers))] = cb

    async def remove_hotkey(self, key, *, modifiers=0):
        self.removed.append((key.name, int(modifiers)))
        self.added.pop((key.name, int(modifiers)), None)


def run(c):
    return asyncio.run(c)


def test_default_bindings_cover_f1_to_f10_and_dispatch_to_their_action():
    fired = []
    lst = FakeListener()
    active = run(hb.register_all(lst, DEFAULT_HOTKEYS, lambda aid: (lambda: fired.append(aid)), skip={"kill_tool"}))
    for key, aid in F_ACTIONS.items():
        assert active[aid]["key"] == key
        assert (key, int(ModifierKeys.NOREPEAT)) in lst.added                       # keycode resolved + NOREPEAT
    assert ("F1", int(ModifierKeys.NOREPEAT | ModifierKeys.SHIFT)) in lst.added     # Shift+F1 freecam tp
    assert ("F4", int(ModifierKeys.NOREPEAT | ModifierKeys.SHIFT)) in lst.added
    assert "kill_tool" not in active
    lst.added[("F5", int(ModifierKeys.NOREPEAT))]()
    lst.added[("F1", int(ModifierKeys.NOREPEAT))]()
    assert fired == ["toggle_speed", "toggle_freecam"]


def test_key_names_are_case_insensitive_and_f9_f10_resolve():
    assert hb.keycode_of({"key": "f1"}) is Keycode.F1 and hb.keycode_of({"key": " F10 "}) is Keycode.F10
    assert hb.keycode_of({"key": "F9"}) is Keycode.F9 and hb.keycode_of({"key": "NINE"}) is Keycode.NINE


def test_one_bad_binding_does_not_block_the_rest_and_is_reported(caplog):
    from loguru import logger
    msgs = []
    sid = logger.add(lambda m: msgs.append(str(m)), level="WARNING")
    try:
        lst = FakeListener(reject={"F5"})
        hot = {"toggle_speed": {"key": "F5", "modifiers": []}, "toggle_freecam": {"key": "F1", "modifiers": []},
               "toggle_combat": {"key": "NOT_A_KEY", "modifiers": []}, "x": None}
        active = run(hb.register_all(lst, hot, lambda a: (lambda: None)))
    finally:
        logger.remove(sid)
    assert list(active) == ["toggle_freecam"]
    assert any("toggle_speed" in m for m in msgs) and any("toggle_combat" in m for m in msgs)


def test_unregister_then_register_cycle_matches_focus_flip():
    lst = FakeListener()
    hot = {k: v for k, v in DEFAULT_HOTKEYS.items() if k != "kill_tool"}
    active = run(hb.register_all(lst, hot, lambda a: (lambda: None)))
    n = len(active)
    run(hb.unregister_all(lst, active))
    assert active == {} and not lst.added and len(lst.removed) == n
    active.update(run(hb.register_all(lst, hot, lambda a: (lambda: None))))
    assert len(active) == n and len(lst.added) == n


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 RegisterHotKey")
def test_real_listener_fires_callbacks_through_enable_disable_cycles():
    """Real RegisterHotKey + synthetic key presses. F13-F16 stand in for F1/F5/F6/F9 so a failed registration
    can never leak a real F-key into another program."""
    import ctypes
    from src.erebus_core import HotkeyListener
    hot = {"toggle_freecam": {"key": "F13", "modifiers": []}, "toggle_speed": {"key": "F14", "modifiers": []},
           "toggle_combat": {"key": "F15", "modifiers": []}, "toggle_questing": {"key": "F16", "modifiers": []}}
    vk = {"toggle_freecam": 0x7C, "toggle_speed": 0x7D, "toggle_combat": 0x7E, "toggle_questing": 0x7F}
    hits = []
    per_cycle = []

    def _press(code):
        ctypes.windll.user32.keybd_event(code, 0, 0, 0); ctypes.windll.user32.keybd_event(code, 0, 2, 0)

    async def _press_until_hit(aid, code, attempts=5, wait=1.0):
        # Synthetic input can be dropped by Windows (e.g. UIPI while an elevated window briefly takes the
        # foreground), so a lost press is retried; what is under test is RegisterHotKey -> callback dispatch.
        for _ in range(attempts):
            before = hits.count(aid)
            _press(code)
            end = time.monotonic() + wait
            while time.monotonic() < end:
                await asyncio.sleep(0.05)
                if hits.count(aid) > before:
                    return True
        return False

    async def main():
        lst = HotkeyListener(); lst.start()
        make = lambda aid: (lambda: _hit(aid))

        async def _hit(aid): hits.append(aid)
        active = {}
        for cycle in range(2):                                         # focus flips: off, on, off, on
            active.update(await hb.register_all(lst, hot, make))
            assert sorted(active) == sorted(vk)
            await asyncio.sleep(0.2)
            per_cycle.append({aid: await _press_until_hit(aid, code) for aid, code in vk.items()})
            await hb.unregister_all(lst, active)
            assert active == {}
        n = len(hits)
        _press(vk["toggle_freecam"]); await asyncio.sleep(0.5)          # unregistered -> no callback
        assert len(hits) == n
        await lst.stop()
    run(main())
    assert per_cycle == [dict.fromkeys(vk, True)] * 2
    assert set(hits) == set(vk)


# ---------------------------------------------------------------- UI
_KEEP = []


def _page():
    app = QApplication.instance() or QApplication([]); _KEEP[:] = [app]
    app.setStyleSheet(theme.build_qss())
    ctl = MockController()
    return ctl, HotkeysPage(ctl, widget_tags={})


def _tag(page, name):
    return next(v for k, v in page.widget_tags.items() if k.lower() == name)


def test_every_toggle_row_has_a_switch_that_triggers_and_mirrors_backend_state():
    ctl, page = _page()
    toggles = ["toggle_speed", "toggle_combat", "toggle_dialogue", "toggle_dialogue_side_quests", "toggle_sigil",
               "toggle_questing", "toggle_auto_pet", "toggle_auto_potion", "toggle_drops", "toggle_freecam"]
    assert set(toggles) <= set(page.switches)
    sw = page.switches["toggle_speed"]
    sw.click()
    assert ("trigger", "toggle_speed") in [tuple(x[:2]) for x in ctl.log] or any("toggle_speed" in str(x) for x in ctl.log)
    assert sw.is_on() is False                                       # no optimistic flip: the backend decides
    _tag(page, "speedhackstatus").setChecked(True)                   # backend / hotkey says ON
    assert sw.is_on() is True
    _tag(page, "speedhackstatus").setChecked(False)
    assert sw.is_on() is False
    assert "toggle_speed" in page.static_ids                         # contracts untouched


def test_speed_panel_opens_when_on_collapses_when_off_and_chevron_works_when_off():
    ctl, page = _page()
    page.show()
    panel = page.panels["toggle_speed"]
    assert not panel.isVisibleTo(page)
    _tag(page, "speedhackstatus").setChecked(True)
    assert panel.isVisibleTo(page) and page.speed_slider is not None
    _tag(page, "speedhackstatus").setChecked(False)
    assert not panel.isVisibleTo(page)
    chev = page.row_widgets["toggle_speed"].findChildren(type(page.reset_btn))  # QPushButtons in the row
    flip = [b for b in chev if b.toolTip() == "Show / hide controls"][0]
    flip.click()
    assert panel.isVisibleTo(page)                                   # adjustable while off
    flip.click()
    assert not panel.isVisibleTo(page)


def test_links_and_run_buttons():
    ctl, page = _page()
    seen = []
    ctl.navigate.connect(seen.append)
    for b in page.row_widgets["toggle_combat"].findChildren(type(page.reset_btn)):
        if b.text().startswith("Configure"):
            b.click()
    for b in page.row_widgets["toggle_freecam"].findChildren(type(page.reset_btn)):
        if b.text().startswith("Camera"):
            b.click()
    assert seen == ["combat", "camera"]
    page.run_buttons["quest_tp"].click()
    assert any("quest_tp" in str(x) for x in ctl.log)


def test_speed_formula_unchanged_for_whole_multipliers_and_supports_quarter_steps():
    for x in range(1, 11):
        assert speed_to_raw(x) == (int(x) - 1) * 100                 # identical to the pre-slider formula
    assert [speed_to_raw(v) for v in (1.25, 1.5, 2.75)] == [25, 50, 175]
