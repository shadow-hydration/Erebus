"""Workspace tab: profiles, saved waypoints, 1-click window tiling."""
from __future__ import annotations

from PyQt6.QtWidgets import (
    QAbstractItemView, QComboBox, QDoubleSpinBox, QFileDialog, QGroupBox, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from src import design
from src.gui.commands import GUICommand, GUICommandType

PROFILE_NAMES = ("Questing", "Farming", "Pet")


def build_workspace_tab(ctx):
    send = ctx.send_queue
    settings = ctx.settings
    waypoints: list[dict] = []

    root = QWidget()
    lay = QVBoxLayout(root)
    lay.setContentsMargins(4, 4, 4, 4)
    lay.setSpacing(6)

    # ---- profiles ----
    pg = QGroupBox("Profile")
    pl = QVBoxLayout(pg)
    pl.setSpacing(3)
    top = QHBoxLayout()
    prof_combo = QComboBox()
    prof_combo.addItems(PROFILE_NAMES)
    apply_btn = QPushButton("Apply")
    top.addWidget(prof_combo, 1)
    top.addWidget(apply_btn)
    pl.addLayout(top)

    def path_row(label):
        r = QHBoxLayout()
        lab = QLabel(label)
        lab.setFixedWidth(64)
        e = QLineEdit()
        b = QPushButton("...")
        b.setFixedWidth(26)
        r.addWidget(lab)
        r.addWidget(e, 1)
        r.addWidget(b)
        pl.addLayout(r)

        def pick():
            p, _ = QFileDialog.getOpenFileName(ctx.window, label, "", "Text (*.txt);;All (*)")
            if p:
                e.setText(p)
                save_profile()
        b.clicked.connect(pick)
        e.editingFinished.connect(lambda: save_profile())
        return e
    bot_edit = path_row("Bot")
    combat_edit = path_row("Combat")
    sr = QHBoxLayout()
    sl = QLabel("Speed")
    sl.setFixedWidth(64)
    speed = QDoubleSpinBox()
    speed.setRange(1.0, 50.0)
    speed.setDecimals(1)
    speed.setSingleStep(0.5)
    speed.setStyleSheet(f"font-family: {design.MONO_FONT};")
    sr.addWidget(sl)
    sr.addWidget(speed)
    sr.addStretch()
    pl.addLayout(sr)
    lay.addWidget(pg)

    def all_profiles() -> dict:
        return dict(settings.get_setting("profiles") or {}) if settings else {}

    def load_profile():
        p = all_profiles().get(prof_combo.currentText(), {})
        bot_edit.setText(p.get("bot", ""))
        combat_edit.setText(p.get("combat", ""))
        speed.setValue(float(p.get("speed", 1.0 if prof_combo.currentText() == "Pet" else 5.0)))

    def save_profile():
        if not settings:
            return
        profs = all_profiles()
        profs[prof_combo.currentText()] = {"bot": bot_edit.text().strip(), "combat": combat_edit.text().strip(),
                                           "speed": speed.value()}
        settings.set_setting("profiles", profs)

    def apply_profile(name: str | None = None):
        if name:
            prof_combo.setCurrentText(name)
        save_profile()
        send.put(GUICommand(GUICommandType.ApplyProfile, prof_combo.currentText()))

    prof_combo.currentTextChanged.connect(lambda _: load_profile())
    speed.editingFinished.connect(save_profile)
    apply_btn.clicked.connect(lambda: apply_profile())
    if settings:
        prof_combo.setCurrentText(settings.get_setting("active_profile") or PROFILE_NAMES[0])
    load_profile()

    # ---- waypoints ----
    wg = QGroupBox("Waypoints")
    wl = QVBoxLayout(wg)
    wl.setSpacing(3)
    table = QTableWidget(0, 3)
    table.setHorizontalHeaderLabels(["Name", "Zone", "XYZ"])
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(20)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setShowGrid(False)
    table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
    table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
    table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
    table.setMinimumHeight(90)
    wl.addWidget(table)
    wr = QHBoxLayout()
    name_edit = QLineEdit()
    name_edit.setPlaceholderText("name")
    save_btn = QPushButton("Save here")
    tp_btn = QPushButton("Teleport")
    del_btn = QPushButton("Delete")
    for w in (name_edit, save_btn, tp_btn, del_btn):
        wr.addWidget(w, 1 if w is name_edit else 0)
    wl.addLayout(wr)
    lay.addWidget(wg, 1)

    def set_waypoints(items: list[dict]):
        waypoints[:] = items
        table.setRowCount(len(items))
        for r, w in enumerate(items):
            for c, v in enumerate((w["name"], w["zone"], f"{w['x']:.1f}, {w['y']:.1f}, {w['z']:.1f}")):
                table.setItem(r, c, QTableWidgetItem(v))
        table.setStyleSheet(f"QTableWidget {{ font-family: {design.MONO_FONT}; }}")

    def cur_name() -> str | None:
        r = table.currentRow()
        return waypoints[r]["name"] if 0 <= r < len(waypoints) else None

    def do_save():
        n = name_edit.text().strip()
        if n:
            send.put(GUICommand(GUICommandType.SaveWaypoint, n))
            name_edit.clear()
    save_btn.clicked.connect(do_save)
    name_edit.returnPressed.connect(do_save)
    tp_btn.clicked.connect(lambda: cur_name() and send.put(GUICommand(GUICommandType.TeleportWaypoint, cur_name())))
    table.cellDoubleClicked.connect(lambda *_: cur_name() and send.put(GUICommand(GUICommandType.TeleportWaypoint, cur_name())))
    del_btn.clicked.connect(lambda: cur_name() and send.put(GUICommand(GUICommandType.DeleteWaypoint, cur_name())))

    # ---- tiling ----
    tg = QGroupBox("Tiling")
    tl_ = QHBoxLayout(tg)
    mon = QComboBox()
    mon.addItems(["Monitor 1", "Monitor 2", "Monitor 3"])
    for label, preset in (("1x Focus", "focus"), ("2x Split", "split"), ("4x Grid", "grid")):
        b = QPushButton(label)
        b.clicked.connect(lambda _=False, p=preset: send.put(GUICommand(GUICommandType.TileClients, (p, mon.currentIndex()))))
        tl_.addWidget(b)
    tl_.addWidget(mon)
    lay.addWidget(tg)

    ctx.exports['workspace'] = {'set_waypoints': set_waypoints, 'apply_profile': apply_profile,
                                'waypoints': waypoints}
    return root
