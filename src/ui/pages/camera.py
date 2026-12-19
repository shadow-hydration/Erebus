"""Camera page (native): position / anchor / distance fields + utilities.

Inputs are registered in `widget_tags` under the legacy tags (CamXInput ...): the backend fills them
through UpdateWindow, the entity popup reads/writes them."""
from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QCheckBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QScrollArea, QSlider, QVBoxLayout,
                             QWidget)

from src import combat_orbit as orb

from src.ui.controller import Controller
from src.ui.pages.base import Page
from src.ui.widgets.common import ResponsiveColumns, advanced_header, button, card, icon_button, icon_label
from src.i18n import t

MIN_COL = 280            # narrowest column: 3 columns need ~870 px, 2 columns ~574 px, below that one column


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
        left, ll = card(t("ui.camera"))
        left.setMinimumWidth(MIN_COL)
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
        ll.addStretch(1)

        right, rl = card(t("ui.utilities"))
        right.setMinimumWidth(MIN_COL)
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

        # ---- Combat Orbit Cam (arena view) ----
        oc, ol = card(t("orbit.title"))
        oc.setMinimumWidth(MIN_COL)
        self.orbit_card = oc
        # v1.1.3: in-combat freecam mode (Free | Spectator orbit), selectable only while the client is in a duel
        from PyQt6.QtWidgets import QButtonGroup, QPushButton
        mode_lbl = QLabel(t("orbit.combat_mode")); mode_lbl.setObjectName("Section")
        ol.addWidget(mode_lbl)
        modes = QWidget(); modes.setObjectName("Bare")
        from src.ui.widgets.common import FlowLayout as _Flow
        mrow = _Flow(modes, hspacing=6, vspacing=6); mrow.setContentsMargins(0, 0, 0, 0)
        self.mode_group = QButtonGroup(self); self.mode_group.setExclusive(True)
        self.mode_btns: dict[str, QPushButton] = {}
        for key in orb.COMBAT_MODES:
            b = QPushButton(str(t(f"orbit.mode.{key}"))); b.setCheckable(True)
            b.clicked.connect(lambda _=False, k=key: self.pick_combat_mode(k))
            self.mode_group.addButton(b); self.mode_btns[key] = b
            mrow.addWidget(b)
        self.mode_btns["free"].setChecked(True)
        ol.addWidget(modes)
        self.mode_status = QLabel(); self.mode_status.setObjectName("Muted"); self.mode_status.setWordWrap(True)
        ol.addWidget(self.mode_status)
        self.combat = {"in_battle": False, "client": "", "mode": "free", "orbit": False, "can_select": False}
        self.on_combat_status(self.combat)
        if hasattr(ctl, "combat_cam_changed"):
            ctl.combat_cam_changed.connect(self.on_combat_status)
        self._combat_cam_controls(ol)                      # v1.2.5: direction style, shake, motion rate
        self.orbit_btn = button(t("orbit.toggle"), "view", primary=True)
        self.orbit_btn.setCheckable(True)
        self.orbit_btn.clicked.connect(lambda _=False: ctl.toggle_orbit())
        ol.addWidget(self.orbit_btn)
        # cinematic presets (1 click) + Auto-Orbit
        from src.ui.widgets.common import FlowLayout
        presets = QWidget(); presets.setObjectName("Bare")
        grid = FlowLayout(presets, hspacing=6, vspacing=6)            # wraps instead of cutting "Arena ..." in half
        grid.setContentsMargins(0, 0, 0, 0)
        self.preset_group = QButtonGroup(self); self.preset_group.setExclusive(True)
        self.preset_btns: dict[str, QPushButton] = {}
        for key in ("arena", "topdown", "lowhero", "free"):
            b = QPushButton(str(t(f"orbit.preset.{key}"))); b.setCheckable(True)
            b.setToolTip(str(t(f"orbit.preset.{key}_tip")))
            b.clicked.connect(lambda _=False, k=key: self.apply_preset(k))
            self.preset_group.addButton(b); self.preset_btns[key] = b
            grid.addWidget(b)
        ol.addWidget(presets)
        self.auto_orbit_btn = button(t("orbit.auto_orbit"), "rotate")
        self.auto_orbit_btn.setCheckable(True)
        self.auto_orbit_btn.setToolTip(str(t("orbit.auto_orbit_tip")))
        self.auto_orbit_btn.clicked.connect(lambda on: ctl.set_auto_orbit(bool(on)))
        ol.addWidget(self.auto_orbit_btn)
        self.orbit_sliders: dict[str, QSlider] = {}
        self.orbit_labels: dict[str, QLabel] = {}
        try:
            prefs = ctl.orbit_prefs()                           # v1.1.3: radius / height / speed / reverse saved
        except Exception:
            prefs = {}
        for key, lo, hi, val in (("radius", int(orb.MIN_RADIUS), int(orb.MAX_RADIUS), int(orb.DEFAULT_RADIUS)),
                                 ("height", int(orb.MIN_HEIGHT), int(orb.MAX_HEIGHT), int(orb.DEFAULT_HEIGHT)),
                                 ("angle", 0, 359, 0),
                                 ("speed", int(orb.MIN_SPEED), int(orb.MAX_SPEED), int(orb.DEFAULT_SPEED_DEG))):
            val = int(round(prefs.get(key, val)))
            lbl = QLabel(); lbl.setObjectName("Muted")
            s = QSlider(Qt.Orientation.Horizontal); s.setRange(lo, hi); s.setValue(val)
            s.valueChanged.connect(lambda v, k=key: self._orbit_changed(k, v))
            self.orbit_sliders[key] = s; self.orbit_labels[key] = lbl
            ol.addWidget(lbl); ol.addWidget(s)
            self._orbit_label(key, val)
        self.orbit_sliders["angle"].setToolTip(str(t("orbit.angle_tip")))
        self.orbit_sliders["speed"].setToolTip(str(t("orbit.speed_tip")))
        self.orbit_reverse = QCheckBox(t("orbit.reverse")); self.orbit_reverse.setChecked(bool(prefs.get("reverse")))
        self.orbit_reverse.toggled.connect(lambda v: self._orbit_changed("reverse", bool(v)))
        self.orbit_auto = QCheckBox(t("orbit.auto_rotate")); self.orbit_auto.setChecked(True)
        self.orbit_auto.toggled.connect(lambda v: ctl.set_orbit_config({"auto_rotate": bool(v)}))
        self.orbit_off = QCheckBox(t("orbit.auto_off")); self.orbit_off.setChecked(False)
        self.orbit_off.toggled.connect(lambda v: ctl.set_orbit_config({"auto_off": bool(v)}))
        ol.addWidget(self.orbit_reverse); ol.addWidget(self.orbit_auto); ol.addWidget(self.orbit_off)
        from PyQt6.QtCore import QTimer
        self._prefs_timer = QTimer(self); self._prefs_timer.setSingleShot(True); self._prefs_timer.setInterval(400)
        self._prefs_timer.timeout.connect(self.save_orbit_prefs)
        hl_ = QLabel(t("orbit.hint")); hl_.setObjectName("Muted"); hl_.setWordWrap(True)
        ol.addWidget(hl_); ol.addStretch(1)
        if hasattr(ctl, "orbit_changed"):
            ctl.orbit_changed.connect(self.on_orbit_status)

        # 3 columns when they fit, else 2 (Orbit packed under Utilities), else 1: never clipped, no horizontal scroll
        self.columns = ResponsiveColumns([left, right, oc], min_col=MIN_COL)
        self.camera_card, self.utilities_card = left, right
        area = QScrollArea(); area.setWidgetResizable(True); area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        holder = QWidget(); holder.setObjectName("Bare")
        hl = QVBoxLayout(holder); hl.setContentsMargins(0, 0, 8, 0)
        hl.addWidget(self.columns); hl.addStretch(1)
        area.setWidget(holder)
        self.root.addWidget(area, 1)

    def layout_keys(self) -> dict:
        return {"camera": self.camera_card, "utilities": self.utilities_card, "combat_orbit_cam": self.orbit_card,
                "orbit_presets": self.preset_btns["free"], "auto_orbit": self.auto_orbit_btn,
                "auto_rotate": self.orbit_auto, "combat_mode": self.mode_btns["spectator"],
                "orbit_reverse": self.orbit_reverse, "combat_cam_preset": self.cam_preset,
                "combat_cam_shake": self.cam_shake, "combat_cam_hz": self.cam_hz,
                "combat_cam_follow": self.cam_follow}

    # ---- v1.2.5: Combat Cam (style / shake / Hz), saved and sent live ----
    def _combat_cam_controls(self, ol):
        from PyQt6.QtWidgets import QComboBox, QSizePolicy
        from src import combat_cam as CC
        ctl = self.ctl
        lbl = QLabel(t("orbit.cam_style")); lbl.setObjectName("Section")
        ol.addWidget(lbl)
        self.cam_preset = QComboBox()
        self.cam_preset.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.cam_preset.setMinimumContentsLength(10)
        self.cam_preset.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for key in CC.PRESETS:
            self.cam_preset.addItem(str(t(f"orbit.cam_style.{key}")), key)
        self.cam_preset.setToolTip(str(t("orbit.cam_style_tip")))
        ol.addWidget(self.cam_preset)
        self.cam_style_hint = QLabel(); self.cam_style_hint.setObjectName("Muted"); self.cam_style_hint.setWordWrap(True)
        ol.addWidget(self.cam_style_hint)
        from PyQt6.QtWidgets import QCheckBox
        self.cam_follow = QCheckBox(str(t("orbit.cam_follow")))          # v1.3.0: Fluid orbit follows the casts
        self.cam_follow.setToolTip(str(t("orbit.cam_follow_tip")))
        ol.addWidget(self.cam_follow)
        self.cam_follow.toggled.connect(lambda v: ctl.set_combat_cam(follow_casts=bool(v)))
        self.cam_shake_lbl = QLabel(); self.cam_shake_lbl.setObjectName("Muted")
        self.cam_shake = QSlider(Qt.Orientation.Horizontal); self.cam_shake.setRange(0, 100)
        self.cam_shake.setToolTip(str(t("orbit.cam_shake_tip")))
        self.cam_hz_lbl = QLabel(); self.cam_hz_lbl.setObjectName("Muted")
        self.cam_hz = QSlider(Qt.Orientation.Horizontal); self.cam_hz.setRange(0, len(CC.HZ_CHOICES) - 1)
        self.cam_hz.setPageStep(1); self.cam_hz.setTickPosition(QSlider.TickPosition.TicksBelow); self.cam_hz.setTickInterval(1)
        self.cam_hz.setToolTip(str(t("orbit.cam_hz_tip")))
        for w in (self.cam_shake_lbl, self.cam_shake, self.cam_hz_lbl, self.cam_hz):
            ol.addWidget(w)
        self.cam_preset.currentIndexChanged.connect(
            lambda _=0: ctl.set_combat_cam(preset=self.cam_preset.currentData() or CC.DEFAULT_PRESET))
        self.cam_shake.valueChanged.connect(lambda v: self._cam_label_shake(v))
        self.cam_shake.sliderReleased.connect(lambda: ctl.set_combat_cam(shake=round(self.cam_shake.value() / 100, 2)))
        self.cam_shake.valueChanged.connect(
            lambda v: None if self.cam_shake.isSliderDown() else ctl.set_combat_cam(shake=round(v / 100, 2)))
        self.cam_hz.valueChanged.connect(lambda i: ctl.set_combat_cam(hz=CC.HZ_CHOICES[int(i)]))
        self.cam_hz.valueChanged.connect(lambda i: self._cam_label_hz(CC.HZ_CHOICES[int(i)]))
        ctl.settings_changed.connect(lambda ch: self.load_combat_cam() if set(ch) & {
            "combat_cam_preset", "combat_cam_shake", "combat_cam_hz", "combat_cam_follow_casts"} else None)
        self.load_combat_cam()

    def _cam_label_shake(self, v: int):
        self.cam_shake_lbl.setText(str(t("orbit.cam_shake", n=int(v))))

    def _cam_label_hz(self, hz: int):
        self.cam_hz_lbl.setText(str(t("orbit.cam_hz", n=int(hz))))

    def load_combat_cam(self):
        from src import combat_cam as CC
        try:
            cfg = self.ctl.combat_cam_config()
        except Exception:
            cfg = {"preset": CC.DEFAULT_PRESET, "shake": CC.DEFAULT_SHAKE, "hz": CC.DEFAULT_HZ,
                   "follow_casts": CC.DEFAULT_FOLLOW_CASTS}
        ws = (self.cam_preset, self.cam_shake, self.cam_hz, self.cam_follow)
        for w in ws:
            w.blockSignals(True)
        try:
            self.cam_preset.setCurrentIndex(max(0, self.cam_preset.findData(cfg["preset"])))
            self.cam_follow.setChecked(bool(cfg.get("follow_casts", CC.DEFAULT_FOLLOW_CASTS)))
            self.cam_follow.setEnabled(cfg["preset"] == "orbit")     # cinematic / extreme always follow
            if not self.cam_shake.isSliderDown():
                self.cam_shake.setValue(int(round(cfg["shake"] * 100)))
            self.cam_hz.setValue(CC.HZ_CHOICES.index(cfg["hz"]))
        finally:
            for w in ws:
                w.blockSignals(False)
        self._cam_label_shake(self.cam_shake.value())
        self._cam_label_hz(cfg["hz"])
        self.cam_style_hint.setText(str(t(f"orbit.cam_style.{cfg['preset']}_tip")))

    # ---- v1.1.3: in-combat freecam mode ----
    def pick_combat_mode(self, mode: str):
        if not self.combat.get("can_select"):
            self._show_mode(self.combat.get("mode", "free"))      # outside a duel the click changes nothing
            return
        self.ctl.set_combat_cam_mode(mode)

    def _show_mode(self, mode: str):
        b = self.mode_btns.get(mode if mode in self.mode_btns else "free")
        if b is not None and not b.isChecked():
            b.setChecked(True)

    def on_combat_status(self, d: dict):
        """CombatCamStatus: enable the selector only in a duel, mirror the running mode, explain why it is locked."""
        self.combat = {**self.combat, **dict(d or {})}
        fight = bool(self.combat.get("can_select", self.combat.get("in_battle")))
        tip = "" if fight else str(t("orbit.mode_locked_tip"))
        for key, b in self.mode_btns.items():
            b.setEnabled(fight)
            b.setToolTip(tip or str(t(f"orbit.mode.{key}_tip")))
        self._show_mode(str(self.combat.get("mode") or "free"))
        client = str(self.combat.get("client") or "")
        if fight:
            key = "orbit.mode_status_spectator" if self.combat.get("mode") == "spectator" else "orbit.mode_status_free"
            self.mode_status.setText(str(t(key, client=client or "-")))
        else:
            self.mode_status.setText(str(t("orbit.mode_status_idle", client=client or "-")))

    def save_orbit_prefs(self):
        prefs = {k: self.orbit_sliders[k].value() for k in ("radius", "height", "speed")}
        prefs["reverse"] = self.orbit_reverse.isChecked()
        try:
            self.ctl.save_orbit_prefs(prefs)
        except Exception:
            pass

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

    def _orbit_changed(self, key: str, v):
        if key in self.orbit_labels:
            self._orbit_label(key, v)
        self.ctl.set_orbit_config({key: v})
        if key in orb.PREF_KEYS:
            self._prefs_timer.start()                        # debounced: a slider drag is one write

    def on_orbit_status(self, on: bool):
        self.orbit_btn.blockSignals(True); self.orbit_btn.setChecked(bool(on)); self.orbit_btn.blockSignals(False)
        if not on:
            self.auto_orbit_btn.blockSignals(True); self.auto_orbit_btn.setChecked(False)
            self.auto_orbit_btn.blockSignals(False)

    def values(self) -> dict:
        return {k: e.text() for k, e in self.inputs.items()}

    def update_camera(self):
        self.ctl.set_camera(self.values())
