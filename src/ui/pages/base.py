from __future__ import annotations

from PyQt6.QtWidgets import QLabel, QVBoxLayout, QWidget

from src.i18n import t


class Page(QWidget):
    """Common page frame: title + subtitle, body layout below."""

    def __init__(self, title: str, subtitle: str = "", compact: bool = False):
        super().__init__()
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
