"""Wizard101 IT camera/freecam AOBs + duel map, and full .text patch recovery (MovementTeleportHook & co).
The byte snippets are the real IT instruction bytes of the camera-switch function (WizardGraphicalClient.exe IT);
no game binary is needed."""
import asyncio
import re
import struct
import types

import pytest

from src.erebus_core.errors import PatternFailed
from src.erebus_core.memory import handler as h
from src.erebus_core.memory import resolve as R
from src.erebus_core.memory.memory_object import MemoryObject
from src.erebus_core.memory.memory_objects import game_client as gcm

run = asyncio.run

# IT: mov rdi,[rbx+0x22300]; mov rdx,[rbx+0x222E0]; mov rax,[rbx]; mov r8d,1; mov rcx,rbx; cmp rdi,rdx; jne +0x11;
#     mov rdx,[rbx+0x222D0]; call [rax+0x498]; xor al,al; jmp +8; call [rax+0x498]; mov al,1; mov [rbx+0x22318],al; ...
IT_CAM_FN = bytes.fromhex(
    "488bbb00230200 488b93e0220200 488b03 41b801000000 488bcb 483bfa 7511 488b93d0220200 ff9098040000 32c0 eb08 "
    "ff9098040000 b001 8883 18230200 488b07 33d2 488bcf ff5070".replace(" ", ""))
US_ELASTIC = (rb"\x48\x8B\x93\xD8\x1F\x02\x00\x41\xFF\xD1\x32\xC0\xEB\x05\x41\xFF\xD1\xB0\x01\x88\x83\x20"
              rb"\x20\x02\x00\x48\x8B\x07\x33\xD2\x48\x8B\xCF")
IT_IS_FREECAM_RELAXED = bytes.fromhex("0fb68818230200 88 8b f2020000 84c9 0f85 690e0000 488d55d0 488bcb e8 0c560000".replace(" ", ""))


def _u32(blob, pat, idx):
    m = re.search(pat, blob, re.DOTALL)
    assert m, pat
    return struct.unpack_from("<I", blob, m.start() + idx)[0]


def test_it_camera_patterns_resolve_exact_offsets():
    blob = b"\xCC" * 64 + IT_CAM_FN + b"\xCC" * 64
    P = gcm.IT_CAMERA_PATTERNS
    assert _u32(blob, *P["elastic_camera_controller"]) == 0x222D0
    assert _u32(blob, *P["free_camera_controller"]) == 0x222E0
    assert _u32(blob, *P["selected_camera_controller"]) == 0x22300
    assert _u32(blob, *P["is_freecam"]) == 0x22318
    assert _u32(blob, *P["set_camera_vfn"]) == 0x498
    # controllers stay 0x10 apart, selected = elastic+0x30, flag = elastic+0x48 (what pick_layout / RTTI scan assume)
    assert 0x22300 - 0x222D0 == 0x30 and 0x22318 - 0x222D0 == 0x48
    assert re.search(US_ELASTIC, blob, re.DOTALL) is None                    # the US pattern does not match IT


def test_it_root_client_pattern_relaxed():
    blob = bytes.fromhex("488d93001302 00 ff90c8010000 90 488b7c2428 4885ff 742e beffffffff 8bc6 f00fc14708".replace(" ", ""))
    assert _u32(blob, *gcm.IT_CAMERA_PATTERNS["root_client_object"]) == 0x21300


def test_variants_prefer_us_then_it_then_fallback():
    class Obj(MemoryObject):
        def __init__(self, hits):
            self._offset_lookup_cache, self._offset_sources, self._offset_fallbacks, self.hits = {}, {}, set(), hits

        async def pattern_scan_offset(self, pattern, ilen, backup=None):
            if pattern in self.hits:
                return self.hits[pattern]
            raise PatternFailed(pattern)
    v = [(b"US", 3), (b"IT", 10)]
    o = Obj({b"IT": 0x222E0})
    assert run(o.pattern_scan_offset_variants(v, "x", 0x1)) == 0x222E0 and o._offset_sources["x"] == "IT AOB"
    o = Obj({b"US": 0x5, b"IT": 0x6})
    assert run(o.pattern_scan_offset_variants(v, "x", 0x1)) == 0x5 and o._offset_sources["x"] == "US AOB"
    o = Obj({})
    assert run(o.pattern_scan_offset_variants(v, "x", 0x1)) == 0x1 and "x" in o._offset_fallbacks and o._offset_sources["x"] == "fallback"


def test_it_class_names_are_camcontroller():
    assert R.is_camera_name("elastic", "class ElasticCamController") and R.is_camera_name("free", "FreeCamController")
    assert R.is_camera_name("elastic", "ElasticCameraController")             # US name still accepted
    assert not R.is_camera_name("free", "ChaseCamController") and not R.is_camera_name("elastic", "FixedCamController")
    assert "Cam" in R.GC_KEEP                                                 # scan keeps *CamController names


def test_set_camera_slot_is_patched_into_shellcode():
    src = open(__import__("os").path.join(__import__("os").path.dirname(__file__), "..", "src", "erebus_core", "client.py"),
               encoding="utf-8").read()
    assert "set_camera_vfn_offset()" in src and "\\x48\\x8B\\x80\\x78\\x04" not in src


# ---------------------------------------------------------------- duel std::map walk (MSVC node layout)
def test_walk_duel_map_reads_values_and_skips_nil():
    mem = {}

    def node(addr, left, right, val, nil=0):
        b = bytearray(0x38)
        struct.pack_into("<QQQ", b, 0, left, 0, right)
        b[0x19] = nil
        struct.pack_into("<QQ", b, 0x28, val, 0)
        mem[addr] = bytes(b)
    HEAD, ROOT, A, B, NIL = 0x10_0000, 0x20_0000, 0x30_0000, 0x40_0000, 0x50_0000
    mgr = bytearray(0x20); struct.pack_into("<Q", mgr, 8, HEAD); mem[0x9_0000] = bytes(mgr)
    h_ = bytearray(0x38); struct.pack_into("<Q", h_, 8, ROOT); mem[HEAD] = bytes(h_)
    node(ROOT, A, B, 0x77_0000); node(A, NIL, NIL, 0x78_0000); node(B, NIL, NIL, 0x79_0000); node(NIL, NIL, NIL, 0, nil=1)
    from src.erebus_core.memory.memory_object import DynamicMemoryObject

    async def rb(self, addr, n):
        for base, data in mem.items():
            if base <= addr < base + len(data):
                return data[addr - base:addr - base + n]
        raise ValueError("unreadable")
    orig = DynamicMemoryObject.read_bytes
    DynamicMemoryObject.read_bytes = rb
    try:
        vals = run(R.walk_duel_map(types.SimpleNamespace(process=None), 0x9_0000))
    finally:
        DynamicMemoryObject.read_bytes = orig
    assert sorted(vals) == [0x77_0000, 0x78_0000, 0x79_0000]


# ---------------------------------------------------------------- stale-state recovery of every .text patch
class _Proc:
    process_id = 8188


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("EREBUS_HOME", str(tmp_path))
    monkeypatch.delenv("EREBUS_NO_HOOK", raising=False)
    monkeypatch.setattr(h, "_proc_create_time", lambda pid: 777 if pid == 8188 else None)
    monkeypatch.setattr(h, "RECOVERY_GRACE", 0)


def _prologue():
    f = b"\x11"
    return (b"\x48\x89\x5C\x24" + f + b"\x48\x89\x74\x24" + f + b"\x48\x89\x7C\x24" + f
            + b"\x55\x41\x54\x41\x55\x41\x56\x41\x57" + b"\x48\x8D\xAC\x24" + f * 4 + b"\x48\x81\xEC" + f * 4
            + b"\x48\x8B\x05" + f * 4 + b"\x48\x33\xC4\x48\x89\x85" + f * 4 + b"\x4C\x8B\xF1" + f * 7
            + b"\x80" + f * 6 + b"\x0F\x84" + f * 4)


def _handler(mem, scans):
    hh = h.HookHandler.__new__(h.HookHandler)
    hh.process = _Proc()
    hh._autobot_address = None
    hh._extra_patches = {}
    hh._active_hooks = h._HookRegistry(hh)
    hh.writes = []

    async def write_code(addr, data):
        hh.writes.append((addr, bytes(data)))
        mem[addr] = bytes(data)
    async def read_bytes(addr, n):
        return mem.get(addr, b"\x00" * n)[:n]
    hh._write_code, hh.read_bytes = write_code, read_bytes
    hh._module_range = lambda: (0x1000, 0x200000)
    it = iter(scans)

    async def scan(*a, **k):
        r = next(it)
        if r is PatternFailed:
            raise PatternFailed(b"x")
        return r
    hh.pattern_scan = scan
    return hh


def test_teleport_hook_sites_are_saved_in_autobot_dirty_json_and_restored():
    mem = {0x5000: b"\x00" * len(_prologue())}
    h._mark_dirty(8188, 0x5000, _prologue(), jump_size=5)
    live = _handler({}, [])
    live._autobot_address = 0x5000
    live._register_patch(0x2100, bytes.fromhex("74 1a".replace(" ", "")), "collision JE", expect=b"\x74")
    live._register_patch(0x2200, bytes.fromhex("74 0c"), "collision JE 2", expect=b"\x74")
    live._register_patch(0x3000, bytes.fromhex("0f84 85070000"), "movement JE", expect=b"\x0F\x84")
    live._register_patch(0x3010, bytes.fromhex("0f84 7c070000"), "movement JE 2", expect=b"\x0F\x84")
    live._register_patch(0x4000, bytes.fromhex("ff5008"), "movement-update", expect=b"\xFF\x50")
    rec = h._read_dirty()["8188"]
    assert {p["address"] for p in rec["patches"]} == {0x2100, 0x2200, 0x3000, 0x3010, 0x4000}
    # the dead session left the sites patched (NOPs): pid 8188 log scenario
    mem.update({0x2100: b"\x90\x90", 0x2200: b"\x90\x90", 0x3000: b"\x90" * 6, 0x3010: b"\x90" * 6, 0x4000: b"\x90" * 3})
    hh = _handler(mem, [PatternFailed, 0x5000])
    run(hh._get_autobot_address())
    assert mem[0x2100] == bytes.fromhex("741a") and mem[0x2200] == bytes.fromhex("740c")
    assert mem[0x3000] == bytes.fromhex("0f8485070000") and mem[0x3010] == bytes.fromhex("0f847c070000")
    assert mem[0x4000] == bytes.fromhex("ff5008")
    assert mem[0x5000] == _prologue()
    assert hh.writes[-1][0] == 0x5000                                           # autobot region last


def test_patches_are_restored_even_when_autobot_pattern_is_intact():
    h._mark_dirty(8188, 0x5000, _prologue(), jump_size=5)
    live = _handler({}, [])
    live._autobot_address = 0x5000
    live._register_patch(0x2100, bytes.fromhex("741a"), "collision JE", expect=b"\x74")
    mem = {0x2100: b"\x90\x90"}
    hh = _handler(mem, [0x5000])
    run(hh._get_autobot_address())
    assert mem[0x2100] == bytes.fromhex("741a") and hh._autobot_address == 0x5000


def test_already_patched_bytes_are_never_saved_as_original():
    live = _handler({}, [])
    live._autobot_address = 0x5000
    h._mark_dirty(8188, 0x5000, _prologue(), jump_size=5)
    assert live._register_patch(0x2100, b"\x90\x90", "collision JE", expect=b"\x74") is False
    assert h._read_dirty()["8188"]["patches"] == []


def test_readback_mismatch_aborts_recovery_before_touching_autobot():
    from src.erebus_core.errors import HookStateError
    h._mark_dirty(8188, 0x5000, _prologue(), jump_size=5)
    live = _handler({}, [])
    live._autobot_address = 0x5000
    live._register_patch(0x2100, bytes.fromhex("741a"), "collision JE", expect=b"\x74")
    mem = {0x2100: b"\x90\x90"}
    hh = _handler(mem, [PatternFailed])

    async def bad_write(addr, data):
        hh.writes.append((addr, bytes(data)))                                  # write "succeeds" but bytes do not stick
    hh._write_code = bad_write
    with pytest.raises(HookStateError, match="read-back"):
        run(hh._get_autobot_address())
    assert all(a != 0x5000 for a, _ in hh.writes)


def test_unregister_removes_site_from_record():
    h._mark_dirty(8188, 0x5000, _prologue(), jump_size=5)
    live = _handler({}, [])
    live._autobot_address = 0x5000
    live._register_patch(0x2100, bytes.fromhex("741a"), "collision JE", expect=b"\x74")
    live._unregister_patch(0x2100)
    assert h._read_dirty()["8188"]["patches"] == []


def test_movement_teleport_hook_registers_every_patched_site():
    from src.erebus_core.memory import hooks
    src = open(hooks.__file__, encoding="utf-8").read()
    body = src[src.index("class MovementTeleportHook"):src.index("class DropsToggleHook")]
    assert body.count("_register_patch(") == 2 and body.count("_unregister_patch(") == 1
    assert "_save_jump_patch()" in body                                         # jump site is persisted before it is written
