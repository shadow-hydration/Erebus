"""Stats on the IT client: junk sub-object pointers (0x1, 0x200000000), participant resolution, no repeated log spam."""
import asyncio
import struct
from types import SimpleNamespace as NS

import pytest
from loguru import logger
from src.erebus_core.errors import MemoryInvalidated
from src.erebus_core.memory import resolve as R
from src.erebus_core.memory.memory_objects.combat_participant import CombatParticipant, _checked_ptr

from src import stat_viewer as sv

GOOD = 0x1F0000A000
JUNK = (0x0, 0x1, 0x200000000, 0x200000052)      # values seen in the IT logs (0x1+off, 0x200000000+off)


def run(coro):
    return asyncio.run(coro)


def test_valid_ptr_range():
    assert not sv.valid_ptr(0) and not sv.valid_ptr(1) and not sv.valid_ptr(0xFFFF) and not sv.valid_ptr(-5)
    assert not sv.valid_ptr(0x800000000000) and not sv.valid_ptr("x") and not sv.valid_ptr(None)
    assert sv.valid_ptr(0x10000) and sv.valid_ptr(GOOD) and sv.valid_ptr(0x7FFFFFFFFFFF)


def test_checked_ptr_rejects_small_values_but_keeps_null_semantics():
    assert _checked_ptr(0) is None
    assert _checked_ptr(GOOD) == GOOD
    for bad in (1, 0x50, 0xFFFF, 0x800000000000, -1):
        with pytest.raises(MemoryInvalidated):
            _checked_ptr(bad)


class _P(CombatParticipant):
    def __init__(self, value):
        self.value = value
        self.hook_handler = NS(process=NS(process_id=7))

    async def read_value_from_offset(self, off, prim):
        return self.value


@pytest.mark.parametrize("fn", ["pip_count", "game_stats", "hand", "play_deck", "saved_game_stats"])
def test_sub_object_pointer_0x1_is_invalid_not_dereferenced(fn):
    with pytest.raises(MemoryInvalidated):
        run(getattr(_P(1), fn)())
    assert run(getattr(_P(0), fn)()) is None
    assert run(getattr(_P(GOOD), fn)()) is not None


def _capture():
    msgs = []
    hid = logger.add(lambda m: msgs.append(m.record["message"]), level="DEBUG")
    return msgs, hid


def test_unreadable_field_logged_once_per_duel_not_every_refresh():
    sv._reset_logs()
    msgs, hid = _capture()

    async def boom():
        raise MemoryInvalidated("Unable to read memory at address 81")

    async def go():
        for _ in range(40):                       # 40 refreshes of the 3 s loop
            assert await sv._safe(boom(), 0, "max_health") == 0
    try:
        run(go())
    finally:
        logger.remove(hid)
    assert len([m for m in msgs if "max_health unreadable" in m]) == 1

    msgs2, hid2 = _capture()                      # a new duel (no overlap in tracking) re-enables the log once
    try:
        sv._update_tracking([(9, "Z")], {1: (None, "A")}, [1])        # no overlap -> new combat -> logs re-armed
        run(sv._safe(boom(), 0, "max_health"))
        run(sv._safe(boom(), 0, "max_health"))
    finally:
        logger.remove(hid2)
    assert len([m for m in msgs2 if "max_health unreadable" in m]) == 1


def test_unmatched_client_warning_is_single_across_calls():
    sv._reset_logs()

    class M:
        def __init__(self, oid):
            self.oid = oid
            self.part = NS(is_player=self._t, owner_id_full=self._o)

        async def _t(self): return True
        async def _o(self): return self.oid
        async def is_client(self): return False
        async def get_participant(self): return self.part

    client = NS(client_object=NS(global_id_full=lambda: _async(111), perm_id=lambda: _async(0)), player_gid=None)
    members = [M(1), M(2)]
    msgs, hid = _capture()
    try:
        for _ in range(10):
            assert run(sv._find_client_member(client, members)) is members[0]
    finally:
        logger.remove(hid)
    assert len([m for m in msgs if "not matched by owner id" in m]) == 1


async def _async(v):
    return v


# ---- CombatantControl window -> participant (the layout shift root cause) ----
class _Win:
    def __init__(self, slot_off, slot_val, other=None, span=0x1000):
        self.mem = bytearray(span)
        self.legacy_val = 0x200000000                      # junk at the legacy slot (window+1888)
        struct.pack_into("<Q", self.mem, 1888, self.legacy_val)
        if slot_off is not None:
            struct.pack_into("<Q", self.mem, slot_off, slot_val)

    async def read_value_from_offset(self, off, prim):
        return struct.unpack_from("<Q", self.mem, off)[0]

    async def read_base_address(self): return 0x5000
    async def read_bytes(self, base, n): return bytes(self.mem[:n])


@pytest.fixture
def fake_resolve(monkeypatch):
    R._window_off.clear(); R._ptr_ok.clear()

    async def rtti(hh, addr):
        return "class CombatParticipant" if addr in (GOOD, GOOD + 0x1000) else ("class Window" if R.valid_ptr(addr) else "")

    async def vec(hh, base, default=80, span=0x200):
        return (80, [GOOD, GOOD + 0x1000])

    monkeypatch.setattr(R, "rtti_name", rtti)
    monkeypatch.setattr(R, "find_participant_vector", vec)
    base = NS(hook_handler=NS(process=NS(process_id=7)), duel=NS(read_base_address=lambda: _async(0x400000)))
    return base


def test_window_participant_legacy_slot_accepted_when_rtti_is_participant(fake_resolve):
    w = _Win(1888, GOOD)
    assert run(R.window_participant_ptr(fake_resolve, w)) == GOOD
    assert R._window_off[7] == 1888


@pytest.mark.parametrize("junk", JUNK)
def test_window_participant_junk_slot_rejected_and_found_structurally(fake_resolve, junk):
    w = _Win(1904, GOOD + 0x1000)                          # real pointer lives 16 bytes later on this build
    struct.pack_into("<Q", w.mem, 1888, junk)
    assert run(R.window_participant_ptr(fake_resolve, w)) == GOOD + 0x1000
    assert R._window_off[7] == 1904
    assert run(R.window_participant_ptr(fake_resolve, w)) == GOOD + 0x1000      # cached offset, no re-scan


def test_window_participant_unprovable_returns_zero(fake_resolve):
    w = _Win(None, 0)
    assert run(R.window_participant_ptr(fake_resolve, w)) == 0


def test_combat_member_raises_invalidated_when_participant_unprovable(fake_resolve):
    from src.erebus_core.combat.member import CombatMember
    handler = NS(client=fake_resolve)
    m = CombatMember(handler, _Win(None, 0))
    with pytest.raises(MemoryInvalidated):
        run(m.get_participant())
