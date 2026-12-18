"""Engine Health dashboard widget: a traffic-light grid (OK / WARN / FAIL) for the native engine of the selected client
and the "copy full diagnostic report" button. Data comes from `Controller.request_engine_health` (backend:
`ShellServices.engine_health`, aggregation in `src.engine_health`)."""
from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from src import engine_health as EH
from src.i18n import t
from src.ui import theme
from src.ui.widgets.common import button

LEVEL_COLOR = {EH.OK: theme.OK, EH.WARN: theme.WARN, EH.FAIL: theme.ERR, EH.INFO: theme.TEXT_MUTED}


def detail_text(tile: dict) -> str:
    d = str(tile.get("detail", ""))
    return str(t(f"health.detail.{d}")) if d in ("pending", "no_client", "not_checked") else d


class _Tile(QFrame):
    def __init__(self, key: str):
        super().__init__()
        self.key = key
        self.setObjectName("HealthTile")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        lay = QVBoxLayout(self); lay.setContentsMargins(10, 8, 10, 8); lay.setSpacing(2)
        top = QHBoxLayout(); top.setSpacing(6)
        self.dot = QLabel("●")
        self.title = QLabel(str(t(f"health.tile.{key}"))); self.title.setObjectName("Strong")
        self.level = QLabel("—"); self.level.setObjectName("Mono")
        top.addWidget(self.dot); top.addWidget(self.title, 1); top.addWidget(self.level)
        lay.addLayout(top)
        self.detail = QLabel(""); self.detail.setObjectName("Muted"); self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.detail)
        self.set_tile({"level": EH.INFO, "detail": "pending"})

    def set_tile(self, tile: dict):
        lv = tile.get("level", EH.INFO)
        col = LEVEL_COLOR.get(lv, theme.TEXT_MUTED)
        self.dot.setStyleSheet(f"color:{col}; font-size:14px;")
        self.level.setText(lv if lv != EH.INFO else "—")
        self.level.setStyleSheet(f"color:{col};")
        self.detail.setText(detail_text(tile))
        self.setToolTip(str(tile.get("detail", "")))


WATCHDOG_MS = 30_000          # > ShellServices.HEALTH_BUDGET_S: the backend normally answers (even with a timeout) first


class EngineHealthPanel(QWidget):
    def __init__(self, ctl, watchdog_ms: int = WATCHDOG_MS):
        super().__init__()
        self.ctl = ctl
        self.report = ""
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(8)
        head = QHBoxLayout(); head.setSpacing(8)
        self.overall = QLabel(str(t("health.never"))); self.overall.setObjectName("Muted")
        self.overall.setWordWrap(True)
        self.check_btn = button(t("health.check"), "check", primary=True)
        self.copy_btn = button(t("ui.copy_diagnostic_report"), "copy")
        head.addWidget(self.check_btn); head.addWidget(self.copy_btn); head.addStretch(1)
        lay.addWidget(self.overall)
        lay.addLayout(head)
        grid = QGridLayout(); grid.setSpacing(8)
        self.tiles: dict[str, _Tile] = {}
        for i, key in enumerate(EH.TILES):
            tile = _Tile(key)
            self.tiles[key] = tile
            grid.addWidget(tile, i // 2, i % 2)
        lay.addLayout(grid)
        self._watchdog = QTimer(self); self._watchdog.setSingleShot(True); self._watchdog.setInterval(int(watchdog_ms))
        self._watchdog.timeout.connect(self._on_watchdog)
        self.check_btn.clicked.connect(self.run)
        self.copy_btn.clicked.connect(self.copy_report)
        ctl.engine_health_changed.connect(self.on_result)
        self.report = self._local_report(str(t("health.never")))         # copyable even before the first check

    @property
    def running(self) -> bool:
        return self._watchdog.isActive()

    def run(self):
        self.check_btn.setEnabled(False)
        self.overall.setText(str(t("health.running")))
        self.overall.setStyleSheet("")
        self._watchdog.start()
        try:
            self.ctl.request_engine_health()
        except Exception as e:                       # never leave the dashboard on "Checking..."
            self.on_result({"ok": False, "code": "error", "error": f"{type(e).__name__}: {e}"})

    def _on_watchdog(self):
        secs = self._watchdog.interval() / 1000
        self.on_result({"ok": False, "code": "timeout", "error": f"no reply from the backend within {secs:g} s"})

    def _local_report(self, status: str) -> str:
        tiles = [{"key": k, "level": w.level.text() if w.level.text() != "—" else EH.INFO,
                  "detail": w.toolTip() or "pending"} for k, w in self.tiles.items()]
        return EH.report_text(tiles, None, f"(UI: {status})")

    def on_result(self, d: dict):
        self._watchdog.stop()
        self.check_btn.setEnabled(True)
        for tile in d.get("tiles") or []:
            w = self.tiles.get(tile.get("key"))
            if w is not None:
                w.set_tile(tile)
        code = d.get("code")
        lv = d.get("overall", EH.FAIL if code in ("timeout", "error") else EH.INFO)
        if code == "no_client":
            self.overall.setText(str(t("health.no_client")))
        elif code in ("timeout", "error"):
            self.overall.setText(str(t(f"health.{code}", error=d.get("error", ""))))
        else:
            self.overall.setText(str(t("health.overall", level=lv)))
        self.overall.setStyleSheet(f"color:{LEVEL_COLOR.get(lv, theme.TEXT_MUTED)};")
        self.report = str(d.get("report") or "") or self._local_report(self.overall.text())
        self.copy_btn.setEnabled(True)

    def copy_report(self) -> str:
        if self.report:
            QApplication.clipboard().setText(self.report)
            self.overall.setText(str(t("health.copied")))
        return self.report
