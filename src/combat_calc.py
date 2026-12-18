"""Live damage + lethal estimate for the spells in the hand of locally hooked clients.

Pure arithmetic over plain data (the backend reads stats / effects / hand through `src.duel_roster` and ships them in
the roster's `calc` / `spells` fields). Estimate model, applied left to right on every damage effect of a spell:

    base -> outgoing charms on the caster (blades, school or universal) and aura / global bubble
         -> caster damage %                                    (x (1 + dmg/100), already curved by the game's limit)
         -> incoming wards on the target (traps > 0, shields < 0)
         -> target resist reduced by the caster's pierce        (x (1 - max(0, resist - pierce)/100); boosts untouched)
         -> critical                                            (x crit multiplier, see `crit_multiplier`)
    final value floored, like the game client.

Only one charm / ward with the same `stack_key` counts (the game does not stack identical blades / traps). What
the client does not expose locally (enemy hand, server-side rolls) is not invented: random-damage spells give a
min..max range and hidden values stay out of the sum."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable

UNIVERSAL = ""                 # modifier school that matches every school

LETHAL = "lethal"              # minimum non-crit estimate kills
LETHAL_CRIT = "lethal_crit"    # only a critical (min) kills
LETHAL_MAYBE = "lethal_maybe"  # only the top of the random range kills


@dataclass(frozen=True)
class Modifier:
    percent: float                     # +35 blade / trap, -50 shield
    school: str = UNIVERSAL            # school it applies to ('' = any)
    name: str = ""
    stack_key: str = ""                # identical blades / traps share it; '' = always counts

    def applies(self, school: str) -> bool:
        return not self.school or self.school.lower() == (school or "").lower()


@dataclass
class DamageEffect:
    school: str
    min_value: float
    max_value: float | None = None     # random range top; None = fixed
    rounds: int = 0                    # damage over time: not counted as the immediate hit


@dataclass
class SpellInfo:
    name: str
    pips: int = 0
    effects: list[DamageEffect] = field(default_factory=list)

    @property
    def school(self) -> str:
        return self.effects[0].school if self.effects else ""


@dataclass
class CasterStats:
    damage: dict[str, float] = field(default_factory=dict)        # percent per school
    pierce: dict[str, float] = field(default_factory=dict)
    crit_rating: dict[str, float] = field(default_factory=dict)
    outgoing: list[Modifier] = field(default_factory=list)        # charms on the caster + aura
    pips: int = 0                                                 # pip value available (power pip = 2)


@dataclass
class TargetState:
    name: str = ""
    hp: int = 0
    resist: dict[str, float] = field(default_factory=dict)
    block_rating: dict[str, float] = field(default_factory=dict)
    incoming: list[Modifier] = field(default_factory=list)        # traps / shields / weaknesses on the target


@dataclass
class Estimate:
    spell: str
    school: str
    pips: int
    min_damage: int
    max_damage: int
    crit_min: int
    crit_max: int
    lethal: str = ""                   # '' | lethal | lethal_crit | lethal_maybe
    castable: bool = True              # enough pips

    def to_dict(self) -> dict:
        return dict(self.__dict__)


def stat_for(values: dict[str, float], school: str) -> float:
    """School value, else the universal one ('' or 'Universal'), else 0."""
    if not values:
        return 0.0
    for k in (school, school.lower() if school else school, school.title() if school else school):
        if k and k in values:
            return float(values[k])
    for k in ("", "Universal", "universal", "All"):
        if k in values:
            return float(values[k])
    return 0.0


def stacked(mods: Iterable[Modifier], school: str) -> float:
    """Product of the modifiers that apply to `school`, identical stack keys counted once (first wins)."""
    seen: set[str] = set()
    out = 1.0
    for m in mods:
        if not m.applies(school):
            continue
        if m.stack_key:
            if m.stack_key in seen:
                continue
            seen.add(m.stack_key)
        out *= max(0.0, 1.0 + m.percent / 100.0)
    return out


def resist_factor(resist: float, pierce: float) -> float:
    """1 - effective resist; pierce only reduces positive resist, never turns it into a boost."""
    if resist > 0:
        resist = max(0.0, resist - max(0.0, pierce))
    return max(0.0, 1.0 - resist / 100.0)


def crit_multiplier(crit_rating: float, block_rating: float) -> float:
    """Critical multiplier from caster critical vs target block rating: 2 - 5B / (C + 3B), clamped to [1, 2]."""
    c, b = max(0.0, crit_rating), max(0.0, block_rating)
    if c + 3 * b <= 0:
        return 2.0
    return min(2.0, max(1.0, 2.0 - 5.0 * b / (c + 3.0 * b)))


def effect_damage(value: float, school: str, caster: CasterStats, target: TargetState, crit: bool) -> float:
    v = float(value)
    v *= stacked(caster.outgoing, school)
    v *= 1.0 + stat_for(caster.damage, school) / 100.0
    v *= stacked(target.incoming, school)
    v *= resist_factor(stat_for(target.resist, school), stat_for(caster.pierce, school))
    if crit:
        v *= crit_multiplier(stat_for(caster.crit_rating, school), stat_for(target.block_rating, school))
    return max(0.0, v)


def estimate(spell: SpellInfo, caster: CasterStats, target: TargetState) -> Estimate:
    lo = hi = clo = chi = 0.0
    for e in spell.effects:
        if e.rounds:
            continue
        top = e.max_value if e.max_value is not None else e.min_value
        lo += effect_damage(e.min_value, e.school, caster, target, False)
        hi += effect_damage(top, e.school, caster, target, False)
        clo += effect_damage(e.min_value, e.school, caster, target, True)
        chi += effect_damage(top, e.school, caster, target, True)
    est = Estimate(spell.name, spell.school, spell.pips, math.floor(lo), math.floor(hi), math.floor(clo),
                   math.floor(chi), castable=caster.pips <= 0 or spell.pips <= caster.pips)
    est.lethal = lethal_badge(est, target.hp)
    return est


def lethal_badge(est: Estimate, hp: int) -> str:
    if hp <= 0 or est.max_damage <= 0 and est.crit_max <= 0:
        return ""
    if est.min_damage >= hp:
        return LETHAL
    if est.crit_min >= hp:
        return LETHAL_CRIT
    if est.max_damage >= hp:
        return LETHAL_MAYBE
    return ""


def rank(estimates: Iterable[Estimate]) -> list[Estimate]:
    """Lethal first (sure > crit > maybe), then castable, then by minimum damage."""
    order = {LETHAL: 0, LETHAL_CRIT: 1, LETHAL_MAYBE: 2, "": 3}
    return sorted(estimates, key=lambda e: (order.get(e.lethal, 3), not e.castable, -e.min_damage, e.spell))


# ---------------------------------------------------------------- roster payload <-> model
def _mods(rows) -> list[Modifier]:
    out = []
    for r in rows or []:
        try:
            out.append(Modifier(float(r["percent"]), str(r.get("school") or ""), str(r.get("name") or ""),
                                str(r.get("stack_key") or r.get("name") or "")))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def caster_from_member(m: dict) -> CasterStats:
    c = m.get("calc") or {}
    out_mods = [x for x in c.get("mods") or [] if x.get("kind") == "outgoing"]
    return CasterStats(dict(c.get("damage") or {}), dict(c.get("pierce") or {}), dict(c.get("crit") or {}),
                       _mods(out_mods) + _mods(c.get("aura")), int(m.get("pips", 0)) + 2 * int(m.get("power", 0)))


def target_from_member(m: dict) -> TargetState:
    c = m.get("calc") or {}
    in_mods = [x for x in c.get("mods") or [] if x.get("kind") == "incoming"]
    return TargetState(str(m.get("name", "")), int(m.get("hp", 0) or 0), dict(c.get("resist") or {}),
                       dict(c.get("block") or {}), _mods(in_mods))


def spells_from_member(m: dict) -> list[SpellInfo]:
    out = []
    for s in m.get("spells") or []:
        effects = []
        for e in s.get("effects") or []:
            try:
                mx = e.get("max")
                effects.append(DamageEffect(str(e.get("school", "")), float(e["min"]),
                                            None if mx is None else float(mx), int(e.get("rounds", 0) or 0)))
            except (KeyError, TypeError, ValueError):
                continue
        if effects:
            out.append(SpellInfo(str(s.get("name", "")), int(s.get("pips", 0) or 0), effects))
    return out


def calculator_estimate(roster: dict, caster_side: str, caster_index: int, target_side: str, target_index: int, *,
                        base: float | None = None, school: str = "") -> dict | None:
    """Damage Calculator readout on exactly the Kill Calculator's model (same roster stats, wards, pierce, crit formula),
    so the two Stats panels can no longer disagree (v1.1.0: 1199 vs 2,148 for the same Frost Giant).

    base given  -> a hit of `base` in `school` ('' = the caster's school);
    no base     -> the caster's best hand card vs that target (the first Kill Calculator row of that caster).
    None when the roster has no calc data for the pair (remote caster without hand and no base, dead / missing slot)."""
    casters, targets = roster.get(caster_side) or [], roster.get(target_side) or []
    if not (0 <= caster_index < len(casters) and 0 <= target_index < len(targets)):
        return None
    cm, tm = casters[caster_index], targets[target_index]
    if cm.get("dead") or tm.get("dead") or "calc" not in cm:
        return None
    cs, ts = caster_from_member(cm), target_from_member(tm)
    if base:
        sch = school or str(cm.get("school") or "")
        est = estimate(SpellInfo("", 0, [DamageEffect(sch, float(base))]), cs, ts)
        source = "base"
    else:
        spells = spells_from_member(cm)
        if not spells:
            return None
        est = rank(estimate(sp, cs, ts) for sp in spells)[0]
        source = "hand"
    return {"caster": str(cm.get("name", "")), "target": ts.name, "target_hp": ts.hp, "source": source,
            "base": float(base or 0), **est.to_dict()}


def kill_table(roster: dict, target_side: str = "enemies", target_index: int = 0) -> dict:
    """{target, rows: [{caster, ...Estimate}]} for every local caster with readable spells vs the chosen target."""
    targets = [m for m in roster.get(target_side) or [] if not m.get("dead")]
    if not targets:
        return {"target": None, "rows": []}
    tgt = targets[min(max(0, target_index), len(targets) - 1)]
    ts = target_from_member(tgt)
    casters_side = "allies" if target_side == "enemies" else "enemies"
    rows = []
    for m in roster.get(casters_side) or []:
        if m.get("dead") or not m.get("local"):
            continue
        cs = caster_from_member(m)
        for est in rank(estimate(sp, cs, ts) for sp in spells_from_member(m)):
            rows.append({"caster": m.get("name", ""), **est.to_dict()})
    return {"target": {"name": ts.name, "hp": ts.hp}, "rows": rows}
