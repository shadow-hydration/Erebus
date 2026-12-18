"""Radar page: live 2D minimap of the selected client's zone + entity scanner.

The canvas repaints at ~20 FPS from the last snapshot (the player position is interpolated between snapshots, so
motion stays smooth while the backend answers at ~4 Hz). Zone entities are rescanned every couple of seconds;
player / other clients / quest goal come with every snapshot. All reads and the guarded actions run on the backend
(`ShellServices.radar_*`); this page never touches game memory."""
from __future__ import annotations

import math
import time

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                             QMenu, QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from src import radar as R
from src.i18n import t
from src.ui import theme
from src.ui.pages.base import Page
from src.ui.widgets.common import FlowLayout, button, card

PAINT_MS = 50                 # 20 FPS
POLL_MS = 250                 # snapshot request rate
FULL_SCAN_EVERY = 8           # polls between zone entity rescans (~2 s)
TABLE_REFRESH_S = 1.0
REPLY_TIMEOUT_S = 2.0

COLORS = {
    R.PLAYER: "#ECEEF2", R.ALLY: "#38BDF8", R.MOB: "#F25F5C", R.BOSS: "#FF3B8D", R.NPC: "#F0B429",
    R.REAGENT: "#3DD68C", R.CHEST: "#E8A33C", R.PORTAL: "#A78BFA", R.INTERACT: "#7DD3FC", R.QUEST: "#FDE047",
}
LEGEND = (R.PLAYER, R.ALLY, R.MOB, R.BOSS, R.NPC, R.REAGENT, R.CHEST, R.PORTAL, R.INTERACT, R.QUEST)


def category_label(cat: str) -> str:
    return str(t(f"radar.cat.{cat}"))


class RadarCanvas(QWidget):
    entity_clicked = pyqtSignal(str)
    entity_activated = pyqtSignal(str)
    context_requested = pyqtSignal(str, object)          # entity id, global QPoint

    def __init__(self):
        super().__init__()
        self.setMinimumSize(280, 280)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self.zoom = R.DEFAULT_ZOOM
        self.rotate = False
        self.highlight = ""
        self.player: R.RadarEntity | None = None
        self.entities: list[R.RadarEntity] = []          # allies + quest + zone entities
        self.visible_cats: set[str] = set(R.CATEGORIES)
        self._from = self._to = None                     # (x, y, yaw) interpolation endpoints
        self._t0, self._dt = 0.0, POLL_MS / 1000
        self._hover = ""

    # ---- data ----
    def set_snapshot(self, player: R.RadarEntity | None, entities: list[R.RadarEntity]):
        now = time.monotonic()
        if player is not None:
            target = (player.x, player.y, player.yaw or 0.0)
            cur = self._current()
            far = cur is None or math.hypot(target[0] - cur[0], target[1] - cur[1]) > 1500     # teleport: snap
            self._from = target if far else cur
            self._to = target
            self._dt = min(1.0, max(0.1, now - self._t0)) if self._t0 else POLL_MS / 1000
            self._t0 = now
        self.player = player
        self.entities = entities

    def _current(self):
        if self._to is None:
            return None
        if self._from is None:
            return self._to
        k = min(1.0, (time.monotonic() - self._t0) / self._dt) if self._dt else 1.0
        dyaw = (self._to[2] - self._from[2] + math.pi) % (2 * math.pi) - math.pi
        return (self._from[0] + (self._to[0] - self._from[0]) * k, self._from[1] + (self._to[1] - self._from[1]) * k,
                self._from[2] + dyaw * k)

    def view(self) -> R.RadarView:
        cur = self._current() or (0.0, 0.0, 0.0)
        return R.RadarView(self.width() / 2, self.height() / 2, R.ZOOM_LEVELS[self.zoom], (cur[0], cur[1]), cur[2],
                           self.rotate)

    def shown(self) -> list[R.RadarEntity]:
        return [e for e in self.entities if e.category in self.visible_cats or e.id == self.highlight]

    # ---- input ----
    def wheelEvent(self, e):
        self.zoom = R.zoom_step(self.zoom, e.angleDelta().y())
        self.update()

    def _hit(self, pos) -> str:
        e = R.pick(self.shown(), self.view(), pos.x(), pos.y())
        return e.id if e else ""

    def mousePressEvent(self, e):
        eid = self._hit(e.position())
        if e.button() == Qt.MouseButton.RightButton and eid:
            self.context_requested.emit(eid, e.globalPosition().toPoint())
        elif e.button() == Qt.MouseButton.LeftButton and eid:
            self.entity_clicked.emit(eid)

    def mouseDoubleClickEvent(self, e):
        eid = self._hit(e.position())
        if eid and e.button() == Qt.MouseButton.LeftButton:
            self.entity_activated.emit(eid)

    def mouseMoveEvent(self, e):
        eid = self._hit(e.position())
        if eid != self._hover:
            self._hover = eid
            ent = next((x for x in self.entities if x.id == eid), None)
            self.setToolTip(f"{ent.name} · {category_label(ent.category)}" if ent else "")

    # ---- painting ----
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor(theme.INPUT_BG))
        v = self.view()
        self._grid(p, v, w, h)
        if self.player is None:
            p.setPen(QColor(theme.TEXT_MUTED))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, str(t("radar.waiting")))
            p.end()
            return
        for e in sorted(self.shown(), key=lambda x: x.id == self.highlight):
            sx, sy = v.to_screen(e.x, e.y)
            if not (-20 <= sx <= w + 20 and -20 <= sy <= h + 20):
                if e.id == self.highlight:
                    self._edge_arrow(p, v, sx, sy, COLORS.get(e.category, theme.TEXT))
                continue
            self._marker(p, e, sx, sy, v)
        self._player(p, v)
        self._legend(p, h)
        p.end()

    def _grid(self, p: QPainter, v: R.RadarView, w: int, h: int):
        p.setPen(QPen(QColor(theme.CARD_BORDER), 1))
        step = self._ring_step(v.scale)
        r_px = step * v.scale
        font = QFont(self.font()); font.setPointSizeF(max(7.0, font.pointSizeF() - 1.5)); p.setFont(font)
        for i in range(1, 1 + int(math.hypot(w, h) / 2 / max(r_px, 1)) + 1):
            rr = r_px * i
            p.drawEllipse(QPointF(v.cx, v.cy), rr, rr)
            if i <= 3:
                p.setPen(QColor(theme.TEXT_FAINT))
                p.drawText(QPointF(v.cx + 4, v.cy - rr - 2), f"{int(step * i)}")
                p.setPen(QPen(QColor(theme.CARD_BORDER), 1))
        p.drawLine(QPointF(v.cx, 0), QPointF(v.cx, h))
        p.drawLine(QPointF(0, v.cy), QPointF(w, v.cy))
        if not self.rotate:                                          # north marker
            p.setPen(QColor(theme.TEXT_MUTED))
            p.drawText(QRectF(v.cx - 10, 2, 20, 14), Qt.AlignmentFlag.AlignCenter, "N")

    @staticmethod
    def _ring_step(scale: float) -> float:
        for s in (100, 200, 250, 500, 1000, 2000, 2500, 5000, 10000):
            if s * scale >= 60:
                return s
        return 20000

    def _marker(self, p: QPainter, e: R.RadarEntity, x: float, y: float, v: R.RadarView):
        col = QColor(COLORS.get(e.category, theme.TEXT))
        hi = e.id == self.highlight
        p.setPen(QPen(QColor("#000000"), 1))
        p.setBrush(QBrush(col))
        c = e.category
        if c == R.BOSS:
            s = 8
            p.drawPolygon(QPolygonF([QPointF(x, y - s), QPointF(x + s, y), QPointF(x, y + s), QPointF(x - s, y)]))
        elif c == R.CHEST:
            p.drawRect(QRectF(x - 4.5, y - 4.5, 9, 9))
        elif c == R.REAGENT:
            p.drawPolygon(QPolygonF([QPointF(x, y - 5), QPointF(x + 4.5, y + 4), QPointF(x - 4.5, y + 4)]))
        elif c == R.PORTAL:
            p.setBrush(Qt.BrushStyle.NoBrush); p.setPen(QPen(col, 2.2))
            p.drawEllipse(QPointF(x, y), 6, 6)
        elif c == R.QUEST:
            self._star(p, x, y, 8, col)
        elif c == R.ALLY:
            self._arrow(p, x, y, v.screen_heading(e.yaw or 0.0), 8, col)
        else:
            r = 4.0 if c in (R.MOB, R.INTERACT) else 4.5
            p.drawEllipse(QPointF(x, y), r, r)
        if hi:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(theme.TEXT), 1.6, Qt.PenStyle.DashLine))
            p.drawEllipse(QPointF(x, y), 12, 12)
            p.setPen(QColor(theme.TEXT))
            p.drawText(QPointF(x + 14, y + 4), e.name)

    def _player(self, p: QPainter, v: R.RadarView):
        cur = self._current() or (0, 0, 0)
        self._arrow(p, v.cx, v.cy, v.screen_heading(cur[2]), 11, QColor(COLORS[R.PLAYER]))

    @staticmethod
    def _arrow(p: QPainter, x: float, y: float, ang: float, s: float, col: QColor):
        pts = [(0, -s), (s * 0.62, s * 0.7), (0, s * 0.3), (-s * 0.62, s * 0.7)]
        c, sn = math.cos(ang), math.sin(ang)
        poly = QPolygonF([QPointF(x + px * c - py * sn, y + px * sn + py * c) for px, py in pts])
        p.setPen(QPen(QColor("#000000"), 1)); p.setBrush(QBrush(col))
        p.drawPolygon(poly)

    @staticmethod
    def _star(p: QPainter, x: float, y: float, r: float, col: QColor):
        path = QPainterPath()
        for i in range(10):
            rr = r if i % 2 == 0 else r * 0.45
            a = -math.pi / 2 + i * math.pi / 5
            pt = QPointF(x + rr * math.cos(a), y + rr * math.sin(a))
            path.moveTo(pt) if i == 0 else path.lineTo(pt)
        path.closeSubpath()
        p.setPen(QPen(QColor("#000000"), 1)); p.setBrush(QBrush(col))
        p.drawPath(path)

    def _edge_arrow(self, p: QPainter, v: R.RadarView, sx: float, sy: float, color: str):
        ang = math.atan2(sx - v.cx, -(sy - v.cy))
        rad = min(self.width(), self.height()) / 2 - 14
        self._arrow(p, v.cx + rad * math.sin(ang), v.cy - rad * math.cos(ang), ang, 8, QColor(color))

    def _legend(self, p: QPainter, h: int):
        font = QFont(self.font()); font.setPointSizeF(max(7.0, font.pointSizeF() - 1.5)); p.setFont(font)
        fm = p.fontMetrics()
        items = [c for c in LEGEND if c in self.visible_cats or c == R.PLAYER]
        row_h = fm.height() + 2
        box_w = max(fm.horizontalAdvance(category_label(c)) for c in items) + 30
        top = h - 8 - row_h * len(items) - 6
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(0, 0, 0, 120))
        p.drawRoundedRect(QRectF(8, top, box_w, row_h * len(items) + 6), 6, 6)
        for i, c in enumerate(items):
            y = top + 3 + i * row_h + row_h / 2
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(COLORS[c]))
            p.drawEllipse(QPointF(18, y), 4, 4)
            p.setPen(QColor(theme.TEXT_MUTED))
            p.drawText(QPointF(28, y + fm.ascent() / 2 - 1), category_label(c))


class RadarPage(Page):
    def __init__(self, ctl):
        super().__init__(t("page.radar.title"), t("page.radar.subtitle"))
        self.ctl = ctl
        self._snap: dict = {}
        self._player: R.RadarEntity | None = None
        self._all: list[R.RadarEntity] = []
        self._rows: list[R.RadarEntity] = []
        self._polls = 0
        self._pending_since = 0.0
        self._table_at = 0.0
        self._selected = ""

        body = QHBoxLayout(); body.setSpacing(14)
        self.canvas = RadarCanvas()
        body.addWidget(self.canvas, 3)

        side = QVBoxLayout(); side.setSpacing(8)
        fc, fl = card(t("radar.scanner"))
        row = QHBoxLayout(); row.setSpacing(8)
        self.filter = QComboBox()
        for key in ("", "reagent", "chest", "mob", "npc", "portal"):
            self.filter.addItem(str(t(f"radar.filter.{key or 'all'}")), key)
        self.search = QLineEdit(); self.search.setPlaceholderText(str(t("radar.search_ph")))
        self.search.setClearButtonEnabled(True)
        row.addWidget(self.filter); row.addWidget(self.search, 1)
        fl.addLayout(row)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels([str(t("radar.col.name")), str(t("radar.col.category")),
                                              str(t("radar.col.dist"))])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        fl.addWidget(self.table, 1)
        acts_w = QWidget(); acts_w.setObjectName("Bare")
        acts = FlowLayout(acts_w, hspacing=8, vspacing=8)              # wraps instead of squeezing the labels
        acts.setContentsMargins(0, 0, 0, 0)
        self.tp_btn = button(t("radar.tp"), "teleport", primary=True)
        self.cam_btn = button(t("radar.freecam"), "camera")
        acts.addWidget(self.tp_btn); acts.addWidget(self.cam_btn)
        fl.addWidget(acts_w)
        opts = QHBoxLayout(); opts.setSpacing(10)
        self.rotate = QCheckBox(str(t("radar.rotate")))
        self.zoom_label = QLabel(); self.zoom_label.setObjectName("PageSub")
        opts.addWidget(self.rotate); opts.addStretch(1); opts.addWidget(self.zoom_label)
        fl.addLayout(opts)
        self.status = QLabel(); self.status.setObjectName("PageSub"); self.status.setWordWrap(True)
        fl.addWidget(self.status)
        side.addWidget(fc, 1)
        holder = QWidget(); holder.setLayout(side); holder.setMinimumWidth(300); holder.setMaximumWidth(460)
        self.scanner_panel = holder
        body.addWidget(holder, 2)
        self.root.addLayout(body, 1)

        self._paint = QTimer(self); self._paint.setInterval(PAINT_MS); self._paint.timeout.connect(self._tick_paint)
        self._poll = QTimer(self); self._poll.setInterval(POLL_MS); self._poll.timeout.connect(self._tick_poll)
        self._sticky = QTimer(self); self._sticky.setSingleShot(True); self._sticky.setInterval(4000)
        self._sticky.timeout.connect(lambda: self.status.setProperty("sticky", False))   # owned: dies with the page

        ctl.radar_changed.connect(self._on_snapshot)
        ctl.radar_action.connect(self._on_action)
        self.filter.currentIndexChanged.connect(lambda _=0: self._refilter(force=True))
        self.search.textChanged.connect(lambda _="": self._refilter(force=True))
        self.rotate.toggled.connect(self._on_rotate)
        self.table.itemSelectionChanged.connect(self._on_row_selected)
        self.table.cellDoubleClicked.connect(lambda r, _c: self._teleport(self._row_entity(r)))
        self.table.customContextMenuRequested.connect(self._table_menu)
        self.canvas.entity_clicked.connect(self._select)
        self.canvas.entity_activated.connect(lambda eid: self._teleport(self._by_id(eid)))
        self.canvas.context_requested.connect(lambda eid, gp: self._menu(self._by_id(eid), gp))
        self.tp_btn.clicked.connect(lambda: self._teleport(self._by_id(self._selected)))
        self.cam_btn.clicked.connect(lambda: self._freecam(self._by_id(self._selected)))
        self._update_buttons()
        self._update_zoom_label()

    # ---- lifecycle: only poll / paint while visible ----
    def showEvent(self, e):
        super().showEvent(e)
        self._polls = 0
        self._pending_since = 0.0
        self._tick_poll()
        self._poll.start(); self._paint.start()

    def hideEvent(self, e):
        self._poll.stop(); self._paint.stop()
        super().hideEvent(e)

    def _tick_paint(self):
        self.canvas.update()
        self._update_zoom_label()

    def _tick_poll(self):
        now = time.monotonic()
        if self._pending_since and now - self._pending_since < REPLY_TIMEOUT_S:
            return
        full = self._polls % FULL_SCAN_EVERY == 0
        self._polls += 1
        self._pending_since = now
        self.ctl.request_radar(full)

    # ---- data ----
    def _on_snapshot(self, snap: dict):
        try:                                      # slot: a malformed snapshot must never take the app down
            self._apply_snapshot(snap)
        except Exception as e:
            from loguru import logger
            logger.debug(f"radar: bad snapshot: {type(e).__name__}: {e}")
            self._apply_snapshot({"ok": False, "code": "error"})

    def _apply_snapshot(self, snap: dict):
        self._pending_since = 0.0
        self._snap = snap
        if not snap.get("ok"):
            self._player = None
            self._all = []
            self.canvas.set_snapshot(None, [])
            self.status.setText(str(t("radar.no_client" if snap.get("code") == "no_client" else "radar.read_error")))
            self._refilter(force=True)
            return
        self._player = R.RadarEntity.from_dict(snap["player"])
        ents = [R.RadarEntity.from_dict(d) for d in snap.get("allies") or []]
        if snap.get("quest"):
            ents.append(R.RadarEntity.from_dict(snap["quest"]))
        ents += [R.RadarEntity.from_dict(d) for d in snap.get("entities") or []]
        self._all = ents
        self.canvas.set_snapshot(self._player, ents)
        if not self.status.property("sticky"):
            self.status.setText(str(t("radar.count", n=len(snap.get("entities") or []), zone=snap.get("zone", ""))))
        self._refilter()

    def _origin(self):
        p = self._player
        return (p.x, p.y, p.z) if p else None

    def _refilter(self, force: bool = False):
        now = time.monotonic()
        if not force and now - self._table_at < TABLE_REFRESH_S:
            return
        self._table_at = now
        key = self.filter.currentData() or ""
        self.canvas.visible_cats = set(R.FILTERS.get(key, R.CATEGORIES)) | {R.PLAYER, R.ALLY, R.QUEST}
        self._rows = R.filter_entities(self._all, category=key, query=self.search.text(), origin=self._origin())
        sel = self._selected
        self.table.blockSignals(True)
        bar = self.table.verticalScrollBar().value()
        self.table.setRowCount(len(self._rows))
        for i, e in enumerate(self._rows):
            dist = f"{e.dist:,.0f}" if e.dist is not None else "-"
            for col, text in enumerate((e.name, category_label(e.category), dist)):
                item = self.table.item(i, col)
                if item is None:
                    item = QTableWidgetItem()
                    self.table.setItem(i, col, item)
                item.setText(text)
                if col == 1:
                    item.setForeground(QColor(COLORS.get(e.category, theme.TEXT)))
                if col == 2:
                    item.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
        idx = next((i for i, e in enumerate(self._rows) if e.id == sel), -1)
        if idx >= 0:
            self.table.selectRow(idx)
        else:
            self.table.clearSelection()
        self.table.verticalScrollBar().setValue(bar)
        self.table.blockSignals(False)
        self._update_buttons()

    def _by_id(self, eid: str) -> R.RadarEntity | None:
        return next((e for e in self._all if e.id == eid), None) if eid else None

    def _row_entity(self, row: int) -> R.RadarEntity | None:
        return self._rows[row] if 0 <= row < len(self._rows) else None

    # ---- selection / actions ----
    def _select(self, eid: str):
        self._selected = eid
        self.canvas.highlight = eid
        self._refilter(force=True)

    def _on_row_selected(self):
        rows = self.table.selectionModel().selectedRows()
        e = self._row_entity(rows[0].row()) if rows else None
        self._selected = e.id if e else ""
        self.canvas.highlight = self._selected
        self._update_buttons()

    def _update_buttons(self):
        e = self._by_id(self._selected)
        actionable = e is not None and e.category != R.PLAYER
        self.tp_btn.setEnabled(actionable)
        self.cam_btn.setEnabled(actionable)

    def _on_rotate(self, on: bool):
        self.canvas.rotate = bool(on)
        self.canvas.update()

    def _update_zoom_label(self):
        self.zoom_label.setText(str(t("radar.zoom", n=self.canvas.zoom + 1, total=len(R.ZOOM_LEVELS))))

    def _menu(self, e: R.RadarEntity | None, global_pos):
        if e is None or e.category == R.PLAYER:
            return
        self._select(e.id)
        m = QMenu(self)
        m.addAction(str(t("radar.tp")), lambda: self._teleport(e))
        m.addAction(str(t("radar.freecam")), lambda: self._freecam(e))
        m.popup(global_pos)
        return m

    def _table_menu(self, pos):
        e = self._row_entity(self.table.rowAt(pos.y()))
        return self._menu(e, self.table.viewport().mapToGlobal(pos))

    def _teleport(self, e: R.RadarEntity | None):
        if e is None or e.category == R.PLAYER:
            return
        code = R.teleport_guard(e, current_zone=self._snap.get("zone", ""), in_combat=False, player_pos=self._origin())
        if code != "ok":                                  # cheap pre-check; the backend re-checks with fresh state
            self._on_action({"action": "teleport", "code": code, "name": e.name})
            return
        self.ctl.radar_teleport(e.to_dict())

    def _freecam(self, e: R.RadarEntity | None):
        if e is None or e.category == R.PLAYER:
            return
        self.ctl.radar_freecam(e.to_dict())

    def _on_action(self, d: dict):
        code = str(d.get("code") or "error")
        key = f"radar.msg.{d.get('action', 'teleport')}_ok" if code == "ok" else f"radar.msg.{code}"
        self.status.setText(str(t(key, name=d.get("name", ""))))
        self.status.setProperty("sticky", True)
        self._sticky.start()

    def layout_keys(self) -> dict:
        return {"canvas": self.canvas, "entity_scanner": self.table, "teleport": self.tp_btn}

    def exports(self) -> dict:
        return {"canvas": self.canvas, "table": self.table}
