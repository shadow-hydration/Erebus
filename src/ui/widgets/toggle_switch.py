"""Small pill switch (36x20). Programmatic set_on() never emits; a user click emits `clicked_on(bool wanted)`
and leaves the visual state alone until the backend confirms (so the switch always mirrors the real state)."""
from __future__ import annotations

from PyQt6.QtCore import QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QAbstractButton

from src.ui import theme


class ToggleSwitch(QAbstractButton):
    clicked_on = pyqtSignal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._on = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(36, 20)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.clicked.connect(lambda _=False: self.clicked_on.emit(not self._on))

    def sizeHint(self):
        return QSize(36, 20)

    def is_on(self) -> bool:
        return self._on

    def set_on(self, on: bool):
        if bool(on) != self._on:
            self._on = bool(on)
            self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = QColor(theme.ACCENT if self._on else "#2B303B")
        if self.underMouse():
            track = track.lighter(115)
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(track)
        p.drawRoundedRect(QRectF(0, 0, 36, 20), 10, 10)
        p.setBrush(QColor("#FFFFFF" if self._on else "#9CA3AF"))
        p.drawEllipse(QRectF(18 if self._on else 2, 2, 16, 16))
        p.end()
