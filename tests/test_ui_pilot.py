import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.ui import theme
from src.ui.controller import MockController
from src.ui.window import MainWindow


def test_pilot_builds_and_title_mode_updates_cards():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.build_qss())
    ctl = MockController()
    w = MainWindow(ctl)
    w.show()
    page = w._pages["launcher"]
    assert len(page._cards) == 2
    assert w.sidebar.count.text() == "1 hooked" and "failed" in w.sidebar.hook.text()
    ctl.set_setting("client_title_mode", "character")
    titles = sorted(c.title.text() for c in page._cards.values())
    assert titles == ["Erebus-1 \u2014 Wizard", "Erebus-2"]
    ctl.set_setting("show_character_name_in_title", False)
    assert "Wizard" in [c.title.text() for c in page._cards.values()]
    ctl.set_setting("client_title_mode", "original")
    assert all(c.title.text() == "Wizard101(IT)" for c in page._cards.values())
    w.close()


def test_always_on_top_toggle_sets_flag_and_setting():
    from PyQt6.QtCore import Qt
    app = QApplication.instance() or QApplication([])
    ctl = MockController()
    w = MainWindow(ctl)
    assert not (w.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
    w.titlebar.pin_btn.click()
    assert w.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    assert ctl.setting("on_top") is True and w.titlebar._pinned
    w.titlebar.pin_btn.click()
    assert not (w.windowFlags() & Qt.WindowType.WindowStaysOnTopHint) and ctl.setting("on_top") is False
    w.close()
