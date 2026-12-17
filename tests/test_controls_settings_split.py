"""Phase 1: Controls (quick operational) vs Settings (persistent) split, no duplicated controls."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QCheckBox, QLabel

from src.settings_manager import DEFAULT_SETTINGS
from src.ui import theme
from src.ui.controller import MockController
from src.ui.pages.hotkeys import HotkeysPage
from src.ui.pages.settings import SettingsPage
from src.ui.sidebar import NAV_GROUPS
from src.ui.widgets.speed_slider import SpeedSlider

_KEEP = []


def _app():
    app = QApplication.instance() or QApplication([])
    _KEEP[:] = [app]
    app.setStyleSheet(theme.build_qss())
    return app


def _texts(page):
    return [w.text() for w in page.findChildren(QLabel)] + [c.text() for c in page.findChildren(QCheckBox)]


def test_first_tab_is_labelled_hotkeys_and_keeps_internal_key():
    items = {k: label for _t, its in NAV_GROUPS for k, label, _i in its}
    assert items["hotkeys"] == "Hotkeys"
    _app(); p = HotkeysPage(MockController(), widget_tags={})
    assert p.title_label.text() == "Hotkeys"


def test_speed_multiplier_only_in_controls():
    _app(); ctl = MockController()
    hk, st = HotkeysPage(ctl, widget_tags={}), SettingsPage(ctl)
    assert isinstance(hk.speed_slider, SpeedSlider)
    assert "speed_multiplier" not in st.w
    assert not any("Speed Multiplier" in t for t in _texts(st))


def test_settings_keybinds_section_groups_hotkey_prefs_without_duplicates():
    _app(); st = SettingsPage(MockController())
    texts = _texts(st)
    assert texts.count("KEYBINDS") + texts.count("Keybinds") == 1
    assert st.w["hotkeys_enabled"].text() == "Enable Hotkeys" and st.w["show_keybinds"].text() == "Show Keybinds"
    for t in ("Enable Hotkeys", "Show Keybinds"):
        assert texts.count(t) == 1
    assert DEFAULT_SETTINGS["hotkeys_enabled"] is True and DEFAULT_SETTINGS["show_keybinds"] is True
    labels = [c.text() for c in st.findChildren(QCheckBox)]
    assert len(labels) == len(set(labels))                 # no two switches share a label


def test_show_keybinds_hides_badges_live():
    _app(); ctl = MockController(); p = HotkeysPage(ctl, widget_tags={})
    assert all(not l.isHidden() for l in p.key_labels.values())
    ctl.set_setting("show_keybinds", False)
    assert all(l.isHidden() for l in p.key_labels.values())
    ctl.set_setting("show_keybinds", True)
    assert all(not l.isHidden() for l in p.key_labels.values())


def test_questing_toggle_vs_settings_card_are_distinct_and_named_so():
    from src.lang import load_lang
    tl = load_lang("en")
    assert tl("settings_questing") != tl("questing")       # card = options, toggle = run
    _app()
    assert "Check for updates on startup" in _texts(SettingsPage(MockController()))
