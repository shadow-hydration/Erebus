"""Hosts the legacy tab widgets inside the new shell.

NavTabs mimics the slice of QTabWidget the legacy code uses (addTab/setCurrentWidget/
currentWidget) but backs it with a QStackedWidget driven by the sidebar. Each hosted tab
gets a page header so every page looks the same."""
from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import QLabel, QStackedWidget, QVBoxLayout, QWidget

# addTab call order in src/gui/main.py -> sidebar page keys
PAGE_KEYS = ("launcher", "scripts", "workspace", "hotkeys", "teleports", "radar", "quests", "deck", "camera", "devutils", "restudio",
             "stats", "flythrough", "bot", "combat", "console", "settings")


class NavTabs(QStackedWidget):
    page_changed = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self._pages: dict[str, QWidget] = {}
        self._inner: dict[QWidget, QWidget] = {}   # hosted widget -> its page container
        self._n = 0

    def addTab(self, widget: QWidget, title: str, native: bool = False) -> int:
        key = PAGE_KEYS[self._n]
        self._n += 1
        if native:
            page = widget
        else:
            page = QWidget()
            lay = QVBoxLayout(page)
            lay.setContentsMargins(28, 22, 28, 12)
            lay.setSpacing(10)
            t = QLabel(title); t.setObjectName("PageTitle")
            lay.addWidget(t)
            lay.addWidget(widget, 1)
        self._pages[key] = page
        self._inner[widget] = page
        self.addWidget(page)
        return self.count() - 1

    def show_key(self, key: str):
        page = self._pages.get(key)
        if page is None:                      # never fail silently: a sidebar entry without a page is a bug
            from loguru import logger
            logger.error(f"nav: no page registered for '{key}' (registered: {sorted(self._pages)})")
            return
        super().setCurrentWidget(page)
        self.page_changed.emit(key)

    # legacy API: callers pass the hosted widget (not the container)
    def setCurrentWidget(self, widget):
        super().setCurrentWidget(self._inner.get(widget, widget))

    def currentWidget(self):
        cur = super().currentWidget()
        for hosted, page in self._inner.items():
            if page is cur:
                return hosted
        return cur
