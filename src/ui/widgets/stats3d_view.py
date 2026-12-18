"""Stats 3D widget (v1.1.3): QPainter-only 3D chart of the selected duel participant(s) (no OpenGL).

* drag (left button)   rotate: horizontal = yaw, vertical = pitch
* double click         reset the view
* hover                tooltip with the exact value of the spoke vertex / column under the cursor
Radar (stacked polygons) or Columns (3D bars) layout; one participant, or two side by side (Caster vs Target).
The math lives in `src.stats3d`; this file only paints it."""
from __future__ import annotations

import math

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLabel, QSizePolicy, QToolTip, QVBoxLayout, QWidget)

from src import stats3d as S3
from src.i18n import t
from src.ui import theme

SERIES_COLORS = ("ACCENT", "#F59E0B")           # caster: accent | target: amber (high contrast on dark + glass)


def series_color(i: int) -> QColor:
    c = SERIES_COLORS[i % len(SERIES_COLORS)]
    return QColor(theme.ACCENT if c == "ACCENT" else c)


def axis_label(key: str) -> str:
    return str(t(f"stats3d.axis.{key}"))


class Stats3DView(QWidget):
    view_reset = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(240, 220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self.mode = "radar"
        self.series: list[S3.Series] = []
        self.scales: dict = S3.axis_scales([])
        self.view = S3.View3D(0, 0, 1)
        self._press = None
        self._hover = None

    # ---- data ----
    def set_series(self, series: list[S3.Series]):
        self.series = list(series or [])[:2]
        self.scales = S3.axis_scales(self.series)
        self.update()

    def set_mode(self, mode: str):
        self.mode = mode if mode in S3.MODES else "radar"
        self.update()

    def reset_view(self):
        self.view = self.view.reset()
        self.update()
        self.view_reset.emit()

    def _fit(self) -> S3.View3D:
        w, h = self.width(), self.height()
        top = 24 if self.series else 0                  # legend line
        cy = top + (h - top) / 2 + (18 if self.mode == "columns" else 4)   # bars grow upwards: ground sits lower
        self.view = S3.View3D(w / 2, cy, S3.fit_scale(w, h - top, self.mode), self.view.yaw, self.view.pitch)
        return self.view

    # ---- input ----
    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._press = (e.position(), self.view)

    def mouseMoveEvent(self, e):
        if self._press is not None and e.buttons() & Qt.MouseButton.LeftButton:
            p0, v0 = self._press
            d = e.position() - p0
            self.view = v0.rotate(d.x(), d.y())
            self.setCursor(Qt.CursorShape.SizeAllCursor)
            self.update()
            return
        hit = self.hit(e.position().x(), e.position().y())
        if hit != self._hover:
            self._hover = hit
            if hit is None:
                QToolTip.hideText()
                self.setToolTip("")
            else:
                text = self.tooltip_text(hit)
                self.setToolTip(text)
                QToolTip.showText(e.globalPosition().toPoint(), text, self)
            self.update()

    def mouseReleaseEvent(self, _e):
        self._press = None
        self.unsetCursor()

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.reset_view()

    def leaveEvent(self, _e):
        self._hover = None
        self.update()

    # ---- hit / tooltip ----
    def radar_vertices(self) -> list:
        out = []
        for j, s in enumerate(self.series):
            for key, p, raw in S3.radar_points(s, self.scales, layer=j):
                out.append((j, key, p, raw))
        return out

    def hit(self, sx: float, sy: float):
        """(series index, axis key, raw value) under the cursor, None elsewhere."""
        if not self.series:
            return None
        view = self._fit()
        if self.mode == "columns":
            b = S3.hit_bar(view, S3.column_layout(self.series, self.scales), sx, sy)
            return None if b is None else (b["series"], b["key"], b["value"])
        return S3.hit_vertex(view, self.radar_vertices(), sx, sy)

    def tooltip_text(self, hit) -> str:
        j, key, raw = hit
        s = self.series[j] if 0 <= j < len(self.series) else None
        who = f"{s.name} ({s.school})" if s and s.school else (s.name if s else "?")
        val = str(t("stats3d.na")) if raw is None else S3.format_value(key, raw)
        return f"{who}\n{axis_label(key)}: {val}"

    # ---- painting ----
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        bg = QColor(theme.INPUT_BG)
        if theme.is_glass():
            bg.setAlpha(150)
        p.setPen(QPen(QColor(theme.CARD_BORDER), 1)); p.setBrush(bg)
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 8, 8)
        font = QFont(self.font()); font.setPointSizeF(max(7.5, font.pointSizeF() - 0.5)); p.setFont(font)
        view = self._fit()
        if not self.series:
            p.setPen(QColor(theme.TEXT_MUTED))
            p.drawText(QRectF(12, 0, w - 24, h), int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap),
                       str(t("stats3d.empty")))
            p.end()
            return
        if self.mode == "columns":
            self._paint_columns(p, view)
        else:
            self._paint_radar(p, view)
        self._legend(p, w)
        p.end()

    def _line(self, p, view, a, b):
        ax, ay, _ = view.project(*a)
        bx, by, _ = view.project(*b)
        p.drawLine(QPointF(ax, ay), QPointF(bx, by))

    def _label(self, p: QPainter, text: str, x: float, y: float, color: QColor):
        """Axis label centred on (x, y), shifted back inside the widget (never cut)."""
        fm = p.fontMetrics()
        tw, th = fm.horizontalAdvance(text), fm.height()
        x0 = min(max(4.0, x - tw / 2), self.width() - tw - 4.0)
        y0 = min(max(4.0, y - th / 2), self.height() - th - 4.0)
        plate = QColor(theme.INPUT_BG); plate.setAlpha(170)        # readable over a polygon / bar in both themes
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(plate)
        p.drawRoundedRect(QRectF(x0 - 3, y0, tw + 7, th), 3, 3)
        p.setPen(color)
        p.drawText(QRectF(x0, y0, tw + 1, th), int(Qt.AlignmentFlag.AlignCenter), text)

    def _paint_radar(self, p: QPainter, view: S3.View3D):
        grid = QColor(theme.TEXT_MUTED); grid.setAlpha(70)
        p.setPen(QPen(grid, 1))
        for level in (0.25, 0.5, 0.75, 1.0):
            pts = S3.ring(level)
            for a, b in zip(pts, pts[1:]):
                self._line(p, view, a, b)
        for a, b in S3.spokes():
            self._line(p, view, a, b)
        top = (len(self.series) - 1) * S3.LAYER_GAP
        if top > 0:                                     # vertical axis joining the stacked layers
            self._line(p, view, (0, 0, 0), (0, 0, top))
        for j, s in enumerate(self.series):
            col = series_color(j)
            pts = S3.radar_points(s, self.scales, layer=j)
            poly = QPolygonF([QPointF(*view.project(*pt)[:2]) for _k, pt, _raw in pts])
            fill = QColor(col); fill.setAlpha(70 if theme.is_glass() else 85)
            p.setPen(QPen(col, 2)); p.setBrush(QBrush(fill))
            p.drawPolygon(poly)
            for key, pt, raw in pts:
                x, y, _ = view.project(*pt)
                hov = self._hover is not None and self._hover[0] == j and self._hover[1] == key
                if raw is None:                         # unread: hollow marker at the centre, never a fake value
                    p.setPen(QPen(col, 1.4, Qt.PenStyle.DashLine)); p.setBrush(Qt.BrushStyle.NoBrush)
                else:
                    p.setPen(QPen(QColor("#000000"), 1)); p.setBrush(col)
                r = 5.5 if hov else 3.5
                p.drawEllipse(QPointF(x, y), r, r)
        for i, (key, _u, _m) in enumerate(S3.AXES):     # labels last: never covered by a polygon
            a = S3.spoke_angle(i, len(S3.AXES))
            lx, ly, _ = view.project(1.2 * math.cos(a), 1.2 * math.sin(a), 0)
            self._label(p, axis_label(key), lx, ly, QColor(theme.TEXT))

    def _paint_columns(self, p: QPainter, view: S3.View3D):
        bars = S3.column_layout(self.series, self.scales)
        grid = QColor(theme.TEXT_MUTED); grid.setAlpha(60)
        p.setPen(QPen(grid, 1))
        xs = sorted({b["x"] for b in bars}); ys = sorted({b["y"] for b in bars})
        x0, x1 = xs[0] - 0.2, xs[-1] + 0.2
        y0, y1 = ys[0] - 0.24, ys[-1] + 0.24
        for gx in (x0, x1):
            self._line(p, view, (gx, y0, 0), (gx, y1, 0))
        for gy in (y0, y1):
            self._line(p, view, (x0, gy, 0), (x1, gy, 0))
        top = S3.BAR_MAX_H                              # back wall: posts + 50 % / 100 % height marks
        for gx in (x0, x1):
            self._line(p, view, (gx, y1, 0), (gx, y1, top))
        for level in (0.5, 1.0):
            self._line(p, view, (x0, y1, level * top), (x1, y1, level * top))
        # unread values: dashed footprint, no bar
        for b in bars:
            if b["h"] is None:
                col = series_color(b["series"])
                p.setPen(QPen(col, 1, Qt.PenStyle.DashLine)); p.setBrush(Qt.BrushStyle.NoBrush)
                d = S3.BAR_W / 2
                corners = [(b["x"] - d, b["y"] - d, 0), (b["x"] + d, b["y"] - d, 0), (b["x"] + d, b["y"] + d, 0),
                           (b["x"] - d, b["y"] + d, 0)]
                p.drawPolygon(QPolygonF([QPointF(*view.project(*c)[:2]) for c in corners]))
        for _depth, b, face, poly in S3.projected_faces(view, bars):
            col = series_color(b["series"])
            k = S3.face_shade(face)
            fc = QColor(int(col.red() * k), int(col.green() * k), int(col.blue() * k))
            fc.setAlpha(205 if theme.is_glass() else 235)
            hov = self._hover is not None and self._hover[0] == b["series"] and self._hover[1] == b["key"]
            p.setPen(QPen(QColor(theme.TEXT) if hov else QColor(0, 0, 0, 150), 1.4 if hov else 0.8))
            p.setBrush(fc)
            p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in poly]))
        for i, (key, _u, _m) in enumerate(S3.AXES):     # axis names in front of the first row, shortened
            lx, ly, _ = view.project(xs[i], y0 - 0.16, 0)
            self._label(p, str(t(f"stats3d.short.{key}")), lx, ly, QColor(theme.TEXT_MUTED))

    def _legend(self, p: QPainter, w: int):
        fm = p.fontMetrics()
        x = 10.0
        for j, s in enumerate(self.series):
            col = series_color(j)
            text = f"{s.name}" + (f" · {s.school}" if s.school else "")
            room = max(30, int((w - 20) / max(1, len(self.series))) - 22)
            text = fm.elidedText(text, Qt.TextElideMode.ElideRight, room)
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(col)
            p.drawRoundedRect(QRectF(x, 9, 10, 10), 2, 2)
            p.setPen(QColor(theme.TEXT))
            p.drawText(QPointF(x + 15, 9 + fm.ascent() - 1), text)
            x += 15 + fm.horizontalAdvance(text) + 16


class Stats3DPanel(QWidget):
    """Mode switch (Radar / Columns) + Caster vs Target comparison + the 3D view; fed by the Stats page."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Bare")
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(8)
        row = QHBoxLayout(); row.setSpacing(8)
        self.mode = QComboBox()
        for m in S3.MODES:
            self.mode.addItem(str(t(f"stats3d.mode.{m}")), m)
        self.compare = QCheckBox(str(t("stats3d.compare"))); self.compare.setToolTip(str(t("stats3d.compare_tip")))
        self.hint = QLabel(str(t("stats3d.hint"))); self.hint.setObjectName("Muted"); self.hint.setWordWrap(True)
        row.addWidget(self.mode); row.addWidget(self.compare); row.addStretch(1)
        lay.addLayout(row)
        self.view = Stats3DView()
        lay.addWidget(self.view, 1)
        lay.addWidget(self.hint)
        self.mode.currentIndexChanged.connect(lambda _i: self.view.set_mode(self.mode.currentData()))
        self.compare.toggled.connect(lambda _on: self.refresh())
        self._roster: dict = {}
        self._picks: list = []

    def set_selection(self, roster: dict | None, primary: tuple[str, int] | None, other: tuple[str, int] | None):
        """primary = the selected participant (side, index); other = the opposite circle slot (Caster vs Target)."""
        self._roster = roster or {}
        self._picks = [x for x in (primary, other) if x is not None]
        self.refresh()

    def refresh(self):
        picks = self._picks if self.compare.isChecked() else self._picks[:1]
        self.view.set_series(S3.series_for(self._roster, picks))

    def retranslate(self):
        for i, m in enumerate(S3.MODES):
            self.mode.setItemText(i, str(t(f"stats3d.mode.{m}")))
        self.compare.setText(str(t("stats3d.compare"))); self.compare.setToolTip(str(t("stats3d.compare_tip")))
        self.hint.setText(str(t("stats3d.hint")))
        self.view.update()
