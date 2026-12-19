"""Teleports page. Three sources in one list:
  * live POIs of the client's current zone (zone doors / exits first, then teleporters + sigils, then NPCs / shops),
  * saved waypoints (defaults + user points: add / edit / delete),
  * Travel: cross-zone / cross-world navigation through the wiz_navigator (`Controller.travel_to_zone`).

Data and rules live in `src.teleports` / `src.zone_poi`; the actual teleport runs on the backend
(`Controller.teleport_to`), which refuses to teleport when the client is in another zone than the target."""
from __future__ import annotations

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
                             QCompleter, QHeaderView, QLabel, QLineEdit, QTableWidget, QTableWidgetItem, QWidget)

from src.teleports import Point, norm_zone
from src.zone_poi import MapData, Poi, filter_pois
from src.ui.controller import Controller
from src.ui.pages.base import Page
from src.ui.widgets.common import FlowLayout, button, card, icon_button
from src.i18n import t


_CAT_LABEL = {}
NOT_READY_RETRY_MS = 3000   # zone POIs answered `not_ready` (client still hooking): retry after this
POPUP_MIN_ROWS = 4
POPUP_MARGIN = 14          # px left between the popup and the bottom edge of the window
POPUP_ROW_FALLBACK = 26    # px, when the view cannot report a row height


class DynamicPopupCombo(QComboBox):
    """QComboBox whose popup fills the room below it up to the bottom of the main window (scrollable, never flipped up)."""

    def popup_metrics(self) -> tuple[int, int]:
        """(available_height_px, max_rows) from the combo's current position and the window size."""
        win = self.window()
        bottom = win.mapToGlobal(QPoint(0, win.height())).y() - POPUP_MARGIN
        top = self.mapToGlobal(QPoint(0, self.height())).y()
        avail = max(0, bottom - top)
        row_h = self.view().sizeHintForRow(0)
        if row_h <= 0:
            row_h = POPUP_ROW_FALLBACK
        rows = max(POPUP_MIN_ROWS, min(self.count(), avail // row_h))
        return avail, rows

    def showPopup(self):
        avail, rows = self.popup_metrics()
        self.setMaxVisibleItems(rows)
        if avail > 0:
            self.view().setMaximumHeight(avail)
        super().showPopup()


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
        self._pois: list[Poi] = []            # live POIs of `_poi_zone`
        self._poi_zone = ""
        self._last_zone = ""                  # last zone auto-selected (so a manual choice is not overridden)
        self._items: list[tuple[str, object]] = []   # table rows: ("poi", Poi) | ("pt", Point)

        fc, fl = card(t("tp.filters"))
        self.world = DynamicPopupCombo(); self.zone = DynamicPopupCombo()
        self.world.setMinimumWidth(170); self.zone.setMinimumWidth(190)
        self.current_btn = button(t("tp.current_zone"), "locate")
        self.refresh_btn = button(t("tp.refresh"), "refresh")
        _CAT_LABEL.update(door=t("tp.cat_door"), teleporter=t("tp.cat_teleporter"), npc=t("tp.cat_npc"))
        self.cat = DynamicPopupCombo()
        for key, label in (("", "tp.cat_all"), ("door", "tp.cat_door"), ("teleporter", "tp.cat_teleporter"),
                           ("npc", "tp.cat_npc"), ("saved", "tp.cat_saved")):
            self.cat.addItem(t(label), key)
        self.search = DynamicPopupCombo(); self.search.setEditable(True)
        self.search.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.search.setMinimumWidth(260)
        self.search.lineEdit().setPlaceholderText(t("tp.search_ph")); self.search.lineEdit().setClearButtonEnabled(True)
        comp = QCompleter(self.search.model(), self.search)
        comp.setFilterMode(Qt.MatchFlag.MatchContains); comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        comp.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.search.setCompleter(comp)
        self._sugg: dict[str, tuple[str, str]] = {}   # label -> (kind, key); kind: zone | exit | poi | pt
        self._sugg_key: tuple = ()
        self._book_gen = 0
        self._map: MapData | None = None
        # v1.3.0: World | Zone | buttons wrap (FlowLayout) and the combos no longer grow with their longest item:
        # in Italian with hooked clients the row forced the page to 904 px (> 900 at a 1100 px window)
        row_w = QWidget(); row_w.setObjectName("Bare")
        flow = FlowLayout(row_w, hspacing=8, vspacing=8, vcenter=True); flow.setContentsMargins(0, 0, 0, 0)
        for lbl, w, n in ((t("tp.world"), self.world, 16), (t("tp.zone"), self.zone, 18)):
            w.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            w.setMinimumContentsLength(n)
            pair = QWidget(); pair.setObjectName("Bare")
            pl = QHBoxLayout(pair); pl.setContentsMargins(0, 0, 0, 0); pl.setSpacing(8)
            pl.addWidget(QLabel(lbl)); pl.addWidget(w)
            flow.addWidget(pair)
        flow.addWidget(self.current_btn); flow.addWidget(self.refresh_btn)
        fl.addWidget(row_w)
        row2 = QHBoxLayout(); row2.setSpacing(8)
        row2.addWidget(QLabel(t("tp.category"))); row2.addWidget(self.cat); row2.addWidget(self.search, 1)
        fl.addLayout(row2)
        row3 = QHBoxLayout(); row3.setSpacing(8)
        self.travel_btn = button(t("tp.travel"), "teleport", primary=True)
        self.cancel_btn = button(t("tp.cancel"), "close"); self.cancel_btn.setEnabled(False)
        self.travel_status = QLabel(""); self.travel_status.setObjectName("PageSub"); self.travel_status.setWordWrap(True)
        row3.addWidget(self.travel_btn); row3.addWidget(self.cancel_btn); row3.addWidget(self.travel_status, 1)
        fl.addLayout(row3)
        hint = QLabel(t("tp.hint_doors")); hint.setObjectName("PageSub"); hint.setWordWrap(True)
        fl.addWidget(hint)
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

        for cb in (self.world, self.zone, self.cat, self.search):     # popup anchored below the box, height follows the window, scrollable
            cb.view().setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._fill_worlds()
        self.world.currentIndexChanged.connect(lambda _=0: (self._fill_zones(), self.refresh()))
        self.zone.currentIndexChanged.connect(lambda _=0: self.refresh())
        self.search.editTextChanged.connect(lambda _=None: self.refresh())
        self.search.activated.connect(lambda i: self._pick(self.search.itemText(i)))
        comp.activated[str].connect(self._pick)
        self.current_btn.clicked.connect(lambda _=False: (self.use_current_zone(), self.refresh_live()))
        self.refresh_btn.clicked.connect(lambda _=False: self.refresh_live())
        self.cat.currentIndexChanged.connect(lambda _=0: self.refresh())
        self.travel_btn.clicked.connect(lambda _=False: self.travel())
        self.cancel_btn.clicked.connect(lambda _=False: self.ctl.cancel_travel())
        ctl.zone_pois_changed.connect(self.on_pois)
        if hasattr(ctl, "worlds_changed"):
            ctl.worlds_changed.connect(self.on_worlds)
        ctl.travel_status.connect(self.on_travel)
        ctl.client_status_changed.connect(self.sync_client)
        self.save_btn.clicked.connect(lambda _=False: self.save_dialog())
        ctl.teleports_changed.connect(self._book_changed)
        ctl.teleport_result.connect(self.on_result)
        self.refresh()
        self.sync_client()

    # ---- filters ----
    def on_worlds(self, names=None):
        """Live OrderedWorlds: worlds the catalogue lacks are added (nothing else changes)."""
        new = [n for n in (names or []) if self.book.add_world(n)]
        if new:
            cur = self.world.currentData()
            self._fill_worlds()
            i = self.world.findData(cur)
            if i >= 0:
                self.world.setCurrentIndex(i)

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
        return self.world.currentData() or "", self.zone.currentData() or "", self.search.currentText()

    def set_search(self, text: str = ""):
        self.search.setEditText(text)

    # ---- suggestions (cascade World -> Zone -> points) ----
    def _map_pois(self, zone: str) -> list[Poi]:
        try:
            if self._map is None:
                self._map = MapData()
            return self._map.pois(zone)
        except Exception:
            return []

    def _suggestions(self, w: str, z: str) -> list[tuple[str, str, str]]:
        out: list[tuple[str, str, str]] = []
        names = dict(self.book.worlds()); znames = dict(self.book.zones(None))
        if z:
            if self._live_visible():
                out += [(p.name, "poi", p.id) for p in self._pois]
            seen = set()
            for p in self._map_pois(z):
                if p.dest and p.dest not in seen:
                    seen.add(p.dest)
                    out.append((f"→ {znames.get(p.dest, p.dest.split('/')[-1])}", "exit", p.dest))
            out += [(f"{p.name} ({t('tp.cat_saved')})", "pt", p.id) for p in self.book.points(w, z)]
        else:
            if not w and self._poi_zone and self._pois:
                out += [(p.name, "poi", p.id) for p in self._pois]
            for zid, zn in self.book.zones(w):
                out.append((zn if w else f"{zn} · {names.get(self.book.locate(zid)[0], '')}", "zone", zid))
            out += [(f"{p.name} ({t('tp.cat_saved')})", "pt", p.id) for p in self.book.points(w, "")]
        return out

    def _fill_suggestions(self):
        w, z = self.world.currentData() or "", self.zone.currentData() or ""
        key = (w, z, self._live_visible(), len(self._pois), self._poi_zone, self._book_gen)
        if key == self._sugg_key:
            return
        self._sugg_key = key
        self._sugg = {}
        txt = self.search.currentText()
        self.search.blockSignals(True)
        self.search.clear()
        for label, kind, k in self._suggestions(w, z):
            while label in self._sugg:
                label += " "
            self._sugg[label] = (kind, k)
            self.search.addItem(label)
        self.search.setEditText(txt)
        self.search.blockSignals(False)

    def suggestion_labels(self) -> list[str]:
        return [self.search.itemText(i) for i in range(self.search.count())]

    def _pick(self, label: str):
        ent = self._sugg.get(label)
        if ent is None:
            return
        kind, key = ent
        self.search.blockSignals(True); self.search.setEditText(""); self.search.blockSignals(False)
        if kind in ("zone", "exit"):
            self.select(*self.book.locate(key))
            return
        self.cat.blockSignals(True); self.cat.setCurrentIndex(0); self.cat.blockSignals(False)
        self.refresh()
        want = "poi" if kind == "poi" else "pt"
        for r, (k, p) in enumerate(self._items):
            if k == want and p.id == key:
                self.table.selectRow(r); self.table.scrollToItem(self.table.item(r, 0))
                break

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
        if self.book.note_zone(zone):                      # world / zone newer than the shipped catalog
            self._fill_worlds()
        world, zid = self.book.locate(zone)
        if self.world.findData(world) < 0:
            self.status.setText(str(t("tp.msg_zone_unlisted", zone=zone)))
            self.select("", "")
            return False
        self.set_search("")
        self.select(world, zid)
        return True

    # ---- live zone ----
    def sync_client(self):
        """Client attached / zone changed: select the current zone (once per zone change) and read its live POIs."""
        try:
            zone = self.ctl.current_zone()
            if zone and zone != self._last_zone:
                self._last_zone = zone
                self.use_current_zone()
                self.refresh_live()
            elif not zone and self._last_zone:
                self._last_zone = ""
                self._pois, self._poi_zone = [], ""
                self.refresh()
        except Exception as e:                             # never block the page: show a readable state instead
            self._fail(e)

    def _fail(self, e: Exception):
        from loguru import logger
        logger.opt(exception=e).error(f"teleports page: {type(e).__name__}: {e}")
        self.status.setText(str(t("tp.msg_error")))

    def showEvent(self, e):
        super().showEvent(e)
        try:
            if self.ctl.current_zone():
                self.refresh_live()
        except Exception as ex:
            self._fail(ex)

    def refresh_live(self):
        if not self.ctl.current_zone():
            self.status.setText(str(t("tp.msg_no_zone")))
            return
        self.ctl.request_zone_pois()

    def on_pois(self, d: dict):
        if not d.get("ok"):
            self._pois, self._poi_zone = [], ""
            self.status.setText(str(t("tp.msg_no_client" if d.get("code") in ("no_client", "not_ready") else "tp.msg_error")))
            if d.get("code") == "not_ready" and self.isVisible():     # client still hooking: ask again shortly
                from PyQt6.QtCore import QTimer
                QTimer.singleShot(NOT_READY_RETRY_MS, self.refresh_live)
        else:
            self._pois = [Poi.from_dict(p) for p in d.get("pois", [])]
            self._poi_zone = d.get("zone", "")
            self.status.setText(str(t("tp.msg_pois", n=len(self._pois)) if d.get("live", True)
                                    else t("tp.msg_pois_map", n=len(self._pois))))
        self.refresh()

    def travel(self):
        zone = self.zone.currentData() or ""
        if not zone:
            self.travel_status.setText(str(t("tp.msg_pick_zone")))
            return
        if not self._travel_known(zone):
            self.travel_status.setText(str(t("tp.msg_no_travel_data")))
            return
        self.ctl.travel_to_zone(zone)

    def _travel_known(self, zone: str) -> bool:
        """True if traversalData knows this zone (Go to Zone needs its exits)."""
        try:
            if self._map is None:
                self._map = MapData()
            world = zone.replace("\\", "/").strip("/").split("/")[0]
            known = {norm_zone(z) for z in self._map.zone_names.get(world, {})}
            return norm_zone(zone) in known or bool(self._map.pois(zone))
        except Exception:
            return False

    def _travel_hint(self):
        z = self.zone.currentData() or ""
        if z and not self._travel_known(z):
            self.travel_status.setText(str(t("tp.msg_no_travel_data")))
        elif self.travel_status.text() == str(t("tp.msg_no_travel_data")):
            self.travel_status.setText("")

    def on_travel(self, d: dict):
        st = d.get("state", "")
        key = {"running": "tp.travel_running", "done": "tp.travel_done", "failed": "tp.travel_failed",
               "cancelled": "tp.travel_cancelled", "no_client": "tp.msg_no_client"}.get(st, "tp.msg_error")
        self.travel_status.setText(str(t(key, zone=d.get("zone", ""), current=d.get("current", ""))))
        self.cancel_btn.setEnabled(st == "running")
        self.travel_btn.setEnabled(st != "running")
        if st == "done":
            self.sync_client()

    # ---- list ----
    def _live_visible(self) -> bool:
        """Live POIs belong to the client's zone: shown only while that zone is the selected one."""
        z = self.zone.currentData() or ""
        return bool(self._pois) and bool(z) and norm_zone(z) == norm_zone(self._poi_zone)

    def refresh(self):
        w, z, q = self.filters()
        cat = self.cat.currentData() or ""
        self._rows = self.book.points(w, z, q)
        items: list[tuple[str, object]] = []
        if cat != "saved" and self._live_visible():
            items += [("poi", p) for p in filter_pois(self._pois, q, cat if cat in ("door", "teleporter", "npc") else "")]
        if cat in ("", "saved"):
            items += [("pt", p) for p in self._rows]
        self._items = items
        names = dict(self.book.worlds())
        znames = dict(self.book.zones(None))
        self.table.setRowCount(len(items))
        for r, (kind, p) in enumerate(items):
            if kind == "poi":
                where = _CAT_LABEL.get(p.category, t("tp.cat_all")) + (f" → {znames.get(p.dest, p.dest.split('/')[-1])}" if p.dest else "")
                label = p.name
                xyz = f"{p.x:.0f}, {p.y:.0f}, {p.z:.0f}" + (f"  ·  {p.dist:.0f}" if p.dist is not None else "")
                actions = self._poi_actions(p)
            else:
                label = p.name + (f"  ({t('tp.custom')})" if p.user else "")
                where = f"{names.get(p.world, p.world)} / {znames.get(p.zone, p.zone)}"
                xyz = f"{p.x:.1f}, {p.y:.1f}, {p.z:.1f}"
                actions = self._actions(p)
            for c, v in enumerate((label, where, xyz)):
                self.table.setItem(r, c, QTableWidgetItem(str(v)))
            self.table.setCellWidget(r, 3, actions)
        self.empty.setVisible(not items)
        self._fill_suggestions()
        self._travel_hint()

    def _poi_actions(self, p: Poi) -> QWidget:
        box = QWidget(); lay = QHBoxLayout(box); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(4)
        tp = button(t("tp.btn_tp"), "teleport"); tp.setObjectName("Btn")
        tp.clicked.connect(lambda _=False, pid=p.id: self.teleport_poi(pid))
        lay.addWidget(tp)
        box.tp_btn = tp
        return box

    def teleport_poi(self, pid: str):
        p = next((q for q in self._pois if q.id == pid), None)
        if p is None:
            return
        self.ctl.teleport_to({"name": p.name, "zone": self._poi_zone, "x": p.x, "y": p.y, "z": p.z, "safe": True})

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
        self._book_gen += 1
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
