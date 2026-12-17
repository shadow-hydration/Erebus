from __future__ import annotations

from PyQt6.QtCore import QPoint, QRect, QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QLabel, QLayout, QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from src.ui import theme
from src.ui.icons import icon
from src.i18n import t


def button(text: str, icon_name: str | None = None, primary: bool = False) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("BtnPrimary" if primary else "Btn")
    b.setProperty("primary", "true" if primary else "false")
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if icon_name:
        b.setIcon(icon(icon_name, theme.PRIMARY_FG if primary else theme.TEXT, 16))
        b.setIconSize(QSize(16, 16))
    return b


class Segmented(QWidget):
    """Flat exclusive option strip: options = [(value, label), ...]."""
    changed = pyqtSignal(str)

    def __init__(self, options, value: str):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons = {}
        for i, (val, label) in enumerate(options):
            b = QPushButton(label)
            b.setObjectName("Seg")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            self._group.addButton(b)
            self._buttons[val] = b
            lay.addWidget(b)
            b.clicked.connect(lambda _=False, v=val: self.changed.emit(v))
        # rounded ends without a second objectName
        vals = list(self._buttons.values())
        vals[0].setStyleSheet(f"border-top-left-radius:{theme.RADIUS_SM}px;border-bottom-left-radius:{theme.RADIUS_SM}px;")
        vals[-1].setStyleSheet(f"border-top-right-radius:{theme.RADIUS_SM}px;border-bottom-right-radius:{theme.RADIUS_SM}px;")
        self.set_value(value)

    def set_value(self, value: str):
        b = self._buttons.get(value)
        if b is not None and not b.isChecked():
            b.setChecked(True)


class TabStrip(QFrame):
    """VS Code style tabs: flat labels, 2px accent underline on the active one. Same API as Segmented."""
    changed = pyqtSignal(str)

    def __init__(self, options, value: str):
        super().__init__()
        self.setObjectName("TabStrip")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons = {}
        for val, label in options:
            b = QPushButton(label)
            b.setObjectName("TabBtn")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            self._group.addButton(b)
            self._buttons[val] = b
            lay.addWidget(b)
            b.clicked.connect(lambda _=False, v=val: self.changed.emit(v))
        lay.addStretch(1)
        self.set_value(value)

    def set_value(self, value: str):
        b = self._buttons.get(value)
        if b is not None and not b.isChecked():
            b.setChecked(True)


def vsep() -> QFrame:
    """Thin vertical separator for toolbars."""
    f = QFrame(); f.setObjectName("VSep"); f.setFixedWidth(1)
    return f


def card(title: str = ""):
    """(QFrame#Group, its QVBoxLayout): a flat section - hairline on top, optional upper-case label, no box."""
    c = QFrame(); c.setObjectName("Group")
    lay = QVBoxLayout(c); lay.setContentsMargins(0, 12, 0, 14); lay.setSpacing(8)
    if title:
        sec = QLabel(title.upper()); sec.setObjectName("Section")
        sec.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        lay.addWidget(sec)
    return c, lay


def hairline() -> QFrame:
    f = QFrame(); f.setObjectName("Hairline"); f.setFixedHeight(1)
    return f


def hint(text: str) -> QLabel:
    lab = QLabel(text); lab.setObjectName("Hint"); lab.setWordWrap(True)
    return lab


def icon_button(name: str, tip: str, size: int = 14) -> QPushButton:
    b = QPushButton(); b.setObjectName("IconBtn"); b.setToolTip(tip)
    b.setIcon(icon(name, theme.TEXT_MUTED, size)); b.setIconSize(QSize(size, size))
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


def icon_label(name: str, size: int = 16, color: str | None = None) -> QLabel:
    lab = QLabel(); lab.setFixedSize(size + 4, size + 4); lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
    lab.setPixmap(icon(name, color or theme.TEXT_MUTED, size).pixmap(QSize(size, size)))
    return lab


def advanced_header(ctl, wiki_page: str) -> QHBoxLayout:
    """Warning text + wiki link button, shared by the advanced tool pages."""
    row = QHBoxLayout(); row.setSpacing(8)
    warn = QLabel(ctl.translate('advanced_warning')); warn.setObjectName("Muted"); warn.setWordWrap(True)
    wiki = icon_button("scripts", ctl.wiki_url(wiki_page) or wiki_page)
    wiki.clicked.connect(lambda _=False: ctl.open_url(ctl.wiki_url(wiki_page)))
    row.addWidget(icon_label("alert", 16, theme.WARN)); row.addWidget(warn, 1); row.addWidget(wiki)
    return row


class FlowLayout(QLayout):
    """Left-to-right layout that wraps to a new row when the width runs out (no clipped toolbar buttons)."""

    def __init__(self, parent=None, hspacing: int = 16, vspacing: int = 6):
        super().__init__(parent)
        self._items: list = []
        self._h, self._v = hspacing, vspacing

    def addItem(self, item): self._items.append(item)
    def count(self): return len(self._items)
    def itemAt(self, i): return self._items[i] if 0 <= i < len(self._items) else None
    def takeAt(self, i): return self._items.pop(i) if 0 <= i < len(self._items) else None
    def expandingDirections(self): return Qt.Orientation(0)
    def hasHeightForWidth(self): return True
    def heightForWidth(self, w): return self._flow(QRect(0, 0, w, 0), True)
    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._flow(rect, False)

    def sizeHint(self): return self.minimumSize()

    def minimumSize(self):
        sz = QSize()
        for it in self._items:
            sz = sz.expandedTo(it.minimumSize())
        m = self.contentsMargins()
        return sz + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _flow(self, rect: QRect, test: bool) -> int:
        m = self.contentsMargins()
        r = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x, y, line_h = r.x(), r.y(), 0
        for it in self._items:
            hint = it.sizeHint()
            if x + hint.width() > r.right() + 1 and line_h > 0:
                x, y, line_h = r.x(), y + line_h + self._v, 0
            if not test:
                it.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + self._h
            line_h = max(line_h, hint.height())
        return y + line_h - rect.y() + m.bottom()
