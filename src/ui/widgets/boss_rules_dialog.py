"""Boss Rules browser (v1.2.4, Quests page header -> 'Boss Rules').

Instant search over every boss of data/boss_rules.json + the user's boss_rules_custom.json (name IT / EN or world),
world filter, the rules with their badges, 'Show in AOT' (the always-on-top popup, whatever the anti-spam state),
'Open Wiki', and a small editor that adds / translates / customises a boss in boss_rules_custom.json (one rule per
line, optional [forbidden] / [interrupt] / [round] / [phase] / [tip] prefix, else tagged automatically)."""
from __future__ import annotations

import html

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                             QPlainTextEdit, QSplitter, QVBoxLayout, QWidget)

from src import boss_rules as BR
from src.ui.widgets.boss_rules_popup import TAG_COLORS, _lang, _tl, boss_rules_service
from src.ui.widgets.common import button

ROLE = Qt.ItemDataRole.UserRole


class BossRulesDialog(QDialog):
    def __init__(self, ctl, parent=None, service=None):
        super().__init__(parent)
        self.ctl = ctl
        self.svc = service or boss_rules_service(ctl)
        self.db: BR.BossDB = self.svc.db
        self.setWindowTitle(_tl("bossrules.dialog_title"))
        self.setModal(False)
        self.resize(860, 560)
        lay = QVBoxLayout(self); lay.setContentsMargins(14, 14, 14, 14); lay.setSpacing(8)
        top = QHBoxLayout(); top.setSpacing(8)
        self.search = QLineEdit(); self.search.setPlaceholderText(_tl("bossrules.search_ph"))
        self.search.setClearButtonEnabled(True)
        self.world = QComboBox(); self.world.setMinimumWidth(150)
        top.addWidget(self.search, 1); top.addWidget(self.world)
        lay.addLayout(top)
        self.status = QLabel(""); self.status.setObjectName("Hint"); self.status.setWordWrap(True)
        lay.addWidget(self.status)

        split = QSplitter(Qt.Orientation.Horizontal)
        self.list = QListWidget(); self.list.setMinimumWidth(220)
        split.addWidget(self.list)
        right = QWidget(); right.setObjectName("Bare")
        rl = QVBoxLayout(right); rl.setContentsMargins(8, 0, 0, 0); rl.setSpacing(6)
        self.details = QLabel(""); self.details.setWordWrap(True); self.details.setTextFormat(Qt.TextFormat.RichText)
        self.details.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.details.setOpenExternalLinks(True)
        rl.addWidget(self.details, 1)
        acts = QHBoxLayout(); acts.setSpacing(8)
        self.aot_btn = button(_tl("bossrules.show_aot"), "pin", primary=True)
        self.wiki_btn = button(_tl("bossrules.open_wiki"), "globe")
        self.edit_btn = button(_tl("bossrules.edit"), "pencil")
        self.new_btn = button(_tl("bossrules.new"), "add")
        for b in (self.aot_btn, self.wiki_btn, self.edit_btn, self.new_btn):
            acts.addWidget(b)
        acts.addStretch(1)
        rl.addLayout(acts)
        # editor (boss_rules_custom.json)
        self.editor = QWidget(); self.editor.setObjectName("Bare")
        el = QVBoxLayout(self.editor); el.setContentsMargins(0, 0, 0, 0); el.setSpacing(6)
        row = QHBoxLayout(); row.setSpacing(6)
        self.ed_en = QLineEdit(); self.ed_en.setPlaceholderText(_tl("bossrules.ed_name_en"))
        self.ed_it = QLineEdit(); self.ed_it.setPlaceholderText(_tl("bossrules.ed_name_it"))
        self.ed_world = QLineEdit(); self.ed_world.setPlaceholderText(_tl("bossrules.ed_world"))
        for w in (self.ed_en, self.ed_it, self.ed_world):
            row.addWidget(w)
        el.addLayout(row)
        self.ed_rules = QPlainTextEdit(); self.ed_rules.setPlaceholderText(_tl("bossrules.ed_rules_ph"))
        self.ed_rules.setMinimumHeight(120)
        el.addWidget(self.ed_rules)
        er = QHBoxLayout(); er.setSpacing(8)
        self.save_btn = button(_tl("bossrules.save_custom"), "check", primary=True)
        self.cancel_btn = button(_tl("bossrules.cancel_edit"), "reset")
        self.del_btn = button(_tl("bossrules.delete_custom"), "trash")
        er.addWidget(self.save_btn); er.addWidget(self.cancel_btn); er.addWidget(self.del_btn); er.addStretch(1)
        el.addLayout(er)
        self.editor.hide()
        rl.addWidget(self.editor)
        split.addWidget(right)
        split.setStretchFactor(0, 2); split.setStretchFactor(1, 3)
        lay.addWidget(split, 1)
        foot = QLabel(_tl("bossrules.footer")); foot.setObjectName("Hint"); foot.setWordWrap(True)
        lay.addWidget(foot)

        self._editing_id = ""
        self.search.textChanged.connect(lambda _s: self.refresh())
        self.world.currentIndexChanged.connect(lambda _i: self.refresh())
        self.list.currentItemChanged.connect(lambda *_: self._show_current())
        self.aot_btn.clicked.connect(lambda _=False: self.show_in_aot())
        self.wiki_btn.clicked.connect(lambda _=False: self.open_wiki())
        self.edit_btn.clicked.connect(lambda _=False: self.start_edit(self.current()))
        self.new_btn.clicked.connect(lambda _=False: self.start_edit(None))
        self.save_btn.clicked.connect(lambda _=False: self.save_edit())
        self.cancel_btn.clicked.connect(lambda _=False: self.editor.hide())
        self.del_btn.clicked.connect(lambda _=False: self.delete_custom())
        self._fill_worlds()
        self.refresh()

    # ---- list ----
    def _fill_worlds(self):
        cur = self.world.currentData() or ""
        self.world.blockSignals(True)
        self.world.clear()
        self.world.addItem(_tl("bossrules.all_worlds"), "")
        for w in self.db.worlds():
            self.world.addItem(w, w)
        self.world.setCurrentIndex(max(0, self.world.findData(cur)))
        self.world.blockSignals(False)

    def refresh(self, select: str = ""):
        cur = select or (self.current().id if self.current() else "")
        rows = self.db.search(self.search.text(), self.world.currentData() or "")
        self.list.blockSignals(True)
        self.list.clear()
        lang = _lang()
        for r in rows:
            label = r.display_name(lang) + (f"  ·  {r.world}" if r.world else "")
            label += f"  ({len(r.rules)})" if r.rules else f"  ({_tl('bossrules.no_rules_short')})"
            it = QListWidgetItem(label); it.setData(ROLE, r.id)
            it.setToolTip(" / ".join(r.names()))
            self.list.addItem(it)
        self.list.blockSignals(False)
        idx = next((i for i in range(self.list.count()) if self.list.item(i).data(ROLE) == cur), 0)
        if self.list.count():
            self.list.setCurrentRow(idx)
        meta = self.db.meta or {}
        self.status.setText(_tl("bossrules.status", n=len(rows), total=len(self.db),
                                rules=sum(1 for r in self.db.records.values() if r.rules),
                                state=str(meta.get("status") or "-")))
        self._show_current()

    def current(self) -> BR.BossRecord | None:
        it = self.list.currentItem()
        return self.db.get(it.data(ROLE)) if it is not None else None

    def _show_current(self):
        r = self.current()
        for b in (self.aot_btn, self.wiki_btn, self.edit_btn):
            b.setEnabled(r is not None)
        if r is None:
            self.details.setText(f"<i>{html.escape(_tl('bossrules.none_found'))}</i>")
            return
        e = html.escape
        lines = [f"<h3 style='margin:0'>{e(r.display_name(_lang()))}</h3>"]
        alt = [n for n in r.names_en + r.names_it if n != r.display_name(_lang())]
        if alt:
            lines.append(f"<div style='color:#9CA3AF'>{e(' / '.join(alt))}</div>")
        where = " · ".join(x for x in (r.world, r.location) if x)
        if where:
            lines.append(f"<div style='color:#9CA3AF'>{e(where)}</div>")
        if r.rules:
            lines.append("<ul style='margin-left:-20px'>")
            for rule in r.rules:
                col = TAG_COLORS.get(rule["tag"], "#9CA3AF")
                lines.append(f"<li><b style='color:{col}'>[{e(_tl('bossrules.tag.' + rule['tag']))}]</b> "
                             f"{e(rule['text'])}</li>")
            lines.append("</ul>")
        else:
            lines.append(f"<p><i>{e(_tl('bossrules.no_rules_long'))}</i></p>")
        if r.url():
            lines.append(f"<div><a href='{e(r.url())}'>{e(r.url())}</a></div>")
        lines.append(f"<div style='color:#6B7280'>{e(_tl('bossrules.source.' + r.source.split('+')[-1]))}</div>")
        self.details.setText("".join(lines))

    # ---- actions ----
    def show_in_aot(self) -> bool:
        r = self.current()
        if r is None:
            return False
        self.svc.show_record(r)
        return True

    def open_wiki(self) -> str:
        r = self.current()
        url = r.url() if r else ""
        if url:
            self.svc.popup.open_url(url)
        return url

    def start_edit(self, r: BR.BossRecord | None):
        self._editing_id = r.id if r else ""
        self.ed_en.setText(r.names_en[0] if r and r.names_en else "")
        self.ed_it.setText(r.names_it[0] if r and r.names_it else "")
        self.ed_world.setText(r.world if r else "")
        self.ed_rules.setPlainText("\n".join(f"[{x['tag']}] {x['text']}" for x in r.rules) if r else "")
        self.del_btn.setEnabled(bool(r) and any(str(d.get("id")) == r.id for d in self.db.custom_records()))
        self.editor.show()
        self.ed_en.setFocus()

    def save_edit(self) -> BR.BossRecord | None:
        en, it = self.ed_en.text().strip(), self.ed_it.text().strip()
        if not en and not it:
            self.status.setText(_tl("bossrules.need_name"))
            return None
        rec = {"names_en": [en] if en else [], "names_it": [it] if it else [], "world": self.ed_world.text().strip(),
               "rules": BR.parse_rule_lines(self.ed_rules.toPlainText())}
        if self._editing_id:
            rec["id"] = self._editing_id
        try:
            saved = self.db.save_custom(rec)
        except (OSError, ValueError) as e:
            self.status.setText(_tl("bossrules.save_failed", error=str(e)))
            return None
        self.editor.hide()
        self._fill_worlds()
        self.refresh(select=saved.id)
        self.status.setText(_tl("bossrules.saved", name=saved.display_name(_lang())))
        return saved

    def delete_custom(self) -> bool:
        if not self._editing_id:
            return False
        ok = self.db.delete_custom(self._editing_id)
        self.editor.hide()
        self._fill_worlds()
        self.refresh()
        return ok


def open_boss_rules(ctl, parent=None) -> BossRulesDialog:
    dlg = getattr(ctl, "_boss_rules_dialog", None)
    if dlg is None:
        dlg = BossRulesDialog(ctl, parent)
        ctl._boss_rules_dialog = dlg
    dlg.refresh()
    dlg.show()
    dlg.raise_()
    return dlg
