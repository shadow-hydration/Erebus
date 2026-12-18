"""Quest progress text of the top bar (left part of the window header) and of the in-game HUD.

v1.1.1: `<World> done/total  ·  <Zone> done/total` side-quest counters (src.quest_counts, data/quest_catalog.json from
the game's own badge templates). The client keeps no list of completed quests, so `done` shows `?`; a zone whose
quests cannot be attributed shows `?` as total. `hud_show_quests` off -> just `World · Zone`. Mainline storyline
counts (src.quest_progress, data/mainline_progress.json) are still shown in front when that data exists."""
from __future__ import annotations

from PyQt6.QtCore import QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QFontMetrics
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy

from src import i18n, quest_counts as QC, quest_progress as qp
from src.i18n import t

POLL_MS = 5000          # backend answers from cache unless the zone or tracked quest changed (or after 30 s)


class QuestProgressBadge(QFrame):
    text_changed = pyqtSignal(str)        # text currently shown (the HUD repeats it while the window is hidden)

    def __init__(self, ctl, data: qp.ProgressData | None = None, poll_ms: int = POLL_MS,
                 catalog: QC.Catalog | None = None):
        super().__init__()
        self.setObjectName("QuestBadge")
        self.ctl = ctl
        self.data = data if data is not None else qp.ProgressData.load()
        self.catalog = catalog if catalog is not None else QC.Catalog.load()
        self.result: dict = {"status": qp.NO_CLIENT}
        self.counts: dict | None = None
        self.names: dict = {}
        self.zone = ""
        self.code = "no_client"
        self._raw: dict = {}
        self._full = self._compact = ""
        lay = QHBoxLayout(self); lay.setContentsMargins(10, 2, 10, 2)
        self.label = QLabel(); self.label.setObjectName("Muted")
        self.label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        lay.addWidget(self.label)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(80)
        ctl.quest_progress_changed.connect(self.on_raw)
        ctl.client_status_changed.connect(self.poll)
        ctl.settings_changed.connect(lambda ch: self._render() if "hud_show_quests" in ch else None)
        i18n.on_change(self._render)
        self._timer = QTimer(self); self._timer.timeout.connect(self.poll); self._timer.start(poll_ms)
        self._render()

    def show_counts(self) -> bool:
        return self.ctl.setting("hud_show_quests", True) is not False

    def poll(self):
        if self.isVisible() and self.ctl.current_zone():
            self.ctl.request_quest_progress()
        elif not self.ctl.current_zone() and self.result.get("status") != qp.NO_CLIENT:
            self.on_raw({"ok": False, "code": "no_client"})

    def on_raw(self, raw: dict):
        if raw == self._raw:
            return                                   # unchanged: no recompute / repaint
        if not raw.get("ok") and raw.get("code") == "not_ready" and self._raw.get("ok"):
            return                                   # hooks restarting: keep the last good text, no flicker
        self._raw = dict(raw)
        self.code = str(raw.get("code") or ("ok" if raw.get("ok") else "no_client"))
        if not raw.get("ok"):
            self.result, self.counts, self.names, self.zone = {"status": qp.NO_CLIENT}, None, {}, ""
        else:
            self.zone = str(raw.get("zone", ""))
            self.result = qp.compute(self.data, self.zone, raw.get("tracked"), raw.get("active"),
                                     i18n.get_language(), True)
            keys = [str(a.get("key") or "") for a in raw.get("active") or [] if isinstance(a, dict)]
            self.counts = QC.counts(self.catalog, self.zone, keys)
            self.names = dict(raw.get("names") or {})
        self._render()

    # ---- text ----
    def world_name(self) -> str:
        return self.names.get("world") or QC.readable_world(QC.world_dir(self.zone))

    def zone_name(self) -> str:
        if self.names.get("zone"):
            return self.names["zone"]
        c = self.counts or {}
        return QC.readable_zone(c.get("zone_dir") or self.zone)

    def overlay_text(self) -> str:
        """The `World d/t · Zone d/t` part ('' without a hooked client)."""
        if not self.zone or self.counts is None:
            return ""
        return QC.overlay_text(self.counts, self.world_name(), self.zone_name(), self.show_counts())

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
            self._compact = f"{self.world_name()} {QC.fmt_pair(c.get('world_done'), c.get('world_total'))}"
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
            wt, zt = c.get("world_total"), c.get("zone_total")
            lines.append(str(t("qp.tip_world_total", n="?" if wt is None else wt, badge=", ".join(c.get("badges") or []))))
            lines.append(str(t("qp.tip_zone_total", n="?" if zt is None else zt)))
            lines.append(str(t("qp.tip_active", world=c.get("world_active", 0), zone=c.get("zone_active", 0))))
            lines.append(str(t("qp.tip_done_unknown")))
            lines.append(str(t("qp.tip_scope")))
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
