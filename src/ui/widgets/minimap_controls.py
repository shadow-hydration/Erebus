"""Mini-Map overlay controls (v1.1.1): on/off, lock (click-through), opacity, zoom; v1.2.5: background opacity
(0 % default = dots only, no square / border / rings), separate from the markers' opacity.

The same widget sits on the Radar page and in Settings -> Overlays; both write the GUI-only settings through
`Controller.save_local_setting` (applied live, never sent to the backend) and follow `settings_changed`, so the two
copies and the overlay window always agree."""
from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QSlider, QVBoxLayout, QWidget

from src import overlay_prefs as OP
from src import radar as R
from src.i18n import t

KEYS = ("minimap_enabled", "minimap_locked", "minimap_opacity", "minimap_zoom", "minimap_zoom_index", "minimap_hotkey",
        "minimap_bg_opacity")


class MinimapControls(QWidget):
    def __init__(self, ctl, parent=None):
        super().__init__(parent)
        self.setObjectName("Bare")
        self.ctl = ctl
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(6)
        self.enabled = QCheckBox(); self.enabled.setToolTip(str(t("minimap.enabled_tip")))
        self.locked = QCheckBox(str(t("minimap.locked"))); self.locked.setToolTip(str(t("minimap.locked_tip")))
        lay.addWidget(self.enabled); lay.addWidget(self.locked)
        self.opacity = QSlider(Qt.Orientation.Horizontal); self.opacity.setRange(25, 100)
        self.opacity_lbl = QLabel(); self.opacity_lbl.setObjectName("Muted")
        self.zoom = QSlider(Qt.Orientation.Horizontal); self.zoom.setRange(0, len(R.ZOOM_LEVELS) - 1)
        self.zoom_lbl = QLabel(); self.zoom_lbl.setObjectName("Muted")
        self.bg = QSlider(Qt.Orientation.Horizontal); self.bg.setRange(0, 100)
        self.bg.setToolTip(str(t("minimap.bg_opacity_tip")))
        self.bg_lbl = QLabel(); self.bg_lbl.setObjectName("Muted")
        for lbl, sl in ((self.opacity_lbl, self.opacity), (self.bg_lbl, self.bg), (self.zoom_lbl, self.zoom)):
            row = QHBoxLayout(); row.setSpacing(8)
            lbl.setMinimumWidth(90)
            row.addWidget(lbl); row.addWidget(sl, 1)
            lay.addLayout(row)
        self.enabled.toggled.connect(lambda on: ctl.save_local_setting("minimap_enabled", bool(on)))
        self.locked.toggled.connect(lambda on: ctl.save_local_setting("minimap_locked", bool(on)))
        self.opacity.valueChanged.connect(lambda v: ctl.save_local_setting("minimap_opacity", round(v / 100, 2)))
        self.zoom.valueChanged.connect(lambda v: ctl.save_local_setting("minimap_zoom_index", int(v)))
        self.bg.valueChanged.connect(lambda v: ctl.save_local_setting("minimap_bg_opacity", round(v / 100, 2)))
        ctl.settings_changed.connect(lambda ch: self.load() if set(ch) & set(KEYS) else None)
        self.load()

    def load(self):
        c = self.ctl
        widgets = (self.enabled, self.locked, self.opacity, self.zoom, self.bg)
        for w in widgets:
            w.blockSignals(True)
        try:
            self.enabled.setChecked(bool(c.setting("minimap_enabled", False)))
            self.locked.setChecked(bool(c.setting("minimap_locked", True)))
            op = OP.clamp_opacity(c.setting("minimap_opacity", 0.85))
            bg = OP.clamp_bg_opacity(c.setting("minimap_bg_opacity", OP.MINIMAP_BG_DEFAULT))
            from src.ui.minimap import minimap_zoom
            zoom = minimap_zoom(c)
            self.opacity.setValue(int(round(op * 100)))
            self.bg.setValue(int(round(bg * 100)))
            self.zoom.setValue(zoom)
        finally:
            for w in widgets:
                w.blockSignals(False)
        self.enabled.setText(str(t("minimap.enabled", hotkey=c.minimap_hotkey())))
        self.opacity_lbl.setText(str(t("minimap.opacity", n=int(round(op * 100)))))
        self.bg_lbl.setText(str(t("minimap.bg_opacity", n=int(round(bg * 100)))))
        self.zoom_lbl.setText(str(t("minimap.zoom", n=zoom + 1, total=len(R.ZOOM_LEVELS))))
        self.locked.setEnabled(self.enabled.isChecked())
