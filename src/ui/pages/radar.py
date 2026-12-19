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
from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFrame, QHBoxLayout, QHeaderView, QLabel,
                             QLineEdit, QMenu, QScrollArea, QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout,
                             QWidget)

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
    R.PLAYER: "#ECEEF2", R.ALLY: "#38BDF8", R.OTHER_PLAYER: "#E879F9", R.MOB: "#F25F5C", R.BOSS: "#FF3B8D",
    R.NPC: "#F0B429", R.REAGENT: "#3DD68C", R.CHEST: "#E8A33C", R.PORTAL: "#A78BFA", R.INTERACT: "#7DD3FC",
    R.QUEST: "#FDE047",
}
LEGEND = (R.PLAYER, R.ALLY, R.OTHER_PLAYER, R.MOB, R.BOSS, R.NPC, R.REAGENT, R.CHEST, R.PORTAL, R.INTERACT, R.QUEST)
MODES = ("2d", "3d")


def category_label(cat: str) -> str:
    return str(t(f"radar.cat.{cat}"))


def entity_label(e) -> str:
    """Name shown for an entity; wizards of other players carry no readable name (category label instead)."""
    if e is None:
        return ""
    return e.name or category_label(e.category)


def social_toggles(ctl) -> tuple[bool, bool]:
    """(show Other clients, show Other players) - GUI-only settings shared by the Radar page and the Mini-Map."""
    return (ctl.setting("radar_show_clients", True) is not False, ctl.setting("radar_show_players", True) is not False)


class RadarCanvas(QWidget):
    """The 2D map. Interactive (Radar page): left-drag pans freely (the view stops following the player), wheel zooms
    (on the cursor while panned), double click on empty map / Home / C recenters. `compact` (Mini-Map overlay): no
    legend, no ring labels, no interaction - always follows the player - and a translucent high-contrast background."""
    entity_clicked = pyqtSignal(str)
    entity_activated = pyqtSignal(str)
    context_requested = pyqtSignal(str, object)          # entity id, global QPoint
    pan_changed = pyqtSignal(bool)                       # True = free pan (no longer following the player)

    def __init__(self, compact: bool = False):
        super().__init__()
        self.compact = compact
        self.setMinimumSize(*((100, 100) if compact else (280, 280)))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(not compact)
        if not compact:
            self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)   # Home / C recenter while the map has focus
        self.zoom = R.DEFAULT_ZOOM
        self.rotate = False
        self.highlight = ""
        self.player: R.RadarEntity | None = None
        self.entities: list[R.RadarEntity] = []          # allies + quest + zone entities
        self.visible_cats: set[str] = set(R.CATEGORIES)
        self.pan = R.PanState()
        self._press = None                               # (press pos, entity id under it, view at press)
        self._dragging = False
        self._from = self._to = None                     # (x, y, yaw) interpolation endpoints
        self._t0, self._dt = 0.0, POLL_MS / 1000
        self._hover = ""
        self.orbit_info: dict | None = None             # v1.1.3: Spectator orbit circle + camera (RadarSnapshot.orbit)
        self.bg_opacity = 1.0                            # v1.2.5 compact (Mini-Map): background / border / rings 0..1

    # ---- pan ----
    @property
    def panned(self) -> bool:
        return not self.pan.follow

    def recenter(self):
        """Back to following the player (drops the free-pan offset)."""
        was = self.panned
        self.pan.recenter()
        if was:
            self.pan_changed.emit(False)
        self.update()

    def pan_by(self, dx: float, dy: float, base: R.RadarView | None = None):
        """Move the map by (dx, dy) pixels relative to `base` (the view when the drag started)."""
        self.pan.center = R.drag_center(base or self.view(), dx, dy)
        if self.pan.follow:
            self.pan.follow = False
            self.pan_changed.emit(True)
        self.update()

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
        return R.pan_view(self.width() / 2, self.height() / 2, self.zoom, self.pan, self._current(), self.rotate)

    def player_screen(self, v: R.RadarView | None = None) -> tuple[float, float]:
        v = v or self.view()
        cur = self._current()
        return v.to_screen(cur[0], cur[1]) if cur else (v.cx, v.cy)

    def shown(self) -> list[R.RadarEntity]:
        return [e for e in self.entities if e.category in self.visible_cats or e.id == self.highlight]

    # ---- input ----
    def wheelEvent(self, e):
        if self.compact:
            e.ignore()
            return
        new = R.zoom_step(self.zoom, e.angleDelta().y())
        if new != self.zoom and self.panned:               # keep the world point under the cursor in place
            pos = e.position()
            self.pan.center = R.zoom_center(self.view(), R.ZOOM_LEVELS[new], pos.x(), pos.y())
        self.zoom = new                                    # following: zoom stays centred on the player
        self.update()

    def _hit(self, pos) -> str:
        e = R.pick(self.shown(), self.view(), pos.x(), pos.y())
        return e.id if e else ""

    def mousePressEvent(self, e):
        if self.compact:
            e.ignore()
            return
        eid = self._hit(e.position())
        if e.button() == Qt.MouseButton.RightButton and eid:
            self.context_requested.emit(eid, e.globalPosition().toPoint())
        elif e.button() == Qt.MouseButton.LeftButton:
            self._press = (e.position(), eid, self.view())  # click (select) or drag (pan): decided on move/release
            self._dragging = False

    def mouseReleaseEvent(self, e):
        if self.compact:
            e.ignore()                                     # the overlay window handles its own drag
            return
        if e.button() != Qt.MouseButton.LeftButton or self._press is None:
            return
        _p0, eid, _v0 = self._press
        self._press = None
        if self._dragging:
            self._dragging = False
            self.unsetCursor()
        elif eid:
            self.entity_clicked.emit(eid)

    def mouseDoubleClickEvent(self, e):
        if self.compact:
            e.ignore()
            return
        if e.button() != Qt.MouseButton.LeftButton:
            return
        eid = self._hit(e.position())
        if eid:
            self.entity_activated.emit(eid)
        else:
            self.recenter()

    def keyPressEvent(self, e):
        if not self.compact and e.key() in (Qt.Key.Key_Home, Qt.Key.Key_C):
            self.recenter()
            return
        super().keyPressEvent(e)

    def mouseMoveEvent(self, e):
        if self.compact:
            e.ignore()
            return
        if self._press is not None and e.buttons() & Qt.MouseButton.LeftButton:
            p0, _eid, v0 = self._press
            d = e.position() - p0
            if not self._dragging and math.hypot(d.x(), d.y()) >= R.DRAG_THRESHOLD_PX:
                self._dragging = True
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            if self._dragging:
                self.pan_by(d.x(), d.y(), v0)
                return
        eid = self._hit(e.position())
        if eid != self._hover:
            self._hover = eid
            ent = next((x for x in self.entities if x.id == eid), None)
            self.setToolTip(f"{entity_label(ent)} · {category_label(ent.category)}" if ent else "")

    # ---- painting ----
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        if self.compact:
            from src import overlay_prefs as OP
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)   # v1.3.0: over the game the whole
            p.fillRect(self.rect(), Qt.GlobalColor.transparent)                    # canvas is wiped first: no dot / N /
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)  # name of a past frame stays
            a = OP.minimap_bg_alphas(self.bg_opacity)       # v1.2.5: 0 % = no square, no border (dots only)
            if a["fill"] or a["border"]:
                p.setPen(QPen(QColor(255, 255, 255, a["border"]), 1) if a["border"] else Qt.PenStyle.NoPen)
                p.setBrush(QColor(8, 10, 14, a["fill"]) if a["fill"] else Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 8, 8)
        else:
            p.fillRect(self.rect(), QColor(theme.INPUT_BG))
        v = self.view()
        self._grid(p, v, w, h)
        if self.player is None:
            if not self.compact:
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
        self._orbit_overlay(p, v)
        self._player(p, v)
        if not self.compact:
            self._legend(p, h)
            if self.panned:
                self._pan_badge(p, w)
        p.end()

    def _pan_badge(self, p: QPainter, w: int):
        """Discreet 'free pan' pill top-left: the map is no longer following the wizard."""
        font = QFont(self.font()); font.setPointSizeF(max(7.0, font.pointSizeF() - 1.0)); p.setFont(font)
        text = str(t("radar.pan_free"))
        fm = p.fontMetrics()
        tw = min(fm.horizontalAdvance(text), w - 40)
        rect = QRectF(8, 8, tw + 18, fm.height() + 8)
        p.setPen(QPen(QColor(theme.ACCENT), 1)); p.setBrush(QColor(0, 0, 0, 150))
        p.drawRoundedRect(rect, 6, 6)
        p.setPen(QColor(theme.TEXT))
        p.drawText(rect.adjusted(9, 0, -9, 0), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                   fm.elidedText(text, Qt.TextElideMode.ElideRight, int(tw)))

    def _grid(self, p: QPainter, v: R.RadarView, w: int, h: int):
        """Distance rings and cross-hair around the PLAYER (wherever the pan put it on screen). Compact (Mini-Map): rings
        fade with the background opacity; at 0 % only the N marker is drawn, outlined so it reads over the game."""
        if self.compact:
            from src import overlay_prefs as OP
            ga = OP.minimap_bg_alphas(self.bg_opacity)["grid"]
            if not ga:
                if not self.rotate:
                    self._outlined_text(p, QRectF(w / 2 - 10, 2, 20, 14), "N")
                return
            border = QColor(255, 255, 255, ga)
        else:
            border = QColor(theme.CARD_BORDER)
        p.setPen(QPen(border, 1))
        step = self._ring_step(v.scale)
        r_px = step * v.scale
        px, py = self.player_screen(v)
        font = QFont(self.font()); font.setPointSizeF(max(7.0, font.pointSizeF() - 1.5)); p.setFont(font)
        far = max(math.hypot(px - cx, py - cy) for cx, cy in ((0, 0), (w, 0), (0, h), (w, h)))
        near = math.hypot(px - min(max(px, 0), w), py - min(max(py, 0), h))     # 0 while the player is on screen
        first = max(1, int(near / max(r_px, 1)))
        for i in range(first, min(first + 60, int(far / max(r_px, 1)) + 2)):  # only rings that can cross the view
            rr = r_px * i
            p.drawEllipse(QPointF(px, py), rr, rr)
            if i <= 3 and not self.compact:
                p.setPen(QColor(theme.TEXT_FAINT))
                p.drawText(QPointF(px + 4, py - rr - 2), R.ring_label(step * i))
                p.setPen(QPen(border, 1))
        if 0 <= px <= w:
            p.drawLine(QPointF(px, 0), QPointF(px, h))
        if 0 <= py <= h:
            p.drawLine(QPointF(0, py), QPointF(w, py))
        if not self.rotate:                                          # north marker
            p.setPen(QColor(theme.TEXT_MUTED) if not self.compact else QColor(255, 255, 255, 160))
            p.drawText(QRectF(w / 2 - 10, 2, 20, 14), Qt.AlignmentFlag.AlignCenter, "N")

    def _outlined_text(self, p: QPainter, rect: QRectF, text: str):
        """White text with a dark 1 px outline: readable over any part of the game without a background."""
        font = QFont(self.font()); font.setPointSizeF(max(7.0, font.pointSizeF() - 0.5)); font.setBold(True)
        p.setFont(font)
        p.setPen(QColor(0, 0, 0, 220))
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            p.drawText(rect.translated(dx, dy), Qt.AlignmentFlag.AlignCenter, text)
        p.setPen(QColor(255, 255, 255, 235))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    @staticmethod
    def _ring_step(scale: float) -> float:
        return R.ring_step(scale)

    def _orbit_overlay(self, p: QPainter, v: R.RadarView):
        """v1.1.3: Spectator orbit running -> dashed orbit circle around the duel centre + the camera position."""
        o = self.orbit_info
        if not o:
            return
        try:
            cx, cy = v.to_screen(float(o["cx"]), float(o["cy"]))
            kx, ky = v.to_screen(float(o["x"]), float(o["y"]))
            r = float(o["radius"]) * v.scale
        except (KeyError, TypeError, ValueError):
            return
        col = QColor(theme.ACCENT)
        col.setAlpha(200)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(col, 1.4, Qt.PenStyle.DashLine))
        if r >= 2.0:
            p.drawEllipse(QPointF(cx, cy), r, r)
        p.drawLine(QPointF(kx, ky), QPointF(cx, cy))
        p.setPen(QPen(QColor("#000000"), 1)); p.setBrush(col)
        p.drawRoundedRect(QRectF(kx - 5, ky - 4, 10, 8), 2, 2)          # small camera body
        p.drawPolygon(QPolygonF([QPointF(kx + 5, ky - 3), QPointF(kx + 9, ky - 5), QPointF(kx + 9, ky + 5),
                                 QPointF(kx + 5, ky + 3)]))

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
        elif c == R.OTHER_PLAYER:
            self._other_player(p, x, y, 6, col)
        else:
            r = 4.0 if c in (R.MOB, R.INTERACT) else 4.5
            p.drawEllipse(QPointF(x, y), r, r)
        if hi:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(theme.TEXT), 1.6, Qt.PenStyle.DashLine))
            p.drawEllipse(QPointF(x, y), 12, 12)
            p.setPen(QColor(theme.TEXT))
            p.drawText(QPointF(x + 14, y + 4), entity_label(e))

    @staticmethod
    def _other_player(p: QPainter, x: float, y: float, s: float, col: QColor):
        """Hollow diamond with a dot: another person's wizard (no facing read, so no arrow)."""
        p.setBrush(Qt.BrushStyle.NoBrush); p.setPen(QPen(col, 2.2))
        p.drawPolygon(QPolygonF([QPointF(x, y - s), QPointF(x + s, y), QPointF(x, y + s), QPointF(x - s, y)]))
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(col))
        p.drawEllipse(QPointF(x, y), 1.8, 1.8)

    def _player(self, p: QPainter, v: R.RadarView):
        cur = self._current() or (0, 0, 0)
        px, py = self.player_screen(v)
        if -11 <= px <= self.width() + 11 and -11 <= py <= self.height() + 11:
            self._arrow(p, px, py, v.screen_heading(cur[2]), 11, QColor(COLORS[R.PLAYER]))
        else:                                                    # panned away: point back towards the wizard
            self._edge_arrow(p, v, px, py, COLORS[R.PLAYER])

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


class _SideScroll(QScrollArea):
    MIN_W = 300
    """Vertical-only scroll area of the scanner column: it asks for its content's minimum width plus the vertical
    scroll bar, so the bar appearing on a short window never pushes the content 1 px into a horizontal scroll."""

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        w = self.widget()
        if w is not None:
            need = w.minimumSizeHint().width() + self.verticalScrollBar().sizeHint().width() + 2 * self.frameWidth()
            hint.setWidth(max(hint.width(), need, self.MIN_W))
        return hint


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
        from PyQt6.QtWidgets import QStackedWidget
        from src.ui.radar3d_view import Radar3DCanvas
        from src.ui.widgets.common import Segmented
        self.canvas = RadarCanvas()                      # 2D map (also the Mini-Map's drawing code)
        self.canvas3d = Radar3DCanvas()                  # v1.1.2: in-app 3D view, same feed / snapshots
        self.canvas_stack = QStackedWidget()
        self.canvas_stack.addWidget(self.canvas); self.canvas_stack.addWidget(self.canvas3d)
        self.canvas_stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        mode = str(ctl.setting("radar_mode", "2d") or "2d")
        self.mode = mode if mode in MODES else "2d"
        self.mode_switch = Segmented([("2d", str(t("radar.mode_2d"))), ("3d", str(t("radar.mode_3d")))], self.mode)
        self.mode_switch.setToolTip(str(t("radar.mode_tip")))
        left = QVBoxLayout(); left.setSpacing(6)
        mrow = QHBoxLayout(); mrow.setSpacing(8)
        mrow.addWidget(self.mode_switch)
        self.mode_hint = QLabel(str(t("radar3d.controls"))); self.mode_hint.setObjectName("Hint")
        self.mode_hint.setWordWrap(True)
        mrow.addWidget(self.mode_hint, 1)
        left.addLayout(mrow)
        left.addWidget(self.canvas_stack, 1)
        body.addLayout(left, 3)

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
        opts_w = QWidget(); opts_w.setObjectName("Bare")
        opts = FlowLayout(opts_w, hspacing=10, vspacing=6); opts.setContentsMargins(0, 0, 0, 0)
        self.rotate = QCheckBox(str(t("radar.rotate")))
        self.recenter_btn = button(t("radar.recenter"), "locate")
        self.recenter_btn.setToolTip(str(t("radar.recenter_tip")))
        self.zoom_label = QLabel(); self.zoom_label.setObjectName("PageSub")
        opts.addWidget(self.rotate); opts.addWidget(self.recenter_btn); opts.addWidget(self.zoom_label)
        fl.addWidget(opts_w)
        soc_w = QWidget(); soc_w.setObjectName("Bare")
        soc = FlowLayout(soc_w, hspacing=10, vspacing=6); soc.setContentsMargins(0, 0, 0, 0)
        self.show_clients = QCheckBox(str(t("radar.show_clients")))
        self.show_clients.setToolTip(str(t("radar.show_clients_tip")))
        self.show_players = QCheckBox(str(t("radar.show_players")))
        self.show_players.setToolTip(str(t("radar.show_players_tip")))
        self.outlines = QCheckBox(str(t("radar3d.outlines")))
        self.outlines.setToolTip(str(t("radar3d.outlines_tip")))
        soc.addWidget(self.show_clients); soc.addWidget(self.show_players); soc.addWidget(self.outlines)
        fl.addWidget(soc_w)
        self.status = QLabel(); self.status.setObjectName("PageSub"); self.status.setWordWrap(True)
        fl.addWidget(self.status)
        side.addWidget(fc, 1)
        mc, ml = card(t("minimap.title"))
        from src.ui.widgets.minimap_controls import MinimapControls
        self.minimap = MinimapControls(ctl)
        ml.addWidget(self.minimap)
        self.minimap_card = mc
        side.addWidget(mc)
        inner = QWidget(); inner.setObjectName("Bare"); inner.setLayout(side)
        side.setContentsMargins(0, 0, 4, 0)
        holder = _SideScroll(); holder.setWidget(inner); holder.setWidgetResizable(True)   # short windows: scroll, never clip
        holder.setFrameShape(QFrame.Shape.NoFrame)
        holder.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        holder.setMaximumWidth(460)                                   # minimum: _SideScroll.minimumSizeHint
        self.scanner_panel = holder
        body.addWidget(holder, 2)
        self.root.addLayout(body, 1)

        self._paint = QTimer(self); self._paint.setInterval(PAINT_MS); self._paint.timeout.connect(self._tick_paint)
        self.feed = ctl.radar_feed()                     # shared with the Mini-Map overlay
        self._sticky = QTimer(self); self._sticky.setSingleShot(True); self._sticky.setInterval(4000)
        self._sticky.timeout.connect(lambda: self.status.setProperty("sticky", False))   # owned: dies with the page

        ctl.radar_changed.connect(self._on_snapshot)
        ctl.radar_action.connect(self._on_action)
        if hasattr(ctl, "orbit_cam_changed"):            # v1.2.5: Combat Cam circle, throttled push (<= 20 Hz)
            ctl.orbit_cam_changed.connect(self._on_orbit_cam)
        self.filter.currentIndexChanged.connect(lambda _=0: self._refilter(force=True))
        self.search.textChanged.connect(lambda _="": self._refilter(force=True))
        self.rotate.toggled.connect(self._on_rotate)
        self.table.itemSelectionChanged.connect(self._on_row_selected)
        self.table.cellDoubleClicked.connect(lambda r, _c: self._teleport(self._row_entity(r)))
        self.table.customContextMenuRequested.connect(self._table_menu)
        for cv in (self.canvas, self.canvas3d):
            cv.entity_clicked.connect(self._select)
            cv.entity_activated.connect(lambda eid: self._teleport(self._by_id(eid)))
            cv.context_requested.connect(lambda eid, gp: self._menu(self._by_id(eid), gp))
            cv.pan_changed.connect(lambda panned, c=cv: self._on_pan(panned) if c is self.active_canvas() else None)
        self.tp_btn.clicked.connect(lambda: self._teleport(self._by_id(self._selected)))
        self.cam_btn.clicked.connect(lambda: self._freecam(self._by_id(self._selected)))
        self.recenter_btn.clicked.connect(lambda _=False: self.active_canvas().recenter())
        self.mode_switch.changed.connect(self.set_mode)
        self.show_clients.toggled.connect(lambda on: ctl.save_local_setting("radar_show_clients", bool(on)))
        self.show_players.toggled.connect(lambda on: ctl.save_local_setting("radar_show_players", bool(on)))
        self.outlines.toggled.connect(self._on_outlines)
        ctl.settings_changed.connect(self._on_settings)
        self._load_toggles()
        self.set_mode(self.mode, save=False)
        self._update_buttons()
        self._update_zoom_label()

    # ---- 2D / 3D (v1.1.2) ----
    def active_canvas(self) -> RadarCanvas:
        return self.canvas3d if self.mode == "3d" else self.canvas

    def set_mode(self, mode: str, save: bool = True):
        mode = mode if mode in MODES else "2d"
        self.mode = mode
        self.mode_switch.set_value(mode)
        self.canvas_stack.setCurrentWidget(self.active_canvas())
        self.mode_hint.setText(str(t("radar3d.controls" if mode == "3d" else "radar.controls_2d")))
        self.outlines.setVisible(mode == "3d")
        self.rotate.setText(str(t("radar3d.follow_heading" if mode == "3d" else "radar.rotate")))
        self.rotate.blockSignals(True); self.rotate.setChecked(self.active_canvas().rotate); self.rotate.blockSignals(False)
        self._on_pan(self.active_canvas().panned)
        self.active_canvas().update()
        if save and self.ctl.setting("radar_mode", "2d") != mode:
            self.ctl.save_local_setting("radar_mode", mode)

    def _on_outlines(self, on: bool):
        self.canvas3d.show_outlines = bool(on)
        self.canvas3d.update()
        if (self.ctl.setting("radar3d_outlines", True) is not False) != bool(on):
            self.ctl.save_local_setting("radar3d_outlines", bool(on))

    def _load_toggles(self):
        clients, players = social_toggles(self.ctl)
        outlines = self.ctl.setting("radar3d_outlines", True) is not False
        for w, v in ((self.show_clients, clients), (self.show_players, players), (self.outlines, outlines)):
            w.blockSignals(True); w.setChecked(v); w.blockSignals(False)
        self.canvas3d.show_outlines = outlines

    def _on_settings(self, ch: dict):
        if {"radar_show_clients", "radar_show_players", "radar3d_outlines"} & set(ch):
            self._load_toggles()
            self._refilter(force=True)
        if "radar_mode" in ch and ch["radar_mode"] != self.mode:
            self.set_mode(str(ch["radar_mode"]), save=False)

    # ---- lifecycle: only poll / paint while visible (the overlay keeps the shared feed alive on its own) ----
    def showEvent(self, e):
        super().showEvent(e)
        self.feed.acquire("radar_page")
        self._paint.start()

    def hideEvent(self, e):
        self.feed.release("radar_page")
        self._paint.stop()
        super().hideEvent(e)

    def _tick_paint(self):
        self.active_canvas().update()
        self._update_zoom_label()

    def _tick_poll(self):
        self.feed.tick()

    def _on_pan(self, panned: bool):
        self.recenter_btn.setEnabled(bool(panned))

    # ---- data ----
    def _on_orbit_cam(self, info: dict):
        """v1.2.5: the paint timer redraws; this only swaps the circle data ({} = camera released)."""
        if self._player is None:
            return
        self.canvas.orbit_info = self.canvas3d.orbit_info = info if isinstance(info, dict) and info.get("on") else None

    def _on_snapshot(self, snap: dict):
        try:                                      # slot: a malformed snapshot must never take the app down
            self._apply_snapshot(snap)
        except Exception as e:
            from loguru import logger
            logger.debug(f"radar: bad snapshot: {type(e).__name__}: {e}")
            self._apply_snapshot({"ok": False, "code": "error"})

    def _apply_snapshot(self, snap: dict):
        self._snap = snap
        if not snap.get("ok"):
            self._player = None
            self._all = []
            self.canvas.set_snapshot(None, [])
            self.canvas3d.set_snapshot(None, [])
            self.canvas.orbit_info = self.canvas3d.orbit_info = None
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
        self.canvas3d.set_snapshot(self._player, ents)
        self.canvas.orbit_info = self.canvas3d.orbit_info = R.merge_orbit_info(self.canvas.orbit_info, snap.get("orbit"))
        self.canvas3d.zone = str(snap.get("zone") or "")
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
        clients, players = social_toggles(self.ctl)
        cats = R.visible_categories(key, show_clients=clients, show_players=players)
        self.canvas.visible_cats = self.canvas3d.visible_cats = cats
        self._rows = R.filter_entities(self._all, category=key, query=self.search.text(), origin=self._origin(),
                                       visible=cats)
        sel = self._selected
        self.table.blockSignals(True)
        bar = self.table.verticalScrollBar().value()
        self.table.setRowCount(len(self._rows))
        for i, e in enumerate(self._rows):
            dist = f"{e.dist:,.0f}" if e.dist is not None else "-"
            for col, text in enumerate((entity_label(e), category_label(e.category), dist)):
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
        self.canvas.highlight = self.canvas3d.highlight = eid
        self._refilter(force=True)

    def _on_row_selected(self):
        rows = self.table.selectionModel().selectedRows()
        e = self._row_entity(rows[0].row()) if rows else None
        self._selected = e.id if e else ""
        self.canvas.highlight = self.canvas3d.highlight = self._selected
        self._update_buttons()

    def _update_buttons(self):
        e = self._by_id(self._selected)
        actionable = e is not None and e.category != R.PLAYER
        self.tp_btn.setEnabled(actionable)
        self.cam_btn.setEnabled(actionable)

    def _on_rotate(self, on: bool):
        self.active_canvas().rotate = bool(on)          # 2D: rotate with the view; 3D: follow the wizard's heading
        self.active_canvas().update()

    def _update_zoom_label(self):
        self.zoom_label.setText(str(t("radar.zoom", n=self.active_canvas().zoom + 1, total=len(R.ZOOM_LEVELS))))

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
            self._on_action({"action": "teleport", "code": code, "name": entity_label(e)})
            return
        self.ctl.radar_teleport({**e.to_dict(), "name": entity_label(e)})

    def _freecam(self, e: R.RadarEntity | None):
        if e is None or e.category == R.PLAYER:
            return
        self.ctl.radar_freecam({**e.to_dict(), "name": entity_label(e)})

    def _on_action(self, d: dict):
        code = str(d.get("code") or "error")
        key = f"radar.msg.{d.get('action', 'teleport')}_ok" if code == "ok" else f"radar.msg.{code}"
        self.status.setText(str(t(key, name=d.get("name", ""))))
        self.status.setProperty("sticky", True)
        self._sticky.start()

    def layout_keys(self) -> dict:
        return {"canvas": self.active_canvas(), "entity_scanner": self.table, "teleport": self.tp_btn,
                "radar_recenter": self.recenter_btn, "minimap_controls": self.minimap, "radar_mode": self.mode_switch}

    def exports(self) -> dict:
        return {"canvas": self.canvas, "canvas3d": self.canvas3d, "table": self.table, "set_mode": self.set_mode}
