"""Sync sigil exit (v1.1.3): when one hooked client walks off a dungeon sigil during the join countdown, every other
hooked client still counting on that sigil leaves it too (teleported next to the one that left).

Countdown detection (read only): the IT client shows the sigil countdown in the `MinigameTimer` window
(`_Shared-WorldData.wad: GUI/MinigameTimer.gui`: children `timerWindow` / `timeleft` / `countdownToTeleport`, background
`Background_Waiting_Players`, label GUI_00000698 = "Conto alla rovescia" / "Countdown To Join"). The window is created on
demand under the WorldView, so "counting" = a window named `MinigameTimer` that is effectively visible (it and every
ancestor carry the visible flag). Absent / hidden = not counting.

`SigilExitSync` is pure (no game access, unit tested); `SigilExitRunner` polls the clients with injected callables.

No false positive when the countdown reaches 0 and the group enters the dungeon:
  * a client only counts as "left" when, with is_loading False and in the zone where it was counting, it lost the
    countdown AND moved at least EXIT_MIN_MOVE away from where it stood when the countdown started, for CONFIRM_TICKS
    consecutive polls;
  * at least one other client must still be counting on that sigil (at 0 everybody loses it together);
  * any tracked client loading or changing zone clears the whole group (that is the dungeon entry);
  * after a trigger, a COOLDOWN_S window plus a per-client "expected exit" mark keep the clients we moved (and the
    countdown they lose) from re-triggering anything."""
from __future__ import annotations

import asyncio
import math
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

SIGIL_TIMER_WINDOW = "MinigameTimer"
SIGIL_TIMER_CHILDREN = ("timerWindow", "countdownToTeleport")

TICK_S = 0.25                 # poll period while the option is on
COOLDOWN_S = 2.75             # anti-loop: no second trigger within this window
CONFIRM_TICKS = 2             # consecutive polls a client must stay off the sigil
EXIT_MIN_MOVE = 35.0          # world units away from where the countdown started
STALE_TICKS = 16              # countdown lost without moving for ~4 s: forget it (sigil cancelled / timer closed)
EXIT_SPACING = 60.0           # followers land on a small ring around the client that left
VERIFY_S = 2.0                # time the countdown has to disappear on a moved client
FALLBACK_STEP = 140.0         # second try: farther along the direction the leader walked off
FIND_EVERY_S = 5.0            # bounded UI search for a nested timer window, at most this often per client


@dataclass
class SigilObs:
    key: str
    zone: str = ""
    loading: bool = False
    countdown: bool | None = False        # None = unreadable this poll (never a trigger)
    pos: tuple[float, float, float] | None = None


def _dist2d(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def exit_targets(leader_pos: tuple, n: int, spacing: float = EXIT_SPACING) -> list[tuple[float, float, float]]:
    """Landing points for n followers on a ring around the client that left (never on top of it)."""
    from src.multi_sync import formation
    x, y, z = leader_pos
    return [(x + dx, y + dy, z) for dx, dy in formation(n, spacing)]


def fallback_target(anchor: tuple | None, leader_pos: tuple, step: float = FALLBACK_STEP) -> tuple[float, float, float]:
    """A point farther along the direction the leader walked off the sigil (straight +x when that is unknown)."""
    x, y, z = leader_pos
    if anchor is not None:
        dx, dy = x - anchor[0], y - anchor[1]
        d = math.hypot(dx, dy)
        if d > 1e-6:
            return x + dx / d * step, y + dy / d * step, z
    return x + step, y, z


class SigilExitSync:
    """Pure decision engine. Feed one observation per hooked client every poll; returns a plan
    {leader, target, anchor, zone, followers} when the others must leave the sigil now, else None."""

    def __init__(self, *, cooldown: float = COOLDOWN_S, confirm: int = CONFIRM_TICKS, min_move: float = EXIT_MIN_MOVE,
                 stale: int = STALE_TICKS):
        self.cooldown, self.confirm, self.min_move, self.stale = cooldown, max(1, int(confirm)), min_move, stale
        self.tracked: dict[str, dict] = {}       # key -> {"zone", "anchor"} while counting on a sigil
        self._pending: dict[str, int] = {}       # key -> polls seen off the sigil
        self._expected: set[str] = set()         # clients we moved: their exit is ours, never a trigger
        self.until = 0.0                          # cooldown end (monotonic)

    def reset(self):
        self.tracked.clear(); self._pending.clear(); self._expected.clear()
        self.until = 0.0

    def counting(self) -> list[str]:
        return list(self.tracked)

    def _drop(self, key: str):
        self.tracked.pop(key, None)
        self._pending.pop(key, None)

    def update(self, obs: list[SigilObs], now: float) -> dict | None:
        by = {o.key: o for o in obs}
        for k in [k for k in self.tracked if k not in by]:            # unhooked / closed
            self._drop(k)
        self._expected &= set(by)
        # the dungeon entry (or any zone change) of one counting client ends the whole group: never a trigger
        for k, st in self.tracked.items():
            o = by[k]
            if o.loading or (o.zone and st["zone"] and o.zone != st["zone"]):
                self.reset()
                return None
        for o in obs:                                                   # (re)start tracking every counting client
            if o.countdown and not o.loading and o.pos is not None:
                if o.key not in self.tracked:
                    self.tracked[o.key] = {"zone": o.zone, "anchor": tuple(o.pos)}
                self._pending.pop(o.key, None)
        plan = None
        for k in list(self.tracked):
            st, o = self.tracked[k], by[k]
            if o.countdown is None or o.countdown:
                continue                                                # unreadable this poll / still counting
            if k in self._expected or now < self.until:
                self._expected.discard(k)                               # our own move (or cooling down): forget it
                self._drop(k)
                continue
            n = self._pending.get(k, 0) + 1
            self._pending[k] = n
            moved = o.pos is not None and _dist2d(o.pos, st["anchor"]) >= self.min_move
            if not moved:
                if n >= self.stale:
                    self._drop(k)
                continue
            if n < self.confirm:
                continue
            others = [ok for ok, ost in self.tracked.items()
                      if ok != k and by[ok].countdown and not by[ok].loading and ost["zone"] == st["zone"]]
            self._drop(k)
            if others and plan is None:
                plan = {"leader": k, "target": tuple(o.pos), "anchor": st["anchor"], "zone": st["zone"],
                        "followers": others}
        if plan is not None:
            self.until = now + self.cooldown
            self._expected |= set(plan["followers"])
        return plan


# ---------------------------------------------------------------- game reads (read only)
async def _visible_timer(win) -> bool:
    from src.erebus_core.memory.resolve import effective_visible
    try:
        return await win.name() == SIGIL_TIMER_WINDOW and bool(await effective_visible(win))
    except Exception:
        return False


class CountdownReader:
    """`await reader(client)` -> True while the sigil countdown window is shown, False when not, None when unreadable.
    Looks at the WorldView / root children every poll; a bounded search of the tree for a nested timer runs at most every
    FIND_EVERY_S per client (the window is created on demand), its result cached by address."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._found: dict[int, Any] = {}
        self._last_find: dict[int, float] = {}

    async def __call__(self, client) -> bool | None:
        pid = id(client)
        cached = self._found.get(pid)
        if cached is not None:
            try:
                if await cached.name() == SIGIL_TIMER_WINDOW:
                    return await _visible_timer(cached)
            except Exception:
                pass
            self._found.pop(pid, None)
        parents, readable = [], False
        try:
            parents.append(await client.get_world_view_window())
        except Exception:
            pass
        parents.append(client.root_window)
        for parent in parents:
            try:
                kids = await parent.children()
            except Exception:
                continue
            readable = True
            for k in kids:
                try:
                    if await k.name() == SIGIL_TIMER_WINDOW:
                        self._found[pid] = k
                        return await _visible_timer(k)
                except Exception:
                    continue
        now = self._clock()
        if readable and now - self._last_find.get(pid, -1e9) >= FIND_EVERY_S:
            self._last_find[pid] = now
            try:
                from src.erebus_core.ui_tree import UITree
                w = await asyncio.wait_for(UITree(client).find(SIGIL_TIMER_WINDOW, budget=900), 1.5)
            except Exception:
                w = None
            if w is not None:
                self._found[pid] = w
                return await _visible_timer(w)
        return False if readable else None


async def read_obs(client, key: str, countdown: Callable[[Any], Awaitable[bool | None]]) -> SigilObs:
    """One observation. Anything unreadable stays on the safe side (loading / countdown unknown = no trigger)."""
    try:
        loading = bool(await asyncio.wait_for(client.is_loading(), 1.0))
    except Exception:
        loading = True
    try:
        zone = await asyncio.wait_for(client.zone_name(), 1.0) or ""
    except Exception:
        zone = ""
    cd, pos = None, None
    if not loading:
        try:
            cd = await asyncio.wait_for(countdown(client), 2.0)
        except Exception:
            cd = None
        try:
            p = await asyncio.wait_for(client.body.position(), 1.0)
            pos = (float(p.x), float(p.y), float(p.z))
            if not all(math.isfinite(v) and abs(v) < 1e6 for v in pos):
                pos = None
        except Exception:
            pos = None
    return SigilObs(key, zone, loading, cd, pos)


# ---------------------------------------------------------------- runner
class SigilExitRunner:
    def __init__(self, *, get_clients: Callable[[], list], teleport: Callable[[Any, tuple], Awaitable[None]],
                 notify: Callable[[dict], None], log: Callable[[str, str], None] = lambda lvl, msg: None,
                 countdown: Callable[[Any], Awaitable[bool | None]] | None = None,
                 key_of: Callable[[Any], str] | None = None, engine: SigilExitSync | None = None,
                 tick: float = TICK_S, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                 clock: Callable[[], float] = time.monotonic, verify_s: float = VERIFY_S):
        from src.multi_sync import client_key
        self._clients, self._teleport, self._notify, self._log = get_clients, teleport, notify, log
        self._countdown = countdown or CountdownReader(clock)
        self._key = key_of or client_key
        self.engine = engine or SigilExitSync()
        self.tick_s, self._sleep, self._clock, self.verify_s = tick, sleep, clock, verify_s
        self.enabled = False
        self.task: asyncio.Task | None = None
        self.last_plan: dict | None = None

    def set_enabled(self, on: bool) -> bool:
        on = bool(on)
        if on == self.enabled and (not on or (self.task is not None and not self.task.done())):
            return on
        self.enabled = on
        self.engine.reset()
        if on:
            if self.task is None or self.task.done():
                self.task = asyncio.ensure_future(self._loop())
        elif self.task is not None:
            self.task.cancel()
            self.task = None
        self._notify({"action": "sigil_exit", "state": "on" if on else "off"})
        self._log("info", f"[sigil-sync] {'ON' if on else 'OFF'}")
        return on

    async def observe(self) -> list[SigilObs]:
        clients = list(self._clients() or [])
        return list(await asyncio.gather(*(read_obs(c, self._key(c), self._countdown) for c in clients)))

    async def tick_once(self) -> dict | None:
        clients = list(self._clients() or [])
        if len(clients) < 2:
            self.engine.reset()
            return None
        obs = await self.observe()
        plan = self.engine.update(obs, self._clock())
        if plan is not None:
            await self.execute(plan, {self._key(c): c for c in clients})
        return plan

    async def execute(self, plan: dict, by_key: dict):
        self.last_plan = plan
        followers = [by_key[k] for k in plan["followers"] if k in by_key]
        self._log("info", f"[sigil-sync] {plan['leader']} left the sigil: moving {len(followers)} client(s) off it")
        for c, xyz in zip(followers, exit_targets(plan["target"], len(followers))):
            try:
                await self._teleport(c, xyz)
            except Exception as e:
                self._log("warn", f"[sigil-sync] teleport {self._key(c)}: {type(e).__name__}: {e}")
        still = await self._still_counting(followers)
        if still:                                    # clean fallback: one more step away from the sigil
            far = fallback_target(plan.get("anchor"), plan["target"])
            for c, xyz in zip(still, exit_targets(far, len(still))):
                try:
                    await self._teleport(c, xyz)
                except Exception as e:
                    self._log("warn", f"[sigil-sync] fallback {self._key(c)}: {type(e).__name__}: {e}")
            still = await self._still_counting(still)
        if still:
            self._log("warn", f"[sigil-sync] countdown still shown on: {', '.join(self._key(c) for c in still)}")
        self._notify({"action": "sigil_exit", "state": "done", "leader": plan["leader"],
                      "moved": len(followers) - len(still), "total": len(followers)})

    async def _still_counting(self, clients: list) -> list:
        waited, left = 0.0, list(clients)
        while left and waited < self.verify_s:
            await self._sleep(self.tick_s)
            waited += self.tick_s
            nxt = []
            for c in left:
                try:
                    if await self._countdown(c):
                        nxt.append(c)
                except Exception:
                    pass
            left = nxt
        return left

    async def _loop(self):
        try:
            while self.enabled:
                try:
                    await self.tick_once()
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    self._log("debug", f"[sigil-sync] tick: {type(e).__name__}: {e}")
                await self._sleep(self.tick_s)
        except asyncio.CancelledError:
            pass

    def stop(self):
        if self.task is not None:
            self.task.cancel()
            self.task = None
        self.enabled = False
