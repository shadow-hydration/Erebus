"""Camera page (native): position / anchor / distance fields + utilities.

Inputs are registered in `widget_tags` under the legacy tags (CamXInput ...): the backend fills them
through UpdateWindow, the entity popup reads/writes them."""
from __future__ import annotations

from PyQt6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QScrollArea, QVBoxLayout, QWidget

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
        body.addStretch(1)

        area = QScrollArea(); area.setWidgetResizable(True)
        holder = QWidget(); holder.setObjectName("Bare")
        hl = QVBoxLayout(holder); hl.setContentsMargins(0, 0, 8, 0)
        hl.addLayout(body); hl.addStretch(1)
        area.setWidget(holder)
        self.root.addWidget(area, 1)

    def values(self) -> dict:
        return {k: e.text() for k, e in self.inputs.items()}

    def update_camera(self):
        self.ctl.set_camera(self.values())
