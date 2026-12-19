"""Erebus v1.1.1: navigable Radar 2D (free pan + recenter), Mini-Map 2D overlay, HUD bar moved to the top-left with
world / zone side-quest counters.

1. pan math: screen <-> world with a pan offset, drag, zoom on the cursor while panned, recenter; canvas + page wiring
2. Mini-Map: default OFF, persisted settings, click-through lock, shared radar feed, hotkey Alt+M without conflicts
3. HUD: left-aligned placement clear of the caption buttons, drag offset, elision only when needed
4. quest counters: catalog from badge trees (OR groups, badge refs, ambiguous trees, zone codes), formatting and
   honest fallbacks (`?`), badge widget, backend reply (names, cache, not_ready)
5. UI_EVENTS parity: every backend -> GUI type the controller handles is forwarded by the pump"""
import asyncio
import json
import math
import os
import re
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from src import overlay_prefs as OP
from src import quest_counts as QC
from src import radar as R

ROOT = Path(__file__).resolve().parent.parent
_KEEP = []


def _app():
    from PyQt6.QtWidgets import QApplication
    from src.ui import theme
    app = QApplication.instance() or QApplication([])
    _KEEP[:] = [app]
    app.setStyleSheet(theme.build_qss())
    return app


def _snap(x=1000.0, y=2000.0, yaw=0.0):
    return {"ok": True, "zone": "Ahmarra/AH_Z06_ForbiddenCity",
            "player": {"id": "me", "name": "Ana Testwizard", "category": "player", "x": x, "y": y, "z": 0, "yaw": yaw},
            "allies": [], "entities": [{"id": "e1", "name": "Soldato Tartaruga", "category": "mob",
                                        "x": x + 300, "y": y, "z": 0}]}


# ===================================================================== 1. pan math
def test_pan_state_follows_the_player_until_dragged_then_recenters():
    pan = R.PanState()
    assert pan.follow and pan.origin((5.0, 6.0)) == (5.0, 6.0)
    pan.follow, pan.center = False, (100.0, 200.0)
    assert pan.origin((5.0, 6.0)) == (100.0, 200.0)                   # free pan: fixed world point
    pan.recenter()
    assert pan.follow and pan.origin((7.0, 8.0)) == (7.0, 8.0)


def test_drag_moves_the_map_with_the_cursor_north_up():
    v = R.RadarView(200, 150, 0.1, (1000.0, 2000.0))
    c = R.drag_center(v, 100, 0)                                       # drag right 100 px = 1000 world units
    assert c == pytest.approx((0.0, 2000.0))                           # the view now shows what lay to the left
    c = R.drag_center(v, 0, 50)                                        # drag down: show what lay north (+y)
    assert c == pytest.approx((1000.0, 2500.0))


@pytest.mark.parametrize("yaw,rotate", [(0.0, False), (0.9, True), (-2.3, True), (math.pi, True)])
def test_drag_keeps_the_grabbed_world_point_under_the_cursor(yaw, rotate):
    v = R.RadarView(300, 200, 0.25, (-500.0, 800.0), yaw, rotate)
    grab = (420.0, 133.0)
    world = v.to_world(*grab)
    for dx, dy in ((40, -25), (-120, 60), (3, 3)):
        c = R.drag_center(v, dx, dy)
        moved = R.RadarView(v.cx, v.cy, v.scale, c, yaw, rotate)
        assert moved.to_screen(*world) == pytest.approx((grab[0] + dx, grab[1] + dy), abs=1e-6)


@pytest.mark.parametrize("rotate", [False, True])
def test_zoom_on_the_cursor_keeps_that_world_point_fixed(rotate):
    v = R.RadarView(300, 200, R.ZOOM_LEVELS[3], (1234.0, -987.0), 0.7, rotate)
    cursor = (90.0, 310.0)
    world = v.to_world(*cursor)
    new_scale = R.ZOOM_LEVELS[5]
    c = R.zoom_center(v, new_scale, *cursor)
    zoomed = R.RadarView(v.cx, v.cy, new_scale, c, 0.7, rotate)
    assert zoomed.to_screen(*world) == pytest.approx(cursor, abs=1e-6)


def test_pan_view_screen_world_roundtrip_with_offset():
    pan = R.PanState(False, (500.0, 500.0))
    v = R.pan_view(200, 200, R.DEFAULT_ZOOM, pan, (0.0, 0.0, 0.0), False)
    assert v.origin == (500.0, 500.0)
    px, py = v.to_screen(0.0, 0.0)                                     # the player is off-centre after a pan
    s = R.ZOOM_LEVELS[R.DEFAULT_ZOOM]
    assert (px, py) == pytest.approx((200 - 500 * s, 200 + 500 * s))
    assert v.to_world(px, py) == pytest.approx((0.0, 0.0))


def _canvas_with_snapshot():
    from src.ui.pages.radar import RadarCanvas
    _app()
    cv = RadarCanvas()
    cv.resize(400, 400)
    snap = _snap()
    cv.set_snapshot(R.RadarEntity.from_dict(snap["player"]), [R.RadarEntity.from_dict(d) for d in snap["entities"]])
    cv._from = cv._to                                                  # no interpolation in tests
    cv.show()
    return cv


def test_canvas_drag_pans_click_selects_doubleclick_and_home_recenter():
    from PyQt6.QtCore import QPoint, Qt
    from PyQt6.QtTest import QTest
    cv = _canvas_with_snapshot()
    pans, clicks = [], []
    cv.pan_changed.connect(pans.append)
    cv.entity_clicked.connect(clicks.append)
    mob = cv.view().to_screen(1300.0, 2000.0)                          # mob marker
    QTest.mouseClick(cv, Qt.MouseButton.LeftButton, pos=QPoint(int(mob[0]), int(mob[1])))
    assert clicks == ["e1"] and not cv.panned                          # a click without moving selects
    QTest.mousePress(cv, Qt.MouseButton.LeftButton, pos=QPoint(100, 100))
    QTest.mouseMove(cv, QPoint(160, 130))
    QTest.mouseRelease(cv, Qt.MouseButton.LeftButton, pos=QPoint(160, 130))
    assert cv.panned and pans == [True] and clicks == ["e1"]           # a drag pans, never selects
    s = R.ZOOM_LEVELS[cv.zoom]
    assert cv.pan.center == pytest.approx((1000 - 60 / s, 2000 + 30 / s))
    assert cv.player_screen() == pytest.approx((260.0, 230.0))         # the wizard moved with the map
    cv.grab()                                                          # paints the "free pan" badge without raising
    QTest.mouseDClick(cv, Qt.MouseButton.LeftButton, pos=QPoint(20, 380))      # empty spot
    assert not cv.panned and pans == [True, False]
    cv.pan_by(10, 10)
    cv.setFocus()
    QTest.keyClick(cv, Qt.Key.Key_Home)
    assert not cv.panned


def test_wheel_zoom_follows_player_or_keeps_cursor_point_while_panned():
    from PyQt6.QtCore import QPoint, QPointF, Qt
    from PyQt6.QtGui import QWheelEvent
    cv = _canvas_with_snapshot()

    def wheel(x, y, delta=120):
        ev = QWheelEvent(QPointF(x, y), QPointF(x, y), QPoint(0, 0), QPoint(0, delta), Qt.MouseButton.NoButton,
                         Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        cv.wheelEvent(ev)

    z0 = cv.zoom
    wheel(50, 50)
    assert cv.zoom == z0 + 1 and cv.view().origin == pytest.approx((1000.0, 2000.0))   # following: stays on the player
    cv.pan_by(30, -20)
    world = cv.view().to_world(70, 330)
    wheel(70, 330)
    assert cv.view().to_screen(*world) == pytest.approx((70, 330), abs=1e-6)


def test_radar_page_recenter_button_and_shared_feed():
    from src.ui.controller import MockController
    from src.ui.pages.radar import RadarPage
    _app()
    ctl = MockController()
    ctl.mock_radar = _snap()
    page = RadarPage(ctl)
    page.resize(1000, 650); page.show()
    assert not page.recenter_btn.isEnabled()                           # following: nothing to recenter
    assert "radar_page" in page.feed.users and page.canvas.player is not None
    page.canvas.pan_by(40, 40)
    assert page.recenter_btn.isEnabled()
    page.recenter_btn.click()
    assert not page.canvas.panned and not page.recenter_btn.isEnabled()
    page.hide()
    assert "radar_page" not in page.feed.users and not page.feed.active()


def test_radar_feed_polls_once_for_every_consumer():
    from src.ui.controller import MockController
    _app()
    ctl = MockController()
    feed = ctl.radar_feed()
    assert ctl.radar_feed() is feed                                    # one feed per controller
    feed.acquire("radar_page")
    feed.acquire("minimap")
    assert feed.active() and [x for x in ctl.log if x[0] == "radar"] == [("radar", True)]   # first poll = full scan
    feed.release("radar_page")
    assert feed.active()                                               # the overlay keeps it alive
    feed.release("minimap")
    assert not feed.active()


def test_radar_feed_never_sends_two_requests_in_flight():
    from src.ui.radar_feed import RadarFeed

    class Silent:                                                      # backend that never answers
        def __init__(self):
            from PyQt6.QtCore import QObject, pyqtSignal
            class S(QObject):
                radar_changed = pyqtSignal(dict)
            self.s = S(); self.radar_changed = self.s.radar_changed; self.sent = 0
        def request_radar(self, full=True): self.sent += 1
    _app()
    ctl = Silent()
    feed = RadarFeed(ctl, poll_ms=10_000)
    feed.acquire("x"); feed.tick(); feed.tick()
    assert ctl.sent == 1
    ctl.radar_changed.emit({"ok": False})
    feed.tick()
    assert ctl.sent == 2
    feed.release("x")


# ===================================================================== 2. Mini-Map overlay
def test_minimap_defaults_off_locked_alt_m_and_persisted(tmp_path, monkeypatch):
    from src.settings_manager import DEFAULT_SETTINGS, SettingsManager
    assert DEFAULT_SETTINGS["minimap_enabled"] is False and DEFAULT_SETTINGS["minimap_locked"] is True
    assert DEFAULT_SETTINGS["minimap_hotkey"] == "Alt+M" and DEFAULT_SETTINGS["minimap_geometry"] is None
    assert DEFAULT_SETTINGS["hud_show_quests"] is True and DEFAULT_SETTINGS["hud_offset"] == [12, 8]
    monkeypatch.setenv("EREBUS_HOME", str(tmp_path))
    s = SettingsManager()
    assert s.get_setting("minimap_enabled") is False                   # first start
    s.set_settings({"minimap_enabled": True, "minimap_opacity": 0.6, "minimap_geometry": [10, 20, 300, 300]})
    s2 = SettingsManager()
    assert s2.get_setting("minimap_enabled") is True and s2.get_setting("minimap_opacity") == 0.6
    assert s2.get_setting("minimap_geometry") == [10, 20, 300, 300]


def test_minimap_hotkey_is_free_and_conflicts_are_refused():
    from src import overlay_hotkey as ov
    from src.settings_manager import DEFAULT_HOTKEYS
    from src.ui.controller import MockController
    assert ov.find_conflict(ov.MINIMAP_DEFAULT, DEFAULT_HOTKEYS, {ov.DEFAULT: "overlay"}) is None
    _app()
    ctl = MockController()
    assert ctl.minimap_hotkey() == "Alt+M"
    ok, code, detail = ctl.set_minimap_hotkey(ctl.overlay_hotkey())     # same as the window key
    assert not ok and code == "conflict" and detail == "overlay"
    ok, code, detail = ctl.set_overlay_hotkey("alt+m")                  # and the other way round
    assert not ok and code == "conflict" and detail == "minimap"
    assert ctl.set_minimap_hotkey("ctrl+shift+m") == (True, "", "Ctrl+Shift+M")
    assert ctl.setting("minimap_hotkey") == "Ctrl+Shift+M"
    assert ctl.overlay_conflict("M", ["CTRL", "SHIFT"])                # action rebinding sees the Mini-Map key too
    assert ctl.reset_minimap_hotkey() == "Alt+M"


def test_minimap_hotkey_registers_its_own_slot():
    from src import overlay_hotkey as ov

    class Native:
        def __init__(self): self.reg = {}
        def register(self, spec, cb, slot=None): self.reg[slot] = spec; return True
    n = Native()
    ov.apply(n, "Insert", lambda: None)
    ov.apply(n, None, lambda: None, slot=ov.MINIMAP_SLOT, default=ov.MINIMAP_DEFAULT)
    assert n.reg == {"overlay": "Insert", "minimap": "Alt+M"}


def test_click_through_exstyle_bits():
    from src.gui.shell import click_through_exstyle
    on = click_through_exstyle(0, True)
    off = click_through_exstyle(on, False)
    assert on & 0x20 and on & 0x80000 and on & 0x80 and on & 0x08000000   # TRANSPARENT LAYERED TOOLWINDOW NOACTIVATE
    assert not off & 0x20 and off & 0x80 and off & 0x08000000             # grabbable, still no focus steal


def test_minimap_overlay_toggle_lock_opacity_zoom_and_client_visibility():
    from PyQt6.QtCore import Qt
    from src.ui.controller import MockController
    from src.ui.minimap import MinimapOverlay
    _app()
    ctl = MockController()
    ctl.mock_radar = _snap()
    mm = MinimapOverlay(ctl, lambda: (0, 0, 1600, 900))
    assert not mm.isVisible() and "minimap" not in ctl.radar_feed().users  # default OFF: no window, no polling
    assert (mm.x(), mm.y()) == (1600 - mm.width() - OP.MINIMAP_DEFAULT_OFFSET[0], 48)   # v1.2.4: left of Friends
    ctl.save_local_setting("minimap_enabled", True)
    assert "minimap" in ctl.radar_feed().users and mm.isVisible() and mm.canvas.player is not None
    assert mm.canvas.compact and mm.locked and not mm.header.isVisibleTo(mm)
    assert mm.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)      # locked = click-through
    ctl.save_local_setting("minimap_locked", False)
    assert mm.header.isVisibleTo(mm) and not mm.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    mm.lock_btn.click()
    assert ctl.setting("minimap_locked") is True and mm.locked
    ctl.save_local_setting("minimap_opacity", 0.5)
    ctl.save_local_setting("minimap_zoom", 7)                          # v1.1.1/1.1.2 index: migrated (+6, same scale)
    assert mm.windowOpacity() == pytest.approx(0.5, abs=0.01) and mm.canvas.zoom == 7 + R.WIDE_ZOOM_COUNT
    ctl.save_local_setting("minimap_zoom_index", 2)                    # v1.1.3 key wins
    assert mm.canvas.zoom == 2
    ctl.radar_changed.emit({"ok": False, "code": "no_client"})
    assert not mm.isVisible() and mm.canvas.player is None             # no hooked client: hidden, still enabled
    ctl.radar_changed.emit(_snap())
    assert mm.isVisible()
    mm.canvas.grab()
    ctl.save_local_setting("minimap_enabled", False)
    assert not mm.isVisible() and "minimap" not in ctl.radar_feed().users
    ctl.save_local_setting("minimap_enabled", True)
    mm.close()                                                         # Erebus exit closes every overlay
    assert "minimap" not in ctl.radar_feed().users


def test_minimap_controls_mirror_each_other_and_write_settings():
    from src.ui.controller import MockController
    from src.ui.widgets.minimap_controls import MinimapControls
    _app()
    ctl = MockController()
    a, b = MinimapControls(ctl), MinimapControls(ctl)                  # Radar page + Settings
    assert not a.enabled.isChecked() and a.locked.isChecked()
    assert not a.locked.isEnabled()                                    # lock only matters when the map is on
    a.enabled.setChecked(True)
    assert ctl.setting("minimap_enabled") is True and b.enabled.isChecked()
    b.opacity.setValue(40)
    assert ctl.setting("minimap_opacity") == 0.4 and a.opacity.value() == 40
    a.zoom.setValue(2)
    assert ctl.setting("minimap_zoom_index") == 2 and b.zoom.value() == 2   # v1.1.3: extended zoom table key
    assert "Alt+M" in a.enabled.text()


def test_minimap_geometry_validation():
    anchor = (0, 0, 1920, 1080)
    screens = [(0, 0, 1920, 1080)]
    assert OP.minimap_geometry([100, 100, 250, 250], screens, anchor) == (100, 100, 250, 250)
    assert OP.minimap_geometry([5000, 5000, 250, 250], screens, anchor) == OP.minimap_default_geometry(anchor)
    assert OP.minimap_geometry("junk", screens, anchor) == OP.minimap_default_geometry(anchor)
    assert OP.minimap_geometry([10, 10, 5, 99999], screens, anchor)[2:] == (OP.MINIMAP_MIN_SIZE, OP.MINIMAP_MAX_SIZE)
    assert OP.clamp_opacity("x") == 0.85 and OP.clamp_opacity(0.01) == 0.25 and OP.clamp_opacity(3) == 1.0
    assert OP.clamp_zoom(99, len(R.ZOOM_LEVELS)) == len(R.ZOOM_LEVELS) - 1


# ===================================================================== 3. HUD bar
def test_hud_is_left_aligned_and_clear_of_the_caption_buttons():
    game = (100, 50, 1600, 900)
    x, y = OP.hud_position(game, (700, 26))
    assert (x, y) == (224, 58)                                         # v1.2.1: x 124, clear of the Crown Shop
    assert x + 700 < game[0] + game[2] - OP.CAPTION_RESERVE               # never under _ □ × at the top right
    assert OP.hud_position(game, (700, 26), (5000, -40)) == (100 + 1600 - 700, 50)   # clamped inside
    assert OP.hud_position(game, (2000, 26)) == (100, 58)              # wider than the window: from its left edge
    assert OP.hud_offset("garbage") == OP.HUD_DEFAULT_OFFSET
    assert OP.hud_offset_from_pos(game, (400, 90)) == (300, 40)


def test_hud_widget_anchor_text_elision_and_drag_offset():
    from PyQt6.QtCore import QPoint, Qt
    from PyQt6.QtTest import QTest
    from src.gui.shell import Hud
    _app()
    hud = Hud()
    hud.update_snapshot({"clients": 2, "bot": {"state": "idle"}, "speed": None})
    hud.set_extra("Ahmarra · Forbidden City  ·  Z ?/2  ·  W ?/82")
    hud.anchor((100, 50, 1600, 900))
    hud.show()
    assert (hud.x(), hud.y()) == (224, 58)
    assert hud.label.text() == "CLI 2  BOT idle  SPD off   |   Ahmarra · Forbidden City  ·  Z ?/2  ·  W ?/82"
    hud.anchor((0, 0, 260, 400))                                        # tiny window: elided, full text in tooltip
    assert hud.label.text().count("…") == 1 and "Forbidden City" in hud.label.toolTip()
    hud.anchor((100, 50, 1600, 900))
    moved = []
    hud.moved.connect(moved.append)
    hud.configure(locked=False)
    assert not hud.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    QTest.mousePress(hud, Qt.MouseButton.LeftButton, pos=QPoint(5, 5))
    QTest.mouseMove(hud, QPoint(55, 25))
    QTest.mouseRelease(hud, Qt.MouseButton.LeftButton, pos=QPoint(55, 25))
    assert moved and moved[-1] == (hud.x() - 100, hud.y() - 50)
    hud.configure(offset=list(OP.HUD_DEFAULT_OFFSET), locked=True)     # Settings -> reset position
    assert (hud.x(), hud.y()) == (224, 58) and hud.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)


def test_top_header_shows_status_then_quest_text_left_aligned():
    from PyQt6.QtWidgets import QMainWindow, QWidget
    from src.ui.controller import MockController
    from src.ui.shell import Shell
    _app()
    win = QMainWindow(); central = QWidget(); win.setCentralWidget(central)
    sh = Shell(win, central, "Erebus", False)
    badge = sh.attach_controller(MockController())
    lay = sh._hl
    order = [lay.itemAt(i).widget() for i in range(lay.count())]
    assert order[0] is sh.status_label and order[-1] is badge          # status, separator, counters: left aligned
    assert lay.stretch(lay.indexOf(badge)) == 1                        # the counters take all remaining width
    win.resize(1024, 680); win.show()
    assert sh.status_label.width() >= sh.status_label.sizeHint().width()          # the status is never squeezed


# ===================================================================== 4. quest counters
def _leaf(entry, title, op=0):
    return {"m_applyNOT": False, "m_operator": op, "m_entryName": f"{entry}_Complete", "m_displayName": title}


def _badges():
    spell = {"m_operator": 0, "m_requirements": [_leaf("AH-SPELL-FIRE-190", "QT_F", 1), _leaf("AH-SPELL-ICE-190", "QT_I", 1)]}
    return {
        "FinishAllAhmarraSideQuests": {"m_badgeName": "FinishAllAhmarraSideQuests", "m_badgeFilterName": "Ahmarra",
                                       "m_requirements": {"m_operator": 0, "m_requirements": [
                                           _leaf("AH-BALE-SIDE-001", "QT_B1"), _leaf("AH-BALE-SIDE-002", "QT_B2"),
                                           _leaf("AH-FORB-SIDE-001", "QT_F1"), _leaf("AH-YELLOW-SIDE-001", "QT_Y1"),
                                           _leaf("AH-WEST-SIDE-001", "QT_W1"), spell,
                                           {"m_operator": 0, "m_badgeName": "Sub"}]}},
        "Sub": {"m_badgeName": "Sub", "m_requirements": {"m_operator": 0, "m_requirements": [
            _leaf("AH-FORB-SIDE-002", "QT_F2")]}},
        "FinishAllLegacySideQuests": {"m_badgeName": "FinishAllLegacySideQuests", "m_badgeFilterName": "Legacy",
                                      "m_requirements": {"m_operator": 0, "m_requirements": [
                                          _leaf("LG-MAIN-C01-003", "QT_M", 1),
                                          {"m_operator": 1, "m_requirements": [_leaf("LG-HUB-SIDE-001", "QT_H1"),
                                                                               _leaf("LG-HUB-SIDE-002", "QT_H2")]}]}},
    }


FOLDERS = {"Ahmarra": ["AH_Z00_BaleFlotilla", "AH_Z00I06_TrooperTransport", "AH_Z01_WesternSea",
                       "AH_Z06_ForbiddenCity", "AH_Z08_AkashicCityY", "AH_Z09_AkashicCityW"],
           "G14_AH": ["AH_Z01_A", "AH_Z02_B"], "Legacy": ["LG_Hub", "LG_Market"]}


def test_catalog_from_badge_trees_counts_or_groups_once_and_expands_badges():
    cat = QC.build_catalog(_badges(), FOLDERS)
    ah = cat["worlds"]["AH"]
    assert ah["world_dir"] == "Ahmarra"                                # by the badge's world filter, not G14_AH
    assert ah["total"] == 7                                            # 6 quests + 1 spell OR group (+1 via Sub)
    assert {k: z["total"] for k, z in ah["zones"].items()} == {"Z00": 2, "Z01": 1, "Z06": 2, "Z08": 1, "Z09": 0}
    assert ah["zones"]["Z06"]["dir"] == "AH_Z06_ForbiddenCity" and ah["zones"]["Z00"]["dir"] == "AH_Z00_BaleFlotilla"
    assert ah["unmapped"] == {"SPELL": 1}                              # school spells: world-level only
    lg = cat["worlds"]["LG"]                                           # v1.2.1: every quest is listed, main + side
    assert not lg["ambiguous"] and (lg["total"], lg["main"], lg["side"]) == (3, 1, 2)
    assert {k: z["total"] for k, z in lg["zones"].items()} == {"LG_Hub": 2}


def test_zone_code_matching_rules():
    zones = {"Z01": "AH_Z01_WesternSea", "Z07": "AH_Z07_AkashicCityB", "Z08": "AH_Z08_AkashicCityY",
             "Z09": "AH_Z09_AkashicCityW", "Z03": "AH_Z03_IslandOfTheStorm"}
    assert QC.match_zone_code("WEST", zones) == "Z01"                  # word prefix wins over the 'W' letter rule
    assert QC.match_zone_code("WHITE", zones) == "Z09" and QC.match_zone_code("YELLOW", zones) == "Z08"
    assert QC.match_zone_code("STORM", zones) == "Z03"
    assert QC.match_zone_code("AKASHIC", zones) is None                # several zones: not attributable
    assert QC.match_zone_code("SPELL", zones) is None and QC.match_zone_code("001", zones) is None
    assert QC.zone_key("Ahmarra/Interiors/AH_Z06I02_RuinedGallery") == ("AH", "Z06")   # interiors -> parent zone
    assert QC.zone_key("WizardCity/WC_Hub") == ("WC", "WC_Hub") and QC.zone_key("") == ("", "")


def test_counts_format_and_honest_fallbacks(tmp_path):
    p = tmp_path / "cat.json"
    p.write_text(json.dumps(QC.build_catalog(_badges(), FOLDERS)), encoding="utf-8")
    cat = QC.Catalog.load(p)
    c = QC.counts(cat, "Ahmarra/AH_Z06_ForbiddenCity", ["QT_F1", "QT_B1", "QT_X"])
    assert (c["world_total"], c["zone_total"], c["world_done"], c["zone_done"]) == (7, 2, None, None)
    assert (c["world_active"], c["zone_active"]) == (2, 1)
    assert QC.overlay_text(c, "Ahmarra", "Forbidden City") == "Ahmarra · Forbidden City  ·  Z ?/2  ·  W ?/7"
    assert QC.overlay_text(c, "Ahmarra", "Forbidden City", show_counts=False) == "Ahmarra · Forbidden City"
    inner = QC.counts(cat, "Ahmarra/Interiors/AH_Z00I06_TrooperTransport")
    assert inner["zone_key"] == "Z00" and inner["zone_total"] == 2 and inner["zone_dir"] == "AH_Z00_BaleFlotilla"
    z9 = QC.counts(cat, "Ahmarra/AH_Z09_AkashicCityW")
    assert z9["zone_total"] is None and "Z ?/?" in QC.overlay_text(z9, "Ahmarra", "Akashic City W")
    lg = QC.counts(cat, "Legacy/LG_Hub")
    assert lg["world_total"] == 3 and QC.overlay_text(lg, "Legacy", "Hub") == "Legacy · Hub  ·  Z ?/2  ·  W ?/3"
    none = QC.counts(cat, "Nowhere/NW_Z01_Somewhere")
    assert none["world"] == "" and QC.overlay_text(none, "Nowhere", "Somewhere") == "Nowhere · Somewhere"
    assert QC.Catalog.load(tmp_path / "missing.json").worlds == {}
    assert QC.readable_zone("Ahmarra/AH_Z06_ForbiddenCity") == "Forbidden City"
    assert QC.readable_zone("WizardCity/WC_Hub") == "Hub" and QC.readable_world("WizardCity") == "Wizard City"


def test_bundled_catalog_matches_the_it_client_badges():
    """data/quest_catalog.json, generated from the IT client (Wizard_1_620_0_Live) with tools/build_quest_catalog.py:
    Ahmarra's side-quest badge has 24 slots, 2 of them in Forbidden City. Regenerating after a game patch may change
    these numbers; then update them here."""
    cat = QC.Catalog.load()
    assert cat.client.startswith("Wizard_") and len(cat.worlds) >= 20
    c = QC.counts(cat, "Ahmarra/AH_Z06_ForbiddenCity")
    assert QC.counts(cat, "Ahmarra/AH_Z06_ForbiddenCity", scope="side")["zone_total"] == 2   # side quests as in 1.1.1
    assert cat.totals("AH", None, "side") == 24 and "FinishAllAhmarraSideQuests" in c["badges"]
    assert QC.counts(cat, "WizardCity/WC_Hub")["world_total"]          # v1.2.1: Wizard City has totals too
    raw = json.loads(QC.data_path().read_text(encoding="utf-8"))
    assert raw["version"] == 2 and "main" in raw["doc"].lower()


def test_quest_badge_shows_counters_and_respects_the_toggle(tmp_path):
    from src.client_status import ClientStatus
    from src.ui.controller import MockController
    from src.ui.widgets.quest_badge import QuestProgressBadge
    _app()
    p = tmp_path / "cat.json"
    p.write_text(json.dumps(QC.build_catalog(_badges(), FOLDERS)), encoding="utf-8")
    ctl = MockController()
    ctl._status = {1: ClientStatus(1, "Ahmarra/AH_Z06_ForbiddenCity", False, False, 1.0)}
    b = QuestProgressBadge(ctl, poll_ms=3_600_000, catalog=QC.Catalog.load(p))
    b.resize(900, 24); b.show()
    texts = []
    b.text_changed.connect(texts.append)
    b.on_raw({"ok": False, "code": "not_ready"})                       # hooks still coming up: empty, no error
    assert b.label.text() == ""
    b.on_raw({"ok": True, "zone": "Ahmarra/AH_Z06_ForbiddenCity", "tracked": None,
              "active": [{"id": 1, "key": "QT_F1", "mainline": False}],
              "names": {"world": "Ahmarra", "zone": "Città Proibita"}})
    assert b.label.text() == "Ahmarra · Città Proibita  ·  Quests ?/2  ·  World ?/7" and texts[-1] == b.label.text()
    tip = b.toolTip()
    assert "?/2" in tip and "?/7" in tip and "AH_Z06_ForbiddenCity" in tip     # v1.2.1: zone + world lines
    b.on_raw({"ok": False, "code": "not_ready"})                       # a later not_ready keeps the last good text
    assert b.label.text() == "Ahmarra · Città Proibita  ·  Quests ?/2  ·  World ?/7"
    ctl.save_local_setting("hud_show_quests", False)
    assert b.label.text() == "Ahmarra · Città Proibita"
    ctl.save_local_setting("hud_show_quests", True)
    b.on_raw({"ok": True, "zone": "Ahmarra/AH_Z06_ForbiddenCity", "tracked": None, "active": []})
    assert b.label.text() == "Ahmarra · Forbidden City  ·  Quests ?/2  ·  World ?/7"   # no display name: cleaned folder


class _Q:
    def __init__(self, key, main=False): self._k, self._m = key, main
    async def name_lang_key(self): return self._k
    async def mainline(self): return self._m


class _QM:
    def __init__(self, d): self.d = d
    async def quest_data(self): return self.d


class _Client:
    title = "Erebus-1"

    def __init__(self, zone="Ahmarra/AH_Z06_ForbiddenCity"):
        self.zone, self.reads = zone, 0
    async def zone_name(self): return self.zone
    async def quest_id(self): return 7
    async def quest_manager(self):
        self.reads += 1
        return _QM({7: _Q("QuestTitle_1AC02E"), 8: _Q("QuestTitle_X", True)})


def _services(monkeypatch, client, names=None, fail=False):
    from src import backend_services as BS, entity_collision as EC
    monkeypatch.setattr(BS, "READY_DELAY_S", 0.0, raising=False)

    def world(seg, locale="en-US"):
        if fail:
            raise RuntimeError("no type list")
        return (names or {}).get("world")
    monkeypatch.setattr(EC, "get_world_display_name", world)
    monkeypatch.setattr(EC, "get_zone_display_name", lambda path, locale="en-US": (names or {}).get(path))
    out, logs = [], []
    s = BS.ShellServices.__new__(BS.ShellServices)
    s._get_target = lambda: client
    s._to_gui = lambda t, d: out.append((t, d))
    s._on_bot_event = lambda kind, payload: logs.append(payload)
    return s, out, logs


def test_backend_quest_progress_sends_display_names_and_caches(monkeypatch):
    from src.gui.commands import GUICommandType as T
    c = _Client("Ahmarra/Interiors/AH_Z06I02_RuinedGallery")
    s, out, _ = _services(monkeypatch, c, {"world": "Ahmarra", "Ahmarra/AH_Z06_ForbiddenCity": "Città Proibita"})
    asyncio.run(s.quest_progress())
    kind, d = out[-1]
    assert kind is T.QuestProgress and d["ok"] and d["names"] == {"world": "Ahmarra", "zone": "Città Proibita"}
    assert [a["key"] for a in d["active"]] == ["QuestTitle_1AC02E", "QuestTitle_X"] and d["tracked"]["id"] == 7
    asyncio.run(s.quest_progress())
    assert c.reads == 1                                                # same zone / tracked quest: cached reply
    s._qp_at -= s.QP_CACHE_S + 1
    asyncio.run(s.quest_progress())
    assert c.reads == 2                                                # cache expires: accepted / finished quests show


def test_backend_quest_progress_survives_missing_display_names(monkeypatch):
    c = _Client()
    s, out, logs = _services(monkeypatch, c, fail=True)
    asyncio.run(s.quest_progress())
    d = out[-1][1]
    assert d["ok"] and d["names"] == {"world": None, "zone": None}     # GUI falls back to the cleaned folder name
    assert not [p for p in logs if p.get("level") == "error"]


# ===================================================================== 5. UI_EVENTS parity
def test_ui_events_cover_every_backend_type_the_controller_handles():
    from src.gui.commands import GUICommandType
    from src.ui.controller import UI_EVENTS, QueueController
    import inspect
    src = inspect.getsource(QueueController.on_backend)
    handled = set(re.findall(r"GUICommandType\.(\w+)", src)) - {"UpdateHookedClients"} | {"UpdateHookedClients"}
    assert handled == set(UI_EVENTS), handled ^ set(UI_EVENTS)
    assert all(n in GUICommandType.__members__ for n in UI_EVENTS)
    # v1.1.1 adds no new backend -> GUI event: the Mini-Map reuses RadarSnapshot, the counters ride on QuestProgress
    assert {"RadarSnapshot", "QuestProgress"} <= set(UI_EVENTS)
