"""Quest progress text of the top bar (left part of the window header) and of the in-game HUD.

v1.3.0: `<World> · <Zone> (<interior>)  ·  Quests done/total  ·  World done/total` (IT: `Missioni` / `Mondo`; the old
`Z` / `W` read like a zone number) - quest counters of the zone and of the world, with an explanation in the tooltip.
v1.2.1: `<World> · <Zone>  ·  Z done/total  ·  W done/total` (IT: `Z` / `M`) for ALL quests of the catalog (main +
side, src.quest_counts v2), the zone being the catalog zone the client's zone belongs to (interiors and sub-zones
count with their zone). `done` comes from the local tracker (src.quest_tracker, auto-detection + manual ticks on the
Quests page) and is `?` until the character has tracked data there; a total is never a made-up 0: an unknown zone
shows `?/?`. `hud_show_quests` off -> just `World · Zone`. Mainline storyline counts (src.quest_progress,
data/mainline_progress.json) are still shown in front when that data exists."""
from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QFontMetrics
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy

from src import i18n, quest_counts as QC, quest_progress as qp
from src.i18n import t

POLL_MS = 5000          # backend answers from cache unless the zone or tracked quest changed (or after 30 s)


def labels() -> tuple[str, str]:
    return str(t("qp.zone_short")), str(t("qp.world_short"))


class QuestProgressBadge(QFrame):
    text_changed = pyqtSignal(str)        # text currently shown (the HUD repeats it while the window is hidden)

    def __init__(self, ctl, data: qp.ProgressData | None = None, poll_ms: int = POLL_MS,
                 catalog: QC.Catalog | None = None, book=None):
        super().__init__()
        self.setObjectName("QuestBadge")
        self.ctl = ctl
        self.data = data if data is not None else qp.ProgressData.load()
        if book is None and catalog is not None:          # tests: a private book over the given catalog
            from src.ui.quest_book import QuestBook
            book = QuestBook(ctl, catalog=catalog, poll_ms=poll_ms)
        self.book = book if book is not None else ctl.quest_book()
        self.catalog = self.book.catalog
        self.result: dict = {"status": qp.NO_CLIENT}
        self.counts: dict | None = None
        self.names: dict = {}
        self.zone = ""
        self.code = "no_client"
        self._last_raw: dict = {}
        self._full = self._compact = ""
        lay = QHBoxLayout(self); lay.setContentsMargins(10, 2, 10, 2)
        self.label = QLabel(); self.label.setObjectName("Muted")
        self.label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        lay.addWidget(self.label)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(80)
        self.book.changed.connect(self.refresh)
        ctl.client_status_changed.connect(self.poll)
        ctl.settings_changed.connect(lambda ch: self._render() if "hud_show_quests" in ch else None)
        i18n.on_change(self._render)
        self.refresh()

    def show_counts(self) -> bool:
        return self.ctl.setting("hud_show_quests", True) is not False

    def poll(self):
        if self.ctl.current_zone():
            self.book.poll()
        elif self.book.raw:
            self.book.on_raw({"ok": False, "code": "no_client"})

    def on_raw(self, raw: dict):
        """A backend read (normally delivered to the book through the controller signal)."""
        self.book.on_raw(raw)

    def refresh(self):
        raw = self.book.raw
        if not raw.get("ok"):
            self.result, self.counts, self.names, self.zone, self.code = {"status": qp.NO_CLIENT}, None, {}, "", \
                "no_client"
        else:
            self.code = "ok"
            self.zone = str(raw.get("zone", ""))
            if raw != self._last_raw or self.result.get("status") == qp.NO_CLIENT:   # same read: storyline kept
                self.result = qp.compute(self.data, self.zone, raw.get("tracked"), raw.get("active"),
                                         i18n.get_language(), True)
            self.counts = self.book.counts(self.zone)        # always: a manual tick changes the done counts
            self.names = dict(raw.get("names") or {})
        self._last_raw = dict(raw)
        self._render()

    # ---- text ----
    def world_name(self) -> str:
        c = self.counts or {}
        if c.get("world"):
            names = (self.catalog.worlds.get(c["world"]) or {}).get("names") or {}
            if names.get(QC.lang_of(i18n.get_language())):
                return names[QC.lang_of(i18n.get_language())]
        return self.names.get("world") or QC.readable_world(QC.world_dir(self.zone))

    def parent_zone_name(self) -> str:
        """The catalog zone the quest counters refer to (an interior counts with its parent zone)."""
        c = self.counts or {}
        if c.get("world") and c.get("zone_key"):
            z = ((self.catalog.worlds.get(c["world"]) or {}).get("zones") or {}).get(c["zone_key"]) or {}
            if (z.get("names") or {}).get(QC.lang_of(i18n.get_language())):
                return QC.zone_label(self.catalog, c["world"], c["zone_key"], i18n.get_language())
        if self.names.get("zone"):
            return self.names["zone"]
        return QC.readable_zone(c.get("zone_dir") or self.zone)

    def sub_zone_name(self) -> str:
        """v1.3.0: the interior / sub-zone the client really is in ('' when it is the counted zone itself)."""
        return QC.sub_zone(self.zone, (self.counts or {}).get("zone_dir") or "", self.names.get("sub"))

    def zone_name(self) -> str:
        """`Dark Water Trench (Skall of War)` inside an interior, else the counted zone: the counters stay those of
        the parent zone, the place shown is where the client is."""
        return QC.zone_with_sub(self.parent_zone_name(), self.sub_zone_name())

    def overlay_text(self) -> str:
        """The `World · Zone  ·  Z d/t  ·  W d/t` part ('' without a hooked client)."""
        if not self.zone or self.counts is None:
            return ""
        return QC.overlay_text(self.counts, self.world_name(), self.zone_name(), self.show_counts(), labels())

    def _render(self, *_):
        r = self.result
        dash = "—"
        main = ""
        overlay = self.overlay_text()
        c = self.counts or {}
        if r.get("status") == qp.MATCHED:
            n = lambda k: dash if r.get(k) is None else str(r[k])
            main = str(t("qp.badge", zq=n("zone_quests_left"), wq=n("world_quests_left"), wz=n("world_zones_left")))
        self._full = "   |   ".join(p for p in (main, overlay) if p)
        if main:
            self._compact = f"{n('zone_quests_left')} · {n('world_quests_left')} · {n('world_zones_left')}"
        elif overlay and self.show_counts() and c.get("world"):
            self._compact = QC.compact_text(c, labels())
        else:
            self._compact = overlay                      # `World · Zone` is already the short form
        self.setToolTip(self._tooltip())
        self._fit()

    def _tooltip(self) -> str:
        if not self.zone:
            return str(t("qp.tip_none"))
        c = self.counts or {}
        lines = [str(t("qp.tip_where", world=self.world_name(), zone=self.zone_name(), path=self.zone))]
        if not c.get("world"):
            lines.append(str(t("qp.tip_no_catalog")))
        else:
            code, zk = c["world"], c.get("zone_key") or ""
            q = lambda v: "?" if v is None else v
            lines.append(str(t("qp.tip_zone_line", done=q(c.get("zone_done")), total=q(c.get("zone_total")),
                               main=q(self.catalog.totals(code, zk, "main") if zk else None),
                               side=q(self.catalog.totals(code, zk, "side") if zk else None))))
            lines.append(str(t("qp.tip_world_line", done=q(c.get("world_done")), total=q(c.get("world_total")),
                               main=q(self.catalog.totals(code, None, "main")),
                               side=q(self.catalog.totals(code, None, "side")))))
            lines.append(str(t("qp.tip_active", world=c.get("world_active", 0), zone=c.get("zone_active", 0))))
            lines.append(str(t("qp.tip_counts", zd=q(c.get("zone_done")), zt=q(c.get("zone_total")),
                               wd=q(c.get("world_done")), wt=q(c.get("world_total")))))
            sub = self.sub_zone_name()
            if sub:
                lines.append(str(t("qp.tip_sub", sub=sub, zone=self.parent_zone_name())))
            if not zk:
                lines.append(str(t("qp.tip_zone_unknown")))
            if c.get("world_done") is None:
                lines.append(str(t("qp.tip_done_unknown")))
            elif c.get("source") == "storyline":                 # v1.2.3: where 'done' comes from
                lines.append(str(t("qp.tip_source_story")))
            elif c.get("source") == "tracked":
                lines.append(str(t("qp.tip_source_tracked")))
            lines.append(str(t("qp.tip_scope_v2")))
        if self.result.get("status") == qp.MATCHED:
            lines.append(str(t("qp.tip_main", quest=self.result.get("quest") or "—")))
        return "\n".join(lines)

    def _fit(self):
        fm = QFontMetrics(self.label.font())
        w = self.label.width()
        if fm.horizontalAdvance(self._full) <= w or w <= 1:
            text = self._full
        elif fm.horizontalAdvance(self._compact) <= w:
            text = self._compact
        else:
            text = fm.elidedText(self._compact, Qt.TextElideMode.ElideRight, w)
        self.label.setText(text)
        self.text_changed.emit(self._full)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def showEvent(self, e):
        super().showEvent(e)
        self.poll()
