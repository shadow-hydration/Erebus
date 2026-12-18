"""Compact storyline-progress badge shown at the top centre of the window (counts come from `src.quest_progress`)."""
from __future__ import annotations

from PyQt6.QtCore import QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QFontMetrics
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy

from src import i18n, quest_progress as qp
from src.i18n import t

POLL_MS = 5000          # backend answers from cache unless the zone or tracked quest changed


class QuestProgressBadge(QFrame):
    text_changed = pyqtSignal(str)        # text currently shown (the HUD repeats it while the window is hidden)

    def __init__(self, ctl, data: qp.ProgressData | None = None, poll_ms: int = POLL_MS):
        super().__init__()
        self.setObjectName("QuestBadge")
        self.ctl = ctl
        self.data = data if data is not None else qp.ProgressData.load()
        self.result: dict = {"status": qp.NO_CLIENT}
        self._raw: dict = {}
        self._full = ""
        lay = QHBoxLayout(self); lay.setContentsMargins(10, 2, 10, 2)
        self.label = QLabel(); self.label.setObjectName("Muted"); self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        lay.addWidget(self.label)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(80)
        ctl.quest_progress_changed.connect(self.on_raw)
        ctl.client_status_changed.connect(self.poll)
        i18n.on_change(self._render)
        self._timer = QTimer(self); self._timer.timeout.connect(self.poll); self._timer.start(poll_ms)
        self._render()

    def poll(self):
        if self.isVisible() and self.ctl.current_zone():
            self.ctl.request_quest_progress()
        elif not self.ctl.current_zone() and self.result.get("status") != qp.NO_CLIENT:
            self.on_raw({"ok": False, "code": "no_client"})

    def on_raw(self, raw: dict):
        if raw == self._raw:
            return                                   # unchanged: no recompute / repaint
        self._raw = dict(raw)
        if not raw.get("ok"):
            self.result = {"status": qp.NO_CLIENT}
        else:
            self.result = qp.compute(self.data, raw.get("zone", ""), raw.get("tracked"), raw.get("active"),
                                     i18n.get_language(), True)
        self._render()

    def _render(self, *_):
        r = self.result
        dash = "—"
        if r.get("status") == qp.MATCHED:
            n = lambda k: dash if r.get(k) is None else str(r[k])
            self._full = str(t("qp.badge", zq=n("zone_quests_left"), wq=n("world_quests_left"), wz=n("world_zones_left")))
            self._compact = f"{n('zone_quests_left')} · {n('world_quests_left')} · {n('world_zones_left')}"
            tip = str(t("qp.tip", world=r.get("world") or dash, zone=r.get("zone") or dash, quest=r.get("quest") or dash))
        else:
            kw = dict(world=r.get("world") or dash, zone=r.get("zone") or dash)
            self._full = self._compact = self._where(r)
            st = r.get("status")
            tip = str(t("qp.tip_side", **kw) if st == qp.SIDE else t("qp.tip_nodata", **kw) if st == qp.NO_DATA
                      else t("qp.tip_none"))
        self.setToolTip(tip)
        self._fit()

    @staticmethod
    def _where(r: dict) -> str:
        """`World · Zone` when no quest counts exist yet (side quest / no data); nothing when no client is hooked."""
        world, zone = r.get("world") or "", (r.get("zone") or "").rsplit("/", 1)[-1]
        return " · ".join(p for p in (world, zone) if p)

    def _fit(self):
        fm = QFontMetrics(self.label.font())
        w = self.label.width()
        text = self._full if fm.horizontalAdvance(self._full) <= w or w <= 1 else self._compact
        self.label.setText(text)
        self.text_changed.emit(self._full)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def showEvent(self, e):
        super().showEvent(e)
        self.poll()
