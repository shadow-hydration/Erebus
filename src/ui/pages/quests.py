"""Quests page (v1.2.1): every world of the quest catalog, all its zones at a glance, and the quests of each zone,
with the completed ones tracked locally per character (src.quest_tracker).

World selector (default: the selected client's world, freely navigable), a summary (total / completed / active now,
progress bar, filter All / Main / Side) and a tree: one row per zone (`done / total`, the wizard's zone highlighted),
the quests as checkable children. 'Mark zone completed' / 'Reset zone' align quests finished before Erebus; quests
leaving the in-game quest log are ticked automatically (QuestBook).
v1.2.3: the current main quest is named at the top and the active quests are highlighted (matched by quest id, lang
key or IT / EN title); every main quest before it in the storyline is ticked by itself ('story'), with a line saying
whether the world's progress comes from the storyline or from local ticks only; 'Recalculate from active quest'."""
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
        self.boss_btn = button(t("quests.boss_rules"), "alert")          # v1.2.4: Boss Rules browser / editor
        self.boss_btn.setToolTip(t("quests.boss_rules_tip"))
        for w in (self.world_combo, self.char_combo, self.here_btn, self.scope_seg, self.boss_btn):
            top.addWidget(w)
        self.root.addWidget(top_w)

        sc, sl = card(t("quests.summary"))
        self.main_label = QLabel(""); self.main_label.setWordWrap(True)          # v1.2.3: current main quest
        self.main_label.setTextFormat(Qt.TextFormat.PlainText)
        f = QFont(self.main_label.font()); f.setBold(True); self.main_label.setFont(f)
        self.summary = QLabel(""); self.summary.setObjectName("Muted"); self.summary.setWordWrap(True)
        self.source_label = QLabel(""); self.source_label.setObjectName("Muted"); self.source_label.setWordWrap(True)
        self.bar = QProgressBar(); self.bar.setTextVisible(True); self.bar.setFixedHeight(14)
        sl.addWidget(self.main_label); sl.addWidget(self.summary); sl.addWidget(self.bar)
        sl.addWidget(self.source_label)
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
        self.recalc_btn = button(t("quests.recalc"), "refresh")
        self.recalc_btn.setToolTip(t("quests.recalc_tip"))
        acts.addWidget(self.mark_btn); acts.addWidget(self.reset_btn); acts.addWidget(self.recalc_btn)
        self.root.addWidget(act_w)
        self.note = hint(t("quests.note")); self.root.addWidget(self.note)

        self.world_combo.activated.connect(lambda _i: self._pick_world(self.world_combo.currentData() or ""))
        self.char_combo.activated.connect(lambda _i: self._pick_char(self.char_combo.currentData() or ""))
        self.here_btn.clicked.connect(lambda _=False: self.follow_client())
        self.boss_btn.clicked.connect(lambda _=False: self.open_boss_rules())
        self.scope_seg.changed.connect(self.set_scope)
        self.mark_btn.clicked.connect(lambda _=False: self.mark_selected_zone(True))
        self.reset_btn.clicked.connect(lambda _=False: self.mark_selected_zone(False))
        self.recalc_btn.clicked.connect(lambda _=False: self.recalc_story())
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
        return {"quests_tree": self.tree, "quests_world": self.world_combo, "quests_boss_rules": self.boss_btn}

    def open_boss_rules(self):
        from src.ui.widgets.boss_rules_dialog import open_boss_rules
        return open_boss_rules(self.ctl, self.window())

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
        hits = self.book.active_hits() if self.char and self.char == self.book.char_key else []
        active = {hit[3] for _a, hit in hits if hit[0] == code}          # v1.2.3: by id / lang key / IT-EN title
        mains = self.book.main_quests(code) if hits else []
        implied = view.implied_groups(self.cat, code) if view else set()
        for m in mains:                                                  # the main quest's zone opens by itself
            if m["zone"]:
                self._expanded.add(m["zone"])
        scroll = self.tree.verticalScrollBar().value()
        self.tree.blockSignals(True)
        self.tree.clear()
        zones = self.cat.zone_order(code) + [""]
        if here and here not in self._expanded:
            self._expanded.add(here)
        hl = QBrush(QColor(theme.ACCENT))
        hl_bg = QColor(theme.ACCENT); hl_bg.setAlpha(48)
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
                by_story = (not is_done and bool(view)
                            and any(view.is_implied(self.cat, code, q["entry"], implied) for q in qs))
                is_active = any(q["entry"] in active for q in qs)
                kind = t("quests.kind_main") if qs[0].get("main") else t("quests.kind_side")
                state = (t("quests.state_active") if is_active else t("quests.state_done") if is_done
                         else t("quests.state_story") if by_story else "")
                if qs[0].get("derived"):
                    kind += " *"
                qi = QTreeWidgetItem([label, kind, state])
                qi.setData(0, ROLE, ("quest", [q["entry"] for q in qs]))
                tip = "\n".join(q["entry"] for q in qs) + (f"\n{t('quests.derived_tip')}"
                                                           if qs[0].get("derived") else "")
                if by_story:
                    tip += f"\n{t('quests.story_tip')}"
                qi.setToolTip(0, tip)
                flags = qi.flags() | Qt.ItemFlag.ItemIsUserCheckable
                if not self.char:
                    flags &= ~Qt.ItemFlag.ItemIsEnabled
                qi.setFlags(flags)
                qi.setCheckState(0, Qt.CheckState.Checked if is_done or by_story else Qt.CheckState.Unchecked)
                if is_active:                                    # v1.2.3: the quests in progress stand out
                    f = QFont(qi.font(0)); f.setBold(True)
                    for col in range(3):
                        qi.setFont(col, f)
                        qi.setBackground(col, QBrush(hl_bg))
                    qi.setForeground(2, hl)
                    zi.setText(2, zi.text(2) or t("quests.zone_active"))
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
                               total=wt, done="?" if wd is None else wd, active=len(active),
                               main=self.cat.totals(code, None, "main") or 0,
                               side=self.cat.totals(code, None, "side") or 0))
        self.bar.setRange(0, max(1, wt))
        self.bar.setValue(int(wd or 0))
        self.bar.setFormat(f"{QC.fmt_pair(wd, wt)}")
        self.main_label.setText(self.main_text(code, mains, lang))
        self.source_label.setText(self.source_text(code, view, mains, lang))
        self.here_btn.setEnabled(bool(self.client_world()))
        self._update_buttons()

    def _quest_name(self, code: str, entry: str, lang: str, item: dict | None = None) -> str:
        q = next((x for x in self.cat.world_quests(code) if x.get("entry") == entry), {})
        name = QC.quest_label(q, lang, t("quests.main_n")) if q else entry
        if q and not (q.get("names") or {}) and item and item.get("title"):
            name = str(item["title"])                       # the client's own title (UI language)
        return name

    def main_text(self, code: str, mains: list[dict], lang: str) -> str:
        """'Current main quest: <title> — <zone>' (several: joined), or why there is none."""
        if not code:
            return ""
        if not mains:
            return str(t("quests.main_none"))
        parts = []
        for m in mains:
            zone = QC.zone_label(self.cat, code, m["zone"], lang) if m["zone"] else t("quests.unassigned")
            parts.append(f"{self._quest_name(code, m['entry'], lang, m.get('item'))} — {zone}")
        return str(t("quests.main_now", quest="  ·  ".join(parts)))

    def source_text(self, code: str, view, mains: list[dict], lang: str) -> str:
        """Where the completed count of the world comes from (storyline / local ticks / nothing)."""
        if not code:
            return ""
        src = view.source(code) if view else ""
        chain = str((self.cat.worlds.get(code) or {}).get("chain_source") or "")
        order = t("quests.order_zone") if chain == "zone-order" else t("quests.order_chapter")
        if src == "storyline":
            pos = view.story_entries(self.cat, code)
            quest = self._quest_name(code, pos[0], lang) if pos else "—"
            key = "quests.source_story_live" if mains else "quests.source_story_saved"
            return str(t(key, quest=quest, order=order))
        if src == "tracked":
            return str(t("quests.source_tracked"))
        return str(t("quests.source_none"))

    def recalc_story(self):
        """'Recalculate from the active quest' button."""
        if self.char and self.world:
            self.book.recalc_story(self.char, self.world)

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
        self.recalc_btn.setEnabled(bool(self.char) and self.char == self.book.char_key and bool(self.world))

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
