"""Responsive layout audit: finds what a page clips or scrolls sideways at the current window size.

Used by the tests (native pages at compact sizes) and by `tests/gui_smoke.py` (the real window at 1100x700). A problem is
reported for:
  * a page narrower than its own minimum size (Qt then clips the right side),
  * a visible QScrollArea that needs a horizontal scroll bar,
  * a visible control / card that sticks out of one of its ancestors horizontally (cut at the right or left edge),
    or vertically outside any scroll area (cut at the bottom),
  * a push button squeezed below its minimum width (its text is cut, e.g. "Arena ..." in Combat Orbit Cam),
  * a key widget (by attribute name) that is missing, hidden or has a null size."""
from __future__ import annotations

from PyQt6.QtCore import QPoint
from PyQt6.QtWidgets import (QAbstractButton, QAbstractScrollArea, QAbstractSlider, QComboBox, QFrame, QLabel, QLineEdit,
                             QPushButton, QScrollArea, QWidget)

CHECKED = (QAbstractButton, QComboBox, QLineEdit, QAbstractSlider)
TOLERANCE = 1


def _name(w: QWidget) -> str:
    text = ""
    if isinstance(w, (QAbstractButton, QLabel)):
        text = (w.text() or "").replace("\n", " ")[:40]
    return f"{type(w).__name__}({w.objectName() or ''}{':' if text else ''}{text})"


def _inside_item_view(w: QWidget, root: QWidget) -> bool:
    """Widgets inside tables / lists / text views scroll on their own: not a layout problem."""
    p = w.parentWidget()
    while p is not None and p is not root:
        if isinstance(p, QAbstractScrollArea) and not isinstance(p, QScrollArea):
            return True
        p = p.parentWidget()
    return False


def _in_scroll_area(w: QWidget, root: QWidget) -> bool:
    p = w.parentWidget()
    while p is not None and p is not root:
        if isinstance(p, QScrollArea):
            return True
        p = p.parentWidget()
    return False


def _sticks_out(w: QWidget, root: QWidget, vertical: bool) -> str:
    """'' or the ancestor that cuts `w` (horizontally, and vertically when `vertical`)."""
    p = w.parentWidget()
    while p is not None:
        pos = w.mapTo(p, QPoint(0, 0))
        if pos.x() < -TOLERANCE or pos.x() + w.width() > p.width() + TOLERANCE:
            return f"x {pos.x()}..{pos.x() + w.width()} > {_name(p)} width {p.width()}"
        if vertical and (pos.y() < -TOLERANCE or pos.y() + w.height() > p.height() + TOLERANCE):
            return f"y {pos.y()}..{pos.y() + w.height()} > {_name(p)} height {p.height()}"
        if p is root or isinstance(p, QScrollArea):
            break
        p = p.parentWidget()
    return ""


def audit(root: QWidget, key_widgets: dict[str, QWidget] | None = None, label: str = "") -> list[str]:
    """Problems of `root` (a page) as laid out right now; [] when nothing is clipped or scrolls sideways."""
    tag = f"{label or type(root).__name__}: "
    out: list[str] = []
    if root.width() <= 0 or root.height() <= 0:
        return [tag + f"null size {root.width()}x{root.height()}"]
    need = root.minimumSizeHint().width()
    if need > root.width() + TOLERANCE:
        out.append(tag + f"minimum width {need} > available {root.width()}")
    for sa in root.findChildren(QScrollArea):
        if sa.isVisibleTo(root) and sa.horizontalScrollBar().maximum() > 0:
            out.append(tag + f"horizontal scroll bar in {_name(sa)} (+{sa.horizontalScrollBar().maximum()}px)")
    cards = [f for f in root.findChildren(QFrame) if f.objectName() in ("Group", "SyncBar")]
    for w in [*root.findChildren(QWidget), *cards]:
        if not isinstance(w, CHECKED) and w not in cards:
            continue
        if not w.isVisibleTo(root) or _inside_item_view(w, root):
            continue
        why = _sticks_out(w, root, vertical=not _in_scroll_area(w, root))
        if why:
            out.append(tag + f"{_name(w)} clipped: {why}")
        elif isinstance(w, QPushButton) and w.text() and w.width() + TOLERANCE < w.minimumSizeHint().width():
            out.append(tag + f"{_name(w)} squeezed: width {w.width()} < {w.minimumSizeHint().width()}")
    for key, w in (key_widgets or {}).items():
        if w is None:
            out.append(tag + f"key widget {key} missing")
        elif not w.isVisibleTo(root):
            out.append(tag + f"key widget {key} hidden")
        elif w.width() <= 0 or w.height() <= 0:
            out.append(tag + f"key widget {key} null size {w.width()}x{w.height()}")
    return list(dict.fromkeys(out))


REAL_FONTS = ("segoeui.ttf", "segoeuib.ttf", "segoeuisl.ttf", "consola.ttf", "consolab.ttf", "seguisym.ttf")


def ensure_real_fonts() -> int:
    """The offscreen platform ships no font at all (fallback metrics ~2x too wide, so every audit would fail): load the
    Windows UI fonts the app uses. Returns the number of families available afterwards; no-op on a real platform."""
    import os
    from PyQt6.QtGui import QFontDatabase
    if QFontDatabase.families():
        return len(QFontDatabase.families())
    folder = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    for name in REAL_FONTS:
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            QFontDatabase.addApplicationFont(path)
    return len(QFontDatabase.families())


def key_widgets(page: QWidget) -> dict[str, QWidget]:
    """Panels that must always be reachable on their page (exported by the page, see `layout_keys`)."""
    fn = getattr(page, "layout_keys", None)
    try:
        return dict(fn()) if callable(fn) else {}
    except Exception:
        return {}
