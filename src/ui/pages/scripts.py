"""Scripts page (native): bot script scanner, run/pause/stop/import, hook pre-check, live console."""
from __future__ import annotations

import datetime as dt
from html import escape

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QColor
from PyQt6.QtGui import QFontMetrics
from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QFrame, QHBoxLayout, QHeaderView, QLabel,
                             QPlainTextEdit, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from src.ui import theme
from src.ui.controller import ClientInfo, Controller
from src.ui.icons import icon
from src.ui.pages.base import Page
from src.ui.widgets.common import FlowLayout, button
from src import i18n
from src.i18n import t

LEVEL_COLOR = {"error": theme.ERR, "warn": theme.WARN, "warning": theme.WARN, "info": theme.TEXT,
               "debug": theme.TEXT_FAINT, "ok": theme.OK}
STATE_COLOR = {"running": theme.ACCENT, "paused": theme.WARN, "error": theme.ERR,
               "stopped": theme.TEXT_MUTED, "idle": theme.TEXT_MUTED}
KIND_SHORT = {"Bot Script (ShadowLang)": "ShadowLang", "Bot Script (legacy)": "legacy", "Combat Config": "combat"}
TABLE_MIN_H = 110                   # header + ~3 rows
PREVIEW_MIN_LINES = 6               # the scanner keeps 6 preview lines: all of them readable, none cut in half
CONSOLE_MIN_LINES = 4


def lines_height(edit: QPlainTextEdit, n: int) -> int:
    """Height that shows `n` whole text lines of `edit` (frame + document margins included)."""
    fm = QFontMetrics(edit.font())
    return int(n * fm.lineSpacing() + 2 * edit.document().documentMargin() + 2 * edit.frameWidth() + 4)


ORIGINS = (("LIBRARY", "library"), ("DOWNLOADS", "downloads"), ("EXTRA", "extra"))


def origin_label(origin: str) -> str:
    """Table text of a script's origin: `Script` (Documents\\Script), `Downloads`, `Extra`."""
    key = dict(ORIGINS).get(origin)
    return str(t(f"scripts.origin_{key}")) if key else str(origin)


def banner_text(scripts: list) -> str:
    """v1.3.0: `Found 3 script(s): 2 in Documents\\Script, 1 in Downloads` - the number is the rows the table shows
    (before: only the valid Downloads ones, `Found 2 ... in Downloads` while the table listed 3 from the library)."""
    if not scripts:
        return ""
    parts = []
    for origin, key in ORIGINS:
        n = sum(1 for s in scripts if s.get("origin") == origin)
        if n:
            parts.append(str(t(f"scripts.where_{key}", n=n)))
    return str(t("scripts.banner", n=len(scripts), parts=", ".join(parts)))


def hook_precheck(clients: list) -> tuple[str, str]:
    """(text, color) summarising whether scripts can talk to a game client."""
    ok = sum(1 for c in clients if c.hook_state == "ok")
    if ok:
        return str(t("scripts.ready", n=ok)), theme.OK
    if any(c.hook_state == "pending" for c in clients):
        return str(t("scripts.hooking")), theme.WARN
    return str(t("scripts.no_client")), theme.WARN


class ScriptsPage(Page):
    def __init__(self, ctl: Controller):
        super().__init__(t("page.scripts.title"), t("page.scripts.subtitle"), scroll=True)
        self.ctl = ctl
        self._rows: list = ctl.scripts()                       # live list shared with the palette

        # ---- hook pre-check + download banner ----
        top = QFrame(); top.setObjectName("Card")
        tl_ = QHBoxLayout(top); tl_.setContentsMargins(14, 10, 14, 10); tl_.setSpacing(10)
        self.hook_icon = QLabel(); self.hook_icon.setFixedWidth(20)
        self.hook_lbl = QLabel(); self.hook_lbl.setObjectName("Muted"); self.hook_lbl.setWordWrap(True)
        tl_.addWidget(self.hook_icon); tl_.addWidget(self.hook_lbl, 1)
        self.test_btn = button(t("ui.hook_test"), "hook")
        self.test_btn.setToolTip(t("scripts.probe_tip"))
        self.test_btn.clicked.connect(ctl.hook_test)
        tl_.addWidget(self.test_btn)
        self.root.addWidget(top)

        self.banner = QLabel(); self.banner.setObjectName("Muted"); self.banner.setVisible(False)
        self.banner.setWordWrap(True)
        self.root.addWidget(self.banner)

        # ---- actions (v1.3.0: toolbar above the resizable panes, so it is never pushed out at a compact size) ----
        self.actions_box = QWidget(); self.actions_box.setObjectName("Bare")   # wraps: one row forced ~984 px (v1.1.0)
        row = FlowLayout(self.actions_box, hspacing=8, vspacing=8, vcenter=True); row.setContentsMargins(0, 0, 0, 0)
        self.run_btn = button(t("ui.run"), "play", primary=True)
        self.pause_btn = button(t("ui.pause"), "pause")
        self.stop_btn = button(t("ui.stop"), "stop")
        self.import_btn = button(t("ui.import"), "download")
        self.reload_btn = button(t("scripts.refresh_list"), "retry")
        self.folder_btn = button(t("scripts.open_folder"), "folder")      # v1.3.0: Documents\Script in Explorer
        self.run_btn.setToolTip(t("scripts.run_tip"))
        self.stop_btn.setToolTip(t("scripts.stop_tip"))
        self.import_btn.setToolTip(t("scripts.import_tip"))
        self.reload_btn.setToolTip(t("scripts.reload_tip"))
        self.folder_btn.setToolTip(t("scripts.open_folder_tip"))
        for b in (self.run_btn, self.pause_btn, self.stop_btn, self.import_btn, self.reload_btn, self.folder_btn):
            row.addWidget(b)
        self.show_bad = QCheckBox(t("ui.show_unrecognized_invalid"))
        self.show_bad.setChecked(ctl.show_invalid())
        self.show_bad.setMinimumHeight(self.run_btn.sizeHint().height())    # same row height: centred on the buttons
        row.addWidget(self.show_bad)
        self.root.addWidget(self.actions_box)

        self.folder_lbl = QLabel(); self.folder_lbl.setObjectName("Hint"); self.folder_lbl.setWordWrap(True)
        self.root.addWidget(self.folder_lbl)

        # ---- table | preview | console: one vertical splitter, every pane keeps a readable minimum ----
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels([t("scripts.col_file"), t("scripts.col_origin"), t("scripts.col_type"), t("scripts.col_status"), t("scripts.col_modified")])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c in (1, 2, 3, 4):
            h.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setMinimumHeight(TABLE_MIN_H)

        self.preview = QPlainTextEdit(); self.preview.setReadOnly(True)
        self.preview.setPlaceholderText(t("scripts.preview"))
        self.preview.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.preview.setMinimumHeight(lines_height(self.preview, PREVIEW_MIN_LINES))   # was max 72 px: ~3 lines, cut

        log_box = QWidget(); log_box.setObjectName("Bare")
        ll = QVBoxLayout(log_box); ll.setContentsMargins(0, 4, 0, 0); ll.setSpacing(6)
        self.status = QLabel(t("ui.bot_idle")); self.status.setObjectName("Mono")
        ll.addWidget(self.status)
        self.console = QPlainTextEdit(); self.console.setReadOnly(True)
        self.console.setMaximumBlockCount(3000)
        self.console.setObjectName("Console")
        self.console.setMinimumHeight(lines_height(self.console, CONSOLE_MIN_LINES))
        ll.addWidget(self.console, 1)

        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setObjectName("ScriptsSplit")
        self.splitter.setChildrenCollapsible(False)                    # a pane is never dragged down to nothing
        self.splitter.setHandleWidth(8)
        for w_, stretch in ((self.table, 3), (self.preview, 2), (log_box, 3)):
            self.splitter.addWidget(w_)
            self.splitter.setStretchFactor(self.splitter.count() - 1, stretch)
        self.root.addWidget(self.splitter, 1)

        # ---- wiring ----
        self.table.itemSelectionChanged.connect(self._on_select)
        self.table.cellDoubleClicked.connect(lambda *_: self.do_run())
        self.run_btn.clicked.connect(self.do_run)
        self.pause_btn.clicked.connect(ctl.toggle_pause)
        self.stop_btn.clicked.connect(ctl.stop_bot)
        self.import_btn.clicked.connect(self.do_import)
        self.reload_btn.clicked.connect(lambda: ctl.rescan(self.show_bad.isChecked()))
        self.folder_btn.clicked.connect(lambda _=False: self.open_folder())
        self.show_bad.toggled.connect(lambda v: ctl.rescan(v))
        self._setup_watcher()
        ctl.scripts_changed.connect(self.set_scripts)
        ctl.bot_event.connect(self.on_bot_event)
        ctl.selftest_done.connect(self.on_selftest)
        ctl.clients_changed.connect(self._on_clients)
        self._on_clients(ctl.clients())
        self.set_scripts(self._rows)
        self._refresh_buttons()
        i18n.on_change(self._relang)

    def _fit_minimums(self):
        """Pane minimums from the fonts really in use (the stylesheet's mono font is known only once polished)."""
        self.preview.setMinimumHeight(lines_height(self.preview, PREVIEW_MIN_LINES))
        self.console.setMinimumHeight(lines_height(self.console, CONSOLE_MIN_LINES))

    def showEvent(self, e):
        super().showEvent(e)
        self._fit_minimums()

    def layout_keys(self) -> dict:
        return {"scripts_table": self.table, "scripts_preview": self.preview, "scripts_console": self.console,
                "scripts_show_invalid": self.show_bad}

    def _relang(self, _code=None):
        self.table.setHorizontalHeaderLabels([t("scripts.col_file"), t("scripts.col_origin"), t("scripts.col_type"),
                                              t("scripts.col_status"), t("scripts.col_modified")])
        self._on_clients(self.ctl.clients())
        self.set_scripts(self._rows)
        self._refresh_buttons()
        self._show_folder()

    # ---- v1.3.0 Documents\Script: live list + Explorer ----
    def _setup_watcher(self):
        """A file added / changed / removed in the Script folder re-scans the list (debounced 600 ms)."""
        from PyQt6.QtCore import QFileSystemWatcher, QTimer
        self._rescan_timer = QTimer(self); self._rescan_timer.setSingleShot(True); self._rescan_timer.setInterval(600)
        self._rescan_timer.timeout.connect(lambda: self.ctl.rescan(self.show_bad.isChecked()))
        self.watcher = QFileSystemWatcher(self)
        self.watcher.directoryChanged.connect(lambda _p: self._rescan_timer.start())
        self._watch_folder()
        self._show_folder()

    def _watch_folder(self):
        try:
            folder = self.ctl.scripts_folder()
            if folder is not None and folder.is_dir() and str(folder) not in self.watcher.directories():
                self.watcher.addPath(str(folder))
        except Exception:
            pass

    def _show_folder(self, error: str = ""):
        try:
            folder = self.ctl.scripts_folder()
        except Exception:
            folder = None
        self.folder_lbl.setText(error or str(t("scripts.folder", path=folder or "?")))
        self.folder_lbl.setStyleSheet(f"color: {theme.ERR};" if error else "")

    def open_folder(self) -> bool:
        ok, err = self.ctl.open_scripts_folder()
        self._watch_folder()                       # created on demand: watch it from now on
        self._show_folder("" if ok else str(t("scripts.open_folder_err", detail=err)))
        return ok

    # ---- helpers ----
    def selected(self) -> dict | None:
        r = self.table.currentRow()
        return self._rows[r] if 0 <= r < len(self._rows) else None

    def log(self, level: str, msg: str, ts: float | None = None):
        t = dt.datetime.fromtimestamp(ts) if ts else dt.datetime.now()
        color = LEVEL_COLOR.get(level, theme.TEXT)
        safe = escape(msg).replace("\n", "<br>&nbsp;&nbsp;")
        self.console.appendHtml(f'<span style="color:{theme.TEXT_FAINT}">{t:%H:%M:%S}</span> '
                                f'<span style="color:{color}">{safe}</span>')

    def _on_clients(self, clients: list[ClientInfo]):
        text, color = hook_precheck(clients)
        self.hook_lbl.setText(text)
        self.hook_icon.setPixmap(icon("check" if color == theme.OK else "hook", color, 18).pixmap(QSize(18, 18)))

    def _on_select(self):
        s = self.selected()
        if not s:
            self.preview.setPlainText("")
        else:
            head = "\n".join(s["preview"])
            if s["error"]:
                head = f"! {s['error']}" + (f" (line {s['error_line']})" if s["error_line"] else "") + "\n" + head
            self.preview.setPlainText(head)
        self._refresh_buttons()

    def _refresh_buttons(self):
        s, st = self.selected(), self.ctl.bot_state
        self.run_btn.setEnabled(bool(s and s["valid"]))
        self.import_btn.setEnabled(bool(s and s["origin"] != "LIBRARY"))
        live = st in ("running", "paused")
        self.pause_btn.setEnabled(live)
        self.pause_btn.setText(t("scripts.resume") if st == "paused" else t("ui.pause"))
        self.pause_btn.setIcon(icon("play" if st == "paused" else "pause", theme.TEXT, 16))
        self.stop_btn.setEnabled(live)

    def do_run(self):
        s = self.selected()
        if s and s["valid"]:
            self.ctl.run_script(s["path"])

    def do_import(self):
        s = self.selected()
        if s:
            self.ctl.import_script(s["path"])

    # ---- backend feeds ----
    def set_scripts(self, items: list):
        if hasattr(self, "watcher"):
            self._watch_folder()                   # the backend creates the folder at start-up
        if items is not self._rows:
            self._rows[:] = items
        keep = (self.selected() or {}).get("path")
        self.table.blockSignals(True)
        self.table.setRowCount(len(self._rows))
        for r, s in enumerate(self._rows):
            vals = [s["name"], origin_label(s["origin"]), KIND_SHORT.get(s["kind"], s["kind"]), s["status"],
                    dt.datetime.fromtimestamp(s["mtime"]).strftime("%Y-%m-%d %H:%M")]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c == 3:
                    it.setForeground(QColor(theme.OK if s["valid"] else theme.ERR))
                if c == 1:
                    it.setForeground(QColor(theme.ACCENT if s["origin"] == "DOWNLOADS" else theme.TEXT_MUTED))
                it.setToolTip("\n".join([s["path"], s["kind"]] + ([s["error"]] if s["error"] else [])))
                self.table.setItem(r, c, it)
            if keep and s["path"] == keep:
                self.table.selectRow(r)
        self.table.blockSignals(False)
        txt = banner_text(self._rows)
        self.banner.setText(txt); self.banner.setVisible(bool(txt))
        if self.table.currentRow() < 0 and self._rows:
            self.table.selectRow(0)
        self._on_select()

    def on_bot_event(self, ev: dict):
        if ev.get("type") == "log":
            self.log(ev.get("level", "info"), ev.get("msg", ""), ev.get("ts"))
        elif ev.get("type") == "state":
            st = ev.get("state", "idle")
            line = f":{ev['line']}" if ev.get("line") else ""
            self.status.setText(f"bot: {st}  {ev.get('name', '')}{line}")
            self.status.setStyleSheet(f"color: {STATE_COLOR.get(st, theme.TEXT)};")
            self._refresh_buttons()

    def on_selftest(self, results):
        self.log("info", "hook self-test:")
        for name, ok, detail in results:
            self.log("ok" if ok else "error", f"  {'OK  ' if ok else 'FAIL'} {name}: {detail}")
