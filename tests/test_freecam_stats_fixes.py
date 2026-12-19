"""Freecam (GUI switch + F1, no silent return), IT camera-switch shellcode vs the real IT bytes, Stats during a
duel already in progress, Combat started while already in battle."""
import asyncio
import re
import struct
import types

import pytest
from loguru import logger

from src.freecam_ctl import FreecamController

run = asyncio.run


# ------------------------------------------------------------------ helpers
@pytest.fixture
def log():
    lines = []
    hid = logger.add(lambda m: lines.append(str(m)), level="DEBUG", format="{level}|{message}")
    yield lines
    logger.remove(hid)


class FC:
    def __init__(self, title, fg=False):
        self.title, self.is_foreground = title, fg


def make(clients, *, focused=None, state=(False, False, False), enable_ok=True, enable_delay=0.0, **kw):
    calls, gui = [], []
    foc = {"c": focused}

    async def free_state(c):
        if isinstance(state, Exception):
            raise state
        return state

    async def enable(c):
        await asyncio.sleep(enable_delay)
        calls.append(("on", c.title))
        return enable_ok

    async def disable(c):
        calls.append(("off", c.title))

    ctl = FreecamController(clients=lambda: clients, focused=lambda: foc["c"], free_state=free_state,
                            enable=enable, disable=disable, notify=gui.append, **kw)
    return ctl, calls, gui, foc


# ------------------------------------------------------------------ Bug 1: freecam toggle chain
def test_gui_click_with_erebus_focused_uses_last_active_client(log):
    a, b = FC("Erebus-1"), FC("Erebus-2")

    async def go():
        ctl, calls, gui, foc = make([a, b], focused=b)
        ctl.note_active()                                  # Wizard101 #2 had the focus ...
        foc["c"] = None                                    # ... then the user clicked the erebus window
        assert await ctl.toggle("gui") is True
        assert calls == [("on", "Erebus-2")] and gui == [True] and ctl.on
        assert await ctl.toggle("gui") is False            # second click = OFF (no double toggle)
        assert calls[-1] == ("off", "Erebus-2") and gui == [True, False] and not ctl.on
        ctl._follow_task and ctl._follow_task.cancel()
    run(go())
    text = "\n".join(log)
    assert "[freecam] toggle requested (client=Erebus-2, current_on=False" in text
    assert "[freecam] toggle requested (client=Erebus-2, current_on=True" in text
    assert "[freecam] ON on Erebus-2" in text and "[freecam] OFF on Erebus-2" in text


def test_hotkey_without_any_focus_history_falls_back_to_first_client(log):
    a, b = FC("one"), FC("two")

    async def go():
        ctl, calls, gui, _ = make([a, b])
        assert await ctl.toggle("hotkey") is True
        assert calls == [("on", "one")] and gui == [True]
        await ctl.toggle("hotkey")
    run(go())
    assert any("source=hotkey" in l for l in log)


def test_focused_client_wins_over_history():
    a, b = FC("a"), FC("b")
    ctl, *_ = make([a, b], focused=b)
    ctl.last_active = a
    assert ctl.resolve_target() is b
    ctl2, *_ = make([a, b])
    ctl2.last_active = FC("gone")                          # stale (client closed) -> first hooked
    assert ctl2.resolve_target() is a


def test_no_clients_is_logged_not_silent(log):
    async def go():
        ctl, calls, gui, _ = make([])
        assert await ctl.toggle("gui") is False
        assert calls == [] and gui == [False]
    run(go())
    assert any("toggle requested (client=None" in l for l in log) and any("no hooked Wizard101 client" in l for l in log)


def test_blocked_and_failed_enable_resync_the_switch(log):
    async def go():
        ctl, calls, gui, _ = make([FC("a")], state=(True, False, False))
        assert await ctl.toggle() is False and gui == [False] and calls == []
        ctl, calls, gui, _ = make([FC("a")], state=(False, False, True))
        assert await ctl.toggle() is False and calls == []
        ctl, calls, gui, _ = make([FC("a")], enable_ok=False)
        assert await ctl.toggle() is False and gui == [False] and calls == [("on", "a"), ("off", "a")]
        ctl, calls, gui, _ = make([FC("a")], state=RuntimeError("boom"))     # failed state read counts as free
        assert await ctl.toggle() is True and ctl.on
        ctl._follow_task.cancel()
    run(go())
    text = "\n".join(log)
    assert "[freecam] blocked on a: loading=True combat=False dialogue=False" in text
    assert "could not enable on a" in text and "state check on a failed" in text


def test_hang_times_out_and_enable_exception_is_logged(log):
    async def go():
        ctl, calls, gui, _ = make([FC("a")], enable_delay=5, enable_timeout=0.05)
        assert await ctl.toggle() is False and gui == [False]
    run(go())
    assert any("timed out" in l for l in log)

    async def boom(c):
        raise RuntimeError("bad write")

    async def go2():
        gui = []
        ctl = FreecamController(clients=lambda: [FC("a")], focused=lambda: None, free_state=lambda c: asyncio.sleep(0, (False,) * 3),
                                enable=boom, disable=boom, notify=gui.append)
        assert await ctl.toggle() is False and gui == [False]
    run(go2())
    assert any("ERROR" in l and "enable on a failed" in l for l in log)


def test_concurrent_toggles_do_not_double_toggle(log):
    async def go():
        ctl, calls, gui, _ = make([FC("a")], enable_delay=0.05)
        r = await asyncio.gather(ctl.toggle(), ctl.toggle())
        assert ctl.on and calls == [("on", "a")] and gui.count(True) >= 1 and gui[-1] is True
        ctl._follow_task.cancel()
        assert r[0] is True
    run(go())
    assert any("toggle ignored" in l for l in log)


def test_follow_moves_freecam_to_the_newly_focused_client():
    a, b = FC("a"), FC("b")

    async def go():
        ctl, calls, gui, foc = make([a, b], focused=a)
        await ctl.toggle()
        foc["c"] = b
        await asyncio.sleep(0.4)
        assert ("off", "a") in calls and ("on", "b") in calls and ctl.client is b
        await ctl.toggle()
    run(go())


def test_backend_wires_gui_click_through_a_task_and_the_controller():
    src = open("erebus.py", encoding="utf-8").read()
    assert "freecam_ctl.note_active()" in src
    assert "create_task(toggle_freecam_hotkey(source=\"gui\"))" in src          # GUI click never blocks the command loop
    assert "_stats_holder" in src and "_serve_stats_guarded" in src            # Stats runs single-flight in its own task


def test_blocked_log_format_kept():
    assert "[freecam] blocked on {target.title}: loading={loading} combat={combat} dialogue={dialogue}" in \
        open("src/freecam_ctl.py", encoding="utf-8").read()


# ------------------------------------------------------------------ IT camera switch shellcode
# bytes of the real switch function in WizardGraphicalClient.exe (IT) from `mov rdi,[rbx+0x22300]` (RVA 0x1A0EC80)
IT_SWITCH_FN = bytes.fromhex(
    "488bbb00230200488b93e0220200488b0341b801000000488bcb483bfa7511488b93d0220200ff909804000032c0eb08ff9098040000"
    "b001888318230200488b0733d2488bcfff5070488b8b00230200488b01b201ff507033c048894424")


def _scan(pattern, data, idx):
    ms = list(re.finditer(pattern, data, re.S))
    assert len(ms) == 1
    return struct.unpack_from("<I", data, ms[0].start() + idx)[0]


def test_it_patterns_resolve_the_real_it_offsets():
    from src.erebus_core.memory.memory_objects.game_client import IT_CAMERA_PATTERNS, US_SET_CAMERA_VFN
    want = {"elastic_camera_controller": 0x222D0, "free_camera_controller": 0x222E0,
            "selected_camera_controller": 0x22300, "is_freecam": 0x22318, "set_camera_vfn": 0x498}
    for name, off in want.items():
        pat, idx = IT_CAMERA_PATTERNS[name]
        assert _scan(pat, IT_SWITCH_FN, idx) == off, name
    assert US_SET_CAMERA_VFN == 0x478 and want["set_camera_vfn"] != US_SET_CAMERA_VFN


def test_shellcode_mirrors_the_it_function():
    from src.erebus_core.client import build_switch_camera_shellcode as build
    G, N, O = 0x1111_2222_3333_4444, 0x5555_6666_7777_8888, 0x9999_AAAA_BBBB_CCCC
    sc = build(G, N, O, 0x498)
    q = lambda v: struct.pack("<Q", v)
    # entry rsp = 8 (mod 16); 5 pushes -> aligned; sub 0x20 = shadow space, still aligned
    assert sc.startswith(b"\x50\x51\x52\x41\x50\x41\x51" b"\x48\x83\xEC\x20")
    assert sc.endswith(b"\x48\x83\xC4\x20" b"\x41\x59\x41\x58\x5A\x59\x58" b"\xC3")
    # set_camera(rcx=client, rdx=new, r8=1) through [[client]+0x498] -- same registers/slot as the game's own call
    i = sc.index(b"\x48\xB9" + q(G))
    assert sc[i:].startswith(b"\x48\xB9" + q(G) + b"\x48\xBA" + q(N) + b"\x49\xC7\xC0\x01\x00\x00\x00"
                             b"\x48\x8B\x01\x48\x8B\x80" + struct.pack("<I", 0x498))
    assert struct.pack("<I", 0x498) in IT_SWITCH_FN and b"\x48\x8B\x80\x78\x04\x00\x00" not in sc
    # register_input_handlers: [[cam]+0x70](cam, active) -- old (0) first, then new (1), as the game does
    old_call = sc.index(b"\x48\xB9" + q(O))
    new_call = sc.index(b"\x48\xB9" + q(N), old_call)
    assert old_call < new_call
    assert b"\x48\x8B\x40\x70\x48\xC7\xC2\x00\x00\x00\x00\xFF\xD0" in sc[old_call:new_call]
    assert b"\x48\x8B\x40\x70\x48\xC7\xC2\x01\x00\x00\x00\xFF\xD0" in sc[new_call:]
    assert b"\xff\x50\x70" in IT_SWITCH_FN                                       # game: call [rax+0x70]
    assert sc.count(b"\xFF\xD0") == 3
    assert q(G) in sc and q(N) in sc and q(O) in sc


def test_no_us_camera_offsets_hardcoded_outside_guarded_fallbacks():
    """US offsets may only appear as the AOB fallback (rejected by freecam_preflight on IT) -- never in the switch code."""
    import inspect
    from src.erebus_core import client as cl
    src = inspect.getsource(cl.build_switch_camera_shellcode) + inspect.getsource(cl.Client._switch_camera)
    for bad in ("0x222C8", "0x222D8", "0x22310", "0x478", "0x498"):
        assert bad not in src.replace("(US build: set_camera_vfn 0x478, IT build: 0x498.)", "")


def test_preflight_refuses_us_set_camera_slot_on_it():
    from src.erebus_core.memory import resolve as R
    src = open(R.__file__, encoding="utf-8").read()
    assert "refusing the US 0x478 fallback" in src


# ------------------------------------------------------------------ Bug 2: Stats on a duel already in progress
class _P:
    def __init__(self, i, team, player, broken=()):
        self.i, self.team, self.player, self.broken = i, team, player, broken

    def _chk(self, what):
        if what in self.broken:
            raise ValueError(f"IT layout: {what}")

    async def original_team(self): self._chk("original_team"); return self.team
    async def team_id(self): self._chk("team_id"); return self.team
    async def is_player(self): return self.player
    async def primary_magic_school_id(self): self._chk("school"); return 2343174
    async def template_id_full(self): self._chk("template"); return 100 + self.i
    async def fetch_npc_behavior_template(self): return None
    async def max_player_health(self): return 500


class _S:
    async def dmg_reduce_percent(self): raise ValueError("stats")
    dmg_reduce_percent_all = dmg_bonus_percent = dmg_bonus_percent_all = ap_bonus_percent = ap_bonus_percent_all = \
        critical_hit_rating_by_school = critical_hit_rating_all = block_rating_by_school = block_rating_all = dmg_reduce_percent


class _M:
    def __init__(self, i, team, player, broken=()):
        self.i, self.p = i, _P(i, team, player, broken)
        self.broken = broken

    async def get_participant(self): return self.p
    async def get_stats(self): return _S()
    async def is_client(self): raise ValueError("Couldn't find client's CombatMember")
    async def owner_id(self): return 1000 + self.i
    async def name(self):
        if "name" in self.broken:
            raise ValueError("name window")
        return f"M{self.i}"
    async def power_pips(self): return 1
    async def normal_pips(self): return 3
    async def shadow_pips(self): return 0
    async def health(self): return 100
    async def max_health(self): raise ValueError("max hp")
    async def is_stunned(self): return False


class _Combat:
    def __init__(self, members): self.members = members
    async def get_members(self): return self.members


def _stats_env(monkeypatch, members):
    import src.stat_viewer as sv
    monkeypatch.setattr(sv, "CombatHandler", lambda c: _Combat(members))

    async def dmg(*a, **k): return 1234

    async def etype(m): return "Player"

    async def mast(m): return ["Fire"]
    monkeypatch.setattr(sv, "base_damage_calculation_from_id", dmg)
    monkeypatch.setattr(sv, "enemy_type_str", etype)
    monkeypatch.setattr(sv, "get_str_masteries", mast)
    sv._tracked_allies.clear(); sv._tracked_enemies.clear()

    async def resolver(): return None
    return types.SimpleNamespace(title="c", duel=types.SimpleNamespace(combat_resolver=resolver))


def test_stats_populates_a_seven_member_duel_even_when_it_secondary_reads_fail(monkeypatch):
    import src.stat_viewer as sv
    members = [_M(i, 0 if i < 4 else 1, i == 0, broken=("original_team", "school", "name") if i in (2, 5) else ())
               for i in range(7)]
    client = _stats_env(monkeypatch, members)
    res = run(sv.total_stats(client, 1, 1, None, "x", False, False))
    assert res is not None                                              # -> Stats page leaves "not currently in combat"
    stat_lines, ally_names, enemy_names, ai, ei, school, slot_info = res
    assert len(ally_names) == 4 and len(enemy_names) == 3
    assert len(slot_info) == 7 and {k[0] for k in slot_info} == {"ally", "enemy"}
    assert all(not v["is_dead"] for v in slot_info.values())
    assert any(l["key"] == "health" for l in stat_lines)                # selected member rows still produced
    assert "M0" in ally_names and "Ally 3" in ally_names                # unreadable name -> placeholder, slot kept


def test_stats_never_recurses_forever(monkeypatch):
    import src.stat_viewer as sv
    client = _stats_env(monkeypatch, [])

    class Boom:
        async def get_members(self): raise ValueError("windows gone")
    monkeypatch.setattr(sv, "CombatHandler", lambda c: Boom())
    assert run(asyncio.wait_for(sv.total_stats(client, 1, 1, None, None, False, False), 10)) is None


def test_stats_message_is_cleared_by_member_counts():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication
    from src.gui.widgets import DuelCircleWidget
    QApplication.instance() or QApplication([])
    d = DuelCircleWidget()
    d.set_status_message("The selected client is not currently in combat.")
    d.set_enemy_count(3); d.set_ally_count(4)
    assert (d._enemy_count, d._ally_count) == (3, 4)                    # paint skips the message when counts > 0


# ------------------------------------------------------------------ Combat switched on while already in battle
def test_combat_starts_immediately_when_already_in_battle(log):
    from src.combat_supervisor import supervise_combat
    started = []

    class Duel:
        async def duel_phase(self): return types.SimpleNamespace(name="planning")
        async def read_base_address(self): return 0x1234

    class Cl:
        title = "Player2"
        duel = Duel()
        in_combat = True
        async def in_battle(self): return True

    class Battle:
        async def handle_combat(self): started.append(1)

    async def go():
        done = lambda: bool(started)
        await asyncio.wait_for(supervise_combat(Cl(), lambda c: True, lambda: False, lambda c: Battle(), poll=30.0,
                                                stop_after=done, is_enabled=lambda: True), 2)      # poll=30 s: only the immediate first check can fire
    run(go())
    assert started == [1]
    assert any("[combat] Player2: battle started (duel=0x1234, phase=planning)" in l for l in log)


def test_freecam_allowed_during_combat_on_and_off(log):
    async def go():
        ctl, calls, gui, _ = make([FC("a")], state=(False, True, False))
        assert await ctl.toggle("gui") is True and ctl.on and gui[-1] is True and calls == [("on", "a")]
        assert await ctl.toggle("hotkey") is False and not ctl.on and ("off", "a") in calls
    run(go())
    assert not any("blocked" in l for l in log)
