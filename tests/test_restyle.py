"""Carbon restyle: DWM title bar, neutral palette + accent presets, sidebar grouping, RE Studio flat layout."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import re

import pytest
from PyQt6.QtWidgets import QApplication, QSplitter

from src.ui import theme
from src.ui.controller import MockController
from src.ui.pages.settings import SettingsPage
from src.ui.sidebar import NAV_GROUPS
from src.ui.window import MainWindow, apply_dark_titlebar, colorref

_KEEP = []


def _app():
    app = QApplication.instance() or QApplication([])
    _KEEP[:] = [app]
    theme.set_accent("steel")
    app.setStyle("Fusion")
    app.setStyleSheet(theme.build_qss())
    return app


def test_colorref_matches_spec():
    assert colorref("#0D0F12") == 0x00120F0D
    assert colorref("#222630") == 0x00302622


def test_dwm_helper_is_safe_everywhere():
    _app()
    w = MainWindow(MockController())
    assert apply_dark_titlebar(w) in (True, False)          # never raises (offscreen / old Windows)
    assert apply_dark_titlebar(object()) is False           # no winId -> silent fallback


def test_dwm_attributes_and_values(monkeypatch):
    import sys, types
    if sys.platform != "win32":
        pytest.skip("Windows only")
    import ctypes
    calls = []

    class _Dwm:
        def DwmSetWindowAttribute(self, hwnd, attr, ref, size):
            calls.append((attr, ctypes.cast(ref, ctypes.POINTER(ctypes.c_int)).contents.value))
            return 0
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(dwmapi=_Dwm()), raising=False)

    class _W:
        def winId(self): return 1234
    assert apply_dark_titlebar(_W()) is True
    assert calls == [(20, 1), (35, 0x00120F0D), (34, 0x00302622)]


def test_dwm_falls_back_to_attribute_19(monkeypatch):
    import sys, types, ctypes
    if sys.platform != "win32":
        pytest.skip("Windows only")
    calls = []

    class _Dwm:
        def DwmSetWindowAttribute(self, hwnd, attr, ref, size):
            calls.append(attr)
            return 1 if attr == 20 else 0
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(dwmapi=_Dwm()), raising=False)

    class _W:
        def winId(self): return 1
    assert apply_dark_titlebar(_W()) is True and calls[:2] == [20, 19]


def test_main_window_uses_native_frame_with_sidebar_pin():
    from PyQt6.QtCore import Qt
    _app()
    ctl = MockController()
    w = MainWindow(ctl)
    assert not (w.windowFlags() & Qt.WindowType.FramelessWindowHint)
    assert w.titlebar.isHidden()
    w.sidebar.pin_btn.click()
    assert ("on_top", True) in [(e[0], e[1]) for e in ctl.log if e[0] == "set_setting"] or ctl.setting("on_top") is True
    assert "on" in w.sidebar.pin_btn.toolTip()


def test_palette_surfaces_and_radii():
    assert (theme.SIDEBAR_BG, theme.BG, theme.CARD, theme.INPUT_BG, theme.DIVIDER) == ("#0D0F12", "#121419", "#181B22", "#101217", "#222630")
    assert (theme.INPUT_BORDER, theme.TEXT_MUTED) == ("#262A34", "#9CA3AF")
    qss = theme.build_qss().lower()
    assert "#6c5ce7" not in qss and "#12151f" not in qss and "#0d0f16" not in qss
    assert theme.RADIUS == 6 and theme.RADIUS_SM == 4
    assert not re.search(r"border-radius:\s*(1[1-9]|[2-9]\d)px", qss)       # no puffy pills (badge pill = 10px max)


def test_accent_presets_and_default():
    assert list(theme.ACCENT_PRESETS) == ["steel", "crimson", "emerald", "graphite"]
    theme.set_accent("steel")
    assert (theme.PRIMARY, theme.PRIMARY_HOVER, theme.PRIMARY_PRESSED, theme.PRIMARY_FG) == ("#2563EB", "#3B82F6", "#1D4ED8", "#FFFFFF")
    theme.set_accent("crimson")
    assert (theme.PRIMARY, theme.PRIMARY_HOVER, theme.PRIMARY_FG) == ("#DC2626", "#EF4444", "#FFFFFF")
    theme.set_accent("graphite")
    assert (theme.PRIMARY, theme.PRIMARY_BORDER, theme.PRIMARY_FG) == ("#272A33", "#4A5060", "#F3F4F6")
    theme.set_accent("emerald")
    assert theme.ACCENT_NAME == "emerald" and theme.PRIMARY_FG == "#FFFFFF"
    assert theme.set_accent("nope") == "steel" and theme.ACCENT_NAME == "steel"
    assert theme.set_accent("obsidian") == "steel" and theme.set_accent("violet") == "steel"     # stored by older builds


@pytest.mark.parametrize("name", list(theme.ACCENT_PRESETS))
def test_primary_button_contrast_at_least_4_5(name):
    a = theme.ACCENT_PRESETS[name]
    # resting and pressed states; hover is a lighter transient state and only needs to stay legible (>= 3:1)
    for bg in (a["primary"], a["primary_pressed"]):
        assert theme.contrast_ratio(bg, a["primary_fg"]) >= 4.5, (name, bg)
    assert theme.contrast_ratio(a["primary_hover"], a["primary_fg"]) >= 3.0


def test_primary_button_qss_is_explicit_and_never_light_on_light():
    theme.set_accent("steel")
    qss = theme.build_qss()
    m = re.search(r'QPushButton#BtnPrimary, QPushButton\[primary="true"\] \{ background: (#\w+)', qss)
    assert m.group(1) == "#2563EB"
    for state in ("hover", "pressed", "focus"):               # the label colour is restated in every state
        assert re.search(rf'QPushButton#BtnPrimary:{state}, QPushButton\[primary="true"\]:{state} \{{[^}}]*color: #FFFFFF', qss)
    assert "#E6E9EF" not in qss


def test_checkbox_and_combo_use_svg_assets():
    qss = theme.build_qss()
    for name in ("check.svg", "chevron_down.svg", "chevron_up.svg"):
        assert (theme.UI_ASSETS / name).is_file()
    assert "QCheckBox::indicator:checked" in qss and "check.svg" in qss
    assert "QComboBox::down-arrow" in qss and "chevron_down.svg" in qss


def test_button_helper_sets_primary_property():
    from src.ui.widgets.common import button
    _app()
    assert button("x", None, primary=True).property("primary") == "true"
    assert button("x").property("primary") == "false"


def test_settings_token_row_is_compact_and_page_is_a_column():
    _app()
    p = SettingsPage(MockController())
    assert p.token_edit.maximumWidth() <= 380 and p.token_clear_btn.text() == "Clear"
    from PyQt6.QtWidgets import QHBoxLayout
    for lay_ in p.findChildren(QHBoxLayout):
        if lay_.indexOf(p.token_edit) >= 0:
            kinds = [("spacer" if lay_.itemAt(i).spacerItem() else "widget") for i in range(lay_.count())]
            assert kinds == ["widget", "widget", "widget", "spacer"] and lay_.spacing() == 8
            break
    else:
        raise AssertionError("token row not found")
    col = p.token_edit.parentWidget()
    while col is not None and col.maximumWidth() != 740:
        col = col.parentWidget()
    assert col is not None


def test_launcher_header_actions_and_empty_state():
    from src.ui.pages.launcher import LauncherPage
    _app()
    ctl = MockController()
    p = LauncherPage(ctl)
    assert p.hooked_badge.text() == "1 hooked"
    ctl._raw.clear(); ctl.clients_changed.emit([])
    assert p.hooked_badge.text() == "0 hooked" and not p.empty.isHidden() and p.area.isHidden()
    assert p.empty.minimumHeight() == 120
    ctl._raw.append(dict(hwnd=7, pid=1, index=1, character="", hook_state="unhooked", hook_error=""))
    p.refresh()
    assert p.hook_all_btn.isEnabled() and not p.unhook_all_btn.isEnabled()
    p.hook_all_btn.click()
    assert ctl._raw[0]["hook_state"] != "unhooked"


def test_re_studio_toolbar_wraps_instead_of_clipping():
    from src.ui.widgets.common import FlowLayout
    _app()
    w = MainWindow(MockController()); w.resize(1024, 700); w.show()
    from PyQt6.QtWidgets import QFrame
    tb = [f for f in w._pages["restudio"].findChildren(QFrame, "Toolbar")][0]
    assert isinstance(tb.layout(), FlowLayout)
    for btn in (w._pages["restudio"].snap_btn, w._pages["restudio"].watch_btn, w._pages["restudio"].copy_py):
        assert btn.width() >= btn.sizeHint().width()


def test_restyle_replaces_only_shell_segment():
    theme.set_accent("steel")
    base = "LEGACY{}" + theme.build_qss() + "TAIL{}"
    theme.set_accent("crimson")
    out = theme.restyle(base)
    assert out.startswith("LEGACY{}") and out.endswith("TAIL{}") and out.count(theme.QSS_BEGIN) == 1
    assert "#DC2626" in out and "#2563EB" not in out
    theme.set_accent("steel")


def test_fonts_stack_and_sizes():
    q = theme.build_qss()
    assert '"Segoe UI Variable Text"' in q.split("}")[0] or "Segoe UI Variable Text" in q
    assert "Cascadia Mono" in q and "JetBrains Mono" in q and "Consolas" in q
    assert "QLabel#PageTitle { font-size: 18px; font-weight: 600; }" in q
    assert "font-size: 13px" in q and "height: 30px" in q


def test_settings_accent_switch_live_and_persisted():
    app = _app()
    ctl = MockController()
    p = SettingsPage(ctl)
    assert p.accent_combo.currentText() == "Steel"
    seen = []
    ctl.accent_changed.connect(seen.append)
    p.accent_combo.setCurrentText("Crimson")
    changed = p.save()
    assert changed.get("ui_accent") == "crimson" and ("apply_settings", {"ui_accent": "crimson"}) in [
        (e[0], {k: v for k, v in e[1].items() if k == "ui_accent"}) for e in ctl.log if e[0] == "apply_settings"]
    assert seen == ["crimson"] and theme.ACCENT == "#EF4444" and "#DC2626" in app.styleSheet()
    theme.set_accent("steel"); app.setStyleSheet(theme.build_qss())


def test_sidebar_groups_pinned_settings_and_compact_status():
    _app()
    titles = [t for t, _ in NAV_GROUPS]
    assert titles == ["CORE", "AUTOMATION", "DEVELOPER", ""]
    keys = {t: [k for k, _l, _i in items] for t, items in NAV_GROUPS}
    assert keys["CORE"] == ["launcher", "scripts", "workspace", "hotkeys", "teleports", "radar", "quests"]
    assert keys["AUTOMATION"] == ["combat", "bot", "stats", "deck", "flythrough", "camera"]
    assert keys["DEVELOPER"] == ["restudio", "devutils", "console"] and keys[""] == ["settings"]
    ctl = MockController()
    w = MainWindow(ctl)
    sb = w.sidebar
    assert sb.width() == theme.SIDEBAR_W == 200
    assert sb.version.text().startswith("v") and sb.version.objectName() == "VersionTag"
    assert sb.count.text() == "1 hooked"
    ctl._raw.clear(); ctl.clients_changed.emit([])
    assert sb.count.text() == "No clients"
    from PyQt6.QtWidgets import QFrame
    foot = sb.findChild(QFrame, "SidebarStatus")
    assert foot is not None and sb._buttons["settings"].parentWidget() is foot       # Settings lives in the footer
    sb.select("restudio"); assert sb._buttons["restudio"].isChecked()


def test_re_studio_flat_layout_underline_tabs_and_english():
    _app()
    w = MainWindow(MockController())
    p = w._pages["restudio"]
    assert p.tabs.objectName() == "TabStrip" and all(b.objectName() == "TabBtn" for b in p.tabs._buttons.values())
    assert isinstance(p.splitter, QSplitter) and p.splitter.count() == 3 and p.splitter.handleWidth() == 1
    assert p.root.contentsMargins().left() == 0
    assert p.ent_table.verticalHeader().defaultSectionSize() == 24
    texts = [p.health_btn.text(), p.health_copy.text(), p.gh_export.text(), p.target_lbl.text(), p.read_btn.text()]
    assert texts[:3] == ["Verify offsets & AOB", "Copy diagnostic report", "Export Ghidra script (.py)"]
    assert texts[3] == "Select an entity or enter an address."
    blob = " ".join(texts + [p.snap_btn.text(), p.watch_btn.text(), p.ui_refresh.text(), p.ui_copy.text()])
    assert not re.search(r"Verifica|Copia|Esporta|Seleziona|Nessun", blob)
    assert p.findChildren(type(p.status)) and p.title_label.text() == "RE Studio"


def test_re_studio_diff_colours_low_opacity():
    from src.ui.pages.re_studio import AMBER, CYAN
    assert CYAN.name().lower() == theme.DIFF_CYAN.lower() == "#38bdf8" and CYAN.alpha() < 80
    assert AMBER.name().lower() == theme.DIFF_AMBER.lower() == "#f59e0b" and AMBER.alpha() < 80


def test_no_italian_in_main_shell_labels():
    from src.ui import update_dialog
    import inspect
    src = inspect.getsource(update_dialog) + inspect.getsource(SettingsPage)
    assert not re.search(r"Scarica|Aggiornament|Controlla|Rimuovi|Salva\b|Nessun|Errore", src)


def test_dev_utils_actions_follow_their_inputs_in_one_column():
    from src.ui.pages.dev_utils import ACTION_W, DevUtilsPage
    _app()
    p = DevUtilsPage(MockController())
    for key, btn in (("ZoneInput", p.zone_btn), ("WorldInput", p.world_btn), ("scale", p.scale_btn)):
        field = p.inputs[key]
        from PyQt6.QtWidgets import QHBoxLayout
        host = next(l for l in p.findChildren(QHBoxLayout) if l.indexOf(field) >= 0)
        assert host.indexOf(btn) > host.indexOf(field), key          # [input] -> [action]
        assert btn.width() == ACTION_W or btn.maximumWidth() == ACTION_W
