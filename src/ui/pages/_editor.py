"""Shared body of the Bot / Combat pages: text editor + import / export / recent + page-specific actions."""
from __future__ import annotations

import os

from PyQt6.QtCore import QSize
from PyQt6.QtWidgets import QFileDialog, QMenu, QTextEdit, QWidget

from src.ui.controller import Controller
from src.ui.icons import icon
from src.ui.pages.base import Page
from src.ui.widgets.common import FlowLayout, advanced_header, button


class EditorPage(Page):
    CATEGORY = ""          # recent-imports bucket
    TAG = ""               # widget_tags key the backend fills through UpdateWindow
    WIKI = ""
    DEFAULT_NAME = "file.txt"
    IMPORT_KEY = "import_bot"
    EXPORT_KEY = "export_bot"
    LIBRARY_SUB = ""       # bundled preset folder (library/<sub>) the Import dialog opens in
    USE_SCRIPTS_DIR = False  # v1.3.0: import / export in Documents\Script (bot scripts)

    def __init__(self, ctl: Controller, widget_tags: dict | None, title: str, subtitle: str):
        super().__init__(title, subtitle)
        self.ctl = ctl
        self.tl = ctl.translate
        self.root.insertLayout(2, advanced_header(ctl, self.WIKI))
        self.editor = QTextEdit(); self.editor.setAcceptRichText(False)
        if widget_tags is not None:
            widget_tags[self.TAG] = self.editor
        self.root.addWidget(self.editor, 1)
        # action buttons wrap: 6 long labels in one QHBoxLayout forced the window to 1284 px (v1.1.0, clipped at 1100)
        self.row_box = QWidget(); self.row_box.setObjectName("Bare")
        self.row = FlowLayout(self.row_box, hspacing=8, vspacing=8); self.row.setContentsMargins(0, 0, 0, 0)
        self.root.addWidget(self.row_box)

    def _action(self, text: str, icon_name: str, cb, primary: bool = False, action_id: str | None = None):
        b = button(text, icon_name, primary=primary)
        b.clicked.connect(lambda _=False, f=cb: f())
        self.ctl.bind(b, text, cb, action_id)
        return b

    def _fill_row(self, buttons):
        for b in buttons:
            self.row.addWidget(b)

    def layout_keys(self) -> dict:
        return {"editor": self.editor, "actions": self.row_box}

    # ---- file helpers ----
    def load_file(self, path: str) -> bool:
        try:
            with open(path, encoding="utf-8") as f:
                self.editor.setPlainText(f.read())
        except Exception:
            return False
        self.ctl.add_recent(self.CATEGORY, path)
        return True

    def save_file(self, path: str) -> bool:
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.editor.toPlainText())
        except Exception:
            return False
        return True

    def _scripts_dir(self) -> str:
        """v1.3.0: Documents\\Script for the pages that edit bot scripts (USE_SCRIPTS_DIR), when it exists."""
        if not self.USE_SCRIPTS_DIR:
            return ""
        try:
            d = self.ctl.scripts_folder()
            return str(d) if d is not None and d.is_dir() else ""
        except Exception:
            return ""

    def import_file(self):
        start = self._scripts_dir()
        if not start and self.LIBRARY_SUB:
            from src import app_dirs
            d = app_dirs.library_dir() / self.LIBRARY_SUB
            start = str(d) if d.is_dir() else ""
        path, _ = QFileDialog.getOpenFileName(self.window(), self.tl(self.IMPORT_KEY), start, "Text Files (*.txt)")
        if path:
            self.load_file(path)

    def export_file(self):
        start = self._scripts_dir()
        default = os.path.join(start, self.DEFAULT_NAME) if start else self.DEFAULT_NAME
        path, _ = QFileDialog.getSaveFileName(self.window(), self.tl(self.EXPORT_KEY), default, "Text Files (*.txt)")
        if path:
            self.save_file(path)

    def show_recent(self):
        menu = QMenu(self)
        recent = self.ctl.recent(self.CATEGORY)
        if not recent:
            menu.addAction(self.tl("no_recent_imports")).setEnabled(False)
        for path in recent:
            act = menu.addAction(os.path.basename(path))
            act.setToolTip(path)
            act.triggered.connect(lambda _=False, p=path: self.load_file(p))
        menu.exec(self.recent_btn.mapToGlobal(self.recent_btn.rect().bottomLeft()))

    def _set_toggle(self, btn, running: bool, run_key: str, kill_key: str):
        btn.setText(self.tl(kill_key) if running else self.tl(run_key))
        btn.setIcon(icon("stop" if running else "play", "#FFFFFF", 16))
        btn.setIconSize(QSize(16, 16))
