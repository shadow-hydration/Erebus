"""Flythrough page (native): script editor + import / export / recent + run/kill toggle."""
from __future__ import annotations

import os

from PyQt6.QtCore import QSize
from PyQt6.QtWidgets import QFileDialog, QMenu, QTextEdit, QWidget

from src.ui.controller import Controller
from src.ui.icons import icon
from src.ui.pages.base import Page
from src.ui.widgets.common import FlowLayout, advanced_header, button
from src.i18n import t

CATEGORY = "flythrough"


class FlythroughPage(Page):
    def __init__(self, ctl: Controller, widget_tags: dict | None = None):
        super().__init__(t("page.flythrough.title"), t("page.flythrough.subtitle"))
        self.ctl = ctl
        tl = ctl.translate
        self.running = False
        self.root.insertLayout(2, advanced_header(ctl, "Flythroughs"))

        self.editor = QTextEdit(); self.editor.setAcceptRichText(False)
        if widget_tags is not None:
            widget_tags['flythrough_creator'] = self.editor
        self.root.addWidget(self.editor, 1)

        self.row_box = QWidget(); self.row_box.setObjectName("Bare")      # wraps: one row forced 1072 px (v1.1.0)
        row = FlowLayout(self.row_box, hspacing=8, vspacing=8); row.setContentsMargins(0, 0, 0, 0)
        self.recent_btn = button(tl('recent_imports'), "recent")
        self.import_btn = button(tl('import_flythrough'), "import")
        self.export_btn = button(tl('export_flythrough'), "export")
        self.toggle_btn = button(tl('execute_flythrough'), "play", primary=True)
        for b in (self.recent_btn, self.import_btn, self.export_btn, self.toggle_btn):
            row.addWidget(b)
        self.root.addWidget(self.row_box)

        self.recent_btn.clicked.connect(self.show_recent)
        self.import_btn.clicked.connect(self.import_file)
        self.export_btn.clicked.connect(self.export_file)
        self.toggle_btn.clicked.connect(self.toggle)
        ctl.bind(self.recent_btn, tl('recent_imports'), self.show_recent)
        ctl.bind(self.import_btn, tl('import_flythrough'), self.import_file)
        ctl.bind(self.export_btn, tl('export_flythrough'), self.export_file)
        ctl.bind(self.toggle_btn, tl('execute_flythrough'), self.toggle, "toggle_flythrough")

    # ---- actions ----
    def toggle(self):
        if self.running:
            self.ctl.kill_flythrough()
        else:
            self.ctl.execute_flythrough(self.editor.toPlainText())

    def set_running(self, running: bool):
        """Called by the backend (FlythroughStatus): flips the button between run and kill."""
        self.running = bool(running)
        tl = self.ctl.translate
        self.toggle_btn.setText(tl('kill_flythrough') if running else tl('execute_flythrough'))
        self.toggle_btn.setIcon(icon("stop" if running else "play", "#FFFFFF", 16))
        self.toggle_btn.setIconSize(QSize(16, 16))

    def load_file(self, path: str) -> bool:
        try:
            with open(path, encoding='utf-8') as f:
                self.editor.setPlainText(f.read())
        except Exception:
            return False
        self.ctl.add_recent(CATEGORY, path)
        return True

    def import_file(self):
        path, _ = QFileDialog.getOpenFileName(self.window(), self.ctl.translate('import_flythrough'), "", "Text Files (*.txt)")
        if path:
            self.load_file(path)

    def save_file(self, path: str) -> bool:
        try:
            with open(path, 'w', encoding='utf-8') as f:
                f.write(self.editor.toPlainText())
        except Exception:
            return False
        return True

    def export_file(self):
        path, _ = QFileDialog.getSaveFileName(self.window(), self.ctl.translate('export_flythrough'),
                                              "flythrough.txt", "Text Files (*.txt)")
        if path:
            self.save_file(path)

    def show_recent(self):
        menu = QMenu(self)
        recent = self.ctl.recent(CATEGORY)
        if not recent:
            menu.addAction(self.ctl.translate('no_recent_imports')).setEnabled(False)
        for path in recent:
            act = menu.addAction(os.path.basename(path))
            act.setToolTip(path)
            act.triggered.connect(lambda _=False, p=path: self.load_file(p))
        menu.exec(self.recent_btn.mapToGlobal(self.recent_btn.rect().bottomLeft()))

    def exports(self) -> dict:
        return {'set_running': self.set_running}
