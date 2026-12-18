"""RE Studio page (native, read-only): memory/behavior inspector with live diff, UI-tree DevTools, offset & AOB
health monitor and Ghidra script exporter. All reads go through Controller.re_request -> backend REService."""
from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QBrush, QColor
from PyQt6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout,
                             QLabel, QLineEdit, QPlainTextEdit, QSplitter, QStackedWidget, QTableWidget,
                             QTableWidgetItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from src.re_studio import decode, uitree
from src.re_studio.decode import decode_rows
from src.re_studio.session import Session
from src.ui import theme
from src.ui.controller import Controller
from src.ui.pages.base import Page
from src.ui.widgets.common import FlowLayout, TabStrip, button
from src import i18n
from src.i18n import t

WATCH_MS = 200                                    # 5 Hz
MAX_WATCH_ERRORS = 10
AMBER = QColor(theme.DIFF_AMBER); AMBER.setAlpha(58)     # changed vs baseline snapshot (low opacity: text stays crisp)
CYAN = QColor(theme.DIFF_CYAN); CYAN.setAlpha(52)        # changed vs previous frame
ROW_H = 24
STATUS_COLOR = {"OK": theme.OK, "INFO": theme.OK, "WARN": theme.WARN, "FAIL": theme.ERR}


def _table(headers: list[str], stretch_last: bool = True) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().setVisible(False)
    t.verticalHeader().setDefaultSectionSize(ROW_H)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    t.setShowGrid(False)
    t.horizontalHeader().setStretchLastSection(stretch_last)
    return t


def _pane(title: str, body: QWidget, right: QWidget | None = None) -> QFrame:
    """Flat full-height pane: small section header + content, no outer border (splitter hairlines separate panes)."""
    f = QFrame(); f.setObjectName("Pane")
    lay = QVBoxLayout(f); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(0)
    head = QFrame(); head.setObjectName("PaneHead"); head.setFixedHeight(34)
    hl = QHBoxLayout(head); hl.setContentsMargins(12, 0, 8, 0); hl.setSpacing(8)
    t = QLabel(title.upper()); t.setObjectName("Section")
    hl.addWidget(t); hl.addStretch(1)
    if right is not None:
        hl.addWidget(right)
    lay.addWidget(head); lay.addWidget(body, 1)
    return f


def _toolbar(*groups) -> QFrame:
    """One strip; each group is a list of widgets kept together. Groups wrap to a second row when narrow,
    so no button is ever clipped between 1024 and 1400 px."""
    bar = QFrame(); bar.setObjectName("Toolbar")
    flow = FlowLayout(bar, hspacing=20, vspacing=6)
    flow.setContentsMargins(12, 6, 12, 6)
    for g in groups:
        box = QWidget(); box.setObjectName("Bare")
        h = QHBoxLayout(box); h.setContentsMargins(0, 0, 0, 0); h.setSpacing(8)
        for w in g:
            h.addWidget(w)
        flow.addWidget(box)
    return bar


def _item(text, color: str | None = None, data=None, mono: bool = False) -> QTableWidgetItem:
    i = QTableWidgetItem(str(text))
    if color:
        i.setForeground(QBrush(QColor(color)))
    if data is not None:
        i.setData(Qt.ItemDataRole.UserRole, data)
    if mono:
        f = i.font(); f.setFamily(theme.MONO_FONT); i.setFont(f)
    return i


def _hex(v: int) -> str:
    return f"0x{v:X}" if v else "-"


class REStudioPage(Page):
    def __init__(self, ctl: Controller):
        super().__init__(t("nav.restudio"), compact=True)
        self.ctl = ctl
        self.session = Session()
        self._want: dict[str, int] = {}               # op -> id of the newest request (older replies are stale)
        self._entities: list[dict] = []
        self._ui_nodes: list[dict] = []
        self._health: dict = {}
        self._target = {"address": 0, "label": "", "rtti": ""}
        self._baseline: bytes | None = None
        self._prev: bytes | None = None
        self._data_prev: bytes | None = None
        self._rtti: dict = {}
        self._rows: list = []
        self._mem_busy = False
        self._watch_errors = 0
        self._last_pid = 0

        # ---- header: title left, client selector right ----
        head = QFrame(); head.setObjectName("PaneHead"); head.setFixedHeight(48)
        hl = QHBoxLayout(head); hl.setContentsMargins(18, 0, 14, 0); hl.setSpacing(10)
        self.client_combo = QComboBox(); self.client_combo.setMinimumWidth(240)
        self.client_combo.currentIndexChanged.connect(self._client_changed)
        lbl = QLabel(t("ui.client")); lbl.setObjectName("Muted")
        hl.addWidget(self.title_label); hl.addStretch(1); hl.addWidget(lbl); hl.addWidget(self.client_combo)
        self.root.addWidget(head)

        # ---- underline tabs ----
        self.tabs = TabStrip([("inspector", t("re.tab_inspector")), ("ui", t("re.tab_ui")), ("health", t("re.tab_health")),
                              ("ghidra", t("re.tab_ghidra"))], "inspector")
        self.tabs.changed.connect(self._set_tab)
        self.tabs.layout().setContentsMargins(10, 0, 10, 0)
        self.root.addWidget(self.tabs)

        self.stack = QStackedWidget()
        self._pages = {"inspector": self._build_inspector(), "ui": self._build_ui_tree(),
                       "health": self._build_health(), "ghidra": self._build_ghidra()}
        for p in self._pages.values():
            self.stack.addWidget(p)
        self.root.addWidget(self.stack, 1)
        self.status = QLabel(""); self.status.setObjectName("Muted")
        self.status.setContentsMargins(14, 4, 14, 5)
        self.root.addWidget(self.status)

        self.timer = QTimer(self); self.timer.setInterval(WATCH_MS)
        self.timer.timeout.connect(self._watch_tick)
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.stop_watch)
        ctl.re_result.connect(self._on_result)
        ctl.clients_changed.connect(self._fill_clients)
        self._fill_clients(ctl.clients())

    # ================================================================ plumbing
    def _pid(self) -> int:
        return int(self.client_combo.currentData() or 0)

    def _fill_clients(self, clients):
        cur = self._pid()
        self.client_combo.blockSignals(True)
        self.client_combo.clear()
        for c in clients:
            if getattr(c, "hook_state", "") == "ok" and c.pid:
                self.client_combo.addItem(f"{c.title}" + (f" - {c.character}" if c.character else ""), c.pid)
        i = self.client_combo.findData(cur)
        self.client_combo.setCurrentIndex(i if i >= 0 else (0 if self.client_combo.count() else -1))
        self.client_combo.blockSignals(False)
        if self._pid() != self._last_pid:
            self._client_changed()

    def _client_changed(self, *_):
        self._last_pid = self._pid()
        self.stop_watch()
        self._baseline = self._prev = None
        if self._last_pid:
            self._req("modules")
        self._say(t("re.no_clients") if not self._last_pid else t("re.client_selected", pid=self._last_pid))

    def _say(self, text: str):
        self.status.setText(text)

    def _req(self, op: str, **args) -> bool:
        pid = self._pid()
        if not pid:
            self._say(t("re.hook_first"))
            return False
        self._want[op] = max(self._want.get(op, 0), self.ctl.re_request(op, pid, **args))
        return True

    def _on_result(self, r: dict):
        op = r.get("op", "")
        if r.get("id", 0) < self._want.get(op, 0):
            return                                              # stale reply (a newer request was issued)
        if r.get("pid") and self._pid() and r["pid"] != self._pid():
            return
        if op == "health" and r.get("partial"):
            self._fill_health(r.get("data") or {})           # progressive rows; still "running"
            return
        if op == "health":
            self.health_btn.setEnabled(True)                 # final reply (ok or error): always re-enable
        if not r.get("ok"):
            if op == "health":
                self.health_sum.setText(f"health: {r.get('error', 'error')}")
                return
            if op == "memory":
                self._mem_busy = False
                self._watch_errors += 1
                self._say(t("re.mem_failed", error=r.get('error', '')))
                if self._watch_errors >= MAX_WATCH_ERRORS:
                    self.stop_watch()
            else:
                self._say(f"{op}: {r.get('error', 'error')}")
            return
        d = r.get("data")
        {"modules": self._got_modules, "entities": self._got_entities, "behaviors": self._got_behaviors,
         "memory": self._got_memory, "ui_tree": self._got_ui_tree, "health": self._got_health}.get(op, lambda _d: None)(d)

    # ================================================================ 1. inspector
    def _build_inspector(self) -> QWidget:
        w = QWidget(); outer = QVBoxLayout(w); outer.setContentsMargins(0, 0, 0, 0); outer.setSpacing(0)

        # toolbar: Refresh | Address & Size | Snapshot & Watch | Export
        self.ent_refresh = button(t("ui.refresh"), "retry")
        self.ent_refresh.clicked.connect(lambda _=False: self._req("entities"))
        self.addr_edit = QLineEdit(); self.addr_edit.setPlaceholderText(t("re.address_ph"))
        self.addr_edit.setFixedWidth(170)
        self.addr_edit.setStyleSheet(f'font-family: "{theme.MONO_FONT}";')
        self.addr_edit.returnPressed.connect(self.read_memory)
        self.size_combo = QComboBox()
        for sz in (0x200, 0x400):
            self.size_combo.addItem(f"0x{sz:X}", sz)
        self.read_btn = button(t("ui.read"), "view"); self.read_btn.clicked.connect(lambda _=False: self.read_memory())
        self.snap_btn = button(t("ui.snapshot_baseline"), "check"); self.snap_btn.clicked.connect(self.snapshot_baseline)
        self.watch_btn = button(t("ui.live_watch_5_hz"), "play"); self.watch_btn.setCheckable(True)
        self.watch_btn.toggled.connect(self._watch_toggled)
        self.copy_py = button(t("ui.copy_struct_python"), "copy"); self.copy_c = button(t("ui.copy_struct_c"), "copy")
        self.copy_off = button(t("ui.copy_changed_offsets"), "copy")
        self.copy_py.clicked.connect(lambda _=False: self.copy_struct("py"))
        self.copy_c.clicked.connect(lambda _=False: self.copy_struct("c"))
        self.copy_off.clicked.connect(lambda _=False: self.copy_offsets())
        outer.addWidget(_toolbar([self.ent_refresh], [self.addr_edit, self.size_combo, self.read_btn],
                                 [self.snap_btn, self.watch_btn], [self.copy_py, self.copy_c, self.copy_off]))

        # three flat panes in a resizable horizontal splitter
        self.ent_filter = QLineEdit(); self.ent_filter.setPlaceholderText(t("re.filter_ph"))
        self.ent_filter.setFixedWidth(150); self.ent_filter.setFixedHeight(24)
        self.ent_filter.textChanged.connect(self._fill_entities)
        self.ent_table = _table(["Name", "Dist", "Global ID", "Template", "RTTI class"])
        self.ent_table.itemSelectionChanged.connect(self._entity_selected)
        self.beh_tree = QTreeWidget(); self.beh_tree.setHeaderLabels(["Name / class", "Address", "Template"])
        self.beh_tree.itemSelectionChanged.connect(self._behavior_selected)
        self.mem_table = _table(["Offset", "Hex", "Int32 / UInt64", "Float", "Ptr / RTTI", "String"], stretch_last=True)
        for col, wd in enumerate((70, 150, 190, 150, 170)):
            self.mem_table.setColumnWidth(col, wd)
        self.mem_table.setFont(self._mono_font())
        mem_body = QWidget(); ml = QVBoxLayout(mem_body); ml.setContentsMargins(0, 0, 0, 0); ml.setSpacing(0)
        self.target_lbl = QLabel(t("ui.select_an_entity_or_enter_an_address")); self.target_lbl.setObjectName("Muted")
        self.target_lbl.setContentsMargins(12, 6, 12, 6); self.target_lbl.setWordWrap(True)
        legend = QLabel(t("ui.cyan_changed_vs_previous_frame_amber_changed")); legend.setObjectName("Muted")
        legend.setWordWrap(True)                       # long legend (IT) must not widen the splitter past the window
        legend.setContentsMargins(12, 4, 12, 4)
        ml.addWidget(self.target_lbl); ml.addWidget(self.mem_table, 1); ml.addWidget(legend)
        split = QSplitter(Qt.Orientation.Horizontal); split.setChildrenCollapsible(False); split.setHandleWidth(1)
        split.addWidget(_pane(t("re.entities"), self.ent_table, self.ent_filter))
        split.addWidget(_pane(t("re.behaviors"), self.beh_tree))
        split.addWidget(_pane(t("re.memory"), mem_body))
        split.setSizes([300, 300, 720])
        self.splitter = split
        outer.addWidget(split, 1)
        return w

    @staticmethod
    def _mono_font():
        from PyQt6.QtGui import QFont
        f = QFont(theme.MONO_FONT); f.setPixelSize(12)
        return f

    def _fill_entities(self, *_):
        q = self.ent_filter.text().strip().lower()
        rows = [e for e in self._entities
                if not q or q in f"{e['name']} {e['rtti']} {e['global_id']:x} {e['template_id']} {e['global_id']}".lower()]
        t = self.ent_table
        t.setRowCount(len(rows))
        for r, e in enumerate(rows):
            nm = ("[you] " if e["local"] else "") + (e["name"] or "(unnamed)")
            dist = "-" if e["distance"] is None else f"{e['distance']:.1f}"
            vals = (nm, dist, f"0x{e['global_id']:X}", e["template_id"], e["rtti"] or "?")
            for c, v in enumerate(vals):
                t.setItem(r, c, _item(v, theme.ACCENT_HOVER if e["local"] and c == 0 else None,
                                      data=e if c == 0 else None, mono=c in (2, 3)))

    def _got_entities(self, rows):
        self._entities = list(rows or [])
        for e in self._entities:
            self.session.add_rtti(e.get("rtti", ""), e.get("vtable", 0))
        self._fill_entities()
        self._say(f"{len(self._entities)} entities.")

    def _entity_selected(self):
        sel = self.ent_table.selectedItems()
        if not sel:
            return
        e = self.ent_table.item(sel[0].row(), 0).data(Qt.ItemDataRole.UserRole)
        if not e:
            return
        self._set_target(e["address"], e["name"] or "entity", e["rtti"])
        self._req("behaviors", address=e["address"])
        self.read_memory()

    def _got_behaviors(self, d):
        self.beh_tree.clear()
        root = QTreeWidgetItem([f"{d.get('rtti') or 'object'}", _hex(d["address"]), ""])
        root.setData(0, Qt.ItemDataRole.UserRole, d["address"])
        self.beh_tree.addTopLevelItem(root)
        for title, key in (("inactive_behaviors (+0xE0)", "inactive"), ("active (heuristic vector scan)", "active")):
            items = d.get(key) or []
            grp = QTreeWidgetItem([f"{title} [{len(items)}]", "", ""])
            root.addChild(grp)
            for b in items:
                self.session.add_rtti(b.get("rtti", ""), b.get("vtable", 0))
                it = QTreeWidgetItem([b.get("rtti") or "?", _hex(b["address"]), b.get("template", "")])
                it.setData(0, Qt.ItemDataRole.UserRole, b["address"])
                it.setToolTip(0, f"vector offset +0x{b.get('vector_offset', 0):X}")
                grp.addChild(it)
        self.session.add_rtti(d.get("rtti", ""), d.get("vtable", 0))
        self.beh_tree.expandAll()

    def _behavior_selected(self):
        sel = self.beh_tree.selectedItems()
        if sel:
            addr = sel[0].data(0, Qt.ItemDataRole.UserRole)
            if addr:
                self._set_target(addr, sel[0].text(0), sel[0].text(0))
                self.read_memory()

    def _set_target(self, addr: int, label: str, rtti: str):
        self._target = {"address": addr, "label": label, "rtti": rtti}
        self.addr_edit.setText(f"0x{addr:X}")
        self.target_lbl.setText(f"{label}  @ 0x{addr:X}" + (f"  [{rtti}]" if rtti else ""))
        self._baseline = self._prev = None

    def read_memory(self):
        try:
            addr = decode.parse_addr(self.addr_edit.text())
        except ValueError:
            self._say(t("re.invalid_address"))
            return
        if not addr:
            self._say("Select an entity or enter an address.")
            return
        if addr != self._target["address"]:
            self._set_target(addr, "manual", "")
        self._mem_busy = True
        if not self._req("memory", address=addr, size=int(self.size_combo.currentData())):
            self._mem_busy = False

    def snapshot_baseline(self):
        self._baseline = self._prev
        self._say(t("re.baseline_taken") if self._baseline else t("re.read_first"))
        self._render_rows()

    def _got_memory(self, d):
        self._mem_busy = False
        self._watch_errors = 0
        data = bytes.fromhex(d["hex"])
        rtti = {int(k): v for k, v in (d.get("rtti") or {}).items()}
        self._rtti = rtti
        self._data_prev, self._prev = self._prev, data
        self._render_rows(rtti)

    def _render_rows(self, rtti: dict | None = None):
        data = self._prev
        if data is None:
            return
        rtti = rtti if rtti is not None else self._rtti
        vs_prev = decode_rows(data, self._data_prev, rtti)
        vs_base = decode_rows(data, self._baseline, rtti)
        self._rows = vs_base
        t = self.mem_table
        t.setUpdatesEnabled(False)
        t.setRowCount(len(vs_base))
        for i, (rb, rp) in enumerate(zip(vs_base, vs_prev)):
            ptr = f"{rb.ptr:#x}" + (f"  {rb.rtti}" if rb.rtti else "") if rb.ptr else ""
            cells = (f"+0x{rb.off:X}", rb.hex, f"{rb.i32[0]} {rb.i32[1]} | {rb.u64}",
                     f"{rb.f32[0]:.4g} {rb.f32[1]:.4g}", ptr, rb.text)
            tint = CYAN if rp.is_changed else (AMBER if rb.is_changed else None)
            for c, v in enumerate(cells):
                it = _item(v, mono=True)
                if tint is not None:
                    it.setBackground(QBrush(tint))
                t.setItem(i, c, it)
        t.setUpdatesEnabled(True)

    # ---- live watch ----
    def _watch_toggled(self, on: bool):
        if on:
            if not self._pid() or not self._target["address"]:
                self.watch_btn.blockSignals(True); self.watch_btn.setChecked(False); self.watch_btn.blockSignals(False)
                self._say(t("re.select_first"))
                return
            self._watch_errors = 0
            self.timer.start()
            self._say(t("re.watch_on"))
        else:
            self.timer.stop()

    def _watch_tick(self):
        if self._mem_busy:
            return                                              # never queue reads faster than the backend answers
        self.read_memory()

    def stop_watch(self):
        self.timer.stop()
        self._mem_busy = False
        if self.watch_btn.isChecked():
            self.watch_btn.blockSignals(True); self.watch_btn.setChecked(False); self.watch_btn.blockSignals(False)

    def on_hidden(self):
        self.stop_watch()

    def hideEvent(self, e):
        self.stop_watch()
        super().hideEvent(e)

    def _struct_name(self) -> str:
        n = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in (self._target.get("rtti") or "Struct"))
        return n or "Struct"

    def copy_struct(self, lang: str):
        if self._prev is None:
            self._say(t("re.nothing_export"))
            return
        fn = decode.to_python_struct if lang == "py" else decode.to_c_struct
        self.ctl.copy_text(fn(self._struct_name(), self._prev, self._rtti))
        self._say(t("re.struct_copied"))

    def copy_offsets(self):
        text = decode.offsets_text(self._rows)
        self.ctl.copy_text(text or "(no changed offsets)")
        self._say(t("re.offsets_copied") if text else t("re.no_changed"))

    # ================================================================ 2. UI tree
    def _build_ui_tree(self) -> QWidget:
        w = QWidget(); outer = QVBoxLayout(w); outer.setContentsMargins(0, 0, 0, 0); outer.setSpacing(0)
        self.ui_refresh = button(t("ui.refresh_tree"), "retry", primary=True)
        self.ui_refresh.clicked.connect(lambda _=False: self._req("ui_tree"))
        self.ui_search = QLineEdit(); self.ui_search.setPlaceholderText(t("re.search_ph"))
        self.ui_search.setFixedWidth(260)
        self.ui_search.textChanged.connect(self._apply_ui_filter)
        self.ui_visible = QCheckBox(t("ui.visible_only")); self.ui_text = QCheckBox(t("ui.with_text"))
        self.ui_visible.toggled.connect(self._apply_ui_filter); self.ui_text.toggled.connect(self._apply_ui_filter)
        self.ui_copy = button(t("ui.copy_python_path"), "copy"); self.ui_copy.clicked.connect(lambda _=False: self.copy_ui_path())
        self.ui_copy.setEnabled(False)
        outer.addWidget(_toolbar([self.ui_refresh], [self.ui_search, self.ui_visible, self.ui_text], [self.ui_copy]))
        self.ui_tree = QTreeWidget(); self.ui_tree.setHeaderLabels(["Name", "Class", "Text"])
        self.ui_tree.setColumnWidth(0, 260); self.ui_tree.setColumnWidth(1, 140)
        self.ui_tree.itemSelectionChanged.connect(self._ui_selected)
        self.ui_details = QPlainTextEdit(); self.ui_details.setReadOnly(True)
        self.ui_details.setStyleSheet("border: none; border-radius: 0;")
        split = QSplitter(Qt.Orientation.Horizontal); split.setChildrenCollapsible(False); split.setHandleWidth(1)
        split.addWidget(_pane(t("re.root_tree"), self.ui_tree))
        split.addWidget(_pane(t("re.node_details"), self.ui_details))
        split.setSizes([760, 420])
        outer.addWidget(split, 1)
        self._ui_items: dict[int, QTreeWidgetItem] = {}
        return w

    def _got_ui_tree(self, nodes):
        self._ui_nodes = list(nodes or [])
        self.ui_tree.clear()
        self._ui_items = {}
        for n in self._ui_nodes:
            it = QTreeWidgetItem([n["name"], n["cls"], n["text"]])
            it.setData(0, Qt.ItemDataRole.UserRole, n["id"])
            if not n["visible"]:
                for c in range(3):
                    it.setForeground(c, QBrush(QColor(theme.TEXT_FAINT)))
            self._ui_items[n["id"]] = it
            parent = self._ui_items.get(n["parent"])
            (parent.addChild(it) if parent is not None else self.ui_tree.addTopLevelItem(it))
        self.ui_tree.expandToDepth(1)
        self._apply_ui_filter()
        self._say(t("re.ui_nodes", n=len(self._ui_nodes)))

    def _apply_ui_filter(self, *_):
        keep = uitree.filter_nodes(self._ui_nodes, self.ui_search.text(), self.ui_visible.isChecked(), self.ui_text.isChecked())
        active = bool(self.ui_search.text().strip() or self.ui_visible.isChecked() or self.ui_text.isChecked())
        for nid, it in self._ui_items.items():
            it.setHidden(active and nid not in keep)
        if active:
            self.ui_tree.expandAll()

    def _ui_node(self) -> dict | None:
        sel = self.ui_tree.selectedItems()
        if not sel:
            return None
        nid = sel[0].data(0, Qt.ItemDataRole.UserRole)
        return next((n for n in self._ui_nodes if n["id"] == nid), None)

    def _ui_selected(self):
        n = self._ui_node()
        self.ui_copy.setEnabled(n is not None)
        if n is None:
            self.ui_details.clear()
            return
        r = n["rect"]
        self.ui_details.setPlainText("\n".join([
            f"Path:     {uitree.path_text(n['path'])}", f"Name:     {n['name']}", f"Class:    {n['cls'] or '?'}",
            f"Text:     {n['text']!r}", f"Rect:     {r if r else '?'}" + (f"  ({r[2] - r[0]} x {r[3] - r[1]})" if r else ""),
            f"Visible:  {n['visible']}", f"Address:  0x{n['address']:X}"]))

    def copy_ui_path(self):
        n = self._ui_node()
        if n:
            self.ctl.copy_text(uitree.python_path(n["path"]))
            self._say(t("re.path_copied"))

    # ================================================================ 3. health
    def _build_health(self) -> QWidget:
        w = QWidget(); outer = QVBoxLayout(w); outer.setContentsMargins(0, 0, 0, 0); outer.setSpacing(0)
        self.health_btn = button(t("ui.verify_offsets_aob"), "check", primary=True)
        self.health_btn.clicked.connect(lambda _=False: self.run_health())
        self.health_copy = button(t("ui.copy_diagnostic_report"), "copy")
        self.health_copy.clicked.connect(lambda _=False: self.copy_report())
        self.health_copy.setEnabled(False)
        self.bundle_btn = button(t("re.export_bundle"), "export")
        self.bundle_btn.setToolTip(t("re.export_bundle_tip"))
        self.bundle_btn.clicked.connect(lambda _=False: self.export_bundle())
        self.bundle_path = QLabel(""); self.bundle_path.setObjectName("Muted")
        self.bundle_path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.health_sum = QLabel(""); self.health_sum.setObjectName("Muted")
        outer.addWidget(_toolbar([self.health_btn], [self.health_copy, self.bundle_btn], [self.health_sum]))
        outer.addWidget(self.bundle_path)
        self.health_table = _table([t("re.col_status"), t("re.col_check"), t("re.col_address"), "RVA", t("re.col_live"), t("re.col_detail")])
        self.health_table.setFont(self._mono_font())
        for col, wd in enumerate((70, 240, 160, 100, 220)):
            self.health_table.setColumnWidth(col, wd)
        outer.addWidget(self.health_table, 1)
        i18n.on_change(self._relang)
        return w

    def _relang(self, _code=None):
        self.health_table.setHorizontalHeaderLabels([t("re.col_status"), t("re.col_check"), t("re.col_address"), "RVA",
                                                     t("re.col_live"), t("re.col_detail")])

    def run_health(self):
        self.health_sum.setText(t("re.running_checks"))
        self.health_btn.setEnabled(False)
        if not self._req("health"):
            self.health_sum.setText("")
            self.health_btn.setEnabled(True)

    def _got_health(self, d):
        self._health = d
        rows = d.get("rows", [])
        self.session.add_health(rows)
        self._fill_health(d)
        n = {k: sum(1 for r in rows if r["status"] == k) for k in ("OK", "INFO", "WARN", "FAIL")}
        n["OK"] += n["INFO"]
        self.health_sum.setText(f"OK {n['OK']}  WARN {n['WARN']}  FAIL {n['FAIL']}")
        self.health_copy.setEnabled(bool(rows))
        self._refresh_ghidra()

    def _fill_health(self, d):
        rows = d.get("rows", [])
        t = self.health_table
        t.setRowCount(len(rows))
        for i, r in enumerate(rows):
            col = STATUS_COLOR.get(r["status"], theme.TEXT)
            t.setItem(i, 0, _item(r["status"], col))
            t.setItem(i, 1, _item(r["name"]))
            t.setItem(i, 2, _item(_hex(r["address"]), mono=True))
            t.setItem(i, 3, _item(_hex(r["rva"]), mono=True))
            t.setItem(i, 4, _item(r["value"], mono=True))
            t.setItem(i, 5, _item(r["detail"], theme.TEXT_MUTED))

    def copy_report(self):
        text = self._health.get("report", "")
        if text:
            self.ctl.copy_text(text)
            self._say(t("re.report_copied"))

    def export_bundle(self, folder=None):
        """One .txt with app info, the last health report and the log tail (personal data masked). Returns its path."""
        from pathlib import Path
        from src import app_dirs, debug_bundle
        try:
            logs = Path(folder) if folder else app_dirs.logs_dir()
            content = debug_bundle.build_bundle(
                language=i18n.get_language(), clients=len(self.ctl.clients()),
                health_report=self._health.get("report", ""),
                log_text=debug_bundle.log_tail(debug_bundle.current_log(app_dirs.logs_dir())))
            out = debug_bundle.write_bundle(logs, content)
        except Exception as e:
            self._say(t("re.bundle_failed", err=f"{type(e).__name__}: {e}"))
            return None
        self.bundle_path.setText(t("re.bundle_saved", path=debug_bundle.anonymize(str(out))))
        self.bundle_path.setToolTip(str(out))
        self._say(t("re.bundle_saved", path=out.name))
        return out

    # ================================================================ 4. ghidra
    def _build_ghidra(self) -> QWidget:
        w = QWidget(); outer = QVBoxLayout(w); outer.setContentsMargins(0, 0, 0, 0); outer.setSpacing(0)
        self.gh_export = button(t("ui.export_ghidra_script_py"), "export", primary=True)
        self.gh_export.clicked.connect(lambda _=False: self.export_ghidra())
        self.gh_summary = QLabel(""); self.gh_summary.setObjectName("Mono")
        outer.addWidget(_toolbar([self.gh_export], [self.gh_summary]))
        info = QLabel("Labels are RVA based (ImageBase, RTTI vtables, health RVAs, annotated behavior offsets), "
                      "so they follow currentProgram.getImageBase() in Ghidra.")
        info.setObjectName("Muted"); info.setWordWrap(True); info.setContentsMargins(14, 8, 14, 8)
        outer.addWidget(info)
        self.gh_preview = QPlainTextEdit(); self.gh_preview.setReadOnly(True)
        self.gh_preview.setStyleSheet("border: none; border-radius: 0; border-top: 1px solid " + theme.CARD_BORDER + ";")
        outer.addWidget(self.gh_preview, 1)
        return w

    def _got_modules(self, d):
        self.session.set_module(d["base"], d.get("size", 0), d.get("name", ""))
        self._refresh_ghidra()

    def _refresh_ghidra(self):
        s = self.session
        self.gh_summary.setText(f"ImageBase {_hex(s.image_base)}   RTTI classes {len(s.vtables)}   "
                                f"health RVAs {len(s.rvas)}   notes {len(s.notes)}")
        self.gh_preview.setPlainText(s.ghidra_script() if s.image_base else "# Select a hooked client to read the ImageBase.")

    def export_ghidra(self):
        if not self.session.image_base:
            self._say(t("re.no_imagebase"))
            return
        path, _ = QFileDialog.getSaveFileName(self, t("re.export_title"), "erebus_ghidra.py", "Python (*.py)")
        if not path:
            return
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(self.session.ghidra_script())
        self._say(t("re.ghidra_written", path=path))

    # ================================================================ shell
    def _set_tab(self, key: str):
        if key != "inspector":
            self.stop_watch()
        self.stack.setCurrentWidget(self._pages[key])
        if key == "ghidra":
            self._refresh_ghidra()

    def exports(self) -> dict:
        return {"retheme": lambda: None, "stop_watch": self.stop_watch}
