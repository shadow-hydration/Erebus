"""Wizard101 IT combat: in_battle lifecycle (Idle -> planning -> execution -> ended), hand/buttons on the IT UI tree,
supervised runner that logs errors and keeps going."""
import asyncio
import types

import pytest

from src.erebus_core.memory import resolve as R
from src.erebus_core.memory import DuelPhase
from src.combat_supervisor import supervise_combat

run = asyncio.run


class Win:
    def __init__(self, name, visible=True, kids=(), typ="Window"):
        self._n, self.vis, self._p, self.kids, self.typ = name, visible, None, list(kids), typ
        for k in self.kids:
            k._p = self
    async def name(self): return self._n
    async def is_visible(self): return self.vis
    async def flags(self):
        from src.erebus_core.memory import WindowFlags
        return WindowFlags.visible if self.vis else WindowFlags(0)
    async def parent(self): return self._p
    async def children(self): return self.kids
    async def get_child_by_name(self, n):
        for k in self.kids:
            if k._n == n:
                return k
        raise ValueError(n)
    def _walk(self):
        for k in self.kids:
            yield k
            yield from k._walk()
    async def get_windows_with_name(self, n): return [w for w in self._walk() if w._n == n]
    async def get_windows_with_type(self, t): return [w for w in self._walk() if w.typ == t]


def it_tree(planning=True, circle=True):
    cards = [Win(f"Card{i}", True, typ="SpellCheckBox") for i in range(1, 7)]
    hand = Win("Hand", True, cards)
    buttons = Win("ActionButtons", True, [Win("Focus"), Win("Flee"), Win("Draw")])
    sel = Win("SpellSelection", True, [hand, buttons])
    sub = Win("PlanningPhaseSubWindow", True, [sel])
    pp = Win("PlanningPhase", planning, [Win("Alignment", True, [sub])])
    stray = Win("SpellBook", False, [Win("Spell1", True, typ="SpellCheckBox")])        # visible flag under a hidden window
    cc = Win("DuelCircle", True, [Win("CombatantControl", circle) for _ in range(2)])
    world = Win("WorldView", True, [pp, cc, stray])
    return Win("Root", True, [world]), cards


def client(root, phase_box, base_box, pid):
    from src.erebus_core.client import Client
    from src.erebus_core.errors import MemoryReadError
    c = Client.__new__(Client)
    async def ph():
        if phase_box[0] is None:
            raise MemoryReadError("x")
        return phase_box[0]
    async def base(): return base_box[0]
    c.duel = types.SimpleNamespace(duel_phase=ph, read_base_address=base)
    c.root_window = root
    c.hook_handler = types.SimpleNamespace(process=types.SimpleNamespace(process_id=pid))
    return c


def _reset():
    for d in (R._ui_cache, R._ui_nodes, R._cc_nodes):
        d.clear()


def test_in_battle_lifecycle_idle_planning_execution_ended(monkeypatch):
    _reset()
    async def rt(hh, a): return "class ClientDuel" if a == 0xD0E1 + 0x10000 else ""
    monkeypatch.setattr(R, "rtti_name", rt)
    root, _ = it_tree(planning=False, circle=False)       # out of combat: planning window hidden, no visible circle member
    phase, base = [DuelPhase.ended], [0]
    c = client(root, phase, base, 7701)
    assert run(c.in_battle()) is False                    # Idle: never a false positive (Freecam stays usable)
    base[0], phase[0] = 0xD0E1 + 0x10000, DuelPhase.planning
    assert run(c.in_battle()) is True                     # planning: duel evidence
    phase[0] = DuelPhase.execution
    assert run(c.in_battle()) is True
    phase[0] = DuelPhase.ended; base[0] = 0; _reset()
    assert run(c.in_battle()) is False                    # ended: back to False at once


def test_combatant_control_alone_proves_combat_and_hidden_ancestor_does_not():
    _reset()
    root, _ = it_tree(planning=False, circle=True)        # duel unresolved, PlanningPhase hidden, circle members visible
    c = client(root, [DuelPhase.ended], [0], 7702)
    assert run(c.in_battle()) is True
    _reset()
    root, _ = it_tree(planning=False, circle=False)
    c = client(root, [DuelPhase.ended], [0], 7703)
    assert run(c.in_battle()) is False


def test_hand_is_card1_to_card6_and_ignores_hidden_stray_cards():
    from src.erebus_core.combat.handler import CombatHandler
    root, cards = it_tree()
    h = CombatHandler.__new__(CombatHandler)
    h.client, h._spell_check_boxes = types.SimpleNamespace(root_window=root), None
    got = run(h.get_cards())
    assert len(got) == 6 and {run(x._spell_window.name()) for x in got} == {f"Card{i}" for i in range(1, 7)}


def test_pass_uses_focus_and_confirm_absent_does_not_raise():
    from src.erebus_core.combat.handler import CombatHandler
    root, _ = it_tree()
    clicked = []

    class MH:
        async def click_window_with_name(self, n): clicked.append(n)
    h = CombatHandler.__new__(CombatHandler)
    h.client = types.SimpleNamespace(root_window=root, mouse_handler=MH())
    run(h.pass_button())
    assert clicked == ["Focus"]


def test_langcode_files_fall_back_to_the_installed_locale():
    from src.erebus_core.file_readers.cache_handler import CacheHandler

    class Wad:
        def __init__(self, names): self._n = names
        async def names(self): return self._n
    ch = CacheHandler.__new__(CacheHandler)
    assert run(ch._get_all_lang_file_names(Wad(["Locale/it-IT/Spells.lang", "Locale/it-IT/Pets.lang", "x"]))) == \
        ["Locale/it-IT/Spells.lang", "Locale/it-IT/Pets.lang"]
    assert run(ch._get_all_lang_file_names(Wad(["Locale/it-IT/a", "Locale/en-US/b"]))) == ["Locale/en-US/b"]


# ---------------------------------------------------------------- supervised runner
class _FakeClient:
    title = "Player1"
    def __init__(self): self.battles = 0
    async def in_battle(self): return True
    duel = types.SimpleNamespace(duel_phase=lambda: _ph(), read_base_address=lambda: _base())


async def _ph(): return DuelPhase.planning
async def _base(): return 0x1234


def test_supervisor_logs_error_and_keeps_playing(caplog):
    from loguru import logger
    msgs = []
    sink = logger.add(lambda m: msgs.append(str(m)), level="INFO")
    c, state = _FakeClient(), {"n": 0}

    class Battle:
        def __init__(self, cl): pass
        async def handle_combat(self):
            state["n"] += 1
            if state["n"] == 1:
                raise RuntimeError("boom")

    try:
        run(supervise_combat(c, lambda _c: True, lambda: False, Battle, poll=0.01, retry=0.01, stop_after=lambda: state["n"] >= 2,
                            is_enabled=lambda: True))
    finally:
        logger.remove(sink)
    text = "".join(msgs)
    assert "battle started" in text and "error in combat loop" in text and "boom" in text and state["n"] == 2


def test_supervisor_respects_target_and_freecam():
    c, state = _FakeClient(), {"n": 0, "ticks": 0}

    class Battle:
        def __init__(self, cl): state["n"] += 1
        async def handle_combat(self): pass

    def stop():
        state["ticks"] += 1
        return state["ticks"] > 5
    run(supervise_combat(c, lambda _c: False, lambda: False, Battle, poll=0.001, stop_after=stop, is_enabled=lambda: True))
    state["ticks"] = 0
    run(supervise_combat(c, lambda _c: True, lambda: True, Battle, poll=0.001, stop_after=stop, is_enabled=lambda: True))
    assert state["n"] == 0
