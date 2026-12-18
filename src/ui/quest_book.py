"""Quest book service (v1.2.1): one per controller, shared by the header badge, the HUD and the Quests page.

Polls the backend's quest log read every POLL_MS while a client reports a zone (also while the Erebus window is
hidden, so completions are detected during play), feeds each read to the local tracker (src.quest_tracker) and
emits `changed` after every read / manual edit. `completed` carries the lang keys just auto-marked done."""
from __future__ import annotations

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from src import quest_counts as QC, quest_tracker as QT

POLL_MS = 5000


class QuestBook(QObject):
    changed = pyqtSignal()
    completed = pyqtSignal(list)

    def __init__(self, ctl, tracker: QT.QuestTracker | None = None, catalog: QC.Catalog | None = None,
                 poll_ms: int = POLL_MS):
        super().__init__()
        self.ctl = ctl
        self.catalog = catalog if catalog is not None else (tracker.catalog if tracker else QC.Catalog.load())
        self.tracker = tracker if tracker is not None else QT.QuestTracker(catalog=self.catalog)
        self.raw: dict = {}
        self.char_key = ""
        self.char_name = ""
        ctl.quest_progress_changed.connect(self.on_raw)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.poll)
        if poll_ms > 0:
            self._timer.start(poll_ms)

    def poll(self):
        if self.ctl.current_zone():
            self.ctl.request_quest_progress()

    def on_raw(self, raw: dict):
        if not raw.get("ok"):
            if raw.get("code") == "no_client" and self.raw:
                self.raw = {}
                self.changed.emit()
            return
        self.raw = dict(raw)
        name = str(raw.get("character") or "")
        key = QT.char_key(raw.get("character_id"), name)
        if key:
            self.char_key, self.char_name = key, name or self.char_name
        done = self.tracker.observe(key, name, str(raw.get("zone") or ""), list(raw.get("active") or []))
        if done:
            self.completed.emit(done)
        self.changed.emit()

    # ---- reads ----
    def zone(self) -> str:
        return str(self.raw.get("zone") or "")

    def active_keys(self) -> list[str]:
        return [str(a.get("key")) for a in self.raw.get("active") or [] if isinstance(a, dict) and a.get("key")]

    def view(self, key: str | None = None) -> QT.CharacterView | None:
        return self.tracker.view(key if key is not None else self.char_key)

    def counts(self, zone_path: str | None = None, scope: str = "all") -> dict:
        zp = self.zone() if zone_path is None else zone_path
        return QC.counts(self.catalog, zp, self.active_keys(), self.view(), scope)

    # ---- manual edits (always for one character) ----
    def set_done(self, key: str, code: str, entries: list[str], done: bool):
        self.tracker.set_done(key, code, entries, done)
        self.changed.emit()

    def mark_zone(self, key: str, code: str, zone: str, done: bool, scope: str = "all"):
        self.tracker.mark_zone(key, code, zone, done, scope)
        self.changed.emit()

    def unlearn(self, key: str, lang_key: str):
        self.tracker.unlearn(key, lang_key)
        self.changed.emit()
