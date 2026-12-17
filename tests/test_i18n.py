"""Phase 2: i18n tables (en default + it), fallback, persistence, live language switch, packaging."""
import json
import os
import re
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication, QLabel

from src import i18n
from src.settings_manager import SettingsManager
from src.ui import theme
from src.ui.controller import MockController
from src.ui.pages.hotkeys import HotkeysPage
from src.ui.pages.settings import SettingsPage
from src.ui.sidebar import NAV_GROUPS
from src.ui.window import MainWindow

ROOT = Path(__file__).resolve().parent.parent
LOC = ROOT / "locales"
_KEEP = []


def _app():
    app = QApplication.instance() or QApplication([])
    _KEEP[:] = [app]
    app.setStyleSheet(theme.build_qss())
    return app


def _table(code):
    return json.loads((LOC / f"{code}.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _reset_language():
    i18n.set_language("en")
    yield
    i18n.set_language("en")


def test_en_it_key_parity_no_empty_and_same_placeholders():
    en, it = _table("en"), _table("it")
    assert set(en) == set(it), (sorted(set(en) - set(it))[:10], sorted(set(it) - set(en))[:10])
    for code, tab in (("en", en), ("it", it)):
        empty = [k for k, v in tab.items() if not str(v).strip()]
        assert not empty, (code, empty)
    ph = re.compile(r"\{[^}]*\}")
    bad = [k for k in en if sorted(ph.findall(en[k])) != sorted(ph.findall(it[k]))]
    assert not bad, bad


def test_italian_is_really_translated():
    en, it = _table("en"), _table("it")
    same = [k for k in en if en[k] == it[k] and len(en[k]) > 24]          # long untranslated sentences
    assert not same, same[:10]
    assert it["nav.settings"] == "Impostazioni" and en["nav.settings"] == "Settings"


def test_every_key_used_in_code_exists_in_both_tables():
    en = _table("en")
    used = set()
    for p in (ROOT / "src").rglob("*.py"):
        used |= set(re.findall(r'(?<![\w.])t\("([a-z0-9_.]+)"', p.read_text(encoding="utf-8")))
    dynamic = {f"nav.{k}" for _t, its in NAV_GROUPS for k, _l, _i in its} | {f"nav.group.{t.lower()}" for t, _ in NAV_GROUPS if t}
    dynamic |= {f"hook.{s}" for s in theme.HOOK_TEXT}
    used = {k for k in used if not k.endswith(".")} | dynamic
    assert not [k for k in used if k not in en], sorted(k for k in used if k not in en)


def test_unknown_language_and_key_fall_back_safely():
    assert i18n.set_language("xx") == "en" and i18n.get_language() == "en"
    assert i18n.set_language(None) == "en" and i18n.set_language("IT_it") == "it"
    assert i18n.t("nav.settings") == "Impostazioni"
    assert i18n.t("definitely.missing.key") == "definitely.missing.key"            # never raises
    assert i18n.t("sidebar.hooked", n=3) == "3 agganciati"
    assert i18n.t("sidebar.hooked") == "{n} agganciati"                           # missing kwarg: text kept, no crash
    i18n.set_language("en")
    assert i18n.t("sidebar.hooked", n=3) == "3 hooked"
    assert i18n.tl("settings") == "Settings" and i18n.tl("no_such_legacy_key") == "no_such_legacy_key"


def test_language_persists_in_config(tmp_path, monkeypatch):
    monkeypatch.setenv("EREBUS_HOME", str(tmp_path))
    s = SettingsManager(tmp_path / "settings.json")
    assert s.get_setting("locale") == "en"
    s.set_setting("locale", "it")
    assert SettingsManager(tmp_path / "settings.json").get_setting("locale") == "it"


def test_settings_language_selector_applies_live_and_keeps_toggle_state():
    _app()
    ctl = MockController(); ctl.real_i18n = True
    hk, st = HotkeysPage(ctl, widget_tags={}), SettingsPage(ctl)
    assert [st.locale_combo.itemText(i) for i in range(st.locale_combo.count())] == ["English", "Italiano"]
    assert st.locale_combo.currentData() == "en"
    hk.switches["toggle_speed"].set_on(True)
    assert hk.title_label.text() == "Hotkeys"
    st.locale_combo.setCurrentIndex(st.locale_combo.findData("it"))
    changed = st.save()
    assert changed["locale"] == "it" and i18n.get_language() == "it"
    assert ("apply_settings", {"locale": "it"}) in ctl.log
    assert hk.title_label.text() == "Hotkeys" and st.title_label.text() == "Impostazioni"
    assert hk.switches["toggle_speed"].is_on()                       # no state lost
    st.locale_combo.setCurrentIndex(st.locale_combo.findData("en")); st.save()
    assert hk.title_label.text() == "Hotkeys" and hk.switches["toggle_speed"].is_on()


@pytest.mark.parametrize("code", ["en", "it"])
def test_main_window_renders_in_each_language(code):
    _app()
    i18n.set_language(code)
    ctl = MockController(); ctl.real_i18n = True
    w = MainWindow(ctl)
    w.show()
    labels = {b.key: b.text() for b in w.sidebar._buttons.values()}
    assert labels["settings"] == ("Settings" if code == "en" else "Impostazioni")
    assert labels["hotkeys"] == "Hotkeys"
    for key, page in w._pages.items():                              # every page renders; no raw i18n key leaks
        w.show_page(key)
        leaked = [l.text() for l in page.findChildren(QLabel) if re.fullmatch(r"(ui|nav|page|re|scripts|settings|workspace|launcher|controls|sidebar|update|hook|card|console|devutils)\.[a-z0-9_.]+", l.text() or "")]
        assert not leaked, (key, leaked)
    i18n.set_language("it" if code == "en" else "en")                # live switch of the whole window
    other = {b.key: b.text() for b in w.sidebar._buttons.values()}
    assert other["settings"] != labels["settings"]
    w.close()


def test_packaging_ships_locales():
    spec = (ROOT / "erebus.spec").read_text(encoding="utf-8")
    assert "('locales', 'locales')" in spec
    bat = (ROOT / "build_exe.bat").read_text(encoding="utf-8", errors="replace")
    assert "locales" + chr(92) + "en.json" in bat and "locales" + chr(92) + "it.json" in bat
    assert i18n.locales_dir() == LOC and (LOC / "en.json").is_file() and (LOC / "it.json").is_file()
