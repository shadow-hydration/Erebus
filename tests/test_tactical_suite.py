"""v1.1.0 CP3: damage / lethal calculator, round counter + roster calc inputs, boss notes persistence, multi-client
sync planning and runner (fake clients), Stats / Workspace widgets."""
import asyncio
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from src import combat_calc as CC
from src import multi_sync as MS
from src.erebus_core import XYZ


# ------------------------------------------------------------------ combat_calc
def _spell(name="Fire Cat", school="Fire", lo=100, hi=None, pips=1, rounds=0):
    return CC.SpellInfo(name, pips, [CC.DamageEffect(school, lo, hi, rounds)])


def test_plain_damage_and_floor():
    c = CC.CasterStats(damage={"Fire": 50})
    t = CC.TargetState(hp=1000)
    e = CC.estimate(_spell(lo=101), c, t)
    assert (e.min_damage, e.max_damage) == (151, 151)                    # 151.5 floored
    assert (e.crit_min, e.crit_max) == (303, 303)                        # no block: x2


def test_resist_pierce_and_boost():
    assert CC.resist_factor(40, 15) == pytest.approx(0.75)
    assert CC.resist_factor(10, 25) == 1.0                               # pierce never turns resist into a boost
    assert CC.resist_factor(-20, 50) == pytest.approx(1.2)               # boost untouched by pierce
    assert CC.resist_factor(150, 0) == 0.0
    c = CC.CasterStats(pierce={"Fire": 10})
    t = CC.TargetState(resist={"Fire": 30, "": 5})
    assert CC.estimate(_spell(lo=1000), c, t).min_damage == 800


def test_universal_fallback_and_school_lookup():
    assert CC.stat_for({"": 12.5}, "Storm") == 12.5
    assert CC.stat_for({"Storm": 30, "": 12.5}, "Storm") == 30
    assert CC.stat_for({"Universal": 7}, "Ice") == 7
    assert CC.stat_for({}, "Ice") == 0


def test_blades_traps_shields_and_stacking():
    blade = CC.Modifier(35, "Fire", "Fire Blade", "fb")
    blade2 = CC.Modifier(35, "Fire", "Fire Blade", "fb")                # identical: does not stack
    uni = CC.Modifier(20, "", "Balance Blade", "bb")
    ice_blade = CC.Modifier(40, "Ice", "Ice Blade", "ib")                # wrong school
    trap = CC.Modifier(25, "", "Feint-ish trap", "tr")
    shield = CC.Modifier(-50, "Fire", "Fire Shield", "fs")
    c = CC.CasterStats(outgoing=[blade, blade2, uni, ice_blade])
    t = CC.TargetState(incoming=[trap, shield])
    # 100 * 1.35 * 1.20 * 1.25 * 0.5 = 101.25
    assert CC.estimate(_spell(lo=100), c, t).min_damage == 101
    assert CC.stacked([CC.Modifier(-150, "")], "Fire") == 0.0            # never negative damage


@pytest.mark.parametrize("crit,block,mult", [(0, 0, 2.0), (500, 0, 2.0), (300, 100, 2 - 5 * 100 / 600), (100, 100, 1.0),
                                             (10, 400, 1.0), (300, 50, 2 - 250 / 450)])
def test_crit_multiplier(crit, block, mult):
    assert CC.crit_multiplier(crit, block) == pytest.approx(mult)


def test_random_range_dot_excluded_and_lethal_badges():
    c, t = CC.CasterStats(), CC.TargetState(hp=500)
    rnd = CC.estimate(_spell(lo=300, hi=600), c, t)
    assert (rnd.min_damage, rnd.max_damage) == (300, 600) and rnd.lethal == CC.LETHAL_CRIT    # crit min 600
    t2 = CC.TargetState(hp=700, block_rating={"Fire": 1000})            # crit barely helps
    assert CC.estimate(_spell(lo=300, hi=800), CC.CasterStats(crit_rating={"Fire": 10}), t2).lethal == CC.LETHAL_MAYBE
    assert CC.estimate(_spell(lo=900), c, t).lethal == CC.LETHAL
    assert CC.estimate(_spell(lo=10), c, t).lethal == ""
    dot = CC.SpellInfo("Burn", 2, [CC.DamageEffect("Fire", 80), CC.DamageEffect("Fire", 600, rounds=3)])
    assert CC.estimate(dot, c, t).min_damage == 80                      # the DoT is not the immediate hit
    assert CC.estimate(_spell(lo=900), c, CC.TargetState(hp=0)).lethal == ""


def test_castable_by_pips_and_rank_order():
    c = CC.CasterStats(pips=3)
    t = CC.TargetState(hp=400)
    ests = [CC.estimate(_spell("Small", lo=100, pips=1), c, t), CC.estimate(_spell("Big", lo=500, pips=5), c, t),
            CC.estimate(_spell("Kill", lo=450, pips=3), c, t)]
    assert [e.castable for e in ests] == [True, False, True]
    assert [e.spell for e in CC.rank(ests)] == ["Kill", "Big", "Small"]


def _roster():
    caster = {"name": "Main", "local": True, "dead": False, "pips": 3, "power": 1, "hp": 3000,
              "calc": {"damage": {"Fire": 100}, "pierce": {"Fire": 10}, "crit": {}, "resist": {}, "block": {},
                       "mods": [{"kind": "outgoing", "percent": 35, "school": "Fire", "name": "Fire Blade"},
                                {"kind": "incoming", "percent": -40, "school": "", "name": "Tower Shield"}]},
              "spells": [{"name": "Fire Cat", "pips": 1, "effects": [{"school": "Fire", "min": 85, "max": None}]},
                         {"name": "Meteor", "pips": 5, "effects": [{"school": "Fire", "min": 400, "max": 480}]},
                         {"name": "Heal", "pips": 2, "effects": []},
                         {"name": "broken", "effects": [{"school": "Fire"}]}]}
    remote = {"name": "Friend", "local": False, "dead": False, "spells": caster["spells"]}
    boss = {"name": "Rattlebones", "hp": 1200, "dead": False,
            "calc": {"resist": {"Fire": 30}, "block": {}, "mods": [{"kind": "incoming", "percent": 25, "school": "Fire",
                                                                       "name": "Fire Trap"}]}}
    minion = {"name": "Minion", "hp": 50, "dead": True}
    return {"round": 4, "allies": [caster, remote], "enemies": [minion, boss]}


def test_kill_table_from_roster_payload():
    k = CC.kill_table(_roster())
    assert k["target"] == {"name": "Rattlebones", "hp": 1200}           # dead minion skipped
    assert [r["caster"] for r in k["rows"]] == ["Main", "Main"]         # remote client: no local hand
    meteor, cat = k["rows"]
    # 400 * 1.35 (blade) * 2.0 (damage) * 1.25 (trap) * (1 - (30 - 10)/100) = 1080 ; 480 -> 1296
    assert (meteor["spell"], meteor["min_damage"], meteor["max_damage"]) == ("Meteor", 1080, 1296)
    assert meteor["lethal"] == CC.LETHAL_CRIT and meteor["castable"]    # pips 3 + 2 * power 1 = 5
    assert cat["min_damage"] == 229
    caster = CC.caster_from_member(_roster()["allies"][0])
    assert caster.pips == 5 and len(caster.outgoing) == 1               # incoming mods belong to the target role
    assert CC.kill_table({"allies": [], "enemies": []}) == {"target": None, "rows": []}


# ------------------------------------------------------------------ roster readers
def test_roster_calc_readers_with_fake_participant():
    from src import duel_roster as DR

    class Eff:
        def __init__(self, code, param, school_id, tid=0, rounds=0, subs=()):
            self.code, self.param, self.school_id, self.tid, self.rounds, self.subs = code, param, school_id, tid, rounds, subs

        async def effect_type(self): return self.code
        async def effect_param(self): return self.param
        async def damage_type(self): return self.school_id
        async def spell_template_id(self): return self.tid
        async def num_rounds(self): return self.rounds
        async def maybe_effect_list(self): return list(self.subs)

    FIRE, ICE = 2343174, 72777

    class Rank:
        async def spell_rank(self): return 4

    class Spell:
        def __init__(self, effects): self.effects = effects
        async def spell_effects(self): return self.effects
        async def template_id(self): return 0
        async def spell_template(self): return None
        async def rank(self): return Rank()

    class Hand:
        async def spell_list(self):
            return [Spell([Eff(1, 300, FIRE)]),
                    Spell([Eff(0, 0, 0, subs=[Eff(1, 200, ICE), Eff(1, 500, ICE)])]),     # random: range
                    Spell([Eff(76, 90, FIRE, rounds=3)]),
                    Spell([Eff(3, 400, 0)])]                                              # heal: no damage

    class Part:
        async def hand(self): return Hand()
        async def hanging_effects(self): return [Eff(28, 35, FIRE), Eff(23, -50, 0), Eff(3, 10, 0)]
        async def aura_effects(self): return [Eff(28, 15, 0)]

    async def go():
        spells = await DR.read_hand_spells(None, Part())
        mods = await DR.read_modifiers(None, Part())
        return spells, mods
    spells, mods = asyncio.run(go())
    assert [s["effects"] for s in spells] == [
        [{"school": "Fire", "min": 300.0, "max": None, "rounds": 0}],
        [{"school": "Ice", "min": 200.0, "max": 500.0, "rounds": 0}],
        [{"school": "Fire", "min": 90.0, "max": None, "rounds": 3}]]
    assert all(s["pips"] == 4 for s in spells)
    assert [(m["kind"], m["percent"], m["school"], m["aura"]) for m in mods] == [
        ("outgoing", 35.0, "Fire", False), ("incoming", -50.0, "", False), ("outgoing", 15.0, "", True)]
    assert DR.school_map([0.25, 0, 0.1], universal=0.05) == {"Fire": 25.0, "Storm": 10.0, "": 5.0}


def test_duel_round_reader_tolerates_missing_duel():
    from src import duel_roster as DR

    class Duel:
        async def round_num(self): return 7

    class C:
        duel = Duel()
    assert asyncio.run(DR.duel_round(C())) == 7
    assert asyncio.run(DR.duel_round(object())) == 0


# ------------------------------------------------------------------ boss notes
def test_boss_notes_merge_save_and_reload(tmp_path):
    from src.boss_notes import BossNotes, norm
    bundled = tmp_path / "bundled.json"
    bundled.write_text(json.dumps({"schema": 1, "bosses": {"Malistaire": {"cheats": ["shipped line"], "notes": ""}}}),
                       encoding="utf-8")
    user = tmp_path / "user" / "boss_cheats.json"
    s = BossNotes(bundled, user)
    assert s.get("malistaire  the undying") is None and s.get("MALISTAIRE").source == "bundled"
    e = s.set("Rattlebones (Rank 3)", ["Casts a shield when hit by Fire", "", "  "], "  bring Ice  ")
    assert e.cheats == ["Casts a shield when hit by Fire"] and e.notes == "bring Ice"
    assert norm("Rattlebones (Rank 3)") == norm("rattlebones") == "rattlebones"
    s.set("Malistaire", ["my own"], "")                                  # user entry wins over the shipped one
    again = BossNotes(bundled, user)
    assert again.get("rattlebones").cheats == ["Casts a shield when hit by Fire"]
    assert again.get("Malistaire").cheats == ["my own"]
    assert again.names() == ["Malistaire", "Rattlebones (Rank 3)"]
    assert again.delete("malistaire") and again.get("Malistaire").source == "bundled"
    assert not again.delete("nobody")
    assert user.with_suffix(".json.bak").exists()
    with pytest.raises(ValueError):
        again.set("   ", [], "")


def test_boss_notes_corrupt_files_are_ignored(tmp_path):
    from src.boss_notes import BossNotes
    b, u = tmp_path / "b.json", tmp_path / "u.json"
    b.write_text("{oops", encoding="utf-8")
    u.write_text(json.dumps({"bosses": {"X": "not-a-dict", "Y": {"cheats": "no-list", "notes": 5}}}), encoding="utf-8")
    s = BossNotes(b, u)
    assert s.get("X") is None and s.get("Y").cheats == [] and s.get("Y").notes == "5"


def test_shipped_boss_file_is_structure_only():
    from src.boss_notes import bundled_path
    data = json.loads(bundled_path().read_text(encoding="utf-8"))
    assert data["schema"] == 1 and data["bosses"] == {}


# ------------------------------------------------------------------ multi-client sync: planning
def test_formation_never_stacks_followers():
    pts = MS.formation(8, 90)
    assert len(set((round(x), round(y)) for x, y in pts)) == 8
    assert all(85 <= (x * x + y * y) ** 0.5 <= 185 for x, y in pts)
    assert MS.formation(0) == []


def test_follow_plan_actions():
    L = MS.ClientState("L", "WC/Hub", (0, 0, 0))
    fs = [MS.ClientState("near", "WC/Hub", (100, 0, 0)), MS.ClientState("far", "WC/Hub", (5000, 0, 0)),
          MS.ClientState("zone", "WC/Commons", (0, 0, 0)), MS.ClientState("fight", "WC/Hub", (5000, 0, 0), in_combat=True),
          MS.ClientState("load", "", None, loading=True)]
    plan = {k: (a, x) for k, a, x in MS.follow_plan(L, fs)}
    assert plan["near"] == ("stay", "close") and plan["far"][0] == "teleport"
    assert plan["zone"] == ("travel", "WC/Hub") and plan["fight"] == ("stay", "in_combat")
    assert plan["load"] == ("stay", "loading")
    assert MS.follow_plan(L, fs, force=True)[0][1] == "teleport"           # sync teleport moves the near one too
    gone = MS.ClientState("L", "WC/Hub", None, loading=True)
    assert {a for _k, a, _x in MS.follow_plan(gone, fs)} == {"stay"}


def test_potion_rule_matches_auto_potion():
    ok = MS.potion_status(900, 1000, 500, 600, 100, 3)
    assert not ok["needs"] and ok["hp_pct"] == 90
    low_hp = MS.potion_status(500, 1000, 500, 600, 100, 3)
    assert low_hp["needs"] and low_hp["can_drink"]
    low_mana = MS.potion_status(1000, 1000, 100, 600, 100, 0)              # 0.23*600+16 = 154 > 100
    assert low_mana["needs"] and not low_mana["can_drink"]
    assert not MS.potion_status(0, 0, 0, 0, 1, 1)["needs"]


def test_join_order():
    assert MS.join_order(["A", "B", "C", "D"], "A", ["C", "X", "B"]) == ["C", "B", "D"]
    assert MS.join_order(["A", "B"], "A") == ["B"]


# ------------------------------------------------------------------ multi-client sync: runner on fakes
class _Stats:
    def __init__(self, hp, mhp, mana, mmana, pots):
        self.v = (hp, mhp, mana, mmana, pots)

    async def current_hitpoints(self): return self.v[0]
    async def max_hitpoints(self): return self.v[1]
    async def current_mana(self): return self.v[2]
    async def max_mana(self): return self.v[3]
    async def reference_level(self): return 100
    async def potion_charge(self): return self.v[4]


class _Body:
    def __init__(self, c): self.c = c
    async def position(self): return XYZ(*self.c.pos)


class _C:
    def __init__(self, title, zone, pos, combat=False, stats=None, joins_after=None):
        self.title, self.zone, self.pos, self.combat = title, zone, pos, combat
        self.body, self.stats = _Body(self), stats or _Stats(1000, 1000, 600, 600, 2)
        self.joins_after = joins_after         # number of in_battle polls after a teleport until it is in the duel
        self.polls = 0

    async def zone_name(self): return self.zone
    async def is_loading(self): return False

    async def in_battle(self):
        if self.joins_after is not None and self.polls is not None:
            self.polls += 1
            if self.polls > self.joins_after:
                self.combat = True
        return self.combat


def _runner(clients, leader):
    log = {"tp": [], "travel": [], "x": [], "drink": [], "status": []}

    async def tp(c, xyz):
        log["tp"].append((c.title, tuple(round(v) for v in xyz)))
        c.pos = xyz
        if c.joins_after is not None:
            c.polls = 0

    async def travel(c, zone): log["travel"].append((c.title, zone))
    async def press(cs): log["x"].append([c.title for c in cs])
    async def drink(c): log["drink"].append(c.title)
    async def no_sleep(_s): await asyncio.sleep(0)

    r = MS.MultiSync(get_clients=lambda: clients, get_leader=lambda: leader, notify=log["status"].append,
                     log=lambda *a: None, teleport=tp, travel=travel, press_x=press, drink=drink, sleep=no_sleep)
    return r, log


def test_sync_teleport_and_travel():
    L = _C("L", "WC/Hub", (0, 0, 0))
    a, b, c = _C("A", "WC/Hub", (50, 0, 0)), _C("B", "WC/Commons", (0, 0, 0)), _C("C", "WC/Hub", (0, 0, 0), combat=True)
    r, log = _runner([L, a, b, c], L)

    async def go():
        await r.sync_teleport()
        await asyncio.sleep(0)                       # let the travel task run
    asyncio.run(go())
    assert [t for t, _ in log["tp"]] == ["A"] and log["travel"] == [("B", "WC/Hub")]
    st = log["status"][-1]
    assert st["action"] == "teleport" and st["moved"] == 2 and st["total"] == 3 and st["skipped"] == {"C": "in_combat"}


def test_follow_toggle_and_no_client():
    L = _C("L", "WC/Hub", (0, 0, 0))
    r, log = _runner([L, _C("A", "WC/Hub", (5000, 0, 0))], L)

    async def go():
        assert r.toggle_follow() and r.following()
        for _ in range(5):
            await asyncio.sleep(0)
        assert not r.toggle_follow()
    asyncio.run(go())
    assert log["tp"] and log["status"][0]["state"] == "on" and log["status"][-1]["state"] == "off"
    r2, log2 = _runner([], None)
    asyncio.run(asyncio.sleep(0))
    assert not r2.toggle_follow() and log2["status"][-1]["state"] == "no_client"


def test_mass_interact_and_potions():
    L = _C("L", "WC/Hub", (0, 0, 0), stats=_Stats(400, 1000, 600, 600, 2))
    A = _C("A", "WC/Hub", (0, 0, 0), stats=_Stats(1000, 1000, 600, 600, 0))
    B = _C("B", "WC/Hub", (0, 0, 0), combat=True, stats=_Stats(100, 1000, 600, 600, 3))
    r, log = _runner([L, A, B], L)
    asyncio.run(r.mass_interact())
    assert log["x"] == [["L", "A", "B"]]
    rows = asyncio.run(r.potion_check(drink=True))
    assert [(x["client"], x["needs"], x["drank"]) for x in rows] == [("L", True, True), ("A", False, False),
                                                                   ("B", True, False)]      # never during combat
    assert log["drink"] == ["L"]


def test_staggered_join_order_and_timeouts():
    L = _C("L", "WC/Hub", (10, 20, 0), combat=True)
    A = _C("A", "WC/Hub", (500, 0, 0), joins_after=2)
    B = _C("B", "WC/Hub", (900, 0, 0), joins_after=None)        # never joins -> timeout
    C = _C("C", "WC/Other", (0, 0, 0))
    D = _C("D", "WC/Hub", (0, 0, 0), combat=True)
    r, log = _runner([L, A, B, C, D], L)
    res = asyncio.run(r.staggered_join(order=["B", "A"], delay=0.1, timeout=1.0))
    assert res == [("B", "timeout"), ("A", "joined"), ("C", "other_zone"), ("D", "already")]
    assert [t for t, _ in log["tp"]] == ["B", "A"] and all(p == (10, 20, 0) for _t, p in log["tp"])
    assert log["status"][-1]["state"] == "done"


# ------------------------------------------------------------------ widgets
_KEEP = []


def _app():
    from PyQt6.QtWidgets import QApplication
    from src.ui import theme
    app = QApplication.instance() or QApplication([])
    _KEEP[:] = [app]                      # a QApplication nobody references is destroyed at once
    app.setStyleSheet(theme.build_qss())
    return app


def test_kill_calculator_widget_renders_lethal_badges():
    from src.ui.widgets.tactical import KillCalculator
    _app()
    w = KillCalculator()
    w.set_roster(_roster())
    assert w.round_label.text() == "Round 4"
    assert w.target.count() == 1 and w.target.currentText() == "Rattlebones"
    assert w.table.rowCount() == 2 and w.table.item(0, 1).text() == "Meteor"
    assert w.table.item(0, 5).text() in ("LETHAL (crit)", "LETALE (critico)")
    w.set_roster({})
    assert w.table.rowCount() == 0


def test_boss_notes_widget_edit_flow(tmp_path):
    from PyQt6.QtWidgets import QDialog
    from src.boss_notes import BossNotes as Store
    from src.ui.widgets.tactical import BossNotes
    _app()
    store = Store(tmp_path / "none.json", tmp_path / "u.json")
    w = BossNotes(store)
    w.set_enemies(["Rattlebones", "Minion"])
    assert w.enemy.currentText() == "Rattlebones" and not w.del_btn.isEnabled()

    class Dlg:
        def exec(self): return QDialog.DialogCode.Accepted
        def values(self): return "Rattlebones", ["Shields on Fire"], "Use Ice"
    assert w.edit(dialog=Dlg())
    assert store.get("rattlebones").cheats == ["Shields on Fire"] and "Shields on Fire" in w.view.text()
    assert w.del_btn.isEnabled()
    w.set_enemies(["Minion", "Rattlebones"])
    assert w.enemy.currentText() == "Rattlebones"                         # the one with notes is picked
    assert w.delete() and store.get("Rattlebones") is None


def test_sync_bar_routes_actions_and_shows_status():
    from src.ui.controller import MockController
    from src.ui.widgets.sync_bar import SyncBar, status_text
    _app()
    ctl = MockController()
    ctl.mock_sync = {"potion": {"rows": [{"client": "P1", "hp_pct": 50, "mana_pct": 20, "potions": 2.0, "needs": True,
                                          "drank": True}]}}
    bar = SyncBar(ctl)
    ctl._set(0x3C4D, hook_state="ok")                  # sync needs 2 hooked clients (locked with 1)
    bar.follow_btn.click()
    assert ctl.log[-1] == ("sync", "follow", {}) and bar.follow_btn.isChecked()
    bar.follow_btn.click()
    assert not bar.follow_btn.isChecked()
    bar.teleport_btn.click(); bar.interact_btn.click()
    bar.drink.setChecked(True); bar.potion_btn.click()
    assert ctl.log[-1] == ("sync", "potion", {"drink": True}) and "P1" in bar.status.text()
    bar.join_btn.click()
    assert ctl.log[-1][1] == "join" and ctl.log[-1][2]["delay"] == 1.2
    assert "2" in status_text({"action": "join", "state": "done", "result": [("A", "joined"), ("B", "already")]})


def test_stats_and_workspace_pages_host_the_new_panels():
    from src.ui.controller import MockController
    from src.ui.pages.stats import StatsPage
    from src.ui.pages.workspace import WorkspacePage
    _app()
    ctl = MockController()
    page = StatsPage(ctl, widget_tags={})
    ctl.roster_changed.emit(_roster())
    assert page.kill_calc.table.rowCount() == 2
    assert page.boss_notes.enemy.findText("Rattlebones") >= 0
    ws = WorkspacePage(ctl)
    assert ws.sync_bar is not None
