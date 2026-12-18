"""Stats page: every duel participant split into Allies / Enemies (name, HP, school, pips, main stats, cards),
plus a detail box for the selected participant (hand for local clients, observed spells for everyone else)."""
from __future__ import annotations

from html import escape

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from src.duel_roster import group_counts
from src.i18n import t
from src.ui import theme


def cards_section(m: dict) -> list[tuple[str, str]]:
    """[(title, body)] for the cards part of one participant.
    Local client -> 'Hand (N)' (real cards, +0x110); everyone else -> 'Spells played / observed' (+ note when empty)."""
    out: list[tuple[str, str]] = []
    hist = m.get("history") or []
    if m.get("cards_kind") == "hand":
        cards = m.get("cards") or []
        out.append((str(t("roster.hand_n", n=len(cards))), group_counts(cards) or "—"))
        if hist:
            out.append((str(t("roster.history")), ", ".join(hist)))
    else:
        out.append((str(t("roster.history")), ", ".join(hist) if hist else str(t("roster.history_empty"))))
    return out


def member_lines(m: dict) -> list[str]:
    """Plain text lines of one participant (also used by the tests): header, pips, stats, cards / history."""
    hp = f"{m.get('hp', 0)}/{m.get('max_hp', 0)}" if m.get("max_hp") else "?"
    head = f"{m.get('name', '?')}" + (f" [{m['school']}]" if m.get("school") else "")
    if m.get("dead"):
        return [head + "  " + str(t("roster.dead"))]
    lines = [f"{head}  {t('roster.hp')} {hp}" + ("  " + str(t("roster.stunned")) if m.get("stunned") else "")]
    lines.append(f"{t('roster.pips')} {m.get('pips', 0)} · {t('roster.power')} {m.get('power', 0)} · {t('roster.shadow')} {m.get('shadow', 0)}")
    for key in ("damage", "resist", "pierce", "accuracy", "crit", "block"):
        if m.get(key):
            lines.append(f"{t('roster.' + key)}: {m[key]}")
    for title, body in cards_section(m):
        lines.append(f"{title}: {body}")
    return lines


def _add_lines(v: QVBoxLayout, m: dict):
    lines = member_lines(m)
    n_cards = 0 if m.get("dead") else len(cards_section(m))
    for i, line in enumerate(lines):
        lb = QLabel(escape(line)); lb.setWordWrap(True)
        lb.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        if i == 0:
            lb.setStyleSheet("font-weight:600;")
        elif i >= len(lines) - n_cards:
            lb.setStyleSheet(f"color:{theme.TEXT};")           # cards / spells: always readable
        else:
            lb.setObjectName("Muted")
        v.addWidget(lb)


class _MemberFrame(QFrame):
    clicked = pyqtSignal()

    def mousePressEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(ev)


class RosterPanel(QWidget):
    memberClicked = pyqtSignal(str, int)          # ('allies' | 'enemies', index in that column)

    def __init__(self):
        super().__init__()
        self.setObjectName("Bare")
        lay = QHBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(12)
        self.cols: dict[str, QVBoxLayout] = {}
        self.titles: dict[str, QLabel] = {}
        for side, key in (("allies", "roster.allies"), ("enemies", "roster.enemies")):
            col = QVBoxLayout(); col.setSpacing(6)
            title = QLabel(str(t(key))); title.setObjectName("Section")
            col.addWidget(title)
            holder = QVBoxLayout(); holder.setSpacing(6)
            col.addLayout(holder); col.addStretch(1)
            self.cols[side], self.titles[side] = holder, title
            lay.addLayout(col, 1)
        self._last: dict = {}
        self._sel: tuple[str, int] | None = None

    def member(self, side: str, idx: int) -> dict | None:
        lst = (self._last or {}).get(side) or []
        return lst[idx] if 0 <= idx < len(lst) else None

    def set_selected(self, side: str | None, idx: int = 0):
        sel = (side, idx) if side else None
        if sel != self._sel:
            self._sel = sel
            self._render()

    def set_roster(self, roster: dict):
        if roster == self._last:
            return
        self._last = dict(roster or {})
        self._render()

    def _render(self):
        roster = self._last
        for side, holder in self.cols.items():
            while holder.count():
                it = holder.takeAt(0)
                if it.widget():
                    it.widget().deleteLater()
            members = (roster or {}).get(side) or []
            self.titles[side].setText(f"{t('roster.' + side)} ({len(members)})")
            if not members:
                lbl = QLabel("—"); lbl.setObjectName("Muted"); holder.addWidget(lbl)
            for i, m in enumerate(members):
                fr = _MemberFrame(); fr.setObjectName("Group")
                fr.setCursor(Qt.CursorShape.PointingHandCursor)
                if self._sel == (side, i):
                    fr.setStyleSheet(f"QFrame#Group {{ border:1px solid {theme.ACCENT}; }}")
                v = QVBoxLayout(fr); v.setContentsMargins(8, 6, 8, 6); v.setSpacing(2)
                _add_lines(v, m)
                fr.clicked.connect(lambda s=side, k=i: self.memberClicked.emit(s, k))
                holder.addWidget(fr)

    def retranslate(self):
        last, self._last = self._last, {}
        self.set_roster(last)


class DetailPanel(QWidget):
    """Selected participant: full stats + hand (local client) or observed spells (everyone else)."""

    def __init__(self):
        super().__init__()
        self.setObjectName("Bare")
        self.v = QVBoxLayout(self); self.v.setContentsMargins(0, 0, 0, 0); self.v.setSpacing(3)
        self._key = object()
        self.set_member(None, "")

    def set_member(self, m: dict | None, side: str):
        key = (side, repr(m))
        if key == self._key:
            return
        self._key = key
        while self.v.count():
            it = self.v.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        if not m:
            lb = QLabel(str(t("roster.detail_none"))); lb.setObjectName("Muted"); lb.setWordWrap(True)
            self.v.addWidget(lb); self.v.addStretch(1)
            return
        side_lb = QLabel(str(t("roster." + side)).upper()); side_lb.setObjectName("Muted")
        self.v.addWidget(side_lb)
        _add_lines(self.v, m)
        self.v.addStretch(1)

    def retranslate(self):
        self._key = object()
