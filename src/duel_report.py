"""Post-Duel Report & DPS meter (v1.2.0).

What is measured (real game values only, nothing estimated):
  * every participant's HP, max HP and pips, read about twice a second during the duel (`DuelTracker`);
  * damage TAKEN = the sum of HP drops, HEALING received = the sum of HP rises (a poll where the max HP itself changes
    is skipped), biggest single drop taken, KO (HP reaching 0), duel duration (s) and rounds (raw duel round).

Who DEALT the damage is not stored by the game. It is attributed with one observable rule: a participant that spends
pips "arms" its side (that is a cast); HP drops on the opposite side within ARM_WINDOW seconds go to that caster, plus
GRACE seconds after the first hit for multi-hit spells. Two casters of the same side in one poll, drops with no armed
caster (damage over time, 0-pip spells, auras) or after the window are counted as "unattributed" for that side, never
guessed. Team totals (what a side dealt = what the other side lost) are always exact.

`DuelRecorder` is pure (unit tested); `DuelTracker` runs it on the backend with injected reads."""
from __future__ import annotations

import asyncio
import math
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

ARM_WINDOW = 8.0          # s: a cast's damage lands at the end of its animation
GRACE = 1.5               # s after the first attributed hit (multi-hit spells, AoE landing over two polls)
POLL_IN_DUEL = 0.5        # s between two reads while in a duel
POLL_IDLE = 1.0           # s while out of a duel (live HP / zone for the glass theme)
END_CONFIRM = 2           # consecutive "not in a duel" polls before the report is made
MIN_DURATION = 3.0        # s: shorter "duels" without any HP change are not reported (UI flicker)
SIDES = ("ally", "enemy")


@dataclass
class FighterObs:
    key: str                      # stable id in this duel (owner id)
    name: str
    side: str                     # ally | enemy (relative to the tracked client)
    hp: int | None
    max_hp: int | None
    pips: int | None = None       # normal + power + shadow pips (a decrease = pips spent = a cast)
    me: bool = False              # the tracked client's own wizard
    local: bool = False           # one of our hooked clients
    lang_key: str = ""            # v1.2.4: enemy's display-name lang key (WizardMobs_00000032), '' when unknown


@dataclass
class _F:
    key: str
    name: str
    side: str
    me: bool = False
    local: bool = False
    hp: int | None = None
    max_hp: int | None = None
    pips: int | None = None
    start_hp: int | None = None
    dealt: int = 0
    taken: int = 0
    healed: int = 0
    max_hit: int = 0
    max_taken: int = 0
    casts: int = 0
    ko: bool = False
    seen: bool = True


def other(side: str) -> str:
    return "enemy" if side == "ally" else "ally"


def _num(v) -> int | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return int(v)


class DuelRecorder:
    def __init__(self, *, arm_window: float = ARM_WINDOW, grace: float = GRACE):
        self.arm_window, self.grace = arm_window, grace
        self.reset()

    def reset(self):
        self.active = False
        self.started = self.last = 0.0
        self.wall_start = 0.0
        self.rounds = 0
        self.fighters: dict[str, _F] = {}
        self.unattributed = {s: 0 for s in SIDES}
        self._armed: dict[str, dict] = {}
        self.client = self.zone = ""

    def start(self, now: float, *, client: str = "", zone: str = "", wall: float | None = None):
        self.reset()
        self.active, self.started, self.last = True, now, now
        self.wall_start = time.time() if wall is None else wall
        self.client, self.zone = client, zone

    # ---- one poll ----
    def observe(self, obs: list[FighterObs], now: float, round_num: int = 0):
        if not self.active:
            self.start(now)
        self.last = now
        if isinstance(round_num, int) and 0 < round_num < 1000:
            self.rounds = max(self.rounds, round_num)
        seen = set()
        spent: dict[str, list[str]] = {s: [] for s in SIDES}
        drops: list[tuple[_F, int]] = []
        for o in obs:
            if o.side not in SIDES or not o.key:
                continue
            seen.add(o.key)
            hp, mx, pips = _num(o.hp), _num(o.max_hp), _num(o.pips)
            f = self.fighters.get(o.key)
            if f is None:                                 # first sight (duel start or a reinforcement / minion)
                f = self.fighters[o.key] = _F(o.key, o.name or "?", o.side, o.me, o.local, hp, mx, pips, start_hp=hp)
                f.ko = hp == 0
                continue
            f.seen = True
            if o.name and (f.name == "?" or not f.name):
                f.name = o.name
            if pips is not None and f.pips is not None and pips < f.pips:
                spent[f.side].append(f.key)
                f.casts += 1
            if pips is not None:
                f.pips = pips
            if hp is None or f.hp is None:
                f.hp = hp if hp is not None else f.hp
                f.max_hp = mx if mx is not None else f.max_hp
                continue
            max_changed = mx is not None and f.max_hp is not None and mx != f.max_hp
            d = hp - f.hp
            if not max_changed:
                if d < 0:
                    drops.append((f, -d))
                    f.taken += -d
                    f.max_taken = max(f.max_taken, -d)
                elif d > 0:
                    f.healed += d
            if hp == 0 and f.hp > 0:
                f.ko = True
            elif hp > 0:
                f.ko = False                              # revived
            f.hp = hp
            if mx is not None:
                f.max_hp = mx
        for k, f in self.fighters.items():
            if k not in seen:
                f.seen = False
        # arm the casters of this poll (two different casters of one side = ambiguous)
        for side, keys in spent.items():
            uniq = list(dict.fromkeys(keys))
            if uniq:
                self._armed[side] = {"key": uniq[0] if len(uniq) == 1 else None, "t": now, "first": None}
        # attribute this poll's drops
        for victim, amount in drops:
            dealer_side = other(victim.side)
            a = self._armed.get(dealer_side)
            ok = (a is not None and a["key"] is not None and now - a["t"] <= self.arm_window
                  and (a["first"] is None or now - a["first"] <= self.grace))
            if ok:
                caster = self.fighters.get(a["key"])
                if caster is not None:
                    caster.dealt += amount
                    caster.max_hit = max(caster.max_hit, amount)
                    if a["first"] is None:
                        a["first"] = now
                    continue
            self.unattributed[dealer_side] += amount

    # ---- end ----
    def finish(self, now: float | None = None) -> dict | None:
        """The report of the duel in progress (None when it was too short and nothing happened)."""
        if not self.active:
            return None
        end = self.last if now is None else now
        dur = max(0.0, end - self.started)
        anything = any(f.taken or f.healed for f in self.fighters.values())
        self.active = False
        if not self.fighters or (dur < MIN_DURATION and not anything):
            return None
        return build_report(self, dur)


def _result(fs: list[_F]) -> str:
    allies = [f for f in fs if f.side == "ally"]
    enemies = [f for f in fs if f.side == "enemy"]
    if allies and all(f.ko for f in allies):
        return "loss"
    if enemies and all(f.ko or not f.seen for f in enemies) and any(not f.ko for f in allies):
        return "win"
    return "unknown"


def build_report(rec: DuelRecorder, duration: float) -> dict:
    fs = list(rec.fighters.values())
    dur = round(duration, 1)
    rows = []
    for f in fs:
        rows.append({"key": f.key, "name": f.name, "side": f.side, "me": f.me, "local": f.local,
                     "dealt": f.dealt, "taken": f.taken, "healed": f.healed, "max_hit": f.max_hit,
                     "max_taken": f.max_taken, "casts": f.casts, "ko": f.ko,
                     "dps": round(f.dealt / duration, 1) if duration > 0 else 0.0,
                     "per_round": round(f.dealt / rec.rounds) if rec.rounds else None,
                     "start_hp": f.start_hp, "end_hp": f.hp, "max_hp": f.max_hp})
    team = {s: sum(f.taken for f in fs if f.side == other(s)) for s in SIDES}       # what a side dealt
    allies_dealt = [r for r in rows if r["side"] == "ally" and r["dealt"] > 0]
    mvp = max(allies_dealt, key=lambda r: (r["dealt"], r["max_hit"])) if allies_dealt else None
    hitters = [r for r in rows if r["max_hit"] > 0]
    rec_hit = max(hitters, key=lambda r: r["max_hit"]) if hitters else None
    return {
        "version": 1, "client": rec.client, "zone": rec.zone, "started": round(rec.wall_start, 1),
        "duration_s": dur, "rounds": rec.rounds, "result": _result(fs),
        "fighters": sorted(rows, key=lambda r: (r["side"] != "ally", -r["dealt"], -r["taken"])),
        "team_dealt": team, "unattributed": dict(rec.unattributed),
        "mvp": None if mvp is None else {"key": mvp["key"], "name": mvp["name"], "dealt": mvp["dealt"]},
        "record": None if rec_hit is None else {"key": rec_hit["key"], "name": rec_hit["name"],
                                                "side": rec_hit["side"], "value": rec_hit["max_hit"]},
    }


def bars(report: dict, side: str = "ally") -> list[tuple[str, int, float]]:
    """(label, dealt, share 0..1 of the biggest) per participant of a side, then the side's unattributed part."""
    rows = [(r["name"], int(r["dealt"])) for r in report.get("fighters", []) if r.get("side") == side]
    un = int((report.get("unattributed") or {}).get(side, 0))
    if un:
        rows.append(("", un))                                  # '' = the "unattributed" bar (label translated by the UI)
    top = max((v for _n, v in rows), default=0)
    return [(n, v, (v / top) if top else 0.0) for n, v in rows]


def fmt_duration(s) -> str:
    try:
        s = int(round(float(s)))
    except (TypeError, ValueError):
        return "-"
    return f"{s // 60}:{s % 60:02d}"


def summary_text(report: dict, tl: Callable[[str], str] = lambda k: k) -> str:
    """Plain text of the card (Copy text): one line per participant, Discord friendly (no markdown tables)."""
    if not report:
        return ""
    lines = [f"{tl('report.title')} - {fmt_duration(report.get('duration_s'))} · "
             f"{report.get('rounds') or '?'} {tl('report.rounds')} · {tl('report.result.' + report.get('result', 'unknown'))}"]
    mvp = report.get("mvp")
    if mvp:
        lines.append(f"MVP: {mvp['name']} ({mvp['dealt']:,})")
    rec = report.get("record")
    if rec:
        lines.append(f"{tl('report.record')}: {rec['name']} {rec['value']:,}")
    for side in SIDES:
        lines.append(f"[{tl('report.side.' + side)}] {tl('report.dealt')} {int(report['team_dealt'][side]):,}")
        for r in report["fighters"]:
            if r["side"] != side:
                continue
            ko = " KO" if r["ko"] else ""
            lines.append(f"  {r['name']}: {tl('report.dealt')} {r['dealt']:,} · {tl('report.taken')} {r['taken']:,}"
                         f" · {tl('report.healed')} {r['healed']:,} · {tl('report.max_hit')} {r['max_hit']:,}{ko}")
        un = (report.get("unattributed") or {}).get(side, 0)
        if un:
            lines.append(f"  {tl('report.unattributed')}: {un:,}")
    return "\n".join(lines)


# ====================================================================== backend
class DuelTracker:
    """Polls the tracked client: live {in_battle, hp, max_hp, zone} for the GUI and, during a duel, every participant's
    HP / pips into a `DuelRecorder`; when the duel ends the report goes to `report(dict)`."""

    def __init__(self, *, get_client: Callable[[], Any], in_battle: Callable[[Any], Awaitable[bool]],
                 read_fighters: Callable[[Any], Awaitable[list[FighterObs] | None]],
                 zone_of: Callable[[Any], Awaitable[str]], round_of: Callable[[Any], Awaitable[int]],
                 live: Callable[[dict], None], report: Callable[[dict], None],
                 key_of: Callable[[Any], str] | None = None, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep):
        if key_of is None:
            from src.multi_sync import client_key as key_of
        self._client, self._in_battle, self._read, self._zone, self._round = get_client, in_battle, read_fighters, zone_of, round_of
        self._live, self._report, self._key, self._clock, self._sleep = live, report, key_of, clock, sleep
        self.rec = DuelRecorder()
        self._off = 0
        self._last_live: dict | None = None
        self._tracked = None
        self.last_report: dict | None = None
        self.task: asyncio.Task | None = None

    async def _safe(self, coro, default, timeout=1.5):
        try:
            return await asyncio.wait_for(coro, timeout)
        except asyncio.CancelledError:
            raise
        except Exception:
            return default

    def _emit_live(self, d: dict):
        if d != self._last_live:
            self._last_live = d
            self._live(dict(d))

    def _end(self):
        rep = self.rec.finish(self._clock())
        if rep is not None:
            self.last_report = rep
            self._report(rep)

    async def poll(self) -> bool:
        """One step; returns True while a duel is being recorded."""
        c = self._client()
        if c is not self._tracked:                         # another client selected / unhooked: close the old duel
            if self.rec.active:
                self._end()
            self._tracked, self._off = c, 0
        if c is None:
            self._emit_live({"client": "", "zone": "", "in_battle": False, "hp": None, "max_hp": None})
            return False
        key = self._key(c)
        zone = await self._safe(self._zone(c), "") or ""
        fight = bool(await self._safe(self._in_battle(c), False))
        hp = mx = None
        if fight:
            self._off = 0
            obs = await self._safe(self._read(c), None, 3.0)
            if obs:
                if not self.rec.active:
                    self.rec.start(self._clock(), client=key, zone=zone)
                rnd = await self._safe(self._round(c), 0)
                self.rec.observe(obs, self._clock(), int(rnd or 0))
                me = next((o for o in obs if o.me), None)
                if me is not None:
                    hp, mx = _num(me.hp), _num(me.max_hp)
        else:
            self._off += 1
            if self.rec.active and self._off >= END_CONFIRM:
                self._end()
        live = {"client": key, "zone": zone, "in_battle": fight, "hp": hp, "max_hp": mx}
        if fight and obs:
            live["enemies"] = enemies_of(obs)                # v1.2.4 Boss Rules popup (lang key, then name)
        self._emit_live(live)
        return self.rec.active

    async def run(self):
        try:
            while True:
                try:
                    active = await self.poll()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    active = False
                await self._sleep(POLL_IN_DUEL if active else POLL_IDLE)
        except asyncio.CancelledError:
            pass

    def start(self):
        if self.task is None or self.task.done():
            self.task = asyncio.ensure_future(self.run())
        return self.task


def enemies_of(obs: list[FighterObs]) -> list[dict]:
    """[{name, key}] of the enemy side, duel order, duplicates (same name + key) once."""
    out, seen = [], set()
    for o in obs or []:
        if o.side != "enemy" or not (o.name or o.lang_key):
            continue
        k = (o.name, o.lang_key)
        if k not in seen:
            seen.add(k)
            out.append({"name": o.name, "key": o.lang_key})
    return out


_KEYS: dict[str, str] = {}            # owner id -> display-name lang key ('' = looked up, none)
_KEY_SCAN = {"at": 0.0}
KEY_SCAN_EVERY = 3.0


async def enemy_lang_keys(client, owner_ids: list) -> dict[str, str]:
    """{owner id: lang key} of duel members from the entity list (object template display name, e.g.
    'WizardMobs_00000032', identical on IT and EN clients). Cached per owner id, entity list scanned at most every
    KEY_SCAN_EVERY s and only while an id is still unknown. Read only."""
    from src import stat_viewer as SV
    want = [str(o) for o in owner_ids if o is not None and str(o) not in _KEYS]
    now = time.monotonic()
    if want and now - _KEY_SCAN["at"] >= KEY_SCAN_EVERY:
        _KEY_SCAN["at"] = now
        ents = await SV._safe(client.get_base_entity_list(), [], "entity list")
        wanted = set(want)
        for e in (ents or [])[:400]:
            gid = await SV._safe(e.global_id_full(), None, "gid")
            if gid is None or str(gid) not in wanted:
                continue
            tpl = await SV._safe(e.object_template(), None, "template")
            key = await SV._safe(tpl.display_name(), "", "display name") if tpl is not None else ""
            _KEYS[str(gid)] = key if isinstance(key, str) and key.isprintable() and "_" in key else ""
        if len(_KEYS) > 512:
            _KEYS.clear()
    return {str(o): _KEYS.get(str(o), "") for o in owner_ids if o is not None}


async def read_fighters(client) -> list[FighterObs] | None:
    """Every duel member of `client`'s duel: owner id, name, side, HP, max HP, pip count (read only, each field safe)."""
    from src.erebus_core.combat import CombatHandler
    from src import stat_viewer as SV
    members, parts = [], {}
    for m in await CombatHandler(client).get_members():
        p = await SV._safe(m.get_participant(), None, "participant")
        if p is not None:
            members.append(m)
            parts[id(m)] = p
    if not members:
        return None
    me = await SV._find_client_member(client, members)
    my_team = await SV._team_of(parts[id(me)]) if me is not None else None
    out = []
    for i, m in enumerate(members):
        p = parts[id(m)]
        oid = await SV._safe(m.owner_id(), None, "owner_id")
        key = str(oid if oid is not None else f"slot{i}")
        name = _NAMES.get(key)
        if name is None:
            name = SV._clean_name(await SV._safe(m.name(), None, "name"))
            if name is None and oid is not None:
                name = await SV._entity_name(client, oid)
            if name:
                _NAMES[key] = name
        team = await SV._team_of(p)
        hp = await SV._safe(m.health(), None, "health")
        mx = await SV._safe(m.max_health(), None, "max_health")
        pips = None
        vals = [await SV._safe(getattr(m, g)(), None, g) for g in ("normal_pips", "power_pips", "shadow_pips")]
        if all(isinstance(v, int) for v in vals):
            pips = sum(vals)
        out.append(FighterObs(key, name or "", "ally" if team == my_team else "enemy", hp, mx, pips, me=m is me,
                              local=m is me))
    if len(_NAMES) > 256:
        _NAMES.clear()
    enemy_ids = [o.key for o in out if o.side == "enemy" and not o.key.startswith("slot")]
    if enemy_ids:
        try:
            keys = await asyncio.wait_for(enemy_lang_keys(client, enemy_ids), 2.0)
        except Exception:
            keys = {}
        for o in out:
            o.lang_key = keys.get(o.key, "") if o.side == "enemy" else ""
    return out


_NAMES: dict[str, str] = {}
