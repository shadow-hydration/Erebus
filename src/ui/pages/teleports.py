"""Teleports page: World -> Zone -> Waypoint list with quick search, TP buttons and user waypoints (add / edit / delete).

Data and rules live in `src.teleports`; the actual teleport runs on the backend (`Controller.teleport_to`), which
refuses to teleport when the client is in another zone than the waypoint."""
from __future__ import annotations

from PyQt6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
                             QHeaderView, QLabel, QLineEdit, QTableWidget, QTableWidgetItem, QWidget)

from src.teleports import Point
from src.ui.controller import Controller
from src.ui.pages.base import Page
from src.ui.widgets.common import button, card, icon_button
from src.i18n import t


class PointDialog(QDialog):
    """Name + World + Zone of a waypoint (new position or edit)."""

    def __init__(self, book, parent=None, *, title: str, world: str = "", zone: str = "", name: str = ""):
        super().__init__(parent)
        self.setWindowTitle(title)
        form = QFormLayout(self)
        self.name = QLineEdit(name); self.name.setPlaceholderText(t("tp.name"))
        self.world = QComboBox(); self.world.setEditable(True)
        self.zone = QComboBox(); self.zone.setEditable(True)
        for wid, wname in book.worlds():
            self.world.addItem(wname, wid)
        self._book = book
        self.world.currentIndexChanged.connect(lambda _=0: self._fill_zones())
        i = self.world.findData(world)
        if i >= 0:
            self.world.setCurrentIndex(i)
        elif world:
            self.world.setEditText(world)
        self._fill_zones()
        if zone:
            j = self.zone.findData(zone)
            self.zone.setCurrentIndex(j) if j >= 0 else self.zone.setEditText(zone)
        form.addRow(t("tp.name"), self.name)
        form.addRow(t("tp.world"), self.world)
        form.addRow(t("tp.zone"), self.zone)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self._ok)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)

    def _fill_zones(self):
        wid = self.world.currentData() or ""
        self.zone.clear()
        for zid, zname in self._book.zones(wid):
            self.zone.addItem(zname, zid)

    def _ok(self):
        if self.name.text().strip():
            self.accept()

    def values(self) -> tuple[str, str, str]:
        """(world id, zone id, name); free text typed by the user is used as-is."""
        w = self.world.currentData() if self.world.currentText() == self.world.itemText(self.world.currentIndex()) else None
        z = self.zone.currentData() if self.zone.currentText() == self.zone.itemText(self.zone.currentIndex()) else None
        return (w or self.world.currentText().strip(), z or self.zone.currentText().strip(), self.name.text().strip())


class TeleportsPage(Page):
    def __init__(self, ctl: Controller):
        super().__init__(t("page.teleports.title"), t("page.teleports.subtitle"))
        self.ctl = ctl
        self.book = ctl.teleport_book()
        self._rows: list[Point] = []

        fc, fl = card(t("tp.filters"))
        row = QHBoxLayout(); row.setSpacing(8)
        self.world = QComboBox(); self.zone = QComboBox()
        self.world.setMinimumWidth(170); self.zone.setMinimumWidth(190)
        self.current_btn = button(t("tp.current_zone"), "locate")
        self.search = QLineEdit(); self.search.setPlaceholderText(t("tp.search_ph")); self.search.setClearButtonEnabled(True)
        for lbl, w in ((t("tp.world"), self.world), (t("tp.zone"), self.zone)):
            row.addWidget(QLabel(lbl)); row.addWidget(w)
        row.addWidget(self.current_btn); row.addWidget(self.search, 1)
        fl.addLayout(row)
        self.root.addWidget(fc)

        lc, ll = card(t("tp.points"))
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels([t("tp.col_name"), t("tp.col_place"), "XYZ", ""])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setMinimumHeight(180)
        ll.addWidget(self.table, 1)
        self.empty = QLabel(t("tp.empty")); self.empty.setObjectName("PageSub"); self.empty.setWordWrap(True)
        ll.addWidget(self.empty)
        bar = QHBoxLayout()
        self.save_btn = button(t("tp.save_pos"), "pin", primary=True)
        self.status = QLabel(""); self.status.setObjectName("PageSub"); self.status.setWordWrap(True)
        bar.addWidget(self.save_btn); bar.addWidget(self.status, 1)
        ll.addLayout(bar)
        self.root.addWidget(lc, 1)

        self._fill_worlds()
        self.world.currentIndexChanged.connect(lambda _=0: (self._fill_zones(), self.refresh()))
        self.zone.currentIndexChanged.connect(lambda _=0: self.refresh())
        self.search.textChanged.connect(lambda _=None: self.refresh())
        self.current_btn.clicked.connect(lambda _=False: self.use_current_zone())
        self.save_btn.clicked.connect(lambda _=False: self.save_dialog())
        ctl.teleports_changed.connect(self._book_changed)
        ctl.teleport_result.connect(self.on_result)
        self.refresh()

    # ---- filters ----
    def _fill_worlds(self):
        self.world.blockSignals(True)
        self.world.clear()
        self.world.addItem(t("tp.all_worlds"), "")
        for wid, name in self.book.worlds():
            self.world.addItem(name, wid)
        self.world.blockSignals(False)
        self._fill_zones()

    def _fill_zones(self):
        self.zone.blockSignals(True)
        self.zone.clear()
        self.zone.addItem(t("tp.all_zones"), "")
        for zid, name in self.book.zones(self.world.currentData() or ""):
            self.zone.addItem(name, zid)
        self.zone.blockSignals(False)

    def filters(self) -> tuple[str, str, str]:
        return self.world.currentData() or "", self.zone.currentData() or "", self.search.text()

    def select(self, world: str, zone: str):
        i = self.world.findData(world)
        self.world.blockSignals(True)
        self.world.setCurrentIndex(max(i, 0))
        self.world.blockSignals(False)
        self._fill_zones()
        self.zone.blockSignals(True)
        self.zone.setCurrentIndex(max(self.zone.findData(zone), 0))
        self.zone.blockSignals(False)
        self.refresh()

    def use_current_zone(self) -> bool:
        zone = self.ctl.current_zone()
        if not zone:
            self.status.setText(str(t("tp.msg_no_zone")))
            return False
        world, zid = self.book.locate(zone)
        if self.world.findData(world) < 0:
            self.status.setText(str(t("tp.msg_zone_unlisted", zone=zone)))
            self.select("", "")
            self.search.setText(zone.split("/")[-1])
            return False
        self.search.clear()
        self.select(world, zid)
        return True

    # ---- list ----
    def refresh(self):
        w, z, q = self.filters()
        self._rows = self.book.points(w, z, q)
        names = dict(self.book.worlds())
        znames = dict(self.book.zones(None))
        self.table.setRowCount(len(self._rows))
        for r, p in enumerate(self._rows):
            label = p.name + (f"  ({t('tp.custom')})" if p.user else "")
            place = f"{names.get(p.world, p.world)} / {znames.get(p.zone, p.zone)}"
            for c, v in enumerate((label, place, f"{p.x:.1f}, {p.y:.1f}, {p.z:.1f}")):
                self.table.setItem(r, c, QTableWidgetItem(v))
            self.table.setCellWidget(r, 3, self._actions(p))
        self.empty.setVisible(not self._rows)

    def _actions(self, p: Point) -> QWidget:
        box = QWidget(); lay = QHBoxLayout(box); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(4)
        tp = button(t("tp.btn_tp"), "teleport"); tp.setObjectName("Btn")
        tp.clicked.connect(lambda _=False, pid=p.id: self.teleport(pid))
        lay.addWidget(tp)
        if p.user:
            ed = icon_button("pencil", t("tp.edit")); de = icon_button("trash", t("tp.delete"))
            ed.clicked.connect(lambda _=False, pid=p.id: self.edit_dialog(pid))
            de.clicked.connect(lambda _=False, pid=p.id: self.delete(pid))
            lay.addWidget(ed); lay.addWidget(de)
        box.tp_btn = tp
        return box

    def _book_changed(self):
        self.book.reload()
        cur = (self.world.currentData() or "", self.zone.currentData() or "")
        self._fill_worlds()
        self.select(*cur)

    # ---- actions ----
    def teleport(self, pid: str):
        p = self.book.get(pid)
        if p is None:
            return
        d = {"name": p.name, "zone": p.zone, "x": p.x, "y": p.y, "z": p.z}
        if p.yaw is not None:
            d["yaw"] = p.yaw
        self.ctl.teleport_to(d)

    def save_current(self, world: str, zone: str, name: str):
        if name.strip():
            self.ctl.save_current_pos(world, zone, name.strip())

    def save_dialog(self):
        w, z, _q = self.filters()
        if not w and not z:
            w, z = self.book.locate(self.ctl.current_zone())
        dlg = PointDialog(self.book, self.window(), title=str(t("tp.save_pos")), world=w, zone=z)
        if dlg.exec():
            self.save_current(*dlg.values()[:2], dlg.values()[2])

    def edit_dialog(self, pid: str):
        p = self.book.get(pid)
        if p is None or not p.user:
            return
        dlg = PointDialog(self.book, self.window(), title=str(t("tp.edit")), world=p.world, zone=p.zone, name=p.name)
        if dlg.exec():
            w, z, n = dlg.values()
            self.edit(pid, name=n, world=w, zone=z)

    def edit(self, pid: str, **fields):
        self.book.update(pid, **fields)
        self.ctl.teleports_changed.emit()

    def delete(self, pid: str):
        if self.book.delete(pid):
            self.ctl.teleports_changed.emit()

    def on_result(self, d: dict):
        code = d.get("code")
        key = {"ok": "tp.msg_ok", "saved": "tp.msg_saved", "no_client": "tp.msg_no_client",
               "zone_mismatch": "tp.msg_zone_mismatch"}.get(code, "tp.msg_error")
        self.status.setText(str(t(key, name=d.get("name", ""), expected=d.get("expected", ""),
                                  current=d.get("current", ""))))
