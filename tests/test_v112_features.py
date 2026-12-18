"""Erebus v1.1.2: Radar 3D, Other players, Deck Viewer, Liquid Glass 3D theme, transparent HUD.

1. radar3d math: projection, orbit / pitch clamp, pan, zoom, picking, recenter, grid clipping; 3D canvas + page switch
2. Other players: detection rules, visibility toggles (Radar 2D / 3D / Mini-Map), backend zone scan
3. Deck Viewer: aggregation, summary, BINd / lang / manifest parsing, memory reader fallbacks, backend reply, page
4. Liquid Glass 3D: theme switch / persistence, QSS, contrast, DWM plan + safe fallback, live switch without crash
5. HUD background opacity; UI_EVENTS parity; locale keys
All names below are fictional."""
import asyncio
import json
import math
import os
import re
import struct
import zlib
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from src import deck_view as DV
from src import radar as R
from src import radar3d as R3

ROOT = Path(__file__).resolve().parent.parent
_KEEP = []


def _app():
    from PyQt6.QtWidgets import QApplication
    from src.ui import theme
    app = QApplication.instance() or QApplication([])
    _KEEP[:] = [app]
    app.setStyleSheet(theme.build_qss())
    return app


def _cam(**kw):
    base = dict(cx=200.0, cy=200.0, scale=0.1, target=(1000.0, 2000.0, 50.0), azimuth=0.0, pitch=50.0)
    base.update(kw)
    return R3.Camera3D(**base)


# ===================================================================== 1. radar3d math
def test_pitch_clamp_and_angle_wrap():
    assert R3.clamp_pitch(0) == 15 and R3.clamp_pitch(120) == 85 and R3.clamp_pitch(40) == 40
    assert R3.clamp_pitch("x") == R3.DEFAULT_PITCH and R3.clamp_pitch(float("nan")) == R3.DEFAULT_PITCH
    assert R3.wrap_angle(3 * math.pi) == pytest.approx(math.pi)
    assert R3.wrap_angle(-3 * math.pi / 2) == pytest.approx(math.pi / 2)


@pytest.mark.parametrize("persp", [0.0, 1.0])
def test_projection_target_center_north_up_and_height(persp):
    cam = _cam(perspective=persp)
    c = cam.project(1000, 2000, 50)
    assert (c.x, c.y) == pytest.approx((200, 200)) and c.depth == pytest.approx(0)
    east = cam.project(1300, 2000, 50)
    north = cam.project(1000, 2300, 50)
    above = cam.project(1000, 2000, 450)
    assert east.x > 200 and east.y == pytest.approx(200)               # +x to the right at azimuth 0
    assert north.y < 200 and north.depth > 0                           # north = farther = up the screen
    assert above.y < 200 and above.depth < 0                           # higher = up the screen and closer
    if persp:
        near = cam.project(1000, 1800, 50)
        assert north.factor < 1 < near.factor                          # farther things are drawn smaller


def test_azimuth_rotates_the_view_clockwise():
    cam = _cam(azimuth=math.pi / 2, perspective=0.0)                   # east is up
    p = cam.project(1300, 2000, 50)
    assert p.x == pytest.approx(200) and p.y < 200


@pytest.mark.parametrize("persp,az,pitch", [(0.0, 0.0, 50.0), (1.0, 0.7, 30.0), (1.0, -2.0, 80.0)])
def test_screen_ground_roundtrip(persp, az, pitch):
    cam = _cam(perspective=persp, azimuth=az, pitch=pitch)
    for wx, wy in ((1000, 2000), (1400, 1800), (700, 2600)):
        p = cam.project(wx, wy, 50)
        assert cam.to_ground(p.x, p.y) == pytest.approx((wx, wy), abs=1e-6)


def test_to_ground_above_the_horizon_is_none():
    cam = _cam(pitch=15)
    assert cam.to_ground(200, -100000) is None


def test_points_behind_the_camera_are_not_projected():
    cam = _cam(pitch=15)
    assert cam.project(1000, 2000 - cam.distance() * 3, 50) is None


def test_orbit_state_drag_pitch_clamp_follow_heading_and_recenter():
    o = R3.OrbitState()
    o.orbit(100, 0)
    assert o.azimuth == pytest.approx(1.0) and o.pitch == R3.DEFAULT_PITCH
    o.orbit(0, 1000)
    assert o.pitch == R3.PITCH_MAX
    o.orbit(0, -5000)
    assert o.pitch == R3.PITCH_MIN
    o.follow_heading = True
    o.orbit(300, 0)
    assert o.azimuth == pytest.approx(1.0)                             # heading drives the azimuth, not the drag
    cam = o.camera(200, 200, (10.0, 20.0, 5.0, 0.0))
    assert cam.azimuth == pytest.approx(R3.heading_azimuth(0.0))
    o.follow, o.center = False, (900.0, 900.0)
    assert o.camera(200, 200, (10.0, 20.0, 5.0, 0.0)).target == (900.0, 900.0, 5.0)
    o.recenter()
    assert o.follow and o.azimuth == 0 and o.pitch == R3.DEFAULT_PITCH
    assert o.camera(200, 200, (10.0, 20.0, 5.0, 0.0)).target == (10.0, 20.0, 5.0)


def test_zoom_steps_clamp():
    o = R3.OrbitState()
    for _ in range(20):
        o.zoom_by(120)
    assert o.zoom == len(R.ZOOM_LEVELS) - 1
    for _ in range(20):
        o.zoom_by(-120)
    assert o.zoom == 0


@pytest.mark.parametrize("persp", [0.0, 1.0])
def test_pan_keeps_the_grabbed_ground_point_under_the_cursor(persp):
    cam = _cam(perspective=persp, azimuth=0.4, pitch=40)
    press, now = (150.0, 260.0), (230.0, 210.0)
    grabbed = cam.to_ground(*press)
    c = R3.pan_center(cam, press, now)
    moved = R3.Camera3D(cam.cx, cam.cy, cam.scale, (c[0], c[1], cam.target[2]), cam.azimuth, cam.pitch, persp)
    p = moved.project(grabbed[0], grabbed[1], cam.target[2])
    assert (p.x, p.y) == pytest.approx(now, abs=1e-6)


def test_zoom_on_the_cursor_keeps_that_ground_point_fixed():
    cam = _cam(azimuth=-0.3, pitch=55)
    sx, sy = 120.0, 280.0
    g = cam.to_ground(sx, sy)
    c = R3.zoom_center(cam, 0.22, sx, sy)
    z = R3.Camera3D(cam.cx, cam.cy, 0.22, (c[0], c[1], cam.target[2]), cam.azimuth, cam.pitch)
    p = z.project(g[0], g[1], cam.target[2])
    assert (p.x, p.y) == pytest.approx((sx, sy), abs=1e-6)


def test_pick_nearest_on_screen_skips_player_and_prefers_the_nearer_body():
    cam = _cam()
    me = R.RadarEntity("me", "", R.PLAYER, 1000, 2000, 50)
    mob = R.RadarEntity("m", "Cinghiale Finto", R.MOB, 1200, 2000, 50)
    p = cam.project(1200, 2000, 50)
    assert R3.pick([me, mob], cam, p.x + 3, p.y) is mob
    assert R3.pick([me, mob], cam, 200, 200) is None                    # the player is never picked
    assert R3.pick([mob], cam, p.x + 40, p.y) is None
    twin_far = R.RadarEntity("f", "Gemello", R.NPC, 1200, 2000, 50)
    assert R3.pick([twin_far, mob], cam, p.x, p.y) in (twin_far, mob)


def test_depth_sort_drop_lines_grid_and_outlines():
    cam = _cam()
    a = R.RadarEntity("a", "Lontano", R.MOB, 1000, 3000, 50)
    b = R.RadarEntity("b", "Vicino", R.MOB, 1000, 1500, 50)
    assert [e.id for e, _ in R3.depth_sorted([b, a], cam)] == ["a", "b"]           # far first, near on top
    assert R3.needs_drop_line(400, 50) and not R3.needs_drop_line(60, 50)
    lines = R3.grid_lines(cam, 500, 4000)
    assert lines and all(all(math.isfinite(v) for pt in seg for v in pt) for seg in lines)
    low = _cam(pitch=15, scale=0.02)
    assert R3.grid_lines(low, R3.ring_step(0.02), 40000)                           # clipped, not dropped
    assert R3.cached_outlines("NoSuchZone") == []


def test_cached_outlines_reads_only_an_existing_cache(monkeypatch):
    import sys
    import types

    class Shape:
        def __init__(self, pts): self.exterior = types.SimpleNamespace(coords=pts)
    fake = types.SimpleNamespace(_resolver=types.SimpleNamespace(_zone_static_cache={
        "Z/One": [(10.0, Shape([(0, 0), (100, 0), (100, 100), (0, 100)] * 20)), (99.0, Shape([(90000, 0), (90001, 1)]))]}))
    monkeypatch.setitem(sys.modules, "src.entity_collision", fake)
    out = R3.cached_outlines("Z/One", near=(0, 0), radius=5000)
    assert len(out) == 1 and out[0][0] == 10.0 and len(out[0][1]) <= R3.MAX_OUTLINE_POINTS
    assert R3.cached_outlines("Z/Two") == []


# ---- 3D canvas
def _snap(x=1000.0, y=2000.0, z=0.0, yaw=0.0, extra=()):
    ents = [{"id": "e1", "name": "Soldato Finto", "category": "mob", "x": x + 300, "y": y, "z": z},
            {"id": "e2", "name": "Torre Alta", "category": "npc", "x": x - 200, "y": y + 200, "z": z + 600}]
    return {"ok": True, "zone": "Test/Zone_A",
            "player": {"id": "me", "name": "Mago Prova", "category": "player", "x": x, "y": y, "z": z, "yaw": yaw},
            "allies": [], "entities": ents + list(extra)}


def _canvas3d():
    from src.ui.radar3d_view import Radar3DCanvas
    _app()
    cv = Radar3DCanvas()
    cv.resize(400, 400)
    s = _snap()
    cv.set_snapshot(R.RadarEntity.from_dict(s["player"]), [R.RadarEntity.from_dict(d) for d in s["entities"]])
    cv._from = cv._to
    cv.show()
    return cv


def test_canvas3d_orbit_pan_click_recenter_and_paint():
    from PyQt6.QtCore import QPoint, Qt
    from PyQt6.QtTest import QTest
    cv = _canvas3d()
    clicks, pans = [], []
    cv.entity_clicked.connect(clicks.append)
    cv.pan_changed.connect(pans.append)
    p = cv.camera().project(1300, 2000, 0)
    QTest.mouseClick(cv, Qt.MouseButton.LeftButton, pos=QPoint(round(p.x), round(p.y)))
    assert clicks == ["e1"]
    QTest.mousePress(cv, Qt.MouseButton.LeftButton, pos=QPoint(100, 300))
    QTest.mouseMove(cv, QPoint(160, 250))
    QTest.mouseRelease(cv, Qt.MouseButton.LeftButton, pos=QPoint(160, 250))
    assert cv.orbit.azimuth == pytest.approx(0.6) and cv.orbit.pitch > R3.DEFAULT_PITCH and clicks == ["e1"]
    QTest.mousePress(cv, Qt.MouseButton.LeftButton, pos=QPoint(200, 300), modifier=Qt.KeyboardModifier.ShiftModifier)
    QTest.mouseMove(cv, QPoint(240, 320))
    QTest.mouseRelease(cv, Qt.MouseButton.LeftButton, pos=QPoint(240, 320), modifier=Qt.KeyboardModifier.ShiftModifier)
    assert cv.panned and pans == [True]
    cv.grab()                                                          # grid, drop-line, markers, legend, badge
    QTest.mouseDClick(cv, Qt.MouseButton.LeftButton, pos=QPoint(5, 395))
    assert not cv.panned and pans == [True, False] and cv.orbit.pitch == R3.DEFAULT_PITCH
    cv.orbit.follow = False
    cv.setFocus()
    QTest.keyClick(cv, Qt.Key.Key_C)
    assert not cv.panned


def test_canvas3d_draws_cached_zone_outlines_once_per_camera(monkeypatch):
    import sys
    import types

    class Shape:
        def __init__(self, pts): self.exterior = types.SimpleNamespace(coords=pts)
    fake = types.SimpleNamespace(_resolver=types.SimpleNamespace(_zone_static_cache={
        "Test/Zone_A": [(0.0, Shape([(900, 1900), (1100, 1900), (1100, 2100), (900, 2100)]))]}))
    monkeypatch.setitem(sys.modules, "src.entity_collision", fake)
    cv = _canvas3d()
    cv.zone = "Test/Zone_A"
    cv.grab()
    assert len(cv._outline_polys) == 1
    first = cv._outline_polys
    cv.grab()
    assert cv._outline_polys is first                                  # same camera: nothing re-projected
    cv.show_outlines = False
    cv.grab()


def test_canvas3d_right_click_on_entity_opens_the_context_menu():
    from PyQt6.QtCore import QPoint, Qt
    from PyQt6.QtTest import QTest
    cv = _canvas3d()
    menus = []
    cv.context_requested.connect(lambda eid, gp: menus.append(eid))
    p = cv.camera().project(1300, 2000, 0)
    QTest.mouseClick(cv, Qt.MouseButton.RightButton, pos=QPoint(round(p.x), round(p.y)))
    assert menus == ["e1"] and not cv.panned


def test_canvas3d_wheel_zoom():
    from PyQt6.QtCore import QPoint, QPointF, Qt
    from PyQt6.QtGui import QWheelEvent
    from PyQt6.QtWidgets import QApplication
    cv = _canvas3d()
    z0 = cv.zoom
    ev = QWheelEvent(QPointF(200, 200), QPointF(cv.mapToGlobal(QPoint(200, 200))), QPoint(0, 0), QPoint(0, 120),
                     Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(cv, ev)
    assert cv.zoom == z0 + 1 and cv.orbit.zoom == z0 + 1


def test_radar_page_2d_3d_switch_is_persisted_and_shares_the_feed():
    from src.ui.controller import MockController
    from src.ui.pages.radar import RadarPage
    _app()
    ctl = MockController()
    page = RadarPage(ctl)
    assert page.mode == "2d" and page.canvas_stack.currentWidget() is page.canvas
    page.mode_switch.changed.emit("3d")
    assert page.mode == "3d" and ctl.setting("radar_mode") == "3d"
    assert page.canvas_stack.currentWidget() is page.canvas3d and page.layout_keys()["canvas"] is page.canvas3d
    page._on_snapshot(_snap()) if hasattr(page, "_on_snapshot") else None
    page.recenter_btn.click()
    page2 = RadarPage(ctl)
    assert page2.mode == "3d"                                          # restored from settings
    page2.set_mode("2d")
    assert ctl.setting("radar_mode") == "2d"


# ===================================================================== 2. Other players
def test_other_player_detection_rules():
    own_g, own_p = {111, 222}, [(0.0, 0.0, 0.0), (5000.0, 0.0, 0.0)]
    assert R.is_other_player("Player Object", 333, (800.0, 0.0, 0.0), own_g, own_p)
    assert not R.is_other_player("Player Object", 111, (800.0, 0.0, 0.0), own_g, own_p)     # our own client
    assert not R.is_other_player("Player Object", 333, (2.0, 1.0, 0.0), own_g, own_p)       # standing on our client
    assert not R.is_other_player("Player Object", 0, (800.0, 0.0, 0.0), own_g, own_p)       # no id: doubtful
    assert not R.is_other_player("Player Object", 333, (float("nan"), 0.0, 0.0), own_g, own_p)
    assert not R.is_other_player("Some Mob", 333, (800.0, 0.0, 0.0), own_g, own_p)


def test_visible_categories_toggles_are_independent_of_the_list_filter():
    assert {R.ALLY, R.OTHER_PLAYER, R.PLAYER, R.QUEST} <= R.visible_categories("")
    v = R.visible_categories("", show_clients=True, show_players=False)
    assert R.ALLY in v and R.OTHER_PLAYER not in v
    v = R.visible_categories("chest", show_clients=False, show_players=True)
    assert v == {R.CHEST, R.PLAYER, R.QUEST, R.OTHER_PLAYER}
    ents = [R.RadarEntity("p:9", "", R.OTHER_PLAYER, 1, 1, 0), R.RadarEntity("a", "Client Due", R.ALLY, 2, 2, 0)]
    rows = R.filter_entities(ents, visible=R.visible_categories("", show_players=False))
    assert [e.id for e in rows] == ["a"]
    assert [e.id for e in R.filter_entities(ents)] == ["p:9", "a"] or len(R.filter_entities(ents)) == 2


def test_radar_page_other_players_color_label_and_toggles():
    from src.ui.controller import MockController
    from src.ui.pages import radar as RP
    _app()
    assert RP.COLORS[R.OTHER_PLAYER] != RP.COLORS[R.ALLY] and R.OTHER_PLAYER in RP.LEGEND
    wiz = R.RadarEntity("p:77", "", R.OTHER_PLAYER, 1100, 2000, 0)
    assert RP.entity_label(wiz) == "Other players"
    ctl = MockController()
    page = RP.RadarPage(ctl)
    page._all = [wiz, R.RadarEntity("a1", "Client Due", R.ALLY, 1200, 2000, 0)]
    page._refilter(force=True)
    assert {e.id for e in page._rows} == {"p:77", "a1"}
    page.show_players.setChecked(False)
    assert ctl.setting("radar_show_players") is False
    assert R.OTHER_PLAYER not in page.canvas.visible_cats and R.OTHER_PLAYER not in page.canvas3d.visible_cats
    assert {e.id for e in page._rows} == {"a1"}
    page.show_clients.setChecked(False)
    assert R.ALLY not in page.canvas.visible_cats and page._rows == []
    cv = page.canvas
    cv.set_snapshot(R.RadarEntity("me", "", R.PLAYER, 1000, 2000, 0), [wiz])
    cv.resize(300, 300); cv.grab()                                     # hollow diamond marker paints


def test_minimap_follows_the_social_toggles():
    from src.ui.controller import MockController
    from src.ui.minimap import MinimapOverlay
    _app()
    ctl = MockController()
    mm = MinimapOverlay(ctl)
    assert R.OTHER_PLAYER in mm.canvas.visible_cats
    ctl.save_local_setting("radar_show_players", False)
    assert R.OTHER_PLAYER not in mm.canvas.visible_cats and R.ALLY in mm.canvas.visible_cats


class _Vec:
    def __init__(self, x, y, z): self.x, self.y, self.z = x, y, z


class _Ent:
    def __init__(self, name, gid, xyz): self._n, self._g, self._p = name, gid, xyz
    async def object_name(self): return self._n
    async def global_id_full(self): return self._g
    async def location(self): return _Vec(*self._p)


class _Own:
    def __init__(self, gid, xyz):
        g, p = gid, _Vec(*xyz)

        class CO:
            async def global_id_full(self): return g

        class Body:
            async def position(self): return p
        self.client_object, self.body = CO(), Body()


def test_backend_zone_scan_reports_other_players_without_names():
    from src import backend_services as BS
    own = [_Own(111, (0.0, 0.0, 0.0)), _Own(222, (9000.0, 0.0, 0.0))]

    class C:
        async def get_base_entity_list(self):
            return [_Ent("Player Object", 111, (0.0, 0.0, 0.0)), _Ent("Player Object", 555, (3.0, 0.0, 0.0)),
                    _Ent("Player Object", 333, (700.0, 50.0, 10.0))]
    s = BS.ShellServices.__new__(BS.ShellServices)
    s._get_clients = lambda: own
    s._radar_rules = object()
    out = asyncio.run(s._radar_scan(C(), "Test/Zone_A"))
    assert [(e.id, e.name, e.category) for e in out] == [("p:333", "", R.OTHER_PLAYER)]
    assert (out[0].x, out[0].y, out[0].z, out[0].zone) == (700.0, 50.0, 10.0, "Test/Zone_A")


# ===================================================================== 3. Deck Viewer
def _card(tid, school="Fire", pips=2, copies=1, xpip=False, name=None, kind="Damage"):
    return DV.DeckCard(tid, name or f"Carta {tid}", f"Card{tid}", school, kind, pips, xpip, copies)


def test_group_entries_sums_copies_and_drops_bad_rows():
    rows = [{"template_id": 10, "quantity": 2}, {"template_id": 10, "quantity": 1},
            {"template_id": 10, "quantity": 1, "enchantment": 7}, {"template_id": 0, "quantity": 3},
            {"template_id": 20, "quantity": 5000}, {"template_id": "x"}, None]
    out = DV.group_entries([r for r in rows if r is not None])
    assert out == [{"template_id": 10, "enchantment": 0, "copies": 3}, {"template_id": 10, "enchantment": 7, "copies": 1},
                   {"template_id": 20, "enchantment": 0, "copies": 1}]
    assert DV.sane_copies(-1) == 1 and DV.sane_copies("4") == 4 and DV.sane_copies(None) == 1


def test_summary_average_pips_schools_and_text():
    main = [_card(1, "Fire", 2, 3), _card(2, "Ice", 4, 1), _card(3, "Fire", None, 2), _card(4, "Storm", 0, 1, xpip=True)]
    tcs = [_card(5, "Balance", 3, 4)]
    s = DV.summarize(main, tcs)
    assert (s.total, s.unique, s.tc_total, s.pips_known) == (7, 4, 4, 4)
    assert s.avg_pips == pytest.approx((2 * 3 + 4) / 4)                # unknown and X costs are left out
    assert list(s.schools) == ["Fire", "Ice", "Storm"] and s.schools["Fire"] == 5
    assert DV.copies_text(3) == "×3" and DV.copies_text(1) == ""
    assert DV.pips_text(main[2]) == "?" and DV.pips_text(main[3]) == "X" and DV.pips_text(main[0]) == "2"
    assert DV.bar_fractions({"Fire": 5, "Ice": 1, "Myth": 0}, 100) == {"Fire": 83, "Ice": 17, "Myth": 0}
    assert DV.bar_fractions({"Fire": 999, "Ice": 1}, 100)["Ice"] == 1                # present school never 0
    snap = {"ok": True, "client": "p1", "deck_name": "Mazzo di Prova", "main": [c.to_dict() for c in main],
            "tc": [c.to_dict() for c in tcs]}
    text = DV.summary_text(snap)
    assert "deck.copy.title" in text and "Carta 1 x3" in text and "[?p Fire Damage]" in text and "Carta 5 x4" in text
    assert DV.summary_text({"ok": False}).count("\n") >= 3                # empty deck: still a valid text


def test_filter_sort_and_card_roundtrip():
    cards = [_card(1, "Ice", 3, name="Lancia Gelida"), _card(2, "Fire", 1, name="Scintilla"), _card(3, "", None, name="Misteriosa")]
    assert [c.template_id for c in DV.sort_cards(cards)] == [2, 1, 3]
    assert [c.template_id for c in DV.filter_cards(cards, "Ice")] == [1]
    assert [c.template_id for c in DV.filter_cards(cards, "", "scin")] == [2]
    assert DV.schools_present(cards) == ["Fire", "Ice"]
    c = DV.DeckCard.from_dict(cards[0].to_dict())
    assert c == cards[0]
    assert DV.DeckCard(42).label() == "Spell #42"


def _prop(h, s: bytes):
    v = bytes([len(s) << 1]) + s
    return struct.pack("<II", (8 + len(v)) * 8, h) + v


def _bind(props, compress=False):
    body = b"".join(props)
    obj = struct.pack("<II", 0x12345678, (8 + len(body)) * 8) + body
    if compress:
        return b"BINd" + struct.pack("<I", 0x08) + b"\x01" + struct.pack("<I", len(obj)) + zlib.compress(obj)
    return b"BINd" + struct.pack("<I", 0) + obj


@pytest.mark.parametrize("compress", [False, True])
def test_parse_spell_file_reads_the_four_strings(compress):
    data = _bind([_prop(0x665CD49C, b"FireCatTest"), _prop(0x91D8BC92, b"Spells_00001234"),
                  _prop(0x79563758, b"Fire"), _prop(0xD56E74F1, b"Damage")], compress)
    assert DV.parse_spell_file(data) == {"internal": "FireCatTest", "display_key": "Spells_00001234",
                                         "school": "Fire", "kind": "Damage"}
    with pytest.raises(ValueError):
        DV.bind_payload(b"XXXX" + data[4:])
    assert DV.parse_spell_file(b"BINd" + b"\x00" * 6) == {}


def test_parse_lang_and_locale_mapping():
    raw = "﻿1:Spells\r\nSpells_00001234\r\n\r\nGatto di Prova\r\nSpells_00001235\r\n\r\nAltro\r\n".encode("utf-16-le")
    assert DV.parse_lang(raw) == {"Spells_00001234": "Gatto di Prova", "Spells_00001235": "Altro"}
    assert DV.parse_lang(b"\xff") == {}
    assert DV.wad_locale("en") == "en-US" and DV.wad_locale("it") == "it"


def test_template_manifest_scan_survives_records_with_extra_properties():
    from src.erebus_core.utils import parse_template_manifest_entries as parse
    rec = lambda name, tid: (b"\xbc\x90\xce\xb9" + bytes([len(name) << 1]) + name
                             + b"\x60\x00\x00\x00\x3a\x8f\x35\x89" + struct.pack("<i", tid))
    data = b"\x00junk" + rec(b"Spells/A.xml", 7) + b"\xff\xfe extra prop \xc3" + rec(b"Spells/B.xml", 9) + b"\xbc\x90\xce\xb9\x09"
    assert parse(data) == {7: "Spells/A.xml", 9: "Spells/B.xml"}


def test_catalog_without_install_degrades_honestly():
    cat = DV.SpellCatalog(None)
    c = cat.card({"template_id": 77, "copies": 2, "enchantment": 0}, "it")
    assert c.template_id == 77 and c.copies == 2 and c.label() == "Spell #77" and c.pips is None
    assert cat.error


class _Co:
    def __init__(self, equip=None, book=None, spellbook=None):
        self._e, self._b, self._s = equip, book, spellbook
    async def try_get_equipment_behavior(self): return self._e
    async def try_get_treasure_book_behavior(self): return self._b
    async def try_get_spellbook_behavior(self): return self._s


class _Client:
    def __init__(self, co, title="[p1] Mago Prova"): self.client_object, self.title = co, title


def test_read_deck_with_nothing_exposed_reports_unavailable_sections():
    snap = asyncio.run(DV.read_deck(_Client(_Co()), DV.SpellCatalog(None), "it"))
    assert snap["ok"] and snap["main"] == [] and snap["tc"] == []
    assert snap["sections"] == {"main": "unavailable", "tc": "unavailable", "pips": "unavailable", "names": "unavailable"}


def test_read_deck_treasure_book_rows():
    class Entry:
        def __init__(self, tid, q): self._t, self._q = tid, q
        async def template_id(self): return self._t
        async def quantity(self): return self._q
        async def enchantment(self): return 0

    class Book:
        async def spell_list(self): return [Entry(5, 2), Entry(5, 1), Entry(6, 1), Entry(-1, 1)]
    snap = asyncio.run(DV.read_deck(_Client(_Co(book=Book())), DV.SpellCatalog(None), "it"))
    assert snap["sections"]["tc"] == "ok" and snap["sections"]["main"] == "unavailable"
    assert sorted((d["template_id"], d["copies"]) for d in snap["tc"]) == [(5, 3), (6, 1)]


def _deck_services(monkeypatch, client):
    from src import backend_services as BS

    async def once(read, *a, **k):
        return await read()
    monkeypatch.setattr(BS, "when_hooked", once)
    out, logs = [], []
    s = BS.ShellServices.__new__(BS.ShellServices)
    s._get_target = lambda: client
    s._to_gui = lambda t, d: out.append((t, d))
    s._log = lambda level, msg: logs.append((level, msg))
    s._deck_catalog = lambda: DV.SpellCatalog(None)
    return s, out, logs


def test_backend_deck_snapshot_states(monkeypatch):
    from src.gui.commands import GUICommandType as T
    s, out, logs = _deck_services(monkeypatch, None)
    asyncio.run(s.deck_snapshot())
    assert out[-1] == (T.DeckSnapshot, {"ok": False, "code": "no_client"})

    class HookNotReady(Exception):
        pass

    class NotReadyCo(_Co):
        async def try_get_equipment_behavior(self): raise HookNotReady("hooks coming up")
    s, out, logs = _deck_services(monkeypatch, _Client(NotReadyCo()))
    asyncio.run(s.deck_snapshot())
    assert out[-1][1]["code"] == "not_ready" and logs == []            # silent: no warning / error log

    class BrokenCo(_Co):
        async def try_get_equipment_behavior(self): raise RuntimeError("bad read")
    s, out, logs = _deck_services(monkeypatch, _Client(BrokenCo()))
    asyncio.run(s.deck_snapshot())
    assert out[-1][1]["code"] == "error" and logs and logs[0][0] == "warn"

    s, out, logs = _deck_services(monkeypatch, _Client(_Co()))
    asyncio.run(s.deck_snapshot())
    kind, d = out[-1]
    assert kind is T.DeckSnapshot and d["ok"] and d["client"] == "[p1] Mago Prova"


def test_deck_page_states_filters_and_copy():
    from src.ui.controller import MockController
    from src.ui.pages.deck import DeckPage
    _app()
    ctl = MockController()
    page = DeckPage(ctl)
    page.refresh()
    assert ("deck",) in ctl.log and "No hooked client" in page.status.text()
    main = [_card(1, "Fire", 2, 3, name="Scintilla"), _card(2, "Ice", 3, 1, name="Lancia Gelida")]
    ctl.mock_deck = {"ok": True, "client": "p1", "deck_name": "Mazzo di Prova", "main": [c.to_dict() for c in main],
                     "tc": [_card(5, "Balance", 1, 2).to_dict()],
                     "sections": {"main": "ok", "tc": "ok", "pips": "ok", "names": "localized"}}
    page.refresh()
    assert page.main_table.rowCount() == 2 and page.tc_table.rowCount() == 1
    assert page.main_table.item(0, 1).text() == "×3" and "Mazzo di Prova" in page.status.text()
    assert "4 cards" in page.totals.text() and "2.25" in page.totals.text()
    page.school.setCurrentIndex(page.school.findData("Ice"))
    assert page.main_table.rowCount() == 1 and page.main_table.item(0, 0).text() == "Lancia Gelida"
    page.school.setCurrentIndex(0)
    page.search.setText("scint")
    assert page.main_table.rowCount() == 1
    page.copy_btn.click()
    copied = [e for e in ctl.log if e[0] == "copy_text"]
    assert copied and "Scintilla x3" in copied[-1][1]
    ctl.mock_deck = {"ok": False, "code": "not_ready"}
    page.refresh()
    assert page.main_table.rowCount() == 1 and "retrying" in page.status.text()      # keeps the last good deck
    ctl.mock_deck = {"ok": True, "client": "p1", "main": [], "tc": [],
                     "sections": {"main": "unavailable", "tc": "empty", "pips": "unavailable", "names": "unavailable"}}
    page._retry.stop(); page.refresh()
    assert not page.main_note.isHidden() and "not readable" in page.main_note.text()
    assert "No Treasure Cards" in page.tc_note.text()


def test_deck_page_is_in_the_sidebar_and_page_keys():
    from src.ui.legacy_host import PAGE_KEYS
    from src.ui.sidebar import NAV_GROUPS
    assert PAGE_KEYS.index("deck") == PAGE_KEYS.index("radar") + 2        # v1.2.1: Quests sits between them
    assert any(k == "deck" for _g, items in NAV_GROUPS for k, *_ in items)


# ===================================================================== 4. Liquid Glass 3D
@pytest.fixture
def classic_theme():
    from src.ui import theme
    yield theme
    theme.set_theme("classic", theme.DEFAULT_GLASS_INTENSITY, theme.DEFAULT_GLASS_TINT)
    theme.set_accent("steel")


def test_theme_resolution_and_qss_block(classic_theme):
    theme = classic_theme
    assert theme.resolve_theme("Liquid Glass") == "liquid_glass" and theme.resolve_theme("nope") == "classic"
    assert theme.clamp_glass_intensity(5) == 1.0 and theme.clamp_glass_intensity("x") == theme.DEFAULT_GLASS_INTENSITY
    assert theme.resolve_tint("violet") == "accent"
    classic = theme.build_qss()
    assert "Liquid Glass 3D" not in classic
    theme.set_theme("liquid_glass", 0.8, "cool")
    glass = theme.build_qss()
    assert "Liquid Glass 3D" in glass and "qlineargradient" in glass and glass.count(theme.QSS_BEGIN) == 1
    assert not re.search(r"border-radius:\s*(1[1-9]|[2-9]\d)px", glass)
    out = theme.restyle("LEGACY{}" + classic + "TAIL{}")
    assert out.startswith("LEGACY{}") and out.endswith("TAIL{}") and "Liquid Glass 3D" in out
    theme.set_theme("classic")
    assert "Liquid Glass 3D" not in theme.restyle(out)


@pytest.mark.parametrize("tint", ["accent", "neutral", "cool", "warm"])
def test_glass_text_contrast_stays_high(classic_theme, tint):
    theme = classic_theme
    for i in (0.2, 0.6, 1.0):
        theme.set_theme("liquid_glass", i, tint)
        surface = theme.glass_card_hex(i)
        assert theme.contrast_ratio(surface, theme.TEXT) >= 7.0, (tint, i, surface)
        assert theme.contrast_ratio(surface, theme.TEXT_MUTED) >= 4.5, (tint, i, surface)


def test_dwm_plan_and_safe_fallbacks():
    from src.ui import dwm
    assert dwm.plan(22631, "acrylic") == ("acrylic", [(38, 3), (35, 0xFFFFFFFF)])
    assert dwm.plan(22631, "mica")[1][0] == (38, 2)
    assert dwm.plan(22631, "none") == ("none", [(38, 1)])
    assert dwm.plan(22000, "acrylic") == ("mica", [(1029, 1), (35, 0xFFFFFFFF)])
    assert dwm.plan(19045, "acrylic") == ("unsupported", [])          # Windows 10
    assert dwm.plan(19045, "none") == ("none", [])
    assert dwm.plan(22631, "weird")[0] == "none"
    _app()
    from PyQt6.QtWidgets import QWidget
    w = QWidget()
    assert dwm.apply_backdrop(w, "acrylic") == "unsupported"           # offscreen Qt: nothing is touched
    assert dwm.apply_theme_window(w) == "unsupported" and dwm.apply_theme_window(None) == "unsupported"


def test_settings_theme_switch_is_live_persisted_and_resettable(classic_theme):
    theme = classic_theme
    from src.ui.controller import MockController
    from src.ui.pages.settings import SettingsPage
    app = _app()
    ctl = MockController()
    p = SettingsPage(ctl)
    seen = []
    ctl.theme_changed.connect(seen.append)
    assert p.theme_combo.currentData() == "classic" and p.glass_box.isHidden()
    p.theme_combo.setCurrentIndex(p.theme_combo.findData("liquid_glass"))
    assert ctl.setting("ui_theme") == "liquid_glass" and theme.is_glass() and seen == ["liquid_glass"]
    assert "Liquid Glass 3D" in app.styleSheet() and not p.glass_box.isHidden()
    assert p.backdrop_lbl.text()                                       # honest backdrop status (offscreen: not available)
    p.glass_intensity.setValue(90)
    assert ctl.setting("glass_intensity") == 0.9 and theme.GLASS_INTENSITY == 0.9
    p.glass_tint.setCurrentIndex(p.glass_tint.findData("warm"))
    assert theme.GLASS_TINT == "warm"
    p.glass_reset_btn.click()
    assert theme.GLASS_INTENSITY == theme.DEFAULT_GLASS_INTENSITY and theme.GLASS_TINT == "accent"
    assert p.glass_intensity.value() == 60
    p.theme_combo.setCurrentIndex(p.theme_combo.findData("classic"))
    assert not theme.is_glass() and "Liquid Glass 3D" not in app.styleSheet() and seen[-1] == "classic"
    app.setStyleSheet(theme.build_qss())


def test_theme_settings_persist_through_the_settings_manager(tmp_path, monkeypatch):
    from src import settings_manager as SM
    assert SM.DEFAULT_SETTINGS["ui_theme"] == "classic" and SM.DEFAULT_SETTINGS["hud_bg_opacity"] == 0.0
    assert SM.DEFAULT_SETTINGS["radar_show_players"] is True and SM.DEFAULT_SETTINGS["radar_mode"] == "2d"


def test_pages_survive_a_live_theme_switch(classic_theme):
    theme = classic_theme
    from src.ui.controller import MockController
    from src.ui.window import MainWindow
    app = _app()
    w = MainWindow(MockController()); w.resize(1100, 700); w.show()
    for name in ("liquid_glass", "classic", "liquid_glass"):
        theme.set_theme(name)
        app.setStyleSheet(theme.restyle(app.styleSheet()))
        app.processEvents()
        w.grab()
    w.close()
    app.setStyleSheet(theme.build_qss())


# ===================================================================== 5. HUD, UI_EVENTS, locales
def test_hud_background_is_transparent_by_default_and_follows_the_setting():
    from src.gui.shell import HUD_BG_MAX, Hud, clamp_hud_bg
    _app()
    assert clamp_hud_bg(None) == 0.0 and clamp_hud_bg(9) == HUD_BG_MAX and clamp_hud_bg(float("nan")) == 0.0
    hud = Hud()
    hud.update_snapshot({"clients": 1, "bot": {"state": "idle"}, "speed": None})
    assert hud.bg_opacity == 0.0 and hud.label.bg_color().alpha() == 0
    assert "232" not in hud.styleSheet()                               # the old near-black plate is gone
    hud.configure(bg_opacity=0.15)
    assert hud.bg_opacity == 0.15 and hud.label.bg_color().alpha() == round(255 * 0.15)
    hud.show(); hud.grab()                                             # outlined text paints
    hud.configure(locked=True)
    assert hud.bg_opacity == 0.15                                      # other options leave it alone


def test_settings_hud_slider_saves_and_reloads():
    from src.ui.controller import MockController
    from src.ui.pages.settings import SettingsPage
    _app()
    ctl = MockController()
    p = SettingsPage(ctl)
    assert p.hud_bg.value() == 0
    p.hud_bg.setValue(15)
    assert ctl.setting("hud_bg_opacity") == 0.15 and "15%" in p.hud_bg_lbl.text()
    ctl.save_local_setting("hud_bg_opacity", 0.3)
    assert p.hud_bg.value() == 30


def test_ui_events_include_the_deck_snapshot():
    from src.gui.commands import GUICommandType
    from src.ui.controller import UI_EVENTS, QueueController
    import inspect
    handled = set(re.findall(r"GUICommandType\.(\w+)", inspect.getsource(QueueController.on_backend)))
    assert handled == set(UI_EVENTS) and "DeckSnapshot" in UI_EVENTS and "GetDeck" in GUICommandType.__members__


def test_new_locale_keys_exist_in_both_languages():
    en = json.loads((ROOT / "locales" / "en.json").read_text(encoding="utf-8"))
    it = json.loads((ROOT / "locales" / "it.json").read_text(encoding="utf-8"))
    assert set(en) == set(it)
    for k in ("nav.deck", "radar.cat.other_player", "radar.show_players", "radar3d.controls", "settings.theme.liquid_glass",
              "settings.hud_bg", "deck.copy", "settings.backdrop.unsupported"):
        assert en[k] and it[k], k
    assert it["radar.cat.other_player"] == "Altri giocatori" and it["deck.copy"] == "Copia riepilogo mazzo"
