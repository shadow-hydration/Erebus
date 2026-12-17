"""Console page (native): live loguru output with level filters, text search, autoscroll, clear and copy.

`LogSink` is the loguru sink (`logger.add(page.sink)`); it is thread-safe: `write` only parses and emits a
signal, the buffer and the view are touched on the GUI thread. Copy log works locally (no backend round trip),
so it also works with 0 hooked clients; the legacy `CopyConsole` / `UpdateConsole` backend commands map to
`copy_logs()` / `toggle_expanded()`.
"""
from __future__ import annotations

import re
from collections import deque

from PyQt6.QtCore import QObject, QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton

from src.ui import theme
from src.ui.controller import Controller
from src.ui.icons import icon
from src.ui.pages.base import Page
from src.ui.widgets.common import button
from src.i18n import t

MAX_LINES = 2000
LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
_GROUP = {"DEBUG": "DEBUG", "TRACE": "DEBUG", "INFO": "INFO", "SUCCESS": "INFO", "WARNING": "WARNING",
          "ERROR": "ERROR", "CRITICAL": "ERROR"}
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_LEVEL = re.compile(r"\|\s*(TRACE|DEBUG|INFO|SUCCESS|WARNING|ERROR|CRITICAL)\s*\|")
_LEVEL_COLOR = {"DEBUG": theme.TEXT_FAINT, "INFO": theme.TEXT, "WARNING": theme.WARN, "ERROR": theme.ERR}


def parse_line(message: str):
    """(full_text, short_text, level_group) for one loguru line (ANSI stripped)."""
    clean = _ANSI.sub("", message)
    m = _LEVEL.search(clean)
    raw_level = m.group(1) if m else next((l for l in ("CRITICAL", "ERROR", "WARNING", "SUCCESS", "INFO") if l in clean), "DEBUG")
    parts = clean.split(" | ", 2)
    rest = parts[2] if len(parts) == 3 else clean
    _, sep, msg = rest.partition(" - ")
    short = f"{raw_level} - {msg.lstrip() if sep else clean}"
    return clean, short.rstrip("\n"), _GROUP.get(raw_level, "DEBUG")


class _Bridge(QObject):
    line = pyqtSignal(str, str, str)


class LogSink:
    """File-like loguru sink; safe to call from any thread."""

    def __init__(self):
        self.bridge = _Bridge()
        self.copy = lambda: None                        # wired by ConsolePage (legacy CopyConsole command)
        self.toggle_show_expanded_logs = lambda: None   # wired by ConsolePage (legacy UpdateConsole command)

    def write(self, message):
        try:
            self.bridge.line.emit(*parse_line(message))
        except Exception:
            pass

    def flush(self):
        pass


class ConsolePage(Page):
    def __init__(self, ctl: Controller, widget_tags: dict | None = None):
        super().__init__(t("nav.console"), ctl.translate('console_support'))
        self.ctl = ctl
        tl = ctl.translate
        self.buffer: deque = deque(maxlen=MAX_LINES)     # (full, short, level)
        self.expanded = False
        self.sink = LogSink()

        bar = QHBoxLayout(); bar.setSpacing(6)
        self.level_btns: dict = {}
        for lv in LEVELS:
            b = QPushButton(lv.title()); b.setObjectName("Seg"); b.setCheckable(True); b.setChecked(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(f"QPushButton#Seg:checked {{ color: {_LEVEL_COLOR[lv]}; background: {theme.HOVER}; "
                            f"border-color: {_LEVEL_COLOR[lv]}; }}")
            b.toggled.connect(lambda _=False: self.refresh())
            self.level_btns[lv] = b
            bar.addWidget(b)
        self.search = QLineEdit(); self.search.setPlaceholderText(t("console.search")); self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _=None: self.refresh())
        bar.addSpacing(8); bar.addWidget(self.search, 1)
        self.autoscroll = QCheckBox(t("ui.autoscroll")); self.autoscroll.setChecked(True)
        self.autoscroll.toggled.connect(lambda on: on and self._scroll_end())
        bar.addWidget(self.autoscroll)
        self.root.addLayout(bar)

        self.view = QPlainTextEdit(); self.view.setReadOnly(True); self.view.setMaximumBlockCount(MAX_LINES)
        self.view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        if widget_tags is not None:
            widget_tags['-CONSOLE-'] = self.view
        self.root.addWidget(self.view, 1)

        row = QHBoxLayout(); row.setSpacing(8)
        self.count = QLabel(""); self.count.setObjectName("Muted")
        self.expand_btn = button(tl('collapse_expand_logs'), "expand")
        self.clear_btn = button(t("ui.clear"), "trash")
        self.copy_btn = button(tl('copy_logs'), "copy", primary=True)
        self.expand_btn.clicked.connect(lambda _=False: self.toggle_expanded())
        self.clear_btn.clicked.connect(lambda _=False: self.clear())
        self.copy_btn.clicked.connect(lambda _=False: self.copy_logs())
        ctl.bind(self.copy_btn, tl('copy_logs'), self.copy_logs)
        row.addWidget(self.count); row.addStretch(1)
        for b in (self.expand_btn, self.clear_btn, self.copy_btn):
            row.addWidget(b)
        self.root.addLayout(row)

        self.sink.bridge.line.connect(self.add_line)
        self.sink.copy = self.copy_logs
        self.sink.toggle_show_expanded_logs = self.toggle_expanded

    # ---- model ----
    def add_line(self, full: str, short: str, level: str):
        self.buffer.append((full, short, level))
        if self._matches(full, short, level):
            self.view.appendPlainText((full if self.expanded else short).rstrip("\n"))
            if self.autoscroll.isChecked():
                self._scroll_end()
        self._update_count()

    def _enabled_levels(self) -> set:
        return {lv for lv, b in self.level_btns.items() if b.isChecked()}

    def _matches(self, full: str, short: str, level: str) -> bool:
        if level not in self._enabled_levels():
            return False
        q = self.search.text().strip().lower()
        return not q or q in full.lower()

    def refresh(self):
        lines = [(full if self.expanded else short).rstrip("\n")
                 for full, short, level in self.buffer if self._matches(full, short, level)]
        self.view.setPlainText("\n".join(lines))
        if self.autoscroll.isChecked():
            self._scroll_end()
        self._update_count(len(lines))

    def _update_count(self, shown: int | None = None):
        if shown is None:
            shown = sum(1 for e in self.buffer if self._matches(*e))
        self.count.setText(f"{shown} / {len(self.buffer)} lines")

    def _scroll_end(self):
        sb = self.view.verticalScrollBar()
        sb.setValue(sb.maximum())

    # ---- actions ----
    def clear(self):
        self.buffer.clear()
        self.view.clear()
        self._update_count()

    def copy_logs(self):
        """Whole buffer (not just the filtered view), full lines, as a markdown block."""
        self.ctl.copy_text("```\n" + "".join(f if f.endswith("\n") else f + "\n" for f, _, _ in self.buffer) + "```")

    def toggle_expanded(self, override: bool | None = None):
        self.expanded = (not self.expanded) if override is None else bool(override)
        self.expand_btn.setIcon(icon("collapse" if self.expanded else "expand", theme.TEXT, 16))
        self.expand_btn.setIconSize(QSize(16, 16))
        self.refresh()

    def exports(self) -> dict:
        return {"sink": self.sink, "copy": self.copy_logs, "toggle_expanded": self.toggle_expanded}
