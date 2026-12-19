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


class ResponsiveColumns(QWidget):
    """Cards side by side while they fit, re-packed into fewer columns when the page gets narrow (never clipped, never a
    horizontal scroll bar). Packing is masonry-like: each card goes to the currently shortest column, in order, so a
    short card (e.g. Combat Orbit Cam) sits next to / under a tall one instead of being pushed off the right edge.

    min_col: narrowest width a column may get; max_cols: upper bound (default: one column per card)."""

    def __init__(self, widgets, min_col: int = 280, spacing: int = 14, max_cols: int | None = None,
                 stretch_last: bool = True):
        super().__init__()
        self.setObjectName("Bare")
        self._widgets = [w for w in widgets if w is not None]
        self.min_col, self.spacing = int(min_col), int(spacing)
        self.max_cols = max(1, int(max_cols or len(self._widgets) or 1))
        self._stretch_last = stretch_last
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(self.spacing)
        self._cols: list[QVBoxLayout] = []
        self.columns = 0
        for w in self._widgets:
            w.setParent(self)
            sp = w.sizePolicy()
            sp.setHorizontalPolicy(QSizePolicy.Policy.Expanding)
            w.setSizePolicy(sp)
            w.setMinimumWidth(min(max(w.minimumWidth(), 0), self.min_col))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._relayout(self.max_cols)

    def columns_for(self, width: int) -> int:
        n = (max(0, width) + self.spacing) // (self.min_col + self.spacing)
        return int(max(1, min(self.max_cols, n)))

    def _relayout(self, n: int):
        if n == self.columns:
            return
        for col in self._cols:
            while col.count():
                col.takeAt(0)
        while self._row.count():
            it = self._row.takeAt(0)
            if it.layout() is not None:
                it.layout().setParent(None)
        self._cols = []
        heights = [0] * n
        for _ in range(n):
            col = QVBoxLayout(); col.setContentsMargins(0, 0, 0, 0); col.setSpacing(self.spacing)
            self._cols.append(col)
            self._row.addLayout(col, 1)
        for w in self._widgets:
            i = heights.index(min(heights))
            self._cols[i].addWidget(w)
            heights[i] += max(1, w.sizeHint().height()) + self.spacing
        for col in self._cols:
            col.addStretch(1)
        self.columns = n

    def minimumSizeHint(self) -> QSize:
        sz = super().minimumSizeHint()
        return QSize(min(sz.width(), self.min_col), sz.height())

    def resizeEvent(self, e):
        self._relayout(self.columns_for(e.size().width()))
        super().resizeEvent(e)


def wrap_in_vscroll(page) -> "QWidget":
    """Move everything in `page.root` into a vertical-only QScrollArea (title / subtitle scroll with it); `page.root`
    becomes the inner layout. Horizontal overflow is impossible by construction: content must be fluid."""
    from PyQt6.QtWidgets import QScrollArea
    outer = page.root
    items = [outer.takeAt(0) for _ in range(outer.count())]
    inner = QWidget(); inner.setObjectName("Bare")
    lay = QVBoxLayout(inner)
    m = outer.contentsMargins()
    lay.setContentsMargins(m.left(), m.top(), m.right(), m.bottom()); lay.setSpacing(outer.spacing())
    for it in items:
        w = it.widget()
        lay.addWidget(w) if w is not None else lay.addItem(it)
    outer.setContentsMargins(0, 0, 0, 0); outer.setSpacing(0)
    area = QScrollArea(); area.setWidgetResizable(True); area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    area.setWidget(inner)
    outer.addWidget(area)
    page.root = lay
    page.scroll = area
    return area


class FlowLayout(QLayout):
    """Left-to-right layout that wraps to a new row when the width runs out (no clipped toolbar buttons)."""

    def __init__(self, parent=None, hspacing: int = 16, vspacing: int = 6, align_right: bool = False,
                 vcenter: bool = False):
        super().__init__(parent)
        self._items: list = []
        self._h, self._v = hspacing, vspacing
        self._right = bool(align_right)              # rows packed against the right edge (toolbar actions)
        self._vcenter = bool(vcenter)                # v1.3.0: a short item (checkbox) centred on the row's buttons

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
        line: list = []                              # (item, x, hint) of the current row

        def place(row, row_y, row_h):
            if test or not row:
                return
            shift = 0
            if self._right:
                last_item, last_x, last_hint = row[-1]
                shift = max(0, r.right() + 1 - (last_x + last_hint.width()))
            for item, ix, hint in row:
                dy = (row_h - hint.height()) // 2 if self._vcenter else 0
                item.setGeometry(QRect(QPoint(ix + shift, row_y + dy), hint))

        for it in self._items:
            hint = it.sizeHint()
            if x + hint.width() > r.right() + 1 and line_h > 0:
                place(line, y, line_h)
                line = []
                x, y, line_h = r.x(), y + line_h + self._v, 0
            line.append((it, x, hint))
            x += hint.width() + self._h
            line_h = max(line_h, hint.height())
        place(line, y, line_h)
        return y + line_h - rect.y() + m.bottom()
