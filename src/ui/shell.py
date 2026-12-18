"""Cherax shell for the real app: installs sidebar + custom titlebar around a QMainWindow's
central widget and hands back the right-hand column for the legacy content/footer/status bar."""
from __future__ import annotations

from PyQt6.QtCore import QObject
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QSizeGrip, QSizePolicy, QVBoxLayout, QWidget

from src.gui.shell import status_text

from src.ui.sidebar import Sidebar
from src.ui.window import Titlebar


class Shell(QObject):
    def __init__(self, window, central: QWidget, title: str, pinned: bool):
        super().__init__(window)
        self.quest_badge = None
        central.setObjectName("Root")
        outer = QHBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.sidebar = Sidebar()
        outer.addWidget(self.sidebar)
        right = QWidget(); right.setObjectName("Content")
        self.right_layout = QVBoxLayout(right)
        self.right_layout.setContentsMargins(0, 0, 0, 0)
        self.right_layout.setSpacing(0)
        self.titlebar = Titlebar(window, title)
        self.titlebar.set_pinned(pinned)
        self.titlebar.close_clicked.connect(window.close)
        self.titlebar.hide()                      # native (DWM-darkened) title bar is used instead
        self.sidebar.pin_clicked.connect(self.titlebar.pin_clicked)
        self.sidebar.set_pinned(pinned)
        self.right_layout.addWidget(self.titlebar)
        # persistent top bar (every page): `CLI n  BOT x  SPD y  |  World d/t · Zone d/t`, left aligned
        self.header = QWidget(); self.header.setObjectName("TopHeader")
        self._hl = QHBoxLayout(self.header); self._hl.setContentsMargins(12, 4, 12, 2); self._hl.setSpacing(0)
        self.status_label = QLabel(status_text({})); self.status_label.setObjectName("Mono")
        self.status_label.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Preferred)   # never squeezed
        self._hl.addWidget(self.status_label)
        self.right_layout.addWidget(self.header)
        outer.addWidget(right, 1)
        self._grip = QSizeGrip(central)
        self._grip.setFixedSize(14, 14)
        self._grip.hide()
        central.installEventFilter(self)
        self._central = central

    def attach_controller(self, ctl):
        """Mount the storyline badge in the top-centre header (called once the real controller exists)."""
        from src.ui.widgets.quest_badge import QuestProgressBadge
        if getattr(self, "update_banner", None) is None:
            from src.ui.widgets.update_banner import UpdateBanner
            self.update_banner = UpdateBanner(ctl)
            self.right_layout.insertWidget(2, self.update_banner)      # under the top header, above the page
        if self.quest_badge is None:
            # v1.1.1: world / zone / quest counters right after the status, left aligned, taking all the remaining
            # width (was a centred 3/6 share that cut the zone name on narrow windows)
            self.quest_badge = QuestProgressBadge(ctl)
            sep = QLabel("|"); sep.setObjectName("Muted"); sep.setContentsMargins(14, 0, 4, 0)
            self._hl.addWidget(sep)
            self._hl.addWidget(self.quest_badge, 1)
        return self.quest_badge

    def update_snapshot(self, s: dict):
        self.status_label.setText(status_text(s))

    def eventFilter(self, obj, ev):
        from PyQt6.QtCore import QEvent
        if obj is self._central and ev.type() == QEvent.Type.Resize:
            self._grip.move(self._central.width() - 16, self._central.height() - 16)
            self._grip.raise_()
        return False
