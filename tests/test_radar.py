"""Radar 2D (v1.1.0 CP2): world -> screen transform, entity classification, list filter / sort, teleport safety
guard, backend snapshot / guarded actions on fake clients, page wiring with the MockController."""
import asyncio
import json
import math
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from src import radar as R
from src.erebus_core import XYZ
from src.gui.commands import GUICommandType as T

E = R.RadarEntity


# ------------------------------------------------------------------ transform
def test_north_up_transform_and_inverse():
    v = R.RadarView(200, 150, 0.1, (1000.0, 2000.0))
    assert v.to_screen(1000, 2000) == (200, 150)
    assert v.to_screen(1100, 2000) == pytest.approx((210, 150))         # +x -> right
    assert v.to_screen(1000, 2100) == pytest.approx((200, 140))         # +y -> up
    for wx, wy in ((1234.5, 1987.0), (-50.0, 4000.0)):
        assert v.to_world(*v.to_screen(wx, wy)) == pytest.approx((wx, wy))


@pytest.mark.parametrize("yaw", [0.0, 0.7, math.pi / 2, -2.4, math.pi])
def test_rotating_view_puts_facing_direction_up(yaw):
    v = R.RadarView(100, 100, 0.5, (0.0, 0.0), yaw, rotate=True)
    hx, hy = R.heading(yaw)
    sx, sy = v.to_screen(hx * 100, hy * 100)
    assert sx == pytest.approx(100, abs=1e-6) and sy == pytest.approx(50)  # 100 units ahead = 50 px straight up
    assert v.screen_heading(yaw) == pytest.approx(0.0, abs=1e-9)
    assert v.to_world(*v.to_screen(321.0, -77.0)) == pytest.approx((321.0, -77.0))


def test_heading_convention_matches_teleport_math():
    from src.teleport_math import calculate_yaw
    me, target = XYZ(0, 0, 0), XYZ(300, -400, 0)
    yaw = calculate_yaw(me, target)
    hx, hy = R.heading(yaw)
    assert (hx, hy) == pytest.approx((0.6, -0.8))                       # facing the target
    north_up = R.RadarView(0, 0, 1, (0, 0))
    assert north_up.screen_heading(yaw) == pytest.approx(math.atan2(0.6, -0.8))


def test_zoom_steps_are_clamped():
    assert R.zoom_step(R.DEFAULT_ZOOM, 120) == R.DEFAULT_ZOOM + 1
    assert R.zoom_step(R.DEFAULT_ZOOM, -120) == R.DEFAULT_ZOOM - 1
    assert R.zoom_step(0, -120) == 0 and R.zoom_step(len(R.ZOOM_LEVELS) - 1, 120) == len(R.ZOOM_LEVELS) - 1
    assert R.zoom_step(3, 0) == 3


def test_pick_returns_nearest_drawn_entity_and_skips_player():
    v = R.RadarView(100, 100, 1.0, (0.0, 0.0))
    ents = [E("player", "me", R.PLAYER, 0, 0, 0), E("a", "A", R.MOB, 10, 0, 0), E("b", "B", R.NPC, 14, 0, 0)]
    assert R.pick(ents, v, 111, 100).id == "a"
    assert R.pick(ents, v, 114, 100).id == "b"
    assert R.pick(ents, v, 100, 100) is None                           # player is never picked
    assert R.pick(ents, v, 160, 160) is None


# ------------------------------------------------------------------ classification
def test_name_keys_join_tokens_without_substring_false_positives():
    assert {"mist", "wood", "mistwood"} <= R.name_keys("MistWood_01")
    assert "ore" not in R.name_keys("ForestGate") and "gate" in R.name_keys("ForestGate")
    assert R.name_keys("") == set()


@pytest.mark.parametrize("name,kw,cat", [
    ("Gobbler_Warrior", dict(behaviors=["NPCBehavior", "AnimationBehavior"], health=450), R.MOB),
    ("Rattlebones", dict(behaviors=["NPCBehavior"], health=1500, boss=True), R.BOSS),
    ("MistWood_01", {}, R.REAGENT),
    ("Reagent_FrostFlower", {}, R.REAGENT),
    ("TreasureChest_Gold", {}, R.CHEST),
    ("ZoneDoor_Ravenwood", {}, R.PORTAL),
    ("Sigil_Dungeon", {}, R.PORTAL),
    ("Wisp_Health", {}, R.INTERACT),
    ("NPC_Vendor_Housing", {}, R.NPC),
    ("Headmaster Ambrose", dict(behaviors=["NPCBehavior"]), R.NPC),     # NPCBehavior without health: not a mob
    ("Forest_Tree_03", {}, None),
    ("Player Object", {}, None),
    ("", {}, None),
])
def test_classify_entity(name, kw, cat):
    assert R.classify_entity(name, **kw) == cat


def test_user_rules_extend_defaults_and_bad_file_is_ignored(tmp_path):
    f = tmp_path / "radar_rules.json"
    f.write_text(json.dumps({"reagent": ["Glowshroom"], "chest": "not-a-list", "bogus": ["x"]}), encoding="utf-8")
    rules = R.RadarRules.load(f)
    assert R.classify_entity("Glowshroom_Patch", rules=rules) == R.REAGENT
    assert R.classify_entity("MistWood", rules=rules) == R.REAGENT                  # defaults kept
    f.write_text("{broken", encoding="utf-8")
    assert R.classify_entity("TreasureChest", rules=R.RadarRules.load(f)) == R.CHEST
    assert R.classify_entity("TreasureChest", rules=R.RadarRules.load(tmp_path / "missing.json")) == R.CHEST


# ------------------------------------------------------------------ filter / sort
def _world():
    return [E("player", "me", R.PLAYER, 0, 0, 0), E("1", "Frost Flower", R.REAGENT, 300, 0, 0),
            E("2", "Mist Wood", R.REAGENT, 100, 0, 0), E("3", "Gold Chest", R.CHEST, 50, 50, 0),
            E("4", "Rattlebones", R.BOSS, 900, 0, 0), E("5", "Skeletal Pirate", R.MOB, 200, 0, 0),
            E("6", "Ravenwood Door", R.PORTAL, 0, 700, 0), E("7", "Mindy Pixiecrown", R.NPC, 0, 40, 0)]


def test_filter_sorts_by_distance_and_skips_player():
    rows = R.filter_entities(_world(), origin=(0, 0, 0))
    assert [r.id for r in rows] == ["7", "3", "2", "5", "1", "6", "4"]
    assert rows[0].dist == pytest.approx(40)


@pytest.mark.parametrize("key,ids", [("reagent", ["2", "1"]), ("chest", ["3"]), ("mob", ["5", "4"]),
                                     ("npc", ["7"]), ("portal", ["6"]), ("unknown", None)])
def test_filter_categories(key, ids):
    rows = R.filter_entities(_world(), category=key, origin=(0, 0, 0))
    assert [r.id for r in rows] == (ids or ["7", "3", "2", "5", "1", "6", "4"])


def test_filter_query_is_case_insensitive_and_all_words():
    assert [r.id for r in R.filter_entities(_world(), query="WOOD", origin=(0, 0, 0))] == ["2", "6"]
    assert [r.id for r in R.filter_entities(_world(), query="mist WOOD", origin=(0, 0, 0))] == ["2"]
    assert [r.id for r in R.filter_entities(_world(), query="ravenwood door")] == ["6"]
    assert R.filter_entities(_world(), query="mist chest") == []


# ------------------------------------------------------------------ teleport guard
def _t(**kw):
    d = dict(id="e", name="Mist Wood", category=R.REAGENT, x=100.0, y=50.0, z=0.0, zone="WizardCity/WC_Ravenwood")
    d.update(kw)
    return d


@pytest.mark.parametrize("target,kw,code", [
    (_t(), {}, "ok"),
    (None, {}, "no_target"),
    (_t(x=float("nan")), {}, "bad_coords"),
    (_t(x=5e7), {}, "bad_coords"),
    ({"name": "broken"}, {}, "bad_coords"),
    (_t(), dict(player_pos=None), "no_client"),
    (_t(), dict(loading=True), "loading"),
    (_t(), dict(in_combat=True), "in_combat"),
    (_t(), dict(current_zone="WizardCity/WC_Unicorn"), "zone_changed"),
    (_t(x=40000.0), {}, "too_far"),
    (_t(zone=""), dict(current_zone="Anywhere"), "ok"),                   # no zone on the row: distance still guards
])
def test_teleport_guard(target, kw, code):
    args = dict(current_zone="WizardCity/WC_Ravenwood", in_combat=False, player_pos=(0.0, 0.0, 0.0))
    args.update(kw)
    assert R.teleport_guard(target, **args) == code


def test_landing_point_and_freecam_pose_look_at_target():
    from src.teleport_math import calculate_pitch, calculate_yaw
    e = E("x", "Chest", R.CHEST, 100, 200, 30)
    assert R.landing_point(e) == (100, 200, 30 + R.TP_Z_LIFT)
    eye, yaw, pitch = R.freecam_pose(e)
    assert eye[2] > e.z
    assert yaw == pytest.approx(calculate_yaw(XYZ(*eye), XYZ(e.x, e.y, e.z)))
    assert pitch == pytest.approx(calculate_pitch(XYZ(*eye), XYZ(e.x, e.y, e.z)))


# ------------------------------------------------------------------ backend services on fake clients
class _Body:
    def __init__(self, pos, yaw=0.0):
        self.pos, self._yaw = pos, yaw

    async def position(self):
        return XYZ(*self.pos)

    async def yaw(self):
        return self._yaw


class _Ent:
    def __init__(self, gid, name, pos, behaviors=(), health=0, boss=False):
        self.gid, self.name, self.pos = gid, name, pos
        self.behaviors, self.health, self.boss = list(behaviors), health, boss
        self.behavior_reads = 0

    async def object_name(self):
        return self.name

    async def display_name(self):
        return ""

    async def location(self):
        return XYZ(*self.pos)

    async def global_id_full(self):
        return self.gid

    async def list_behavior_names(self):
        self.behavior_reads += 1
        return self.behaviors

    async def fetch_npc_behavior_template(self):
        ent = self

        class Tmpl:
            async def starting_health(self):
                return ent.health

            async def boss_mob(self):
                return ent.boss
        return Tmpl()


class _QuestPos:
    async def position(self):
        return XYZ(500, 500, 0)


class _Client:
    def __init__(self, title, zone, pos, ents=(), combat=False, yaw=0.0):
        self.title, self.zone, self.body, self.ents = title, zone, _Body(pos, yaw), list(ents)
        self.combat, self.loading = combat, False
        self.quest_position = _QuestPos()
        self.teleports = []

    async def zone_name(self):
        return self.zone

    async def get_base_entity_list(self):
        return self.ents

    async def in_battle(self):
        return self.combat

    async def is_loading(self):
        return self.loading

    async def teleport(self, xyz, yaw=None, **kw):
        self.teleports.append((xyz.x, xyz.y, xyz.z))


def _svc(target, others=(), tmp_path=None, monkeypatch=None):
    from src.backend_services import ShellServices
    out = []
    s = ShellServices.__new__(ShellServices)
    s._get_target = lambda: target
    s._get_clients = lambda: [c for c in (target, *others) if c]
    s._to_gui = lambda t, d: out.append((t, d))
    s._log = lambda *a: None
    return s, out


def test_backend_snapshot_classifies_and_caches_per_template(tmp_path, monkeypatch):
    monkeypatch.setenv("EREBUS_HOME", str(tmp_path))
    mob1 = _Ent(1, "Gobbler_Warrior", (100, 0, 0), ["NPCBehavior"], 300)
    mob2 = _Ent(2, "Gobbler_Warrior", (150, 0, 0), ["NPCBehavior"], 300)
    boss = _Ent(3, "Rattlebones", (900, 0, 0), ["NPCBehavior"], 1500, True)
    tree = _Ent(4, "Forest_Tree", (5, 5, 0))
    me = _Client("Main", "WC/Ravenwood", (0, 0, 0), [mob1, mob2, boss, tree, _Ent(5, "MistWood_01", (40, 0, 0))])
    alt = _Client("Alt", "WC/Ravenwood", (30, 30, 0))
    away = _Client("Away", "WC/Commons", (0, 0, 0))
    s, out = _svc(me, (alt, away))
    asyncio.run(s.radar_snapshot({"full": True}))
    kind, snap = out[-1]
    assert kind is T.RadarSnapshot and snap["ok"] and snap["zone"] == "WC/Ravenwood"
    cats = {d["id"]: d["category"] for d in snap["entities"]}
    assert cats == {"e:1": "mob", "e:2": "mob", "e:3": "boss", "e:5": "reagent"}
    assert [a["name"] for a in snap["allies"]] == ["Alt"]                        # other zone not shown
    assert snap["quest"]["category"] == "quest" and snap["player"]["category"] == "player"
    assert mob1.behavior_reads + mob2.behavior_reads == 1                        # same template read once
    asyncio.run(s.radar_snapshot({"full": False}))                              # cached entities, fresh player
    assert out[-1][1]["entities"] == snap["entities"] and tree.behavior_reads == 1


def test_backend_snapshot_without_client():
    s, out = _svc(None)
    asyncio.run(s.radar_snapshot({}))
    assert out == [(T.RadarSnapshot, {"ok": False, "code": "no_client"})]


def test_backend_teleport_rechecks_fresh_state(monkeypatch):
    import src.teleport_math as TM

    async def fake_navmap(c, xyz):
        c.teleports.append((xyz.x, xyz.y, xyz.z))
    monkeypatch.setattr(TM, "navmap_tp", fake_navmap)
    me = _Client("Main", "WC/Ravenwood", (0, 0, 0))
    s, out = _svc(me)
    target = _t(zone="WC/Ravenwood", x=120.0, y=0.0, z=10.0)
    asyncio.run(s.radar_teleport(target))
    assert out[-1] == (T.RadarAction, {"action": "teleport", "code": "ok", "name": "Mist Wood"})
    assert me.teleports == [(120.0, 0.0, 10.0 + R.TP_Z_LIFT)]
    me.combat = True
    asyncio.run(s.radar_teleport(target))
    assert out[-1][1]["code"] == "in_combat" and len(me.teleports) == 1
    me.combat, me.zone = False, "WC/Commons"
    asyncio.run(s.radar_teleport(target))
    assert out[-1][1]["code"] == "zone_changed" and len(me.teleports) == 1


def test_backend_freecam_turns_on_and_aims(monkeypatch):
    writes = []

    class Cam:
        async def write_position(self, p): writes.append(("pos", (p.x, p.y, p.z)))
        async def write_yaw(self, y): writes.append(("yaw", y))
        async def write_pitch(self, p): writes.append(("pitch", p))

    me = _Client("Main", "WC/Ravenwood", (0, 0, 0), combat=True)            # freecam is fine in combat

    class GC:
        async def free_camera_controller(self):
            return Cam()
    me.game_client = GC()

    class FC:
        on, client, toggles = False, None, []

        async def toggle(self, source):
            FC.toggles.append(source)
            FC.on, FC.client = True, me
            return True
    s, out = _svc(me)
    s.freecam = FC()
    asyncio.run(s.radar_freecam(_t(zone="WC/Ravenwood")))
    assert out[-1][1]["code"] == "ok" and FC.toggles == ["radar"]
    assert [w[0] for w in writes] == ["pos", "yaw", "pitch"]
    asyncio.run(s.radar_freecam(_t(zone="WC/Ravenwood", x=1e5)))                 # far is fine for a camera
    assert out[-1][1]["code"] == "ok" and FC.toggles == ["radar"]


# ------------------------------------------------------------------ page
_KEEP = []


def _app():
    from PyQt6.QtWidgets import QApplication
    from src.ui import theme
    app = QApplication.instance() or QApplication([])
    _KEEP[:] = [app]                      # a QApplication nobody references is destroyed at once
    app.setStyleSheet(theme.build_qss())
    return app


def _mock_snapshot():
    ents = [e.to_dict() for e in _world() if e.category != R.PLAYER]
    return {"ok": True, "zone": "WC/Ravenwood", "player": E("player", "Main", R.PLAYER, 0, 0, 0, 0.0).to_dict(),
            "allies": [E("client:2", "Alt", R.ALLY, 20, 20, 0, 1.0).to_dict()],
            "quest": E("quest", "quest", R.QUEST, 0, 300, 0).to_dict(), "entities": ents}


def test_page_lists_filters_and_routes_actions():
    from src.ui.controller import MockController
    from src.ui.pages.radar import RadarPage
    app = _app()
    ctl = MockController()
    ctl.mock_radar = _mock_snapshot()
    page = RadarPage(ctl)
    page.resize(1100, 700)
    page.show(); app.processEvents()
    assert ("radar", True) in ctl.log                                          # first poll is a full scan
    assert page.table.rowCount() == 9                                          # 7 entities + ally + quest goal
    assert [page.table.item(i, 0).text() for i in (0, 1)] == ["Alt", "Mindy Pixiecrown"]   # nearest first
    page.filter.setCurrentIndex(page.filter.findData("mob"))
    assert [page.table.item(i, 0).text() for i in range(page.table.rowCount())] == ["Skeletal Pirate", "Rattlebones"]
    page.search.setText("rattle")
    assert page.table.rowCount() == 1
    assert not page.tp_btn.isEnabled()
    page.table.selectRow(0)
    assert page.tp_btn.isEnabled() and page.canvas.highlight == "4"
    page.tp_btn.click()
    assert ctl.log[-1] == ("radar_tp", "Rattlebones")
    page.cam_btn.click()
    assert ctl.log[-1] == ("radar_cam", "Rattlebones")
    assert "Rattlebones" in page.status.text()
    page.canvas.grab()                                                         # paints without raising
    page.rotate.setChecked(True)
    assert page.canvas.rotate
    page.canvas.grab()
    page.hide()
    assert not page.feed.active() and not page._paint.isActive()           # v1.1.1: polling lives in the shared feed


def test_page_blocks_stale_zone_teleport_locally():
    from src.ui.controller import MockController
    from src.ui.pages.radar import RadarPage
    _app()
    ctl = MockController()
    ctl.mock_radar = _mock_snapshot()
    page = RadarPage(ctl)
    page.show()
    stale = E("z", "Old Door", R.PORTAL, 10, 10, 0, zone="WC/Commons")
    page._all.append(stale)
    page._teleport(stale)
    assert not any(x[0] == "radar_tp" for x in ctl.log)
    assert "Old Door" in page.status.text()


def test_page_without_client_shows_state():
    from src.ui.controller import MockController
    from src.ui.pages.radar import RadarPage
    _app()
    ctl = MockController()
    page = RadarPage(ctl)
    page.show()
    assert page.table.rowCount() == 0 and page.canvas.player is None
    page.canvas.grab()
