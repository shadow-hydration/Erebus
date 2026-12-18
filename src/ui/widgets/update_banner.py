"""Discreet update banner: shown when GitHub has a newer public (non-draft) Erebus release. It only informs and
opens the download page in the browser; nothing is downloaded or run without the user (Settings -> Updates)."""
from __future__ import annotations

from PyQt6.QtCore import QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout

from src import updater
from src.i18n import t
from src.ui.widgets.common import button, icon_button

DISMISS_KEY = "update_dismissed"


class UpdateBanner(QFrame):
    def __init__(self, ctl, open_url=None):
        super().__init__()
        self.ctl = ctl
        self.rel = None
        self._open = open_url or (lambda url: QDesktopServices.openUrl(QUrl(url)))
        self.setObjectName("UpdateBanner")
        lay = QVBoxLayout(self); lay.setContentsMargins(14, 8, 10, 8); lay.setSpacing(4)
        top = QHBoxLayout(); top.setSpacing(8)
        self.title = QLabel(); self.title.setObjectName("Strong")
        self.toggle_btn = button(t("update.changelog"), "info")
        self.toggle_btn.setCheckable(True)
        self.open_btn = button(t("update.open_page"), "download", primary=True)
        self.close_btn = icon_button("close", str(t("update.dismiss")))
        top.addWidget(self.title, 1); top.addWidget(self.toggle_btn); top.addWidget(self.open_btn)
        top.addWidget(self.close_btn)
        lay.addLayout(top)
        self.notes = QLabel(); self.notes.setObjectName("Muted"); self.notes.setWordWrap(True)
        self.notes.hide()
        lay.addWidget(self.notes)
        self.toggle_btn.toggled.connect(self.notes.setVisible)
        self.open_btn.clicked.connect(self.open_page)
        self.close_btn.clicked.connect(self.dismiss)
        ctl.update_checked.connect(self.on_checked)
        self.hide()

    def _dismissed(self) -> str:
        try:
            return str(self.ctl.setting(DISMISS_KEY, "") or "")
        except Exception:
            return ""

    def on_checked(self, rel, _error="", manual=False):
        """Slot: never raises (an exception in a Qt slot aborts the app)."""
        try:
            version = str(getattr(rel, "version", "") or "") if rel is not None else ""
            if not version:
                self.hide()
                return
            if not manual and version == self._dismissed():
                return
            self.rel = rel
            self.title.setText(str(t("update.available", version=version)))
            self.notes.setText(updater.changelog_excerpt(str(getattr(rel, "notes", "") or ""))
                               or str(t("update.no_notes")))
            self.open_btn.setEnabled(bool(self.url()))
            self.show()
        except Exception:
            self.hide()

    def url(self) -> str:
        try:
            repo = self.ctl.update_repo()
        except Exception:
            repo = ""
        return updater.download_page(self.rel, repo)

    def open_page(self):
        url = self.url()
        if url:
            self._open(url)

    def dismiss(self):
        if self.rel is not None:
            self.ctl.save_local_setting(DISMISS_KEY, str(getattr(self.rel, "version", "")))
        self.hide()
