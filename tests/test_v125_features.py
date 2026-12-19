"""v1.2.5: Mini-Map further left of the Friends list + background opacity (0 % = dots only), and the Combat Cam:
frame-rate independent smoothing, shortest-arc angles, the CinematicCombatDirector shots, impact camera shake, safety
clamps, the 60-120 Hz motion loop with the throttled radar push, and the Camera page controls.
No game, no network: fake clocks / sinks / controllers only; fictional names."""
from __future__ import annotations

import asyncio
import json
import math
import struct
import time
from pathlib import Path

import pytest

from src import combat_cam as CC
from src import combat_orbit as orb
from src import overlay_prefs as OP

ROOT = Path(__file__).resolve().parents[1]
_KEEP: list = []


def _app():
    from PyQt6.QtWidgets import QApplication
    from src.ui import theme
    app = QApplication.instance() or QApplication([])
    _KEEP[:] = [app]
    app.setStyleSheet(theme.build_qss())
    return app


# ===================================================================== 1. Mini-Map: position + background opacity
SIZES = [(800, 600), (1024, 768), (1280, 720), (1600, 900), (1920, 1080), (2560, 1440)]


def test_minimap_default_offset_moved_left_with_a_clear_gap():
    assert OP.MINIMAP_DEFAULT_OFFSET == (340, 48)
    assert OP.MINIMAP_DEFAULT_OFFSET[0] - OP.V124_MINIMAP_OFFSET_X == 70                 # +60..80 px requested
    assert OP.MINIMAP_DEFAULT_OFFSET[0] - OP.FRIENDS_LIST_EDGE >= OP.MINIMAP_FRIENDS_GAP


@pytest.mark.parametrize("size", SIZES)
def test_minimap_default_never_touches_the_open_friends_list(size):
    aw, ah = size
    anchor = (50, 30, aw, ah)
    x, y, w, h = OP.minimap_default_geometry(anchor)
    friends_left = 50 + aw - OP.FRIENDS_LIST_EDGE
    assert x + w + OP.MINIMAP_FRIENDS_GAP <= friends_left                            # clean air at every resolution
    assert x >= 50 and y == 30 + 48


def test_minimap_v124_default_is_migrated_once_other_values_kept():
    s = {"minimap_offset_x": 270, "minimap_offset_y": 48}
    ch = OP.minimap_offset_migration(s.get)
    assert ch == {"minimap_offset_migrated": True, "minimap_offset_x": 340}
    s.update(ch)
    assert OP.minimap_offset_migration(s.get) == {}                                 # once only: a later 270 is a choice
    assert OP.minimap_offset_migration({"minimap_offset_x": 500}.get) == {"minimap_offset_migrated": True}
    assert OP.minimap_offset_migration({}.get) == {"minimap_offset_migrated": True}
    assert OP.minimap_offset_migration({"minimap_offset_x": True}.get) == {"minimap_offset_migrated": True}


def test_minimap_bg_opacity_default_zero_means_no_background_border_or_rings():
    from src.settings_manager import DEFAULT_SETTINGS
    assert DEFAULT_SETTINGS["minimap_bg_opacity"] == 0.0 and OP.MINIMAP_BG_DEFAULT == 0.0
    assert OP.minimap_bg_alphas(0) == {"fill": 0, "border": 0, "grid": 0}
    assert OP.minimap_bg_alphas(None) == {"fill": 0, "border": 0, "grid": 0}           # malformed -> default 0
    full = OP.minimap_bg_alphas(1.0)
    assert full["fill"] == OP.MINIMAP_BG_FILL_ALPHA and full["border"] > 0 and full["grid"] > 0
    half = OP.minimap_bg_alphas(0.5)
    assert 0 < half["fill"] < full["fill"]
    assert OP.clamp_bg_opacity(7) == 1.0 and OP.clamp_bg_opacity(-1) == 0.0 and OP.clamp_bg_opacity("x") == 0.0
    assert OP.clamp_bg_opacity(True) == 0.0 and OP.clamp_bg_opacity(float("nan")) == 0.0


def _paint_minimap(bg: float):
    from PyQt6.QtGui import QImage
    from PyQt6.QtCore import Qt
    from src import radar as R
    from src.ui.pages.radar import RadarCanvas
    cv = RadarCanvas(compact=True)
    cv.resize(200, 200)
    cv.bg_opacity = bg
    cv.set_snapshot(R.RadarEntity("player", "Wizard A", R.PLAYER, 0.0, 0.0, 0.0, 0.0),
                    [R.RadarEntity("m1", "Fictional Mob", R.MOB, 40.0, 0.0, 0.0)])
    from PyQt6.QtCore import QPoint
    from PyQt6.QtGui import QRegion
    from PyQt6.QtWidgets import QWidget
    img = QImage(200, 200, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    cv.render(img, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)   # like the translucent overlay window
    return img


def test_minimap_painter_draws_only_the_dots_at_zero_background():
    _app()
    img0 = _paint_minimap(0.0)
    corners = [img0.pixelColor(x, y).alpha() for x, y in ((3, 3), (196, 3), (3, 196), (196, 196), (30, 170))]
    assert corners == [0] * 5                                                         # no square, no border, no rings
    assert img0.pixelColor(100, 100).alpha() > 0                                      # the player arrow is there
    assert any(img0.pixelColor(100, y).alpha() > 0 for y in range(2, 16))             # and the N marker
    img1 = _paint_minimap(1.0)
    assert img1.pixelColor(30, 170).alpha() > 0                                       # 100 %: background back


def test_minimap_overlay_and_settings_apply_background_live():
    from src.ui.controller import MockController
    from src.ui.minimap import MinimapOverlay
    from src.ui.pages.settings import SettingsPage
    _app()
    ctl = MockController()
    mm = MinimapOverlay(ctl, lambda: (0, 0, 1600, 900))
    assert mm.canvas.bg_opacity == 0.0
    assert (mm.x(), mm.y()) == (1600 - mm.width() - 340, 48)
    p = SettingsPage(ctl)
    keys = p.layout_keys()
    assert {"minimap_offset", "minimap_bg_opacity"} <= set(keys)
    assert (p.mm_x.value(), p.mm_y.value(), p.minimap_controls.bg.value()) == (340, 48, 0)   # the 3 live controls
    p.minimap_controls.bg.setValue(40)
    assert ctl.setting("minimap_bg_opacity") == 0.4 and mm.canvas.bg_opacity == 0.4       # live, no Save
    assert "40" in p.minimap_controls.bg_lbl.text()
    p.mm_x.setValue(420)
    assert mm.x() == 1600 - mm.width() - 420
    ctl.save_local_setting("minimap_bg_opacity", 0.0)
    assert p.minimap_controls.bg.value() == 0 and mm.canvas.bg_opacity == 0.0
    mm.close()


def test_minimap_overlay_migrates_a_stored_v124_default():
    from src.ui.controller import MockController
    from src.ui.minimap import MinimapOverlay
    _app()
    ctl = MockController()
    ctl.save_local_setting("minimap_offset_x", 270)
    mm = MinimapOverlay(ctl, lambda: (0, 0, 1600, 900))
    assert ctl.setting("minimap_offset_x") == 340 and ctl.setting("minimap_offset_migrated") is True
    mm.close()


# ===================================================================== 2. frame-rate independent smoothing + angles
def test_exponential_smoothing_is_frame_rate_independent():
    def run(hz, seconds=0.5):
        v = 0.0
        for _ in range(int(hz * seconds)):
            v = CC.damp(v, 100.0, 6.0, 1.0 / hz)
        return v
    a, b, c = run(60), run(120), run(90)
    assert a == pytest.approx(b, abs=1e-9) and a == pytest.approx(c, abs=1e-9)
    assert a == pytest.approx(100.0 * (1 - math.exp(-3.0)), abs=1e-9)
    assert CC.smooth_factor(6.0, 5.0) == pytest.approx(1 - math.exp(-6.0 * CC.MAX_DT))   # a late frame is clamped
    assert CC.smooth_factor(6.0, -1.0) == 0.0 and CC.smooth_factor(0.0, 0.1) == 0.0


def test_critically_damped_spring_same_path_at_60_and_120_hz_without_overshoot():
    def run(hz, seconds=1.0):
        s = CC.Spring3((0.0, 0.0, 0.0))
        xs = []
        for _ in range(int(hz * seconds)):
            s.step((1000.0, -500.0, 200.0), 4.0, 1.0 / hz)
            xs.append(s.pos[0])
        return s, xs
    s60, xs60 = run(60)
    s120, xs120 = run(120)
    for i in range(3):
        assert s60.pos[i] == pytest.approx(s120.pos[i], abs=1e-6)
        assert s60.vel[i] == pytest.approx(s120.vel[i], abs=1e-6)
    assert all(b >= a - 1e-9 for a, b in zip(xs120, xs120[1:])) and max(xs120) <= 1000.0   # monotone, no overshoot


def test_angle_wrap_minus_179_to_plus_179_takes_the_short_way():
    assert CC.angle_diff(math.radians(-179), math.radians(179)) == pytest.approx(math.radians(-2))
    assert CC.angle_diff(math.radians(179), math.radians(-179)) == pytest.approx(math.radians(2))
    assert CC.wrap_pi(math.radians(540)) == pytest.approx(math.radians(-180)) or \
        CC.wrap_pi(math.radians(540)) == pytest.approx(math.radians(180))
    yaw = math.radians(-179)
    seen = []
    for _ in range(200):
        nxt = CC.damp_angle(yaw, math.radians(179), 10.0, 1 / 120)
        assert abs(nxt - yaw) < math.radians(0.5)                                     # never a jump
        yaw = nxt
        seen.append(yaw)
    assert all(abs(CC.wrap_pi(a)) >= math.radians(178.9) for a in seen)                # never swings through 0
    assert CC.wrap_pi(yaw) == pytest.approx(math.radians(179), abs=math.radians(0.05))


def test_look_at_matches_the_game_helpers():
    from types import SimpleNamespace as NS
    from src.teleport_math import calculate_pitch, calculate_yaw
    cam, aim = (300.0, -200.0, 700.0), (10.0, 40.0, 50.0)
    yaw, pitch = CC.look_at(cam, aim)
    assert yaw == pytest.approx(calculate_yaw(NS(x=cam[0], y=cam[1], z=cam[2]), NS(x=aim[0], y=aim[1], z=aim[2])))
    assert pitch == pytest.approx(calculate_pitch(NS(x=cam[0], y=cam[1], z=cam[2]), NS(x=aim[0], y=aim[1], z=aim[2])))
    assert pitch > 0                                                                  # above: looks down


# ===================================================================== 3. CinematicCombatDirector
ME, ALLY, FOE1, FOE2 = "1001", "1002", "2001", "2002"


def F(key, team, hp, pips, me=False, mx=3000, pos=None):
    return CC.Fighter(key, team, hp, mx, pips, me, pos)


def duel(phase, hp=None, pips=None, center=(0.0, 0.0, 0.0)):
    hp = {ME: 3000, ALLY: 3000, FOE1: 3000, FOE2: 3000, **(hp or {})}
    pips = {ME: 3, ALLY: 3, FOE1: 3, FOE2: 3, **(pips or {})}
    return CC.DuelState(phase=phase, center=center, fighters=[
        F(ME, 1, hp[ME], pips[ME], me=True, pos=(0.0, -250.0, 0.0)), F(ALLY, 1, hp[ALLY], pips[ALLY], pos=(120.0, -230.0, 0.0)),
        F(FOE1, 2, hp[FOE1], pips[FOE1], pos=(0.0, 250.0, 0.0)), F(FOE2, 2, hp[FOE2], pips[FOE2], pos=(-120.0, 230.0, 0.0))])


def test_detect_events_from_real_values_only():
    prev = {ME: (3000, 3000, 3), FOE1: (3000, 3000, 3), FOE2: (3000, 3000, 2)}
    ev = CC.detect_events(prev, [F(ME, 1, 3000, 1, me=True), F(FOE1, 2, 2100, 3), F(FOE2, 2, 3000, 2, mx=3500)],
                          "execution")
    assert {"kind": "cast", "key": ME, "spent": 2, "me": True} in ev
    hit = next(e for e in ev if e["kind"] == "hit")
    assert hit["key"] == FOE1 and hit["pct"] == pytest.approx(0.3)
    assert not any(e["key"] == FOE2 for e in ev)                                      # max HP changed: skipped
    assert not [e for e in CC.detect_events(prev, [F(ME, 1, 3000, 1, me=True)], "planning") if e["kind"] == "cast"]
    heal = CC.detect_events({ME: (1000, 3000, 3)}, [F(ME, 1, 1600, 3, me=True)], "execution")
    assert heal == [{"kind": "heal", "key": ME, "pct": pytest.approx(0.2), "me": True}]


def test_director_planning_cast_animation_impact_on_enemy_and_back():
    d = CC.CinematicCombatDirector("cinematic", seed=3)
    tu = d.tuning
    t = 100.0
    d.observe(duel("planning"), t)
    assert d.shot == d.PLANNING
    t += 5; d.observe(duel("execution"), t)
    # v1.3.0: the round starts on whoever is expected to act first (execution order), not on a wide shot
    assert d.shot == d.CAST and d.subject == ME and not d.confirmed
    t += 0.1; d.observe(duel("execution", pips={ME: 1}), t)                           # we spend 2 pips: our card
    assert d.shot == d.CAST and d.subject == ME and d.confirmed and d.target in (FOE1, FOE2)
    d.update(t + tu["cast_time"] - 0.2)
    assert d.shot == d.CAST
    t += tu["cast_time"]; d.update(t)
    assert d.shot == d.ANIMATION and d.variant in d.VARIANTS
    t += 1.0; ev = d.observe(duel("execution", hp={FOE1: 2100}, pips={ME: 1}), t)     # -30 % on an enemy
    assert any(e["kind"] == "hit" for e in ev)
    assert d.shot == d.IMPACT and d.subject == FOE1 and d.kind == "hit" and d.pct == pytest.approx(0.3)
    assert d.caster == ME and d.mode == "single"
    d.update(t + 0.5)
    assert d.shot == d.IMPACT                                                         # dramatic hang
    t += tu["hang"] + 0.7; d.update(t)
    assert d.shot == d.CAST and d.subject == ALLY and not d.confirmed                 # next expected caster
    t += 1; d.observe(duel("planning", hp={FOE1: 2100}, pips={ME: 2}), t)
    assert d.shot == d.PLANNING
    assert d.history[:6] == ["planning", "cast", "animation", "impact", "cast", "planning"]


def test_director_enemy_cast_targets_us_and_heavy_hit_on_us_is_a_close_up():
    d = CC.CinematicCombatDirector("cinematic", seed=1)
    t = 10.0
    d.observe(duel("execution"), t)
    t += 0.1; d.observe(duel("execution", pips={FOE2: 0}), t)
    assert d.shot == d.CAST and d.subject == FOE2 and d.target == ME                 # the enemy's card aims at us
    t += 2.0; d.observe(duel("execution", hp={ME: 2100}, pips={FOE2: 0}), t)         # -30 % on our wizard
    assert d.shot == d.IMPACT and d.subject == ME
    st = duel("execution", hp={ME: 2100})
    geo = CC.Geometry((0.0, 0.0, 0.0), 0.0, CC.fallback_positions((0.0, 0.0, 0.0), st.fighters), 900.0, 700.0, 0.0)
    cam, aim = d.framing(t + 0.1, geo, 0.0)
    me = geo.positions[ME]
    assert math.hypot(cam[0] - me[0], cam[1] - me[1]) == pytest.approx(240.0, abs=1.0)   # close-up
    assert aim[0] == pytest.approx(me[0]) and aim[1] == pytest.approx(me[1])


def test_director_never_repeats_the_same_animation_twice_in_a_row():
    d = CC.CinematicCombatDirector("extreme", seed=7)
    t, pips, seen = 0.0, 9, []
    d.observe(duel("execution", pips={ME: pips}), t)
    for _ in range(12):
        pips -= 1
        t += 0.1; d.observe(duel("execution", pips={ME: pips}), t)
        t += d.tuning["cast_time"] + 1e-6; d.update(t)
        assert d.shot == d.ANIMATION
        seen.append(d.variant)
        t += d.tuning["anim_time"] + 1e-6; d.update(t)
    assert all(a != b for a, b in zip(seen, seen[1:])) and set(seen) == set(d.VARIANTS)


def test_director_cast_during_a_fresh_hit_waits_then_plays():
    d = CC.CinematicCombatDirector("cinematic", seed=2)
    t = 0.0
    d.observe(duel("execution"), t)
    t += 0.1; d.observe(duel("execution", hp={FOE1: 2500}), t)
    # v1.3.0: a hit seen 0.1 s after its (expected) caster's shot started waits until the caster had CASTER_HOLD s
    assert d.shot == d.CAST and d.subject == ME and d.pending_land is not None
    t = CC.CASTER_HOLD + 0.01; d.update(t)
    assert d.shot == d.IMPACT and d.caster == ME and d.subject == FOE1
    t += 0.1; d.observe(duel("execution", hp={FOE1: 2500}, pips={ALLY: 1}), t)       # next caster right away
    assert d.shot == d.IMPACT                                                         # the hit breathes first
    d.update(t + CC.BEAT_MIN)
    assert d.shot == d.CAST and d.subject == ALLY


def test_director_finale_on_victory_then_done_and_orbit_preset_ignores_events():
    d = CC.CinematicCombatDirector("cinematic")
    d.observe(duel("execution"), 0.0)
    d.observe(duel("victory"), 1.0)
    assert d.shot == d.FINALE and not d.done
    d.update(1.0 + CC.FINALE_TIME - 0.05)
    assert not d.done
    d.update(1.0 + CC.FINALE_TIME)
    assert d.done
    o = CC.CinematicCombatDirector("orbit", follow_casts=False)
    o.observe(duel("execution"), 0.0)
    o.observe(duel("execution", hp={FOE1: 1000}, pips={ME: 0}), 0.1)
    assert o.shot == o.PLANNING and o.history == ["planning"]                         # pure Fluid orbit: no cuts
    f = CC.CinematicCombatDirector("orbit")                                           # v1.3.0 default: follows casts
    f.observe(duel("execution"), 0.0)
    f.observe(duel("execution", pips={ME: 0}), 0.1)
    assert f.shot == f.CAST and f.subject == ME and f.confirmed


# ===================================================================== 4. camera shake
def test_shake_proportional_to_damage_and_off_at_zero_intensity():
    amp = CC.CameraShake.amplitude_for
    assert amp(0.01, 1.0) == 0.0 and amp(CC.CameraShake.DEADZONE, 1.0) == 0.0          # micro damage: imperceptible
    a10, a25, a40, a90 = amp(0.10, 1.0), amp(0.25, 1.0), amp(0.40, 1.0), amp(0.90, 1.0)
    assert 0 < a10 < a25 < a40 == a90 == pytest.approx(1.0)                           # grows, then saturates
    assert amp(0.25, 0.6) == pytest.approx(0.6 * a25)                                 # user intensity scales it
    assert amp(0.5, 0.0) == 0.0 and amp(float("nan"), 1.0) == 0.0
    s = CC.CameraShake()
    assert s.trigger(0.5, 0.0, 0.0) == 0.0 and s.sample(0.01) == (0.0,) * 5


def test_shake_decays_exponentially_and_a_weaker_hit_does_not_cut_a_strong_one():
    s = CC.CameraShake()
    s.trigger(0.4, 1.0, 10.0)
    l0, l1 = s.level(10.0), s.level(10.0 + s.TAU)
    assert l0 == pytest.approx(1.0) and l1 == pytest.approx(math.exp(-1.0))
    peak = max(abs(v) for t in range(1, 40) for v in s.sample(10.0 + t / 400)[:3])
    assert 0 < peak <= s.MAX_POS
    s.trigger(0.06, 1.0, 10.05)
    assert s.level(10.05) == pytest.approx(math.exp(-0.05 / s.TAU))                  # kept the strong one
    assert s.level(13.0) == 0.0 and s.sample(13.0) == (0.0,) * 5                      # gone after ~3 s


def test_rig_shakes_on_hits_only_when_enabled():
    def run(shake, preset="cinematic"):
        rig = CC.CameraRig(orb.OrbitState(speed_deg=0), preset, shake, seed=1)
        t = 0.0
        rig.observe(duel("execution"), t)
        poses = [rig.frame(t + i / 120, 1 / 120) for i in range(1, 30)]
        t = 30 / 120
        rig.observe(duel("execution", hp={FOE1: 1500}), t)                            # -50 %
        return rig, poses[-1], [rig.frame(t + i / 120, 1 / 120) for i in range(1, 12)]
    rig, base, hit = run(0.6)
    assert rig.shake.level(rig.shake.t0) > 0
    rig0, base0, hit0 = run(0.0)
    assert rig0.shake.amp == 0.0
    rigo, _b, _h = run(1.0, "orbit")
    assert rigo.shake.amp == 0.0                                                      # Fluid orbit never shakes
    assert rig.shake_gain() == pytest.approx(0.6) and CC.CameraRig(orb.OrbitState(), "extreme", 0.6).shake_gain() > 0.6


# ===================================================================== 5. safety clamps + throttling
def test_clamp_safe_floor_radius_models_and_aim():
    c = (0.0, 0.0, 100.0)
    x, y, z = CC.clamp_safe((10.0, 500.0, -300.0), None, c, 100.0)
    assert z == 100.0 + CC.MIN_CLEARANCE                                              # never under the arena
    x, y, z = CC.clamp_safe((9000.0, 0.0, 500.0), None, c, 100.0)
    assert math.hypot(x, y) == pytest.approx(CC.SAFE_MAX_RADIUS)
    x, y, z = CC.clamp_safe((5.0, 250.0, 150.0), None, c, 100.0, [(0.0, 250.0, 100.0)])
    assert (x, y) == (5.0, 250.0) and z == 100.0 + CC.MODEL_HEIGHT                   # v1.3.0: lifted over the model
    x, y, z = CC.clamp_safe((0.0, 250.0 + CC.MODEL_CLEARANCE + CC.DOME_W, 200.0), None, c, 100.0, [(0.0, 250.0, 100.0)])
    assert z == 200.0                                                                 # outside the slope: untouched
    x, y, z = CC.clamp_safe((5.0, 250.0, 500.0), None, c, 100.0, [(0.0, 250.0, 100.0)])
    assert (x, y) == (5.0, 250.0)                                                     # high above the model: fine
    x, y, z = CC.clamp_safe((0.0, 0.0, 180.0), (0.0, 0.0, 170.0), c, 100.0)
    assert z == 170.0 + CC.MIN_AIM_DIST


def test_rig_never_goes_under_the_floor_or_inside_a_duelist_during_a_whole_duel():
    rig = CC.CameraRig(orb.OrbitState(radius=200, height=100), "extreme", 1.0, seed=5)
    t, dt = 0.0, 1 / 120
    script = [(0.0, duel("planning")), (2.0, duel("execution")), (2.2, duel("execution", pips={FOE1: 0})),
              (4.5, duel("execution", hp={ME: 900}, pips={FOE1: 0})), (8.0, duel("planning", hp={ME: 900})),
              (9.0, duel("victory", hp={ME: 900}))]
    k = 0
    fighters = [f.pos for f in duel("planning").fighters]
    while t < 12.0:
        if k < len(script) and t >= script[k][0]:
            rig.observe(script[k][1], t)
            k += 1
        p = rig.frame(t, dt)
        assert p.z >= 0.0 + CC.MIN_CLEARANCE - 1e-6
        if p.z < CC.MODEL_HEIGHT:                                                     # shake included
            assert all(math.hypot(p.x - f[0], p.y - f[1]) >= CC.MODEL_CLEARANCE - 1e-6 for f in fighters)
        assert CC.PITCH_LIMIT[0] - 0.05 <= p.pitch <= CC.PITCH_LIMIT[1] + 0.05
        t += dt
    assert rig.director.done


def test_rate_limiter_caps_radar_updates():
    lim = CC.RateLimiter(20)
    fired = sum(lim.ready(i / 120) for i in range(120))                               # 1 s of a 120 Hz loop
    assert 19 <= fired <= 21
    lim = CC.RateLimiter(25)
    assert sum(lim.ready(i / 60) for i in range(60)) <= 26


class _Sink:
    def __init__(self):
        self.poses, self.stale = [], False

    def write(self, pose):
        self.poses.append(pose)


def test_motion_loop_step_publishes_throttled_and_writes_every_frame():
    pubs = []
    rig = CC.CameraRig(orb.OrbitState(), "cinematic", 0.6)
    m = CC.CameraMotionLoop(rig, hz=120, publish=pubs.append)
    sink = _Sink()
    m.set_sink(sink)
    m.push(state=duel("planning"))
    for i in range(240):                                                              # 2 s at 120 Hz, fake clock
        m.step(1000.0 + i / 120, 1 / 120)
    assert len(sink.poses) == 240
    assert 39 <= len(pubs) <= 41                                                      # ~20 Hz to the GUI
    info = pubs[-1]
    assert info["on"] and {"cx", "cy", "radius", "x", "y", "shot", "ts"} <= set(info)


def test_motion_loop_thread_runs_near_target_rate_and_stops_cleanly():
    rig = CC.CameraRig(orb.OrbitState(), "cinematic", 0.6)
    pubs = []
    m = CC.CameraMotionLoop(rig, hz=120, publish=pubs.append)
    sink = _Sink()
    m.set_sink(sink)
    m.push(center=(0.0, 0.0, 0.0))
    m.start()
    time.sleep(0.5)
    m.stop()
    n = len(sink.poses)
    assert not m.running
    assert m.rate == 240 and 90 <= n <= 135, n                  # v1.3.0: 120 Hz oversampled x2 -> ~120 in 0.5 s
    assert len(pubs) <= 12                                                            # <= 20 Hz
    time.sleep(0.05)
    assert len(sink.poses) == n                                                       # nothing after stop()
    m.set_hz(61)
    assert m.hz == 60
    m.set_hz("bad")
    assert m.hz == 60


def test_raw_sink_packs_pose_and_view_matrix_in_two_writes():
    writes = []
    base = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]
    s = CC.RawCameraSink(lambda a, b: writes.append((a, b)), 0x10000, 0x20000, base)
    s.write(CC.Pose(1.0, 2.0, 3.0, 0.5, 0.25, 0.0))
    assert len(writes) == 2
    a, b = writes[0]
    assert a == 0x10000 + 108 and struct.unpack("<6f", b) == pytest.approx((1.0, 2.0, 3.0, 0.25, 0.0, 0.5))
    a, b = writes[1]
    assert a == 0x20000 + 80 and len(b) == 36
    from src.erebus_core.utils import Orient, make_ypr_matrix
    assert struct.unpack("<9f", b) == pytest.approx(make_ypr_matrix(base, Orient(0.25, 0.0, 0.5)), abs=1e-6)


def test_async_sink_stops_the_loop_when_the_event_loop_is_gone():
    loop = asyncio.new_event_loop()
    loop.close()
    rig = CC.CameraRig(orb.OrbitState(), "orbit", 0.0)
    m = CC.CameraMotionLoop(rig, hz=60)
    m.set_sink(CC.AsyncCamSink(object(), loop))
    m.push(center=(0.0, 0.0, 0.0))
    m.step(1.0, 1 / 60)
    assert m.failed


def test_fallback_positions_place_unknown_duelists_on_the_circle():
    st = CC.DuelState(center=(0.0, 0.0, 0.0), fighters=[
        F(ME, 1, 3000, 3, me=True, pos=(0.0, -250.0, 0.0)), F(ALLY, 1, 3000, 3), F(FOE1, 2, 3000, 3), F(FOE2, 2, 3000, 3)])
    pos = CC.fallback_positions(st.center, st.fighters)
    assert pos[ME] == (0.0, -250.0, 0.0)
    assert pos[ALLY][1] < 0 and pos[ALLY] != pos[ME]                                  # our side, not on top of us
    assert pos[FOE1][1] > 0 and pos[FOE2][1] > 0 and pos[FOE1] != pos[FOE2]           # opposite side, spread
    assert all(math.hypot(p[0], p[1]) == pytest.approx(250.0) for p in pos.values())


# ===================================================================== 6. runner + settings + UI
def test_cam_settings_sanitized_and_defaults():
    from src.settings_manager import DEFAULT_SETTINGS
    assert DEFAULT_SETTINGS["combat_cam_preset"] == "cinematic"
    assert DEFAULT_SETTINGS["combat_cam_shake"] == 0.6 and DEFAULT_SETTINGS["combat_cam_hz"] == 90
    assert CC.config_from_settings({}.get) == {"preset": "cinematic", "shake": 0.6, "hz": 90, "follow_casts": True}
    assert CC.sanitize_cam_cfg({"preset": "nope", "shake": 3, "hz": 1000, "x": 1}) == {"shake": 1.0, "hz": 120}
    assert CC.sanitize_cam_cfg({"shake": True, "hz": None}) == {} and CC.sanitize_cam_cfg("bad") == {}
    assert CC.sanitize_cam_cfg({"hz": 75}) == {"hz": 60} or CC.sanitize_cam_cfg({"hz": 75}) == {"hz": 90}


class _Freecam:
    def __init__(self):
        self.on, self.client, self.toggles = False, None, []

    async def toggle(self, source=""):
        self.on = not self.on
        self.client = "cli" if self.on else None
        self.toggles.append(source)


def test_orbit_runner_feeds_duel_state_to_the_motion_thread_and_releases_cleanly(monkeypatch):
    monkeypatch.setattr(orb, "TICK", 0.01)
    states = iter([duel("planning"), duel("execution"), duel("execution", pips={ME: 1})] + [duel("execution", pips={ME: 1})] * 400)
    pubs = []

    class Cam:
        def __init__(self):
            self.n = 0

        async def write_position(self, _p): self.n += 1
        async def update_orientation(self, _o): pass
    cam = Cam()

    async def go():
        fc = _Freecam()
        o = orb.CombatOrbit(freecam=fc, get_camera=lambda c: asyncio.sleep(0, cam), get_center=lambda c: asyncio.sleep(0, None),
                            read_state=lambda c: asyncio.sleep(0, next(states)), publish=pubs.append)
        o.configure({"preset": "cinematic", "shake": 0.3, "hz": 120, "radius": 1200})
        assert o.cam_cfg == {"preset": "cinematic", "shake": 0.3, "hz": 120, "follow_casts": True} and o.state.radius == 1200
        assert await o.start()
        await asyncio.sleep(0.3)
        assert o.motion.running and o.motion.hz == 120 and o.rig.intensity == 0.3
        assert "cast" in o.rig.director.history                                       # state reached the director
        o.configure({"preset": "extreme", "hz": 60})
        assert o.rig.director.preset == "extreme" and o.motion.hz == 60               # live
        info = o.radar_info()
        assert info and info["on"] and info["radius"] == 1200
        await o.stop()
        assert not o.motion.running and not fc.on and fc.toggles[-1].endswith("-off")
        n = cam.n
        await asyncio.sleep(0.05)
        assert cam.n == n                                                             # released: no more writes
    asyncio.run(go())
    assert cam.n > 5 and pubs and pubs[-1] == {}                                      # last push clears the radar


def test_orbit_runner_hands_back_after_the_closing_spiral(monkeypatch):
    monkeypatch.setattr(orb, "TICK", 0.01)
    monkeypatch.setattr(CC, "FINALE_TIME", 0.15)
    seq = [duel("execution"), duel("victory")]

    async def read(_c):
        return seq[0] if len(seq) == 1 else seq.pop(0)

    async def go():
        fc = _Freecam()
        o = orb.CombatOrbit(freecam=fc, get_camera=lambda c: asyncio.sleep(0, None), get_center=lambda c: asyncio.sleep(0, None),
                            read_state=read)
        await o.start()
        for _ in range(100):
            await asyncio.sleep(0.02)
            if not o.on:
                break
        assert not o.on and not fc.on and "finale" in o.rig.director.history
    asyncio.run(go())


def test_controller_orbit_cam_event_and_combat_cam_settings():
    from src.gui.commands import GUICommand, GUICommandType
    from src.ui.controller import MockController, UI_EVENTS, QueueController
    _app()
    assert "OrbitCam" in UI_EVENTS and GUICommandType["OrbitCam"]
    import queue

    class S:
        def __init__(self): self.d = {}
        def get_setting(self, k): return self.d.get(k)
        def set_settings(self, d): self.d.update(d)
    q, s = queue.Queue(), S()
    qc = QueueController(q, s)
    got = []
    qc.orbit_cam_changed.connect(got.append)
    qc.on_backend(GUICommand(GUICommandType.OrbitCam, {"on": True, "cx": 1.0}))
    assert got == [{"on": True, "cx": 1.0}]
    assert qc.set_combat_cam(preset="extreme", shake=0.25, hz=120) == {"preset": "extreme", "shake": 0.25, "hz": 120}
    assert s.d["combat_cam_preset"] == "extreme" and s.d["combat_cam_shake"] == 0.25 and s.d["combat_cam_hz"] == 120
    sent = q.get_nowait()
    assert sent.com_type is GUICommandType.OrbitConfig and sent.data == {"preset": "extreme", "shake": 0.25, "hz": 120}
    ctl = MockController()
    assert ctl.combat_cam_config() == {"preset": "cinematic", "shake": 0.6, "hz": 90, "follow_casts": True}


def test_camera_page_combat_cam_controls_save_and_send_live():
    from src.ui.controller import MockController
    from src.ui.pages.camera import CameraPage
    _app()
    ctl = MockController()
    page = CameraPage(ctl, widget_tags={})
    assert page.cam_preset.currentData() == "cinematic" and page.cam_shake.value() == 60
    assert CC.HZ_CHOICES[page.cam_hz.value()] == 90 and "90" in page.cam_hz_lbl.text()
    assert [page.cam_preset.itemData(i) for i in range(page.cam_preset.count())] == list(CC.PRESETS)
    page.cam_preset.setCurrentIndex(page.cam_preset.findData("extreme"))
    page.cam_shake.setValue(0)
    page.cam_hz.setValue(CC.HZ_CHOICES.index(120))
    assert ctl.setting("combat_cam_preset") == "extreme" and ctl.setting("combat_cam_shake") == 0.0
    assert ctl.setting("combat_cam_hz") == 120
    cfgs = [e[1] for e in ctl.log if e[0] == "orbit_cfg"]
    assert {"preset": "extreme"} in cfgs and {"shake": 0.0} in cfgs and {"hz": 120} in cfgs
    page2 = CameraPage(ctl, widget_tags={})                                           # restored from the settings
    assert page2.cam_preset.currentData() == "extreme" and page2.cam_shake.value() == 0
    assert {"combat_cam_preset", "combat_cam_shake", "combat_cam_hz"} <= set(page.layout_keys())


def test_radar_canvas_merges_snapshot_and_live_orbit_cam_by_timestamp():
    from src import radar as R
    live = {"on": True, "ts": 10.0, "x": 1}
    assert R.merge_orbit_info(live, {"on": True, "ts": 9.0, "x": 2}) is live         # older snapshot loses
    newer = {"on": True, "ts": 11.0, "x": 3}
    assert R.merge_orbit_info(live, newer) is newer
    assert R.merge_orbit_info(live, None) is None                                     # orbit off


# ===================================================================== 7. release
def test_version_locales_readme_and_schedule():
    from src.version import APP_VERSION
    assert tuple(int(x) for x in APP_VERSION.split(".")) >= (1, 2, 5)                  # v1.3.0 is a later release
    assert f'version = "{APP_VERSION}"' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    vi = (ROOT / "version_info.txt").read_text(encoding="utf-8")
    assert f"u'ProductVersion', u'{APP_VERSION}.0'" in vi
    en = json.loads((ROOT / "locales" / "en.json").read_text(encoding="utf-8"))
    it = json.loads((ROOT / "locales" / "it.json").read_text(encoding="utf-8"))
    assert set(en) == set(it)
    for k in ("minimap.bg_opacity", "orbit.cam_style", "orbit.cam_style.cinematic", "orbit.cam_shake", "orbit.cam_hz"):
        assert en[k] and it[k]
    assert it["orbit.cam_style.orbit"] == "Orbita Fluida" and it["orbit.cam_style.cinematic"] == "Regia Cinematografica"
    assert it["orbit.cam_style.extreme"] == "Azione Estrema" and it["minimap.bg_opacity"].startswith("Opacità sfondo")
    assert "340" in en["settings.minimap_offset_x_tip"] and "340" in it["settings.minimap_offset_x_tip"]
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"**Version {APP_VERSION}**" in readme and "### New in 1.2.5" in readme
    sched = (ROOT / "RELEASE_SCHEDULE.md").read_text(encoding="utf-8")
    assert "### v1.2.5 (inclusa in v1.3.0, 19 dic 2026)" in sched      # 19 dic 2026: folded into v1.3.0


def test_no_wizwalker_in_new_code():
    for f in ("src/combat_cam.py", "src/combat_orbit.py", "src/overlay_prefs.py", "src/ui/pages/camera.py",
              "src/ui/widgets/minimap_controls.py"):
        assert "wizwalker" not in (ROOT / f).read_text(encoding="utf-8").lower()
