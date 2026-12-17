"""Hotkeys page (native): every bindable action with live toggle state, binding, edit/clear."""
from __future__ import annotations

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtWidgets import QComboBox, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from src import targets as tgt
from src.ui import theme
from src.ui.controller import Controller, HotkeyAction
from src.ui.icons import icon
from src.ui.pages.base import Page
from src.ui.widgets.common import button
from src.ui.widgets.speed_slider import SpeedSlider
from src.ui.widgets.toggle_switch import ToggleSwitch
from src import i18n
from src.i18n import t


class StateLabel(QLabel):
    """Action name; setChecked() (called by the backend's UpdateWindow) lights it up as 'on'."""

    def __init__(self, text: str, dot: QLabel | None = None):
        super().__init__(text)
        self._checked, self._dot = False, dot
        self.listeners: list = []                 # callables(bool): switch / expandable panel follow the real state
        self.setChecked(False)

    def setChecked(self, on: bool):
        self._checked = bool(on)
        for fn in self.listeners:
            fn(self._checked)
        color = theme.OK if on else theme.TEXT
        self.setStyleSheet(f"color: {color}; font-weight: {600 if on else 400};")
        if self._dot is not None:
            self._dot.setStyleSheet(f"background: {theme.OK if on else theme.CARD_BORDER}; border-radius: 4px;")

    def isChecked(self) -> bool:
        return self._checked


def _icon_btn(name: str, tip: str) -> QPushButton:
    b = QPushButton(); b.setObjectName("IconBtn"); b.setToolTip(tip)
    b.setIcon(icon(name, theme.TEXT_MUTED, 14)); b.setIconSize(QSize(14, 14))
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


class HotkeysPage(Page):
    def __init__(self, ctl: Controller, registry=None, widget_tags: dict | None = None):
        super().__init__(t("page.controls.title"), t("page.controls.subtitle"))
        self.ctl = ctl
        self.registry = registry
        self.widget_tags = widget_tags if widget_tags is not None else {}
        self.key_labels: dict[str, QLabel] = {}
        self.row_widgets: dict[str, QWidget] = {}
        self.static_ids: set[str] = set()
        self._multi: list[QWidget] = []
        self._dyn_rows: dict[str, QWidget] = {}
        self._dyn_header: QLabel | None = None
        self._multi_cat: str = ""

        area = QScrollArea(); area.setWidgetResizable(True)
        body = QWidget(); body.setObjectName("Bare")
        self.col = QVBoxLayout(body); self.col.setContentsMargins(0, 0, 8, 0); self.col.setSpacing(10)
        area.setWidget(body)
        self.root.addWidget(area, 1)

        self.speed_slider = None                  # built inside the Speedhack row's expandable panel
        self.switches: dict[str, ToggleSwitch] = {}
        self.panels: dict[str, QWidget] = {}
        self.run_buttons: dict[str, QPushButton] = {}
        self.target_pills: dict[str, QComboBox] = {}
        self._target_boxes: dict[str, QWidget] = {}

        from src.ui.widgets.presets_strip import ClientStrip, PresetsCard
        self.client_strip = ClientStrip(ctl)
        self.presets = PresetsCard(ctl, self._switch_state)
        self.col.addWidget(self.client_strip)
        self.col.addWidget(self.presets)

        catalog = ctl.hotkey_catalog()
        self._multi_cat = catalog[2][0] if len(catalog) > 2 else ""
        for cat, actions in catalog:
            card, lay = self._card(cat)
            for a in actions:
                self.static_ids.add(a.id)
                row = self._row(a.id, a.name, a.icon, a.is_toggle, a.tag, removable=False)
                lay.addWidget(row)
                if cat == self._multi_cat:
                    self._multi.append(row)
            self.col.addWidget(card)
            if cat == self._multi_cat:
                self._multi.append(card.findChild(QLabel, "Section"))
        self._other_card, self._other_lay = self._card(ctl.translate('cat_other'))
        self._other_card.setVisible(False)
        self.col.addWidget(self._other_card)
        self.col.addStretch(1)

        foot = QHBoxLayout()
        self.reset_btn = button(ctl.translate('reset_defaults'), "retry")
        self.reset_btn.clicked.connect(ctl.reset_hotkeys)
        foot.addWidget(self.reset_btn); foot.addStretch(1)
        self.root.addLayout(foot)

        ctl.clients_changed.connect(self.refresh_targets)
        ctl.settings_changed.connect(self._on_settings)
        self.refresh_targets()
        ctl.hotkeys_changed.connect(self.refresh_bindings)
        if registry is not None:
            registry.add_dynamic_hk_row = self.add_dynamic_row
        self.update_multi_client_state(0)
        self.apply_keybind_visibility()
        self._sync_overlay_hint()
        i18n.on_change(self._relang)

    def _switch_state(self, aid: str) -> bool:
        sw = self.switches.get(aid)
        return bool(sw is not None and sw.is_on())

    # ---- construction ----
    def _card(self, title: str):
        card = QFrame(); card.setObjectName("Group")
        lay = QVBoxLayout(card); lay.setContentsMargins(0, 12, 0, 8); lay.setSpacing(2)
        sec = QLabel(title.upper()); sec.setObjectName("Section")
        lay.addWidget(sec)
        return card, lay

    # action -> (link text, sidebar page) shown on the row
    LINKS = {"toggle_combat": ("controls.configure", "combat"), "toggle_questing": ("controls.configure", "settings"),
             "toggle_sigil": ("controls.configure", "settings"), "toggle_freecam": ("controls.camera_link", "camera")}
    PANEL_FOR = ("toggle_speed", "toggle_freecam")

    def _row(self, aid: str, name: str, icon_name: str, is_toggle: bool, tag: str, removable: bool,
             category: str = "") -> QWidget:
        w = QWidget(); w.setObjectName("Bare")
        outer = QVBoxLayout(w); outer.setContentsMargins(0, 0, 0, 0); outer.setSpacing(0)
        line = QWidget(); line.setObjectName("Bare")
        h = QHBoxLayout(line); h.setContentsMargins(0, 3, 0, 3); h.setSpacing(10)
        outer.addWidget(line)
        ico = QLabel(); ico.setFixedWidth(20)
        ico.setPixmap(icon(icon_name, theme.TEXT_MUTED, 16).pixmap(QSize(16, 16)))
        h.addWidget(ico)
        switch = None
        if is_toggle:
            switch = ToggleSwitch()
            switch.setToolTip(t("controls.switch_tip"))
            switch.clicked_on.connect(lambda _want, a=aid: self.ctl.trigger(a))
            h.addWidget(switch)
            self.switches[aid] = switch
        label = StateLabel(f"{category} > {name}" if category else name, None)
        label.setCursor(Qt.CursorShape.PointingHandCursor)
        label.mousePressEvent = lambda e, a=aid: self.ctl.trigger(a)
        if is_toggle and tag:
            self.widget_tags[f'{tag}Status'] = label
        if switch is not None:
            label.listeners.append(switch.set_on)
        h.addWidget(label, 1)

        feature = tgt.ACTION_FEATURE.get(aid) if is_toggle else None
        if feature:
            box = QWidget(); box.setObjectName("Bare")
            bl = QHBoxLayout(box); bl.setContentsMargins(0, 0, 0, 0); bl.setSpacing(6)
            cap = QLabel(t("ui.target")); cap.setObjectName("Muted"); bl.addWidget(cap)
            pill = QComboBox(); pill.setObjectName("TargetPill"); pill.setFixedSize(124, 24)
            pill.setToolTip(t("controls.target_tip"))
            pill.setStyleSheet(f"QComboBox#TargetPill {{ background: {theme.CARD}; border: 1px solid {theme.CARD_BORDER};"
                               f" border-radius: 12px; padding: 0 10px; color: {theme.TEXT}; }}"
                               f"QComboBox#TargetPill:hover {{ border-color: {theme.ACCENT}; }}"
                               f"QComboBox#TargetPill::drop-down {{ width: 16px; border: none; }}")
            pill.activated.connect(lambda _i, f=feature, p=pill: self.ctl.set_target(f, p.currentData()))
            bl.addWidget(pill)
            h.addWidget(box)
            self.target_pills[feature] = pill
            self._target_boxes[feature] = box
            box.setVisible(False)

        link = self.LINKS.get(aid) if is_toggle else None
        if is_toggle and not link:
            ph = QLabel(); ph.setFixedWidth(88); h.addWidget(ph)         # keeps the Target pills in one column
        if link:
            lb = QPushButton(t(link[0])); lb.setFlat(True); lb.setCursor(Qt.CursorShape.PointingHandCursor); lb.setFixedWidth(88)
            lb.setStyleSheet(f"QPushButton {{ color: {theme.ACCENT}; border: none; background: transparent; padding: 0 4px; }}"
                             f"QPushButton:hover {{ color: {theme.ACCENT_HOVER}; }}")
            lb.clicked.connect(lambda _=False, k=link[1]: self.ctl.navigate.emit(k))
            h.addWidget(lb)

        panel = None
        if is_toggle and aid in self.PANEL_FOR:
            panel = self._panel(aid)
            outer.addWidget(panel)
            self.panels[aid] = panel
            chev = _icon_btn("arrowdown", t("controls.show_hide"))
            state = {"user": False}

            def sync(_on=None, p=panel, l=label, st=state):
                p.setVisible(l.isChecked() or st["user"])

            def flip(_=False, st=state, s=sync):
                st["user"] = not st["user"]; s()
            chev.clicked.connect(flip)
            label.listeners.append(sync)
            sync()
            h.addWidget(chev)
        elif is_toggle:
            sp = QLabel(); sp.setFixedWidth(28); h.addWidget(sp)

        if not is_toggle and not removable:
            run = QPushButton(t("ui.run")); run.setObjectName("SmallBtn"); run.setFixedHeight(24)
            run.setCursor(Qt.CursorShape.PointingHandCursor)
            run.setStyleSheet(f"QPushButton {{ background: {theme.CARD}; border: 1px solid {theme.CARD_BORDER}; border-radius: 5px;"
                              f" padding: 0 12px; color: {theme.TEXT}; }} QPushButton:hover {{ border-color: {theme.ACCENT}; }}")
            run.clicked.connect(lambda _=False, a=aid: self.ctl.trigger(a))
            h.addWidget(run)
            self.run_buttons[aid] = run
        key = QLabel(self.ctl.binding_text(aid)); key.setObjectName("Badge")
        key.setMinimumWidth(80); key.setAlignment(Qt.AlignmentFlag.AlignCenter)
        h.addWidget(key)
        self.key_labels[aid] = key
        if self.registry is not None:
            self.registry.key_labels[aid] = key
            self.registry.row_widgets[aid] = w
        edit = _icon_btn("pencil", self.ctl.translate('bind_hotkey'))
        edit.clicked.connect(lambda _=False, a=aid: self.capture(a))
        h.addWidget(edit)
        if removable:
            clear = _icon_btn("close", self.ctl.translate('unbind_hotkey'))
            clear.clicked.connect(lambda _=False, a=aid: self.clear(a))
            h.addWidget(clear)
            if self.registry is not None:
                self.registry.clear_btns[aid] = clear
        else:
            spacer = QLabel(); spacer.setFixedWidth(28); h.addWidget(spacer)
        self.row_widgets[aid] = w
        if self.ctl.setting("show_keybinds", True) is False:
            key.setVisible(False)
        return w

    def _panel(self, aid: str) -> QWidget:
        p = QFrame(); p.setObjectName("Bare")
        lay = QHBoxLayout(p); lay.setContentsMargins(50, 2, 8, 8); lay.setSpacing(10)
        if aid == "toggle_speed":
            self.speed_slider = SpeedSlider(self.ctl)
            lay.addWidget(self.speed_slider, 1)
        else:
            lbl = QLabel(t("ui.free_camera_is_on_fly_with_the_mouse_and_was")); lbl.setObjectName("Muted")
            lay.addWidget(lbl, 1)
            self.freecam_speed_lbl = QLabel(t("controls.freecam_speed", speed="1.00")); self.freecam_speed_lbl.setObjectName("Mono")
            self.freecam_speed_lbl.setToolTip(t("controls.freecam_speed_tip"))
            self.ctl.freecam_speed_changed.connect(
                lambda v: self.freecam_speed_lbl.setText(t("controls.freecam_speed", speed=f"{v:.2f}")))
            lay.addWidget(self.freecam_speed_lbl)
            b = button(t("controls.open_camera"), "camera")
            b.clicked.connect(lambda _=False: self.ctl.navigate.emit("camera"))
            lay.addWidget(b)
        return p

    # ---- behaviour ----
    def _sync_overlay_hint(self):
        """Reminder of the current show/hide window key (title tooltip), so a remapped key is not forgotten."""
        tip = t("controls.overlay_hint", shortcut=self.ctl.overlay_hotkey())
        self.title_label.setToolTip(tip)
        self.setToolTip(tip)

    def _relang(self, _code=None):
        self._sync_overlay_hint()
        self.refresh_targets()                          # `All` / `Active` entries are combo items, not bound widgets

    def _on_settings(self, ch: dict):
        if "automation_targets" in ch:
            self.refresh_targets()
        if "show_keybinds" in ch:
            self.apply_keybind_visibility()
        if "overlay_hotkey" in ch:
            self._sync_overlay_hint()

    def apply_keybind_visibility(self):
        show = self.ctl.setting("show_keybinds", True) is not False
        for lbl in self.key_labels.values():
            lbl.setVisible(show)

    def refresh_targets(self, _clients=None):
        """`All` + one entry per hooked client (character name, slot label until it is known). A saved choice that is no
        longer hooked shows as All (the backend falls back the same way) but stays saved for when it returns."""
        hooked = [c for c in self.ctl.clients() if c.hook_state == "ok"]
        opts = [("All", tgt.ALL)] + [(c.character or c.label or c.title, tgt.option_key(c.character, c.label)) for c in hooked]
        for feature, pill in self.target_pills.items():
            saved = self.ctl.target_for(feature).lower()
            pill.blockSignals(True)
            pill.clear()
            f_opts = opts[:1] + [("Active", "active")] + opts[1:] if feature == "speedhack" else opts
            for text, key in f_opts:
                pill.addItem(t("controls.all") if key == tgt.ALL else (t("controls.active") if key == "active" else text), key)
            idx = next((i for i, (_t, k) in enumerate(f_opts) if k.lower() == saved), 0)
            pill.setCurrentIndex(idx)
            pill.setToolTip(t("controls.run_on", name=pill.currentText()))
            pill.blockSignals(False)
            self._target_boxes[feature].setVisible(len(hooked) >= 2)

    def capture(self, aid: str):
        from src.gui.widgets import HotkeyCapture
        dlg = HotkeyCapture(self.ctl.action_name(aid), self.ctl.hotkey_bindings(), aid,
                            tl=self.ctl.translate, parent=self.window())
        dlg.captured.connect(lambda key, mods, a=aid: self._rebind(a, key, mods))
        dlg.exec()

    def _rebind(self, aid, key, mods):
        if key and self.ctl.overlay_conflict(key, mods):
            from PyQt6.QtWidgets import QMessageBox
            QMessageBox.warning(self.window(), t("controls.overlay_conflict_title"),
                                t("controls.overlay_conflict", shortcut=self.ctl.overlay_hotkey()))
            return
        self.ctl.rebind(aid, key or None, mods)

    def clear(self, aid: str):
        self.ctl.rebind(aid, None, None)
        w = self._dyn_rows.get(aid)
        if w is not None:
            w.setVisible(False)
        self._other_card.setVisible(any(r.isVisibleTo(self._other_card) for r in self._dyn_rows.values()))

    def refresh_bindings(self):
        for aid, lbl in self.key_labels.items():
            lbl.setText(self.ctl.binding_text(aid))
        for aid, w in self._dyn_rows.items():
            if self.ctl.hotkey_bindings().get(aid):
                w.setVisible(True)
        if self._dyn_rows:
            self._other_card.setVisible(any(r.isVisibleTo(self._other_card) for r in self._dyn_rows.values()))

    def add_dynamic_row(self, aid: str):
        """Row for an action bound from elsewhere (right-click menus, palette)."""
        if aid in self._dyn_rows:
            self._dyn_rows[aid].setVisible(True)
            self.row_widgets[aid] = self._dyn_rows[aid]
            if self.registry is not None:
                self.registry.row_widgets[aid] = self._dyn_rows[aid]
        else:
            meta = (self.registry.meta.get(aid, {}) if self.registry is not None else {})
            row = self._row(aid, meta.get('name', aid), "custom", False, "", removable=True,
                            category=meta.get('category', '') or "")
            self._other_lay.addWidget(row)
            self._dyn_rows[aid] = row
        self._other_card.setVisible(True)

    def update_multi_client_state(self, client_count: int):
        enabled = client_count > 1
        for w in self._multi:
            if w is None:
                continue
            w.setEnabled(enabled)
            if enabled:
                w.setGraphicsEffect(None)
            else:
                fx = QGraphicsOpacityEffect(w); fx.setOpacity(0.35); w.setGraphicsEffect(fx)

    def exports(self) -> dict:
        return {'add_dynamic_hk_row': self.add_dynamic_row, 'static_ids': self.static_ids,
                'update_multi_client_state': self.update_multi_client_state, 'retheme': lambda: None}
