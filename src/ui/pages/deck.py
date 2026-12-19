"""Deck Viewer page (v1.1.2): the selected client's equipped deck + Treasure Card book, read only.

The backend answers `request_deck` with one DeckSnapshot (src.backend_services.deck_snapshot); this page only groups,
filters and draws it (src.deck_view). Reads happen on Refresh, when the page is opened and when the hooked clients
change while it is visible - never on a timer, never on the GUI thread. `not_ready` (hooks still coming up) is
retried quietly once a few seconds later, without any error text."""
from __future__ import annotations

import time

from PyQt6.QtCore import QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QSizePolicy,
                             QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from src import deck_view as DV
from src.i18n import t
from src.ui import theme
from src.ui.pages.base import Page
from src.ui.widgets.common import FlowLayout, button, card

REPLY_TIMEOUT_S = 25.0
AUTO_MIN_GAP_S = 5.0            # page re-opened quickly: keep the snapshot already shown
NOT_READY_RETRY_MS = 3000
# v1.2.4 column layout: the Card column stretches and never drops under CARD_MIN_W (the Treasure Cards table cut the
# names to 2 letters, 'As...'); Qty / Pips are fixed and compact, School fits its text, Type is hidden in the narrower
# Treasure Cards table (it stays in the card tooltip).
CARD_MIN_W = 150
COMPACT_W = {1: 46, 2: 40}      # Qty (×n), Pips
SCHOOL_MIN_W = 64
HEADER_MIN_SECTION = 36


def column_modes(kind: str) -> dict[int, str]:
    """Header mode per column: 'stretch' | 'fixed' | 'contents' | 'hidden' (`kind`: main | tc)."""
    return {0: "stretch", 1: "fixed", 2: "fixed", 3: "contents", 4: "hidden" if kind == "tc" else "contents"}


def table_min_width(kind: str) -> int:
    """Smallest table width that still gives the Card column CARD_MIN_W px (frame + scrollbar included)."""
    w = CARD_MIN_W + sum(COMPACT_W.values()) + SCHOOL_MIN_W + 22
    return w + (0 if kind == "tc" else 70)


class SchoolBars(QWidget):
    """Compact horizontal bars: one row per school, length = share of the main deck."""

    def __init__(self):
        super().__init__()
        self.dist: dict = {}
        self.setMinimumHeight(18)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    def set_dist(self, dist: dict):
        self.dist = dict(dist or {})
        rows = max(1, (len(self.dist) + 1) // 2)
        self.setFixedHeight(rows * 18 + 4)
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        fm = p.fontMetrics()
        items = list(self.dist.items())
        if not items:
            p.setPen(QColor(theme.TEXT_FAINT))
            p.drawText(self.rect(), int(Qt.AlignmentFlag.AlignVCenter), str(t("deck.no_schools")))
            p.end()
            return
        col_w = (self.width() - 12) / 2
        label_w = min(90, max(fm.horizontalAdvance(k or "?") for k, _v in items) + 8)
        fr = DV.bar_fractions(self.dist, 100)
        for i, (school, n) in enumerate(items):
            x0, y = (i % 2) * (col_w + 12), 2 + (i // 2) * 18
            p.setPen(QColor(theme.TEXT_MUTED))
            p.drawText(QRectF(x0, y, label_w, 16), int(Qt.AlignmentFlag.AlignVCenter), school or "?")
            bar_x, bar_w = x0 + label_w, max(10.0, col_w - label_w - 34)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(theme.INPUT_BG))
            p.drawRoundedRect(QRectF(bar_x, y + 4, bar_w, 8), 3, 3)
            p.setBrush(QColor(DV.SCHOOL_COLORS.get(school, theme.TEXT_MUTED)))
            p.drawRoundedRect(QRectF(bar_x, y + 4, bar_w * fr.get(school, 0) / 100, 8), 3, 3)
            p.setPen(QColor(theme.TEXT))
            p.drawText(QRectF(bar_x + bar_w + 4, y, 30, 16), int(Qt.AlignmentFlag.AlignVCenter), str(n))
        p.end()


class DeckPage(Page):
    COLS = ("deck.col.card", "deck.col.copies", "deck.col.pips", "deck.col.school", "deck.col.type")

    def __init__(self, ctl):
        super().__init__(t("page.deck.title"), t("page.deck.subtitle"))
        self.ctl = ctl
        self.snap: dict = {}
        self.main: list[DV.DeckCard] = []
        self.tcs: list[DV.DeckCard] = []
        self._pending_since = 0.0
        self._last_reply = 0.0
        self._retried = False

        top_w = QWidget(); top_w.setObjectName("Bare")
        top = FlowLayout(top_w, hspacing=8, vspacing=6); top.setContentsMargins(0, 0, 0, 0)
        self.refresh_btn = button(t("deck.refresh"), "refresh", primary=True)
        self.copy_btn = button(t("deck.copy"), "copy")
        self.copy_btn.setToolTip(str(t("deck.copy_tip")))
        top.addWidget(self.refresh_btn); top.addWidget(self.copy_btn)
        self.root.addWidget(top_w)
        self.status = QLabel(str(t("deck.idle"))); self.status.setObjectName("PageSub"); self.status.setWordWrap(True)
        self.root.addWidget(self.status)

        sc, sl = card(t("deck.summary"))
        self.totals = QLabel("-"); self.totals.setObjectName("Strong"); self.totals.setWordWrap(True)
        sl.addWidget(self.totals)
        self.bars = SchoolBars()
        sl.addWidget(self.bars)
        self.summary_card = sc
        self.root.addWidget(sc)

        frow_w = QWidget(); frow_w.setObjectName("Bare")
        frow = QHBoxLayout(frow_w); frow.setContentsMargins(0, 0, 0, 0); frow.setSpacing(8)
        self.school = QComboBox(); self.school.setMinimumWidth(120)
        self.search = QLineEdit(); self.search.setPlaceholderText(str(t("deck.search_ph")))
        self.search.setClearButtonEnabled(True)
        frow.addWidget(self.school); frow.addWidget(self.search, 1)
        self.root.addWidget(frow_w)

        lists = QHBoxLayout(); lists.setSpacing(14)
        self.main_title, self.main_table, self.main_note, mcol = self._list_column("deck.main", "main")
        self.tc_title, self.tc_table, self.tc_note, tcol = self._list_column("deck.tc", "tc")
        lists.addLayout(mcol, 3); lists.addLayout(tcol, 2)
        self.root.addLayout(lists, 1)
        self._fill_school_filter()

        self._retry = QTimer(self); self._retry.setSingleShot(True); self._retry.setInterval(NOT_READY_RETRY_MS)
        self._retry.timeout.connect(lambda: self.refresh(auto=True) if self.isVisible() else None)
        self.refresh_btn.clicked.connect(lambda _=False: self.refresh())
        self.copy_btn.clicked.connect(lambda _=False: self.copy_summary())
        self.school.currentIndexChanged.connect(lambda _=0: self._render_lists())
        self.search.textChanged.connect(lambda _="": self._render_lists())
        ctl.deck_changed.connect(self._on_snapshot)
        ctl.clients_changed.connect(self._on_clients)
        self._update_buttons()

    def _list_column(self, key: str, kind: str):
        col = QVBoxLayout(); col.setSpacing(6)
        title = QLabel(str(t(key, n=0))); title.setObjectName("Section")
        table = QTableWidget(0, len(self.COLS))
        table.setHorizontalHeaderLabels([str(t(k)) for k in self.COLS])
        table.verticalHeader().setVisible(False)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setMinimumHeight(120)
        table.setWordWrap(False)
        table.setTextElideMode(Qt.TextElideMode.ElideRight)
        table.setMinimumWidth(table_min_width(kind))
        hh = table.horizontalHeader()
        hh.setMinimumSectionSize(HEADER_MIN_SECTION)
        hh.setStretchLastSection(False)
        modes = {"stretch": QHeaderView.ResizeMode.Stretch, "fixed": QHeaderView.ResizeMode.Fixed,
                 "contents": QHeaderView.ResizeMode.ResizeToContents}
        for i, mode in column_modes(kind).items():
            if mode == "hidden":
                table.setColumnHidden(i, True)
                continue
            hh.setSectionResizeMode(i, modes[mode])
            if mode == "fixed":
                table.setColumnWidth(i, COMPACT_W[i])
        note = QLabel(""); note.setObjectName("Hint"); note.setWordWrap(True); note.hide()
        col.addWidget(title); col.addWidget(table, 1); col.addWidget(note)
        return title, table, note, col

    # ---- lifecycle ----
    def showEvent(self, e):
        super().showEvent(e)
        if time.monotonic() - self._last_reply > AUTO_MIN_GAP_S or not self.snap.get("ok"):
            self.refresh(auto=True)

    def _on_clients(self, _clients):
        if self.isVisible():
            self.refresh(auto=True)

    def refresh(self, auto: bool = False):
        now = time.monotonic()
        if self._pending_since and now - self._pending_since < REPLY_TIMEOUT_S:
            return                                    # one request in flight at a time
        self._pending_since = now
        if not auto:
            self._retried = False
        self.status.setText(str(t("deck.loading")))
        self._update_buttons()
        self.ctl.request_deck()

    # ---- data ----
    def _on_snapshot(self, snap: dict):
        try:
            self._apply(snap)
        except Exception as e:                          # slot: a malformed snapshot must never take the app down
            from loguru import logger
            logger.debug(f"deck: bad snapshot: {type(e).__name__}: {e}")
            self._apply({"ok": False, "code": "error"})

    def _apply(self, snap: dict):
        self._pending_since = 0.0
        self._last_reply = time.monotonic()
        code = str(snap.get("code") or ("ok" if snap.get("ok") else "error"))
        if not snap.get("ok"):
            if code == "not_ready" and not self._retried:
                self._retried = True
                self._retry.start()                       # hooks still coming up: quiet retry, no error text
            keep = code == "not_ready" and self.snap.get("ok")
            if not keep:
                self.snap, self.main, self.tcs = dict(snap), [], []
                self._render()
            self.status.setText(str(t(f"deck.state.{code}" if code in ("no_client", "not_ready", "timeout")
                                      else "deck.state.error")))
            self._update_buttons()
            return
        self._retried = False
        self.snap = dict(snap)
        self.main = [DV.DeckCard.from_dict(d) for d in snap.get("main") or []]
        self.tcs = [DV.DeckCard.from_dict(d) for d in snap.get("tc") or []]
        self._render()
        client = snap.get("client") or "-"
        deck = snap.get("deck_name") or str(t("deck.name_unknown"))
        self.status.setText(str(t("deck.state.ok", client=client, deck=deck)))
        self._update_buttons()

    def summary(self) -> DV.DeckSummary:
        return DV.summarize(self.main, self.tcs)

    def _render(self):
        s = self.summary()
        avg = "-" if s.avg_pips is None else f"{s.avg_pips:.2f}"
        text = str(t("deck.totals", total=s.total, unique=s.unique, tc=s.tc_total, avg=avg, known=s.pips_known))
        if s.disabled:
            text += "  ·  " + str(t("deck.totals_disabled", n=s.disabled))
        self.totals.setText(text)
        self.bars.set_dist({k: v for k, v in s.schools.items() if k})
        self._fill_school_filter()
        self._render_lists()

    def _fill_school_filter(self):
        cur = self.school.currentData() or ""
        self.school.blockSignals(True)
        self.school.clear()
        self.school.addItem(str(t("deck.all_schools")), "")
        for sch in DV.schools_present(self.main, self.tcs):
            self.school.addItem(sch, sch)
        self.school.setCurrentIndex(max(0, self.school.findData(cur)))
        self.school.blockSignals(False)

    def _render_lists(self):
        school, query = self.school.currentData() or "", self.search.text()
        sections = self.snap.get("sections") or {}
        for key, cards, title, table, note in (("main", self.main, self.main_title, self.main_table, self.main_note),
                                               ("tc", self.tcs, self.tc_title, self.tc_table, self.tc_note)):
            rows = DV.sort_cards(DV.filter_cards(cards, school, query))
            title.setText(str(t(f"deck.{key}", n=sum(c.copies for c in DV.active_cards(cards)))))
            self._fill_table(table, rows)
            lines = []
            if self.snap.get("ok"):
                state = sections.get(key)
                if state in ("unavailable", "empty"):
                    lines.append(str(t(f"deck.section.{key}_{state}")))
                elif key == "main" and cards and sections.get("pips") != "ok":
                    lines.append(str(t("deck.section.pips_unavailable")))
                off = sum(c.copies for c in cards if c.disabled)
                if key == "main" and off:
                    lines.append(str(t("deck.section.disabled", n=off)))
            text = "\n".join(lines)
            note.setText(text)
            note.setVisible(bool(text))

    def _fill_table(self, table: QTableWidget, rows: list[DV.DeckCard]):
        table.setRowCount(len(rows))
        faint = QColor(theme.TEXT_FAINT)
        for i, c in enumerate(rows):
            label = c.label() + (f"  {t('deck.disabled_tag')}" if c.disabled else "")
            vals = (label, DV.copies_text(c.copies) or "1", DV.pips_text(c), c.school or "?", c.kind or "-")
            for col, text in enumerate(vals):
                item = table.item(i, col)
                if item is None:
                    item = QTableWidgetItem()
                    table.setItem(i, col, item)
                item.setText(text)
                f = item.font(); f.setItalic(c.disabled); item.setFont(f)
                if col == 0:
                    tip = f"{c.internal or c.label()} · #{c.template_id}" + (f" · {c.kind}" if c.kind else "")
                    item.setToolTip(tip + (f"\n{t('deck.disabled_tip')}" if c.disabled else ""))
                if col == 3 and not c.disabled:
                    item.setForeground(QColor(DV.SCHOOL_COLORS.get(c.school, theme.TEXT_MUTED)))
                elif c.disabled:
                    item.setForeground(faint)
                else:
                    item.setData(Qt.ItemDataRole.ForegroundRole, None)
                if col in (1, 2):
                    item.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))

    def _update_buttons(self):
        self.copy_btn.setEnabled(bool(self.snap.get("ok")))
        self.refresh_btn.setEnabled(not self._pending_since)

    def summary_text(self) -> str:
        return DV.summary_text(self.snap, lambda k, **kw: str(t(k, **kw)))

    def copy_summary(self):
        if self.snap.get("ok"):
            self.ctl.copy_text(self.summary_text())
            self.status.setText(str(t("deck.copied")))

    def layout_keys(self) -> dict:
        return {"deck_main": self.main_table, "deck_refresh": self.refresh_btn, "deck_summary": self.bars}

    def exports(self) -> dict:
        return {"refresh": self.refresh, "main": self.main_table, "tc": self.tc_table}
