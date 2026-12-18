"""IT build: camera RTTI layout resolver, duel lookup via the duel manager, SpellSelection combat evidence,
entity_detect_combat loop resilience."""
import asyncio
import pathlib
import re
import struct
import types

import pytest

from src.erebus_core.memory import resolve as R
from src.erebus_core.memory.memory_object import DynamicMemoryObject

run = asyncio.run
ROOT = pathlib.Path(__file__).resolve().parent.parent
BASE = 0x1F6_BFE7_2F40


# ---------------------------------------------------------------- camera layout
def _layout_mem(shift):
    """GameClient memory with the camera slots moved by `shift` from the US offsets."""
    el, fr, sel, flag = (0x222C8 + shift, 0x222D8 + shift, 0x222F8 + shift, 0x22310 + shift)
    buf = bytearray(R.CAM_SCAN_SIZE)
    def put(off, val): struct.pack_into("<Q", buf, off - R.CAM_SCAN_START, val)
    put(el, 0x2000_1000); put(fr, 0x2000_2000); put(sel, 0x2000_1000)
    buf[flag - R.CAM_SCAN_START] = 0
    put(el + 0x100, 0x2000_9000)                                   # unrelated valid pointer
    return bytes(buf), (el, fr, sel, flag)


def _client(buf):
    gc = types.SimpleNamespace(_offset_lookup_cache={}, _offset_fallbacks={"is_freecam", "free_camera_controller", "elastic_camera_controller"})
    async def rb(): return BASE
    async def read(addr, n):
        off = addr - (BASE + R.CAM_SCAN_START)
        return buf[off:off + n]
    gc.read_base_address, gc.read_bytes = rb, read
    return types.SimpleNamespace(game_client=gc, hook_handler=types.SimpleNamespace(process=types.SimpleNamespace(process_id=4242)))


@pytest.fixture
def rtti(monkeypatch):
    table = {0x2000_1000: "class ElasticCameraController", 0x2000_2000: "class FreeCameraController", 0x2000_9000: "class Other"}
    async def fake(hh, addr): return table.get(addr, "")
    monkeypatch.setattr(R, "rtti_name", fake)
    R._layout_cache.clear(); R._freecam_cache.clear()


@pytest.mark.parametrize("shift", [0, 0x40, -0x28, 0x1F8])
def test_camera_layout_found_with_shifted_offsets(rtti, shift):
    buf, (el, fr, sel, flag) = _layout_mem(shift)
    c = _client(buf)
    layout, why = run(R.resolve_camera_layout(c))
    assert layout == {"elastic_camera_controller": el, "free_camera_controller": fr,
                      "selected_camera_controller": sel, "is_freecam": flag}, why
    assert c.game_client._offset_lookup_cache["free_camera_controller"] == fr          # now used by GameClient
    assert c.game_client._offset_fallbacks == set()                                      # US fallbacks dropped


def test_camera_layout_refused_without_valid_rtti(monkeypatch):
    buf, _ = _layout_mem(0x40)
    async def none(hh, addr): return ""
    monkeypatch.setattr(R, "rtti_name", none); R._layout_cache.clear()
    c = _client(buf)
    layout, why = run(R.resolve_camera_layout(c))
    assert layout is None and "RTTI" in why
    assert c.game_client._offset_fallbacks                                                # still flagged: freecam refused


def test_pick_layout_requires_selected_slot_and_flag():
    ptrs = {0x100: 1, 0x110: 2}
    names = {1: "ElasticCameraController", 2: "FreeCameraController"}
    assert R.pick_layout(ptrs, names, {})[0] is None
    ptrs[0x130] = 1
    assert "is_freecam" in R.pick_layout(ptrs, names, {})[1]
    assert R.pick_layout(ptrs, names, {0x148: 0})[0]["is_freecam"] == 0x148


# ---------------------------------------------------------------- duel via manager
def test_duel_found_through_manager_walk_with_shifted_layout(monkeypatch):
    HH = types.SimpleNamespace(process=None)
    GID = 0x1122334455667788
    mem = {
        0x50_0000: struct.pack("<QQQQ", 0, 0x60_0000, 0, 0).ljust(0x80, b"\0"),      # manager -> node
        0x60_0000: struct.pack("<QQ", 0x70_0000, 0x71_0000).ljust(0x80, b"\0"),      # node -> duel / other duel
        0x70_0000: bytes(0x80), 0x71_0000: bytes(0x80),
        0x80_0000: struct.pack("<Q", GID).ljust(0x180, b"\0"),                       # participant of duel 0x70_0000
        0x81_0000: struct.pack("<Q", 0x99).ljust(0x180, b"\0"),                      # participant of somebody else's duel
    }
    async def rb(self, addr, n): return mem[addr][:n]
    monkeypatch.setattr(DynamicMemoryObject, "read_bytes", rb)
    async def rt(hh, a): return "class Duel" if a in (0x70_0000, 0x71_0000) else ""
    async def fpv(hh, duel, default=80, span=0x200): return (0x90, [0x80_0000 if duel == 0x70_0000 else 0x81_0000])
    monkeypatch.setattr(R, "rtti_name", rt); monkeypatch.setattr(R, "find_participant_vector", fpv)
    assert run(R.find_duel_via_manager(HH, 0x50_0000, GID)) == 0x70_0000
    assert run(R.find_duel_via_manager(HH, 0x50_0000, 0xDEAD)) == 0          # other players' duels never match
    assert run(R.find_duel_via_manager(HH, 0, GID)) == 0


def _fake_battle_client(*, duel_base, rtti_map, windows=()):
    from src.erebus_core.client import Client
    from src.erebus_core.errors import ReadingEnumFailed
    c = Client.__new__(Client)
    async def phase(): raise ReadingEnumFailed("DuelPhase", 99)
    async def base(): return duel_base
    c.duel = types.SimpleNamespace(duel_phase=phase, read_base_address=base)
    c.hook_handler = types.SimpleNamespace(process=types.SimpleNamespace(process_id=5150 + duel_base % 97))
    async def gw(name):
        return [w for n, w in windows if n == name]
    c.root_window = types.SimpleNamespace(get_windows_with_name=gw)
    return c


class _Win:
    def __init__(self, vis): self.vis = vis
    async def is_visible(self): return self.vis


def test_in_battle_true_with_shifted_duel_pointer_and_rtti(monkeypatch):
    R._ui_cache.clear()
    async def rt(hh, a): return "class Duel" if a == 0x70_0000 else ""
    monkeypatch.setattr(R, "rtti_name", rt)
    assert run(_fake_battle_client(duel_base=0x70_0000, rtti_map=None).in_battle()) is True
    R._ui_cache.clear()
    assert run(_fake_battle_client(duel_base=0, rtti_map=None).in_battle()) is False


def test_in_battle_deep_accepts_visible_spellselection_only(monkeypatch):
    async def rt(hh, a): return ""
    monkeypatch.setattr(R, "rtti_name", rt)
    R._ui_cache.clear()
    c = _fake_battle_client(duel_base=0, rtti_map=None, windows=[("SpellSelection", _Win(True)), ("ConfirmTargetsWindow", _Win(False))])
    assert run(c.in_battle(deep=True)) is True                 # SpellSelection visible, duel pointer 0
    R._ui_cache.clear()
    c = _fake_battle_client(duel_base=0, rtti_map=None, windows=[("SpellSelection", _Win(False)), ("ConfirmTargetsWindow", _Win(False))])
    assert run(c.in_battle(deep=True)) is False                # present but hidden: not combat


# ---------------------------------------------------------------- backend loop
SRC = (ROOT / "erebus.py").read_text(encoding="utf-8")


def test_questing_status_initialised_and_detect_loop_cannot_die():
    init = SRC[SRC.index("async def _init_client_attrs"):]
    init = init[:init.index("# Resolve vault nickname")]
    for attr in ("questing_status", "sigil_status", "auto_pet_status", "feeding_pet_status", "entity_detect_combat_status",
                 "just_entered_combat", "invincible_combat_timer", "duel_circle_joinable", "original_location_before_combat"):
        assert re.search(rf"client\.{attr} = ", init), attr
    loop = SRC[SRC.index("async def entity_detect_combat_loop"):]
    loop = loop[:loop.index("async def sigil_loop")]
    assert 'hasattr(p, "questing_status")' in loop and 'getattr(p, "questing_status", False)' in loop
    wrapper = loop[loop.index("async def detect_combat"):loop.index("async def _detect_combat_inner")]
    assert "except Exception" in wrapper and "except asyncio.CancelledError" in wrapper and "await _detect_combat_inner(p)" in wrapper


# ---------------------------------------------------------------- bulk GameClient scan (offsets below 0x20000)
def _bulk_client(buf, base=BASE):
    gc = types.SimpleNamespace(_offset_lookup_cache={}, _offset_fallbacks={"is_freecam", "free_camera_controller", "elastic_camera_controller"})
    async def rb(): return base
    reads = []
    async def read(addr, n):
        reads.append((addr, n))
        off = addr - base
        if off < 0 or off + n > len(buf):
            raise ValueError("unreadable")
        return buf[off:off + n]
    gc.read_base_address, gc.read_bytes = rb, read
    c = types.SimpleNamespace(game_client=gc, hook_handler=types.SimpleNamespace(process=types.SimpleNamespace(process_id=7001)))
    return c, reads


def test_bulk_scan_finds_camera_and_duel_below_0x20000(monkeypatch):
    buf = bytearray(R.CAM_SCAN_SIZE)
    el, fr, sel, flag = 0x14200, 0x14210, 0x14230, 0x14248
    struct.pack_into("<Q", buf, el, 0x2000_1000); struct.pack_into("<Q", buf, fr, 0x2000_2000)
    struct.pack_into("<Q", buf, sel, 0x2000_1000); struct.pack_into("<Q", buf, 0x15000, 0x2000_3000)
    table = {0x2000_1000: "class ElasticCameraController", 0x2000_2000: "class FreeCameraController", 0x2000_3000: "class ClientDuelManager"}
    calls = []
    async def fake(hh, a): calls.append(a); return table.get(a, "")
    monkeypatch.setattr(R, "rtti_name", fake); R._layout_cache.clear(); R._freecam_cache.clear(); R._gc_scan.clear()
    c, reads = _bulk_client(bytes(buf))
    layout, why = run(R.resolve_camera_layout(c))
    assert layout == {"elastic_camera_controller": el, "free_camera_controller": fr,
                      "selected_camera_controller": sel, "is_freecam": flag}, why
    assert reads[0] == (BASE, R.CAM_SCAN_SIZE) and len(reads) == 1             # single bulk read
    assert sorted(calls) == sorted(set(calls)) and len(calls) == 3              # RTTI once per unique pointer
    assert [h[0] for h in R.gc_hits(R._gc_scan[7001], R.DUEL_ROOT_KEYS)] == [0x15000]


def test_bulk_read_falls_back_to_chunks():
    buf = bytes(0x10000)
    c, reads = _bulk_client(buf)
    blob = run(R._read_blob(c.game_client, BASE, R.CAM_SCAN_SIZE))
    assert len(blob) == R.CAM_SCAN_SIZE and reads[0][1] == R.CAM_SCAN_SIZE and reads[1][1] == 0x4000


def test_duel_roots_from_gameclient_feed_duel_fallback(monkeypatch):
    buf = bytearray(R.CAM_SCAN_SIZE); struct.pack_into("<Q", buf, 0x14210, 0x70_0000)
    async def rt(hh, a): return "class ClientDuel" if a == 0x70_0000 else ""
    monkeypatch.setattr(R, "rtti_name", rt); R._gc_scan.clear(); R._duel_cache.clear()
    c, _ = _bulk_client(bytes(buf))
    async def rq(hh, addr): return struct.unpack("<Q", bytes(buf[addr - BASE:addr - BASE + 8]))[0]
    monkeypatch.setattr(R, "_read_u64", rq)
    async def gid(): return 77
    c.client_object = types.SimpleNamespace(global_id_full=gid)
    async def fdm(hh, root, g, budget=250): return root if root == 0x70_0000 and g == 77 else 0
    monkeypatch.setattr(R, "find_duel_via_manager", fdm)
    assert run(R.duel_fallback(c, 0)) == 0x70_0000


# ---------------------------------------------------------------- zero-lag combat UI (IT tree)
class _Node:
    def __init__(self, name, vis=True, kids=()):
        self._n, self.vis, self.kids, self.reads = name, vis, list(kids), 0
    async def name(self): self.reads += 1; return self._n
    async def is_visible(self): self.reads += 1; return self.vis
    async def children(self): return self.kids
    async def get_child_by_name(self, n):
        for k in self.kids:
            if k._n == n: return k
        raise ValueError(n)
    async def get_windows_with_name(self, n): raise AssertionError("full RootWindow scan")


def _it_tree():
    hand = _Node("Hand", True, [_Node(f"Card{i}") for i in range(1, 7)])
    ss = _Node("SpellSelection", True, [_Node("ActionButtons", True, [_Node("Focus"), _Node("Flee"), _Node("Draw")]), hand])
    pp = _Node("PlanningPhaseSubWindow", True, [_Node("PlanningTimer"), ss, _Node("WaitingForOthers", False), _Node("PassWindow", False)])
    root = _Node("Root", True, [_Node("WorldView", True, [_Node("PlanningPhase", True, [_Node("Alignment", True, [pp])])])])
    return root, pp, ss


def _ui_client(root, pid=9100):
    return types.SimpleNamespace(root_window=root, hook_handler=types.SimpleNamespace(process=types.SimpleNamespace(process_id=pid)))


def test_ui_fast_path_caches_node_and_never_scans_root():
    root, pp, ss = _it_tree()
    R._ui_nodes.clear()
    c = _ui_client(root)
    assert run(R.ui_combat_fast(c, 100.0)) is True            # direct branch found
    before = pp.reads
    for t in (100.1, 100.2, 100.3):
        assert run(R.ui_combat_fast(c, t)) is True
    assert pp.reads - before == 6                              # name + is_visible per tick, nothing else
    pp.vis = False
    assert run(R.ui_combat_fast(c, 100.4)) is False            # combat over


def test_ui_fast_path_rate_limits_search_and_bfs_finds_node():
    root = _Node("Root", True, [_Node("Other", True, [_Node("Deep", True, [_Node("SpellSelection", True)])])])
    R._ui_nodes.clear()
    c = _ui_client(root, 9101)
    assert run(R.ui_combat_fast(c, 50.0)) is True              # BFS fallback (no direct path)
    root2 = _Node("Root", True, [])
    c2 = _ui_client(root2, 9102)
    assert run(R.ui_combat_fast(c2, 50.0)) is False
    root2.kids.append(_Node("PlanningPhaseSubWindow", True))
    assert run(R.ui_combat_fast(c2, 51.0)) is False            # < 2 s since the last search: no new walk
    assert run(R.ui_combat_fast(c2, 52.1)) is True


def test_in_battle_true_from_it_ui_without_duel(monkeypatch):
    async def rt(hh, a): return ""
    monkeypatch.setattr(R, "rtti_name", rt); R._ui_cache.clear(); R._ui_nodes.clear()
    root, pp, ss = _it_tree()
    c = _fake_battle_client(duel_base=0, rtti_map=None)
    c.root_window = root
    c.hook_handler = types.SimpleNamespace(process=types.SimpleNamespace(process_id=9103))
    assert run(c.in_battle()) is True


def test_it_hand_cards_and_buttons_present_in_fixture_tree():
    _, pp, ss = _it_tree()
    hand = run(ss.get_child_by_name("Hand"))
    assert [run(k.name()) for k in hand.kids] == [f"Card{i}" for i in range(1, 7)]
    assert [run(k.name()) for k in run(ss.get_child_by_name("ActionButtons")).kids] == ["Focus", "Flee", "Draw"]
