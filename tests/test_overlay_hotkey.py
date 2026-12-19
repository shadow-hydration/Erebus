"""Remappable show/hide window key: default + persistence, clean live re-registration, validation, i18n parity."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import json
from pathlib import Path

import pytest
from PyQt6.QtWidgets import QApplication

from src import i18n
from src import overlay_hotkey as ov
from src.gui import shell
from src.settings_manager import DEFAULT_HOTKEYS, DEFAULT_SETTINGS, SettingsManager
from src.ui import theme
from src.ui.controller import MockController
from src.ui.pages.hotkeys import HotkeysPage
from src.ui.pages.settings import SettingsPage
from src.ui.sidebar import NAV_GROUPS

_KEEP = []
LOCALES = Path(__file__).resolve().parent.parent / "locales"


def _app():
    app = QApplication.instance() or QApplication([])
    _KEEP[:] = [app]
    app.setStyleSheet(theme.build_qss())
    return app


class FakeUser32:
    def __init__(self, taken=()):
        self.active, self.taken, self.log = {}, set(taken), []

    def RegisterHotKey(self, _hwnd, hid, mods, vk):
        self.log.append(("reg", hid, vk))
        if vk in self.taken or any(v == (mods, vk) for v in self.active.values()):
            return 0
        self.active[hid] = (mods, vk)
        return 1

    def UnregisterHotKey(self, _hwnd, hid):
        self.log.append(("unreg", hid))
        return 1 if self.active.pop(hid, None) is not None else 0


@pytest.fixture
def native(monkeypatch):
    fake = FakeUser32()
    monkeypatch.setattr(shell, "_user32", lambda: fake)
    monkeypatch.setattr(shell.sys, "platform", "win32")
    n = shell.GlobalHotkeys()
    n.fake = fake
    return n


# ---- default + persistence ----
def test_default_is_insert_and_persists_in_config(tmp_path):
    assert DEFAULT_SETTINGS["overlay_hotkey"].lower() == "insert" == ov.DEFAULT.lower()
    path = tmp_path / "settings.json"
    s = SettingsManager(path)
    assert s.get_setting("overlay_hotkey").lower() == "insert"
    s.set_setting("overlay_hotkey", "Ctrl+Shift+F5")
    assert SettingsManager(path).get_setting("overlay_hotkey") == "Ctrl+Shift+F5"


def test_controller_sets_persists_and_resets():
    ctl = MockController()
    assert ctl.overlay_hotkey() == "Insert"
    seen = []
    ctl.settings_changed.connect(seen.append)
    assert ctl.set_overlay_hotkey("f5")[0] is False              # F5 = toggle_speed
    assert ctl.set_overlay_hotkey("pause") == (True, "", "Pause")
    assert ctl.setting("overlay_hotkey") == "Pause" and {"overlay_hotkey": "Pause"} in seen
    assert ctl.reset_overlay_hotkey() == "Insert" and ctl.overlay_hotkey() == "Insert"


# ---- live re-registration ----
def test_reregister_releases_old_and_never_duplicates(native):
    calls = []
    cb = lambda: calls.append(1)
    assert ov.apply(native, "Insert", cb) and native.spec_of(ov.SLOT) == "Insert"
    for spec in ("F12", "Ctrl+Shift+K", "Ctrl+Shift+K", "Insert"):          # incl. same key twice
        assert ov.apply(native, spec, cb)
    assert len(native.fake.active) == 1 and len(native._cbs) == 1 and len(native._slots) == 1
    assert next(iter(native.fake.active.values())) == (shell.MOD_NOREPEAT, 0x2D)


def test_failed_new_key_keeps_previous_one_active(native):
    ov.apply(native, "Insert", lambda: None)
    native.fake.taken.add(0x7B)                                              # F12 owned by another app
    assert ov.apply(native, "F12", lambda: None) is False
    assert native.spec_of(ov.SLOT) == "Insert" and len(native.fake.active) == 1 and len(native._cbs) == 1


def test_apply_tolerates_invalid_spec_and_other_hotkeys_survive(native):
    native.register("Ctrl+Alt+1", lambda: None)
    ov.apply(native, "Insert", lambda: None)
    assert ov.apply(native, "Ctrl+Banana", lambda: None) is False
    assert ov.apply(native, "", lambda: None) is True                         # empty -> default Insert
    assert len(native.fake.active) == 2
    native.unregister(ov.SLOT); native.unregister(ov.SLOT)                    # idempotent
    assert len(native.fake.active) == 1


# ---- validation ----
@pytest.mark.parametrize("spec,canon", [("insert", "Insert"), ("f1", "F1"), ("HOME", "Home"), ("ctrl+shift+k", "Ctrl+Shift+K"),
                                        ("Shift+Ctrl+9", "Ctrl+Shift+9"), ("pageup", "PageUp"), ("Alt+Space", "Alt+Space")])
def test_normalize_ok(spec, canon):
    assert ov.normalize(spec) == canon and shell.parse_hotkey(canon)


@pytest.mark.parametrize("spec,code", [("", "empty"), ("  + ", "empty"), ("Ctrl+", "invalid"), ("Ctrl+Banana", "invalid"),
                                       ("A+B", "invalid"), ("k", "needs_modifier"), ("5", "needs_modifier"), ("Space", "needs_modifier")])
def test_normalize_rejects(spec, code):
    with pytest.raises(ov.HotkeyError) as e:
        ov.normalize(spec)
    assert e.value.code == code


def test_conflicts_with_actions_and_reserved():
    hk = {**DEFAULT_HOTKEYS, "custom": {"key": "INSERT", "modifiers": []}}
    assert ov.find_conflict("F5", hk) == "toggle_speed"
    assert ov.find_conflict("Shift+F4", hk) == "toggle_dialogue_side_quests"
    assert ov.find_conflict("Ctrl+Alt+1", hk) == "Questing"
    assert ov.find_conflict("Insert", hk) == "custom"
    assert ov.find_conflict("Ctrl+9", {"toggle_combat": DEFAULT_HOTKEYS["toggle_combat"]}) == "toggle_combat"   # v1.2.5 fix: was 9
    assert ov.find_conflict("9", {"toggle_combat": {"key": "NINE", "modifiers": []}}) == "toggle_combat"
    assert ov.find_conflict("F10", DEFAULT_HOTKEYS) is None
    with pytest.raises(ov.HotkeyError) as e:
        ov.validate("f5", DEFAULT_HOTKEYS)
    assert (e.value.code, e.value.detail) == ("conflict", "toggle_speed")
    assert ov.validate("f10", DEFAULT_HOTKEYS) == "F10"


def test_controller_refuses_collisions_both_ways():
    ctl = MockController()
    ok, code, _ = ctl.set_overlay_hotkey("F5")
    assert (ok, code) == (False, "conflict") and ctl.overlay_hotkey() == "Insert"
    assert ctl.set_overlay_hotkey("")[1] == "empty" and ctl.set_overlay_hotkey("zz")[1] == "invalid"
    ctl.set_overlay_hotkey("F10")
    ctl.rebind("toggle_speed", "F10", [])                                    # would steal the window key
    assert ctl._binds["toggle_speed"][0] == "F5" and ("rebind_refused", "toggle_speed", "F10") in ctl.log


def test_from_capture_roundtrip():
    assert ov.from_capture("PRIOR", ["CTRL", "SHIFT"]) == "Ctrl+Shift+PageUp"
    assert ov.normalize(ov.from_capture("NINE", ["ALT"])) == "Alt+9"
    assert ov.normalize(ov.from_capture("F12", [])) == "F12"
    with pytest.raises(ov.HotkeyError):
        ov.from_capture("", [])


# ---- Settings UI ----
def test_settings_ui_remaps_resets_and_shows_errors():
    _app(); ctl = MockController(); ctl.real_i18n = True; i18n.set_language("en")
    st = SettingsPage(ctl)
    assert st.overlay_key_btn.text() == "Insert"
    assert st.set_overlay_key("Ctrl+Shift+F5") and st.overlay_key_btn.text() == "Ctrl+Shift+F5"
    assert "Ctrl+Shift+F5" in st.overlay_status.text()
    assert not st.set_overlay_key("F5") and "toggle" in st.overlay_status.text().lower()
    assert st.overlay_key_btn.text() == "Ctrl+Shift+F5"                      # unchanged on error
    assert not st.set_overlay_key("") and st.overlay_key_btn.text() == "Ctrl+Shift+F5"
    st.reset_overlay_key()
    assert st.overlay_key_btn.text() == "Insert" and ctl.setting("overlay_hotkey") == "Insert"


def test_controls_page_reminds_current_window_key():
    _app(); ctl = MockController(); ctl.real_i18n = True; i18n.set_language("en")
    p = HotkeysPage(ctl, widget_tags={})
    assert "Insert" in p.title_label.toolTip()
    ctl.set_overlay_hotkey("Home")
    assert "Home" in p.title_label.toolTip()


# ---- i18n / first tab label ----
def _load(code):
    return json.loads((LOCALES / f"{code}.json").read_text(encoding="utf-8"))


def test_i18n_key_parity_and_new_keys_present():
    en, it = _load("en"), _load("it")
    assert set(en) == set(it)
    assert all(k in en for k in ("settings.overlay_key", "settings.overlay_key_reset", "controls.overlay_hint",
                                 "settings.overlay_err_conflict", "settings.overlay_err_empty"))
    import re
    for k in en:
        assert set(re.findall(r"\{(\w+)\}", en[k])) == set(re.findall(r"\{(\w+)\}", it[k])), k


def test_first_tab_label_is_hotkeys_in_both_languages():
    en, it = _load("en"), _load("it")
    assert en["nav.hotkeys"] == it["nav.hotkeys"] == "Hotkeys"
    assert en["page.controls.title"] == it["page.controls.title"] == "Hotkeys"
    assert {k: label for _t, its in NAV_GROUPS for k, label, _i in its}["hotkeys"] == "Hotkeys"
