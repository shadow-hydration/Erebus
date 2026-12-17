"""Stats page (native): duel circle + damage calculator + combat-stats popup.

Backend contract (unchanged): `exports()` feeds the event loop (duel_circle, swapped, last_stat_response,
update_damage_readout, pending_view_side, update_stat_popup_rows, last_calc_school); the calculator inputs
are registered in `widget_tags` (DamageInput / SchoolInput / CritStatus)."""
from __future__ import annotations

import re

from PyQt6.QtCore import QPoint, QSize, Qt, QTimer
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                             QScrollArea, QToolTip, QVBoxLayout, QWidget)

from src.ui import theme
from src.ui.controller import Controller
from src.ui.icons import icon
from src.ui.pages.base import Page
from src.ui.widgets.common import advanced_header, button, card, icon_button
from src.i18n import t

SCHOOLS = ('Caster', 'Target', 'Fire', 'Ice', 'Storm', 'Myth', 'Life', 'Death', 'Balance', 'Star', 'Sun', 'Moon', 'Shadow')
REFRESH_MS = 3000

# backend stat key -> src.ui.icons name
STAT_ICONS = {'est_dmg': 'locate', 'name': 'user', 'template_id': 'hash', 'template_name': 'scripts',
              'power_pips': 'bolt', 'pips': 'pips', 'shadow_pips': 'halfmoon', 'health': 'heart',
              'boosts': 'trend', 'resists': 'combat', 'damages': 'sword', 'pierces': 'locate',
              'crits': 'flame', 'blocks': 'combat', 'masteries': 'grad'}


def _clipboard(text: str):
    cb = QGuiApplication.clipboard()
    if cb is not None:
        cb.setText(text)


def readout_text(stats: list, school: str, base_text: str, crit: bool) -> str:
    """Sentence under the calculator; '' when the backend response has no usable est_dmg/name."""
    est = name = ''
    for e in stats or []:
        if e.get('key') == 'est_dmg':
            est = e.get('value', '')
        elif e.get('key') == 'name':
            name = e.get('value', '')
    parts = est.split(' vs ', 1)
    if not est or not name or len(parts) != 2:
        return ''
    caster = (name.split(' - ') or ['???'])[0].strip()
    base = re.sub(r'[^0-9]', '', str(base_text))
    phrase = f'a {base} damage' if base else 'an estimated'
    return (f'<b>{caster}</b> would deal <b><u>{parts[0].strip()}</u></b> {school or ""} damage against '
            f'{parts[1].strip()}, assuming {phrase}{" critical" if crit else ""} hit.')


class StatsPopup(QDialog):
    """Non-modal combat stats list: icon / label / value (click value to copy)."""

    def __init__(self, ctl: Controller, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.data: list = []
        self.setWindowTitle(ctl.translate('combat_stats'))
        self.resize(460, 380)
        lay = QVBoxLayout(self); lay.setContentsMargins(12, 12, 12, 12)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setFrameShape(QFrame.Shape.NoFrame)
        holder = QWidget(); holder.setObjectName("Bare")
        self.grid = QGridLayout(holder); self.grid.setContentsMargins(4, 4, 4, 4); self.grid.setSpacing(6)
        self.grid.setColumnStretch(2, 1)
        scroll.setWidget(holder)
        lay.addWidget(scroll, 1)
        row = QHBoxLayout(); row.addStretch(1)
        self.copy_btn = icon_button("copy", ctl.translate('copy_stats'), 16)
        self.copy_btn.clicked.connect(self.copy_all)
        self.close_btn = button(ctl.translate('close'), "close")
        self.close_btn.clicked.connect(self.close)
        row.addWidget(self.copy_btn); row.addWidget(self.close_btn); row.addStretch(1)
        lay.addLayout(row)

    def set_rows(self, stats: list):
        self.data = list(stats)
        while self.grid.count():
            it = self.grid.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for i, e in enumerate(self.data):
            ico = QLabel(); ico.setFixedSize(20, 20); ico.setAlignment(Qt.AlignmentFlag.AlignCenter)
            name = STAT_ICONS.get(e.get('key', ''))
            if name:
                ico.setPixmap(icon(name, theme.TEXT_MUTED, 16).pixmap(QSize(16, 16)))
            lab = QLabel(e.get('label', '')); lab.setObjectName("Muted"); lab.setFixedWidth(110)
            lab.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            val = QLabel(e.get('value', '')); val.setWordWrap(True)
            val.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            val.setCursor(Qt.CursorShape.PointingHandCursor)
            val.mousePressEvent = lambda _ev, v=e.get('value', ''), w=val: self.copy_value(v, w)
            self.grid.addWidget(ico, i, 0); self.grid.addWidget(lab, i, 1); self.grid.addWidget(val, i, 2)

    def copy_value(self, value: str, widget: QWidget):
        _clipboard(value)
        QToolTip.showText(widget.mapToGlobal(QPoint(0, 0)), self.ctl.translate('copied'), widget, msecShowTime=1000)

    def copy_all(self):
        _clipboard('\n'.join(f"{e.get('label', '')}: {e.get('value', '')}" for e in self.data))


class StatsPage(Page):
    def __init__(self, ctl: Controller, widget_tags: dict | None = None, refresh_ms: int = REFRESH_MS):
        super().__init__(t("page.stats.title"), t("page.stats.subtitle"))
        from src.gui.widgets import DuelCircleWidget          # custom painted widget, shared with legacy
        self.ctl = ctl
        self.widget_tags = widget_tags if widget_tags is not None else {}
        tl = ctl.translate
        self.root.insertLayout(2, advanced_header(ctl, "Stats"))

        self.swapped = [False]
        self.last_stat_response = [{}]
        self.pending_view_side = [None]
        self.last_calc_school = ['']
        self._popup: StatsPopup | None = None

        self.duel_circle = DuelCircleWidget(stroke_color=theme.TEXT_MUTED, text_color=theme.TEXT, bg_color=theme.CARD,
                                            button_color=theme.ACCENT, tl=tl)
        self.duel_circle.set_status_message(tl('not_in_combat'))
        self.duel_circle.set_enemy_count(0)
        self.duel_circle.set_ally_count(0)

        self.damage_input = QLineEdit(); self.damage_input.setPlaceholderText(tl('base_dmg'))
        self.school = QComboBox(); self.school.addItems(SCHOOLS); self.school.setCurrentText('Caster')
        self.crit = QCheckBox(tl('crit')); self.crit.setChecked(True)
        self.readout = QLabel(); self.readout.setWordWrap(True); self.readout.setTextFormat(Qt.TextFormat.RichText)
        self.readout.setAlignment(Qt.AlignmentFlag.AlignCenter); self.readout.setObjectName("Muted")
        self.widget_tags['DamageInput'] = self.damage_input
        self.widget_tags['SchoolInput'] = self.school
        self.widget_tags['CritStatus'] = self.crit

        body = QHBoxLayout(); body.setSpacing(16)
        cc, cl = card(t("ui.duel"))
        cl.addWidget(self.duel_circle, 0, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        cl.addStretch(1)
        body.addWidget(cc, 1)
        calc, kl = card(t("ui.damage_calculator"))
        calc.setFixedWidth(250)
        kl.addWidget(self.damage_input); kl.addWidget(self.school); kl.addWidget(self.crit); kl.addWidget(self.readout)
        kl.addStretch(1)
        body.addWidget(calc)
        self.root.addLayout(body, 1)

        self.duel_circle.casterSelected.connect(self._on_slot_changed)
        self.duel_circle.targetSelected.connect(self._on_slot_changed)
        self.duel_circle.viewEnemy.connect(lambda: self.view_side('enemy'))
        self.duel_circle.viewAlly.connect(lambda: self.view_side('ally'))
        self.duel_circle.swapClicked.connect(self._swap)
        self.crit.stateChanged.connect(lambda _s: self.update_damage_readout())
        self.damage_input.textChanged.connect(lambda _t: self.update_damage_readout())

        self.timer = QTimer(self)
        self.timer.setInterval(refresh_ms)
        self.timer.timeout.connect(self._auto_refresh)
        self.timer.start()

    # ---- request ----
    def send_request(self, view_side=None):
        self.pending_view_side[0] = view_side
        dc = self.duel_circle
        ally, enemy = (dc.selected_caster(), dc.selected_target()) if not self.swapped[0] \
            else (dc.selected_target(), dc.selected_caster())
        self.ctl.request_stats(ally, enemy, re.sub(r'[^0-9]', '', self.damage_input.text()),
                               self.school.currentText(), self.crit.isChecked(), self.swapped[0], view_side)

    def selection_valid(self) -> bool:
        dc = self.duel_circle
        if dc._ally_count <= 0 or dc._enemy_count <= 0:
            return False
        a, e = (dc._ally_count, dc._enemy_count) if not self.swapped[0] else (dc._enemy_count, dc._ally_count)
        return dc.selected_caster() <= a and dc.selected_target() <= e

    def view_side(self, side: str):
        if not self.selection_valid():
            return
        self.send_request(view_side=side)
        if self._popup is None or not self._popup.isVisible():
            self._popup = StatsPopup(self.ctl, self.window())
        self._popup.show(); self._popup.raise_()

    def _on_slot_changed(self, _idx):
        if self.selection_valid():
            self.send_request()

    def _swap(self):
        self.swapped[0] = not self.swapped[0]
        self.duel_circle.swap_sides()
        if self.selection_valid():
            self.send_request()

    def _auto_refresh(self):
        if self.isVisible():                      # always: the reply also refreshes counts / slot info
            self.send_request()

    # ---- backend -> UI ----
    def update_damage_readout(self):
        self.readout.setText(readout_text(self.last_stat_response[0], self.last_calc_school[0],
                                          self.damage_input.text(), self.crit.isChecked()))

    def update_stat_popup_rows(self, stats: list):
        if self._popup is not None:
            self._popup.set_rows(stats)

    def exports(self) -> dict:
        return {'duel_circle': self.duel_circle, 'swapped': self.swapped,
                'last_stat_response': self.last_stat_response, 'update_damage_readout': self.update_damage_readout,
                'pending_view_side': self.pending_view_side, 'update_stat_popup_rows': self.update_stat_popup_rows,
                'last_calc_school': self.last_calc_school}
