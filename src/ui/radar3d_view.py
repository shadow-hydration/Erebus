"""Radar 3D canvas (v1.1.2): QPainter-only perspective view of the Radar page (no OpenGL, no extra dependency).

Same data, signals and markers as the 2D `RadarCanvas` (it subclasses it: snapshot interpolation, legend, marker
shapes, hover tooltip, click / double click / context menu contract); only the camera differs (`src.radar3d`):
  * left drag      orbit: azimuth (horizontal) and pitch 15-85 deg (vertical)
  * right drag / Shift + left drag / middle drag   pan on the ground plane (the view stops following the player)
  * wheel          zoom (on the cursor while panned)
  * Recenter button, Home / C, double click on empty space   follow the player again with the default angles
  * right click on an entity   context menu (Teleport here / Look in Freecam), like the 2D map
Height differences: a ground grid at the player's height and drop-lines from every entity that is clearly above or
below it, plus (optional) the zone's static collision outlines when `src.entity_collision` already has them cached."""
from __future__ import annotations

import math
import time

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF

from src import radar as R
from src import radar3d as R3
from src.i18n import t
from src.ui import theme
from src.ui.pages.radar import COLORS, RadarCanvas, category_label, entity_label

OUTLINE_BUDGET_MS = 12.0          # zone outlines are skipped for a while when drawing them gets slow


class Radar3DCanvas(RadarCanvas):
    def __init__(self):
        self.orbit = R3.OrbitState()
        super().__init__(compact=False)
        self.show_outlines = True
        self.zone = ""
        self._outlines: list = []
        self._outlines_key = None
        self._outlines_off_until = 0.0
        self._outline_polys: list = []
        self._outline_cam = None
        self._drag_mode = ""                       # "" | orbit | pan
        self._press3d = None                       # (pos, entity id, camera at press, orbit (az, pitch) at press)

    # ---- zoom maps onto the orbit state (the 2D base class reads / writes self.zoom) ----
    @property
    def zoom(self) -> int:
        return self.orbit.zoom

    @zoom.setter
    def zoom(self, v: int):
        if not hasattr(self, "orbit"):
            self.orbit = R3.OrbitState()
        self.orbit.zoom = R.clamp_zoom_index(v)

    @property
    def rotate(self) -> bool:
        return self.orbit.follow_heading if hasattr(self, "orbit") else False

    @rotate.setter
    def rotate(self, on: bool):
        if not hasattr(self, "orbit"):
            self.orbit = R3.OrbitState()
        self.orbit.follow_heading = bool(on)

    @property
    def panned(self) -> bool:
        return not self.orbit.follow

    def recenter(self):
        was = self.panned
        self.orbit.recenter()
        if was:
            self.pan_changed.emit(False)
        self.update()

    def camera(self) -> R3.Camera3D:
        cur = self._current()
        player = None
        if cur is not None:
            z = self.player.z if self.player is not None else 0.0
            player = (cur[0], cur[1], z, cur[2])
        return self.orbit.camera(self.width() / 2, self.height() / 2, player)

    def _hit(self, pos) -> str:
        e = R3.pick(self.shown(), self.camera(), pos.x(), pos.y())
        return e.id if e else ""

    # ---- input ----
    def wheelEvent(self, e):
        cam = self.camera()
        old = self.orbit.zoom
        new = self.orbit.zoom_by(e.angleDelta().y())
        if new != old and self.panned:
            pos = e.position()
            c = R3.zoom_center(cam, R.ZOOM_LEVELS[new], pos.x(), pos.y())
            if c is not None:
                self.orbit.center = c
        self.update()

    def mousePressEvent(self, e):
        eid = self._hit(e.position())
        b = e.button()
        shift = bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if b == Qt.MouseButton.LeftButton and not shift:
            mode = "orbit"
        elif b in (Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton) or (b == Qt.MouseButton.LeftButton and shift):
            mode = "pan"
        else:
            return
        self._press3d = (e.position(), eid, self.camera(), (self.orbit.azimuth, self.orbit.pitch), b, mode)
        self._dragging = False

    def mouseMoveEvent(self, e):
        if self._press3d is not None and e.buttons() != Qt.MouseButton.NoButton:
            p0, _eid, cam0, (az0, pitch0), _b, mode = self._press3d
            d = e.position() - p0
            if not self._dragging and math.hypot(d.x(), d.y()) >= R.DRAG_THRESHOLD_PX:
                self._dragging = True
                self.setCursor(Qt.CursorShape.ClosedHandCursor if mode == "pan" else Qt.CursorShape.SizeAllCursor)
            if self._dragging:
                if mode == "orbit":
                    self.orbit.azimuth, self.orbit.pitch = az0, pitch0
                    self.orbit.orbit(d.x(), -d.y())
                else:
                    c = R3.pan_center(cam0, (p0.x(), p0.y()), (e.position().x(), e.position().y()))
                    if c is not None:
                        self.orbit.center = c
                        if self.orbit.follow:
                            self.orbit.follow = False
                            self.pan_changed.emit(True)
                self.update()
                return
        eid = self._hit(e.position())
        if eid != self._hover:
            self._hover = eid
            ent = next((x for x in self.entities if x.id == eid), None)
            self.setToolTip(f"{entity_label(ent)} · {category_label(ent.category)} · z {ent.z:,.0f}" if ent else "")

    def mouseReleaseEvent(self, e):
        if self._press3d is None:
            return
        _p0, eid, _cam, _ang, button, _mode = self._press3d
        if e.button() != button:
            return
        self._press3d = None
        if self._dragging:
            self._dragging = False
            self.unsetCursor()
            return
        if button == Qt.MouseButton.LeftButton and eid:
            self.entity_clicked.emit(eid)
        elif button == Qt.MouseButton.RightButton and eid:
            self.context_requested.emit(eid, e.globalPosition().toPoint())

    def mouseDoubleClickEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        eid = self._hit(e.position())
        if eid:
            self.entity_activated.emit(eid)
        else:
            self.recenter()

    # ---- painting ----
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor(theme.INPUT_BG))
        cam = self.camera()
        self._grid3d(p, cam)
        if self.player is None:
            p.setPen(QColor(theme.TEXT_MUTED))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, str(t("radar.waiting")))
            p.end()
            return
        if self.show_outlines:
            self._draw_outlines(p, cam)
        base_z = cam.target[2]
        for e, pr in R3.depth_sorted(self.shown(), cam):
            if not (-30 <= pr.x <= w + 30 and -30 <= pr.y <= h + 30):
                continue
            if R3.needs_drop_line(e.z, base_z, cam.scale):
                foot = cam.project(e.x, e.y, base_z)
                if foot is not None:
                    col = QColor(COLORS.get(e.category, theme.TEXT)); col.setAlpha(150)
                    p.setPen(QPen(col, 1, Qt.PenStyle.DashLine))
                    p.drawLine(QPointF(pr.x, pr.y), QPointF(foot.x, foot.y))
                    p.setPen(Qt.PenStyle.NoPen); p.setBrush(col)
                    p.drawEllipse(QPointF(foot.x, foot.y), 2, 2)
            self._marker3d(p, e, pr, cam)
        self._orbit3d(p, cam)
        self._player3d(p, cam)
        self._legend(p, h)
        self._hud(p, w, cam)
        if self.panned:
            self._pan_badge(p, w)
        p.end()

    def _grid3d(self, p: QPainter, cam: R3.Camera3D):
        step = R3.ring_step(cam.scale)
        extent = max(self.width(), self.height()) / max(cam.scale, 1e-6) * 1.6
        p.setPen(QPen(QColor(theme.CARD_BORDER), 1))
        for (ax, ay), (bx, by) in R3.grid_lines(cam, step, extent):
            p.drawLine(QPointF(ax, ay), QPointF(bx, by))

    def _draw_outlines(self, p: QPainter, cam: R3.Camera3D):
        now = time.monotonic()
        if now < self._outlines_off_until or not self.zone:
            return
        key = (self.zone, round(cam.target[0] / 2000), round(cam.target[1] / 2000))
        if key != self._outlines_key:
            self._outlines = R3.cached_outlines(self.zone, (cam.target[0], cam.target[1]))
            self._outlines_key = key if self._outlines else None
            self._outline_cam = None
        if not self._outlines:
            return
        t0 = time.perf_counter()
        if cam != self._outline_cam:                     # standing still: the projected polygons are reused
            polys = []
            for z, ring in self._outlines:
                pts = [cam.project(x, y, z) for x, y in ring]
                if all(q is not None for q in pts):
                    polys.append(QPolygonF([QPointF(q.x, q.y) for q in pts]))
            self._outline_polys, self._outline_cam = polys, cam
        col = QColor(theme.TEXT_MUTED); col.setAlpha(70)
        p.setPen(QPen(col, 1)); p.setBrush(Qt.BrushStyle.NoBrush)
        for poly in self._outline_polys:
            p.drawPolygon(poly)
        if (time.perf_counter() - t0) * 1000 > OUTLINE_BUDGET_MS:
            self._outlines_off_until = now + 5.0          # too slow on this zone: draw them every 5 s at most

    def _marker3d(self, p: QPainter, e: R.RadarEntity, pr: R3.Projected, cam: R3.Camera3D):
        s = max(0.75, min(1.4, pr.factor))
        x, y = pr.x, pr.y
        col = QColor(COLORS.get(e.category, theme.TEXT))
        c = e.category
        p.setPen(QPen(QColor("#000000"), 1)); p.setBrush(col)
        if c == R.BOSS:
            k = 8 * s
            p.drawPolygon(QPolygonF([QPointF(x, y - k), QPointF(x + k, y), QPointF(x, y + k), QPointF(x - k, y)]))
        elif c == R.CHEST:
            p.drawRect(QRectF(x - 4.5 * s, y - 4.5 * s, 9 * s, 9 * s))
        elif c == R.REAGENT:
            p.drawPolygon(QPolygonF([QPointF(x, y - 5 * s), QPointF(x + 4.5 * s, y + 4 * s), QPointF(x - 4.5 * s, y + 4 * s)]))
        elif c == R.PORTAL:
            p.setBrush(Qt.BrushStyle.NoBrush); p.setPen(QPen(col, 2.2))
            p.drawEllipse(QPointF(x, y), 6 * s, 6 * s)
        elif c == R.QUEST:
            self._star(p, x, y, 8 * s, col)
        elif c == R.ALLY:
            self._arrow(p, x, y, cam.screen_heading(e.yaw or 0.0), 8 * s, col)
        elif c == R.OTHER_PLAYER:
            self._other_player(p, x, y, 6 * s, col)
        else:
            r = (4.0 if c in (R.MOB, R.INTERACT) else 4.5) * s
            p.drawEllipse(QPointF(x, y), r, r)
        if e.id == self.highlight:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(theme.TEXT), 1.6, Qt.PenStyle.DashLine))
            p.drawEllipse(QPointF(x, y), 12, 12)
            p.setPen(QColor(theme.TEXT))
            p.drawText(QPointF(x + 14, y + 4), entity_label(e))

    def _orbit3d(self, p: QPainter, cam: R3.Camera3D):
        """v1.1.3: Spectator orbit circle (ground, duel height) and the camera position, like the 2D overlay."""
        o = self.orbit_info
        if not o:
            return
        try:
            cx, cy, cz, r = float(o["cx"]), float(o["cy"]), float(o["cz"]), float(o["radius"])
            kx, ky = float(o["x"]), float(o["y"])
        except (KeyError, TypeError, ValueError):
            return
        col = QColor(theme.ACCENT); col.setAlpha(200)
        p.setBrush(Qt.BrushStyle.NoBrush); p.setPen(QPen(col, 1.4, Qt.PenStyle.DashLine))
        ring = [(cx + r * math.cos(a * math.tau / 36), cy + r * math.sin(a * math.tau / 36), cz) for a in range(37)]
        for a, b in zip(ring, ring[1:]):
            seg = R3.clip_segment(cam, a, b)
            if seg is not None:
                p.drawLine(QPointF(*seg[0]), QPointF(*seg[1]))
        k, c = cam.project(kx, ky, cz), cam.project(cx, cy, cz)
        if k is None:
            return
        if c is not None:
            p.drawLine(QPointF(k.x, k.y), QPointF(c.x, c.y))
        p.setPen(QPen(QColor("#000000"), 1)); p.setBrush(col)
        p.drawRoundedRect(QRectF(k.x - 5, k.y - 4, 10, 8), 2, 2)

    def _player3d(self, p: QPainter, cam: R3.Camera3D):
        cur = self._current() or (0, 0, 0)
        z = self.player.z if self.player is not None else cam.target[2]
        pr = cam.project(cur[0], cur[1], z)
        if pr is None:
            return
        if -11 <= pr.x <= self.width() + 11 and -11 <= pr.y <= self.height() + 11:
            self._arrow(p, pr.x, pr.y, cam.screen_heading(cur[2]), 11, QColor(COLORS[R.PLAYER]))

    def _hud(self, p: QPainter, w: int, cam: R3.Camera3D):
        """Small camera read-out top-right: azimuth / pitch."""
        font = QFont(self.font()); font.setPointSizeF(max(7.0, font.pointSizeF() - 1.5)); p.setFont(font)
        txt = str(t("radar3d.angles", az=f"{math.degrees(cam.azimuth) % 360:.0f}", pitch=f"{cam.pitch:.0f}"))
        fm = p.fontMetrics()
        tw = fm.horizontalAdvance(txt)
        p.setPen(QColor(theme.TEXT_MUTED))
        p.drawText(QPointF(w - tw - 10, fm.ascent() + 8), txt)
