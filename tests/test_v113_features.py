"""Erebus v1.1.3: Sync sigil exit, in-combat freecam (Free | Spectator orbit), much wider radar zoom, Stats 3D,
Deck Viewer deck-name fix. No game, no network: every client / camera is a stub; names are placeholders."""
from __future__ import annotations

import asyncio
import json
import math
import os
import re
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from src import combat_orbit as orb
from src import radar as R
from src import radar3d as R3
from src import sigil_sync as SS
from src import stats3d as S3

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


# ====================================================================== 1. Sync sigil exit (pure engine)
def _obs(key, cd=True, pos=(0.0, 0.0, 0.0), zone="Dungeon/Hall", loading=False):
    return SS.SigilObs(key, zone, loading, cd, pos)


def _start(eng, keys, t=0.0):
    """Every client counting on the same sigil (positions slightly apart, like standing on it)."""
    return eng.update([_obs(k, True, (i * 5.0, 0.0, 0.0)) for i, k in enumerate(keys)], t)


def test_sigil_one_client_walks_off_others_follow_two_clients():
    eng = SS.SigilExitSync()
    assert _start(eng, ["A", "B"]) is None and set(eng.counting()) == {"A", "B"}
    off = (200.0, 0.0, 0.0)
    assert eng.update([_obs("A", False, off), _obs("B", True, (5.0, 0, 0))], 0.25) is None   # 1st poll: not confirmed
    plan = eng.update([_obs("A", False, off), _obs("B", True, (5.0, 0, 0))], 0.5)
    assert plan is not None and plan["leader"] == "A" and plan["followers"] == ["B"]
    assert plan["target"] == off and plan["zone"] == "Dungeon/Hall" and plan["anchor"] == (0.0, 0.0, 0.0)


@pytest.mark.parametrize("n", [2, 3, 4])
def test_sigil_multi_client_all_still_counting_follow(n):
    keys = [f"P{i}" for i in range(1, n + 1)]
    eng = SS.SigilExitSync()
    _start(eng, keys)
    obs = [_obs(keys[0], False, (300.0, 0, 0))] + [_obs(k, True, (5.0 * i, 0, 0)) for i, k in enumerate(keys[1:], 1)]
    eng.update(obs, 0.25)
    plan = eng.update(obs, 0.5)
    assert plan is not None and sorted(plan["followers"]) == sorted(keys[1:])
    targets = SS.exit_targets(plan["target"], len(plan["followers"]))
    assert len(targets) == n - 1 and all(math.dist(t[:2], plan["target"][:2]) == pytest.approx(SS.EXIT_SPACING)
                                         for t in targets)


def test_sigil_no_trigger_when_countdown_ends_and_group_enters_dungeon():
    eng = SS.SigilExitSync()
    _start(eng, ["A", "B", "C"])
    # countdown reaches 0: everybody loses it at once, nobody moved
    assert eng.update([_obs(k, False, (i * 5.0, 0, 0)) for i, k in enumerate("ABC")], 0.25) is None
    # then the loading screen (or a zone change) of any one of them
    assert eng.update([_obs("A", None, None, loading=True), _obs("B", False), _obs("C", False)], 0.5) is None
    assert eng.counting() == []
    # landing in the dungeon (new zone, different position) after the loading: still nothing
    assert eng.update([_obs(k, False, (900.0, 0, 0), zone="Dungeon/Inside") for k in "ABC"], 1.0) is None


def test_sigil_no_trigger_on_loading_or_zone_change_of_the_leaver():
    eng = SS.SigilExitSync()
    _start(eng, ["A", "B"])
    far = (500.0, 0, 0)
    assert eng.update([_obs("A", False, far, loading=True), _obs("B", True)], 0.25) is None
    _start(eng, ["A", "B"], 1.0)
    assert eng.update([_obs("A", False, far, zone="Elsewhere"), _obs("B", True)], 1.25) is None
    assert eng.counting() == []


def test_sigil_no_trigger_without_moving_or_when_alone_or_unreadable():
    eng = SS.SigilExitSync()
    _start(eng, ["A", "B"])
    for i in range(1, 6):                       # countdown lost but standing still (sigil cancelled): nothing
        assert eng.update([_obs("A", False, (2.0, 0, 0)), _obs("B", True)], i * 0.25) is None
    eng = SS.SigilExitSync()
    _start(eng, ["A", "B"])
    for i in range(1, 4):                       # unreadable countdown (None) never counts as "left"
        assert eng.update([_obs("A", None, (400.0, 0, 0)), _obs("B", True)], i * 0.25) is None
    eng = SS.SigilExitSync()
    eng.update([_obs("A", True), _obs("B", False, (50.0, 0, 0))], 0.0)   # only one client on the sigil
    eng.update([_obs("A", False, (300.0, 0, 0)), _obs("B", False, (50.0, 0, 0))], 0.25)
    assert eng.update([_obs("A", False, (300.0, 0, 0)), _obs("B", False, (50.0, 0, 0))], 0.5) is None


def test_sigil_anti_loop_cooldown_and_expected_exits():
    eng = SS.SigilExitSync()
    _start(eng, ["A", "B", "C"])
    off = (300.0, 0, 0)
    eng.update([_obs("A", False, off), _obs("B", True), _obs("C", True)], 0.25)
    plan = eng.update([_obs("A", False, off), _obs("B", True), _obs("C", True)], 0.5)
    assert plan and eng.until == pytest.approx(0.5 + SS.COOLDOWN_S)
    # the followers we moved lose the countdown away from the sigil: that is ours, never a new trigger
    moved = [_obs("A", False, off), _obs("B", False, (360.0, 0, 0)), _obs("C", False, (240.0, 0, 0))]
    for i in range(1, 6):
        assert eng.update(moved, 0.5 + i * 0.25) is None
    assert eng.counting() == []
    # a client re-entering the sigil during the cooldown and leaving again stays quiet until the cooldown is over
    eng.update([_obs("A", True), _obs("B", True), _obs("C", False, off)], 1.0)
    eng.update([_obs("A", False, off), _obs("B", True), _obs("C", False, off)], 1.25)
    assert eng.update([_obs("A", False, off), _obs("B", True), _obs("C", False, off)], 1.5) is None
    # after the cooldown a genuine walk-off triggers again
    eng.update([_obs("A", True), _obs("B", True), _obs("C", False, off)], 4.0)
    eng.update([_obs("A", False, off), _obs("B", True), _obs("C", False, off)], 4.25)
    plan = eng.update([_obs("A", False, off), _obs("B", True), _obs("C", False, off)], 4.5)
    assert plan and plan["followers"] == ["B"]


def test_sigil_fallback_target_goes_further_along_the_exit():
    assert SS.fallback_target((0.0, 0.0, 0.0), (100.0, 0.0, 5.0)) == pytest.approx((100.0 + SS.FALLBACK_STEP, 0.0, 5.0))
    assert SS.fallback_target(None, (1.0, 2.0, 3.0)) == (1.0 + SS.FALLBACK_STEP, 2.0, 3.0)


class _Pos:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


class _Body:
    def __init__(self, c):
        self.c = c

    async def position(self):
        return _Pos(*self.c.pos)


class _SigilClient:
    def __init__(self, title, pos=(0.0, 0.0, 0.0), counting=True, zone="Dungeon/Hall"):
        self.title, self.pos, self.counting, self.zone, self.loading = title, pos, counting, zone, False
        self.body = _Body(self)
        self.teleports = []

    async def is_loading(self):
        return self.loading

    async def zone_name(self):
        return self.zone


def _runner(clients, *, sticky=()):
    notes, logs = [], []

    async def countdown(c):
        return c.counting

    async def teleport(c, xyz):
        c.teleports.append(xyz)
        c.pos = xyz
        if c.title not in sticky:
            c.counting = False                     # moved off the sigil: the countdown disappears

    async def nosleep(_s):
        await asyncio.sleep(0)                      # yields (a running _loop must not starve the event loop)

    clock = [0.0]
    r = SS.SigilExitRunner(get_clients=lambda: clients, teleport=teleport, notify=notes.append,
                           log=lambda lvl, m: logs.append((lvl, m)), countdown=countdown, sleep=nosleep,
                           clock=lambda: clock[0])
    return r, notes, logs, clock


@pytest.mark.parametrize("n", [2, 3, 4])
def test_sigil_runner_moves_every_follower_and_reports(n):
    cs = [_SigilClient(f"Wizard {i}", (i * 5.0, 0.0, 0.0)) for i in range(n)]
    r, notes, _logs, clock = _runner(cs)

    async def go():
        assert await r.tick_once() is None
        cs[0].counting, cs[0].pos = False, (400.0, 0.0, 0.0)
        for step in (1, 2):
            clock[0] = step * 0.25
            plan = await r.tick_once()
        return plan
    plan = run(go())
    assert plan and plan["leader"] == "Wizard 0"
    assert all(len(c.teleports) == 1 and math.dist(c.teleports[0][:2], (400.0, 0.0)) == pytest.approx(SS.EXIT_SPACING)
               for c in cs[1:])
    assert notes[-1] == {"action": "sigil_exit", "state": "done", "leader": "Wizard 0", "moved": n - 1, "total": n - 1}


def test_sigil_runner_fallback_when_the_countdown_stays():
    cs = [_SigilClient("Wizard A"), _SigilClient("Wizard B", (5.0, 0, 0))]
    r, notes, logs, clock = _runner(cs, sticky={"Wizard B"})

    async def go():
        await r.tick_once()
        cs[0].counting, cs[0].pos = False, (300.0, 0.0, 0.0)
        clock[0] = 0.25; await r.tick_once()
        clock[0] = 0.5; return await r.tick_once()
    assert run(go())
    assert len(cs[1].teleports) == 2                                  # ring around the leader, then the fallback
    assert cs[1].teleports[1][0] > cs[1].teleports[0][0] + 50          # further along the exit direction
    assert notes[-1]["moved"] == 0 and any(lvl == "warn" for lvl, _m in logs)


def test_sigil_runner_needs_two_clients_and_toggle_notifies():
    cs = [_SigilClient("Wizard A")]
    r, notes, _l, _c = _runner(cs)
    assert run(r.tick_once()) is None and r.engine.counting() == []

    async def toggle():
        r.set_enabled(True)
        await asyncio.sleep(0)
        on_task = r.task
        r.set_enabled(False)
        return on_task
    task = run(toggle())
    assert task is not None and r.task is None and not r.enabled
    assert [n["state"] for n in notes] == ["on", "off"]


def test_sigil_read_obs_is_safe_on_errors():
    class Broken(_SigilClient):
        async def is_loading(self):
            raise RuntimeError("unreadable")

    async def cd(_c):
        return True
    o = run(SS.read_obs(Broken("Wizard A"), "A", cd))
    assert o.loading is True and o.countdown is None and o.pos is None      # unreadable = loading = no trigger


class _Win:
    def __init__(self, name, kids=(), visible=True):
        self._name, self._kids, self.visible = name, list(kids), visible

    async def name(self):
        return self._name

    async def children(self):
        return self._kids


def test_countdown_reader_finds_the_minigame_timer_window(monkeypatch):
    from src.erebus_core.memory import resolve

    async def vis(w):
        return w.visible
    monkeypatch.setattr(resolve, "effective_visible", vis)
    timer = _Win(SS.SIGIL_TIMER_WINDOW, [_Win("timerWindow"), _Win("countdownToTeleport")])

    class C:
        root_window = _Win("Root", [_Win("WorldView", [timer])])

        async def get_world_view_window(self):
            return self.root_window._kids[0]
    rd = SS.CountdownReader(clock=lambda: 0.0)
    c = C()
    assert run(rd(c)) is True
    timer.visible = False
    assert run(rd(c)) is False                                        # cached window, hidden = not counting

    class Empty:
        root_window = _Win("Root", [])

        async def get_world_view_window(self):
            raise RuntimeError("no world view")
    monkeypatch.setattr("src.erebus_core.ui_tree.UITree.find", lambda self, name, budget=0: _none())
    assert run(SS.CountdownReader(clock=lambda: 0.0)(Empty())) is False


async def _none():
    return None


# ====================================================================== 1b. Sync Bar / Settings toggle
def test_sync_bar_and_settings_toggle_mirror_and_persist():
    from src.ui.controller import MockController
    from src.ui.pages.settings import SettingsPage
    from src.ui.widgets.sync_bar import SyncBar, status_text
    _app()
    ctl = MockController()
    bar, st = SyncBar(ctl), SettingsPage(ctl)
    assert not bar.sigil_exit.isChecked() and not st.sigil_exit.isChecked()           # default OFF
    assert bar.sigil_exit.isEnabled()
    bar.sigil_exit.setChecked(True)
    assert ctl.setting("sync_sigil_exit") is True and st.sigil_exit.isChecked()
    assert ("sync", "sigil_exit", {"on": True}) in ctl.log
    st.sigil_exit.setChecked(False)
    assert ctl.setting("sync_sigil_exit") is False and not bar.sigil_exit.isChecked()
    assert "sync_sigil_exit" not in st.w                                              # live, not via Save
    assert status_text({"action": "sigil_exit", "state": "done", "leader": "Wizard A", "moved": 2, "total": 3})
    assert status_text({"action": "sigil_exit", "state": "on"}) != status_text({"action": "sigil_exit", "state": "off"})


def test_settings_defaults_v113():
    from src.settings_manager import DEFAULT_SETTINGS
    assert DEFAULT_SETTINGS["sync_sigil_exit"] is False
    assert DEFAULT_SETTINGS["orbit_prefs"] == {} and DEFAULT_SETTINGS["minimap_zoom_index"] is None


# ====================================================================== 2. Combat orbit math + spectator mode
def test_orbit_barycentre_and_player_fallback():
    P = orb._P
    c = orb.circle_center([P(0, 0, 0), P(100, 0, 10), P(100, 100, 20), P(0, 100, 30)])
    assert (c.x, c.y, c.z) == pytest.approx((50, 50, 15))
    me = P(7, 8, 9)
    assert orb.circle_center([P(1, 1, 1)], fallback=me) is me                       # one participant: the player
    assert orb.circle_center([], fallback=me) is me
    assert orb.circle_center([P(0, 0, 0), P(float("nan"), 0, 0)], fallback=me) is me


@pytest.mark.parametrize("deg", [0, 90, 180, 270, 33])
def test_orbit_position_on_circle_and_look_at(deg):
    from src.teleport_math import calculate_pitch, calculate_yaw
    center = orb._P(1000.0, -500.0, 40.0)
    st = orb.OrbitState(radius=800, height=600)
    st.set_angle_deg(deg)
    x, y, z, yaw, pitch = orb.pose_for(center, st)
    assert math.hypot(x - center.x, y - center.y) == pytest.approx(800)
    assert z == pytest.approx(640)
    assert yaw == pytest.approx(calculate_yaw(orb._P(x, y, z), center))
    assert pitch == pytest.approx(calculate_pitch(orb._P(x, y, z), center))
    assert pitch != 0                                                               # looks down at the arena


def test_orbit_speed_zero_pauses_and_reverse_direction():
    st = orb.OrbitState(speed_deg=0)
    st.set_angle_deg(45)
    st.step(5.0)
    assert math.degrees(st.angle) == pytest.approx(45)                              # 0 = fixed framing
    st.configure({"speed": 30})
    st.step(1.0)
    assert math.degrees(st.angle) == pytest.approx(75)
    st.configure({"reverse": True})
    assert st.angular_speed() < 0
    st.step(1.0)
    assert math.degrees(st.angle) == pytest.approx(45)
    st.configure({"auto_rotate": False})
    st.step(3.0)
    assert math.degrees(st.angle) == pytest.approx(45)


def test_orbit_prefs_sanitize_roundtrip():
    assert orb.sanitize_prefs({"radius": 99999, "height": "500", "speed": -4, "reverse": 1, "junk": 3}) == {
        "radius": orb.MAX_RADIUS, "height": 500.0, "speed": 0.0, "reverse": True}
    assert orb.sanitize_prefs("bad") == {} and orb.sanitize_prefs({"radius": float("inf")}) == {}
    st = orb.OrbitState()
    st.configure(orb.sanitize_prefs({"radius": 1200, "height": 300, "speed": 20, "reverse": True}))
    assert orb.prefs_of(st) == {"radius": 1200.0, "height": 300.0, "speed": 20.0, "reverse": True}


def test_orbit_radar_info():
    st = orb.OrbitState(radius=500)
    assert orb.radar_info(False, orb._P(0, 0, 0), st) is None
    assert orb.radar_info(True, None, st) is None
    info = orb.radar_info(True, orb._P(10, 20, 30), st)
    assert info["radius"] == 500 and math.hypot(info["x"] - 10, info["y"] - 20) == pytest.approx(500)


def test_combat_guard_rules():
    g = orb.CombatCamGuard()
    assert not g.can_select() and not g.request("spectator")                        # outside a duel: locked
    g.observe(client="A", in_battle=True, zone="Z")
    assert g.can_select() and g.request("spectator") and not g.request("bogus")
    assert g.observe(client="A", in_battle=True, zone="Z") == ""
    assert g.observe(client="A", in_battle=False, zone="Z") == "stop" and g.mode == "free"   # duel over
    g.observe(client="A", in_battle=True, zone="Z"); g.request("spectator")
    assert g.observe(client="A", in_battle=True, zone="Other") == "stop"             # zone change
    g.observe(client="A", in_battle=True, zone="Z"); g.request("spectator")
    assert g.observe(client="", in_battle=False, zone="") == "stop"                  # unhooked


class _Freecam:
    def __init__(self, client):
        self.on, self.client, self.toggles = False, client, []

    async def toggle(self, source=""):
        self.on = not self.on
        self.toggles.append((source, self.on))

    def resolve_target(self):
        return self.client


class _Client:
    title = "Wizard A"

    def __init__(self):
        self.fight, self.zone = True, "Arena/Z1"


def _watcher():
    c = _Client()
    fc = _Freecam(c)
    notes = []

    async def center(_c):
        return orb._P(0, 0, 0)

    async def cam(_c):
        class Cam:
            async def write_position(self, _p): pass
            async def update_orientation(self, _o): pass
        return Cam()
    o = orb.CombatOrbit(freecam=fc, get_camera=cam, get_center=center)

    async def fight(cl):
        return cl.fight

    async def zone(cl):
        return cl.zone
    w = orb.CombatCamWatcher(orbit=o, get_client=lambda: fc.client, in_battle=fight, zone_of=zone, notify=notes.append)
    return w, o, fc, c, notes


def test_combat_watcher_spectator_start_and_auto_stop_on_duel_end():
    w, o, fc, c, notes = _watcher()

    async def go():
        st = await w.set_mode("spectator")
        assert st["mode"] == "spectator" and o.on and fc.on and st["can_select"]
        c.fight = False                                                             # duel over
        st = await w.poll()
        assert not o.on and not fc.on and st["mode"] == "free" and not st["can_select"]   # camera handed back
        st = await w.set_mode("spectator")                                          # refused outside a duel
        assert st["mode"] == "free" and not o.on
    run(go())
    assert notes and notes[-1]["mode"] == "free"


def test_combat_watcher_stops_on_zone_change_and_free_keeps_freecam():
    w, o, fc, c, _n = _watcher()

    async def go():
        await w.set_mode("spectator")
        c.zone = "Elsewhere/Z2"
        await w.poll()
        assert not o.on and not fc.on
        await w.set_mode("spectator")
        st = await w.set_mode("free")
        assert st["mode"] == "free" and not o.on and fc.on                          # free: the user flies from here
    run(go())


def test_camera_page_mode_selector_locked_outside_duel():
    from src.ui.controller import MockController
    from src.ui.pages.camera import CameraPage
    _app()
    ctl = MockController()
    page = CameraPage(ctl, widget_tags={})
    assert not page.mode_btns["spectator"].isEnabled() and page.mode_btns["free"].isChecked()
    assert page.mode_btns["spectator"].toolTip()
    page.pick_combat_mode("spectator")
    assert ("combat_cam", "spectator") not in ctl.log
    ctl.mock_combat = {"in_battle": True, "client": "Wizard A", "orbit": False}
    ctl.combat_cam_changed.emit({"in_battle": True, "client": "Wizard A", "mode": "free", "orbit": False,
                                 "can_select": True})
    assert page.mode_btns["spectator"].isEnabled()
    page.mode_btns["spectator"].click()
    assert ("combat_cam", "spectator") in ctl.log and page.mode_btns["spectator"].isChecked()
    ctl.combat_cam_changed.emit({"in_battle": False, "client": "Wizard A", "mode": "free", "orbit": False,
                                 "can_select": False})
    assert page.mode_btns["free"].isChecked() and not page.mode_btns["spectator"].isEnabled()
    page.orbit_sliders["radius"].setValue(1500); page.orbit_reverse.setChecked(True)
    page.save_orbit_prefs()
    assert ctl.setting("orbit_prefs")["radius"] == 1500 and ctl.setting("orbit_prefs")["reverse"] is True
    page2 = CameraPage(ctl, widget_tags={})                                         # prefs restored
    assert page2.orbit_sliders["radius"].value() == 1500 and page2.orbit_reverse.isChecked()


# ====================================================================== 3. Radar zoom
def test_zoom_levels_extended_down_with_unchanged_defaults():
    assert list(R.ZOOM_LEVELS) == sorted(R.ZOOM_LEVELS) and len(set(R.ZOOM_LEVELS)) == len(R.ZOOM_LEVELS)
    assert R.ZOOM_LEVELS[0] <= 0.002 and R.ZOOM_LEVELS[-1] == 0.5
    assert R.ZOOM_LEVELS[R.DEFAULT_ZOOM] == 0.1 and R.ZOOM_LEVELS[R.MINIMAP_DEFAULT_ZOOM] == 0.065
    assert R.ZOOM_LEVELS[R.WIDE_ZOOM_COUNT:] == R.LEGACY_ZOOM_LEVELS


def test_saved_zoom_indices_clamped_and_migrated():
    n = len(R.ZOOM_LEVELS)
    assert R.clamp_zoom_index(999) == n - 1 and R.clamp_zoom_index(-5) == 0
    assert R.clamp_zoom_index("x") == R.DEFAULT_ZOOM and R.clamp_zoom_index(float("nan")) == R.DEFAULT_ZOOM
    assert R.saved_zoom_index(None, 3) == 3 + R.WIDE_ZOOM_COUNT                     # v1.1.2 index, same scale
    assert R.ZOOM_LEVELS[R.saved_zoom_index(None, 3)] == R.LEGACY_ZOOM_LEVELS[3]
    assert R.saved_zoom_index(None, 99) == n - 1 and R.saved_zoom_index(None, "junk") == R.MINIMAP_DEFAULT_ZOOM
    assert R.saved_zoom_index(0, 5) == 0 and R.saved_zoom_index(None, None) == R.MINIMAP_DEFAULT_ZOOM
    assert R.saved_zoom_index(True, None) == R.MINIMAP_DEFAULT_ZOOM
    assert R.zoom_step(0, -120) == 0 and R.zoom_step(n - 1, 120) == n - 1 and R.zoom_step(50, 0) == n - 1


@pytest.mark.parametrize("scale", R.ZOOM_LEVELS)
def test_ring_step_never_saturates(scale):
    step = R.ring_step(scale)
    assert step * scale >= R.RING_MIN_PX or step == R.RING_STEPS[-1]
    assert R3.ring_step(scale) == step
    label = R.ring_label(step)
    assert len(label) <= 5                                                          # "200k", "2500": never long numbers


def test_ring_labels():
    assert R.ring_label(250) == "250" and R.ring_label(25000) == "25k" and R.ring_label(200000) == "200k"
    assert R.ring_label(1500) == "1500" and R.ring_label(12500) == "12.5k"


def test_zoom_on_cursor_and_pan_at_wide_zoom():
    v = R.RadarView(200, 200, R.ZOOM_LEVELS[R.DEFAULT_ZOOM], (1000.0, -2000.0))
    wx, wy = v.to_world(330, 90)
    for new in (R.ZOOM_LEVELS[0], R.ZOOM_LEVELS[-1]):
        c = R.zoom_center(v, new, 330, 90)
        v2 = R.RadarView(200, 200, new, c)
        assert v2.to_world(330, 90) == pytest.approx((wx, wy))
    wide = R.RadarView(200, 200, R.ZOOM_LEVELS[0], (0.0, 0.0))
    c = R.drag_center(wide, 100, 0)
    assert c[0] == pytest.approx(-100 / R.ZOOM_LEVELS[0])
    pan = R.PanState(follow=False, center=c)
    pan.recenter()
    assert pan.origin((5.0, 6.0)) == (5.0, 6.0)


def test_drop_lines_hidden_when_tiny():
    assert not R3.needs_drop_line(10.0, 0.0, scale=0.0015)                         # 0.015 px: no hairline clutter
    assert R3.needs_drop_line(500.0, 0.0, scale=0.1)


def test_wide_zoom_canvases_paint_with_orbit_overlay():
    from src.ui.pages.radar import RadarCanvas
    from src.ui.radar3d_view import Radar3DCanvas
    _app()
    info = orb.radar_info(True, orb._P(0, 0, 0), orb.OrbitState(radius=900))
    for cls in (RadarCanvas, Radar3DCanvas):
        cv = cls()
        cv.resize(400, 300)
        cv.orbit_info = info
        cv.zoom = 0
        cv.grab()
        cv.zoom = 999 if cls is Radar3DCanvas else len(R.ZOOM_LEVELS) - 1
        assert 0 <= cv.zoom < len(R.ZOOM_LEVELS)
        cv.grab()


def test_minimap_zoom_migration_reads_legacy_setting():
    from src.ui.controller import MockController
    from src.ui.minimap import minimap_zoom
    ctl = MockController()
    ctl.save_local_setting("minimap_zoom", 4)
    assert minimap_zoom(ctl) == 4 + R.WIDE_ZOOM_COUNT
    ctl.save_local_setting("minimap_zoom_index", 1)
    assert minimap_zoom(ctl) == 1


# ====================================================================== 4. Stats 3D
def _member(name, school="Fire", **calc):
    base = {"damage": {"Fire": 80.0, "": 5.0}, "resist": {"": 30.0}, "pierce": {"Fire": 12.0}, "crit": {"Fire": 450.0},
            "block": {}, "mods": [{"kind": "outgoing", "percent": 35.0, "school": "Fire", "name": "Blade"},
                                 {"kind": "outgoing", "percent": 20.0, "school": "Storm", "name": "Other"},
                                 {"kind": "incoming", "percent": -50.0, "school": "", "name": "Shield"}],
            "accuracy": 18.0, "power_pip": 75.0}
    base.update(calc)
    return {"name": name, "school": school, "side": "ally", "hp": 1, "max_hp": 2, "calc": base}


def test_stats3d_metrics_from_real_roster_fields():
    m = S3.member_metrics(_member("Wizard A"))
    assert m == {"damage": 85.0, "resist": 30.0, "accuracy": 18.0, "critical": 450.0, "pierce": 12.0,
                 "power_pip": 75.0, "outgoing": 35.0, "incoming": -50.0}
    storm = S3.member_metrics(_member("Wizard A"), school="Storm")
    assert storm["damage"] == 5.0 and storm["outgoing"] == 20.0                     # per school
    assert set(S3.member_metrics(None).values()) == {None}
    unread = S3.member_metrics(_member("Wizard B", accuracy=None, power_pip=None, stats_read=False))
    assert unread["damage"] is None and unread["accuracy"] is None and unread["outgoing"] == 35.0
    assert set(S3.member_metrics({"name": "Mob"}).values()) == {None}              # no calc at all: nothing invented


def test_stats3d_series_selection_and_scales():
    roster = {"allies": [_member("Wizard A")], "enemies": [_member("Boss X", "Ice", damage={"Ice": 350.0})]}
    s = S3.series_for(roster, [("allies", 0), ("enemies", 0), ("enemies", 7)])
    assert [x.name for x in s] == ["Wizard A", "Boss X"] and s[1].school == "Ice"
    sc = S3.axis_scales(s)
    assert sc["damage"] == 350.0 and sc["resist"] == 100.0                           # raised only above the nominal max
    assert S3.normalized(None, 100) is None and S3.normalized(-50, 100) == 0.5 and S3.normalized(500, 100) == 1.0
    assert S3.format_value("incoming", -50.0) == "-50%" and S3.format_value("critical", 450.0) == "450"


def test_stats3d_projection_rotation_and_reset():
    v = S3.View3D(100, 100, 50)
    x, y, _d = v.project(0, 0, 0)
    assert (x, y) == pytest.approx((100, 100))
    _x, y_up, _ = v.project(0, 0, 1)
    assert y_up < 100                                                               # z goes up on screen
    r = v.rotate(100, 1000)
    assert r.pitch == pytest.approx(S3.PITCH_MAX) and r.yaw != v.yaw
    assert v.rotate(0, -1000).pitch == pytest.approx(S3.PITCH_MIN)
    assert r.reset().yaw == S3.YAW_DEFAULT and r.reset().pitch == S3.PITCH_DEFAULT
    full = v.rotate(2 * math.pi / S3.YAW_PER_PX, 0)
    assert full.project(1, 0, 0)[:2] == pytest.approx(v.project(1, 0, 0)[:2])      # 360 degrees: same picture


def test_stats3d_layouts_and_hit_testing():
    s = S3.series_for({"allies": [_member("Wizard A")]}, [("allies", 0)])
    sc = S3.axis_scales(s)
    pts = S3.radar_points(s[0], sc)
    assert len(pts) == len(S3.AXES) and pts[0][0] == "damage"
    v = S3.View3D(200, 200, 100)
    verts = [(0, k, p, raw) for k, p, raw in pts]
    px, py, _ = v.project(*pts[2][1])
    assert S3.hit_vertex(v, verts, px + 2, py) == (0, "accuracy", 18.0)
    assert S3.hit_vertex(v, verts, -500, -500) is None
    bars = S3.column_layout(s, sc)
    assert len(bars) == len(S3.AXES) and all(b["h"] is not None for b in bars)
    b = next(b for b in bars if b["key"] == "power_pip")
    tx, ty, _ = v.project(b["x"], b["y"], b["h"])
    assert S3.hit_bar(v, bars, tx, ty)["key"] == "power_pip"
    faces = S3.projected_faces(v, bars)
    assert [f[0] for f in faces] == sorted((f[0] for f in faces), reverse=True)    # painter order: far to near
    none_bars = S3.column_layout(S3.series_for({"allies": [{"name": "Mob"}]}, [("allies", 0)]), sc)
    assert all(b["h"] is None for b in none_bars) and S3.projected_faces(v, none_bars) == []


@pytest.mark.parametrize("glass", [False, True])
def test_stats3d_widget_paints_rotates_and_tooltips(glass):
    from PyQt6.QtCore import QPointF, Qt
    from PyQt6.QtGui import QMouseEvent
    from PyQt6.QtCore import QEvent
    from src.ui import theme
    from src.ui.widgets.stats3d_view import Stats3DPanel
    _app()
    old = theme.current_theme() if hasattr(theme, "current_theme") else None
    if hasattr(theme, "set_theme"):
        theme.set_theme("liquid_glass" if glass else "classic")
    try:
        p = Stats3DPanel()
        p.resize(520, 380)
        p.view.resize(500, 320)
        p.view.grab()                                                               # empty: placeholder, no crash
        roster = {"allies": [_member("Wizard A")], "enemies": [_member("Boss X", "Ice")]}
        p.set_selection(roster, ("allies", 0), ("enemies", 0))
        assert [s.name for s in p.view.series] == ["Wizard A"]
        p.compare.setChecked(True)
        assert [s.name for s in p.view.series] == ["Wizard A", "Boss X"]
        p.view.grab()
        view = p.view._fit()
        x, y, _ = view.project(*S3.radar_points(p.view.series[0], p.view.scales)[0][1])
        hit = p.view.hit(x, y)
        assert hit is not None and hit[1] == "damage"
        assert "85%" in p.view.tooltip_text(hit) and "Wizard A" in p.view.tooltip_text(hit)
        yaw0 = p.view.view.yaw
        for typ, pos, btn in ((QEvent.Type.MouseButtonPress, QPointF(100, 100), Qt.MouseButton.LeftButton),
                              (QEvent.Type.MouseMove, QPointF(160, 120), Qt.MouseButton.LeftButton)):
            ev = QMouseEvent(typ, pos, pos, btn, btn, Qt.KeyboardModifier.NoModifier)
            (p.view.mousePressEvent if typ == QEvent.Type.MouseButtonPress else p.view.mouseMoveEvent)(ev)
        assert p.view.view.yaw != yaw0
        p.view.mouseReleaseEvent(None)
        p.view.reset_view()
        assert p.view.view.yaw == S3.YAW_DEFAULT
        p.mode.setCurrentIndex(1)
        assert p.view.mode == "columns"
        p.view.grab()
        p.set_selection(roster, ("enemies", 0), None)                              # participant change
        assert [s.name for s in p.view.series] == ["Boss X"]
        p.set_selection({}, None, None)
        assert p.view.series == []
        p.view.grab()
    finally:
        if old is not None and hasattr(theme, "set_theme"):
            theme.set_theme(old)


def test_stats_page_hosts_stats3d_and_follows_the_selection():
    from src.ui.controller import MockController
    from src.ui.pages.stats import StatsPage
    _app()
    ctl = MockController()
    page = StatsPage(ctl, widget_tags={})
    roster = {"allies": [_member("Wizard A"), _member("Wizard B", "Storm")], "enemies": [_member("Boss X", "Ice")]}
    page.duel_circle.set_ally_count(2); page.duel_circle.set_enemy_count(1)
    page._on_roster(roster)
    assert page.kill_calc is not None and page.stats3d_card is not None              # calculators kept
    page._on_roster_click("allies", 1)
    assert [s.name for s in page.stats3d.view.series] == ["Wizard B"]
    page.stats3d.compare.setChecked(True)
    names = [s.name for s in page.stats3d.view.series]
    assert names[0] == "Wizard B" and len(names) <= 2
    page._on_roster({"allies": [], "enemies": []})                                   # duel over: nothing invented
    assert page.stats3d.view.series == []


# ====================================================================== deck name, events, locales, version
def test_deck_display_key_reads_through_the_wiz_template(monkeypatch):
    from src import deck_view as DV

    class Core:                                      # CoreTemplate: no display_name
        hook_handler = None

        async def read_base_address(self):
            return 0x1234

    class Item:
        async def object_template(self):
            return Core()

    class Wiz:
        def __init__(self, hh, base):
            self.base = base

        async def display_name(self):
            return "Items_00000001"
    monkeypatch.setattr("src.erebus_core.memory.memory_objects.game_object_template.DynamicWizGameObjectTemplate", Wiz)
    assert run(DV.deck_display_key(Item())) == "Items_00000001"

    class Bad(Wiz):
        async def display_name(self):
            return "\x00\x01junk"
    monkeypatch.setattr("src.erebus_core.memory.memory_objects.game_object_template.DynamicWizGameObjectTemplate", Bad)
    assert run(DV.deck_display_key(Item())) == ""


def test_ui_events_parity_with_new_combat_cam_status():
    from src.gui.commands import GUICommand, GUICommandType
    from src.ui.controller import UI_EVENTS, QueueController
    assert "CombatCamStatus" in UI_EVENTS and len(set(UI_EVENTS)) == len(UI_EVENTS)
    assert all(n in GUICommandType.__members__ for n in UI_EVENTS)
    assert "CombatCamMode" in GUICommandType.__members__
    _app()
    import queue
    ctl = QueueController(queue.Queue(), queue.Queue())
    got = []
    ctl.combat_cam_changed.connect(got.append)
    ctl.on_backend(GUICommand(GUICommandType.CombatCamStatus, {"in_battle": True, "mode": "spectator"}))
    assert got == [{"in_battle": True, "mode": "spectator"}]


def test_erebus_wires_v113_backend():
    src = (ROOT / "erebus.py").read_text(encoding="utf-8")
    assert "SigilExitRunner(" in src and 'act == "sigil_exit"' in src
    assert "CombatCamWatcher(" in src and "GUICommandType.CombatCamMode" in src
    assert "services.orbit = combat_orbit" in src and 'get_setting("orbit_prefs")' in src
    assert not _WW_IMPORT.search(src)


def test_locales_parity_and_new_keys():
    en = json.loads((ROOT / "locales" / "en.json").read_text(encoding="utf-8"))
    it = json.loads((ROOT / "locales" / "it.json").read_text(encoding="utf-8"))
    assert set(en) == set(it)
    for k in ("sync.sigil_exit", "sync.sigil_exit_done", "orbit.combat_mode", "orbit.mode.spectator",
              "orbit.mode_locked_tip", "orbit.reverse", "stats3d.title", "stats3d.axis.power_pip", "stats3d.mode.columns"):
        assert en[k] and it[k]
    for k in en:
        assert set(re.findall(r"\{(\w+)\}", en[k])) == set(re.findall(r"\{(\w+)\}", it[k])), k


def test_version_is_113_or_later():
    from src.version import APP_VERSION
    assert tuple(int(x) for x in APP_VERSION.split(".")) >= (1, 1, 3)
    assert "1.1.3" in (ROOT / "README.md").read_text(encoding="utf-8")


_WW_IMPORT = re.compile(r"^\s*(import|from)\s+wiz" + r"walker\b", re.M)


def test_no_wizwalker_import_in_v113_modules():
    for rel in ("src/sigil_sync.py", "src/stats3d.py", "src/ui/widgets/stats3d_view.py", "src/combat_orbit.py",
                "src/deck_view.py", "src/duel_roster.py"):
        assert not _WW_IMPORT.search((ROOT / rel).read_text(encoding="utf-8")), rel
