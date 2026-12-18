"""Dev Utils page (native): teleport / navigation / misc tools as ordered cards, mass actions,
diagnostics and an empty slot for future reverse-engineering tools.

Inputs are registered in `widget_tags` under the legacy tags (XInput, ZoneInput, WorldInput, scale ...): the
backend fills them through UpdateWindow and the entity popup writes `EntityTPGIDInput`. Button labels are the
legacy ones, so hotkey ids (slug of the label) are unchanged."""
from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QLineEdit, QScrollArea, QVBoxLayout, QWidget)

from src.ui import theme
from src.ui.controller import Controller
from src.ui.pages.base import Page
from src.ui.widgets.common import advanced_header, button, card, icon_label
from src.i18n import t

from src import worlds as _worlds

WORLDS = list(_worlds.STATIC_WORLDS)        # static catalogue up to Ahmarra; live worlds are merged in at runtime
ACTION_W = 150          # action buttons share one width so they form a column right of their inputs
PET_WORLDS = ['WizardCity', 'Krokotopia', 'Marleybone', 'Mooshu', 'Dragonspyre']


class DevUtilsPage(Page):
    def __init__(self, ctl: Controller, widget_tags: dict | None = None):
        super().__init__(t("page.devutils.title"), t("page.devutils.subtitle"))
        self.ctl = ctl
        self.widget_tags = widget_tags if widget_tags is not None else {}
        tl = ctl.translate
        self.inputs: dict = {}
        self.mass_buttons: list = []
        self.root.insertLayout(2, advanced_header(ctl, "Utilities"))

        # ---- teleport ----
        tp, tpl = card(tl('tp_utils'))
        for label, tag, ico in (("X", "XInput", "axis"), ("Y", "YInput", "axis"), ("Z", "ZInput", "axis"),
                                (tl('yaw'), "YawInput", "rotate"), (tl('entity_name'), "EntityTPInput", "user"),
                                ("GID", "EntityTPGIDInput", "hash")):
            tpl.addLayout(self._line(label, tag, ico))
        self.tp_btn = self._action(tl('custom_tp'), "teleport", self.custom_tp, primary=True)
        tpl.addWidget(self.tp_btn)

        # ---- navigation ----
        nav, nl = card(tl('navigation'))
        self.zone_btn = self._action(tl('go_to_zone'), "goal", self.go_zone)
        self.world_btn = self._action(tl('go_to_world'), "globe", self.go_world)
        nl.addLayout(self._line(tl('zone_name'), "ZoneInput", "map", self.zone_btn))
        nl.addLayout(self._combo(tl('world_name'), "WorldInput", "globe", _worlds.all_worlds(), self.world_btn))
        if hasattr(ctl, "worlds_changed"):
            ctl.worlds_changed.connect(self._refresh_worlds)
        self.bazaar_btn = self._action(tl('go_to_bazaar'), "locate", lambda: ctl.go_to_bazaar(False))
        nl.addWidget(self.bazaar_btn)

        # ---- misc ----
        misc, ml = card(tl('misc'))
        self.scale_btn = self._action(tl('set_scale'), "check", self.set_scale)
        ml.addLayout(self._line(tl('scale'), "scale", "scale", self.scale_btn))
        ml.addLayout(self._combo(tl('select_pet_world'), "PetWorldInput", "paw", PET_WORLDS))
        self.pet_combo = self.inputs["PetWorldInput"]
        self.pet_combo.currentTextChanged.connect(ctl.set_pet_world)
        self.potions_btn = self._action(tl('refill_potions'), "flask", lambda: ctl.refill_potions(False))
        ml.addWidget(self.potions_btn)

        # ---- mass ----
        mass, mal = card(t("ui.all_clients"))
        hint = QLabel(t("ui.needs_more_than_one_hooked_client")); hint.setObjectName("Muted")
        mal.addWidget(hint)
        for key, icon_name, cb in (('mass_go_to_zone', "goal", self.mass_zone), ('mass_go_to_world', "globe", self.mass_world),
                                   ('mass_go_to_bazaar', "locate", lambda: ctl.go_to_bazaar(True)),
                                   ('mass_refill_potions', "flask", lambda: ctl.refill_potions(True))):
            b = self._action(tl(key), icon_name, cb)
            self.mass_buttons.append(b)
            mal.addWidget(b)
        self.update_mass_state(0)

        # ---- diagnostics ----
        diag, dl = card(t("ui.diagnostics"))
        d = QLabel(t("ui.logs_every_character_name_source_for_each_ho")); d.setObjectName("Muted")
        d.setWordWrap(True)
        self.diag_btn = button(t("ui.diagnose_name"), "search")
        self.diag_btn.clicked.connect(lambda _=False: ctl.diagnose_name())
        dl.addWidget(d); dl.addWidget(self.diag_btn)

        # ---- engine health dashboard (native engine of the selected client) ----
        from src.ui.widgets.engine_health import EngineHealthPanel
        self.health_card, hcl = card(t("health.title"))
        self.engine_health = EngineHealthPanel(ctl)
        hcl.addWidget(self.engine_health)

        # ---- RE tools: empty extensible slot ----
        self.re_card, self.re_layout = card(t("ui.reverse_engineering_tools"))
        self.re_empty = QLabel(t("ui.no_tools_installed_add_one_with_devutilspage"))
        self.re_empty.setObjectName("Muted"); self.re_empty.setWordWrap(True)
        self.re_layout.addWidget(self.re_empty)
        self.re_studio_btn = button(t("ui.re_studio"), "restudio")
        self.re_studio_btn.setToolTip(t("devutils.re_hint"))
        self.re_studio_btn.clicked.connect(lambda _=False: ctl.navigate.emit("restudio"))
        self.re_layout.addWidget(self.re_studio_btn)

        from src.ui.widgets.common import ResponsiveColumns
        cols = ResponsiveColumns([tp, nav, misc, mass, diag], min_col=320, max_cols=2)   # 2 columns, 1 when narrow

        holder = QWidget(); holder.setObjectName("Bare")
        hl = QVBoxLayout(holder); hl.setContentsMargins(0, 0, 8, 0); hl.setSpacing(14)
        hl.addWidget(self.health_card); hl.addWidget(cols); hl.addWidget(self.re_card); hl.addStretch(1)
        area = QScrollArea(); area.setWidgetResizable(True); area.setWidget(holder)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.root.addWidget(area, 1)

    def layout_keys(self) -> dict:
        return {"engine_health": self.engine_health, "check_now": self.engine_health.check_btn,
                "copy_report": self.engine_health.copy_btn}

    # ---- builders ----
    @staticmethod
    def _tail(row: QHBoxLayout, action) -> None:
        if action is not None:
            action.setFixedWidth(ACTION_W)
            row.addWidget(action)

    def _line(self, label: str, tag: str, ico: str, action=None) -> QHBoxLayout:
        row = QHBoxLayout(); row.setSpacing(8)
        e = QLineEdit(); e.setPlaceholderText(label)
        self.inputs[tag] = e
        self.widget_tags[tag] = e
        row.addWidget(icon_label(ico)); row.addWidget(e, 1)
        self._tail(row, action)
        return row

    def _combo(self, label: str, tag: str, ico: str, items: list, action=None) -> QHBoxLayout:
        row = QHBoxLayout(); row.setSpacing(8)
        c = QComboBox(); c.addItems(items); c.setCurrentText('WizardCity'); c.setToolTip(label)
        self.inputs[tag] = c
        self.widget_tags[tag] = c
        row.addWidget(icon_label(ico)); row.addWidget(c, 1)
        self._tail(row, action)
        return row

    def _refresh_worlds(self, names=None):
        c = self.inputs["WorldInput"]
        cur = c.currentText()
        c.blockSignals(True); c.clear(); c.addItems(_worlds.all_worlds()); c.setCurrentText(cur or 'WizardCity'); c.blockSignals(False)

    def _action(self, text: str, icon_name: str, cb, primary: bool = False):
        b = button(text, icon_name, primary=primary)
        b.clicked.connect(lambda _=False, f=cb: f())
        self.ctl.bind(b, text, cb)
        return b

    # ---- actions ----
    def custom_tp(self):
        i = self.inputs
        self.ctl.custom_teleport({"x": i["XInput"].text(), "y": i["YInput"].text(), "z": i["ZInput"].text(),
                                  "yaw": i["YawInput"].text(), "entity": i["EntityTPInput"].text(),
                                  "gid": i["EntityTPGIDInput"].text()})

    def go_zone(self): self.ctl.go_to_zone(False, self.inputs["ZoneInput"].text())
    def go_world(self): self.ctl.go_to_world(False, self.inputs["WorldInput"].currentText())
    def mass_zone(self): self.ctl.go_to_zone(True, self.inputs["ZoneInput"].text())
    def mass_world(self): self.ctl.go_to_world(True, self.inputs["WorldInput"].currentText())
    def set_scale(self): self.ctl.set_scale(self.inputs["scale"].text())

    def update_mass_state(self, client_count: int):
        for b in self.mass_buttons:
            b.setEnabled(client_count > 1)

    def add_re_tool(self, title: str, widget: QWidget):
        """Mount a future reverse-engineering tool as a titled block inside the RE card."""
        self.re_empty.hide()
        t = QLabel(title.upper()); t.setObjectName("Section")
        self.re_layout.addWidget(t)
        self.re_layout.addWidget(widget)

    def exports(self) -> dict:
        return {"update_mass_state": self.update_mass_state, "retheme": lambda: None}
