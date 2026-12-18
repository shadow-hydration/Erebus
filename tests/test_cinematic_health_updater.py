"""v1.1.0 CP4: cinematic camera presets + Auto-Orbit math and runner, Engine Health aggregation and widget,
updater (official repo by id, latest public release only, semver, banner without silent downloads)."""
import asyncio
import io
import json
import math
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from src import combat_orbit as orb
from src import engine_health as EH
from src import updater
from src.combat_orbit import OrbitState, pose_for

C = orb._P(1000.0, -500.0, 50.0)


def _pitch_deg(state):
    return math.degrees(pose_for(C, state)[4])


# ------------------------------------------------------------------ presets
def test_presets_exist_and_are_within_limits():
    assert set(orb.PRESETS) == {"arena", "topdown", "lowhero", "free"}
    for name, cfg in orb.PRESETS.items():
        if cfg:
            assert orb.MIN_RADIUS <= cfg["radius"] <= orb.MAX_RADIUS
            assert orb.MIN_HEIGHT <= cfg["height"] <= orb.MAX_HEIGHT
            assert orb.MIN_LIFT <= cfg["lift"] <= orb.MAX_LIFT


def test_preset_camera_angles():
    s = OrbitState()
    for name in ("arena", "topdown", "lowhero"):
        assert s.apply_preset(name, snap=True)
        x, y, z, yaw, pitch = pose_for(C, s)
        assert math.hypot(x - C.x, y - C.y) == pytest.approx(s.radius)
        assert z == pytest.approx(C.z + s.height)
    s.apply_preset("arena", snap=True); arena = _pitch_deg(s)
    s.apply_preset("topdown", snap=True); top = _pitch_deg(s)
    s.apply_preset("lowhero", snap=True); low = _pitch_deg(s)
    assert top > 80                        # almost overhead
    assert 25 < arena < 50                 # high panoramic
    assert low < 0                         # camera below the aim point: looks up at the duelists
    assert not orb.PRESETS["topdown"]["auto_rotate"] and orb.PRESETS["arena"]["auto_rotate"]


def test_camera_always_looks_at_the_aim_point():
    from src.teleport_math import calculate_pitch, calculate_yaw
    s = OrbitState()
    s.apply_preset("lowhero", snap=True)
    for deg in (0, 90, 200, 359):
        s.set_angle_deg(deg)
        x, y, z, yaw, pitch = pose_for(C, s)
        aim = orb._P(C.x, C.y, C.z + s.lift)
        assert yaw == pytest.approx(calculate_yaw(orb._P(x, y, z), aim))
        assert pitch == pytest.approx(calculate_pitch(orb._P(x, y, z), aim))


def test_preset_change_glides_and_converges():
    s = OrbitState()
    s.apply_preset("arena", snap=True)
    s.apply_preset("topdown")
    s.step(0.1)
    assert orb.PRESETS["arena"]["height"] < s.height < orb.PRESETS["topdown"]["height"]     # no snap
    for _ in range(200):
        s.step(0.02)
    assert (s.radius, s.height, s.lift) == (200.0, 2200.0, 0.0) and not s.targets


def test_live_slider_wins_over_running_glide():
    s = OrbitState()
    s.apply_preset("arena", snap=True)
    s.apply_preset("topdown")
    s.configure({"height": 900})
    for _ in range(100):
        s.step(0.02)
    assert s.height == 900 and s.radius == pytest.approx(200, abs=1)


def test_auto_orbit_full_turn_time_and_free_preset():
    s = OrbitState(speed_deg=12.0, auto_rotate=True)
    s.set_angle_deg(0)
    for _ in range(1500):                  # 30 s at 50 Hz = 360 degrees at 12 deg/s
        s.step(0.02)
    assert min(s.angle, math.tau - s.angle) == pytest.approx(0, abs=1e-6)
    s.apply_preset("free")
    a = s.angle
    s.step(1.0)
    assert not s.auto_rotate and s.angle == a
    assert not s.apply_preset("nope")


# ------------------------------------------------------------------ runner: presets / auto-orbit / elastic restore
class _Freecam:
    def __init__(self, on=False):
        self.on, self.client, self.toggles = on, object() if on else None, []

    async def toggle(self, source):
        self.toggles.append(source)
        self.on = not self.on
        self.client = object() if self.on else None
        return self.on


def _orbit(fc):
    async def cam(_c): return None
    async def center(_c): return None
    return orb.CombatOrbit(freecam=fc, get_camera=cam, get_center=center)


def test_auto_orbit_off_always_restores_the_elastic_camera():
    async def go():
        fc = _Freecam(on=True)                  # user already had the freecam on
        o = _orbit(fc)
        assert await o.set_auto_orbit(True) and o.on and o.state.auto_rotate
        assert fc.toggles == []                 # reused the running freecam
        assert not await o.set_auto_orbit(False)
        assert not o.on and not fc.on and fc.toggles == ["orbit-gui-auto-off"]
    asyncio.run(go())


def test_preset_starts_orbit_and_free_keeps_freecam():
    async def go():
        fc = _Freecam()
        o = _orbit(fc)
        assert await o.apply_preset("topdown")
        assert o.on and fc.on and o.state.preset == "topdown" and o.state.height == 2200   # snapped: orbit was off
        await o.apply_preset("arena")
        assert o.state.targets                  # orbit running: glides
        assert await o.apply_preset("free") is False
        assert not o.on and fc.on               # camera stays where the orbit left it
        assert await o.apply_preset("bogus") is False
    asyncio.run(go())


# ------------------------------------------------------------------ engine health
def _rows(**over):
    rows = [{"name": "BaseAddress", "status": "OK"},
            {"name": "Camera / Freecam", "status": "OK"},
            {"name": "  camera: ElasticCamController", "status": "OK"},
            {"name": "build match GameClient set_camera vtable slot", "status": "OK"},
            {"name": "Duel", "status": "INFO"},
            {"name": "build match DuelManager global", "status": "OK"},
            {"name": "CombatParticipant list", "status": "INFO"}]
    for r in rows:
        if r["name"].strip() in over:
            r["status"] = over[r["name"].strip()]
    return rows


PROFILE = {"key": "abc123def456", "locale": "IT", "layout": "it", "fields": "19/19", "hooks": "8/9", "classes": "12/13"}
HOOKS_OK = {"Player": True, "PlayerStat": True, "Quest": True, "Client": True, "RootWindow": True,
            "RenderContext": False, "MovementTeleport": False, "DropsToggle": False, "MouselessCursor": False}


def test_all_green():
    tiles = EH.aggregate(profile=PROFILE, hooks=HOOKS_OK, hook_errors={}, rows=_rows(), worlds=14)
    assert [t["key"] for t in tiles] == list(EH.TILES)
    assert {t["key"]: t["level"] for t in tiles} == dict.fromkeys(EH.TILES, "OK")
    assert EH.overall(tiles) == "OK"
    assert "IT" in tiles[0]["detail"] and "abc123def456" in tiles[0]["detail"]
    assert tiles[3]["detail"].startswith("1 OK")                     # INFO rows are neutral


@pytest.mark.parametrize("kw,key,level", [
    (dict(profile=None), "build_profile", "WARN"),
    (dict(profile={**PROFILE, "fields": "17/19"}), "build_profile", "WARN"),
    (dict(profile={**PROFILE, "fields": "5/19"}), "build_profile", "FAIL"),
    (dict(profile={**PROFILE, "hooks": "6/9"}), "build_profile", "WARN"),
    (dict(hooks={**HOOKS_OK, "Quest": False}), "hooks", "WARN"),
    (dict(hooks=dict.fromkeys(HOOKS_OK, False)), "hooks", "FAIL"),
    (dict(hook_errors={"Client": "PatternFailed"}), "hooks", "FAIL"),
    (dict(hooks=None), "hooks", "WARN"),
    (dict(rows=_rows(**{"Camera / Freecam": "FAIL"})), "camera", "FAIL"),
    (dict(rows=_rows(**{"build match DuelManager global": "WARN"})), "duel", "WARN"),
    (dict(rows=[]), "camera", "WARN"),
    (dict(worlds=0), "worlds", "WARN"),
    (dict(worlds=None, worlds_error="MemoryReadError: x"), "worlds", "FAIL"),
])
def test_traffic_lights(kw, key, level):
    args = dict(profile=PROFILE, hooks=HOOKS_OK, hook_errors={}, rows=_rows(), worlds=14)
    args.update(kw)
    tiles = {t["key"]: t for t in EH.aggregate(**args)}
    assert tiles[key]["level"] == level
    assert EH.overall(list(tiles.values())) in ("WARN", "FAIL")


def test_full_report_has_dashboard_and_every_row():
    tiles = EH.aggregate(profile=PROFILE, hooks=HOOKS_OK, hook_errors={}, rows=_rows(), worlds=3)
    rows = [{**r, "address": 0, "rva": 0} for r in _rows()]
    text = EH.report_text(tiles, rows, "(P1 pid 42)")
    assert text.splitlines()[0] == "Erebus engine health (P1 pid 42)" and "overall: OK" in text
    assert all(f"] {k}" in text for k in EH.TILES)
    assert "build match DuelManager global" in text


def test_backend_engine_health_without_client():
    from src.backend_services import ShellServices
    from src.gui.commands import GUICommandType as T
    out = []
    s = ShellServices.__new__(ShellServices)
    s._get_target = lambda: None
    s._to_gui = lambda t, d: out.append((t, d))
    asyncio.run(s.engine_health())
    kind, d = out[0]
    assert kind is T.EngineHealth and d["code"] == "no_client" and len(d["tiles"]) == 5 and d["report"]


# ------------------------------------------------------------------ updater
@pytest.mark.parametrize("remote,local,newer", [("v1.1.1", "1.1.0", True), ("1.2.0", "1.1.0", True),
                                                ("v1.1.0", "1.1.0", False), ("v1.0.2", "1.1.0", False),
                                                ("v1.1.0-beta.2", "1.1.0", False), ("v2.0.0-rc.1", "1.1.0", True),
                                                ("garbage", "1.1.0", False)])
def test_semver_against_current(remote, local, newer):
    assert updater.is_newer(remote, local) is newer


class _Resp(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *a): return False


def test_default_source_is_official_repo_by_id_latest_public_release():
    seen = []

    def opener(req, timeout):
        seen.append(req.full_url)
        return _Resp(json.dumps({"tag_name": "v1.1.1", "name": "Erebus v1.1.1", "body": "## Fixes\n- one",
                                 "html_url": "https://github.com/o/erebus/releases/tag/v1.1.1", "assets": []}).encode())
    rel = updater.check_for_update("", "", "1.1.0", opener=opener)
    assert seen == [f"https://api.github.com/repositories/{updater.DEFAULT_REPO_ID}/releases/latest"]
    assert rel is not None and rel.version == "1.1.1"
    assert updater.check_for_update("", "", "1.1.1", opener=opener) is None
    updater.check_for_update("me/fork", "", "1.1.0", opener=opener)
    assert seen[-1] == "https://api.github.com/repos/me/fork/releases/latest"
    with pytest.raises(updater.UpdateError):
        updater.fetch_latest("not a repo", opener=opener)


def test_download_page_and_changelog_excerpt():
    rel = updater.ReleaseInfo("v1.1.1", "1.1.1", html_url="https://github.com/o/erebus/releases/tag/v1.1.1")
    assert updater.download_page(rel) == rel.html_url
    assert updater.download_page(None, "me/fork") == "https://github.com/me/fork/releases/latest"
    assert updater.download_page(updater.ReleaseInfo("v", "v", html_url="http://evil"), "") == ""
    ex = updater.changelog_excerpt("## Highlights\n\n- Radar\n<!-- hidden -->\n- Kill calculator\n", max_lines=3)
    assert ex.splitlines() == ["Highlights", "- Radar", "- Kill calculator"]
    assert updater.changelog_excerpt("x" * 50 + "\n" + "y" * 50, max_chars=60).endswith("…")


def _app():
    from PyQt6.QtWidgets import QApplication
    from src.ui import theme
    app = QApplication.instance() or QApplication([])
    _KEEP[:] = [app]
    app.setStyleSheet(theme.build_qss())
    return app


_KEEP = []


def test_update_banner_shows_opens_and_dismisses():
    from src.ui.controller import MockController
    from src.ui.widgets.update_banner import UpdateBanner
    _app()
    ctl = MockController()
    opened = []
    b = UpdateBanner(ctl, open_url=opened.append)
    assert b.isHidden()
    rel = updater.ReleaseInfo("v1.1.1", "1.1.1", notes="- Radar", html_url="https://github.com/o/erebus/releases/tag/v1.1.1")
    ctl.update_checked.emit(rel, "", False)
    assert not b.isHidden() and "1.1.1" in b.title.text() and b.notes.text() == "- Radar"
    b.open_btn.click()
    assert opened == [rel.html_url]
    b.dismiss()
    assert b.isHidden() and ctl.setting("update_dismissed") == "1.1.1"
    ctl.update_checked.emit(rel, "", False)                       # same version: stays hidden
    assert b.isHidden()
    ctl.update_checked.emit(rel, "", True)                        # manual check shows it again
    assert not b.isHidden()

    class Bare:                                                   # no notes / html_url: must not raise in the slot
        version = "1.2.0"
    ctl.update_checked.emit(Bare(), "", True)
    assert not b.isHidden() and not b.open_btn.isEnabled()
    ctl.update_checked.emit(None, "", False)
    assert b.isHidden()


def test_engine_health_panel_and_copy():
    from PyQt6.QtWidgets import QApplication
    from src.ui.controller import MockController
    from src.ui.widgets.engine_health import EngineHealthPanel
    _app()
    ctl = MockController()
    p = EngineHealthPanel(ctl)
    p.run()
    assert ctl.log[-1] == ("engine_health",) and p.copy_btn.isEnabled()          # no-client report is copyable too
    tiles = EH.aggregate(profile=PROFILE, hooks=HOOKS_OK, hook_errors={}, rows=_rows(), worlds=2)
    ctl.mock_health = {"ok": True, "tiles": tiles, "overall": "OK", "report": EH.report_text(tiles, None)}
    p.run()
    assert p.tiles["build_profile"].level.text() == "OK" and p.copy_btn.isEnabled()
    assert p.copy_report().startswith("Erebus engine health")
    assert QApplication.clipboard().text().startswith("Erebus engine health")


def test_camera_page_presets_and_auto_orbit():
    from src.ui.controller import MockController
    from src.ui.pages.camera import CameraPage
    _app()
    ctl = MockController()
    page = CameraPage(ctl, widget_tags={})
    page.preset_btns["topdown"].click()
    assert ctl.log[-1] == ("orbit_preset", "topdown")
    assert page.orbit_sliders["height"].value() == 2200 and not page.orbit_auto.isChecked()
    page.auto_orbit_btn.click()
    assert ctl.log[-1] == ("auto_orbit", True)
    page.on_orbit_status(False)
    assert not page.auto_orbit_btn.isChecked()
    page.orbit_sliders["speed"].setValue(30)
    assert ctl.log[-1] == ("orbit_cfg", {"speed": 30})


def test_dev_utils_hosts_engine_health():
    from src.ui.controller import MockController
    from src.ui.pages.dev_utils import DevUtilsPage
    _app()
    page = DevUtilsPage(MockController(), widget_tags={})
    assert set(page.engine_health.tiles) == set(EH.TILES)
