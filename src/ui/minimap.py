"""Mini-Map 2D overlay (v1.1.1): a small always-on-top radar over the game (windowed / borderless).

* Off by default (`minimap_enabled`); toggled from the Radar page, Settings -> Overlays or the global key (Alt+M).
* Locked (default) = click-through: the window ignores the mouse, clicks reach Wizard101. Unlocked = a thin title
  strip with a lock button appears; drag anywhere to move, the corner grip resizes; geometry is saved.
* Draws with the Radar page's own canvas in `compact` mode (same markers, colours and player arrow; no legend, no
  interaction) from the shared `RadarFeed`, so it follows the same selected client as the Radar page.
* Hidden while no client is hooked (it keeps polling, and reappears with the next valid snapshot) and closed with
  Erebus (the shell closes every top-level overlay on exit)."""
from __future__ import annotations

from PyQt6.QtCore import QPoint, QRect, Qt, QTimer
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QSizeGrip, QVBoxLayout, QWidget

from src import overlay_prefs as OP
from src import radar as R
from src.i18n import t

PAINT_MS = 100                     # 10 FPS is plenty for a corner map
SAVE_DELAY_MS = 500


def minimap_zoom(ctl) -> int:
    """Saved Mini-Map zoom index on the v1.1.3 table (`minimap_zoom_index`; a v1.1.1/1.1.2 `minimap_zoom` is migrated
    to the same scale), always clamped."""
    return R.saved_zoom_index(ctl.setting("minimap_zoom_index", None), ctl.setting("minimap_zoom", None))


class MinimapOverlay(QWidget):
    FEED_USER = "minimap"

    def __init__(self, ctl, game_rect=None):
        flags = (Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                 | Qt.WindowType.WindowDoesNotAcceptFocus)
        super().__init__(None, flags)
        self.setObjectName("MinimapOverlay")
        self.setWindowTitle("Erebus Mini-Map")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.ctl = ctl
        self._game_rect = game_rect or (lambda: None)
        self.feed = ctl.radar_feed()
        self.locked = True
        self.enabled = False
        self.has_client = False
        self._drag: QPoint | None = None
        from src.ui.pages.radar import RadarCanvas
        self.canvas = RadarCanvas(compact=True)
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(0)
        self.header = QWidget(); self.header.setObjectName("MinimapHeader")
        self.header.setStyleSheet("#MinimapHeader { background: rgba(8,10,14,230); border-radius: 6px; }"
                                  "QLabel { color: #ECEEF2; } QPushButton { color: #ECEEF2; border: none; }")
        hl = QHBoxLayout(self.header); hl.setContentsMargins(8, 2, 4, 2); hl.setSpacing(6)
        self.title = QLabel(str(t("minimap.title")))
        self.lock_btn = QPushButton(str(t("minimap.lock"))); self.lock_btn.setToolTip(str(t("minimap.lock_tip")))
        self.lock_btn.clicked.connect(lambda _=False: ctl.save_local_setting("minimap_locked", True))
        hl.addWidget(self.title, 1); hl.addWidget(self.lock_btn)
        lay.addWidget(self.header)
        lay.addWidget(self.canvas, 1)
        self.grip = QSizeGrip(self); self.grip.setFixedSize(14, 14)
        self._save = QTimer(self); self._save.setSingleShot(True); self._save.setInterval(SAVE_DELAY_MS)
        self._save.timeout.connect(self._save_geometry)
        self._paint = QTimer(self); self._paint.setInterval(PAINT_MS); self._paint.timeout.connect(self.canvas.update)
        ctl.radar_changed.connect(self._on_snapshot)
        ctl.settings_changed.connect(self._on_settings)
        self.apply_settings(initial=True)

    # ---- settings ----
    def _on_settings(self, ch: dict):
        if any(str(k).startswith(("minimap_", "radar_show_")) for k in ch):
            self.apply_settings()

    def apply_settings(self, initial: bool = False):
        c = self.ctl
        self.setWindowOpacity(OP.clamp_opacity(c.setting("minimap_opacity", 0.85)))
        self.canvas.zoom = minimap_zoom(c)
        from src.ui.pages.radar import social_toggles          # v1.1.2: same Other clients / Other players toggles
        clients, players = social_toggles(c)
        self.canvas.visible_cats = R.visible_categories("", show_clients=clients, show_players=players)
        self._set_locked(bool(c.setting("minimap_locked", True)))
        if initial:
            self._place()
        enabled = bool(c.setting("minimap_enabled", False))
        if enabled != self.enabled:
            self.enabled = enabled
            if enabled:
                self.feed.acquire(self.FEED_USER)
                self._paint.start()
            else:
                self.feed.release(self.FEED_USER)
                self._paint.stop()
        self._sync_visible()
        self.canvas.update()

    def _set_locked(self, locked: bool):
        self.locked = locked
        self.header.setVisible(not locked)
        self.grip.setVisible(not locked)
        if self.isVisible():
            self._apply_click_through()

    def _apply_click_through(self):
        from src.gui.shell import set_click_through
        try:
            set_click_through(self, self.locked)
        except Exception:
            pass

    def _screens(self) -> list[tuple[int, int, int, int]]:
        return [(g.x(), g.y(), g.width(), g.height()) for g in (s.geometry() for s in QApplication.screens())]

    def _place(self):
        anchor = self._game_rect()
        if anchor is None:
            g = QApplication.primaryScreen().availableGeometry()
            anchor = (g.x(), g.y(), g.width(), g.height())
        stored = self.ctl.setting("minimap_geometry", None)
        x, y, w, h = OP.minimap_geometry(stored, self._screens(), anchor) if stored else \
            OP.minimap_default_geometry(anchor)
        self.setGeometry(QRect(x, y, w, h))

    # ---- data ----
    def _on_snapshot(self, snap: dict):
        try:
            ok = bool(snap.get("ok"))
            if ok:
                player = R.RadarEntity.from_dict(snap["player"])
                ents = [R.RadarEntity.from_dict(d) for d in snap.get("allies") or []]
                if snap.get("quest"):
                    ents.append(R.RadarEntity.from_dict(snap["quest"]))
                ents += [R.RadarEntity.from_dict(d) for d in snap.get("entities") or []]
                self.canvas.set_snapshot(player, ents)
                self.canvas.orbit_info = snap.get("orbit") if isinstance(snap.get("orbit"), dict) else None
            elif snap.get("code") == "no_client":
                self.canvas.set_snapshot(None, [])
                self.canvas.orbit_info = None
            self.has_client = ok or (self.has_client and snap.get("code") != "no_client")
        except Exception:
            self.has_client = False
        self._sync_visible()

    def _sync_visible(self):
        want = self.enabled and self.has_client
        if want and not self.isVisible():
            self.show()
        elif not want and self.isVisible():
            self.hide()

    # ---- window ----
    def showEvent(self, e):
        super().showEvent(e)
        self._apply_click_through()
        self.grip.move(self.width() - self.grip.width(), self.height() - self.grip.height())
        self.grip.raise_()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.grip.move(self.width() - self.grip.width(), self.height() - self.grip.height())
        if not self.locked:
            self._save.start()

    def moveEvent(self, e):
        super().moveEvent(e)
        if not self.locked:
            self._save.start()

    def mousePressEvent(self, e):
        if not self.locked and e.button() == Qt.MouseButton.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag is not None and not self.locked:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, _e):
        self._drag = None

    def _save_geometry(self):
        g = self.geometry()
        self.ctl.save_local_setting("minimap_geometry", [g.x(), g.y(), g.width(), g.height()])

    def closeEvent(self, e):
        self._paint.stop()
        self.feed.release(self.FEED_USER)
        super().closeEvent(e)
