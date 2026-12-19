from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFrame, QLabel, QScrollArea, QVBoxLayout, QWidget

from src.i18n import t


class Page(QWidget):
    """Common page frame: title + subtitle, body layout below.

    v1.3.0 `scroll=True`: the whole page body sits in a vertical QScrollArea (no horizontal bar). Pages live in a
    QStackedWidget, whose minimum height is the tallest page's: a page that needs more height than a compact window
    (~1000x650) has must scroll instead of squeezing its panes (Scripts preview cut to ~3 lines, Launcher client list cut
    to one row) or forcing the window taller. `self.root` is the body layout either way."""

    def __init__(self, title: str, subtitle: str = "", compact: bool = False, scroll: bool = False):
        super().__init__()
        self.scroll_area: QScrollArea | None = None
        if scroll:
            outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0); outer.setSpacing(0)
            area = QScrollArea(); area.setObjectName("PageScroll")
            area.setWidgetResizable(True)
            area.setFrameShape(QFrame.Shape.NoFrame)
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.body = QWidget(); self.body.setObjectName("Bare")
            area.setWidget(self.body)
            outer.addWidget(area)
            self.scroll_area = area
            self.root = QVBoxLayout(self.body)
        else:
            self.body = self
            self.root = QVBoxLayout(self)
        t = QLabel(title); t.setObjectName("PageTitle")
        self.title_label = t
        if compact:                       # full-bleed workspace page: it lays out its own header
            self.root.setContentsMargins(0, 0, 0, 0)
            self.root.setSpacing(0)
            return
        self.root.setContentsMargins(28, 22, 28, 22)
        self.root.setSpacing(12)
        t.setWordWrap(True)                # a long title / subtitle (Italian) must never set the page's minimum width
        self.root.addWidget(t)
        if subtitle:
            s = QLabel(subtitle); s.setObjectName("PageSub"); s.setWordWrap(True)
            self.root.addWidget(s)
        self.root.addSpacing(6)

    def layout_keys(self) -> dict:
        """Panels that must stay visible / unclipped at compact window sizes (checked by `src.ui.layout_audit`)."""
        return {}


class PlaceholderPage(Page):
    def __init__(self, title: str):
        super().__init__(title, t("page.not_converted"))
        self.root.addStretch(1)
