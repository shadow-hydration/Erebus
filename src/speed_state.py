"""Speedhack bookkeeping for several clients: which clients get the multiplier, what each client's TRUE speed is
(mount bonus included) and a revert that only touches values this tool wrote. Pure logic over `client_object` reads/writes."""
from __future__ import annotations

from src import targets as tgt

ACTIVE = "active"
RAW_MIN, RAW_MAX = -100, 2000          # plausible game-owned raw speed (a mount is about +40..+50)


def speed_targets(clients, key, foreground, keys_of) -> list:
    """Clients the speedhack applies to. 'all' (default / unset / unknown) = every client; 'active' = the focused one
    (else the first); anything else = the client whose character / slot label matches (vanished key -> all)."""
    clients = list(clients)
    key = str(key or tgt.ALL).strip().lower()
    if not clients or key == tgt.ALL:
        return clients
    if key == ACTIVE:
        return [foreground] if foreground in clients else clients[:1]
    return [c for c in clients if key in keys_of(c)] or clients


def plausible(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and RAW_MIN <= v <= RAW_MAX


class SpeedState:
    def __init__(self, originals: dict | None = None, pid=lambda c: c.process_id):
        self.originals = originals if originals is not None else {}     # pid -> game-owned raw speed
        self.written: dict = {}                                         # pid -> raw values this tool wrote
        self._pid = pid

    def observe(self, pid, cur) -> None:
        """A value read from the game that is not one of ours is the game's own speed: remember it (never 0 from a
        failed read, never a speedhacked value)."""
        if cur is None or cur in self.written.get(pid, ()):
            return
        if plausible(cur):
            self.originals[pid] = cur

    async def capture(self, client) -> None:
        try:
            self.observe(self._pid(client), await client.client_object.speed_multiplier())
        except Exception:
            pass

    async def tick(self, clients, targets, raw: int, ready=None, on_error=None) -> None:
        """One pass: targets get `raw`; every other client gets its game speed back (only if we had changed it)."""
        for c in list(clients):
            pid = self._pid(c)
            try:
                if ready is not None and not await ready(c):
                    continue
                cur = await c.client_object.speed_multiplier()
                self.observe(pid, cur)
                if c in targets:
                    if cur != raw:
                        await c.client_object.write_speed_multiplier(raw)
                        self.written.setdefault(pid, set()).add(raw)
                else:
                    await self._revert(c, pid, cur)
            except Exception as e:
                if on_error:
                    on_error(c, e)

    async def _revert(self, c, pid, cur) -> None:
        if cur in self.written.get(pid, ()):
            orig = self.originals.get(pid)
            if orig is not None and orig != cur:
                await c.client_object.write_speed_multiplier(orig)
            self.written.pop(pid, None)

    async def restore_all(self, clients, on_error=None) -> None:
        for c in list(clients):
            pid = self._pid(c)
            try:
                await self._revert(c, pid, await c.client_object.speed_multiplier())
            except Exception as e:
                if on_error:
                    on_error(c, e)
