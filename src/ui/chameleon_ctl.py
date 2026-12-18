"""Dynamic Chameleon + low-HP glass rim (v1.2.0), GUI side.

`ChameleonController` follows `ctl.duel_live` (zone of the tracked client): with Liquid Glass 3D and the
`glass_world_tint` setting on, the accent and the glass reflections glide to that world's palette (src.chameleon);
off / classic theme / unknown world -> the user's own accent preset is restored. The number of restyle steps adapts to
how long the app stylesheet takes to apply (`chameleon.transition_steps`), so a heavy window never stutters.

`HpPulseOverlay` is a click-through child of the main window that draws a soft red rounded rim, pulsing slowly, while
the tracked wizard is in a duel under 25 % HP (`glass_low_hp`, glass theme only)."""
from __future__ import annotations

import time

from PyQt6.QtCore import QEvent, QObject, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QApplication, QWidget

from src import chameleon as CH
from src.ui import theme

DURATION_MS = 800


class HpPulseOverlay(QWidget):
    def __init__(self, host: QWidget):
        super().__init__(host)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setObjectName("HpPulse")
        self._t0 = time.monotonic()
        self.alpha = 0
        self.timer = QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self._tick)
        host.installEventFilter(self)
        self.setGeometry(host.rect())
        self.hide()

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Type.Resize:
            self.setGeometry(self.parentWidget().rect())
        return False

    def set_active(self, on: bool):
        if on and self.isHidden():
            self._t0 = time.monotonic()
            self.setGeometry(self.parentWidget().rect())
            self.show(); self.raise_()
            self.timer.start()
        elif not on and not self.isHidden():
            self.timer.stop()
            self.hide()

    def _tick(self):
        self.alpha = CH.pulse_alpha(time.monotonic() - self._t0)
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = QColor(CH.LOW_HP_RED)
        for width, k in ((6.0, 0.35), (3.0, 0.7), (1.5, 1.0)):      # soft glow: wide faint stroke + a crisp inner one
            c.setAlpha(int(self.alpha * k))
            p.setPen(QPen(c, width)); p.setBrush(Qt.BrushStyle.NoBrush)
            r = QRectF(self.rect()).adjusted(width / 2 + 1, width / 2 + 1, -width / 2 - 1, -width / 2 - 1)
            p.drawRoundedRect(r, 10, 10)
        p.end()


class ChameleonController(QObject):
    def __init__(self, ctl, host: QWidget | None = None, *, duration_ms: int = DURATION_MS):
        super().__init__(host)
        self.ctl, self.duration_ms = ctl, duration_ms
        self.world = ""                       # world currently painted ('' = user's accent)
        self.target_world = ""
        self._from = self._to = None
        self._step = self._steps = 0
        self._applying = False
        self.restyle_ms = 0.0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._advance)
        self.overlay = HpPulseOverlay(host) if host is not None else None
        ctl.duel_live.connect(self.on_live)
        ctl.settings_changed.connect(self._on_settings)
        ctl.theme_changed.connect(lambda _n: self.refresh())
        ctl.accent_changed.connect(self._on_accent)

    # ---- state ----
    def enabled(self) -> bool:
        return theme.is_glass() and self.ctl.setting("glass_world_tint", False) is True

    def hp_enabled(self) -> bool:
        return theme.is_glass() and self.ctl.setting("glass_low_hp", False) is True

    def on_live(self, d: dict):
        self._live = dict(d or {})
        self.refresh()

    def _on_settings(self, ch: dict):
        if {"glass_world_tint", "glass_low_hp", "ui_theme"} & set(ch):
            QTimer.singleShot(0, self.refresh)       # after Settings applied the theme itself

    def _on_accent(self, _name):
        if not self._applying and self.world:     # the user picked a preset while a world is painted: repaint it
            self.world = ""
            QTimer.singleShot(0, self.refresh)

    def refresh(self):
        live = getattr(self, "_live", {}) or {}
        want = CH.world_of_zone(live.get("zone", "")) if self.enabled() else ""
        if CH.palette_for(want) is None:
            want = ""
        if want != self.target_world or (want != self.world and not self.timer.isActive()):
            self.transition_to(want)
        low = self.hp_enabled() and bool(live.get("in_battle")) and CH.low_hp(live.get("hp"), live.get("max_hp"))
        if self.overlay is not None:
            self.overlay.set_active(low)

    # ---- palette transition ----
    def _user_palette(self) -> dict:
        a = theme.ACCENT_PRESETS[theme.resolve_accent(theme.ACCENT_NAME)]
        tint = a["accent"] if theme.GLASS_TINT == "accent" else theme._TINT_HEX.get(theme.GLASS_TINT, a["accent"])
        return {"accent": a["accent"], "hover": a["hover"], "primary": a["primary"], "primary_hover": a["primary_hover"],
                "primary_pressed": a["primary_pressed"], "primary_fg": a["primary_fg"],
                "primary_border": a["primary_border"], "tint": tint, "world": "", "label": ""}

    def transition_to(self, world: str):
        self.target_world = world
        self._from = theme.current_palette()
        self._to = CH.palette_for(world) or self._user_palette()
        self._step = 0
        self._steps = CH.transition_steps(self.restyle_ms, self.duration_ms)
        self.timer.start(max(16, int(self.duration_ms / self._steps)))
        self._advance()

    def _advance(self):
        self._step += 1
        k = CH.ease(self._step / max(1, self._steps))
        last = self._step >= self._steps
        if last:
            self.timer.stop()
            self._apply(self._to if self.target_world else None)
            self.world = self.target_world
        else:
            self._apply(CH.blend(self._from, self._to, k))

    def _apply(self, palette: dict | None):
        self._applying = True
        try:
            theme.apply_palette(palette)
            app = QApplication.instance()
            if app is not None:
                t0 = time.perf_counter()
                app.setStyleSheet(theme.restyle(app.styleSheet()))
                ms = (time.perf_counter() - t0) * 1000
                self.restyle_ms = ms if not self.restyle_ms else 0.5 * self.restyle_ms + 0.5 * ms
            self.ctl.accent_changed.emit(theme.ACCENT_NAME)     # sidebar icons / accent users retint
        finally:
            self._applying = False
