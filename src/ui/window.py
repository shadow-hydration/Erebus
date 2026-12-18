"""Frameless chrome: custom titlebar (always-on-top, minimize, close) + pilot MainWindow."""
from __future__ import annotations

import sys

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton, QSizeGrip, QStackedWidget,
                             QVBoxLayout, QWidget)

from src.ui import theme
from src.ui.controller import Controller
from src.ui.icons import icon
from src.ui.pages.base import PlaceholderPage
from src.ui.pages.bot import BotPage
from src.ui.pages.camera import CameraPage
from src.ui.pages.combat import CombatPage
from src.ui.pages.console import ConsolePage
from src.ui.pages.dev_utils import DevUtilsPage
from src.ui.pages.flythrough import FlythroughPage
from src.ui.pages.hotkeys import HotkeysPage
from src.ui.pages.launcher import LauncherPage
from src.ui.pages.re_studio import REStudioPage
from src.ui.pages.scripts import ScriptsPage
from src.ui.pages.settings import SettingsPage
from src.ui.pages.stats import StatsPage
from src.ui.pages.teleports import TeleportsPage
from src.ui.pages.radar import RadarPage
from src.ui.pages.quests import QuestsPage
from src.ui.pages.deck import DeckPage
from src.ui.pages.workspace import WorkspacePage
from src.ui.sidebar import NAV_GROUPS, Sidebar
from src.version import APP_VERSION
from src.i18n import t


DWMWA_USE_IMMERSIVE_DARK_MODE, DWMWA_USE_IMMERSIVE_DARK_MODE_OLD = 20, 19
DWMWA_BORDER_COLOR, DWMWA_CAPTION_COLOR = 34, 35


def colorref(hex_rgb: str) -> int:
    """'#RRGGBB' -> Windows COLORREF 0x00BBGGRR."""
    h = hex_rgb.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return (b << 16) | (g << 8) | r


def apply_dark_titlebar(widget, caption: str = theme.SIDEBAR_BG, border: str = theme.CARD_BORDER) -> bool:
    """Dark native title bar via DWM (Windows 10 1809+/11). Silent no-op elsewhere or when the call fails
    (older Windows, offscreen/headless Qt). Returns True if the immersive-dark attribute was accepted."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        hwnd = wintypes.HWND(int(widget.winId()))
        dwm = ctypes.windll.dwmapi

        def put(attr: int, value: int) -> int:
            v = ctypes.c_int(value)
            return dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))

        ok = put(DWMWA_USE_IMMERSIVE_DARK_MODE, 1) == 0 or put(DWMWA_USE_IMMERSIVE_DARK_MODE_OLD, 1) == 0
        put(DWMWA_CAPTION_COLOR, colorref(caption))      # Windows 11 22000+: ignored (error code) on older builds
        put(DWMWA_BORDER_COLOR, colorref(border))
        return ok
    except Exception:
        return False


class Titlebar(QFrame):
    pin_clicked = pyqtSignal()
    minimize_clicked = pyqtSignal()
    close_clicked = pyqtSignal()

    def __init__(self, win: QWidget, title: str = ""):
        super().__init__()
        self._win = win
        self._pinned = False
        self.setObjectName("Titlebar")
        self.setFixedHeight(theme.TITLEBAR_H)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 0, 0, 0)
        lay.setSpacing(0)
        self.text = QLabel(title); self.text.setObjectName("TitlebarText")
        lay.addWidget(self.text); lay.addStretch(1)

        self.pin_btn = self._btn("pin", "WinBtn", self.pin_clicked, t("window.on_top"))
        self.min_btn = self._btn("minus", "WinBtn", self.minimize_clicked, t("window.minimize"))
        self.close_btn = self._btn("close", "WinClose", self.close_clicked, t("window.close"))
        self.set_pinned(False)

    def _btn(self, name, oid, signal, tip) -> QPushButton:
        b = QPushButton()
        b.setObjectName(oid)
        b.setToolTip(tip)
        b.setIcon(icon(name, theme.TEXT_MUTED, 16)); b.setIconSize(QSize(16, 16))
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.clicked.connect(signal)
        self.layout().addWidget(b)
        return b

    def set_pinned(self, on: bool):
        self._pinned = on
        self.pin_btn.setIcon(icon("pin", theme.ACCENT if on else theme.TEXT_MUTED, 16))
        self.pin_btn.setToolTip(t("window.on_top_on") if on else t("window.on_top_off"))

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self._win.windowHandle():
            self._win.windowHandle().startSystemMove()   # native, smooth drag


class MainWindow(QWidget):
    """Standalone pilot window (mock or any Controller)."""

    def __init__(self, ctl: Controller):
        super().__init__()
        self.ctl = ctl
        pinned = bool(ctl.setting("on_top", False))
        flags = Qt.WindowType.Window                      # native frame, darkened through DWM
        if pinned:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setObjectName("Root")
        self.setWindowTitle(theme.APP_NAME)
        if theme.ICON_PATH.exists():
            self.setWindowIcon(QIcon(str(theme.ICON_PATH)))
        self.resize(1080, 700)
        self.setMinimumSize(900, 560)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.sidebar = Sidebar()
        outer.addWidget(self.sidebar)

        right = QWidget(); right.setObjectName("Content")
        rl = QVBoxLayout(right); rl.setContentsMargins(0, 0, 0, 0); rl.setSpacing(0)
        self.titlebar = Titlebar(self, f"{theme.APP_NAME} v{APP_VERSION}")
        self.titlebar.set_pinned(pinned)
        self.sidebar.set_pinned(pinned)
        self.titlebar.pin_clicked.connect(self._toggle_pin)
        self.sidebar.pin_clicked.connect(self._toggle_pin)
        self.titlebar.minimize_clicked.connect(self.showMinimized)
        self.titlebar.close_clicked.connect(self.close)
        self.titlebar.hide()                              # the OS title bar replaces the custom one
        rl.addWidget(self.titlebar)
        from src.ui.widgets.update_banner import UpdateBanner
        self.update_banner = UpdateBanner(ctl)
        rl.addWidget(self.update_banner)
        self.stack = QStackedWidget()
        rl.addWidget(self.stack, 1)
        outer.addWidget(right, 1)

        self._pages: dict[str, QWidget] = {}
        for _, items in NAV_GROUPS:
            for key, label, _ico in items:
                page = {"launcher": LauncherPage, "scripts": ScriptsPage, "hotkeys": HotkeysPage,
                         "workspace": WorkspacePage, "teleports": TeleportsPage, "radar": RadarPage,
                         "quests": QuestsPage, "deck": DeckPage, "camera": CameraPage, "stats": StatsPage,
                         "flythrough": FlythroughPage, "devutils": DevUtilsPage, "restudio": REStudioPage, "bot": BotPage,
                         "combat": CombatPage, "console": ConsolePage, "settings": SettingsPage}.get(key)
                page = page(ctl) if page else PlaceholderPage(label)
                self._pages[key] = page
                self.stack.addWidget(page)

        self.sidebar.page_selected.connect(self.show_page)
        self.sidebar.update_clicked.connect(self.show_update)
        ctl.update_checked.connect(self._on_update_checked)
        ctl.close_requested.connect(self.close)
        ctl.accent_changed.connect(lambda _n: self.sidebar.retint())
        ctl.navigate.connect(lambda k: self.show_page(k) if k in self._pages else None)
        ctl.clients_changed.connect(self.sidebar.set_clients)
        self.sidebar.set_clients(ctl.clients())
        self.show_page("launcher")

        self._grip = QSizeGrip(self)
        self._grip.setFixedSize(14, 14)
        self._grip.hide()                                 # native frame resizes by itself
        apply_dark_titlebar(self)
        from src.ui import dwm
        dwm.apply_theme_window(self)

    def _toggle_pin(self):
        on = not self.titlebar._pinned
        self.titlebar.set_pinned(on)
        self.sidebar.set_pinned(on)
        self.ctl.set_setting("on_top", on)               # persisted setting
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on)   # actual window state
        self.show()                                      # flag change hides the window
        from src.ui import dwm
        dwm.apply_theme_window(self)

    def _on_update_checked(self, rel, _error, _manual):
        self.sidebar.set_update(rel.version if rel is not None else None)

    def show_update(self):
        self._pages["settings"].show_update()

    def show_page(self, key: str):
        for k, p in self._pages.items():
            if k != key and hasattr(p, "on_hidden"):
                p.on_hidden()                    # RE Studio: stop live watch when leaving the tab
        self.stack.setCurrentWidget(self._pages[key])
        self.sidebar.select(key)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._grip.move(self.width() - 16, self.height() - 16)
        self._grip.raise_()
