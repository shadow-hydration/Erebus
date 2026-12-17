"""Cherax update dialog: release notes + 'Download and update' with a progress bar."""
from __future__ import annotations

from PyQt6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QProgressBar, QVBoxLayout)

from src.ui.controller import Controller
from src.ui.widgets.common import button
from src.i18n import t


class UpdateDialog(QDialog):
    def __init__(self, ctl: Controller, release, parent=None):
        super().__init__(parent)
        self.ctl, self.release = ctl, release
        self.setWindowTitle(t("update.title", version=release.version))
        self.setMinimumSize(520, 420)
        lay = QVBoxLayout(self); lay.setContentsMargins(20, 18, 20, 16); lay.setSpacing(10)
        title = QLabel(f"Erebus v{release.version}"); title.setObjectName("PageTitle")
        sub = QLabel(t("update.installed", version=ctl.app_version())); sub.setObjectName("Muted")
        self.notes = QPlainTextEdit(); self.notes.setReadOnly(True)
        self.notes.setPlainText(release.notes.strip() or t("update.no_notes"))
        self.progress = QProgressBar(); self.progress.setRange(0, 100); self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6); self.progress.hide()
        self.status = QLabel(""); self.status.setObjectName("Muted"); self.status.setWordWrap(True)
        row = QHBoxLayout(); row.setSpacing(8)
        self.later_btn = button(t("update.later"))
        self.go_btn = button(t("update.download"), "download", primary=True)
        row.addStretch(1); row.addWidget(self.later_btn); row.addWidget(self.go_btn)
        for w in (title, sub, self.notes):
            lay.addWidget(w, 1 if w is self.notes else 0)
        lay.addWidget(self.progress); lay.addWidget(self.status); lay.addLayout(row)

        self.later_btn.clicked.connect(self.reject)
        self.go_btn.clicked.connect(self.start)
        ctl.update_progress.connect(self.on_progress)
        ctl.update_staged.connect(self.on_staged)
        ctl.update_status.connect(self.status.setText)

    def start(self):
        if not self.ctl.auto_swap_supported():
            self.status.setText(t("update.exe_only"))
            return
        self.go_btn.setEnabled(False)
        self.progress.setValue(0); self.progress.show()
        self.status.setText(t("update.downloading"))
        self.ctl.download_update()

    def on_progress(self, done: int, total: int):
        self.progress.setValue(int(done * 100 / total) if total else 0)

    def on_staged(self, payload: str, error: str):
        if error:
            self.status.setText(t("update.error", error=error))
            self.go_btn.setEnabled(True)
            return
        self.progress.setValue(100)
        self.status.setText(t("update.installing"))
        if self.ctl.install_update():
            self.accept()
        else:
            self.go_btn.setEnabled(True)
