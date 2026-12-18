"""Tactical combat widgets for the Stats page: live Kill Calculator (+ round counter) and Boss Notes.

Both consume the duel roster the Stats page already receives (`Controller.roster_changed`):
  * `KillCalculator` runs `src.combat_calc.kill_table` for the hooked clients' hand vs the chosen enemy;
  * `BossNotes` shows / edits the user's notes for the enemies of the duel (`src.boss_notes`)."""
from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
                             QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QTableWidget, QTableWidgetItem,
                             QVBoxLayout, QWidget)

from src import combat_calc as CC
from src.i18n import t
from src.ui import theme
from src.ui.widgets.common import button

BADGE_COLOR = {CC.LETHAL: theme.ERR, CC.LETHAL_CRIT: theme.WARN, CC.LETHAL_MAYBE: "#F59E0B"}


def badge_text(code: str) -> str:
    return str(t(f"calc.badge.{code}")) if code else ""


def damage_text(lo: int, hi: int) -> str:
    return f"{lo:,}" if lo == hi else f"{lo:,}–{hi:,}"


class KillCalculator(QWidget):
    def __init__(self):
        super().__init__()
        self._roster: dict = {}
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(8)
        top = QHBoxLayout(); top.setSpacing(10)                 # round + target HP, then the target picker (fluid)
        self.round_label = QLabel(str(t("calc.round_none"))); self.round_label.setObjectName("PageSub")
        self.target = QComboBox(); self.target.setMinimumWidth(120)
        self.target.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.target.setMinimumContentsLength(12)
        self.hp_label = QLabel(); self.hp_label.setObjectName("Muted")
        lab = QLabel(str(t("calc.target"))); lab.setObjectName("Muted")
        top.addWidget(self.round_label); top.addStretch(1); top.addWidget(self.hp_label)
        lay.addLayout(top)
        pick = QHBoxLayout(); pick.setSpacing(8)
        pick.addWidget(lab); pick.addWidget(self.target, 1)
        lay.addLayout(pick)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels([str(t(k)) for k in ("calc.col.caster", "calc.col.spell", "calc.col.pips",
                                                                     "calc.col.damage", "calc.col.crit", "calc.col.badge")])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setShowGrid(False)
        hh = self.table.horizontalHeader()
        for i in range(6):
            hh.setSectionResizeMode(i, QHeaderView.ResizeMode.Stretch if i == 1 else QHeaderView.ResizeMode.ResizeToContents)
        self.table.setMinimumHeight(150)
        lay.addWidget(self.table)
        self.note = QLabel(str(t("calc.empty"))); self.note.setObjectName("Muted"); self.note.setWordWrap(True)
        lay.addWidget(self.note)
        self.target.currentIndexChanged.connect(lambda _=0: self._render())

    def set_roster(self, roster: dict):
        self._roster = roster or {}
        rnd = int(self._roster.get("round") or 0)
        self.round_label.setText(str(t("calc.round", n=rnd)) if rnd else str(t("calc.round_none")))
        names = [m.get("name", "") for m in self._roster.get("enemies") or [] if not m.get("dead")]
        cur = self.target.currentText()
        if names != [self.target.itemText(i) for i in range(self.target.count())]:
            self.target.blockSignals(True)
            self.target.clear(); self.target.addItems(names)
            if cur in names:
                self.target.setCurrentIndex(names.index(cur))
            self.target.blockSignals(False)
        self._render()

    def table_data(self) -> dict:
        return CC.kill_table(self._roster, "enemies", max(0, self.target.currentIndex()))

    def _render(self):
        data = self.table_data()
        rows = data["rows"]
        tgt = data["target"]
        self.hp_label.setText(str(t("calc.hp", hp=f"{tgt['hp']:,}")) if tgt else "")
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            vals = (r["caster"], r["spell"], str(r["pips"]), damage_text(r["min_damage"], r["max_damage"]),
                    damage_text(r["crit_min"], r["crit_max"]), badge_text(r["lethal"]))
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c == 5 and r["lethal"]:
                    it.setForeground(QColor(BADGE_COLOR.get(r["lethal"], theme.ERR)))
                    f = it.font(); f.setBold(True); it.setFont(f)
                if not r["castable"]:
                    it.setForeground(QColor(theme.TEXT_FAINT))
                if c in (2, 3, 4):
                    it.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
                self.table.setItem(i, c, it)
        if not tgt:
            self.note.setText(str(t("calc.empty")))
        elif not rows:
            self.note.setText(str(t("calc.no_spells")))
        else:
            self.note.setText(str(t("calc.disclaimer")))


class BossNoteDialog(QDialog):
    def __init__(self, name: str, cheats: list[str], notes: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(str(t("boss.edit_title", name=name)))
        self.resize(520, 420)
        form = QFormLayout(self)
        self.name = QLineEdit(name)
        self.cheats = QPlainTextEdit("\n".join(cheats)); self.cheats.setPlaceholderText(str(t("boss.cheats_ph")))
        self.notes = QPlainTextEdit(notes); self.notes.setPlaceholderText(str(t("boss.notes_ph")))
        form.addRow(str(t("boss.name")), self.name)
        form.addRow(str(t("boss.cheats")), self.cheats)
        form.addRow(str(t("boss.notes")), self.notes)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept); bb.rejected.connect(self.reject)
        form.addRow(bb)

    def values(self) -> tuple[str, list[str], str]:
        return (self.name.text().strip(), [x for x in self.cheats.toPlainText().splitlines() if x.strip()],
                self.notes.toPlainText())


class BossNotes(QWidget):
    def __init__(self, store=None):
        super().__init__()
        from src.boss_notes import BossNotes as Store
        self.store = store if store is not None else Store()
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(8)
        self.enemy = QComboBox(); self.enemy.setEditable(True); self.enemy.setMinimumWidth(140)
        self.enemy.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.enemy.setMinimumContentsLength(14)
        self.enemy.lineEdit().setPlaceholderText(str(t("boss.pick_ph")))
        self.edit_btn = button(t("boss.edit"), "pencil")
        self.del_btn = button(t("boss.delete"), "trash")
        lay.addWidget(self.enemy)                                 # picker on its own row: buttons never squeezed
        top = QHBoxLayout(); top.setSpacing(8)
        top.addWidget(self.edit_btn); top.addWidget(self.del_btn); top.addStretch(1)
        lay.addLayout(top)
        self.view = QLabel(); self.view.setWordWrap(True); self.view.setTextFormat(Qt.TextFormat.RichText)
        self.view.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.view)
        self._duel: list[str] = []
        self.enemy.currentTextChanged.connect(lambda _t: self._render())
        self.edit_btn.clicked.connect(self.edit)
        self.del_btn.clicked.connect(self.delete)
        self._fill([])

    def _fill(self, duel_names: list[str]):
        cur = self.enemy.currentText()
        items = list(dict.fromkeys([*duel_names, *self.store.names()]))
        self.enemy.blockSignals(True)
        self.enemy.clear(); self.enemy.addItems(items)
        pick = cur if cur in items else next((n for n in duel_names if self.store.get(n)), duel_names[0] if duel_names else cur)
        self.enemy.setCurrentText(pick or "")
        self.enemy.blockSignals(False)
        self._render()

    def set_enemies(self, names: list[str]):
        names = [n for n in names if n]
        if names != self._duel:
            self._duel = names
            self._fill(names)

    def current(self):
        return self.store.get(self.enemy.currentText())

    def _render(self):
        import html
        name = self.enemy.currentText().strip()
        e = self.current()
        self.del_btn.setEnabled(bool(e and e.source == "user"))
        self.edit_btn.setEnabled(bool(name))
        if not name:
            self.view.setText(f"<span style='color:{theme.TEXT_MUTED}'>{html.escape(str(t('boss.none_selected')))}</span>")
        elif e is None:
            self.view.setText(f"<span style='color:{theme.TEXT_MUTED}'>{html.escape(str(t('boss.no_notes', name=name)))}</span>")
        else:
            cheats = "".join(f"<li>{html.escape(c)}</li>" for c in e.cheats)
            notes = html.escape(e.notes).replace("\n", "<br>")
            self.view.setText((f"<b>{html.escape(str(t('boss.cheats')))}</b><ul>{cheats}</ul>" if cheats else "")
                              + (f"<b>{html.escape(str(t('boss.notes')))}</b><br>{notes}" if notes else ""))

    def edit(self, *, dialog=None) -> bool:
        name = self.enemy.currentText().strip()
        if not name:
            return False
        e = self.current()
        dlg = dialog or BossNoteDialog(e.name if e else name, e.cheats if e else [], e.notes if e else "", self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return False
        new_name, cheats, notes = dlg.values()
        if not new_name:
            return False
        self.store.set(new_name, cheats, notes)
        self._fill(self._duel)
        self.enemy.setCurrentText(new_name)
        self._render()
        return True

    def delete(self) -> bool:
        ok = self.store.delete(self.enemy.currentText())
        self._fill(self._duel)
        return ok
