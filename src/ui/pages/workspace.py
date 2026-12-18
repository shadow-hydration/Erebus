"""Workspace page (native): profiles, saved waypoints, 1-click window tiling."""
from __future__ import annotations

from PyQt6.QtWidgets import (QAbstractItemView, QComboBox, QDoubleSpinBox, QFileDialog, QHBoxLayout, QHeaderView,
                             QLabel, QLineEdit, QTableWidget, QTableWidgetItem, QWidget)

from src.ui import theme
from src.ui.controller import Controller
from src.ui.pages.base import Page
from src.ui.widgets.common import FlowLayout, button, card, icon_button, wrap_in_vscroll
from src import i18n
from src.i18n import t

TILES = (("workspace.tile1", "focus", "tile1"), ("workspace.tile2", "split", "tile2"), ("workspace.tile4", "grid", "tile4"))


class WorkspacePage(Page):
    def __init__(self, ctl: Controller):
        super().__init__(t("page.workspace.title"), t("page.workspace.subtitle"))
        self.ctl = ctl

        # ---- multi-client sync bar: first thing on the page, boxed + accent edge (never buried below the fold) ----
        from src.ui.widgets.sync_bar import SyncBar
        self.sync_bar = SyncBar(ctl)
        self.root.addWidget(self.sync_bar)

        # ---- profile ----
        pc, pl = card(t("ui.profile"))
        top = QHBoxLayout()
        self.profile = QComboBox(); self.profile.addItems(ctl.profile_names())
        self.apply_btn = button(t("ui.apply"), "check", primary=True)
        top.addWidget(self.profile, 1); top.addWidget(self.apply_btn)
        pl.addLayout(top)
        self.bot_edit = self._path_row(pl, "Bot", t("workspace.pick_bot"))
        self.combat_edit = self._path_row(pl, "Combat", t("workspace.pick_combat"))
        sr = QHBoxLayout()
        lab = QLabel(t("ui.speed")); lab.setFixedWidth(64); lab.setObjectName("Muted")
        self.speed = QDoubleSpinBox(); self.speed.setRange(1.0, 50.0); self.speed.setDecimals(1)
        self.speed.setSingleStep(0.5); self.speed.setFixedWidth(90)
        sr.addWidget(lab); sr.addWidget(self.speed); sr.addStretch(1)
        pl.addLayout(sr)
        self.root.addWidget(pc)

        # ---- waypoints ----
        wc, wl = card(t("ui.waypoints"))
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels([t("workspace.col_name"), t("workspace.col_zone"), "XYZ"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setMinimumHeight(150)
        wl.addWidget(self.table, 1)
        wr = QHBoxLayout()
        self.name_edit = QLineEdit(); self.name_edit.setPlaceholderText(t("workspace.name_ph"))
        self.save_btn = button(t("ui.save_here"), "pin")
        self.tp_btn = button(t("ui.teleport"), "teleport")
        self.del_btn = icon_button("trash", t("workspace.delete_wp"))
        for w in (self.save_btn, self.tp_btn, self.del_btn):
            w.setEnabled(w is self.save_btn)
        wr.addWidget(self.name_edit, 1); wr.addWidget(self.save_btn); wr.addWidget(self.tp_btn); wr.addWidget(self.del_btn)
        wl.addLayout(wr)
        self.root.addWidget(wc)

        # ---- tiling ----
        tc, tl_ = card(t("ui.tiling"))
        tiles = QWidget(); tiles.setObjectName("Bare")
        row = FlowLayout(tiles, hspacing=8, vspacing=8)                  # wraps on narrow windows
        row.setContentsMargins(0, 0, 0, 0)
        self.tile_btns = {}
        for label, preset, ico in TILES:
            b = button(t(label), ico); self.tile_btns[preset] = b
            b.clicked.connect(lambda _=False, p=preset: ctl.tile_clients(p, self.monitor.currentIndex()))
            row.addWidget(b)
        self.monitor = QComboBox(); self.monitor.addItems([t("workspace.monitor", n=1), t("workspace.monitor", n=2), t("workspace.monitor", n=3)])
        row.addWidget(self.monitor)
        tl_.addWidget(tiles)
        self.root.addWidget(tc)
        self.root.addStretch(1)
        wrap_in_vscroll(self)                    # compact windows scroll vertically; nothing is cut at the bottom

        # ---- wiring ----
        self.profile.currentTextChanged.connect(lambda _t: self.load_profile())
        self.speed.editingFinished.connect(self.save_profile)
        self.apply_btn.clicked.connect(lambda: self.apply_profile())
        self.save_btn.clicked.connect(self._do_save)
        self.name_edit.returnPressed.connect(self._do_save)
        self.tp_btn.clicked.connect(self._do_tp)
        self.table.cellDoubleClicked.connect(lambda *_: self._do_tp())
        self.del_btn.clicked.connect(self._do_delete)
        self.table.itemSelectionChanged.connect(self._sel_changed)
        ctl.waypoints_changed.connect(self.set_waypoints)

        self.profile.setCurrentText(ctl.active_profile())
        self.load_profile()
        self.set_waypoints(ctl.waypoints())
        i18n.on_change(self._relang)

    def _relang(self, _code=None):
        self.table.setHorizontalHeaderLabels([t("workspace.col_name"), t("workspace.col_zone"), "XYZ"])
        for i in range(self.monitor.count()):
            self.monitor.setItemText(i, str(t("workspace.monitor", n=i + 1)))

    # ---- profile ----
    def _path_row(self, lay, label: str, tip: str = "") -> QLineEdit:
        r = QHBoxLayout()
        lab = QLabel(label); lab.setFixedWidth(64); lab.setObjectName("Muted")
        e = QLineEdit()
        b = icon_button("folder", tip or f"Pick {label.lower()} script")
        r.addWidget(lab); r.addWidget(e, 1); r.addWidget(b)
        lay.addLayout(r)

        def pick():
            p, _ = QFileDialog.getOpenFileName(self.window(), label, "", "Text (*.txt);;All (*)")
            if p:
                e.setText(p)
                self.save_profile()
        b.clicked.connect(pick)
        e.editingFinished.connect(self.save_profile)
        e.pick = pick
        return e

    def load_profile(self):
        name = self.profile.currentText()
        p = self.ctl.profile(name)
        self.bot_edit.setText(p.get("bot", ""))
        self.combat_edit.setText(p.get("combat", ""))
        self.speed.setValue(float(p.get("speed", 1.0 if name == "Pet" else 5.0)))

    def save_profile(self):
        self.ctl.save_profile(self.profile.currentText(), self.bot_edit.text().strip(),
                              self.combat_edit.text().strip(), self.speed.value())

    def apply_profile(self, name: str | None = None):
        if name:
            self.profile.setCurrentText(name)
        self.save_profile()
        self.ctl.apply_profile(self.profile.currentText())

    # ---- waypoints ----
    def set_waypoints(self, items: list):
        self.table.setRowCount(len(items))
        for r, w in enumerate(items):
            for c, v in enumerate((w["name"], w["zone"], f"{w['x']:.1f}, {w['y']:.1f}, {w['z']:.1f}")):
                self.table.setItem(r, c, QTableWidgetItem(v))
        self._sel_changed()

    def _cur(self) -> str | None:
        wps, r = self.ctl.waypoints(), self.table.currentRow()
        return wps[r]["name"] if 0 <= r < len(wps) and self.table.selectedItems() else None

    def _sel_changed(self):
        on = self._cur() is not None
        self.tp_btn.setEnabled(on); self.del_btn.setEnabled(on)

    def _do_save(self):
        n = self.name_edit.text().strip()
        if n:
            self.ctl.save_waypoint(n)
            self.name_edit.clear()

    def _do_tp(self):
        n = self._cur()
        if n:
            self.ctl.teleport_waypoint(n)

    def _do_delete(self):
        n = self._cur()
        if n:
            self.ctl.delete_waypoint(n)

    def layout_keys(self) -> dict:
        return {"sync_bar": self.sync_bar, "sync_follow": self.sync_bar.follow_btn, "sync_stop": self.sync_bar.stop_btn,
                "sync_sigil_exit": self.sync_bar.sigil_exit, "sync_formation": self.sync_bar.formation,
                "profile": self.apply_btn, "waypoints": self.table}

    def exports(self) -> dict:
        return {'set_waypoints': self.ctl.set_waypoints, 'apply_profile': self.apply_profile,
                'waypoints': self.ctl.waypoints()}
