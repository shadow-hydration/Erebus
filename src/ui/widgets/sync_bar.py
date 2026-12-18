"""Multi-client sync bar (Workspace page): one-click actions over every hooked client, led by the selected client.
The work runs on the backend (`src.multi_sync.MultiSync`); this widget only sends `SyncAction` and shows `SyncStatus`.

The bar is a boxed, accent-edged frame mounted at the very top of the Workspace page. It always shows how many clients
are hooked: with fewer than 2 the actions are locked and the bar says why; the moment a 2nd client is hooked every
control unlocks (driven by `Controller.clients_changed`). Buttons wrap onto new rows instead of being cut."""
from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QSlider, QVBoxLayout,
                             QWidget)

from src.i18n import t
from src.ui.widgets.common import FlowLayout, button

MIN_CLIENTS = 2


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
    if action == "sigil_exit":
        if state == "done":
            return str(t("sync.sigil_exit_done", leader=d.get("leader", ""), moved=d.get("moved", 0),
                         total=d.get("total", 0)))
        return str(t("sync.sigil_exit_on" if state == "on" else "sync.sigil_exit_off"))
    if action == "formation":
        return str(t("sync.formation_set", formation=t(f"sync.formation.{d.get('formation', 'stack')}"),
                     n=int(float(d.get("spacing") or 0))))
    if action == "join":
        if state == "running":
            return str(t("sync.join_running", client=d.get("client", ""), index=d.get("index", 0),
                         total=d.get("total", 0)))
        res = d.get("result") or []
        joined = sum(1 for _k, r in res if r in ("joined", "already"))
        return str(t("sync.join_done", joined=joined, total=len(res)))
    return ""


def sigil_exit_on(ctl) -> bool:
    try:
        return bool(ctl.sigil_exit_sync())
    except Exception:
        return False


def hooked_count(clients) -> int:
    return sum(1 for c in clients or [] if getattr(c, "hook_state", "") == "ok")


class SyncBar(QFrame):
    def __init__(self, ctl):
        super().__init__()
        self.ctl = ctl
        self.setObjectName("SyncBar")
        self.hooked = 0
        lay = QVBoxLayout(self); lay.setContentsMargins(14, 10, 14, 12); lay.setSpacing(8)

        head = QHBoxLayout(); head.setSpacing(8)
        self.title = QLabel(str(t("sync.title")).upper()); self.title.setObjectName("Section")
        self.count = QLabel(); self.count.setObjectName("SyncCount")
        head.addWidget(self.title); head.addStretch(1); head.addWidget(self.count)
        lay.addLayout(head)

        self.follow_btn = button(t("sync.follow"), "user")
        self.follow_btn.setCheckable(True)
        self.follow_btn.setToolTip(str(t("sync.follow_tip")))
        self.teleport_btn = button(t("sync.teleport"), "teleport")
        self.teleport_btn.setToolTip(str(t("sync.teleport_tip")))
        self.interact_btn = button(t("sync.interact"), "bolt")
        self.potion_btn = button(t("sync.potion"), "check")
        self.potion_btn.setToolTip(str(t("sync.potion_tip")))
        self.drink = QCheckBox(str(t("sync.drink")))
        self.join_btn = button(t("sync.join"), "combat")
        self.join_btn.setToolTip(str(t("sync.join_tip")))
        self.delay = QDoubleSpinBox(); self.delay.setRange(0.5, 6.0); self.delay.setSingleStep(0.1)
        self.delay.setDecimals(1); self.delay.setValue(1.2); self.delay.setSuffix(" s"); self.delay.setMinimumWidth(84)
        self.stop_btn = button(t("sync.stop"), "stop")
        self.delay_label = QLabel(str(t("sync.delay"))); self.delay_label.setObjectName("Muted")
        # v1.1.3: a preference, not an action: always editable (it simply waits for a 2nd hooked client)
        self.sigil_exit = QCheckBox(str(t("sync.sigil_exit")))
        self.sigil_exit.setToolTip(str(t("sync.sigil_exit_tip")))

        actions = QWidget(); actions.setObjectName("Bare")
        flow = FlowLayout(actions, hspacing=8, vspacing=8)             # wraps on narrow windows: nothing is cut
        flow.setContentsMargins(0, 0, 0, 0)
        for w in (self.follow_btn, self.teleport_btn, self.interact_btn, self.potion_btn, self.drink):
            flow.addWidget(w)
        lay.addWidget(actions)
        join = QWidget(); join.setObjectName("Bare")
        flow2 = FlowLayout(join, hspacing=8, vspacing=8)
        flow2.setContentsMargins(0, 0, 0, 0)
        for w in (self.join_btn, self.delay_label, self.delay, self.stop_btn, self.sigil_exit):
            flow2.addWidget(w)
        lay.addWidget(join)
        # v1.2.0: choreographed formations for Follow / Sync teleport (src.formations)
        from src import formations as F
        form = QWidget(); form.setObjectName("Bare")
        flow3 = FlowLayout(form, hspacing=8, vspacing=8)
        flow3.setContentsMargins(0, 0, 0, 0)
        self.formation_label = QLabel(str(t("sync.formation"))); self.formation_label.setObjectName("Muted")
        self.formation = QComboBox(); self.formation.setMinimumWidth(150)
        for k in F.FORMATIONS:
            self.formation.addItem(str(t(f"sync.formation.{k}")), k)
        self.formation.setToolTip(str(t("sync.formation_tip")))
        self.spacing_label = QLabel(); self.spacing_label.setObjectName("Muted"); self.spacing_label.setMinimumWidth(96)
        self.spacing = QSlider(Qt.Orientation.Horizontal)
        self.spacing.setRange(int(F.MIN_SPACING), int(F.MAX_SPACING)); self.spacing.setSingleStep(10)
        self.spacing.setMinimumWidth(140); self.spacing.setToolTip(str(t("sync.spacing_tip")))
        for w in (self.formation_label, self.formation, self.spacing_label, self.spacing):
            flow3.addWidget(w)
        lay.addWidget(form)
        self._load_formation()
        self._spacing_timer = QTimer(self); self._spacing_timer.setSingleShot(True); self._spacing_timer.setInterval(300)
        self._spacing_timer.timeout.connect(lambda: ctl.set_formation(spacing=self.spacing.value()))
        self.formation.currentIndexChanged.connect(lambda _i: ctl.set_formation(kind=self.formation.currentData()))
        self.spacing.valueChanged.connect(self._spacing_moved)
        self.status = QLabel(str(t("sync.idle"))); self.status.setObjectName("Muted"); self.status.setWordWrap(True)
        lay.addWidget(self.status)
        self.locked = (self.follow_btn, self.teleport_btn, self.interact_btn, self.potion_btn, self.drink,
                       self.join_btn, self.delay, self.formation, self.spacing)

        self.follow_btn.clicked.connect(lambda _=False: ctl.sync_action("follow"))
        self.teleport_btn.clicked.connect(lambda: ctl.sync_action("teleport"))
        self.interact_btn.clicked.connect(lambda: ctl.sync_action("interact"))
        self.potion_btn.clicked.connect(lambda: ctl.sync_action("potion", drink=self.drink.isChecked()))
        self.join_btn.clicked.connect(lambda: ctl.sync_action("join", delay=round(self.delay.value(), 1),
                                                             order=self.join_order()))
        self.stop_btn.clicked.connect(lambda: ctl.sync_action("stop"))
        self.sigil_exit.setChecked(sigil_exit_on(ctl))
        self.sigil_exit.toggled.connect(lambda on: ctl.set_sigil_exit_sync(bool(on)))
        if hasattr(ctl, "settings_changed"):
            ctl.settings_changed.connect(self._on_settings)
        ctl.sync_status.connect(self.on_status)
        if hasattr(ctl, "clients_changed"):
            ctl.clients_changed.connect(self.set_clients)
        try:
            self.set_clients(ctl.clients())
        except Exception:
            self.set_client_count(0)

    def _on_settings(self, ch: dict):
        if "sync_sigil_exit" in ch and self.sigil_exit.isChecked() != bool(ch["sync_sigil_exit"]):
            self.sigil_exit.blockSignals(True)
            self.sigil_exit.setChecked(bool(ch["sync_sigil_exit"]))
            self.sigil_exit.blockSignals(False)
        if {"sync_formation", "sync_formation_spacing"} & set(ch):
            self._load_formation()

    def _load_formation(self):
        from src import formations as F
        kind = F.resolve(self.ctl.setting("sync_formation", F.DEFAULT_FORMATION))
        sp = int(F.clamp_spacing(self.ctl.setting("sync_formation_spacing", F.DEFAULT_SPACING)))
        for w in (self.formation, self.spacing):
            w.blockSignals(True)
        self.formation.setCurrentIndex(max(0, self.formation.findData(kind)))
        if not self._spacing_dragging():
            self.spacing.setValue(sp)
        for w in (self.formation, self.spacing):
            w.blockSignals(False)
        self.spacing_label.setText(str(t("sync.spacing", n=self.spacing.value())))

    def _spacing_dragging(self) -> bool:
        return self.spacing.isSliderDown()

    def _spacing_moved(self, v: int):
        self.spacing_label.setText(str(t("sync.spacing", n=int(v))))
        self._spacing_timer.start()                   # debounced: one SyncAction per drag

    def set_clients(self, clients):
        self.set_client_count(hooked_count(clients))

    def set_client_count(self, n: int):
        """Lock the actions below 2 hooked clients (with the reason on the bar), unlock them at once from 2 up."""
        was_ready = self.hooked >= MIN_CLIENTS
        self.hooked = max(0, int(n))
        ready = self.hooked >= MIN_CLIENTS
        for w in self.locked:
            w.setEnabled(ready)
        self.count.setText(str(t("sync.count", n=self.hooked)))
        self.count.setProperty("ready", "true" if ready else "false")
        self.count.style().unpolish(self.count); self.count.style().polish(self.count)
        if not ready:
            self.status.setText(str(t("sync.need_two", n=self.hooked)))
        elif not was_ready:
            self.status.setText(str(t("sync.ready", n=self.hooked)))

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
