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


def _rng(lo: int, hi: int) -> str:
    return f"{lo:,}" if lo == hi else f"{lo:,}–{hi:,}"


def calc_readout_text(est: dict, crit: bool) -> str:
    """Sentence under the Damage Calculator from `combat_calc.calculator_estimate` (the Kill Calculator's model)."""
    import html
    main = _rng(est["crit_min"], est["crit_max"]) if crit else _rng(est["min_damage"], est["max_damage"])
    other = _rng(est["min_damage"], est["max_damage"]) if crit else _rng(est["crit_min"], est["crit_max"])
    kw = dict(caster=html.escape(est.get("caster") or "?"), target=html.escape(est.get("target") or "?"),
              dmg=main, other=other, school=html.escape(est.get("school") or ""),
              spell=html.escape(est.get("spell") or ""), pips=est.get("pips", 0), base=f"{int(est.get('base') or 0):,}")
    key = "calc.readout_hand" if est.get("source") == "hand" else "calc.readout_base"
    return str(t(key, **kw)) + " " + str(t("calc.readout_no_crit" if crit else "calc.readout_crit", other=other))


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
        self._wrap_in_scroll()
        self.root.insertLayout(2, advanced_header(ctl, "Stats"))

        self.swapped = [False]
        self.last_stat_response = [{}]
        self.pending_view_side = [None]
        self.last_calc_school = ['']
        self._popup: StatsPopup | None = None
        self._sel_role = 'caster'                 # last picked slot: 'caster' (ally slot) | 'target' (enemy slot)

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

        from src.ui.widgets.common import ResponsiveColumns
        from src.ui.widgets.roster_panel import DetailPanel, RosterPanel
        cc, cl = card(t("ui.duel"))
        cc.setMinimumWidth(250)
        cl.addWidget(self.duel_circle, 0, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        cl.addStretch(1)
        dc_, dl = card(t("roster.detail_title"))
        self.detail = DetailPanel()
        dl.addWidget(self.detail, 1)
        calc, kl = card(t("ui.damage_calculator"))
        kl.addWidget(self.damage_input); kl.addWidget(self.school); kl.addWidget(self.crit); kl.addWidget(self.readout)
        kl.addStretch(1)
        self.calc_card = calc
        # duel circle | detail | damage calculator: 3 columns when they fit, re-packed (never clipped) when narrow
        self.body_cols = ResponsiveColumns([cc, dc_, calc], min_col=250, spacing=16)
        self.root.addWidget(self.body_cols)

        # v1.1.3: Stats 3D of the selected participant (or Caster vs Target); text panels / calculators stay as they are
        from src.ui.widgets.stats3d_view import Stats3DPanel
        s3c, s3l = card(t("stats3d.title"))
        self.stats3d = Stats3DPanel()
        self.stats3d.setMinimumHeight(330)
        s3l.addWidget(self.stats3d, 1)
        self.stats3d_card = s3c
        self.root.addWidget(s3c)

        from src.ui.widgets.tactical import BossNotes, KillCalculator
        kc, kcl = card(t("calc.title"))
        self.kill_calc = KillCalculator()
        kcl.addWidget(self.kill_calc)
        bc, bcl = card(t("boss.title"))
        self.boss_notes = BossNotes()
        bcl.addWidget(self.boss_notes); bcl.addStretch(1)
        self.kill_card = kc
        self.tac_cols = ResponsiveColumns([kc, bc], min_col=330, spacing=16)
        self.root.addWidget(self.tac_cols)

        rc, rl = card(t("roster.title"))
        self.roster = RosterPanel()
        rl.addWidget(self.roster)
        self.root.addWidget(rc)
        # v1.2.0: Post-Duel Report of the last duel (DPS meter), with Export PNG / Copy image / Copy text
        from src.ui.widgets.duel_report_card import DuelReportPanel
        drc, drl = card(t("report.card_title"))
        self.duel_report = DuelReportPanel(ctl)
        drl.addWidget(self.duel_report)
        self.duel_report_card = drc
        self.root.addWidget(drc)
        self.root.addStretch(1)
        self.roster.memberClicked.connect(self._on_roster_click)
        if hasattr(ctl, "roster_changed"):
            ctl.roster_changed.connect(self._on_roster)
        from src import i18n as _i18n
        _i18n.on_change(lambda *_: (self.roster.retranslate(), self.detail.retranslate(), self.stats3d.retranslate(),
                                    self._refresh_detail()))

        self.duel_circle.casterSelected.connect(lambda i: self._on_slot_changed('caster', i))
        self.duel_circle.targetSelected.connect(lambda i: self._on_slot_changed('target', i))
        self.duel_circle.viewEnemy.connect(lambda: self.view_side('enemy'))
        self.duel_circle.viewAlly.connect(lambda: self.view_side('ally'))
        self.duel_circle.swapClicked.connect(self._swap)
        self.crit.stateChanged.connect(lambda _s: self.update_damage_readout())
        self.damage_input.textChanged.connect(lambda _t: self.update_damage_readout())
        self.school.currentTextChanged.connect(lambda _t: self.update_damage_readout())
        self._roster_data: dict = {}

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

    def _wrap_in_scroll(self):
        """Whole page body inside a vertical QScrollArea (no horizontal scroll); title/subtitle scroll with it."""
        outer = self.root
        items = [outer.takeAt(0) for _ in range(outer.count())]
        inner = QWidget(); inner.setObjectName("Bare")
        lay = QVBoxLayout(inner); lay.setContentsMargins(28, 22, 28, 22); lay.setSpacing(12)
        for it in items:
            w = it.widget()
            lay.addWidget(w) if w is not None else lay.addItem(it)
        outer.setContentsMargins(0, 0, 0, 0); outer.setSpacing(0)
        self.scroll = QScrollArea(); self.scroll.setWidgetResizable(True); self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setWidget(inner)
        outer.addWidget(self.scroll)
        self.root = lay

    # ---- selected participant ----
    def _role_side(self, role: str) -> str:
        """Roster column of a circle role: caster = allies (enemies once swapped), target = the opposite."""
        return 'allies' if (role == 'caster') != self.swapped[0] else 'enemies'

    def _refresh_detail(self):
        dc = self.duel_circle
        idx = (dc.selected_caster() if self._sel_role == 'caster' else dc.selected_target()) - 1
        side = self._role_side(self._sel_role)
        self.roster.set_selected(side, idx)
        self.detail.set_member(self.roster.member(side, idx), side)
        self._refresh_stats3d()

    def _refresh_stats3d(self):
        """Stats 3D: the selected participant first, the opposite circle slot as the comparison (Caster vs Target)."""
        try:
            dc = self.duel_circle
            other = 'target' if self._sel_role == 'caster' else 'caster'
            sel = (dc.selected_caster() if self._sel_role == 'caster' else dc.selected_target()) - 1
            opp = (dc.selected_caster() if other == 'caster' else dc.selected_target()) - 1
            self.stats3d.set_selection(getattr(self, "_roster_data", None) or {},
                                       (self._role_side(self._sel_role), sel), (self._role_side(other), opp))
        except Exception as e:                    # slot: a malformed roster must never take the page down
            from loguru import logger
            logger.debug(f"stats3d: skipped: {type(e).__name__}: {e}")

    def _on_roster(self, roster: dict):
        self._roster_data = roster or {}
        self.roster.set_roster(roster)
        self._refresh_detail()
        try:                                     # slot: a malformed roster must never take the app down
            self.kill_calc.set_roster(roster)
            self.boss_notes.set_enemies([m.get("name", "") for m in (roster or {}).get("enemies") or []])
            self.update_damage_readout()
        except Exception as e:
            from loguru import logger
            logger.debug(f"stats: tactical panels skipped a roster: {type(e).__name__}: {e}")

    def calc_estimate(self) -> dict | None:
        """Damage Calculator estimate for the circle's caster / target on the Kill Calculator model (None: no data)."""
        from src import combat_calc as CC
        roster = getattr(self, "_roster_data", None) or {}
        if not roster:
            return None
        dc = self.duel_circle
        c_side, t_side = self._role_side('caster'), self._role_side('target')
        base = re.sub(r'[^0-9]', '', self.damage_input.text())
        pick = self.school.currentText()
        school = ''
        if pick == 'Target':
            targets = roster.get(t_side) or []
            ti = dc.selected_target() - 1
            school = str(targets[ti].get("school") or "") if 0 <= ti < len(targets) else ''
        elif pick != 'Caster':
            school = pick
        try:
            return CC.calculator_estimate(roster, c_side, dc.selected_caster() - 1, t_side, dc.selected_target() - 1,
                                          base=float(base) if base else None, school=school)
        except Exception:
            return None

    def _on_roster_click(self, side: str, idx: int):
        m = self.roster.member(side, idx)
        if not m or m.get('dead'):
            return
        role = 'caster' if (side == 'allies') != self.swapped[0] else 'target'
        if role == 'caster':
            self.duel_circle._selected_caster = idx + 1
        else:
            self.duel_circle._selected_target = idx + 1
        self.duel_circle.update()
        self._on_slot_changed(role, idx + 1)

    def _on_slot_changed(self, role, _idx):
        self._sel_role = role
        self._refresh_detail()
        self.update_damage_readout()
        if self.selection_valid():
            self.send_request()

    def _swap(self):
        self.swapped[0] = not self.swapped[0]
        self.duel_circle.swap_sides()
        self._sel_role = 'target' if self._sel_role == 'caster' else 'caster'   # same participant stays selected
        self._refresh_detail()
        self.update_damage_readout()
        if self.selection_valid():
            self.send_request()

    def _auto_refresh(self):
        if self.isVisible():                      # always: the reply also refreshes counts / slot info
            self.send_request()

    # ---- backend -> UI ----
    def update_damage_readout(self):
        est = self.calc_estimate()
        if est is not None:                       # same numbers as the Kill Calculator row
            self.readout.setText(calc_readout_text(est, self.crit.isChecked()))
            return
        self.readout.setText(readout_text(self.last_stat_response[0], self.last_calc_school[0],
                                          self.damage_input.text(), self.crit.isChecked()))

    def update_stat_popup_rows(self, stats: list):
        if self._popup is not None:
            self._popup.set_rows(stats)

    def layout_keys(self) -> dict:
        return {"stats3d": self.stats3d_card, "kill_calculator": self.kill_card, "duel_report": self.duel_report_card}

    def exports(self) -> dict:
        return {'duel_circle': self.duel_circle, 'swapped': self.swapped,
                'last_stat_response': self.last_stat_response, 'update_damage_readout': self.update_damage_readout,
                'pending_view_side': self.pending_view_side, 'update_stat_popup_rows': self.update_stat_popup_rows,
                'last_calc_school': self.last_calc_school}
