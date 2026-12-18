"""Erebus v1.2.0: Dynamic Chameleon palettes + low-HP rim, choreographed formations, Post-Duel Report / DPS meter.
No game, no network: every client is a stub; names are placeholders."""
from __future__ import annotations

import asyncio
import json
import math
import os
import re
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from src import chameleon as CH
from src import duel_report as DR
from src import formations as F
from src import multi_sync as MS

ROOT = Path(__file__).resolve().parents[1]
_KEEP = []


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _app():
    from PyQt6.QtWidgets import QApplication
    from src.ui import theme
    app = QApplication.instance() or QApplication([])
    _KEEP[:] = [app]
    app.setStyleSheet(theme.build_qss())
    return app


# ====================================================================== 1. Dynamic Chameleon
REQUIRED_WORLDS = ("wizardcity", "krokotopia", "marleybone", "mooshu", "dragonspyre", "celestia", "zafaria", "avalon",
                   "azteca", "khrysalis", "polaris", "mirage", "empyrea", "karamelle", "lemuria", "novus", "wallaru",
                   "ahmarra", "darkmoor")


@pytest.mark.parametrize("world", REQUIRED_WORLDS)
def test_every_required_world_has_a_readable_palette(world):
    from src.ui import theme
    p = CH.palette_for(world)
    assert p is not None and p["world"] == world and p["label"]
    for surface in (CH.BG, CH.GLASS_LIGHT, theme.glass_card_hex(0.2), theme.glass_card_hex(1.0), theme.BG, theme.CARD):
        assert CH.contrast(p["accent"], surface) >= 4.5, (world, surface)
    for fill in (p["primary"], p["primary_hover"], p["primary_pressed"]):
        assert CH.contrast(p["primary_fg"], fill) >= 4.5, (world, fill)
    assert all(re.fullmatch(r"#[0-9A-F]{6}", p[k]) for k in CH.PALETTE_KEYS)


def test_palettes_are_distinct():
    accents = [CH.palette_for(w)["accent"] for w in CH.WORLD_BASE]
    assert len(set(accents)) == len(accents)


@pytest.mark.parametrize("zone, world", [
    ("WizardCity/WC_Hub", "wizardcity"), ("Ahmarra/AH_Z07_AkashicCityB", "ahmarra"),
    ("Ahmarra/Interiors/AH_Z07I07_SomeInterior", "ahmarra"), ("DragonSpire/DS_Hub", "dragonspyre"),
    ("Krokotopia/KT_Hub", "krokotopia"), ("Darkmoor/DM_Z01_Castle", "darkmoor"), ("MooShu/MS_Hub", "mooshu"),
    ("Housing_WC_RavenwoodHouse/Interior", "wizardcity"), ("Housing_Unknown/Something", ""), ("", ""),
    ("SomeNewWorld/XX_Z01", ""), ("wallaru\\WL_Hub", "wallaru")])
def test_world_of_zone(zone, world):
    assert CH.world_of_zone(zone) == world


def test_unknown_world_falls_back_to_user_accent():
    assert CH.palette_for("") is None and CH.palette_for("nowhere") is None


def test_blend_and_easing():
    a, b = CH.palette_for("wizardcity"), CH.palette_for("dragonspyre")
    assert CH.blend(a, b, 0) == {**{k: a[k] for k in CH.PALETTE_KEYS}, "world": "dragonspyre", "label": "Dragonspyre"}
    assert {k: CH.blend(a, b, 1)[k] for k in CH.PALETTE_KEYS} == {k: b[k] for k in CH.PALETTE_KEYS}
    mid = CH.blend(a, b, 0.5)["accent"]
    assert mid not in (a["accent"], b["accent"])
    assert CH.ease(0) == 0 and CH.ease(1) == 1 and 0.4 < CH.ease(0.5) < 0.6 and CH.ease(0.25) < 0.25


def test_transition_steps_adapt_to_restyle_cost():
    assert CH.transition_steps(0) >= 10                       # unknown cost: fluid
    assert CH.transition_steps(5) >= 10
    assert CH.transition_steps(100) == 2                      # heavy window: 2 steps, never a stutter
    assert 2 <= CH.transition_steps(40) <= 5


def test_low_hp_and_pulse():
    assert CH.low_hp(240, 1000) and not CH.low_hp(250, 1000) and not CH.low_hp(0, 1000)
    assert not CH.low_hp(None, 1000) and not CH.low_hp(10, 0) and not CH.low_hp("x", 5)
    vals = [CH.pulse_alpha(t / 10) for t in range(0, 17)]
    assert min(vals) == CH.PULSE_MIN and max(vals) <= CH.PULSE_MAX and max(vals) > CH.PULSE_MIN + 50


def test_theme_apply_palette_keeps_user_preset():
    from src.ui import theme
    theme.set_accent("emerald")
    theme.set_theme("liquid_glass")
    try:
        p = CH.palette_for("celestia")
        theme.apply_palette(p)
        assert theme.ACCENT == p["accent"] and theme.ACCENT_NAME == "emerald" and theme.glass_tint() == p["tint"]
        assert p["accent"].lower() in theme.build_qss().lower()
        theme.apply_palette(None)
        assert theme.ACCENT == theme.ACCENT_PRESETS["emerald"]["accent"] and theme.WORLD_PALETTE is None
    finally:
        theme.apply_palette(None); theme.set_accent("steel"); theme.set_theme("classic")


def test_chameleon_controller_transitions_and_restores():
    from src.ui import theme
    from src.ui.chameleon_ctl import ChameleonController
    from src.ui.controller import MockController
    from PyQt6.QtWidgets import QWidget
    _app()
    ctl = MockController()
    host = QWidget(); host.resize(300, 200)
    theme.set_accent("steel"); theme.set_theme("liquid_glass")
    try:
        cc = ChameleonController(ctl, host, duration_ms=10)
        ctl.push_duel_live({"client": "Wizard A", "zone": "Ahmarra/AH_Z07_X", "in_battle": False, "hp": 100, "max_hp": 100})
        assert cc.world == "" and theme.WORLD_PALETTE is None                          # toggle off: nothing
        ctl.save_local_setting("glass_world_tint", True)
        cc.refresh()
        while cc.timer.isActive():
            cc._advance()
        assert cc.world == "ahmarra" and theme.ACCENT == CH.palette_for("ahmarra")["accent"]
        ctl.push_duel_live({"client": "Wizard A", "zone": "Housing_Unknown/X", "in_battle": False})
        while cc.timer.isActive():
            cc._advance()
        assert cc.world == "" and theme.ACCENT == theme.ACCENT_PRESETS["steel"]["accent"]   # graceful fallback
        # low-HP rim: only in battle, under 25 %, with its toggle on
        ctl.save_local_setting("glass_low_hp", True)
        ctl.push_duel_live({"client": "Wizard A", "zone": "", "in_battle": True, "hp": 100, "max_hp": 1000})
        assert cc.overlay.isVisibleTo(host)
        ctl.push_duel_live({"client": "Wizard A", "zone": "", "in_battle": True, "hp": 600, "max_hp": 1000})
        assert not cc.overlay.isVisibleTo(host)
        ctl.push_duel_live({"client": "Wizard A", "zone": "", "in_battle": False, "hp": 100, "max_hp": 1000})
        assert not cc.overlay.isVisibleTo(host)
        theme.set_theme("classic"); ctl.theme_changed.emit("classic")                   # classic theme: off
        ctl.push_duel_live({"client": "Wizard A", "zone": "", "in_battle": True, "hp": 100, "max_hp": 1000})
        assert not cc.overlay.isVisibleTo(host)
        cc.overlay.grab()
    finally:
        theme.apply_palette(None); theme.set_accent("steel"); theme.set_theme("classic")


def test_settings_page_glass_toggles_are_live_and_default_off():
    from src.settings_manager import DEFAULT_SETTINGS
    from src.ui.controller import MockController
    from src.ui.pages.settings import SettingsPage
    _app()
    assert DEFAULT_SETTINGS["glass_world_tint"] is False and DEFAULT_SETTINGS["glass_low_hp"] is False
    ctl = MockController()
    st = SettingsPage(ctl)
    assert not st.world_tint.isChecked() and not st.low_hp.isChecked()
    st.world_tint.setChecked(True); st.low_hp.setChecked(True)
    assert ctl.setting("glass_world_tint") is True and ctl.setting("glass_low_hp") is True
    assert "glass_world_tint" not in st.w and "glass_low_hp" not in st.w


# ====================================================================== 2. Formations
def _fwd(yaw):
    (fx, fy), _r = F.basis(yaw)
    return fx, fy


def test_basis_matches_radar_heading():
    from src.radar import heading
    for yaw in (0.0, 0.7, -2.1, math.pi):
        (fx, fy), (rx, ry) = F.basis(yaw)
        assert (fx, fy) == pytest.approx(heading(yaw))
        assert fx * rx + fy * ry == pytest.approx(0) and fx * ry - fy * rx == pytest.approx(-1)   # right-handed


@pytest.mark.parametrize("n", [1, 2, 3])
@pytest.mark.parametrize("kind", F.FORMATIONS)
def test_every_formation_gives_one_slot_per_follower_and_no_overlap(kind, n):
    offs = F.offsets(kind, n, yaw=0.4, spacing=100, t=3.0)
    assert len(offs) == n
    pts = [(0.0, 0.0)] + [(dx, dy) for dx, dy, _dz in offs]                         # leader included
    for i in range(len(pts)):
        for j in range(i + 1, len(pts)):
            assert math.dist(pts[i], pts[j]) >= 40.0, (kind, n, pts)
    assert all(dz == 0 for _x, _y, dz in offs)


def test_stack_is_the_classic_ring():
    got = [v for o in F.offsets("stack", 4, spacing=90) for v in o[:2]]
    assert got == pytest.approx([v for o in MS.formation(4, 90) for v in o], abs=1e-9)


@pytest.mark.parametrize("yaw", [0.0, 1.0, -2.5])
def test_v_formation_behind_left_right(yaw):
    fx, fy = _fwd(yaw)
    (_f, (rx, ry)) = F.basis(yaw)
    offs = F.offsets("v", 4, yaw=yaw, spacing=100)
    backs = [-(dx * fx + dy * fy) for dx, dy, _ in offs]
    sides = [dx * rx + dy * ry for dx, dy, _ in offs]
    assert all(b > 0 for b in backs)                                               # all behind the leader
    assert sides[0] < 0 < sides[1] and sides[2] < 0 < sides[3]                     # left, right, left, right
    assert backs[2] > backs[0] and abs(sides[2]) > abs(sides[0])                   # second pair further back / out


@pytest.mark.parametrize("yaw", [0.0, 2.0])
def test_bodyguards_at_the_sides(yaw):
    fx, fy = _fwd(yaw)
    (_f, (rx, ry)) = F.basis(yaw)
    offs = F.offsets("bodyguard", 2, yaw=yaw, spacing=100)
    for dx, dy, _ in offs:
        assert abs(dx * fx + dy * fy) < 1e-6 and abs(dx * rx + dy * ry) == pytest.approx(100)
    assert (offs[0][0] * rx + offs[0][1] * ry) * (offs[1][0] * rx + offs[1][1] * ry) < 0


@pytest.mark.parametrize("yaw", [0.0, 0.9, 3.0])
def test_single_file_opposite_to_yaw(yaw):
    fx, fy = _fwd(yaw)
    offs = F.offsets("file", 3, yaw=yaw, spacing=80)
    for i, (dx, dy, _) in enumerate(offs, 1):
        assert (dx, dy) == pytest.approx((-fx * 80 * i, -fy * 80 * i))


def test_formation_rotates_with_yaw():
    a = F.offsets("v", 2, yaw=0.0, spacing=100)
    b = F.offsets("v", 2, yaw=math.pi / 2, spacing=100)
    for (ax, ay, _), (bx, by, _) in zip(a, b):
        ang = math.atan2(by, bx) - math.atan2(ay, ax)
        assert math.remainder(ang, math.tau) == pytest.approx(-math.pi / 2)        # same shape, turned with the leader
        assert math.hypot(ax, ay) == pytest.approx(math.hypot(bx, by))


def test_orbit_turns_with_time_and_keeps_distance():
    a = F.offsets("orbit", 3, spacing=100, t=0.0)
    b = F.offsets("orbit", 3, spacing=100, t=10.0)
    ra = {round(math.hypot(x, y), 6) for x, y, _ in a}
    assert len(ra) == 1 and ra == {round(math.hypot(x, y), 6) for x, y, _ in b}
    turn = math.degrees(math.atan2(b[0][1], b[0][0]) - math.atan2(a[0][1], a[0][0]))
    assert math.remainder(turn, 360) == pytest.approx(F.ORBIT_DEG_S * 10)
    assert F.follow_interval("orbit", 1.5) == F.ORBIT_TICK_S and F.follow_interval("v", 1.5) == 1.5


def test_spacing_clamped_and_resolve():
    assert F.clamp_spacing(5) == F.MIN_SPACING and F.clamp_spacing(9999) == F.MAX_SPACING
    assert F.clamp_spacing("bad") == F.DEFAULT_SPACING and F.clamp_spacing(float("nan")) == F.DEFAULT_SPACING
    assert F.resolve("V") == "v" and F.resolve("nope") == "stack"


def _state(key, pos, zone="Z", yaw=None, **kw):
    return MS.ClientState(key, zone, pos, yaw=yaw, **kw)


@pytest.mark.parametrize("n", [2, 3, 4])
def test_follow_plan_places_followers_in_the_formation(n):
    leader = _state("L", (1000.0, 2000.0, 5.0), yaw=0.0)
    followers = [_state(f"F{i}", (5000.0, 5000.0, 0.0)) for i in range(n - 1)]
    plan = MS.follow_plan(leader, followers, kind="file", spacing=100)
    assert [a for _k, a, _x in plan] == ["teleport"] * (n - 1)
    for i, (_k, _a, xyz) in enumerate(plan, 1):
        assert xyz == pytest.approx((1000.0, 2000.0 + 100 * i, 5.0))                # yaw 0 faces -y: file goes +y
    # shaped formation: a follower already on its slot stays; one 300+ away from it is re-placed
    on_slot = [_state("F0", (1000.0, 2100.0, 5.0))]
    assert MS.follow_plan(leader, on_slot, kind="file", spacing=100)[0][1] == "stay"
    off = [_state("F0", (1000.0, 2500.0, 5.0))]
    assert MS.follow_plan(leader, off, kind="file", spacing=100)[0][1] == "teleport"
    # stack keeps the classic rule
    near = [_state("F0", (1100.0, 2000.0, 5.0))]
    assert MS.follow_plan(leader, near, kind="stack")[0][1] == "stay"


def test_follow_plan_never_moves_fighting_or_loading_clients():
    leader = _state("L", (0.0, 0.0, 0.0), yaw=0.0)
    fs = [_state("A", (900.0, 0, 0), in_combat=True), _state("B", (900.0, 0, 0), loading=True),
          _state("C", (900.0, 0, 0), zone="Other")]
    assert [a for _k, a, _x in MS.follow_plan(leader, fs, kind="orbit", t=2.0)] == ["stay", "stay", "travel"]


def test_multisync_formation_runtime():
    moved = {}
    notes = []

    class Body:
        def __init__(self, pos, yaw):
            self.pos, self._yaw = pos, yaw

        async def position(self):
            class P:
                pass
            p = P(); p.x, p.y, p.z = self.pos
            return p

        async def yaw(self):
            return self._yaw

    class C:
        def __init__(self, title, pos, yaw=0.0):
            self.title, self.body = title, Body(pos, yaw)

        async def zone_name(self): return "Z"
        async def is_loading(self): return False
        async def in_battle(self): return False

    leader = C("Wizard L", (0.0, 0.0, 0.0), yaw=math.pi)
    others = [C("Wizard A", (9000.0, 0, 0)), C("Wizard B", (9000.0, 0, 0))]

    async def tp(c, xyz):
        moved[c.title] = xyz

    async def noop(*_a):
        return None
    ms = MS.MultiSync(get_clients=lambda: [leader, *others], get_leader=lambda: leader, notify=notes.append,
                      log=lambda *_a: None, teleport=tp, travel=noop, press_x=noop, drink=noop, clock=lambda: 0.0)
    assert ms.set_formation("bodyguard", 120) == {"formation": "bodyguard", "spacing": 120.0}
    assert notes[-1]["action"] == "formation"
    run(ms.sync_teleport())
    a, b = moved["Wizard A"], moved["Wizard B"]
    assert math.hypot(*a[:2]) == pytest.approx(120) and math.hypot(*b[:2]) == pytest.approx(120)
    assert a[0] == pytest.approx(-b[0]) and a[1] == pytest.approx(0, abs=1e-6)       # facing +y: sides are -x / +x


def test_sync_bar_formation_selector():
    from src.ui.controller import MockController
    from src.ui.widgets.sync_bar import SyncBar, status_text
    _app()
    ctl = MockController()
    bar = SyncBar(ctl)
    assert bar.formation.currentData() == "stack" and bar.spacing.value() == 90
    assert [bar.formation.itemData(i) for i in range(bar.formation.count())] == list(F.FORMATIONS)
    bar.set_client_count(1)
    assert not bar.formation.isEnabled()
    bar.set_client_count(2)
    assert bar.formation.isEnabled() and bar.spacing.isEnabled()
    bar.formation.setCurrentIndex(bar.formation.findData("orbit"))
    assert ctl.setting("sync_formation") == "orbit"
    assert ("sync", "formation", {"formation": "orbit", "spacing": 90.0}) in ctl.log
    bar.spacing.setValue(200); bar._spacing_timer.timeout.emit()
    assert ctl.setting("sync_formation_spacing") == 200
    bar2 = SyncBar(ctl)
    assert bar2.formation.currentData() == "orbit" and bar2.spacing.value() == 200
    assert "200" in status_text({"action": "formation", "state": "set", "formation": "v", "spacing": 200})


# ====================================================================== 3. Post-Duel Report
def _o(key, side, hp, pips, mx=1000, me=False, name=None):
    return DR.FighterObs(key, name or f"P{key}", side, hp, mx, pips, me=me, local=me)


def _duel():
    """Wizard A (me) + Wizard B vs Boss X + Minion Y: casts by pip spends, hits after the animation."""
    r = DR.DuelRecorder()
    t = 0.0
    r.start(t, client="Wizard A", zone="Ahmarra/AH_Z01")

    def tick(dt, a, b, x, y, rnd=1):
        nonlocal t
        t += dt
        r.observe([_o("a", "ally", a[0], a[1], me=True, name="Wizard A"), _o("b", "ally", b[0], b[1], name="Wizard B"),
                   _o("x", "enemy", x[0], x[1], mx=5000, name="Boss X"), _o("y", "enemy", y[0], y[1], mx=800, name="Minion Y")],
                  t, rnd)
    tick(0, (1000, 3), (900, 3), (5000, 2), (800, 2))
    tick(0.5, (1000, 0), (900, 3), (5000, 2), (800, 2), 1)     # A spends 3 pips (cast)
    tick(0.5, (1000, 0), (900, 3), (3800, 2), (800, 2), 1)     # 1200 on the boss -> A
    tick(0.5, (1000, 0), (900, 1), (3800, 2), (800, 2), 1)     # B spends 2 pips
    tick(0.5, (1000, 0), (900, 1), (3800, 2), (300, 2), 1)     # 500 on the minion -> B
    tick(0.5, (1000, 0), (900, 1), (3800, 0), (300, 2), 2)     # boss casts
    tick(0.5, (400, 0), (900, 1), (3800, 0), (300, 2), 2)      # 600 on A -> boss
    tick(9.0, (400, 1), (900, 2), (3500, 1), (300, 3), 3)      # 300 boss drop, no fresh cast (DoT) -> unattributed
    tick(0.5, (500, 1), (900, 2), (3500, 1), (300, 3), 3)      # A healed 100
    tick(0.5, (500, 0), (900, 2), (3500, 1), (300, 3), 3)      # A casts
    tick(0.5, (500, 0), (900, 0), (3500, 1), (300, 3), 3)      # B casts in the next poll: A's arm is replaced
    tick(0.5, (500, 0), (900, 0), (3000, 1), (0, 3), 3)        # 500 + 300 -> B (latest single caster), minion KO
    return r, t


def test_duel_recorder_measures_and_attributes():
    r, t = _duel()
    rep = r.finish(t)
    by = {f["key"]: f for f in rep["fighters"]}
    assert by["a"]["dealt"] == 1200 and by["a"]["taken"] == 600 and by["a"]["healed"] == 100
    assert by["b"]["dealt"] == 500 + 800 and by["b"]["max_hit"] == 500
    assert by["x"]["dealt"] == 600 and by["x"]["taken"] == 1200 + 300 + 500
    assert by["y"]["ko"] and by["y"]["taken"] == 800
    assert rep["unattributed"] == {"ally": 300, "enemy": 0}
    assert rep["team_dealt"] == {"ally": 1200 + 500 + 300 + 500 + 300, "enemy": 600}
    assert rep["team_dealt"]["ally"] == sum(f["dealt"] for f in rep["fighters"] if f["side"] == "ally") + 300
    assert rep["mvp"] == {"key": "b", "name": "Wizard B", "dealt": 1300}
    assert rep["record"]["value"] == 1200 and rep["record"]["name"] == "Wizard A"
    assert rep["rounds"] == 3 and rep["duration_s"] == pytest.approx(14.0) and rep["result"] == "unknown"
    assert by["b"]["dps"] == pytest.approx(round(1300 / 14.0, 1))


def test_duel_recorder_no_invented_numbers():
    r = DR.DuelRecorder()
    r.start(0.0)
    r.observe([_o("a", "ally", 1000, 3), _o("x", "enemy", 500, 2)], 0.0)
    r.observe([_o("a", "ally", 1000, 3), _o("x", "enemy", 300, 2)], 1.0)          # nobody spent pips
    r.observe([_o("a", "ally", None, None), _o("x", "enemy", None, None)], 1.5)    # unreadable poll: ignored
    r.observe([_o("a", "ally", 1000, 1), _o("x", "enemy", 300, 2)], 2.0)
    r.observe([_o("a", "ally", 1000, 1), _o("x", "enemy", 300, 2, mx=1200)], 2.5)  # max HP change: no heal
    r.observe([_o("a", "ally", 1000, 1), _o("x", "enemy", 0, 2, mx=1200)], 20.0)   # long after the cast: unattributed
    rep = r.finish(20.0)
    a = next(f for f in rep["fighters"] if f["key"] == "a")
    assert a["dealt"] == 0 and rep["unattributed"]["ally"] == 200 + 300 and rep["mvp"] is None
    assert rep["result"] == "win"


def test_duel_recorder_ambiguous_casts_stay_unattributed():
    r = DR.DuelRecorder()
    r.start(0.0)
    r.observe([_o("a", "ally", 1000, 3), _o("b", "ally", 1000, 3), _o("x", "enemy", 5000, 0)], 0.0)
    r.observe([_o("a", "ally", 1000, 1), _o("b", "ally", 1000, 1), _o("x", "enemy", 5000, 0)], 0.5)
    r.observe([_o("a", "ally", 1000, 1), _o("b", "ally", 1000, 1), _o("x", "enemy", 4000, 0)], 1.0)
    rep = r.finish(4.0)
    assert all(f["dealt"] == 0 for f in rep["fighters"]) and rep["unattributed"]["ally"] == 1000


def test_duel_recorder_short_empty_duel_is_skipped_and_loss_detected():
    r = DR.DuelRecorder()
    r.start(0.0)
    r.observe([_o("a", "ally", 1000, 3), _o("x", "enemy", 500, 2)], 0.5)
    assert r.finish(1.0) is None
    r.start(0.0)
    r.observe([_o("a", "ally", 300, 0, me=True), _o("x", "enemy", 500, 2)], 0.0)
    r.observe([_o("a", "ally", 300, 0, me=True), _o("x", "enemy", 500, 0)], 1.0)
    r.observe([_o("a", "ally", 0, 0, me=True), _o("x", "enemy", 500, 0)], 2.0)
    rep = r.finish(5.0)
    assert rep["result"] == "loss" and rep["record"]["name"] == "Px"


def test_report_bars_and_text():
    r, t = _duel()
    rep = r.finish(t)
    ally = DR.bars(rep, "ally")
    assert ally[0][0] == "Wizard B" and ally[0][2] == 1.0 and ally[-1] == ("", 300, pytest.approx(300 / 1300))
    txt = DR.summary_text(rep)
    assert "MVP: Wizard B" in txt and "report.unattributed: 300" in txt and "1,200" in txt
    assert DR.fmt_duration(125) == "2:05" and DR.fmt_duration(None) == "-"
    json.dumps(rep)                                                                  # plain data: queue / clipboard safe


def test_duel_tracker_runner_end_detection_and_live():
    lives, reports = [], []
    clock = [0.0]

    class Cl:
        title = "Wizard A"
        fight = True
        hp = 1000

    c = Cl()

    async def fight(cl): return cl.fight
    async def zone(cl): return "WizardCity/WC_Hub"
    async def rnd(cl): return 2

    async def read(cl):
        return [_o("me", "ally", cl.hp, 3, me=True), _o("x", "enemy", 500, 2)]
    tr = DR.DuelTracker(get_client=lambda: c, in_battle=fight, read_fighters=read, zone_of=zone, round_of=rnd,
                        live=lives.append, report=reports.append, clock=lambda: clock[0])

    async def go():
        for i in range(8):
            clock[0] = i * 0.5
            c.hp = 1000 - 100 * i
            await tr.poll()
        c.fight = False
        clock[0] = 5.0; await tr.poll()
        assert not reports                                                         # 1 poll out: not yet
        clock[0] = 6.0; await tr.poll()
    run(go())
    assert len(reports) == 1 and reports[0]["fighters"][0]["taken"] == 700 and tr.last_report is reports[0]
    assert lives[0]["in_battle"] and lives[0]["hp"] == 1000 and lives[0]["zone"] == "WizardCity/WC_Hub"
    assert lives[-1]["in_battle"] is False and lives[-1]["hp"] is None


def test_duel_tracker_closes_the_duel_when_the_client_changes():
    reports = []

    class Cl:
        title = "Wizard A"
    cur = [Cl()]

    async def fight(cl): return True
    async def zone(cl): return ""
    async def rnd(cl): return 1
    hp = [1000]

    async def read(cl):
        return [_o("me", "ally", hp[0], 3, me=True), _o("x", "enemy", 500, 2)]
    tr = DR.DuelTracker(get_client=lambda: cur[0], in_battle=fight, read_fighters=read, zone_of=zone, round_of=rnd,
                        live=lambda d: None, report=reports.append, clock=lambda: 10.0)

    async def go():
        await tr.poll(); hp[0] = 500; await tr.poll()
        cur[0] = None
        await tr.poll()
    run(go())
    assert len(reports) == 1


def test_report_card_renders_and_exports_png(tmp_path):
    from PyQt6.QtGui import QImage
    from src.ui import theme
    from src.ui.controller import MockController
    from src.ui.widgets.duel_report_card import DuelReportPanel, card_height, render_image
    _app()
    r, t = _duel()
    rep = r.finish(t)
    for th in ("classic", "liquid_glass"):
        theme.set_theme(th)
        try:
            img = render_image(rep)
            assert img.width() == 1120 and img.height() == card_height(rep) * 2
            assert img.pixelColor(img.width() // 2, img.height() // 2).alpha() == 255      # opaque plate
            assert img.pixelColor(1, 1).alpha() < 255                                       # rounded, transparent corner
        finally:
            theme.set_theme("classic")
    ctl = MockController()
    panel = DuelReportPanel(ctl)
    assert not panel.export_btn.isEnabled() and panel.card.report is None
    panel.card.grab()
    ctl.push_duel_report(rep)
    assert panel.card.report == rep and panel.export_btn.isEnabled() and ctl.last_duel_report() == rep
    out = tmp_path / "card.png"
    assert panel.export_png(str(out)) and out.stat().st_size > 2000
    back = QImage(str(out))
    assert back.width() == 1120 and not back.isNull()
    assert panel.copy_text()
    from PyQt6.QtWidgets import QApplication
    assert "MVP" in QApplication.clipboard().text()
    assert panel.copy_image() and not QApplication.clipboard().image().isNull()
    ctl.push_duel_report({})                                                         # empty report ignored
    assert ctl.last_duel_report() == rep


def test_stats_page_hosts_the_report_and_popup_respects_setting():
    from PyQt6.QtWidgets import QWidget
    from src.ui.controller import MockController
    from src.ui.pages.stats import StatsPage
    from src.ui.widgets.duel_report_card import attach_report_popup
    _app()
    ctl = MockController()
    page = StatsPage(ctl, widget_tags={})
    r, t = _duel()
    rep = r.finish(t)
    win = QWidget(); win.resize(400, 300); win.show()
    pop = attach_report_popup(ctl, win)
    ctl.save_local_setting("duel_report_popup", False)
    ctl.push_duel_report(rep)
    assert page.duel_report.card.report == rep and pop.dialog is None
    ctl.save_local_setting("duel_report_popup", True)
    ctl.push_duel_report(rep)
    assert pop.dialog is not None and pop.dialog.isVisible() and pop.dialog.panel.card.report == rep
    pop.dialog.close(); win.close()
    assert "duel_report" in page.layout_keys()


# ====================================================================== wiring, events, locales, version
def test_ui_events_parity_with_duel_events():
    import queue
    from src.gui.commands import GUICommand, GUICommandType
    from src.ui.controller import UI_EVENTS, QueueController
    assert {"DuelLive", "DuelReport"} <= set(UI_EVENTS) and len(set(UI_EVENTS)) == len(UI_EVENTS)
    _app()
    ctl = QueueController(queue.Queue(), queue.Queue())
    lives, reps = [], []
    ctl.duel_live.connect(lives.append); ctl.duel_report.connect(reps.append)
    ctl.on_backend(GUICommand(GUICommandType.DuelLive, {"zone": "MooShu/MS_Hub", "in_battle": False}))
    ctl.on_backend(GUICommand(GUICommandType.DuelReport, {"fighters": [{"key": "a"}], "duration_s": 5}))
    assert lives == [{"zone": "MooShu/MS_Hub", "in_battle": False}] and reps[0]["duration_s"] == 5
    assert ctl.last_duel_live()["zone"] == "MooShu/MS_Hub"


def test_erebus_wires_v120_backend():
    src = (ROOT / "erebus.py").read_text(encoding="utf-8")
    assert "DuelTracker(" in src and "GUICommandType.DuelLive" in src and "GUICommandType.DuelReport" in src
    assert 'act == "formation"' in src and "multi_sync.set_formation" in src
    assert 'get_setting("sync_formation")' in src
    main = (ROOT / "src" / "gui" / "main.py").read_text(encoding="utf-8")
    assert "ChameleonController(" in main and "attach_report_popup(" in main


_WW = re.compile(r"^\s*(import|from)\s+wiz" + r"walker\b", re.M)


def test_no_wizwalker_import_in_v120_modules():
    for rel in ("src/chameleon.py", "src/formations.py", "src/duel_report.py", "src/ui/chameleon_ctl.py",
                "src/ui/widgets/duel_report_card.py", "src/multi_sync.py"):
        assert not _WW.search((ROOT / rel).read_text(encoding="utf-8")), rel


def test_locales_parity_v120():
    en = json.loads((ROOT / "locales" / "en.json").read_text(encoding="utf-8"))
    it = json.loads((ROOT / "locales" / "it.json").read_text(encoding="utf-8"))
    assert set(en) == set(it)
    for k in ("settings.world_tint", "settings.low_hp", "sync.formation.v", "sync.formation.orbit", "report.title",
              "report.export_png", "report.copy_text", "report.unattributed", "report.mvp"):
        assert en[k] and it[k]
    for k in en:
        assert set(re.findall(r"\{(\w+)\}", en[k])) == set(re.findall(r"\{(\w+)\}", it[k])), k


def test_version_is_120():
    from src.version import APP_VERSION
    assert APP_VERSION.startswith("1.2.")                               # v1.2.1 is a 1.2 patch release
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"**Version {APP_VERSION}**" in readme and "### New in 1.2.0" in readme and "Dynamic Chameleon" in readme
