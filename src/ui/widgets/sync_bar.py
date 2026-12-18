"""Multi-client sync bar (Workspace page): one-click actions over every hooked client, led by the selected client.
The work runs on the backend (`src.multi_sync.MultiSync`); this widget only sends `SyncAction` and shows `SyncStatus`."""
from __future__ import annotations

from PyQt6.QtWidgets import QCheckBox, QDoubleSpinBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from src.i18n import t
from src.ui.widgets.common import button


def potion_line(row: dict) -> str:
    if row.get("error"):
        return str(t("sync.potion_row_error", client=row.get("client", "?")))
    mark = " ✚" if row.get("drank") else (" !" if row.get("needs") else "")
    return str(t("sync.potion_row", client=row.get("client", "?"), hp=row.get("hp_pct", 0),
                 mana=row.get("mana_pct", 0), potions=f"{row.get('potions', 0):g}")) + mark


def status_text(d: dict) -> str:
    """Readable line for a SyncStatus payload."""
    action, state = str(d.get("action", "")), str(d.get("state", ""))
    if state in ("no_client", "leader_unavailable", "busy"):
        return str(t(f"sync.state.{state}"))
    if action == "follow":
        return str(t("sync.follow_on", leader=d.get("leader", "")) if state == "on" else t("sync.follow_off"))
    if action == "teleport":
        return str(t("sync.teleport_done", moved=d.get("moved", 0), total=d.get("total", 0)))
    if action == "interact":
        return str(t("sync.interact_done", total=d.get("total", 0)))
    if action == "potion":
        rows = d.get("rows") or []
        return " · ".join(potion_line(r) for r in rows) or str(t("sync.state.no_client"))
    if action == "join":
        if state == "running":
            return str(t("sync.join_running", client=d.get("client", ""), index=d.get("index", 0),
                         total=d.get("total", 0)))
        res = d.get("result") or []
        joined = sum(1 for _k, r in res if r in ("joined", "already"))
        return str(t("sync.join_done", joined=joined, total=len(res)))
    return ""


class SyncBar(QWidget):
    def __init__(self, ctl):
        super().__init__()
        self.ctl = ctl
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(8)
        row = QHBoxLayout(); row.setSpacing(8)
        self.follow_btn = button(t("sync.follow"), "user")
        self.follow_btn.setCheckable(True)
        self.follow_btn.setToolTip(str(t("sync.follow_tip")))
        self.teleport_btn = button(t("sync.teleport"), "teleport")
        self.teleport_btn.setToolTip(str(t("sync.teleport_tip")))
        self.interact_btn = button(t("sync.interact"), "bolt")
        self.potion_btn = button(t("sync.potion"), "check")
        self.potion_btn.setToolTip(str(t("sync.potion_tip")))
        self.drink = QCheckBox(str(t("sync.drink")))
        for w in (self.follow_btn, self.teleport_btn, self.interact_btn, self.potion_btn, self.drink):
            row.addWidget(w)
        row.addStretch(1)
        lay.addLayout(row)
        row2 = QHBoxLayout(); row2.setSpacing(8)
        self.join_btn = button(t("sync.join"), "combat")
        self.join_btn.setToolTip(str(t("sync.join_tip")))
        self.delay = QDoubleSpinBox(); self.delay.setRange(0.5, 6.0); self.delay.setSingleStep(0.1)
        self.delay.setDecimals(1); self.delay.setValue(1.2); self.delay.setSuffix(" s"); self.delay.setFixedWidth(84)
        self.stop_btn = button(t("sync.stop"), "stop")
        lab = QLabel(str(t("sync.delay"))); lab.setObjectName("Muted")
        row2.addWidget(self.join_btn); row2.addWidget(lab); row2.addWidget(self.delay); row2.addWidget(self.stop_btn)
        row2.addStretch(1)
        lay.addLayout(row2)
        self.status = QLabel(str(t("sync.idle"))); self.status.setObjectName("Muted"); self.status.setWordWrap(True)
        lay.addWidget(self.status)

        self.follow_btn.clicked.connect(lambda _=False: ctl.sync_action("follow"))
        self.teleport_btn.clicked.connect(lambda: ctl.sync_action("teleport"))
        self.interact_btn.clicked.connect(lambda: ctl.sync_action("interact"))
        self.potion_btn.clicked.connect(lambda: ctl.sync_action("potion", drink=self.drink.isChecked()))
        self.join_btn.clicked.connect(lambda: ctl.sync_action("join", delay=round(self.delay.value(), 1),
                                                             order=self.join_order()))
        self.stop_btn.clicked.connect(lambda: ctl.sync_action("stop"))
        ctl.sync_status.connect(self.on_status)

    def join_order(self) -> list[str]:
        """Clients in the order shown in the sidebar list (the leader is skipped by the backend)."""
        try:
            return [c.title for c in self.ctl.clients() if getattr(c, "title", "")]
        except Exception:
            return []

    def on_status(self, d: dict):
        if d.get("action") == "follow":
            self.follow_btn.blockSignals(True)
            self.follow_btn.setChecked(d.get("state") == "on")
            self.follow_btn.blockSignals(False)
        text = status_text(d)
        if text:
            self.status.setText(text)
