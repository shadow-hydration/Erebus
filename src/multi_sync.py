"""Multi-client sync bar: one-click actions over every hooked client, led by the selected (leader) client.

  * Follow Leader     - periodic: followers in the leader's zone teleport next to it when they drift away; followers
                        in another zone travel to the leader's zone (navigator), one trip at a time per client.
  * Sync Teleport     - one shot of the same, for everybody now.
  * Mass Interact (X) - X on every client (same key path as the mass X hotkey).
  * Potion / Mana     - HP / mana / potion report; optionally drinks where the auto-potion rule says so.
  * Staggered Join    - followers enter the leader's duel circle one by one in the chosen order, each waiting until
                        it is in the duel (or a timeout) before the next goes: that order decides the slots.

Planning is pure (`follow_plan`, `potion_status`, `join_order`, `formation`); `MultiSync` runs it on the backend loop
with injected callables, so it is testable with fake clients. Nothing runs while the leader is loading, and no
follower is moved while it is in combat."""
from __future__ import annotations

import asyncio
import math
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

FOLLOW_INTERVAL = 1.5          # s between follow checks
FOLLOW_DISTANCE = 600.0        # world units a follower may drift before it is pulled back
FORMATION_SPACING = 90.0       # followers land on a small ring around the leader, never on top of each other
JOIN_DELAY = 1.2               # s between two staggered joins
JOIN_TIMEOUT = 8.0             # s a follower may take to enter the duel
POTION_HP = 0.55               # same rule as the auto-potion module
POTION_MANA_FRACTION = 0.23
POTION_MANA_MIN = 16


# ---------------------------------------------------------------- pure planning
def formation(n: int, spacing: float = FORMATION_SPACING) -> list[tuple[float, float]]:
    """(dx, dy) for n followers on a ring around the leader (radius grows every 6)."""
    out = []
    for i in range(n):
        ring, slot = divmod(i, 6)
        per = min(6, n - ring * 6)
        a = 2 * math.pi * slot / max(per, 1) + (math.pi / 6 if ring % 2 else 0.0)
        r = spacing * (ring + 1)
        out.append((r * math.cos(a), r * math.sin(a)))
    return out


@dataclass
class ClientState:
    key: str
    zone: str
    pos: tuple[float, float, float] | None
    in_combat: bool = False
    loading: bool = False
    yaw: float | None = None          # v1.2.0: leader facing for the shaped formations (None = unreadable -> 0)


def follow_plan(leader: ClientState, followers: list[ClientState], *, threshold: float = FOLLOW_DISTANCE,
                force: bool = False, spacing: float = FORMATION_SPACING, kind: str = "stack",
                t: float = 0.0) -> list[tuple[str, str, Any]]:
    """[(key, action, arg)] with action: teleport (arg xyz) | travel (arg zone) | stay (arg reason).
    v1.2.0: `kind` picks the formation (src.formations); 'stack' is the classic ring, unchanged."""
    from src import formations as F
    if leader.loading or leader.pos is None or not leader.zone:
        return [(f.key, "stay", "leader_unavailable") for f in followers]
    targets = F.slots(kind, leader.pos, len(followers), leader.yaw, spacing, t)
    plan = []
    for f, slot in zip(followers, targets):
        if f.loading:
            plan.append((f.key, "stay", "loading"))
        elif f.in_combat:
            plan.append((f.key, "stay", "in_combat"))
        elif f.zone != leader.zone:
            plan.append((f.key, "travel", leader.zone))
        elif f.pos is None:
            plan.append((f.key, "stay", "no_position"))
        elif force or F.needs_move(kind, f.pos, slot, leader.pos, threshold=threshold):
            plan.append((f.key, "teleport", slot))
        else:
            plan.append((f.key, "stay", "close"))
    return plan


def potion_status(hp: int, max_hp: int, mana: int, max_mana: int, level: int, potions: float,
                  minimum_mana: int = POTION_MANA_MIN) -> dict:
    """Auto-potion rule (src.utils.is_potion_needed) as data: {hp_pct, mana_pct, potions, needs, can_drink}."""
    minimum = min(minimum_mana, level) if level else minimum_mana
    needs = bool(max_hp) and (mana < int(POTION_MANA_FRACTION * max_mana) + minimum or hp / max_hp < POTION_HP)
    return {"hp": hp, "max_hp": max_hp, "mana": mana, "max_mana": max_mana,
            "hp_pct": round(100 * hp / max_hp) if max_hp else 0, "mana_pct": round(100 * mana / max_mana) if max_mana else 0,
            "potions": float(potions or 0), "needs": needs, "can_drink": needs and (potions or 0) >= 1.0}


def join_order(keys: list[str], leader: str, order: list[str] | None = None) -> list[str]:
    """Followers in the requested order (unknown names ignored, missing ones appended), leader excluded."""
    rest = [k for k in keys if k != leader]
    picked = [k for k in (order or []) if k in rest]
    return picked + [k for k in rest if k not in picked]


# ---------------------------------------------------------------- runner
def client_key(c) -> str:
    return str(getattr(c, "title", None) or getattr(c, "process_id", None) or id(c))


class MultiSync:
    def __init__(self, *, get_clients: Callable[[], list], get_leader: Callable[[], Any],
                 notify: Callable[[dict], None], log: Callable[[str, str], None],
                 teleport: Callable[[Any, tuple], Awaitable[None]], travel: Callable[[Any, str], Awaitable[None]],
                 press_x: Callable[[list], Awaitable[None]], drink: Callable[[Any], Awaitable[None]],
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                 clock: Callable[[], float] | None = None):
        import time as _time
        self._clients, self._leader, self._notify, self._log = get_clients, get_leader, notify, log
        self._teleport, self._travel, self._press_x, self._drink, self._sleep = teleport, travel, press_x, drink, sleep
        self._clock = clock or _time.monotonic
        self.formation = "stack"                   # v1.2.0: Sync Bar formation (src.formations)
        self.spacing = FORMATION_SPACING
        self.follow_task: asyncio.Task | None = None
        self._travels: dict[str, asyncio.Task] = {}
        self.join_task: asyncio.Task | None = None

    # ---- state ----
    async def state(self, c) -> ClientState:
        key = client_key(c)
        try:
            zone = await c.zone_name() or ""
        except Exception:
            zone = ""
        try:
            loading = bool(await c.is_loading())
        except Exception:
            loading = False
        try:
            combat = bool(await c.in_battle())
        except Exception:
            combat = True                          # unknown -> never move it
        pos, yaw = None, None
        if not loading:
            try:
                p = await c.body.position()
                pos = (float(p.x), float(p.y), float(p.z))
            except Exception:
                pos = None
            if pos is not None and self.formation not in ("stack", "orbit"):
                try:
                    y = float(await c.body.yaw())
                    yaw = y if math.isfinite(y) else None
                except Exception:
                    yaw = None
        return ClientState(key, zone, pos, combat, loading, yaw)

    def set_formation(self, kind=None, spacing=None) -> dict:
        """Sync Bar formation / distance (applied from the next follow tick or Sync teleport)."""
        from src import formations as F
        if kind is not None:
            self.formation = F.resolve(kind)
        if spacing is not None:
            self.spacing = F.clamp_spacing(spacing)
        self._emit("formation", "set", formation=self.formation, spacing=self.spacing)
        return {"formation": self.formation, "spacing": self.spacing}

    def _split(self):
        clients = list(self._clients() or [])
        leader = self._leader()
        if leader is None or leader not in clients:
            return None, []
        return leader, [c for c in clients if c is not leader]

    def _emit(self, action: str, state: str, **kw):
        self._notify({"action": action, "state": state, **kw})

    # ---- follow / sync teleport ----
    async def sync_once(self, *, force: bool, action: str = "teleport") -> list:
        leader, followers = self._split()
        if leader is None:
            self._emit(action, "no_client")
            return []
        ls = await self.state(leader)
        states = [await self.state(f) for f in followers]
        plan = follow_plan(ls, states, force=force, kind=self.formation, spacing=self.spacing, t=self._clock())
        by_key = {client_key(f): f for f in followers}
        for key, act, arg in plan:
            c = by_key[key]
            try:
                if act == "teleport":
                    await self._teleport(c, arg)
                elif act == "travel" and not (key in self._travels and not self._travels[key].done()):
                    self._travels[key] = asyncio.create_task(self._travel(c, arg))
            except Exception as e:
                self._log("warn", f"[sync] {act} {key}: {type(e).__name__}: {e}")
        return plan

    async def sync_teleport(self):
        plan = await self.sync_once(force=True)
        if plan:
            moved = sum(1 for _k, a, _x in plan if a in ("teleport", "travel"))
            self._emit("teleport", "done", moved=moved, total=len(plan),
                       skipped={k: x for k, a, x in plan if a == "stay"})

    def following(self) -> bool:
        return self.follow_task is not None and not self.follow_task.done()

    async def _follow_loop(self):
        try:
            while True:
                await self.sync_once(force=False, action="follow")
                from src import formations as F
                await self._sleep(F.follow_interval(self.formation, FOLLOW_INTERVAL))
        except asyncio.CancelledError:
            pass

    def toggle_follow(self) -> bool:
        if self.following():
            self.follow_task.cancel()
            self.follow_task = None
            self._emit("follow", "off")
            return False
        leader, _ = self._split()
        if leader is None:
            self._emit("follow", "no_client")
            return False
        self.follow_task = asyncio.create_task(self._follow_loop())
        self._emit("follow", "on", leader=client_key(leader))
        return True

    # ---- X / potions ----
    async def mass_interact(self):
        clients = list(self._clients() or [])
        if not clients:
            self._emit("interact", "no_client")
            return
        await self._press_x(clients)
        self._emit("interact", "done", total=len(clients))

    async def potion_check(self, drink: bool = False) -> list[dict]:
        rows = []
        for c in list(self._clients() or []):
            try:
                s = c.stats
                row = potion_status(int(await s.current_hitpoints()), int(await s.max_hitpoints()),
                                    int(await s.current_mana()), int(await s.max_mana()),
                                    int(await s.reference_level()), float(await s.potion_charge()))
            except Exception as e:
                rows.append({"client": client_key(c), "error": f"{type(e).__name__}"})
                continue
            row["client"] = client_key(c)
            row["drank"] = False
            if drink and row["can_drink"]:
                try:
                    if not await c.in_battle():
                        await self._drink(c)
                        row["drank"] = True
                except Exception as e:
                    self._log("warn", f"[sync] potion {row['client']}: {type(e).__name__}: {e}")
            rows.append(row)
        self._emit("potion", "done" if rows else "no_client", rows=rows)
        return rows

    # ---- staggered combat join ----
    async def staggered_join(self, order: list[str] | None = None, delay: float = JOIN_DELAY,
                             timeout: float = JOIN_TIMEOUT) -> list[tuple[str, str]]:
        leader, followers = self._split()
        if leader is None:
            self._emit("join", "no_client")
            return []
        ls = await self.state(leader)
        if ls.pos is None or ls.loading:
            self._emit("join", "leader_unavailable")
            return []
        by_key = {client_key(f): f for f in followers}
        seq = join_order(list(by_key), client_key(leader), order)
        result = []
        for i, key in enumerate(seq):
            c = by_key[key]
            st = await self.state(c)
            if st.in_combat:
                result.append((key, "already"))
                continue
            if st.zone != ls.zone:
                result.append((key, "other_zone"))
                continue
            self._emit("join", "running", client=key, index=i + 1, total=len(seq))
            await self._teleport(c, ls.pos)
            joined = False
            waited = 0.0
            while waited < timeout:
                await self._sleep(0.25)
                waited += 0.25
                try:
                    if await c.in_battle():
                        joined = True
                        break
                except Exception:
                    pass
            result.append((key, "joined" if joined else "timeout"))
            if i < len(seq) - 1:
                await self._sleep(delay)
        self._emit("join", "done", result=result)
        return result

    def start_join(self, order=None, delay: float = JOIN_DELAY):
        if self.join_task is not None and not self.join_task.done():
            self._emit("join", "busy")
            return
        self.join_task = asyncio.create_task(self.staggered_join(order, delay))

    def stop(self):
        for t in [self.follow_task, self.join_task, *self._travels.values()]:
            if t is not None and not t.done():
                t.cancel()
        self.follow_task = self.join_task = None
        self._travels.clear()
