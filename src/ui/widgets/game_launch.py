"""v1.3.0 Launcher page: start the game. Fast launch (no patcher / file check) and Normal launch (official patcher),
plus "Choose .exe" when the install folder is not detected. Errors are shown in plain words under the buttons."""
from __future__ import annotations

import os

from PyQt6.QtWidgets import QFileDialog, QLabel, QVBoxLayout, QWidget

from src.ui import theme
from src.ui.widgets.common import FlowLayout, button
from src.i18n import t


def result_text(res) -> tuple[str, bool]:
    """(message, is_error) for a fast_launch.LaunchResult."""
    if res.ok:
        return str(t("launch.started", exe=os.path.basename(res.command[0]) if res.command else "")), False
    key = {"not_found": "launch.err_not_found", "permission": "launch.err_permission",
           "bad_args": "launch.err_bad_args"}.get(res.code, "launch.err_other")
    return str(t(key, detail=res.message)), True


class GameLaunchBar(QWidget):
    def __init__(self, ctl, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.setObjectName("Bare")
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(6)
        row_w = QWidget(); row_w.setObjectName("Bare")
        row = FlowLayout(row_w, hspacing=8, vspacing=8); row.setContentsMargins(0, 0, 0, 0)
        self.fast_btn = button(t("launch.fast"), "bolt", primary=True)
        self.fast_btn.setToolTip(t("launch.fast_tip"))
        self.normal_btn = button(t("launch.normal"), "play")
        self.normal_btn.setToolTip(t("launch.normal_tip"))
        self.pick_btn = button(t("launch.pick_exe"), "folder")
        self.pick_btn.setToolTip(t("launch.pick_exe_tip"))
        for b in (self.fast_btn, self.normal_btn, self.pick_btn):
            row.addWidget(b)
        lay.addWidget(row_w)
        self.args_lbl = QLabel(); self.args_lbl.setObjectName("Hint"); self.args_lbl.setWordWrap(True)
        lay.addWidget(self.args_lbl)
        self.status = QLabel(""); self.status.setObjectName("Muted"); self.status.setWordWrap(True)
        self.status.setVisible(False)
        lay.addWidget(self.status)
        self.fast_btn.clicked.connect(lambda _=False: self.launch(True))
        self.normal_btn.clicked.connect(lambda _=False: self.launch(False))
        self.pick_btn.clicked.connect(lambda _=False: self.pick_exe())
        ctl.settings_changed.connect(lambda ch: self.refresh() if {"fast_launch_args", "fast_launch_exe"} & set(ch) else None)
        self.refresh()

    def refresh(self):
        args = str(self.ctl.setting("fast_launch_args", "") or "").strip()
        from src.fast_launch import DEFAULT_ARGS
        exe = str(self.ctl.setting("fast_launch_exe", "") or "").strip()
        text = t("launch.args_hint", args=args or DEFAULT_ARGS)
        if exe:
            text = f"{text}\n{t('launch.manual_exe', path=exe)}"
        self.args_lbl.setText(str(text))

    def show_status(self, text: str, error: bool):
        self.status.setText(text)
        self.status.setStyleSheet(f"color: {theme.ERR if error else theme.OK};")
        self.status.setVisible(bool(text))

    def launch(self, fast: bool):
        res = self.ctl.launch_game(fast)
        msg, err = result_text(res)
        self.show_status(msg, err)
        return res

    def pick_exe(self, path: str | None = None) -> bool:
        if path is None:
            start = str(self.ctl.game_root() or "C:/ProgramData/KingsIsle Entertainment")
            path, _ = QFileDialog.getOpenFileName(self.window(), t("launch.pick_exe"), start,
                                                  "WizardGraphicalClient.exe (WizardGraphicalClient.exe);;Exe (*.exe)")
        if not path:
            return False
        path = os.path.normpath(path)
        if os.path.basename(path).lower() != "wizardgraphicalclient.exe" or not os.path.isfile(path):
            self.show_status(str(t("launch.err_bad_exe", path=path)), True)
            return False
        self.ctl.save_local_setting("fast_launch_exe", path)
        self.show_status(str(t("launch.exe_saved", path=path)), False)
        self.refresh()
        return True
