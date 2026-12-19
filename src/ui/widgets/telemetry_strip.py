"""v1.3.0 compact telemetry strip at the bottom of the main window (`Client / Zone / Position / Orientation`).

Before: a fixed 2x2 grid of padded rows (~82 px) under every page, which squeezed the working pages at a compact window
(~1000x650: the Launcher client list cut to one row, the Scripts preview to ~3 lines). Now (`strip_mode`):
  * one row of 4 cells when the full texts fit the width;
  * one row of 4 cells with elided texts (full text in the tooltip) when the window is low (< LOW_HEIGHT);
  * otherwise a 2x2 grid of slim rows (~half the old height).
Re-evaluated when the window is resized and when a value's text changes width (debounced to the next event loop turn)."""
from __future__ import annotations

from PyQt6.QtCore import QEvent, QSize, Qt, QTimer
from PyQt6.QtGui import QPainter
from PyQt6.QtWidgets import QGridLayout, QLabel, QSizePolicy, QWidget

LOW_HEIGHT = 760          # window height under which the strip stays on one row (texts elided, tooltip = full text)
ELIDE_MIN_W = 48          # an elided value never gets narrower than this
CELL_MARGINS = (10, 3, 6, 3)
STRIP_MARGINS = (28, 2, 28, 4)
H_SPACING, V_SPACING = 10, 4


def strip_mode(full_w: int, avail_w: int, win_h: int, low_h: int = LOW_HEIGHT) -> tuple[int, bool]:
    """(columns, elide): 4 full cells if they fit, else 4 elided cells on a low window, else 2 columns."""
    if full_w <= avail_w:
        return 4, False
    if 0 < win_h < low_h:
        return 4, True
    return 2, False


class ElideLabel(QLabel):
    """QLabel whose text may be elided (`set_elide`): then its minimum width is small and the full text is the tooltip."""

    def __init__(self, text: str = "", on_change=None):
        super().__init__(text)
        self._elide = False
        self._on_change = on_change
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setToolTip(text)

    def set_elide(self, on: bool):
        if bool(on) != self._elide:
            self._elide = bool(on)
            self.setSizePolicy(QSizePolicy.Policy.Ignored if on else QSizePolicy.Policy.Preferred,
                               QSizePolicy.Policy.Fixed)
            self.updateGeometry()
            self.update()

    @property
    def eliding(self) -> bool:
        return self._elide

    def setText(self, text):                                   # noqa: N802 (Qt name)
        old = self.sizeHint().width()
        super().setText(text)
        self.setToolTip(str(text))
        if self._on_change is not None and self.sizeHint().width() != old:
            self._on_change()

    def minimumSizeHint(self):                                 # noqa: N802
        sz = super().minimumSizeHint()
        return QSize(ELIDE_MIN_W, sz.height()) if self._elide else sz

    def shown_text(self) -> str:
        if not self._elide:
            return self.text()
        r = self.contentsRect()
        return self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, max(0, r.width()))

    def paintEvent(self, e):                                   # noqa: N802
        if not self._elide:
            return super().paintEvent(e)
        p = QPainter(self)
        self.style().drawItemText(p, self.contentsRect(), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                                  self.palette(), self.isEnabled(), self.shown_text(), self.foregroundRole())


class TelemetryStrip(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("TelemetryStrip")
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(*STRIP_MARGINS)
        self.grid.setHorizontalSpacing(H_SPACING)
        self.grid.setVerticalSpacing(V_SPACING)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.boxes: list[QWidget] = []
        self.labels: list[ElideLabel] = []
        self.cols, self.elide = 0, False
        self._pending = False
        self._watched = None

    def make_label(self, text: str = "") -> ElideLabel:
        return ElideLabel(text, on_change=self.schedule)

    def add_box(self, box: QWidget, label: ElideLabel | None = None):
        self.boxes.append(box)
        if label is not None:
            self.labels.append(label)
        self.cols = 0                                          # force a relayout
        self.relayout()

    # ---- mode ----
    def full_width(self) -> int:
        m = self.grid.contentsMargins()
        n = len(self.boxes)
        return sum(b.sizeHint().width() for b in self.boxes) + H_SPACING * max(0, n - 1) + m.left() + m.right()

    def schedule(self):
        if not self._pending:
            self._pending = True
            QTimer.singleShot(0, self._run_scheduled)

    def _run_scheduled(self):
        self._pending = False
        try:
            self.relayout()
        except RuntimeError:                                   # widgets deleted while the call was queued (shutdown)
            pass

    def relayout(self):
        win = self.window()
        win_h = win.height() if win is not None and win is not self else 0
        avail = self.width() if self.width() > 0 else (win.width() if win is not None else 0)
        cols, elide = strip_mode(self.full_width(), avail, win_h)
        if (cols, elide) == (self.cols, self.elide):
            return
        self.cols, self.elide = cols, elide
        for lb in self.labels:
            lb.set_elide(elide)
        for b in self.boxes:
            self.grid.removeWidget(b)
        for c in range(4):
            self.grid.setColumnStretch(c, 0)
        for i, b in enumerate(self.boxes):
            self.grid.addWidget(b, i // cols, i % cols)
        for c in range(cols):
            self.grid.setColumnStretch(c, 1)
        self.updateGeometry()

    # ---- events ----
    def showEvent(self, e):                                    # noqa: N802
        super().showEvent(e)
        win = self.window()
        if win is not None and win is not self and win is not self._watched:
            win.installEventFilter(self)                       # the window's HEIGHT decides too
            self._watched = win
        self.schedule()

    def resizeEvent(self, e):                                  # noqa: N802
        super().resizeEvent(e)
        self.schedule()

    def eventFilter(self, obj, ev):                            # noqa: N802
        if obj is self._watched and ev.type() == QEvent.Type.Resize:
            self.schedule()
        return False
