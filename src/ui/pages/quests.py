"""Quests page (v1.2.1): every world of the quest catalog, all its zones at a glance, and the quests of each zone,
with the completed ones tracked locally per character (src.quest_tracker).

World selector (default: the selected client's world, freely navigable), a summary (total / completed / active now,
progress bar, filter All / Main / Side) and a tree: one row per zone (`done / total`, the wizard's zone highlighted),
the quests as checkable children. 'Mark zone completed' / 'Reset zone' align quests finished before Erebus; quests
leaving the in-game quest log are ticked automatically (QuestBook)."""
from __future__ import annotations

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtGui import QBrush, QColor, QFont
from PyQt6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLabel, QProgressBar,
                             QSizePolicy, QTreeWidget, QTreeWidgetItem, QWidget)

from src import i18n, quest_counts as QC
from src.i18n import t
from src.ui import theme
from src.ui.pages.base import Page
from src.ui.widgets.common import FlowLayout, Segmented, button, card, hint

ROLE = Qt.ItemDataRole.UserRole


class QuestsPage(Page):
    def __init__(self, ctl, book=None):
        super().__init__(t("page.quests.title"), t("page.quests.subtitle"))
        self.ctl = ctl
        self.book = book if book is not None else ctl.quest_book()
        self.cat = self.book.catalog
        self.scope = "all"
        self.world = ""
        self.char = ""
        self._follow = True                     # follow the client's world until the user picks another one
        self._expanded: set[str] = set()

        top_w = QWidget(); top_w.setObjectName("Bare")
        top = FlowLayout(top_w, hspacing=10, vspacing=8); top.setContentsMargins(0, 0, 0, 0)
        self.world_combo = QComboBox(); self.world_combo.setMinimumWidth(170)
        self.world_combo.setToolTip(t("quests.world_tip"))
        self.char_combo = QComboBox(); self.char_combo.setMinimumWidth(150)
        self.char_combo.setToolTip(t("quests.char_tip"))
        self.here_btn = button(t("quests.current_world"), "locate")
        self.scope_seg = Segmented([("all", t("quests.scope_all")), ("main", t("quests.scope_main")),
                                    ("side", t("quests.scope_side"))], "all")
        for w in (self.world_combo, self.char_combo, self.here_btn, self.scope_seg):
            top.addWidget(w)
        self.root.addWidget(top_w)

        sc, sl = card(t("quests.summary"))
        self.summary = QLabel(""); self.summary.setObjectName("Muted"); self.summary.setWordWrap(True)
        self.bar = QProgressBar(); self.bar.setTextVisible(True); self.bar.setFixedHeight(14)
        sl.addWidget(self.summary); sl.addWidget(self.bar)
        self.root.addWidget(sc)

        self.tree = QTreeWidget(); self.tree.setColumnCount(3)
        self.tree.setHeaderLabels([t("quests.col_name"), t("quests.col_progress"), t("quests.col_state")])
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.setUniformRowHeights(True)
        self.tree.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.tree.setMinimumHeight(160)
        hh = self.tree.header()
        hh.setStretchLastSection(False)
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.root.addWidget(self.tree, 1)

        act_w = QWidget(); act_w.setObjectName("Bare")
        acts = FlowLayout(act_w, hspacing=8, vspacing=8); acts.setContentsMargins(0, 0, 0, 0)
        self.mark_btn = button(t("quests.mark_zone"), "check", primary=True)
        self.mark_btn.setToolTip(t("quests.mark_zone_tip"))
        self.reset_btn = button(t("quests.reset_zone"), "reset")
        self.reset_btn.setToolTip(t("quests.reset_zone_tip"))
        acts.addWidget(self.mark_btn); acts.addWidget(self.reset_btn)
        self.root.addWidget(act_w)
        self.note = hint(t("quests.note")); self.root.addWidget(self.note)

        self.world_combo.activated.connect(lambda _i: self._pick_world(self.world_combo.currentData() or ""))
        self.char_combo.activated.connect(lambda _i: self._pick_char(self.char_combo.currentData() or ""))
        self.here_btn.clicked.connect(lambda _=False: self.follow_client())
        self.scope_seg.changed.connect(self.set_scope)
        self.mark_btn.clicked.connect(lambda _=False: self.mark_selected_zone(True))
        self.reset_btn.clicked.connect(lambda _=False: self.mark_selected_zone(False))
        self.tree.itemChanged.connect(self._on_item_changed)
        self.tree.itemExpanded.connect(lambda it: self._toggle_zone(it, True))
        self.tree.itemCollapsed.connect(lambda it: self._toggle_zone(it, False))
        self.tree.currentItemChanged.connect(lambda *_: self._update_buttons())
        # rebuilt on the next event-loop turn: a tick fires itemChanged, and the tree must not be cleared inside it
        self._pending = QTimer(self); self._pending.setSingleShot(True); self._pending.setInterval(0)
        self._pending.timeout.connect(self.refresh)
        self.book.changed.connect(self._pending.start)
        i18n.on_change(self.refresh)
        self.refresh()

    def layout_keys(self) -> dict:
        return {"quests_tree": self.tree, "quests_world": self.world_combo}

    # ---- state ----
    def _toggle_zone(self, item: QTreeWidgetItem, open_: bool):
        d = item.data(0, ROLE)
        if d and d[0] == "zone":
            (self._expanded.add if open_ else self._expanded.discard)(d[1])

    def client_world(self) -> str:
        return self.cat.world_for(self.book.zone()) if self.book.zone() else ""

    def follow_client(self):
        self._follow = True
        self.world = self.client_world() or self.world
        self.refresh()

    def _pick_world(self, code: str):
        self._follow = code == self.client_world() and bool(code)
        self.world = code
        self._expanded.clear()
        self.refresh()

    def _pick_char(self, key: str):
        self.char = key
        self.refresh()

    def set_scope(self, scope: str):
        self.scope = scope if scope in QC.SCOPES else "all"
        self.scope_seg.set_value(self.scope)
        self.refresh()

    def set_world(self, code: str):
        self._pick_world(code)

    # ---- build ----
    def _fill_combos(self):
        lang = i18n.get_language()
        self.world_combo.blockSignals(True)
        self.world_combo.clear()
        for code in sorted(self.cat.worlds, key=lambda c: QC.world_label(self.cat, c, lang).lower()):
            self.world_combo.addItem(QC.world_label(self.cat, code, lang), code)
        if self._follow and self.client_world():
            self.world = self.client_world()
        if not self.world or self.world not in self.cat.worlds:
            self.world = self.world_combo.itemData(0) or ""
        self.world_combo.setCurrentIndex(max(0, self.world_combo.findData(self.world)))
        self.world_combo.blockSignals(False)
        chars = dict(self.book.tracker.characters())
        if self.book.char_key:
            chars.setdefault(self.book.char_key, self.book.char_name or self.book.char_key)
        if not self.char or self.char not in chars:
            self.char = self.book.char_key or next(iter(chars), "")
        self.char_combo.blockSignals(True)
        self.char_combo.clear()
        if not chars:
            self.char_combo.addItem(t("quests.no_char"), "")
        for k, name in chars.items():
            label = name + (f"  ({t('quests.current')})" if k == self.book.char_key else "")
            self.char_combo.addItem(label, k)
        self.char_combo.setCurrentIndex(max(0, self.char_combo.findData(self.char)))
        self.char_combo.blockSignals(False)

    def _quest_rows(self, code: str, zone: str):
        """[(group, [quest...])] of a zone in catalog order, filtered by scope."""
        rows: dict[str, list[dict]] = {}
        for q in self.cat.world_quests(code):
            if (q.get("zone") or "") == zone and QC.scope_ok(q, self.scope):
                rows.setdefault(q["group"], []).append(q)
        return list(rows.items())

    def refresh(self, *_):
        self._fill_combos()
        lang = i18n.get_language()
        code = self.world
        view = self.book.view(self.char) if self.char else None
        here = self.cat.zone_for(code, self.book.zone()) if code and code == self.client_world() else None
        active = set(self.book.active_keys()) if self.char == self.book.char_key else set()
        scroll = self.tree.verticalScrollBar().value()
        self.tree.blockSignals(True)
        self.tree.clear()
        zones = self.cat.zone_order(code) + [""]
        if here and here not in self._expanded:
            self._expanded.add(here)
        n_active = 0
        for zk in zones:
            rows = self._quest_rows(code, zk)
            learned = view.learned(code, zk, self.scope) if view else []
            if zk == "" and not rows and not learned:
                continue
            total = self.cat.totals(code, zk, self.scope) or 0
            done = view.done(self.cat, code, zk, self.scope) if view else None
            name = t("quests.unassigned") if zk == "" else QC.zone_label(self.cat, code, zk, lang)
            zi = QTreeWidgetItem([name, QC.fmt_pair(done, total if total else None) if total else "—", ""])
            zi.setData(0, ROLE, ("zone", zk))
            if zk and zk == here:
                f = QFont(zi.font(0)); f.setBold(True)
                for col in range(3):
                    zi.setFont(col, f)
                zi.setForeground(0, QBrush(QColor(theme.ACCENT)))
                zi.setText(2, t("quests.here"))
            self.tree.addTopLevelItem(zi)
            for group, qs in rows:
                label = " / ".join(QC.quest_label(q, lang, t("quests.main_n")) for q in qs)
                is_done = bool(view) and any(view.is_done(q["entry"]) for q in qs)
                is_active = any(q.get("title") in active for q in qs)
                n_active += is_active
                kind = t("quests.kind_main") if qs[0].get("main") else t("quests.kind_side")
                state = t("quests.state_active") if is_active else (t("quests.state_done") if is_done else "")
                if qs[0].get("derived"):
                    kind += " *"
                qi = QTreeWidgetItem([label, kind, state])
                qi.setData(0, ROLE, ("quest", [q["entry"] for q in qs]))
                qi.setToolTip(0, "\n".join(q["entry"] for q in qs) + (f"\n{t('quests.derived_tip')}"
                                                                      if qs[0].get("derived") else ""))
                flags = qi.flags() | Qt.ItemFlag.ItemIsUserCheckable
                if not self.char:
                    flags &= ~Qt.ItemFlag.ItemIsEnabled
                qi.setFlags(flags)
                qi.setCheckState(0, Qt.CheckState.Checked if is_done else Qt.CheckState.Unchecked)
                zi.addChild(qi)
            for lq in learned:
                li = QTreeWidgetItem([lq.get("title") or lq["key"],
                                      t("quests.kind_main") if lq.get("main") else t("quests.kind_side"),
                                      t("quests.state_learned")])
                li.setData(0, ROLE, ("learned", lq["key"]))
                li.setToolTip(0, t("quests.learned_tip"))
                li.setFlags(li.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                li.setCheckState(0, Qt.CheckState.Checked)
                zi.addChild(li)
            zi.setExpanded(zk in self._expanded)
        self.tree.blockSignals(False)
        self.tree.verticalScrollBar().setValue(scroll)
        wt = self.cat.totals(code, None, self.scope) or 0
        wd = view.done(self.cat, code, None, self.scope) if view else None
        self.summary.setText(t("quests.summary_line", world=QC.world_label(self.cat, code, lang) if code else "—",
                               total=wt, done="?" if wd is None else wd, active=n_active,
                               main=self.cat.totals(code, None, "main") or 0,
                               side=self.cat.totals(code, None, "side") or 0))
        self.bar.setRange(0, max(1, wt))
        self.bar.setValue(int(wd or 0))
        self.bar.setFormat(f"{QC.fmt_pair(wd, wt)}")
        self.here_btn.setEnabled(bool(self.client_world()))
        self._update_buttons()

    # ---- edits ----
    def selected_zone(self) -> str | None:
        it = self.tree.currentItem()
        if it is None:
            return None
        if it.parent() is not None:
            it = it.parent()
        d = it.data(0, ROLE)
        return d[1] if d and d[0] == "zone" else None

    def _update_buttons(self):
        ok = bool(self.char) and self.selected_zone() is not None
        self.mark_btn.setEnabled(ok)
        self.reset_btn.setEnabled(ok)

    def mark_selected_zone(self, done: bool):
        zk = self.selected_zone()
        if zk is None or not self.char:
            return
        self._expanded.add(zk)
        self.book.mark_zone(self.char, self.world, zk, done, self.scope)

    def _on_item_changed(self, item: QTreeWidgetItem, col: int):
        if col != 0 or not self.char:
            return
        d = item.data(0, ROLE)
        if not d:
            return
        checked = item.checkState(0) == Qt.CheckState.Checked
        if d[0] == "quest":
            self.book.set_done(self.char, self.world, list(d[1]), checked)
        elif d[0] == "learned" and not checked:
            self.book.unlearn(self.char, d[1])

    def zone_items(self) -> dict[str, QTreeWidgetItem]:
        out = {}
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            out[it.data(0, ROLE)[1]] = it
        return out
