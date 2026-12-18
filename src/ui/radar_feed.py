"""One radar poller shared by the Radar page and the Mini-Map overlay (v1.1.1).

Both draw from `Controller.radar_changed`; this object only decides WHEN to ask the backend: while at least one
consumer is active, every POLL_MS, a full zone rescan every FULL_SCAN_EVERY polls, never two requests in flight
(a request without a reply for REPLY_TIMEOUT_S is considered lost). No consumer -> no polling at all."""
from __future__ import annotations

import time

from PyQt6.QtCore import QObject, QTimer

POLL_MS = 250                 # snapshot request rate
FULL_SCAN_EVERY = 8           # polls between zone entity rescans (~2 s)
REPLY_TIMEOUT_S = 2.0


class RadarFeed(QObject):
    def __init__(self, ctl, poll_ms: int = POLL_MS):
        super().__init__()
        self.ctl = ctl
        self._users: set[str] = set()
        self._polls = 0
        self._pending_since = 0.0
        self._timer = QTimer(self); self._timer.setInterval(poll_ms); self._timer.timeout.connect(self.tick)
        ctl.radar_changed.connect(self._on_reply)

    @property
    def users(self) -> frozenset:
        return frozenset(self._users)

    def active(self) -> bool:
        return self._timer.isActive()

    def acquire(self, who: str):
        first = not self._users
        self._users.add(who)
        if first:
            self._polls = 0                       # the first request after an idle period is a full scan
            self._pending_since = 0.0
            self._timer.start()
            self.tick()

    def release(self, who: str):
        self._users.discard(who)
        if not self._users:
            self._timer.stop()

    def tick(self):
        now = time.monotonic()
        if self._pending_since and now - self._pending_since < REPLY_TIMEOUT_S:
            return
        full = self._polls % FULL_SCAN_EVERY == 0
        self._polls += 1
        self._pending_since = now
        self.ctl.request_radar(full)

    def _on_reply(self, _snap):
        self._pending_since = 0.0
