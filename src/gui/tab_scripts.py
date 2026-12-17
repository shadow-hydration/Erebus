"""Scripts tab: Downloads/Library bot scanner, one-click run/switch/import, live bot console."""
from __future__ import annotations

import datetime as dt

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QAbstractItemView, QCheckBox, QHBoxLayout, QHeaderView, QLabel, QPlainTextEdit,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from src import design
from src.gui.commands import GUICommand, GUICommandType

_LEVEL_COLOR = {"error": design.ERR, "warn": design.WARN, "warning": design.WARN,
                "info": design.TEXT, "debug": design.TEXT_MUTED, "ok": design.OK}
_STATE_COLOR = {"running": design.ACCENT, "paused": design.WARN, "error": design.ERR,
                "stopped": design.TEXT_MUTED, "idle": design.TEXT_MUTED}


def banner_text(scripts: list[dict]) -> str:
    n = sum(1 for s in scripts if s["origin"] == "DOWNLOADS" and s["valid"])
    return f"Trovati {n} script bot in Downloads — seleziona quale usare" if n else ""


def build_scripts_tab(ctx):
    send = ctx.send_queue
    mono = design.MONO_FONT
    scripts: list[dict] = []
    state = {"bot": "idle"}

    root = QWidget()
    lay = QVBoxLayout(root)
    lay.setContentsMargins(4, 4, 4, 4)
    lay.setSpacing(4)

    banner = QLabel("")
    banner.setStyleSheet(f"QLabel {{ background: {design.SURFACE}; border: 1px solid {design.BORDER};"
                         f" border-left: 2px solid {design.ACCENT}; padding: 3px 6px; }}")
    banner.setVisible(False)
    lay.addWidget(banner)

    table = QTableWidget(0, 5)
    table.setHorizontalHeaderLabels(["File", "Origin", "Type", "Status", "Modified"])
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(20)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setShowGrid(False)
    h = table.horizontalHeader()
    h.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
    for c in (1, 2, 3, 4):
        h.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
    table.setMinimumHeight(96)
    lay.addWidget(table, 2)

    preview = QPlainTextEdit()
    preview.setReadOnly(True)
    preview.setMaximumHeight(62)
    preview.setPlaceholderText("preview")
    lay.addWidget(preview)

    row = QHBoxLayout()
    row.setSpacing(4)

    def mk(text, tip):
        b = QPushButton(text)
        b.setToolTip(tip)
        return b

    run_btn = mk("Run", "Start the selected script (switches if another bot is running)")
    pause_btn = mk("Pause", "Pause / resume the running bot")
    stop_btn = mk("Stop", "Stop the bot and release held keys")
    import_btn = mk("Import", "Copy into %APPDATA%\\erebus\\bots (original untouched)")
    reload_btn = mk("Reload", "Rescan Downloads and library")
    test_btn = mk("Hook test", "Probe wizwalker hooks on every attached client")
    show_bad = QCheckBox("show unrecognized / invalid")
    for b in (run_btn, pause_btn, stop_btn, import_btn, reload_btn, test_btn):
        row.addWidget(b)
    row.addStretch()
    row.addWidget(show_bad)
    lay.addLayout(row)

    status = QLabel("bot: idle")
    status.setStyleSheet(f"QLabel {{ font-family: {mono}; color: {design.TEXT_MUTED}; }}")
    lay.addWidget(status)

    console = QPlainTextEdit()
    console.setReadOnly(True)
    console.setMaximumBlockCount(3000)
    lay.addWidget(console, 3)

    # -- behaviour -----------------------------------------------------------------
    def selected() -> dict | None:
        r = table.currentRow()
        return scripts[r] if 0 <= r < len(scripts) else None

    def log(level: str, msg: str, ts: float | None = None):
        t = dt.datetime.fromtimestamp(ts).strftime("%H:%M:%S") if ts else dt.datetime.now().strftime("%H:%M:%S")
        color = _LEVEL_COLOR.get(level, design.TEXT)
        safe = msg.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br>&nbsp;&nbsp;")
        console.appendHtml(f'<span style="color:{design.TEXT_MUTED}">{t}</span> <span style="color:{color}">{safe}</span>')

    def on_select():
        s = selected()
        if not s:
            preview.setPlainText("")
        else:
            head = "\n".join(s["preview"])
            if s["error"]:
                head = f"! {s['error']}" + (f" (line {s['error_line']})" if s["error_line"] else "") + "\n" + head
            preview.setPlainText(head)
        refresh_buttons()

    def refresh_buttons():
        s = selected()
        st = state["bot"]
        run_btn.setEnabled(bool(s and s["valid"]))
        import_btn.setEnabled(bool(s and s["origin"] != "LIBRARY"))
        pause_btn.setEnabled(st in ("running", "paused"))
        pause_btn.setText("Resume" if st == "paused" else "Pause")
        stop_btn.setEnabled(st in ("running", "paused"))

    def set_scripts(items: list[dict]):
        keep = (selected() or {}).get("path")
        scripts[:] = items
        table.setRowCount(len(items))
        for r, s in enumerate(items):
            short = {"Bot Script (ShadowLang)": "ShadowLang", "Bot Script (legacy)": "legacy",
                     "Combat Config": "combat"}.get(s["kind"], s["kind"])
            vals = [s["name"], s["origin"], short, s["status"],
                    dt.datetime.fromtimestamp(s["mtime"]).strftime("%Y-%m-%d %H:%M")]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c == 3:
                    it.setForeground(QColor(design.OK if s["valid"] else design.ERR))
                if c == 1:
                    it.setForeground(QColor(design.ACCENT if s["origin"] == "DOWNLOADS" else design.TEXT_MUTED))
                tip = [s["path"], s["kind"]] + ([s["error"]] if s["error"] else [])
                it.setToolTip(chr(10).join(tip))
                table.setItem(r, c, it)
            if keep and s["path"] == keep:
                table.selectRow(r)
        txt = banner_text(items)
        banner.setText(txt)
        banner.setVisible(bool(txt))
        if table.currentRow() < 0 and items:
            table.selectRow(0)
        on_select()

    def on_bot_event(ev: dict):
        if ev.get("type") == "log":
            log(ev.get("level", "info"), ev.get("msg", ""), ev.get("ts"))
        elif ev.get("type") == "state":
            state["bot"] = ev.get("state", "idle")
            line = f":{ev['line']}" if ev.get("line") else ""
            status.setText(f"bot: {state['bot']}  {ev.get('name', '')}{line}")
            status.setStyleSheet(f"QLabel {{ font-family: {mono}; color: {_STATE_COLOR.get(state['bot'], design.TEXT)}; }}")
            refresh_buttons()

    def on_selftest(results):
        log("info", "hook self-test:")
        for name, ok, detail in results:
            log("ok" if ok else "error", f"  {'OK  ' if ok else 'FAIL'} {name}: {detail}")

    def do_run():
        s = selected()
        if s and s["valid"]:
            send.put(GUICommand(GUICommandType.RunScript, s["path"]))

    def do_pause():
        send.put(GUICommand(GUICommandType.ResumeBot if state["bot"] == "paused" else GUICommandType.PauseBot))

    def do_import():
        s = selected()
        if s:
            send.put(GUICommand(GUICommandType.ImportScript, s["path"]))

    def rescan():
        send.put(GUICommand(GUICommandType.ScanScripts, show_bad.isChecked()))

    table.itemSelectionChanged.connect(on_select)
    table.cellDoubleClicked.connect(lambda *_: do_run())
    run_btn.clicked.connect(do_run)
    pause_btn.clicked.connect(do_pause)
    stop_btn.clicked.connect(lambda: send.put(GUICommand(GUICommandType.KillBot)))
    import_btn.clicked.connect(do_import)
    reload_btn.clicked.connect(rescan)
    test_btn.clicked.connect(lambda: send.put(GUICommand(GUICommandType.HookSelfTest)))
    show_bad.toggled.connect(lambda _: rescan())
    refresh_buttons()

    ctx.exports['scripts'] = {
        'set_scripts': set_scripts, 'on_bot_event': on_bot_event, 'on_selftest': on_selftest,
        'scripts': scripts, 'log': log, 'rescan': rescan,
    }
    return root
