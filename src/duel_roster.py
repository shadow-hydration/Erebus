"""Duel roster for the Stats page: every participant split into Allies / Enemies with name, HP, school, pips and the main
stats, plus cards: the real hand for clients hooked locally (their cards are in local memory) and, for everyone else, the
live history of spells / effects observed in the duel (hidden hands live on the server: nothing is invented).

Every field is read independently through `stat_viewer._safe` (a failed read gives a default, never an exception)."""
from __future__ import annotations

import re
from typing import Iterable

from src.combat_objects import school_names

HISTORY_LIMIT = 14
HAND_LIMIT = 14
EFFECT_SCAN_LIMIT = 12
SKIP_SCHOOLS = {"WhirlyBurly", "Gardening", "CastleMagic", "Cantrips", "Fishing"}


class SpellHistory:
    """Spells / effects seen per owner during the current duel (cleared when a new duel starts)."""

    def __init__(self, limit: int = HISTORY_LIMIT):
        self.limit = limit
        self._names: dict = {}
        self._seen: dict = {}

    def reset(self):
        self._names.clear()
        self._seen.clear()

    def note(self, owner, key, name: str) -> bool:
        seen = self._seen.setdefault(owner, set())
        if key in seen or not name:
            return False
        seen.add(key)
        lst = self._names.setdefault(owner, [])
        lst.append(name)
        del lst[:-self.limit]
        return True

    def has(self, owner, key) -> bool:
        return key in self._seen.get(owner, ())

    def get(self, owner) -> list[str]:
        return list(self._names.get(owner, []))


HISTORY = SpellHistory()


def top_stats(values, *, pct: bool = True, n: int = 3, skip: Iterable[str] = SKIP_SCHOOLS) -> str:
    """'Fire 35%, Ice 20%' - the n largest non-zero per-school values (school order of the game); '' when none."""
    out = []
    for name, v in zip(school_names, list(values or [])):
        try:
            v = float(v) * (100 if pct else 1)
        except (TypeError, ValueError):
            continue
        if name in skip or abs(v) < 0.5:
            continue
        out.append((abs(v), f"{name} {v:.0f}{'%' if pct else ''}"))
    out.sort(key=lambda t: -t[0])
    return ", ".join(s for _a, s in out[:n])


def group_sides(entries: list[dict]) -> dict:
    """{'allies': [...], 'enemies': [...]} keeping order (position in the duel circle)."""
    return {"allies": [e for e in entries if e.get("side") == "ally"], "enemies": [e for e in entries if e.get("side") == "enemy"]}


async def _template_name(client, tid) -> str:
    try:
        n = await client.cache_handler.get_template_name(int(tid))
    except Exception:
        n = None
    return n or (f"#{tid}" if tid else "")


_LANG_KEY = re.compile(r"^([A-Za-z]+)_(\d+)$")


def group_counts(names: Iterable[str]) -> str:
    """['A', 'B', 'A'] -> 'A x2, B' (first-seen order); '' when empty."""
    counts: dict[str, int] = {}
    for n in names or []:
        counts[n] = counts.get(n, 0) + 1
    return ", ".join(f"{n} x{c}" if c > 1 else n for n, c in counts.items())


async def card_name(client, tpl, tid) -> str:
    """Readable card name: lang key (Spells_00005436) resolved through the local .lang cache (read only);
    falls back to the internal template name, then to 'Spell #id'."""
    code = await _safe_call(tpl.display_name(), "") if tpl is not None else ""
    internal = await _safe_call(tpl.name(), "") if tpl is not None else ""
    if code and not _LANG_KEY.match(code) and code.isprintable():
        return code                                    # already a plain name
    if code and _LANG_KEY.match(code):
        try:
            nm = await client.cache_handler.get_langcode_name(code)
            if nm and nm.isprintable():
                return nm
        except Exception:
            pass
    if internal and internal.isprintable() and not _LANG_KEY.match(internal):
        return internal
    nm = await _template_name(client, tid)
    if nm and not nm.startswith("#") and not _LANG_KEY.match(nm):
        return nm
    m = _LANG_KEY.match(code or internal or "")
    if m:
        return f"Spell #{int(m.group(2))}"
    return f"Spell #{tid}" if tid else ""


async def _safe_call(coro, default):
    from src.stat_viewer import _safe
    return await _safe(coro, default, "card name")


async def read_hand(client, participant) -> list[str]:
    """Names of the cards in hand (local memory), one entry per card (duplicates kept). [] when unreadable / empty."""
    from src.stat_viewer import _safe
    hand = await _safe(participant.hand(), None, "hand")
    if hand is None:
        return []
    spells = await _safe(hand.spell_list(), [], "hand cards")
    names = []
    for sp in (spells or [])[:HAND_LIMIT]:
        tid = await _safe(sp.template_id(), 0, "card template")
        tpl = await _safe(sp.spell_template(), None, "card template obj")
        names.append(await card_name(client, tpl, tid))
    return [n for n in names if n]


async def observe_effects(client, participant, owner) -> None:
    """Record the spells behind the effects currently attached to `owner` (hanging / public / aura / delayed)."""
    from src.stat_viewer import _safe
    for getter in ("hanging_effects", "public_hanging_effects", "aura_effects", "delay_cast_effects"):
        effects = await _safe(getattr(participant, getter)(), [], getter)
        for e in (effects or [])[:EFFECT_SCAN_LIMIT]:
            tid = await _safe(e.spell_template_id(), 0, "effect template")
            if not tid:
                continue
            addr = await _safe(e.read_base_address(), 0, "effect address")
            if not HISTORY.has(owner, (tid, addr)):
                HISTORY.note(owner, (tid, addr), await _template_name(client, tid))


async def build_member(client, side: str, name: str, member, participant, owner, *, local: bool, dead: bool,
                       selected: bool) -> dict:
    from src.stat_viewer import _safe
    e = {"side": side, "name": name, "dead": bool(dead), "local": bool(local), "selected": bool(selected),
         "hp": 0, "max_hp": 0, "school": "", "pips": 0, "power": 0, "shadow": 0, "stunned": False,
         "damage": "", "resist": "", "pierce": "", "accuracy": "", "crit": "", "block": "",
         "cards": [], "cards_kind": "", "history": []}
    if dead or member is None:
        e["history"] = HISTORY.get(owner)
        return e
    from src.combat_objects import school_to_str
    e["hp"] = await _safe(member.health(), 0, "health") or 0
    mx = await _safe(member.max_health(), 0, "max_health")
    if not mx and participant is not None:
        mx = await _safe(participant.max_player_health(), 0, "max_player_health")
    e["max_hp"] = mx or 0
    if participant is not None:
        sid = await _safe(participant.primary_magic_school_id(), 0, "school")
        e["school"] = school_to_str.get(sid, "") if isinstance(school_to_str, dict) else ""
        acc = await _safe(participant.accuracy_bonus(), None, "accuracy")
        if isinstance(acc, (int, float)) and abs(acc) < 10:
            e["accuracy"] = f"{acc * 100:.0f}%"
    e["pips"] = await _safe(member.normal_pips(), 0, "pips") or 0
    e["power"] = await _safe(member.power_pips(), 0, "power_pips") or 0
    e["shadow"] = await _safe(member.shadow_pips(), 0, "shadow_pips") or 0
    e["stunned"] = bool(await _safe(member.is_stunned(), False, "stunned"))
    stats = await _safe(member.get_stats(), None, "game_stats")
    if stats is not None:
        e["damage"] = top_stats(await _safe(stats.dmg_bonus_percent(), [], "damage"))
        e["resist"] = top_stats(await _safe(stats.dmg_reduce_percent(), [], "resist"))
        e["pierce"] = top_stats(await _safe(stats.ap_bonus_percent(), [], "pierce"))
        e["crit"] = top_stats(await _safe(stats.critical_hit_rating_by_school(), [], "crit"), pct=False)
        e["block"] = top_stats(await _safe(stats.block_rating_by_school(), [], "block"), pct=False)
    e["calc"] = await read_calc(client, stats, participant)
    if participant is not None:
        if local:
            e["cards"], e["cards_kind"] = await read_hand(client, participant), "hand"
            e["spells"] = await read_hand_spells(client, participant)
        await observe_effects(client, participant, owner)
    e["history"] = HISTORY.get(owner)
    if not e["cards_kind"]:
        e["cards_kind"] = "history"
    return e


# ---------------------------------------------------------------- live damage calculator inputs (src.combat_calc)
DAMAGE_EFFECTS = (1, 2)                 # SpellEffects.damage, damage_no_crit
DOT_EFFECTS = (76,)                     # damage_over_time
OUTGOING_DAMAGE, INCOMING_DAMAGE = 28, 23
SPELL_EFFECT_LIMIT = 8


async def _opt(obj, name: str, default, what: str = ""):
    """`await obj.name()` through `_safe`; a reader the object does not have gives `default`."""
    from src.stat_viewer import _safe
    fn = getattr(obj, name, None) if obj is not None else None
    if fn is None:
        return default
    try:
        coro = fn()
    except Exception:
        return default
    return await _safe(coro, default, what or name)


def school_map(values, *, pct: bool = True, universal=None, skip: Iterable[str] = SKIP_SCHOOLS) -> dict:
    """{school: value} (percent when `pct`) for non-zero values in the game's school order; universal under ''."""
    out = {}
    for name, v in zip(school_names, list(values or [])):
        try:
            v = float(v) * (100 if pct else 1)
        except (TypeError, ValueError):
            continue
        if name not in skip and abs(v) >= 0.01:
            out[name] = round(v, 2)
    try:
        if universal is not None and abs(float(universal)) >= 1e-4:
            out[""] = round(float(universal) * (100 if pct else 1), 2)
    except (TypeError, ValueError):
        pass
    return out


def school_of(damage_type) -> str:
    from src.combat_objects import school_to_str
    try:
        return school_to_str.get(int(damage_type), "") if damage_type else ""
    except (TypeError, ValueError):
        return ""


async def read_calc(client, stats, participant) -> dict:
    """Per-school damage / pierce / crit / resist / block + charms and wards visible on the participant."""
    out = {"damage": {}, "pierce": {}, "crit": {}, "resist": {}, "block": {}, "mods": []}
    if stats is not None:
        out["damage"] = school_map(await _opt(stats, "dmg_bonus_percent", [], "damage"),
                                   universal=await _opt(stats, "dmg_bonus_percent_all", 0, "damage all"))
        out["pierce"] = school_map(await _opt(stats, "ap_bonus_percent", [], "pierce"),
                                   universal=await _opt(stats, "ap_bonus_percent_all", 0, "pierce all"))
        out["resist"] = school_map(await _opt(stats, "dmg_reduce_percent", [], "resist"),
                                   universal=await _opt(stats, "dmg_reduce_percent_all", 0, "resist all"))
        out["crit"] = school_map(await _opt(stats, "critical_hit_rating_by_school", [], "crit"), pct=False,
                                 universal=await _opt(stats, "critical_hit_rating_all", 0, "crit all"))
        out["block"] = school_map(await _opt(stats, "block_rating_by_school", [], "block"), pct=False,
                                  universal=await _opt(stats, "block_rating_all", 0, "block all"))
    if participant is not None:
        out["mods"] = await read_modifiers(client, participant)
    return out


async def read_modifiers(client, participant) -> list[dict]:
    """Blades / traps / shields (and auras) on the participant: {kind, percent, school, name, stack_key}."""
    mods = []
    for getter in ("hanging_effects", "aura_effects"):
        effects = await _opt(participant, getter, [], getter)
        for e in (effects or [])[:EFFECT_SCAN_LIMIT * 2]:
            et = await _opt(e, "effect_type", None, "effect type")
            code = getattr(et, "value", et)
            if code not in (OUTGOING_DAMAGE, INCOMING_DAMAGE):
                continue
            pct = await _opt(e, "effect_param", 0, "effect param")
            tid = await _opt(e, "spell_template_id", 0, "effect template")
            name = await _template_name(client, tid) if tid else ""
            mods.append({"kind": "outgoing" if code == OUTGOING_DAMAGE else "incoming", "percent": float(pct or 0),
                         "school": school_of(await _opt(e, "damage_type", 0, "effect school")), "name": name,
                         "stack_key": f"{tid}" if tid else "", "aura": getter == "aura_effects"})
    return mods


async def _damage_effects(effect) -> list[dict]:
    """Damage parts of one spell effect; random / variable compounds become a min..max range."""
    et = await _opt(effect, "effect_type", None, "spell effect type")
    code = getattr(et, "value", et)
    if code in DAMAGE_EFFECTS or code in DOT_EFFECTS:
        v = await _opt(effect, "effect_param", 0, "spell damage")
        rounds = int(await _opt(effect, "num_rounds", 0, "rounds") or 0) if code in DOT_EFFECTS else 0
        return [{"school": school_of(await _opt(effect, "damage_type", 0, "spell school")), "min": float(v or 0),
                 "max": None, "rounds": rounds}] if v else []
    subs = await _opt(effect, "maybe_effect_list", [], "compound effect")
    parts = []
    for s in (subs or [])[:SPELL_EFFECT_LIMIT]:
        parts += await _damage_effects(s)
    hits = [p for p in parts if not p["rounds"]]
    if len(hits) > 1 and len({p["school"] for p in hits}) == 1:   # random: one of them, as a range
        return [{"school": hits[0]["school"], "min": min(p["min"] for p in hits),
                 "max": max(p["min"] for p in hits), "rounds": 0}]
    return parts


async def read_hand_spells(client, participant) -> list[dict]:
    """Hand cards with their damage effects (local clients only): {name, pips, effects: [{school, min, max, rounds}]}."""
    hand = await _opt(participant, "hand", None, "hand")
    if hand is None:
        return []
    out = []
    for sp in (await _opt(hand, "spell_list", [], "hand cards") or [])[:HAND_LIMIT]:
        effects = []
        for eff in (await _opt(sp, "spell_effects", [], "spell effects") or [])[:SPELL_EFFECT_LIMIT]:
            effects += await _damage_effects(eff)
        if not effects:
            continue
        tid = await _opt(sp, "template_id", 0, "card template")
        tpl = await _opt(sp, "spell_template", None, "card template obj")
        rank = await _opt(sp, "rank", None, "spell rank")
        pips = await _opt(rank, "spell_rank", 0, "pips") if rank is not None else 0
        out.append({"name": await card_name(client, tpl, tid), "pips": int(pips or 0), "effects": effects})
    return out


async def duel_round(client) -> int:
    duel = getattr(client, "duel", None)
    return int(await _opt(duel, "round_num", 0, "round") or 0) if duel is not None else 0
