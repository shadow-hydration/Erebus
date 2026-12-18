"""Camera page (native): position / anchor / distance fields + utilities.

Inputs are registered in `widget_tags` under the legacy tags (CamXInput ...): the backend fills them
through UpdateWindow, the entity popup reads/writes them."""
from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QLineEdit, QScrollArea, QSlider, QVBoxLayout, QWidget

from src import combat_orbit as orb

from src.ui.controller import Controller
from src.ui.pages.base import Page
from src.ui.widgets.common import advanced_header, button, card, icon_button, icon_label
from src.i18n import t


class CameraPage(Page):
    def __init__(self, ctl: Controller, widget_tags: dict | None = None):
        super().__init__(t("page.camera.title"), t("page.camera.subtitle"))
        self.ctl = ctl
        self.widget_tags = widget_tags if widget_tags is not None else {}
        tl = ctl.translate
        self.root.insertLayout(2, advanced_header(ctl, "Camera"))

        # (key, placeholder, tag, icon, default)  default None = no reset button, 'gid' = fetch player GID
        fields = [
            ("x", "X", "CamXInput", "axis", None), ("y", "Y", "CamYInput", "axis", None),
            ("z", "Z", "CamZInput", "axis", None),
            ("yaw", tl('yaw'), "CamYawInput", "rotate", None), ("pitch", tl('pitch'), "CamPitchInput", "rotate", None),
            ("roll", tl("roll"), "CamRollInput", "rotate", "0"),
            ("entity", tl('entity'), "CamEntityInput", "user", "Player Object"),
            ("gid", "GID", "CamEntityGIDInput", "hash", "gid"),
            ("distance", tl('distance'), "CamDistanceInput", "view", "300"),
            ("min", tl('dist_min'), "CamMinInput", "locate", "150"),
            ("max", tl('dist_max'), "CamMaxInput", "monitor", "450"),
        ]
        body = QHBoxLayout(); body.setSpacing(14)

        left, ll = card(t("ui.camera"))
        left.setFixedWidth(360)
        self.inputs: dict[str, QLineEdit] = {}
        self.reset_btns: dict[str, QWidget] = {}
        for key, ph, tag, ico, default in fields:
            row = QHBoxLayout(); row.setSpacing(8)
            e = QLineEdit(); e.setPlaceholderText(ph)
            self.inputs[key] = e
            self.widget_tags[tag] = e
            row.addWidget(icon_label(ico)); row.addWidget(e, 1)
            if default is None:
                sp = QLabel(); sp.setFixedWidth(28); row.addWidget(sp)
            else:
                rb = icon_button("reset", tl('fetch_player_gid') if default == 'gid'
                                 else tl('reset_to_default').format(default))
                if default == 'gid':
                    rb.clicked.connect(lambda _=False: ctl.fetch_player_gid())
                else:
                    rb.clicked.connect(lambda _=False, i=e, d=default: i.setText(d))
                self.reset_btns[key] = rb
                row.addWidget(rb)
            ll.addLayout(row)
        self.set_btn = button(tl('set_camera_position'), "check", primary=True)
        self.set_btn.clicked.connect(self.update_camera)
        ctl.bind(self.set_btn, tl('set_camera_position'), self.update_camera)
        ll.addWidget(self.set_btn)
        body.addWidget(left)

        right, rl = card(t("ui.utilities"))
        right.setFixedWidth(280)
        self.populate_btn = button(tl('populate_camera'), "download")
        self.copy_btn = button(tl('copy_camera_position'), "copy")
        self.collision_btn = button(tl('toggle_camera_collision'), "combat")
        for b, label, cb in ((self.populate_btn, tl('populate_camera'), ctl.populate_camera),
                             (self.copy_btn, tl('copy_camera_position'), ctl.copy_camera_position),
                             (self.collision_btn, tl('toggle_camera_collision'), ctl.toggle_camera_collision)):
            b.clicked.connect(lambda _=False, f=cb: f())
            ctl.bind(b, label, cb)
            rl.addWidget(b)
        rl.addStretch(1)
        body.addWidget(right)

        # ---- Combat Orbit Cam (arena view) ----
        oc, ol = card(t("orbit.title"))
        oc.setFixedWidth(320)
        self.orbit_btn = button(t("orbit.toggle"), "view", primary=True)
        self.orbit_btn.setCheckable(True)
        self.orbit_btn.clicked.connect(lambda _=False: ctl.toggle_orbit())
        ol.addWidget(self.orbit_btn)
        # cinematic presets (1 click) + Auto-Orbit
        from PyQt6.QtWidgets import QButtonGroup, QGridLayout, QPushButton
        grid = QGridLayout(); grid.setSpacing(6)
        self.preset_group = QButtonGroup(self); self.preset_group.setExclusive(True)
        self.preset_btns: dict[str, QPushButton] = {}
        for i, key in enumerate(("arena", "topdown", "lowhero", "free")):
            b = QPushButton(str(t(f"orbit.preset.{key}"))); b.setCheckable(True)
            b.setToolTip(str(t(f"orbit.preset.{key}_tip")))
            b.clicked.connect(lambda _=False, k=key: self.apply_preset(k))
            self.preset_group.addButton(b); self.preset_btns[key] = b
            grid.addWidget(b, i // 2, i % 2)
        ol.addLayout(grid)
        self.auto_orbit_btn = button(t("orbit.auto_orbit"), "rotate")
        self.auto_orbit_btn.setCheckable(True)
        self.auto_orbit_btn.setToolTip(str(t("orbit.auto_orbit_tip")))
        self.auto_orbit_btn.clicked.connect(lambda on: ctl.set_auto_orbit(bool(on)))
        ol.addWidget(self.auto_orbit_btn)
        self.orbit_sliders: dict[str, QSlider] = {}
        self.orbit_labels: dict[str, QLabel] = {}
        for key, lo, hi, val in (("radius", int(orb.MIN_RADIUS), int(orb.MAX_RADIUS), int(orb.DEFAULT_RADIUS)),
                                 ("height", int(orb.MIN_HEIGHT), int(orb.MAX_HEIGHT), int(orb.DEFAULT_HEIGHT)),
                                 ("angle", 0, 359, 0),
                                 ("speed", 0, 60, int(orb.DEFAULT_SPEED_DEG))):
            lbl = QLabel(); lbl.setObjectName("Muted")
            s = QSlider(Qt.Orientation.Horizontal); s.setRange(lo, hi); s.setValue(val)
            s.valueChanged.connect(lambda v, k=key: self._orbit_changed(k, v))
            self.orbit_sliders[key] = s; self.orbit_labels[key] = lbl
            ol.addWidget(lbl); ol.addWidget(s)
            self._orbit_label(key, val)
        self.orbit_auto = QCheckBox(t("orbit.auto_rotate")); self.orbit_auto.setChecked(True)
        self.orbit_auto.toggled.connect(lambda v: ctl.set_orbit_config({"auto_rotate": bool(v)}))
        self.orbit_off = QCheckBox(t("orbit.auto_off")); self.orbit_off.setChecked(False)
        self.orbit_off.toggled.connect(lambda v: ctl.set_orbit_config({"auto_off": bool(v)}))
        ol.addWidget(self.orbit_auto); ol.addWidget(self.orbit_off)
        hl_ = QLabel(t("orbit.hint")); hl_.setObjectName("Muted"); hl_.setWordWrap(True)
        ol.addWidget(hl_); ol.addStretch(1)
        body.addWidget(oc)
        if hasattr(ctl, "orbit_changed"):
            ctl.orbit_changed.connect(self.on_orbit_status)
        body.addStretch(1)

        area = QScrollArea(); area.setWidgetResizable(True)
        holder = QWidget(); holder.setObjectName("Bare")
        hl = QVBoxLayout(holder); hl.setContentsMargins(0, 0, 8, 0)
        hl.addLayout(body); hl.addStretch(1)
        area.setWidget(holder)
        self.root.addWidget(area, 1)

    def apply_preset(self, key: str):
        """Send the preset and move the sliders to its values (silently: the backend glides there itself)."""
        cfg = orb.PRESETS.get(key, {})
        for name in ("radius", "height", "speed"):
            if name in cfg and name in self.orbit_sliders:
                s = self.orbit_sliders[name]
                s.blockSignals(True); s.setValue(int(cfg[name])); s.blockSignals(False)
                self._orbit_label(name, int(cfg[name]))
        if "auto_rotate" in cfg:
            self.orbit_auto.blockSignals(True); self.orbit_auto.setChecked(bool(cfg["auto_rotate"]))
            self.orbit_auto.blockSignals(False)
        if key in self.preset_btns:
            self.preset_btns[key].setChecked(True)
        self.ctl.set_orbit_preset(key)

    def _orbit_label(self, key: str, v: int):
        unit = {"angle": "°", "speed": "°/s"}.get(key, "")
        self.orbit_labels[key].setText(f"{t('orbit.' + key)}: {v}{unit}")

    def _orbit_changed(self, key: str, v: int):
        self._orbit_label(key, v)
        self.ctl.set_orbit_config({key: v})

    def on_orbit_status(self, on: bool):
        self.orbit_btn.blockSignals(True); self.orbit_btn.setChecked(bool(on)); self.orbit_btn.blockSignals(False)
        if not on:
            self.auto_orbit_btn.blockSignals(True); self.auto_orbit_btn.setChecked(False)
            self.auto_orbit_btn.blockSignals(False)

    def values(self) -> dict:
        return {k: e.text() for k, e in self.inputs.items()}

    def update_camera(self):
        self.ctl.set_camera(self.values())
