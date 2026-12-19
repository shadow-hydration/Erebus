"""Cast detection for the Combat Cam (v1.3.0): who is casting, on whom, for EVERY spell of every duelist.

Why v1.2.5 reacted almost only to the player's own cards: a cast was only "pips went down during the execution phase",
and of all the casts found in one poll only the first one was used (`casts[0]`), the others were dropped. Every
0-pip spell (blades, shields, traps, wands, most NPC basic attacks, minions) moved no pip and was never seen; an AoE
on 4 enemies was one cast, then nothing until the next pip drop.

Signals read by the State Poller (src.combat_cam.DuelReader), all per participant, all read-only:

* pips (normal + power + shadow)                      -> a card with a pip cost is being played by THIS duelist;
* HP / max HP                                         -> damage or healing landed on this duelist;
* hanging effects + auras (address list, CombatParticipant +432 / +464) with each new effect's disposition
  (SpellEffect +80: beneficial / harmful)             -> a charm, ward, trap, weakness, DoT / HoT, aura landed (added)
                                                         or was consumed (removed: a blade used by the caster, a shield
                                                         or trap hit on the target);
* stunned (+188) and seat (subcircle, +348)           -> who can act, and the order inside a team;
* duel: phase, round, first team to act (+184), the global effect of the combat resolver (bubble)  -> turn structure.

From those, `CastTracker.observe(state, now)` returns events:
  {"kind": "cast", "key", "spent", "me", "source": "pips"}                  a pip-cost card starts (caster known)
  {"kind": "hit" | "heal", "key", "pct", "me"}                               HP moved (shake, framing)
  {"kind": "land", "caster", "targets", "pcts", "effect", "aoe", "merge", "source", ...}
        a spell's result is visible: effect = hit | debuff | heal | buff | global; aoe = 2+ targets;
        caster attributed by, in order: an open pip cast of the right side, the drain heal / consumed blades of the
        caster side, the execution order (next duelist of that side who has not acted this round), any duelist of
        that side. `merge` = the same spell still landing on more targets (an AoE whose HP bars move over 2 polls).
`predict_next()` is the duelist expected to act next (execution order), so the camera can be on a 0-pip caster
BEFORE the spell lands. Nothing is one-shot: every poll is compared with the previous one, the per-round state
(`acted`, open casts) is cleared at every new round / planning phase, so detection re-arms for every following cast."""
from __future__ import annotations

from typing import Optional

EXEC_PHASES = ("pre_execution", "execution", "resolution")
GOOD, BAD, BOTH = "good", "bad", "both"
MERGE_S = 0.45                     # a second land of the same side / kind within this many seconds = the same spell
OPEN_CAST_TTL = 8.0                # a pip cast nobody saw land is forgotten after this many seconds
MAX_OPEN = 12


def _int(v) -> Optional[int]:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


class _Snap:
    __slots__ = ("hp", "max_hp", "pips", "effects", "stunned")

    def __init__(self, f):
        self.hp, self.max_hp, self.pips = _int(f.hp), _int(f.max_hp), _int(f.pips)
        eff = getattr(f, "effects", None)
        self.effects = dict(eff) if isinstance(eff, dict) else None
        self.stunned = bool(getattr(f, "stunned", False))


def diff(prev: _Snap, f) -> dict:
    """What changed for one duelist between two polls (real values only; None fields are ignored)."""
    out = {"hit": 0.0, "heal": 0.0, "spent": 0, "good_add": 0, "bad_add": 0, "good_rem": 0, "bad_rem": 0}
    hp, mx, pips = _int(f.hp), _int(f.max_hp), _int(f.pips)
    if hp is not None and prev.hp is not None and mx and mx > 0 and prev.max_hp == mx:
        d = prev.hp - hp
        if d > 0:
            out["hit"] = min(1.0, d / mx)
        elif d < 0:
            out["heal"] = min(1.0, -d / mx)
    if pips is not None and prev.pips is not None and pips < prev.pips:
        out["spent"] = prev.pips - pips
    eff = getattr(f, "effects", None)
    if isinstance(eff, dict) and prev.effects is not None:
        for addr, disp in eff.items():
            if addr not in prev.effects:
                out["bad_add" if disp == BAD else "good_add"] += 1
        for addr, disp in prev.effects.items():
            if addr not in eff:
                out["bad_rem" if disp == BAD else "good_rem"] += 1
    return out


#: v1.3.0 field diagnostics: signal -> (where it is read, a 0 value is normal, what the camera falls back to)
SIGNALS = {
    "phase": ("Duel.duel_phase", True, "duel state unreadable: the camera only orbits"),
    "round": ("Duel.round_num", True, "round changes taken from the phase changes"),
    "first_team": ("Duel +184 first_team_to_act", True, "our team assumed to act first"),
    "global_effect": ("CombatResolver +120 global effect", True, "bubbles not seen"),
    "participants": ("Duel.participant_list", False, "no duelist: the camera only orbits"),
    "hp": ("CombatParticipant.player_health", True, "impacts seen from effects / turn order only"),
    "max_hp": ("CombatParticipant.max_player_health", False, "HP changes ignored: impacts from effects / turn order"),
    "pips": ("CombatParticipant.pip_count", True, "casts found from HP / effect changes and the turn order"),
    "team": ("CombatParticipant.team_id", True, "sides unknown: targets guessed"),
    "stunned": ("CombatParticipant +188 stunned", True, "stuns ignored in the turn order"),
    "seat": ("CombatParticipant +348 subcircle", True, "list order used inside a team"),
    "effects": ("CombatParticipant +432 / +464 effect lists", False, "buffs / shields / traps not seen: HP + turn order"),
    "effects_present": ("hanging effects + auras (count)", True, ""),
    "disposition": ("SpellEffect +80 disposition", False, "effect kind unknown (counted as neutral)"),
    "positions": ("entity list scan", True, "duelists placed on the circle"),
}
OK, ZERO, NONE, ERROR = "ok", "zero", "none", "error"


def classify(value, error: Optional[BaseException] = None) -> str:
    """ok | zero | none | error of one read (an empty list / dict / 0 / False is `zero`)."""
    if error is not None:
        return ERROR
    if value is None:
        return NONE
    if isinstance(value, bool):
        return OK if value else ZERO
    if isinstance(value, (int, float)):
        return OK if value != 0 else ZERO
    if isinstance(value, (list, tuple, dict, set, str)):
        return OK if len(value) else ZERO
    return OK


class SignalHealth:
    """Per-duel counters of every Combat Cam read (ok / zero / none / error), so a field log says WHICH offset does not
    work on the user's client (v1.3.0: the EU/IT client never framed a cast and nothing said why). `record` returns a
    readable one-time message the first time a signal reads None / fails (or 0 where 0 is not normal) in a duel."""

    def __init__(self):
        self.counts: dict[str, dict[str, int]] = {}
        self.detail: dict[str, str] = {}
        self._told: set = set()

    def reset(self):
        self.counts.clear()
        self.detail.clear()
        self._told.clear()

    def record(self, name: str, value=None, error: Optional[BaseException] = None) -> Optional[str]:
        kind = classify(value, error)
        c = self.counts.setdefault(name, {})
        c[kind] = c.get(kind, 0) + 1
        where, zero_ok, fallback = SIGNALS.get(name, (name, True, ""))
        bad = kind in (NONE, ERROR) or (kind == ZERO and not zero_ok)
        if not bad or (name, kind) in self._told:
            return None
        self._told.add((name, kind))
        what = {NONE: "returned None", ERROR: "failed", ZERO: "returned 0"}[kind]
        if error is not None:
            self.detail[name] = f"{type(error).__name__}: {str(error)[:80]}"
            what += f" ({self.detail[name]})"
        return f"[combat-cam] signal {name} [{where}] {what}" + (f"; fallback: {fallback}" if fallback else "")

    def never_ok(self) -> list[str]:
        """Signals read at least once that never gave a usable (non-zero) value in this duel."""
        out = []
        for name, c in self.counts.items():
            zero_ok = SIGNALS.get(name, (name, True, ""))[1]
            good = c.get(OK, 0) + (c.get(ZERO, 0) if zero_ok else 0)
            if sum(c.values()) and not good:
                out.append(name)
        return out

    def summary(self) -> str:
        """`phase ok 41 | hp ok 160 | effects zero 160 (NEVER OK) | ...` (one line, signals in SIGNALS order)."""
        bad = set(self.never_ok())
        parts = []
        for name in list(SIGNALS) + [n for n in self.counts if n not in SIGNALS]:
            c = self.counts.get(name)
            if not c:
                continue
            txt = " ".join(f"{k} {c[k]}" for k in (OK, ZERO, NONE, ERROR) if c.get(k))
            parts.append(f"{name} {txt}" + (" (NEVER OK)" if name in bad else ""))
        return " | ".join(parts) or "no reads"


class CastTracker:
    def __init__(self):
        self.prev: dict[str, _Snap] = {}
        self.phase = ""
        self.round: Optional[int] = None
        self.acted: list[str] = []                 # duelists seen acting this round (cast or land)
        self.open: list[tuple[str, float]] = []    # pip casts not landed yet: (key, time), oldest first
        self.last_land: Optional[dict] = None
        self.fighters: dict = {}
        self.index: dict[str, int] = {}
        self.first_team: Optional[int] = None
        self.global_sig = None

    # ---- turn structure ----
    def reset_round(self):
        self.acted.clear()
        self.open.clear()
        self.last_land = None

    def team(self, key) -> Optional[int]:
        f = self.fighters.get(key)
        return f.team if f is not None else None

    def _my_team(self) -> Optional[int]:
        me = next((f for f in self.fighters.values() if f.me), None)
        return me.team if me is not None else None

    def order(self) -> list[str]:
        """Execution order: the first team to act (else ours), each team by seat (subcircle), then list order."""
        first = self.first_team if self.first_team is not None else self._my_team()

        def k(f):
            seat = getattr(f, "seat", None)
            return (0 if f.team == first else 1, f.team, seat if isinstance(seat, int) else 99, self.index.get(f.key, 0))
        return [f.key for f in sorted(self.fighters.values(), key=k)]

    def can_act(self, key) -> bool:
        f = self.fighters.get(key)
        if f is None:
            return False
        return (f.hp is None or f.hp > 0) and not getattr(f, "stunned", False)

    def predict_next(self, side: Optional[int] = None) -> Optional[str]:
        for key in self.order():
            if key in self.acted or not self.can_act(key):
                continue
            if side is None or self.team(key) == side:
                return key
        return None

    def mark_acted(self, key):
        if key and key not in self.acted:
            self.acted.append(key)

    def _other_side(self, side) -> Optional[int]:
        teams = {f.team for f in self.fighters.values() if f.team != side}
        return next(iter(teams)) if len(teams) == 1 else None

    # ---- polls ----
    def observe(self, state, now: float) -> list[dict]:
        fighters = list(getattr(state, "fighters", None) or [])
        phase = getattr(state, "phase", "") or ""
        rnd = _int(getattr(state, "round", None))
        if (self.phase in EXEC_PHASES and phase not in EXEC_PHASES) or (rnd and self.round and rnd != self.round):
            self.reset_round()
        self.fighters = {f.key: f for f in fighters}
        self.index = {f.key: i for i, f in enumerate(fighters)}
        ft = _int(getattr(state, "first_team", None))
        if ft is not None:
            self.first_team = ft
        self.open = [(k, t) for k, t in self.open if now - t <= OPEN_CAST_TTL and k in self.fighters][-MAX_OPEN:]
        events: list[dict] = []
        execute = phase in EXEC_PHASES
        changes: dict[str, dict] = {}
        if self.prev:
            for f in fighters:
                p = self.prev.get(f.key)
                if p is None:
                    continue
                d = diff(p, f)
                if execute and d["spent"]:
                    events.append({"kind": "cast", "key": f.key, "spent": d["spent"], "me": f.me, "source": "pips"})
                if d["hit"]:
                    events.append({"kind": "hit", "key": f.key, "pct": d["hit"], "me": f.me})
                elif d["heal"]:
                    events.append({"kind": "heal", "key": f.key, "pct": d["heal"], "me": f.me})
                if any(d[k] for k in ("hit", "heal", "good_add", "bad_add", "good_rem", "bad_rem")):
                    changes[f.key] = d
        rank = {k: i for i, k in enumerate(self.order())}
        casts = sorted((e for e in events if e["kind"] == "cast"), key=lambda e: rank.get(e["key"], 99))
        events = [e for e in events if e["kind"] != "cast"]
        for e in casts:                                     # execution order, so the FIFO matches the game
            self.open.append((e["key"], now))
            self.mark_acted(e["key"])
        events = casts + events
        gsig = getattr(state, "global_sig", None)
        if execute:
            events += self._lands(changes, now)
            if gsig and self.global_sig is not None and gsig != self.global_sig:
                events.append(self._land_event(list(self.fighters), {}, "global", None, {}, now))
        self.global_sig = gsig if gsig is not None else self.global_sig
        self.prev = {f.key: _Snap(f) for f in fighters}
        self.phase, self.round = phase, rnd if rnd is not None else self.round
        return events

    def _lands(self, changes: dict, now: float) -> list[dict]:
        harm: dict = {}
        good: dict = {}
        evidence: dict = {}
        healed: dict = {}
        for k, d in changes.items():
            side = self.team(k)
            if d["hit"] or d["bad_add"]:
                g = harm.setdefault(side, {"targets": [], "pcts": {}, "hit": False})
                g["targets"].append(k)
                g["pcts"][k] = d["hit"]
                g["hit"] = g["hit"] or bool(d["hit"])
            elif d["heal"] or d["good_add"] or d["bad_rem"]:
                g = good.setdefault(side, {"targets": [], "pcts": {}, "heal": False})
                g["targets"].append(k)
                g["pcts"][k] = d["heal"]
                g["heal"] = g["heal"] or bool(d["heal"])
                if d["heal"]:
                    healed.setdefault(side, []).append(k)
            if (d["good_rem"] or d["bad_rem"]) and not d["hit"] and not d["bad_add"]:
                evidence.setdefault(side, []).append(k)          # blades / weakness consumed: this side attacked
        out = []
        attack_sides = set()
        for side, g in harm.items():
            cside = self._other_side(side)
            attack_sides.add(cside)
            ev = list(healed.get(cside, [])) + list(evidence.get(cside, []))   # drain heal first, then consumed blades
            out.append(self._land_event(g["targets"], g["pcts"], "hit" if g["hit"] else "debuff", cside, ev, now))
        for side, g in good.items():
            if side in attack_sides and harm:
                continue                                  # the drain / life-steal heal is part of that attack
            out.append(self._land_event(g["targets"], g["pcts"], "heal" if g["heal"] else "buff", side,
                                        evidence.get(side, []), now))
        return out

    def _attribute(self, side, evidence, targets, harmful: bool, now: float) -> tuple[Optional[str], str]:
        for i, (k, _t) in enumerate(self.open):
            if side is None or self.team(k) == side:
                del self.open[i]
                return k, "pips"
        for k in evidence:
            if k in self.fighters:
                return k, "blades" if harmful else "evidence"
        if not harmful and len(targets) == 1 and targets[0] not in self.acted and self.can_act(targets[0]) \
                and self.predict_next(side) == targets[0]:
            return targets[0], "self"
        k = self.predict_next(side)
        if k is not None:
            return k, "order"
        alive = [f.key for f in self.fighters.values() if (side is None or f.team == side) and self.can_act(f.key)]
        return (alive[0], "side") if alive else (None, "none")

    def _land_event(self, targets, pcts, effect, side, evidence, now) -> dict:
        harmful = effect in ("hit", "debuff")
        last = self.last_land
        merge = (last is not None and now - last["t"] <= MERGE_S and last["harmful"] == harmful
                 and last["side"] == side and last["effect"] != "global" and effect != "global")
        if merge:
            caster, source = last["caster"], "merge"
        else:
            caster, source = self._attribute(side, evidence, targets, harmful, now)
        self.mark_acted(caster)
        self.last_land = {"t": now, "harmful": harmful, "side": side, "caster": caster, "effect": effect,
                          "n": len(targets) + (last["n"] if merge else 0)}
        f = self.fighters.get(caster) if caster else None
        return {"kind": "land", "caster": caster, "targets": list(targets), "pcts": dict(pcts), "effect": effect,
                "aoe": len(targets) >= 2 or (merge and self.last_land["n"] >= 2) or effect == "global",
                "merge": merge, "source": source, "pct": max([0.0] + list(pcts.values())),
                "caster_me": bool(f.me) if f is not None else False,
                "me_target": any(self.fighters[k].me for k in targets if k in self.fighters)}
