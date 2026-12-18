"""v1.1.0: IT freecam guard (ancestor visibility, per-client state), is_loading/dialogue, duel map+list walk,
Combat on Card1..Card6, bounded hook wait."""
import asyncio
import struct
import types

import pytest

from src.erebus_core.memory import resolve as R
from src.erebus_core.memory.memory_object import DynamicMemoryObject

run = asyncio.run


class Win:
    def __init__(self, name, visible=True, parent=None, kids=()):
        self._n, self.vis, self._p, self.kids = name, visible, parent, list(kids)
        for k in self.kids:
            k._p = self

    async def name(self): return self._n
    async def is_visible(self): return self.vis
    async def parent(self): return self._p
    async def children(self): return self.kids
    async def get_child_by_name(self, n):
        for k in self.kids:
            if k._n == n:
                return k
        raise ValueError(n)
    async def get_windows_with_name(self, n):
        return [k for k in self.kids if k._n == n]


def _tree(planning_visible=True, sub_visible=True):
    sub = Win("PlanningPhaseSubWindow", sub_visible)
    align = Win("Alignment", True, kids=[sub])
    planning = Win("PlanningPhase", planning_visible, kids=[align])
    world = Win("WorldView", True, kids=[planning])
    root = Win("Root", True, kids=[world])
    return root, sub


# ---------------------------------------------------------------- freecam false positive
def test_effective_visible_hidden_ancestor():
    _root, sub = _tree(planning_visible=False)
    assert sub.vis is True
    assert run(R.effective_visible(sub)) is False
    _root, sub = _tree(planning_visible=True)
    assert run(R.effective_visible(sub)) is True


def test_ui_combat_fast_false_when_ancestor_hidden():
    R._ui_nodes.clear()
    root, _sub = _tree(planning_visible=False)
    client = types.SimpleNamespace(root_window=root, hook_handler=types.SimpleNamespace(process=types.SimpleNamespace(process_id=7001)))
    assert run(R.ui_combat_fast(client, now=100.0)) is False
    R._ui_nodes.clear()
    root, _sub = _tree(planning_visible=True)
    client.root_window = root
    assert run(R.ui_combat_fast(client, now=100.0)) is True


def _stub_state(monkeypatch, states):
    import src.utils as U

    async def fs(c): return states[c.title]
    monkeypatch.setattr(U, "free_state", fs)
    return U


def test_is_free_only_for_target_client(monkeypatch):
    U = _stub_state(monkeypatch, {"c1": (False, False, False), "c2": (True, False, False)})
    c1, c2 = types.SimpleNamespace(title="c1"), types.SimpleNamespace(title="c2")
    assert run(U.is_free(c1)) is True          # client 2 loading never blocks client 1
    assert run(U.is_free(c2)) is False


def test_free_state_reads_each_probe_independently():
    import src.utils as U

    async def boom(): raise RuntimeError("x")
    async def yes(): return True
    async def no(): return False
    c = types.SimpleNamespace(is_loading=boom, in_battle=no)
    assert run(U.free_state(c)) == (False, False, False)     # failed read counts as False, others still read
    c = types.SimpleNamespace(is_loading=no, in_battle=yes)
    assert run(U.free_state(c))[:2] == (False, True)


def test_freecam_log_lists_every_boolean():
    src = open("src/freecam_ctl.py", encoding="utf-8").read()
    assert "[freecam] blocked on {target.title}: loading={loading} combat={combat} dialogue={dialogue}" in src


# ---------------------------------------------------------------- is_loading / dialogue IT
def _loading_client(transition_vis=None, parent_vis=True, pageflip_vis=None):
    from src.erebus_core.client import Client
    c = Client.__new__(Client)
    kids = []
    if transition_vis is not None:
        kids.append(Win("TransitionWindow", transition_vis))
    world = Win("WorldView", parent_vis, kids=kids)
    pf = [Win("PageFlip", pageflip_vis)] if pageflip_vis is not None else []
    c.root_window = Win("Root", True, kids=[world] + pf)
    async def gw(): return world
    c.get_world_view_window = gw
    return c


def test_is_loading_no_false_positive_with_hidden_transition():
    assert run(_loading_client().is_loading()) is False
    assert run(_loading_client(transition_vis=False).is_loading()) is False
    assert run(_loading_client(transition_vis=True, parent_vis=False).is_loading()) is False
    assert run(_loading_client(pageflip_vis=False).is_loading()) is False


def test_is_loading_true_when_really_visible():
    ok, why = run(_loading_client(transition_vis=True).is_loading_detail())
    assert ok and "TransitionWindow" in why
    assert run(_loading_client(pageflip_vis=True).is_loading()) is True


def test_dialogue_path_requires_visible_ancestors():
    import src.utils as U
    from src.paths import advance_dialog_path
    btn = Win("btnRight", True)
    dlg = Win("wndDialogMain", False, kids=[btn])
    root = Win("Root", True, kids=[Win("WorldView", True, kids=[dlg])])
    c = types.SimpleNamespace(root_window=root)
    assert run(U.is_visible_by_path(c, advance_dialog_path)) is False
    dlg.vis = True
    assert run(U.is_visible_by_path(c, advance_dialog_path)) is True


# ---------------------------------------------------------------- duel map + list
def _read(mem, addr, n):
    for base, blob in mem.items():
        if base <= addr < base + max(len(blob), 0x400):
            return blob[addr - base:addr - base + n].ljust(n, b"\0")
    raise KeyError(hex(addr))


def test_duel_resolved_through_map_and_list(monkeypatch):
    HH = types.SimpleNamespace(process=None)
    GID = 0x1122334455667788
    mgr, head, root, duel = 0x5000_0000, 0x6000_0000, 0x6100_0000, 0x7000_0000
    lhead, lnode, part = 0x6200_0000, 0x6300_0000, 0x8000_0000
    mem = {
        mgr: struct.pack("<QQQQQQQ", 0, head, 1, 0, 0, lhead, 1).ljust(0x40, b"\0"),
        head: struct.pack("<QQ", 0, root).ljust(0x38, b"\0"),
        root: (struct.pack("<QQQ", head, head, head) + b"\0\0\0\0\0\0\0\0" + struct.pack("<QQ", 5, duel)).ljust(0x38, b"\0"),
        lhead: struct.pack("<QQ", lnode, lnode),
        lnode: struct.pack("<QQQ", lhead, lhead, duel).ljust(0x28, b"\0"),
        part: struct.pack("<Q", GID).ljust(0x180, b"\0"),
    }
    # node: left +0, parent +8, right +0x10, isnil byte +0x19 = 0, key +0x20, value ptr +0x28
    raw = bytearray(0x38); struct.pack_into("<QQQ", raw, 0, head, head, head); struct.pack_into("<QQ", raw, 0x20, 5, duel)
    mem[root] = bytes(raw)
    hraw = bytearray(0x38); struct.pack_into("<QQ", hraw, 0, root, root); hraw[0x19] = 1
    mem[head] = bytes(hraw)

    async def rb(self, addr, n): return _read(mem, addr, n)
    monkeypatch.setattr(DynamicMemoryObject, "read_bytes", rb)
    async def rt(hh, a): return "class ClientDuel" if a == duel else ""
    async def fpv(hh, d, default=80, span=0x200): return (0x50, [part])
    monkeypatch.setattr(R, "rtti_name", rt); monkeypatch.setattr(R, "find_participant_vector", fpv)
    assert run(R.walk_duel_map(HH, mgr)) == [duel]
    assert run(R.walk_duel_list(HH, mgr)) == [duel]
    assert run(R.duel_from_map(HH, mgr, GID)) == duel
    assert run(R.duel_from_map(HH, mgr, 0xDEAD)) == 0
    lay = run(R.manager_layout(HH, mgr))
    assert lay["map_head"] == head and lay["map_size"] == 1 and lay["list_head"] == lhead


def test_duel_found_through_list_only(monkeypatch):
    HH = types.SimpleNamespace(process=None)
    GID, mgr, lhead, lnode, duel, part = 0x99, 0x5000_0000, 0x6200_0000, 0x6300_0000, 0x7000_0000, 0x8000_0000
    mem = {mgr: bytes(0x40)[:0x28] + struct.pack("<QQ", lhead, 1),
           lhead: struct.pack("<Q", lnode), lnode: struct.pack("<QQQ", lhead, lhead, duel).ljust(0x28, b"\0"),
           part: struct.pack("<Q", GID).ljust(0x180, b"\0")}
    async def rb(self, addr, n): return _read(mem, addr, n)
    monkeypatch.setattr(DynamicMemoryObject, "read_bytes", rb)
    async def rt(hh, a): return "class Duel" if a == duel else ""
    async def fpv(hh, d, default=80, span=0x200): return (0x50, [part])
    monkeypatch.setattr(R, "rtti_name", rt); monkeypatch.setattr(R, "find_participant_vector", fpv)
    assert run(R.duel_from_map(HH, mgr, GID)) == duel


# ---------------------------------------------------------------- Combat on IT nodes
def test_combat_pass_and_confirm_survive_missing_nodes():
    from src.erebus_core.combat.handler import CombatHandler
    clicked = []

    class MH:
        async def click_window_with_name(self, n):
            if n in ("Focus", "Pass"):
                raise ValueError(n)
            clicked.append(n)

    h = CombatHandler.__new__(CombatHandler)
    root = Win("Root", True, kids=[Win("WorldView", True)])
    h.client = types.SimpleNamespace(root_window=root, mouse_handler=MH())
    run(h.pass_button())                                   # no DoneWindow, no Focus, no Pass: must not raise
    assert clicked == []


def test_it_cards_1_to_6_selected_by_type_not_by_name():
    src = open("src/erebus_core/combat/handler.py", encoding="utf-8").read()
    assert 'get_windows_with_type(\n            "SpellCheckBox"' in src or "get_windows_with_type(\"SpellCheckBox\")" in src
    for gone in ("Card7", "\"PassButton\"", "PlanningPhaseWindow\""):
        assert gone not in src


# ---------------------------------------------------------------- hook wait
def test_wait_hooks_ready_names_waiting_hook_and_times_out():
    from src.erebus_core.memory.handler import HookHandler
    h = HookHandler.__new__(HookHandler)
    h._base_addrs = {"player_struct": 0x1000, "player_stat_struct": 0x2000}
    h.process = types.SimpleNamespace(process_id=9384)
    async def rt(addr, prim): return 0 if addr == 0x1000 else 5
    h.read_typed = rt
    with pytest.raises(TimeoutError, match="PlayerHook"):
        run(h.wait_hooks_ready(timeout=0.2))
    async def rt2(addr, prim): return 5
    h.read_typed = rt2
    run(h.wait_hooks_ready(timeout=0.2))                   # all set: returns


def test_version_is_current():
    from src.version import APP_VERSION
    assert APP_VERSION == "1.1.1"
