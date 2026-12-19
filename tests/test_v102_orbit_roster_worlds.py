"""v1.0.2 round 2: Combat Orbit Cam, IT window text offset, duel roster, top-bar badge, OrderedWorlds / world lists."""
import asyncio
import math
import struct
from types import SimpleNamespace as NS

import pytest
from PyQt6.QtWidgets import QApplication, QMainWindow, QWidget

from src import combat_orbit as orb
from src import duel_roster as DR
from src import worlds as W

run = asyncio.run


# ------------------------------------------------------------------ orbit math
def test_pose_is_on_the_circle_above_and_looks_at_the_centre():
    c = NS(x=100.0, y=-50.0, z=10.0)
    for deg in (0, 45, 90, 180, 270, 359):
        st = orb.OrbitState(angle=math.radians(deg), radius=800, height=600)
        x, y, z, yaw, pitch = orb.pose_for(c, st)
        assert math.hypot(x - c.x, y - c.y) == pytest.approx(800)
        assert z == pytest.approx(c.z + 600)
        assert yaw == pytest.approx(math.atan2(x - c.x, y - c.y))           # horizontal gaze towards the centre
        assert pitch == pytest.approx(math.atan2(600, 800))                  # tilted down (same sign as the game's look-at helper)
        assert math.hypot(x - c.x, y - c.y) > 0 and (x, y) != (c.x, c.y)


def test_state_clamps_rotates_and_configures():
    st = orb.OrbitState(radius=1, height=10 ** 9)
    assert st.radius == orb.MIN_RADIUS and st.height == orb.MAX_HEIGHT
    st = orb.OrbitState(angle=0.0, speed_deg=90.0)
    st.step(1.0)
    assert st.angle == pytest.approx(math.pi / 2)
    st.auto_rotate = False
    st.step(5.0)
    assert st.angle == pytest.approx(math.pi / 2)
    st.nudge(d_angle_deg=-180, d_radius=10 ** 6, d_height=-10 ** 6)
    assert st.radius == orb.MAX_RADIUS and st.height == orb.MIN_HEIGHT and 0 <= st.angle < math.tau
    st.configure({"radius": "1500", "height": 900, "angle": 720, "speed": 400, "auto_rotate": 1, "bogus": 3, "x": None})
    assert (st.radius, st.height, st.angle, st.speed_deg, st.auto_rotate) == (1500, 900, 0.0, 180.0, True)
    st.configure({"radius": "abc"})
    assert st.radius == 1500


def test_circle_center_mean_and_fallbacks():
    P = lambda x, y, z=0.0: NS(x=x, y=y, z=z)
    c = orb.circle_center([P(0, 0), P(100, 0), P(0, 100), P(100, 100)], fallback=P(9, 9))
    assert (c.x, c.y) == (50, 50)
    fb = P(9, 9)
    assert orb.circle_center([P(1, 1)], fallback=fb) is fb                           # one reading is not a circle
    assert orb.circle_center([P(float("nan"), 0), P(1, 2)], fallback=fb) is fb
    assert orb.circle_center([P(0, 0), P(9000, 9000)], fallback=fb) is fb            # stale / absurd reading
    assert orb.circle_center([], fallback=None) is None


# ------------------------------------------------------------------ orbit runner (fake freecam + camera)
class FakeFreecam:
    def __init__(self, ok=True):
        self.on, self.client, self.calls, self.ok = False, None, [], ok

    async def toggle(self, source="gui"):
        self.calls.append(source)
        if self.on:
            self.on, self.client = False, None
        elif self.ok:
            self.on, self.client = True, "cli"
        return self.on


class FakeCam:
    def __init__(self):
        self.pos, self.orient = [], []

    async def write_position(self, p): self.pos.append((p.x, p.y, p.z))
    async def update_orientation(self, o): self.orient.append(o)


def _orbit(fc, cam, **kw):
    async def center(c): return NS(x=0.0, y=0.0, z=0.0)
    notes = []
    o = orb.CombatOrbit(freecam=fc, get_camera=lambda c: asyncio.sleep(0, cam), get_center=center, notify=notes.append, **kw)
    return o, notes


def test_orbit_enables_freecam_writes_camera_and_restores_on_stop(monkeypatch):
    monkeypatch.setattr(orb, "TICK", 0.005)

    async def go():
        fc, cam = FakeFreecam(), FakeCam()
        o, notes = _orbit(fc, cam)
        assert await o.start() is True and fc.on and o._owns_freecam
        await asyncio.sleep(0.15)
        # v1.2.5: the orbit breathes (radius +-7 %, height +-14 %) and is spring-smoothed, so a band, not a circle
        r, h = o.state.radius, o.state.height
        assert cam.pos and all(0.9 * r <= math.hypot(x, y) <= 1.1 * r for x, y, _ in cam.pos)
        assert all(0.82 * h <= z <= 1.18 * h for _, _, z in cam.pos)
        assert len(set(round(math.atan2(x, y), 4) for x, y, _ in cam.pos)) > 1       # it really rotates
        await o.stop()
        assert not o.on and not fc.on and fc.calls[-1].endswith("-off")             # freecam (= elastic restore) switched off
        assert notes[0] is True and notes[-1] is False
    run(go())


def test_orbit_keeps_a_freecam_the_user_already_had(monkeypatch):
    monkeypatch.setattr(orb, "TICK", 0.005)

    async def go():
        fc = FakeFreecam(); fc.on, fc.client = True, "cli"
        o, _ = _orbit(fc, FakeCam())
        await o.start(); await o.stop()
        assert fc.on and fc.calls == []
    run(go())


def test_orbit_refuses_when_freecam_cannot_start_and_ends_when_freecam_is_turned_off(monkeypatch):
    monkeypatch.setattr(orb, "TICK", 0.005)

    async def go():
        o, notes = _orbit(FakeFreecam(ok=False), FakeCam())
        assert await o.start() is False and not o.on and notes == [False]
        fc = FakeFreecam()
        o, notes = _orbit(fc, FakeCam())
        await o.start()
        fc.on = False                                                                # F1 pressed
        await asyncio.sleep(0.1)
        assert not o.on and notes[-1] is False
    run(go())


def test_orbit_auto_off_when_duel_ends(monkeypatch):
    monkeypatch.setattr(orb, "TICK", 0.005)
    monkeypatch.setattr(orb, "CENTER_EVERY", 0.01)

    async def go():
        fc = FakeFreecam()
        async def center(c): return NS(x=0.0, y=0.0, z=0.0)
        o = orb.CombatOrbit(freecam=fc, get_camera=lambda c: asyncio.sleep(0, FakeCam()), get_center=center,
                            in_battle=lambda c: asyncio.sleep(0, False), auto_off=True)
        await o.start()
        await asyncio.sleep(0.15)
        assert not o.on and not fc.on
    run(go())


# ------------------------------------------------------------------ window text on IT (+0x8)
class TextWin:
    def __init__(self, text, off, shift, heap=None):
        self.mem = bytearray(0x4000)
        b = off + shift
        data = text.encode("utf-16-le")
        if len(text) < 8:
            self.mem[b:b + len(data)] = data
            cap = 7
        else:
            p = 0x2000 if heap is None else heap
            self.mem[p:p + len(data)] = data
            struct.pack_into("<Q", self.mem, b, 0x300000 + p)
            cap = 31
        struct.pack_into("<QQ", self.mem, b + 16, len(text), cap)
        self.hook_handler = NS(process=NS(process_id=11))

    async def read_base_address(self): return 0x300000
    async def read_bytes(self, addr, n):
        a = addr - 0x300000
        if not 0 <= a <= len(self.mem) - n:
            raise MemoryError("AddressOutOfRange")
        return bytes(self.mem[a:a + n])


@pytest.mark.parametrize("shift", [0, 8])
@pytest.mark.parametrize("text", ["Ana", "Wizard Name Long"])
def test_window_text_found_at_legacy_or_it_shifted_offset(shift, text):
    from src.erebus_core.memory import resolve as R
    R._text_delta.clear()
    w = TextWin(text, 736, shift)
    assert run(R.read_window_text(w, 736)) == text
    assert R._text_delta[11] == shift
    assert run(R.read_window_text(w, 736)) == text                 # cached delta


def test_window_text_junk_returns_empty_never_raises():
    from src.erebus_core.memory import resolve as R
    R._text_delta.clear()
    w = TextWin("x", 736, 0)
    struct.pack_into("<QQ", w.mem, 736 + 16, 12, 40)               # looks long, pointer field is junk (0)
    struct.pack_into("<Q", w.mem, 736, 0x1)
    assert run(R.read_window_text(w, 736)) == ""


# ------------------------------------------------------------------ duel roster
def test_top_stats_orders_and_filters():
    vals = [0.0] * 16
    vals[0], vals[1], vals[4], vals[10] = 0.35, 0.20, -0.5, 0.9            # Fire, Ice, Life, Gardening(skipped)
    assert DR.top_stats(vals, n=3) == "Life -50%, Fire 35%, Ice 20%"
    assert DR.top_stats([], n=3) == "" and DR.top_stats([0.001] * 16) == ""


def test_spell_history_dedups_limits_and_resets():
    h = DR.SpellHistory(limit=3)
    assert h.note(1, "a", "Fire Cat") and not h.note(1, "a", "Fire Cat") and not h.note(1, "b", "")
    for i in range(5):
        h.note(1, f"k{i}", f"S{i}")
    assert h.get(1) == ["S2", "S3", "S4"] and h.get(2) == []
    h.reset()
    assert h.get(1) == []


class FakeStats:
    async def dmg_bonus_percent(self): return [0.3] + [0.0] * 15
    async def dmg_reduce_percent(self): return [0.0, 0.5] + [0.0] * 14
    async def ap_bonus_percent(self): return [0.0] * 16
    async def critical_hit_rating_by_school(self): return [0, 0, 200] + [0] * 13
    async def block_rating_by_school(self): return [0] * 16


class FakeSpell:
    def __init__(self, tid, name):
        self.tid, self.name = tid, name
    async def template_id(self): return self.tid
    async def spell_template(self): return NS(display_name=lambda: asyncio.sleep(0, self.name), name=lambda: asyncio.sleep(0, ""))


class FakeEffect:
    def __init__(self, tid, addr): self.tid, self.addr = tid, addr
    async def spell_template_id(self): return self.tid
    async def read_base_address(self): return self.addr


class FakePart:
    def __init__(self, hand=None, effects=()):
        self._hand, self._effects = hand, list(effects)
    async def primary_magic_school_id(self): return 2343174
    async def accuracy_bonus(self): return 0.85
    async def max_player_health(self): return 0
    async def hand(self): return NS(spell_list=lambda: asyncio.sleep(0, self._hand)) if self._hand is not None else None
    async def hanging_effects(self): return self._effects
    async def public_hanging_effects(self): return []
    async def aura_effects(self): return []
    async def delay_cast_effects(self): return []


class FakeMember:
    async def health(self): return 900
    async def max_health(self): return 1200
    async def normal_pips(self): return 3
    async def power_pips(self): return 2
    async def shadow_pips(self): return 1
    async def is_stunned(self): return False
    async def get_stats(self): return FakeStats()


def test_build_member_local_has_hand_remote_has_history_and_split_by_side():
    DR.HISTORY.reset()
    client = NS(cache_handler=NS(get_template_name=lambda tid: asyncio.sleep(0, {77: "Meteor Strike"}.get(tid))))

    async def go():
        me = await DR.build_member(client, "ally", "Me", FakeMember(), FakePart(hand=[FakeSpell(1, "Fire Cat"), FakeSpell(2, "Fire Elf")]),
                                   111, local=True, dead=False, selected=True)
        foe = await DR.build_member(client, "enemy", "Boss", FakeMember(), FakePart(hand=None, effects=[FakeEffect(77, 0xA0)]),
                                    222, local=False, dead=False, selected=False)
        gone = await DR.build_member(client, "enemy", "Dead mob", None, None, 333, local=False, dead=True, selected=False)
        return me, foe, gone
    me, foe, gone = run(go())
    assert me["cards_kind"] == "hand" and me["cards"] == ["Fire Cat", "Fire Elf"] and me["hp"] == 900 and me["max_hp"] == 1200
    assert me["school"] == "Fire" and (me["pips"], me["power"], me["shadow"]) == (3, 2, 1) and me["accuracy"] == "85%"
    assert me["damage"] == "Fire 30%" and me["resist"] == "Ice 50%" and me["crit"].startswith("Storm")
    assert foe["cards"] == [] and foe["cards_kind"] == "history" and foe["history"] == ["Meteor Strike"]
    assert gone["dead"] and gone["hp"] == 0
    g = DR.group_sides([me, foe, gone])
    assert [m["name"] for m in g["allies"]] == ["Me"] and [m["name"] for m in g["enemies"]] == ["Boss", "Dead mob"]
    # same effect seen again is not duplicated
    run(DR.build_member(client, "enemy", "Boss", FakeMember(), FakePart(effects=[FakeEffect(77, 0xA0)]), 222, local=False, dead=False, selected=False))
    assert DR.HISTORY.get(222) == ["Meteor Strike"]


def test_roster_panel_renders_two_columns_and_lines():
    from src.ui.widgets.roster_panel import RosterPanel, member_lines
    app = QApplication.instance() or QApplication([])
    ro = {"allies": [{"side": "ally", "name": "Me", "hp": 5, "max_hp": 10, "school": "Fire", "pips": 1, "power": 2, "shadow": 0,
                      "damage": "Fire 30%", "cards": ["Fire Cat"], "cards_kind": "hand", "history": []}],
          "enemies": [{"side": "enemy", "name": "Boss", "dead": True}]}
    lines = member_lines(ro["allies"][0])
    assert lines[0].startswith("Me [Fire]") and any("Fire Cat" in l for l in lines) and any("Fire 30%" in l for l in lines)
    assert "Boss" in member_lines(ro["enemies"][0])[0]
    p = RosterPanel(); p.set_roster(ro)
    assert "(1)" in p.titles["allies"].text() and "(1)" in p.titles["enemies"].text()
    p.set_roster({"allies": [], "enemies": []})
    assert "(0)" in p.titles["allies"].text()


def test_stat_viewer_publishes_roster_for_ally_and_enemy_groups():
    from src import stat_viewer as sv
    sv._tracked_allies[:] = [(1, "Me")]; sv._tracked_enemies[:] = [(2, "Boss"), (3, "Gone")]
    members = {1: FakeMember(), 2: FakeMember()}
    parts = {id(members[1]): FakePart(hand=[]), id(members[2]): FakePart()}
    client = NS(cache_handler=NS(get_template_name=lambda t: asyncio.sleep(0, None)))
    DR.HISTORY.reset()
    run(sv._publish_roster(client, list(members.values()), parts, {1: (members[1], "Me")}, {2: (members[2], "Boss")},
                           members[1], members[2], False, {1}))
    r = sv.pop_roster()
    assert [m["name"] for m in r["allies"]] == ["Me"] and r["allies"][0]["local"] and r["allies"][0]["selected"]
    assert [m["name"] for m in r["enemies"]] == ["Boss", "Gone"] and r["enemies"][1]["dead"] and r["enemies"][0]["selected"]
    assert sv.pop_roster() is None
    sv._tracked_allies.clear(); sv._tracked_enemies.clear()


# ------------------------------------------------------------------ top bar / HUD
def test_quest_badge_lives_in_the_persistent_top_bar_without_extra_strip():
    from src.gui.shell import Hud
    from src.ui.controller import MockController
    from src.ui.shell import Shell
    app = QApplication.instance() or QApplication([])
    win = QMainWindow(); central = QWidget(); win.setCentralWidget(central)
    sh = Shell(win, central, "Erebus", False)
    ctl = MockController()
    badge = sh.attach_controller(ctl)
    assert sh.attach_controller(ctl) is badge
    lay = sh.header.layout()
    widgets = [lay.itemAt(i).widget() for i in range(lay.count()) if lay.itemAt(i).widget() is not None]
    assert sh.status_label in widgets and badge in widgets                       # CLI/BOT/SPD and the badge share ONE bar
    assert not hasattr(sh, "badge_strip") and sh.header.objectName() == "TopHeader"
    sh.update_snapshot({"clients": 2, "bot": {"state": "running", "name": "q"}, "speed": 5})
    assert sh.status_label.text() == "CLI 2  BOT running q  SPD x5"
    hud = Hud()
    badge.text_changed.connect(hud.set_extra)
    hud.update_snapshot({"clients": 1})
    badge.on_raw({"ok": True, "zone": "WizardCity/WC_Hub", "tracked": None, "active": []})
    assert "Wizard City" in hud.label.text() and hud.label.text().startswith("CLI 1")   # v1.1.1: readable names


# ------------------------------------------------------------------ worlds
def _vec_memory(names):
    """Fake OrderedWorlds object: count@+0x58, vector@+0x60/+0x68 of MSVC wstrings (heap when cap >= 8, inline otherwise)."""
    obj_base, vec, heap = 0x100000, 0x200000, 0x300000
    mem = {}
    block = bytearray()
    off = 0
    for n in names:
        raw = bytearray(32)
        data = n.encode("utf-16-le")
        if len(n) < 8:
            raw[:len(data)] = data
            cap = 7
        else:
            raw[0:8] = struct.pack("<Q", heap + off)
            mem[heap + off] = data
            cap = 15
        raw[16:32] = struct.pack("<QQ", len(n), cap)
        block += raw
        off += 0x100
    head = bytearray(0x70)
    struct.pack_into("<i", head, 0x58, len(names))
    struct.pack_into("<QQ", head, 0x60, vec, vec + len(block))
    mem[vec] = bytes(block)
    return bytes(head), mem


def _reader(mem):
    def read(addr, n):
        for base, data in mem.items():
            if base <= addr < base + len(data):
                return data[addr - base: addr - base + n]
        raise KeyError(addr)
    return read


LIVE = ["Ahmarra", "Darkmoor", "Sepidious", "Arcanum"] + [f"World{i:02d}" for i in range(23)]            # 27 elements


def test_ordered_worlds_vector_decodes_27_wstrings_inline_and_heap():
    head, mem = _vec_memory(LIVE)
    names = W.decode_world_vector(head, _reader(mem))
    assert len(names) == 27 and names[0] == "Ahmarra" and names[1] == "Darkmoor" and names[2] == "Sepidious"
    # count mismatch / corrupt element = wrong layout: nothing half-decoded
    bad = bytearray(head); struct.pack_into("<i", bad, 0x58, 5)
    assert W.decode_world_vector(bytes(bad), _reader(mem)) == []
    assert W.decode_world_vector(b"\0" * 8, _reader(mem)) == []
    mem2 = dict(mem); blk = bytearray(mem2[0x200000]); struct.pack_into("<Q", blk, 16 + 32 * 3, 999); mem2[0x200000] = bytes(blk)
    assert W.decode_world_vector(head, _reader(mem2)) == []


def test_read_live_worlds_end_to_end_with_fake_client():
    head, mem = _vec_memory(LIVE)

    class Obj:
        def __init__(self, hh, addr): pass
        async def read_bytes(self, addr, n):
            return bytes(_reader({0x100000: head, **mem})(addr, n))
    import src.erebus_core.memory.memory_object as mo
    orig = mo.DynamicMemoryObject
    mo.DynamicMemoryObject = Obj
    try:
        gc = NS(read_value_from_offset=lambda off, prim: asyncio.sleep(0, 0x100000 if off == W.ORDERED_WORLDS_GC_OFFSET else 0))
        client = NS(game_client=gc, hook_handler=NS())
        names = run(W.read_live_worlds(client, rtti_name=lambda hh, p: asyncio.sleep(0, "class OrderedWorlds")))
        assert names == LIVE
        assert run(W.read_live_worlds(client, rtti_name=lambda hh, p: asyncio.sleep(0, "class Other"))) == []
        offline = NS(game_client=NS(read_value_from_offset=lambda o, p: asyncio.sleep(0, 0)), hook_handler=NS())
        assert run(W.read_live_worlds(offline)) == []
    finally:
        mo.DynamicMemoryObject = orig


def test_world_lists_reach_ahmarra_everywhere_and_merge_live_worlds():
    assert W.STATIC_WORLDS[-1] == "Ahmarra" and "Lemuria" in W.STATIC_WORLDS and len(set(W.STATIC_WORLDS)) == len(W.STATIC_WORLDS)
    W._live.clear()
    assert W.all_worlds() == list(W.STATIC_WORLDS)
    W.set_live(["Ahmarra", "Sepidious", "  ", "x" * 99])
    assert W.all_worlds()[-1] == "Sepidious" and W.all_worlds().count("Ahmarra") == 1
    W.set_live([])                                                               # empty read never wipes a good list
    assert "Sepidious" in W.live()
    W._live.clear()
    from src.ui.pages import dev_utils
    assert dev_utils.WORLDS == list(W.STATIC_WORLDS)
    import inspect, src.gui.tab_dev_utils as tdu
    assert "all_worlds()" in inspect.getsource(tdu)
    assert W.hub_zone("Ahmarra").startswith("Ahmarra/") and W.hub_zone("Nope") == ""


def test_dev_utils_and_teleports_pages_pick_up_live_worlds(tmp_path):
    from src.ui.controller import MockController
    from src.ui.pages.dev_utils import DevUtilsPage
    app = QApplication.instance() or QApplication([])
    ctl = MockController()
    pg = DevUtilsPage(ctl)
    combo = pg.inputs["WorldInput"]
    items = [combo.itemText(i) for i in range(combo.count())]
    assert items[-1] == "Ahmarra" and len(items) >= 23
    W._live.clear()
    ctl.worlds_changed.emit(["Ahmarra", "Sepidious"])
    W.set_live(["Ahmarra", "Sepidious"])
    pg._refresh_worlds()
    assert combo.findText("Sepidious") >= 0
    W._live.clear()
    from src import teleports as tp
    book = tp.TeleportBook(tmp_path / "w.json", tmp_path / "u.json", catalog={})
    assert book.add_world("Sepidious") and not book.add_world("sepidious") and ("Sepidious", "Sepidious") in book.worlds()


# ------------------------------------------------------------------ plumbing: commands, hotkey, controller signals, locales
def test_orbit_commands_hotkey_and_controller_signals():
    import json
    from pathlib import Path
    from src.gui.commands import GUICommand, GUICommandType as C
    from src.settings_manager import DEFAULT_HOTKEYS
    import queue
    from src.ui.controller import QueueController, hotkey_catalog
    for n in ("GetWorlds", "Worlds", "OrbitToggle", "OrbitConfig", "OrbitStatus", "DuelRoster"):
        assert hasattr(C, n)
    ids = [a.id for _c, acts in hotkey_catalog(lambda k: k) for a in acts]
    assert "toggle_combat_orbit" in ids
    hk = DEFAULT_HOTKEYS["toggle_combat_orbit"]
    assert hk == {"key": "F11", "modifiers": []} and hk != DEFAULT_HOTKEYS["kill_tool"]
    assert len({(v["key"], tuple(v["modifiers"])) for v in DEFAULT_HOTKEYS.values() if v}) == len([v for v in DEFAULT_HOTKEYS.values() if v])
    app = QApplication.instance() or QApplication([])
    ctl = QueueController(queue.Queue(), type("S", (), {"get_setting": lambda s, k: None, "set_settings": lambda s, d: None})())
    seen = {"w": None, "o": None, "r": None}
    ctl.worlds_changed.connect(lambda v: seen.__setitem__("w", v))
    ctl.orbit_changed.connect(lambda v: seen.__setitem__("o", v))
    ctl.roster_changed.connect(lambda v: seen.__setitem__("r", v))
    ctl.on_backend(GUICommand(C.Worlds, ["Ahmarra"])); ctl.on_backend(GUICommand(C.OrbitStatus, True))
    ctl.on_backend(GUICommand(C.DuelRoster, {"allies": [], "enemies": []}))
    assert seen == {"w": ["Ahmarra"], "o": True, "r": {"allies": [], "enemies": []}}
    W._live.clear()
    root = Path(__file__).resolve().parent.parent / "locales"
    en, it = (json.loads((root / f"{l}.json").read_text(encoding="utf-8")) for l in ("en", "it"))
    assert set(en) == set(it)
    for k in ("lang.combat_orbit", "orbit.title", "roster.allies", "roster.enemies", "roster.history"):
        assert en[k] and it[k]
    ctl.toggle_orbit(); ctl.set_orbit_config({"radius": 1000}); ctl.request_worlds()
    sent = [(x.com_type, x.data) for x in list(ctl._q.queue)]
    assert (C.OrbitToggle, None) in sent and (C.OrbitConfig, {"radius": 1000}) in sent and (C.GetWorlds, {}) in sent


def test_camera_page_has_orbit_controls_wired_to_controller():
    from src.ui.controller import MockController
    from src.ui.pages.camera import CameraPage
    app = QApplication.instance() or QApplication([])
    ctl = MockController()
    pg = CameraPage(ctl)
    pg.orbit_btn.click()
    pg.orbit_sliders["radius"].setValue(1200)
    pg.orbit_auto.setChecked(False)
    assert ("orbit",) in ctl.log and ("orbit_cfg", {"radius": 1200}) in ctl.log and ("orbit_cfg", {"auto_rotate": False}) in ctl.log
    ctl.orbit_changed.emit(True)
    assert pg.orbit_btn.isChecked()


def test_hand_cards_resolve_lang_keys_and_group_duplicates():
    names = {"Spells_00005436": "Fire Cat", "Spells_00000081": "Meteor Strike"}

    async def lang(code):
        if code in names:
            return names[code]
        raise ValueError(code)

    client = NS(cache_handler=NS(get_langcode_name=lang, get_template_name=lambda tid: asyncio.sleep(0, None)))

    def tpl(code, internal=""):
        return NS(display_name=lambda: asyncio.sleep(0, code), name=lambda: asyncio.sleep(0, internal))

    got = [run(DR.card_name(client, tpl(c, i), 5)) for c, i in
           (("Spells_00005436", ""), ("Spell_00002389", ""), ("Spells_00000081", "x-1"), ("Spells_00000081", "x-1"), ("Spell_00001", "Ice-Blade"))]
    assert got == ["Fire Cat", "Spell #2389", "Meteor Strike", "Meteor Strike", "Ice-Blade"]
    assert DR.group_counts(got) == "Fire Cat, Spell #2389, Meteor Strike x2, Ice-Blade"
    from src.ui.widgets.roster_panel import member_lines
    ln = member_lines({"name": "Me", "cards_kind": "hand", "cards": got})
    assert any("(5): Fire Cat, Spell #2389, Meteor Strike x2" in x for x in ln)
