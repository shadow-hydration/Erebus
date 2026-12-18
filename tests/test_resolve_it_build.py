"""Offset-shift resilience (Wizard101 IT): RTTI/pointer validation, garbage-free Position/Orientation, Stats gating."""
import asyncio
import struct
import types

import pytest

from src.erebus_core.memory import resolve as R


def run(c):
    return asyncio.run(c)


class Mem:
    """Fake process memory + hook handler (pymem-like `process.read_bytes`)."""
    def __init__(self):
        self.m = bytearray(0x40000)
        outer = self

        class _Proc:
            process_id = 900 + id(outer) % 1000

            def read_bytes(self, addr, n):
                if addr < 0 or addr + n > len(outer.m):
                    raise ValueError("unreadable")
                return bytes(outer.m[addr:addr + n])
        self.process = _Proc()

    def put(self, addr, data):
        self.m[addr:addr + len(data)] = data


def _obj(mem, base):
    from src.erebus_core.memory.memory_object import DynamicMemoryObject
    return DynamicMemoryObject(mem, base)


# ---------------------------------------------------------------- sanity helpers
def test_pointer_range():
    assert not R.valid_ptr(0) and not R.valid_ptr(0x10000) and not R.valid_ptr(0x8000_0000_0000)
    assert R.valid_ptr(0x10001) and R.valid_ptr(0x7FFF_FFFF_FFFE)


def test_garbage_floats_become_dash():
    assert R.fmt_coord(70062188654628517707776.0) == R.DASH
    assert R.fmt_coord(810849536.0) == R.DASH
    assert R.fmt_coord(float("nan")) == R.DASH and R.fmt_coord(float("inf")) == R.DASH
    assert R.fmt_coord(1.5e-30) == R.DASH               # reinterpreted int, not a coordinate
    assert R.fmt_coord(-1234.56789) == "-1234.568" and R.fmt_coord(0.0) == "0.000"
    assert R.fmt_triple((1, 2, 3)) == "1.000, 2.000, 3.000"
    assert R.fmt_triple((1, 7e22, 3)) == f"{R.DASH}, {R.DASH}, {R.DASH}"      # one bad axis hides the whole triple
    assert "e" not in R.fmt_triple((8.1e8, 1, 1)).lower().replace("—", "")


# ---------------------------------------------------------------- position / orientation scan
def test_position_default_offset_ok():
    mem = Mem(); mem.put(0x1000 + 88, struct.pack("<3f", 10, 20, 30))
    off, t = run(R.resolve_vec3(_obj(mem, 0x1000), "t_pos_ok", 88))
    assert off == 88 and t == (10.0, 20.0, 30.0)


def test_position_shifted_offset_found_and_garbage_default_ignored():
    mem = Mem()
    mem.put(0x1000 + 88, struct.pack("<3f", 7e22, 8.1e8, 1e30))               # what the US offset reads on IT
    mem.put(0x1000 + 112, struct.pack("<3f", -512.25, 99.5, 1234.0))          # real position, shifted +24
    off, t = run(R.resolve_vec3(_obj(mem, 0x1000), "t_pos_shift", 88))
    assert off == 112 and t == (-512.25, 99.5, 1234.0)


def test_orientation_follows_position_and_nothing_found_returns_default():
    mem = Mem()
    mem.put(0x2000 + 112, struct.pack("<3f", 1, 2, 3)); mem.put(0x2000 + 124, struct.pack("<3f", 0.1, 0.0, 3.14))
    p_off, _ = run(R.resolve_vec3(_obj(mem, 0x2000), "t_o_pos", 88))
    o_off, o = run(R.resolve_vec3(_obj(mem, 0x2000), "t_o_ori", 100, limit=R.ANGLE_LIMIT, after=p_off + 12))
    assert (p_off, o_off) == (112, 124) and o[2] == pytest.approx(3.14, rel=1e-5)
    empty = Mem()
    off, t = run(R.resolve_vec3(_obj(empty, 0x1000), "t_none", 88))
    assert off == 88 and t == (0.0, 0.0, 0.0)


# ---------------------------------------------------------------- Duel / CombatParticipant structural scan
def _duel_mem(vec_off, rtti):
    mem = Mem()
    base, begin = 0x13000, 0x15000
    mem.put(base + vec_off, struct.pack("<QQQ", begin, begin + 32, begin + 32))
    for i, obj in enumerate((0x16000, 0x16100)):
        mem.put(begin + 16 * i, struct.pack("<QQ", obj, 0x17000))
    names = {0x16000: rtti, 0x16100: rtti}
    return mem, base, names


@pytest.fixture
def fake_rtti(monkeypatch):
    holder = {}

    async def fake(hh, addr):
        return holder.get("names", {}).get(addr, "")
    monkeypatch.setattr(R, "rtti_name", fake)
    return holder


def test_participant_vector_found_at_default(fake_rtti):
    mem, base, fake_rtti["names"] = _duel_mem(80, "ClientCombatParticipant")
    off, ptrs = run(R.find_participant_vector(mem, base))
    assert off == 80 and ptrs == [0x16000, 0x16100]


def test_participant_vector_found_when_shifted(fake_rtti):
    mem, base, fake_rtti["names"] = _duel_mem(104, "CombatParticipant")
    off, ptrs = run(R.find_participant_vector(mem, base))
    assert off == 104 and len(ptrs) == 2


def test_participant_vector_rejected_without_matching_rtti(fake_rtti):
    mem, base, fake_rtti["names"] = _duel_mem(80, "SomethingElse")
    assert run(R.find_participant_vector(mem, base)) is None


def test_duel_name_filters():
    assert R.is_duel_name("Duel") and R.is_duel_name("ClientDuel")
    assert not R.is_duel_name("ClientDuelManager") and not R.is_duel_name("") and not R.is_duel_name("Player")
    assert R.is_participant_name("CombatParticipant") and not R.is_participant_name("CombatMember")


# ---------------------------------------------------------------- in_battle / Stats gating
class _Duel:
    def __init__(self, base, phase_exc=False):
        self.base, self.phase_exc = base, phase_exc

    async def read_base_address(self):
        return self.base

    async def duel_phase(self):
        from src.erebus_core.errors import MemoryReadError
        from src.erebus_core.memory.memory_objects.enums import DuelPhase
        if self.phase_exc:
            raise MemoryReadError("shifted")
        return DuelPhase.ended


def _client(base=0, windows=None, phase_exc=True):
    from src.erebus_core.client import Client
    c = Client.__new__(Client)
    c.duel = _Duel(base, phase_exc)
    c.hook_handler = types.SimpleNamespace(process=types.SimpleNamespace(process_id=4242 + base % 7 + len(windows or [])))

    class W:
        async def is_visible(self): return True

    class Root:
        async def get_windows_with_name(self, n):
            return [W() for _ in (windows or [])] if n == "CombatantControl" else []
    c.root_window = Root()
    return c


@pytest.fixture(autouse=True)
def _no_ttl(monkeypatch):
    R._ui_cache.clear()
    monkeypatch.setattr(R, "_pid", lambda hh: id(hh))


def test_in_battle_false_when_nothing_validates(fake_rtti):
    assert run(_client().in_battle()) is False


def test_in_battle_true_from_validated_duel_object_despite_bad_phase_offset(fake_rtti):
    fake_rtti["names"] = {0x19000: "Duel"}
    assert run(_client(base=0x19000).in_battle()) is True


def test_in_battle_rejects_pointer_with_wrong_rtti(fake_rtti):
    fake_rtti["names"] = {0x19000: "Player"}
    assert run(_client(base=0x19000).in_battle()) is False


def test_visible_combatant_control_is_combat_evidence_on_the_hot_path(fake_rtti):
    R._cc_nodes.clear()
    assert run(_client(windows=["a", "b"]).in_battle()) is True             # evidence #2: CombatantControl visible
    R._ui_cache.clear(); R._cc_nodes.clear()
    assert run(_client(windows=[]).in_battle()) is False                    # none: never a false positive
