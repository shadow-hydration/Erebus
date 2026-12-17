"""Compact live `Speedhack Speed` control: slider 1.0x-10.0x (0.25 step), mono readout, 1x/2x/3x/5x presets.

Every change is persisted and pushed to the backend through `ctl.set_speed_live` (debounced while dragging,
immediate for presets / keyboard / slider release). The backend applies it at once when the speedhack is on."""
from __future__ import annotations

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSlider, QWidget

from src import speed as sp
from src.ui import theme
from src.i18n import t

DEBOUNCE_MS = 40
_TICKS = round(1 / sp.SPEED_STEP)            # slider units per 1.0x


def slider_qss() -> str:
    return f"""
QSlider#SpeedSlider::groove:horizontal {{ height: 4px; background: #262A34; border-radius: 2px; }}
QSlider#SpeedSlider::sub-page:horizontal {{ background: {theme.ACCENT}; border-radius: 2px; }}
QSlider#SpeedSlider::add-page:horizontal {{ background: #262A34; border-radius: 2px; }}
QSlider#SpeedSlider::handle:horizontal {{ width: 14px; height: 14px; margin: -5px 0; border-radius: 7px;
    background: {theme.ACCENT}; border: 2px solid {theme.BG}; }}
QSlider#SpeedSlider::handle:horizontal:hover {{ background: {theme.ACCENT_HOVER}; border-color: {theme.TEXT}; }}
"""


class SpeedSlider(QWidget):
    def __init__(self, ctl, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.setObjectName("Bare")
        h = QHBoxLayout(self); h.setContentsMargins(0, 4, 0, 4); h.setSpacing(10)
        title = QLabel(t("ui.speedhack_speed")); title.setObjectName("Muted"); title.setMinimumWidth(120)
        h.addWidget(title)

        self.slider = QSlider(Qt.Orientation.Horizontal); self.slider.setObjectName("SpeedSlider")
        self.slider.setRange(round(sp.SPEED_MIN * _TICKS), round(sp.SPEED_MAX * _TICKS))
        self.slider.setSingleStep(1); self.slider.setPageStep(_TICKS)
        self.slider.setMinimumWidth(200); self.slider.setStyleSheet(slider_qss())
        self.slider.setCursor(Qt.CursorShape.PointingHandCursor)
        h.addWidget(self.slider, 1)

        self.readout = QLabel(); self.readout.setFixedWidth(52)
        self.readout.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.readout.setStyleSheet(f"font-family: '{theme.MONO_FONT}', Consolas, monospace; color: {theme.TEXT};")
        h.addWidget(self.readout)

        self.presets: dict[int, QPushButton] = {}
        for p in sp.PRESETS:
            b = QPushButton(f"{p}x"); b.setObjectName("SpeedPreset"); b.setFixedSize(34, 24)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(f"QPushButton#SpeedPreset {{ background: {theme.CARD}; border: 1px solid {theme.CARD_BORDER};"
                            f" border-radius: 5px; padding: 0; color: {theme.TEXT}; }}"
                            f"QPushButton#SpeedPreset:hover {{ border-color: {theme.ACCENT}; }}")
            b.clicked.connect(lambda _=False, v=p: self.set_value(v, push=True))
            h.addWidget(b); self.presets[p] = b

        self._pending: float | None = None
        self._debounce = QTimer(self); self._debounce.setSingleShot(True); self._debounce.setInterval(DEBOUNCE_MS)
        self._debounce.timeout.connect(self.flush)
        self.slider.valueChanged.connect(self._on_slider)
        self.slider.sliderReleased.connect(self.flush)
        ctl.settings_changed.connect(self._on_setting)
        self._show(sp.clamp_speed(ctl.setting("speed_multiplier", sp.SPEED_DEFAULT)))

    # ---- value ----
    def value(self) -> float:
        return self.slider.value() / _TICKS

    def _show(self, v: float):
        self.slider.blockSignals(True)
        self.slider.setValue(round(v * _TICKS))
        self.slider.blockSignals(False)
        self.readout.setText(f"{v:.2f}x")

    def set_value(self, v: float, push: bool = False):
        v = sp.clamp_speed(v)
        self._show(v)
        if push:
            self._pending = v
            self.flush()

    def _on_slider(self, _raw: int):
        v = self.value()
        self.readout.setText(f"{v:.2f}x")
        self._pending = v
        if self.slider.isSliderDown():
            self._debounce.start()                   # dragging: coalesce
        else:
            self.flush()                             # keyboard / wheel / click on groove: immediate

    def flush(self):
        self._debounce.stop()
        if self._pending is None:
            return
        v, self._pending = self._pending, None
        self.ctl.set_speed_live(v)

    def _on_setting(self, changed: dict):
        if "speed_multiplier" in changed and self._pending is None:
            self._show(sp.clamp_speed(changed["speed_multiplier"]))
