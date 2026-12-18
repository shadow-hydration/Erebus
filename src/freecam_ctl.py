"""Freecam toggle state machine (GUI switch + F1 hotkey share it).

Target resolution: focused Wizard101 window -> last client that had focus -> first hooked client. The GUI switch is
clicked while erebus (not Wizard101) has the focus, so "no focused client" must never end in a silent return.
Every outcome (ON / OFF / blocked / failed / timeout / busy) is logged and the GUI switch is always re-synced."""
from __future__ import annotations

import asyncio

from loguru import logger

STATE_TIMEOUT = 5.0
ENABLE_TIMEOUT = 30.0
DISABLE_TIMEOUT = 10.0


class FreecamController:
    def __init__(self, *, clients, focused, free_state, enable, disable, notify,
                 state_timeout: float = STATE_TIMEOUT, enable_timeout: float = ENABLE_TIMEOUT,
                 disable_timeout: float = DISABLE_TIMEOUT):
        self._clients, self._focused = clients, focused          # callables: () -> list / focused client or None
        self._free_state, self._enable, self._disable, self._notify = free_state, enable, disable, notify
        self.state_timeout, self.enable_timeout, self.disable_timeout = state_timeout, enable_timeout, disable_timeout
        self.on = False
        self.client = None                                         # client freecam currently runs on
        self.last_active = None                                    # last Wizard101 client that had the focus
        self._follow_task = None
        self._busy = False

    # ---- target ----
    @staticmethod
    def name(c) -> str:
        return str(getattr(c, "title", None) or getattr(c, "name", None) or c)

    def note_active(self, client=None):
        """Remember the focused client (called from the foreground-assignment loop)."""
        c = client if client is not None else self._focused()
        if c is not None:
            self.last_active = c

    def resolve_target(self):
        clients = list(self._clients())
        fg = self._focused()
        if fg is not None and fg in clients:
            return fg
        if self.last_active is not None and self.last_active in clients:
            return self.last_active
        return clients[0] if clients else None

    # ---- guarded memory ops ----
    async def _guard(self, label: str, coro, timeout: float, default=False):
        try:
            return await asyncio.wait_for(coro, timeout)
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError:
            logger.error(f"[freecam] {label} timed out after {timeout:.0f}s")
        except Exception:
            logger.exception(f"[freecam] {label} failed")
        return default

    async def _off(self, c):
        await self._guard(f"restore camera on {self.name(c)}", self._disable(c), self.disable_timeout)

    # ---- follow active window ----
    async def _follow_loop(self):
        try:
            while self.on:
                await asyncio.sleep(0.15)
                target = self._focused()
                if target is None or target is self.client or target not in list(self._clients()):
                    continue
                old, self.client = self.client, target
                self.last_active = target
                logger.info(f"[freecam] following active window -> {self.name(target)}")
                if old is not None:
                    await self._off(old)
                if not await self._guard(f"enable on {self.name(target)}", self._enable(target), self.enable_timeout):
                    self.on, self.client = False, None
                    logger.warning(f"[freecam] OFF (could not follow to {self.name(target)})")
                    self._notify(False)
                    return
        except asyncio.CancelledError:
            pass

    # ---- the toggle ----
    async def toggle(self, source: str = "gui") -> bool:
        """-> new state. Never raises, never returns silently."""
        target = None
        try:
            target = self.resolve_target()
            logger.info(f"[freecam] toggle requested (client={self.name(target) if target else None}, "
                        f"current_on={self.on}, source={source})")
            if self._busy:
                logger.warning("[freecam] toggle ignored: previous toggle still running")
                self._notify(self.on)
                return self.on
            self._busy = True
            try:
                if self.on:
                    return await self._turn_off(target)
                return await self._turn_on(target)
            finally:
                self._busy = False
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("[freecam] toggle crashed")
            self._notify(self.on)
            return self.on

    async def _turn_off(self, target) -> bool:
        self.on = False
        if self._follow_task is not None and self._follow_task is not asyncio.current_task():
            self._follow_task.cancel()
        self._follow_task = None
        for c in {x for x in (self.client, target) if x is not None}:
            await self._off(c)
        name = self.name(self.client or target) if (self.client or target) else "?"
        self.client = None
        logger.info(f"[freecam] OFF on {name}")
        self._notify(False)
        return False

    async def _turn_on(self, target) -> bool:
        if target is None:
            logger.warning("[freecam] no hooked Wizard101 client to run on")
            self._notify(False)
            return False
        loading = combat = dialogue = False
        st = await self._guard(f"state check on {self.name(target)}", self._free_state(target), self.state_timeout, None)
        if st is not None:
            loading, combat, dialogue = st
        if combat:
            logger.debug(f"[freecam] combat on {self.name(target)}: allowed (camera only, cards and targets stay clickable)")
        if loading or dialogue:                          # combat no longer blocks: the arena view is meant for duels
            logger.info(f"[freecam] blocked on {target.title}: loading={loading} combat={combat} dialogue={dialogue}")
            self._notify(False)
            return False
        ok = await self._guard(f"enable on {self.name(target)}", self._enable(target), self.enable_timeout)
        if not ok:
            logger.warning(f"[freecam] OFF: could not enable on {self.name(target)}")
            await self._off(target)                                 # leave the camera / movement as it was
            self._notify(False)
            return False
        self.on, self.client = True, target
        self.last_active = target
        self._follow_task = asyncio.create_task(self._follow_loop())
        logger.info(f"[freecam] ON on {self.name(target)}")
        self._notify(True)
        return True
