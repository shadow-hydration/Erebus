"""v1.3.0 Combat Cam field fixes: every cast of every duelist (0-pip included), varied direction, no micro-stutter,
clean on-screen texts. Pure logic + offscreen Qt; never touches a real client."""
import asyncio
import math
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from src import combat_cam as CC
from src import combat_cast as CK
from src import combat_orbit as orb

ME, ALLY, FOE1, FOE2, FOE3, FOE4 = "1001", "1002", "2001", "2002", "2003", "2004"
POS = {ME: (0.0, -250.0, 0.0), ALLY: (120.0, -230.0, 0.0), FOE1: (0.0, 250.0, 0.0), FOE2: (-120.0, 230.0, 0.0),
       FOE3: (120.0, 230.0, 0.0), FOE4: (-230.0, 120.0, 0.0)}


def F(key, team, hp=3000, pips=3, *, me=False, effects=None, seat=None, stunned=False, mx=3000, pos=True):
    f = CC.Fighter(key, team, hp, mx, pips, me, POS[key] if pos else None)
    f.effects, f.seat, f.stunned = (dict(effects) if effects is not None else {}), seat, stunned
    return f


class Duel:
    """Mutable duel: each `state()` is a new poll of the current values."""

    def __init__(self, foes=(FOE1, FOE2), phase="planning"):
        self.phase, self.round, self.first_team, self.global_sig = phase, 1, None, 0
        self.f = {ME: F(ME, 1, me=True, seat=0), ALLY: F(ALLY, 1, seat=1)}
        for i, k in enumerate(foes):
            self.f[k] = F(k, 2, seat=i)

    def state(self):
        fs = []
        for f in self.f.values():
            g = CC.Fighter(f.key, f.team, f.hp, f.max_hp, f.pips, f.me, f.pos)
            g.effects, g.seat, g.stunned = dict(f.effects), f.seat, f.stunned
            fs.append(g)
        return CC.DuelState(phase=self.phase, round=self.round, center=(0.0, 0.0, 0.0), fighters=fs,
                            first_team=self.first_team, global_sig=self.global_sig)


def lands(ev):
    return [e for e in ev if e["kind"] == "land"]


# ===================================================================== 1. cast detection (every duelist, 0 pips)
def test_tracker_sees_pc_npc_and_zero_pip_casts_one_after_the_other():
    d, tr, t = Duel(), CK.CastTracker(), 0.0
    tr.observe(d.state(), t)
    d.phase = "execution"; t += 0.1; tr.observe(d.state(), t)
    assert tr.predict_next() == ME                                       # our team first, seat 0
    d.f[ME].pips = 1; t += 0.1                                           # our card: pips spent
    ev = tr.observe(d.state(), t)
    assert [e for e in ev if e["kind"] == "cast"] == [{"kind": "cast", "key": ME, "spent": 2, "me": True,
                                                       "source": "pips"}]
    d.f[FOE1].hp = 2100; t += 1.5                                        # ... lands on FOE1
    (l1,) = lands(tr.observe(d.state(), t))
    assert l1["caster"] == ME and l1["source"] == "pips" and l1["targets"] == [FOE1] and l1["effect"] == "hit"
    d.f[ALLY].effects[0xA1] = CK.GOOD; t += 2.0                          # 0-pip blade on itself
    (l2,) = lands(tr.observe(d.state(), t))
    assert l2["caster"] == ALLY and l2["effect"] == "buff" and l2["targets"] == [ALLY] and l2["source"] == "self"
    d.f[ME].effects[0xB1] = CK.BAD; t += 2.0                             # NPC trap on us, no pip moved
    (l3,) = lands(tr.observe(d.state(), t))
    assert l3["caster"] == FOE1 and l3["effect"] == "debuff" and l3["targets"] == [ME] and l3["source"] == "order"
    d.f[ALLY].hp = 2600; t += 2.0                                        # NPC wand / basic attack, 0 pips
    (l4,) = lands(tr.observe(d.state(), t))
    assert l4["caster"] == FOE2 and l4["effect"] == "hit" and l4["targets"] == [ALLY]
    assert tr.acted == [ME, ALLY, FOE1, FOE2] and tr.predict_next() is None


def test_tracker_blade_consumed_names_the_caster_and_rearms_every_round():
    d, tr, t = Duel(), CK.CastTracker(), 0.0
    d.f[FOE2].effects[0xC1] = CK.GOOD                                    # FOE2 holds a blade
    d.phase = "execution"; tr.observe(d.state(), t)
    for rnd in range(1, 4):                                              # three rounds in a row
        if rnd > 1:
            d.phase = "planning"; t += 1; tr.observe(d.state(), t)
            d.f[FOE2].effects[0xC1 + rnd] = CK.GOOD                     # blade bought last round, seen in planning
            t += 1; tr.observe(d.state(), t)
            d.round = rnd; d.phase = "execution"; t += 1; tr.observe(d.state(), t)
        assert tr.acted == [] and tr.predict_next() == ME               # re-armed: a fresh round
        blades = [a for a in d.f[FOE2].effects]
        for a in blades:
            del d.f[FOE2].effects[a]                                     # FOE2 uses its blade ...
        d.f[ME].hp -= 300; t += 2.0                                      # ... on us
        ls = [e for e in lands(tr.observe(d.state(), t)) if e["effect"] == "hit"]
        assert ls and ls[0]["caster"] == FOE2 and ls[0]["source"] == "blades", (rnd, ls)


def test_tracker_aoe_on_four_enemies_merges_and_detection_rearms_after_it():
    d, tr, t = Duel(foes=(FOE1, FOE2, FOE3, FOE4)), CK.CastTracker(), 0.0
    d.phase = "execution"; tr.observe(d.state(), t)
    d.f[ME].pips = 0; t += 0.1; tr.observe(d.state(), t)                 # our AoE card
    d.f[FOE1].hp = d.f[FOE2].hp = 2000; t += 1.5
    (a,) = lands(tr.observe(d.state(), t))
    assert a["caster"] == ME and a["aoe"] and set(a["targets"]) == {FOE1, FOE2} and not a["merge"]
    d.f[FOE3].hp = d.f[FOE4].hp = 2000; t += 0.2                          # the other two HP bars move one poll later
    (b,) = lands(tr.observe(d.state(), t))
    assert b["merge"] and b["caster"] == ME and b["aoe"]
    # the v1.2.5 symptom: after the AoE nothing more was seen. Now every next spell is found:
    d.f[ALLY].pips = 1; t += 1.0
    assert [e["key"] for e in tr.observe(d.state(), t) if e["kind"] == "cast"] == [ALLY]
    d.f[FOE3].hp = 1500; t += 1.5
    assert lands(tr.observe(d.state(), t))[0]["caster"] == ALLY
    d.f[ME].hp = 2500; t += 2.0                                          # enemies answer, 0 pips
    assert lands(tr.observe(d.state(), t))[0]["caster"] == FOE1
    d.f[ALLY].hp = 2500; t += 2.0
    assert lands(tr.observe(d.state(), t))[0]["caster"] == FOE2


def test_tracker_global_bubble_drain_and_skips_stunned_duelists():
    d, tr, t = Duel(), CK.CastTracker(), 0.0
    d.f[FOE1].stunned = True
    d.phase = "execution"; tr.observe(d.state(), t)
    d.global_sig = 0xFEED; t += 1.0                                      # a bubble replaces the global effect
    (g,) = lands(tr.observe(d.state(), t))
    assert g["effect"] == "global" and g["aoe"] and g["caster"] == ME
    d2, tr2 = Duel(), CK.CastTracker()
    d2.f[FOE1].stunned = True
    d2.f[FOE2].hp = 1500
    d2.phase = "execution"; tr2.observe(d2.state(), 0.0)
    d2.f[ME].hp, d2.f[FOE2].hp = 2400, 2100                              # drain: FOE2 hits us and heals itself
    (dr,) = lands(tr2.observe(d2.state(), 1.0))
    assert dr["caster"] == FOE2 and dr["source"] == "blades" and dr["targets"] == [ME]
    assert tr2.predict_next(2) is None                                   # FOE1 stunned, FOE2 acted


# ===================================================================== 2. director: a dedicated shot for every cast
def test_director_every_cast_gets_its_beat_queue_never_drops():
    dr, d, t = CC.CinematicCombatDirector("cinematic", seed=4), Duel(), 0.0
    dr.observe(d.state(), t)
    d.phase = "execution"; t += 0.1; dr.observe(d.state(), t)
    for k in (ME, ALLY, FOE1):                                           # three pip casts seen in ONE poll
        d.f[k].pips = 1
    t += 0.1; dr.observe(d.state(), t)
    assert dr.shot == dr.CAST and dr.subject == ME and [k for k, _ in dr.queue] == [ALLY, FOE1]
    seen = []
    for _ in range(400):
        t += 1 / 30
        dr.update(t)
        if dr.shot == dr.CAST and (not seen or seen[-1] != dr.subject):
            seen.append(dr.subject)
    assert seen[:3] == [ME, ALLY, FOE1]
    assert [k for k, how in dr.beats if how == "confirmed"][:3] == [ME, ALLY, FOE1]


def test_director_aoe_against_four_enemies_then_keeps_detecting():
    dr, d, t = CC.CinematicCombatDirector("cinematic", seed=1), Duel(foes=(FOE1, FOE2, FOE3, FOE4)), 0.0
    dr.observe(d.state(), t)
    d.phase = "execution"; t += 0.1; dr.observe(d.state(), t)
    d.f[ME].pips = 0; t += 0.1; dr.observe(d.state(), t)
    for k in (FOE1, FOE2, FOE3, FOE4):
        d.f[k].hp = 1800
    t += 1.6; dr.observe(d.state(), t)
    assert dr.shot == dr.IMPACT and dr.mode == "aoe" and set(dr.targets) == {FOE1, FOE2, FOE3, FOE4}
    geo = CC.Geometry((0.0, 0.0, 0.0), 0.0, dict(POS), 900.0, 700.0, 0.0)
    a0 = dr.framing(t + 0.05, geo, 0.0)[1]
    a1 = dr.framing(t + dr._hang_time() - 0.05, geo, 0.0)[1]
    assert math.dist(a0, a1) > 200                                       # the aim pans across the four targets
    impacts = 1
    for caster, victim in ((ALLY, FOE2), (FOE1, ME), (FOE2, ALLY), (FOE3, ME)):   # 0-pip spells, one after another
        for _ in range(int(3.5 * 30)):
            t += 1 / 30; dr.update(t)
        d.f[victim].hp -= 200; t += 0.1
        dr.observe(d.state(), t)
        assert dr.shot == dr.IMPACT and dr.caster == caster and dr.subject == victim, (caster, dr.caster)
        impacts += 1
    assert impacts == 5 and dr.history.count("impact") >= 2


def test_director_buff_and_self_buff_frame_the_beneficiary():
    dr, d, t = CC.CinematicCombatDirector("cinematic", seed=2), Duel(), 0.0
    dr.observe(d.state(), t)
    d.phase = "execution"; t += 0.1; dr.observe(d.state(), t)
    d.f[ME].effects[0x10] = CK.GOOD; t += 1.0; dr.observe(d.state(), t)    # our blade on ourselves
    assert dr.shot == dr.IMPACT and dr.mode == "self" and dr.subject == ME and dr.kind == "buff"
    t += 3; dr.update(t)
    d.f[ME].effects[0x11] = CK.GOOD; t += 0.1; dr.observe(d.state(), t)   # ALLY (next) blades us
    assert dr.shot == dr.CAST and dr.subject == ALLY                    # v1.3.0: the caster first ...
    t += CC.CASTER_HOLD; dr.update(t)                                    # ... then the beneficiary
    assert dr.mode == "ally" and dr.caster == ALLY and dr.subject == ME
    geo = CC.Geometry((0.0, 0.0, 0.0), 0.0, dict(POS), 900.0, 700.0, 0.0)
    cam, aim = dr.framing(t + 0.5, geo, 0.0)
    assert aim[:2] == pytest.approx(POS[ME][:2]) and 200 < math.dist(cam[:2], POS[ME][:2]) < 360


def test_director_planning_uses_a_varied_repertoire_never_the_same_twice():
    dr, d, t = CC.CinematicCombatDirector("cinematic", seed=9), Duel(), 0.0
    dr.observe(d.state(), t)
    seen = [dr.coverage]
    for _ in range(int(120 * 10)):                                       # 2 minutes of card choosing
        t += 0.1; dr.update(t)
        if dr.coverage != seen[-1]:
            seen.append(dr.coverage)
    assert all(a != b for a, b in zip(seen, seen[1:]))
    assert len({s.split("_")[0] if s.startswith("reverse") else s for s in seen}) >= 4
    assert "orbit" not in seen or seen.count("orbit") < len(seen) / 2    # no longer just a turn around the circle
    for i, s in enumerate(seen[:-1]):
        if s == "reverse_a":
            assert seen[i + 1] == "reverse_b"                            # shot / reverse shot
    d.f[ME].hp = 900                                                     # critical turn: slow zoom on our wizard
    dr2 = CC.CinematicCombatDirector("cinematic", seed=1)
    dr2.observe(d.state(), 0.0)
    assert dr2.coverage == "crit_zoom"
    o = CC.CinematicCombatDirector("orbit")
    o.observe(d.state(), 0.0)
    for i in range(300):
        o.update(i * 0.1)
    assert o.coverage == "orbit"                                         # Fluid orbit stays an orbit


# ===================================================================== 3. continuity (no jump / spike between frames)
def _run(rig, script, seconds, hz=240):
    dt, t, k, poses = 1.0 / hz, 0.0, 0, []
    while t < seconds:
        while k < len(script) and t >= script[k][0]:
            script[k][1](rig, t)
            k += 1
        poses.append(rig.frame(t, dt))
        t += dt
    return poses


def _steps(poses):
    ps = [(p.x, p.y, p.z) for p in poses if p is not None]
    v = [math.dist(a, b) for a, b in zip(ps, ps[1:])]
    jerk = [abs(b - a) for a, b in zip(v, v[1:])]
    yaw = [abs(CC.angle_diff(a.yaw, b.yaw)) for a, b in zip(poses, poses[1:])]
    return v, jerk, yaw


def test_motion_is_continuous_through_casts_shot_changes_and_poller_updates():
    rig = CC.CameraRig(orb.OrbitState(radius=900, height=500), "extreme", 0.0, seed=3)   # shake off: pure motion
    d = Duel(foes=(FOE1, FOE2, FOE3))
    for f in d.f.values():
        f.pos = None                                                     # positions unknown: guessed on the circle

    def poll(**kw):
        def go(r, t):
            for k, v in kw.items():
                setattr(d, k, v) if k in ("phase", "round", "global_sig") else None
            r.observe(d.state(), t)
        return go

    def mutate(fn):
        def go(r, t):
            fn()
            r.observe(d.state(), t)
        return go

    def positions_arrive():                                              # the 3-s position scan answers
        for k, f in d.f.items():
            f.pos = (POS[k][0] + 60.0, POS[k][1] - 40.0, 30.0)

    script = [(0.0, poll(phase="planning")), (3.0, mutate(positions_arrive)), (7.0, poll(phase="execution")),
              (7.3, mutate(lambda: setattr(d.f[ME], "pips", 0))),
              (9.0, mutate(lambda: [setattr(d.f[k], "hp", 2000) for k in (FOE1, FOE2, FOE3)])),
              (12.0, mutate(lambda: d.f[ALLY].effects.__setitem__(1, CK.GOOD))),
              (14.0, mutate(lambda: setattr(d.f[ME], "hp", 1800))),
              (15.5, mutate(lambda: d.f[ME].effects.__setitem__(2, CK.BAD))),
              (18.0, poll(phase="planning", round=2))]
    centre_flips = [(t, mutate(lambda: None)) for t in (4.0, 4.1, 4.2)]
    poses = _run(rig, sorted(script + centre_flips, key=lambda s: s[0]), 24.0)
    v, jerk, yaw = _steps(poses)
    assert len(v) > 5000
    assert max(v) < 12.0, max(v)                                        # < 2900 u/s, never a teleport
    assert max(jerk) < 1.0, max(jerk)                                    # speed never jumps between two frames
    assert max(yaw) < 0.06, max(yaw)                                     # at most a fast whip pan (impact)
    yaw_jerk = [abs(b - a) for a, b in zip(yaw, yaw[1:])]
    assert max(yaw_jerk) < 0.01, max(yaw_jerk)                           # never a snap of the view direction
    assert {"cast", "animation", "impact"} <= set(rig.director.history)


def test_geometry_refresh_moves_targets_not_the_camera():
    f = CC.GeometryFilter()
    g0 = CC.Geometry((0.0, 0.0, 0.0), 0.0, {ME: (0.0, -250.0, 0.0)}, 900, 500, 0)
    g1 = CC.Geometry((300.0, 0.0, 40.0), 40.0, {ME: (200.0, -250.0, 40.0), ALLY: (1.0, 2.0, 3.0)}, 900, 500, 0)
    f.step(g0, 1 / 240)
    out = f.step(g1, 1 / 240)
    assert out.center[0] < 10 and out.positions[ME][0] < 10                 # glides, no jump
    assert out.positions[ALLY] == (1.0, 2.0, 3.0)                           # a new duelist snaps (nothing to glide from)
    for _ in range(240 * 3):
        out = f.step(g1, 1 / 240)
    assert out.center[0] == pytest.approx(300.0, abs=1.0)
    far = CC.Geometry((9000.0, 0.0, 0.0), 0.0, {}, 900, 500, 0)
    assert f.step(far, 1 / 240).center == (9000.0, 0.0, 0.0)                # a new arena snaps


def test_shot_change_blends_with_smootherstep_from_the_old_targets():
    assert CC.smootherstep(0) == 0 and CC.smootherstep(1) == 1 and CC.smootherstep(0.5) == pytest.approx(0.5)
    h = 1e-4
    assert (CC.smootherstep(h) - CC.smootherstep(0)) / h < 1e-3            # starts with zero speed
    assert (CC.smootherstep(1) - CC.smootherstep(1 - h)) / h < 1e-3        # and ends with zero speed


def test_loop_rate_oversamples_and_precise_wait_spins_on_the_clock():
    assert CC.loop_rate(60) == 240 and CC.loop_rate(90) == 270 and CC.loop_rate(120) == 240
    now, sleeps = [0.0], []

    def clock():
        now[0] += 0.00002                                                # 20 us per read
        return now[0]

    def sleep(s):
        sleeps.append(s)
        now[0] += s + 0.0007                                             # the OS oversleeps by 0.7 ms
    CC.precise_wait(0.010, clock, sleep)
    assert sleeps and all(s > 0 for s in sleeps)                         # never sleep(0): the end is a spin
    assert 0.010 <= now[0] < 0.0101                                      # on time to 0.1 ms despite the oversleep


def test_raw_sink_builds_both_payloads_before_the_first_write():
    order = []
    base = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]
    s = CC.RawCameraSink(lambda a, b: order.append(("write", a)), 0x10000, 0x20000, base)
    real = s._mat

    def mat(*a):
        order.append(("matrix",))
        return real(*a)
    s._mat = mat
    s.write(CC.Pose(1.0, 2.0, 3.0, 0.5, 0.25, 0.0))
    assert order == [("matrix",), ("write", 0x10000 + 108), ("write", 0x20000 + 80)]


def test_motion_thread_lowers_the_gil_switch_interval_only_while_running():
    import sys
    import time
    before = sys.getswitchinterval()
    m = CC.CameraMotionLoop(CC.CameraRig(orb.OrbitState(), "cinematic", 0.0), hz=60)
    m.push(center=(0.0, 0.0, 0.0))
    m.start()
    time.sleep(0.15)
    during = sys.getswitchinterval()
    m.stop()
    assert during <= CC.GIL_SWITCH_S + 1e-9 and sys.getswitchinterval() == before


# ===================================================================== 4. reader: new signals (fake memory)
def test_reader_effect_lists_are_bounded_and_dispositions_cached(monkeypatch):
    from src.erebus_core.memory.memory_objects import spell_effect

    class Disp:
        def __init__(self, name):
            self.name = name
    reads = []

    class FakeEffect:
        def __init__(self, _h, addr):
            self.addr = addr

        async def disposition(self):
            reads.append(self.addr)
            return Disp("harmful" if self.addr % 2 else "beneficial")
    monkeypatch.setattr(spell_effect, "DynamicSpellEffect", FakeEffect)

    class P:
        def __init__(self, nodes, size):
            self.nodes, self.size = nodes, size

        async def read_value_from_offset(self, off, _t):
            if off in (432, 464):
                return 0x5000 + off if self.nodes else 0
            return self.size if off in (440, 472) else 0

        async def read_typed(self, addr, _t):
            return self.nodes.get(addr, 0)
    head = 0x5000 + 432
    cyclic = P({head: 0x100, 0x100: 0x201, 0x201: 0x100}, 20)            # a torn list that loops
    r = CC.DuelReader()
    r._reset(object())

    class Cli:
        hook_handler = None
    addrs = asyncio.run(r._addr_list(cyclic, 432))
    assert addrs == [0x110, 0x211]                                      # stops at the loop, never walks garbage
    eff = asyncio.run(r._effects(Cli, cyclic))
    assert eff[0x110] == "good" and eff[0x211] == "bad"
    n = len(reads)
    asyncio.run(r._effects(Cli, cyclic))
    assert len(reads) == n                                              # cached per address
    assert asyncio.run(r._addr_list(P({}, 999), 432)) == []              # absurd size: ignored


# ===================================================================== 5. on-screen texts: replaced, faded, cleared
_KEEP = []


def _app():
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    if app not in _KEEP:
        _KEEP.append(app)                                                # never garbage-collected mid-run
    return app


def test_hud_and_minimap_wipe_the_previous_frame_before_painting():
    _app()
    from PyQt6.QtGui import QColor, QImage, QPainter
    from src.gui.shell import HudLabel
    from src.ui.pages.radar import RadarCanvas
    for w in (HudLabel("BOT idle"), RadarCanvas(compact=True)):
        w.resize(160, 60)
        if isinstance(w, RadarCanvas):
            w.bg_opacity = 0.0
        img = QImage(160, 60, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(QColor(255, 0, 0, 255))                                 # "old text" everywhere
        p = QPainter(img)
        w.render(p)
        p.end()
        assert img.pixelColor(2, 58).alpha() == 0, type(w).__name__     # nothing of the old frame left


def _ctl():
    from PyQt6.QtCore import QObject, pyqtSignal

    class Ctl(QObject):
        quest_progress_changed = pyqtSignal(dict)
        duel_live = pyqtSignal(dict)
        settings_changed = pyqtSignal(dict)
        theme_changed = pyqtSignal(str)

        def setting(self, _k, default=None):
            return default
    c = Ctl()
    _KEEP.append(c)
    return c


def _boss_service():
    _app()
    from src import boss_rules as BR
    from src.ui.widgets.boss_rules_popup import BossRulesService
    svc = BossRulesService(_ctl(), db=BR.BossDB.from_data({}), anchor_fn=lambda: (0, 0, 1280, 720))
    return svc, BR.preview_record("en", svc.db, lambda k, **kw: k)


def test_boss_banner_cleared_at_duel_end_even_pinned_and_quest_banner_kept():
    svc, rec = _boss_service()
    svc.on_duel({"in_battle": True, "client": "p1", "zone": "Z", "enemies": []})
    p = svc.popup
    p.show_record(rec, "duel", ("duel", "p1", "Z", svc.watch._duel_n), 12)
    assert p.state == "compact" and p.isVisible()
    p.set_pinned(True)
    svc.on_duel({"in_battle": True, "client": "p1", "zone": "Z", "enemies": []})     # same duel: stays
    assert p.state == "compact"
    svc.on_duel({"in_battle": False, "client": "p1", "zone": "Z"})
    assert p.state == "hidden" and not p.isVisible() and not p.pinned   # no banner outlives its duel
    p.show_record(rec, "quest", ("quest", "q1"), 12)                       # a quest banner is not a duel banner
    svc.on_duel({"in_battle": False, "client": "p1", "zone": "Z"})
    assert p.state == "compact"


def test_boss_banner_fades_out_over_the_last_part_of_the_countdown():
    svc, _rec = _boss_service()
    p = svc.popup
    from src import boss_rules as BR
    rec = BR.preview_record("en", svc.db, lambda k, **kw: k)
    now = [100.0]
    p.clock = lambda: now[0]
    p.show_record(rec, "duel", ("duel", "p1", "Z", 1), 5)
    full = p.windowOpacity()
    assert p.fade() == 1.0
    now[0] += 5 - 0.2                                                    # 200 ms left
    p.tick()
    assert 0 < p.fade() < 1 and p.windowOpacity() < full                # fading, not a hard cut
    now[0] += 0.3
    p.tick()
    assert p.state == "hidden"
    p.show_record(rec, "duel", ("duel", "p1", "Z", 2), 5)                 # the next banner replaces it, opaque again
    assert p.fade() == 1.0 and p.windowOpacity() == pytest.approx(full)
