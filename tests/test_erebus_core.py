"""Erebus native engine (src/erebus_core): memory readers, pointer validation, std containers, OrderedWorlds,
AOB scanner + PE parser, MSVC RTTI and KingsIsle reflection, build-profile cache, IT/US layout detection,
hook manager lifecycle. Synthetic images/memory only, plus read-only checks on the installed IT game binary."""
import asyncio
import os
import struct
from pathlib import Path

import pytest

from src.erebus_core import build_profile as BP
from src.erebus_core import discovery as D
from src.erebus_core import hooks as HK
from src.erebus_core import rtti as RT
from src.erebus_core import worlds as WO
from src.erebus_core.camera import look_at
from src.erebus_core.duel import decide_layout, field_table
from src.erebus_core.errors import MemoryReadError, PatternFailed, PatternMultipleResults
from src.erebus_core.process import USER_MAX, USER_MIN, BufferMemory, InvalidPointer, is_user_ptr
from src.erebus_core.scanner import PEImage, compile_pattern, find_all, find_unique, rip_target

IT_EXE = Path(r"C:\ProgramData\KingsIsle Entertainment\Wizard101(IT)\Bin\WizardGraphicalClient.exe")
HEAP = 0x2000_0000


# ------------------------------------------------------------------ helpers
def wstr_sso(text: str) -> bytes:
    raw = text.encode("utf-16-le")
    assert len(text) < 8
    return raw.ljust(16, b"\x00") + struct.pack("<QQ", len(text), 7)


def wstr_heap(mem: BufferMemory, at: int, text: str) -> bytes:
    mem.map(at, text.encode("utf-16-le") + b"\x00\x00")
    return struct.pack("<Q", at) + b"\x00" * 8 + struct.pack("<QQ", len(text), max(len(text), 15))


def make_pe(sections, image_base=0x140000000, timestamp=0x5F5E100):
    """Minimal PE32+: sections = [(name, rva, data, characteristics)]."""
    nsec = len(sections)
    hdr = bytearray(0x400)
    hdr[0:2] = b"MZ"
    struct.pack_into("<I", hdr, 0x3C, 0x40)
    hdr[0x40:0x44] = b"PE\x00\x00"
    struct.pack_into("<HHIIIHH", hdr, 0x44, 0x8664, nsec, timestamp, 0, 0, 0xF0, 0x22)
    opt = 0x58
    size_of_image = max(rva + len(d) for _, rva, d, _ in sections) + 0x1000
    struct.pack_into("<H", hdr, opt, 0x20B)
    struct.pack_into("<Q", hdr, opt + 24, image_base)
    struct.pack_into("<I", hdr, opt + 56, size_of_image)
    sec_table = opt + 0xF0
    raw = bytearray()
    raw_ptr = 0x400
    for i, (name, rva, data, chars) in enumerate(sections):
        size = (len(data) + 0x1FF) & ~0x1FF
        off = sec_table + i * 40
        hdr[off:off + 8] = name.encode().ljust(8, b"\x00")
        struct.pack_into("<IIII", hdr, off + 8, len(data), rva, size, raw_ptr)
        struct.pack_into("<I", hdr, off + 36, chars)
        raw += bytes(data).ljust(size, b"\x00")
        raw_ptr += size
    return bytes(hdr) + bytes(raw)


TEXT, RDATA, DATA = 0x60000020, 0x40000040, 0xC0000040


# ------------------------------------------------------------------ pointer validation
def test_user_pointer_bounds():
    assert is_user_ptr(USER_MIN) and is_user_ptr(USER_MAX) and is_user_ptr(0x7FF600001000)
    for bad in (0, 1, 0xFFFF, USER_MAX + 1, 0xFFFFFFFFFFFFFFFF, -5, None, 1.5, "0x10000"):
        assert not is_user_ptr(bad)


def test_dirty_pointers_never_reach_the_reader():
    calls = []

    class Spy(BufferMemory):
        def read_bytes(self, address, size):
            calls.append(address)
            return super().read_bytes(address, size)

    m = Spy({HEAP: struct.pack("<QQ", 0xDEAD, 0xFFFF_FFFF_FFFF_0000)})
    with pytest.raises(InvalidPointer):
        m.read_ptr(HEAP)                                  # 0xDEAD < 0x10000
    with pytest.raises(InvalidPointer):
        m.read_ptr(HEAP + 8)                              # kernel half
    with pytest.raises(InvalidPointer):
        m.read_u32(0x1234)                                # never even issued
    assert calls == [HEAP, HEAP + 8]
    assert m.try_read_ptr(HEAP) == 0 and m.try_read_ptr(0x10) == 0
    assert isinstance(InvalidPointer(1), MemoryReadError)


def test_typed_reads_writes_and_chain():
    m = BufferMemory({HEAP: bytearray(0x100), HEAP + 0x1000: bytearray(0x100)})
    m.write_u64(HEAP, HEAP + 0x1000)
    m.write_u64(HEAP + 0x1000 + 0x10, HEAP + 0x40)
    m.write_vec3(HEAP + 0x40, (1.5, -2.0, 3.25))
    m.write_i32(HEAP + 0x60, -7)
    m.write_f64(HEAP + 0x68, 2.5)
    assert m.read_chain(HEAP, [0, 0x10, 0]) == HEAP + 0x40
    assert tuple(m.read_vec3(HEAP + 0x40)) == (1.5, -2.0, 3.25)
    assert m.read_i32(HEAP + 0x60) == -7 and m.read_u32(HEAP + 0x60) == 0xFFFFFFF9 and m.read_f64(HEAP + 0x68) == 2.5


# ------------------------------------------------------------------ std containers
def test_std_string_sso_and_heap():
    m = BufferMemory()
    m.map(HEAP, b"Wizard".ljust(16, b"\x00") + struct.pack("<QQ", 6, 15))
    m.map(HEAP + 0x100, b"Marleybone Hub!!xyz\x00")
    m.map(HEAP + 0x200, struct.pack("<Q", HEAP + 0x100) + b"\x00" * 8 + struct.pack("<QQ", 19, 31))
    assert m.read_std_string(HEAP) == "Wizard"
    assert m.read_std_string(HEAP + 0x200) == "Marleybone Hub!!xyz"
    m.map(HEAP + 0x300, b"\x00" * 16 + struct.pack("<QQ", 0x999999, 0x999999))
    with pytest.raises(MemoryReadError):
        m.read_std_string(HEAP + 0x300)


def test_std_wstring_sso_heap_and_dirty_heap_pointer():
    m = BufferMemory()
    m.map(HEAP, wstr_sso("Avalon"))
    m.map(HEAP + 0x40, wstr_heap(m, HEAP + 0x800, "Wizard City Commons"))
    assert m.read_std_wstring(HEAP) == "Avalon"
    assert m.read_std_wstring(HEAP + 0x40) == "Wizard City Commons"
    m.map(HEAP + 0x80, struct.pack("<Q", 0x42) + b"\x00" * 8 + struct.pack("<QQ", 9, 15))
    with pytest.raises(InvalidPointer):
        m.read_std_wstring(HEAP + 0x80)


def test_std_vector_qwords_reader_and_guards():
    m = BufferMemory()
    m.map(HEAP + 0x100, struct.pack("<3Q", 11, 22, 33))
    m.map(HEAP, struct.pack("<3Q", HEAP + 0x100, HEAP + 0x118, HEAP + 0x118))
    assert m.read_std_vector(HEAP) == [11, 22, 33]
    assert m.read_std_vector(HEAP, 8, reader=lambda a: m.read_u64(a) * 2) == [22, 44, 66]
    m.map(HEAP + 0x40, struct.pack("<3Q", HEAP + 0x118, HEAP + 0x100, 0))       # end < begin
    with pytest.raises(MemoryReadError):
        m.read_std_vector(HEAP + 0x40)
    m.map(HEAP + 0x80, struct.pack("<3Q", 0, 0, 0))
    assert m.read_std_vector(HEAP + 0x80) == []


def test_std_map_inorder_traversal():
    # head (isnil) + 3 nodes: 20 at root, 10 left, 30 right; key u32 at +0x20, value u64 at +0x28
    m = BufferMemory()
    head, n10, n20, n30 = HEAP + 0x1000, HEAP + 0x1100, HEAP + 0x1200, HEAP + 0x1300

    def node(left, parent, right, isnil, key=0, val=0):
        return struct.pack("<QQQBB6x", left, parent, right, 0, isnil) + struct.pack("<I4xQ", key, val)

    m.map(head, node(n10, n20, n30, 1))
    m.map(n20, node(n10, head, n30, 0, 20, 200))
    m.map(n10, node(head, n20, head, 0, 10, 100))
    m.map(n30, node(head, n20, head, 0, 30, 300))
    m.map(HEAP, struct.pack("<QQ", head, 3))
    got = m.read_std_map(HEAP, key_reader=m.read_u32, value_reader=m.read_u64)
    assert list(got.items()) == [(10, 100), (20, 200), (30, 300)]
    m.map(HEAP + 0x40, struct.pack("<QQ", head, 1))                             # size lies -> corrupt
    with pytest.raises(MemoryReadError):
        m.read_std_map(HEAP + 0x40, key_reader=m.read_u32, value_reader=m.read_u64)


# ------------------------------------------------------------------ OrderedWorlds
def _worlds_memory(names, count=None):
    m = BufferMemory()
    obj, vec = HEAP, HEAP + 0x400
    elems = b""
    for i, n in enumerate(names):
        elems += wstr_sso(n) if len(n) < 8 else wstr_heap(m, HEAP + 0x2000 + i * 0x100, n)
    m.map(vec, elems)
    body = bytearray(0x70)
    struct.pack_into("<Q", body, 0, 0x140000000 + 0x2E58930)                    # vtable
    struct.pack_into("<i", body, WO.COUNT_OFF, len(names) if count is None else count)
    struct.pack_into("<QQ", body, WO.BEGIN_OFF, vec, vec + len(elems))
    m.map(obj, body)
    return m, obj


def test_ordered_worlds_vector_of_wstrings():
    names = ["Ahmarra", "Darkmoor", "Arcanum", "WizardCity"]
    m, obj = _worlds_memory(names)
    assert WO.read_ordered_worlds(m, obj) == names
    m2, obj2 = _worlds_memory(names, count=9)                                    # count disagrees -> wrong layout
    assert WO.read_ordered_worlds(m2, obj2) == []


def test_ordered_worlds_located_by_vtable_scan_and_cached_in_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("EREBUS_HOME", str(tmp_path))
    names = ["Ahmarra", "Novus"]
    m, obj = _worlds_memory(names)
    gc = HEAP + 0x10_0000
    blob = bytearray(0x3000)
    struct.pack_into("<Q", blob, 0x2A08, obj)                                    # moved field (not the hint)
    m.map(gc, blob)
    prof = BP.BuildProfile(key="t" * 64, exe={})
    prof.classes["OrderedWorlds"] = {"vtable_rva": 0x2E58930, "source": "reflection"}
    assert WO.locate_ordered_worlds(m, gc, 0x140000000, prof) == obj
    assert prof.field_value("gameclient.ordered_worlds") == 0x2A08
    assert BP.BuildProfile.load("t" * 64).field_value("gameclient.ordered_worlds") == 0x2A08


# ------------------------------------------------------------------ scanner / PE
def test_aob_text_and_regex_forms_are_equivalent():
    data = b"\x90\x48\x8B\x05\x11\x22\x33\x44\x48\x85\xC0\x90"
    a = find_all(data, "48 8B 05 ?? ?? ?? ?? 48 85 C0")
    b = find_all(data, rb"\x48\x8B\x05....\x48\x85\xC0")
    assert a == b == [1]
    text_form, regex_form = compile_pattern("48 ?? 2E"), compile_pattern(rb"\x48.\.")
    for probe in (b"\x48\x00\x2E", b"\x48\xFF\x2E", b"\x48\x0A\x2E", b"\x48\x00\x2F"):
        assert bool(text_form.fullmatch(probe)) == bool(regex_form.fullmatch(probe))
    assert text_form.fullmatch(b"\x48\x0A\x2E") and not text_form.fullmatch(b"\x48\x00\x2F")
    with pytest.raises(ValueError):
        compile_pattern("48 GG")
    with pytest.raises(PatternFailed):
        find_unique(data, "CC CC")
    with pytest.raises(PatternMultipleResults):
        find_unique(b"\x90\x90", "90")
    assert rip_target(0x1000, 0x20, 7) == 0x1027


def test_pe_parse_sections_scan_and_rva_mapping():
    code = b"\xCC" * 16 + b"\x48\x8B\x05\x10\x00\x00\x00\x48\x85\xC0" + b"\xCC" * 6
    img = PEImage.parse(make_pe([(".text", 0x1000, code, TEXT), (".rdata", 0x3000, b"hello\x00", RDATA)]))
    assert [s.name for s in img.sections] == [".text", ".rdata"] and img.image_base == 0x140000000
    assert img.executable_sections()[0].name == ".text"
    rva = img.scan_unique("48 8B 05 ?? ?? ?? ?? 48 85 C0")
    assert rva == 0x1010 and img.i32(rva + 3) == 0x10
    assert img.read(0x3000, 5) == b"hello"
    assert img.scan("68 65 6C 6C 6F") == []                                     # data is not scanned by default
    assert img.scan("68 65 6C 6C 6F", img.data_sections()) == [0x3000]


# ------------------------------------------------------------------ RTTI / reflection
def _rtti_image():
    base = 0x140000000
    td_rva, col_rva, vt_rva, func_rva = 0x5010, 0x4000, 0x4108, 0x1100
    data = bytearray(0x200)                                                     # .data @0x5000
    data[0x10 + 0x10:0x10 + 0x10 + 22] = b".?AVFoo@Game@@\x00".ljust(22, b"\x00")
    rdata = bytearray(0x200)                                                    # .rdata @0x4000
    struct.pack_into("<IIIiii", rdata, 0, 1, 0, 0, td_rva, 0, col_rva)
    struct.pack_into("<Q", rdata, 0x100, base + col_rva)                        # vtable[-1] -> COL
    struct.pack_into("<Q", rdata, 0x108, base + func_rva)                       # vtable[0]
    return make_pe([(".text", 0x1000, b"\xC3" * 0x200, TEXT), (".rdata", 0x4000, bytes(rdata), RDATA),
                    (".data", 0x5000, bytes(data), DATA)]), vt_rva


def test_mangle_demangle():
    assert RT.mangle("Game::Foo") == b".?AVFoo@Game@@"
    assert RT.demangle(".?AVFoo@Game@@") == "Game::Foo" and RT.demangle(b".?AUBar@@") == "Bar"
    assert RT.demangle(".?AV?$vector@H@std@@") == ".?AV?$vector@H@std@@"


def test_msvc_rtti_name_to_vtable_and_back():
    raw, vt = _rtti_image()
    r = RT.RTTIImage(PEImage.parse(raw))
    assert r.find_vtable("Game::Foo") == vt
    assert r.class_name_at_vtable(vt) == "Game::Foo"
    assert r.find_vtable("Nope") is None


def _reflection_image(name=b"ElasticCamController"):
    base = 0x140000000
    text = bytearray(b"\xCC" * 0x400)
    func = 0x1100                                                               # GetClassName body @ text+0x100
    lea = func + RT.GET_CLASS_NAME_LEA_OFFSET
    name_rva = 0x4208
    text[0x100:0x106] = b"\x48\x89\x5C\x24\x10\x57"
    struct.pack_into("<3si", text, lea - 0x1000, b"\x48\x8D\x0D", name_rva - (lea + 7))
    thunk = 0x1300                                                              # jmp thunk -> body
    struct.pack_into("<Bi", text, thunk - 0x1000, 0xE9, func - (thunk + 5))
    rdata = bytearray(0x300)
    struct.pack_into("<Q", rdata, 0x100, base + thunk)                          # vtable[0] = thunk
    rdata[0x207:0x208 + len(name) + 1] = b"\x00" + name + b"\x00"
    return make_pe([(".text", 0x1000, bytes(text), TEXT), (".rdata", 0x4000, bytes(rdata), RDATA)]), 0x4100


def test_kingsisle_reflection_vtable_through_jmp_thunk():
    raw, vt = _reflection_image()
    r = RT.ReflectionImage(PEImage.parse(raw))
    assert r.class_name_at_vtable(vt) == "ElasticCamController"
    assert r.find_vtable("ElasticCamController") == vt
    assert r.find_vtable("FreeCamController") is None
    assert RT.find_class_vtable(PEImage.parse(raw), "ElasticCamController") == (vt, "reflection")


# ------------------------------------------------------------------ build profile cache
def test_build_profile_roundtrip_and_hash_index(tmp_path, monkeypatch):
    monkeypatch.setenv("EREBUS_HOME", str(tmp_path))
    exe = tmp_path / "Wizard101(IT)" / "Bin" / "WizardGraphicalClient.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(make_pe([(".text", 0x1000, b"\xC3" * 16, TEXT)]))
    hashed = []
    real = BP.sha256_file
    monkeypatch.setattr(BP, "sha256_file", lambda p: hashed.append(p) or real(p))
    fp1, fp2 = BP.fingerprint(exe), BP.fingerprint(exe)
    assert fp1["sha256"] == fp2["sha256"] and len(hashed) == 1                  # hashed once per file version
    assert fp1["pe_timestamp"] == 0x5F5E100

    def fake_discover(prof, path):
        prof.layout = "it"
        prof.fields["is_freecam"] = {"value": 0x22318, "source": "IT AOB"}
    prof = BP.load_or_create(exe, fake_discover, "1.1.0")
    assert prof.locale == "IT" and prof.path == tmp_path / "build_profiles" / f"{fp1['sha256']}.json"
    again = BP.load_or_create(exe, lambda *_: pytest.fail("must come from the cache"))
    assert again.field_value("is_freecam") == 0x22318 and again.layout == "it"
    exe.write_bytes(exe.read_bytes() + b"patch")                                # game patched -> new key
    os.utime(exe, ns=(fp1["mtime_ns"] + 10**9, fp1["mtime_ns"] + 10**9))
    assert BP.profile_key(BP.fingerprint(exe)) != prof.key
    assert [p.key for p in BP.list_profiles()] == [prof.key]


def test_locale_detection():
    assert BP.detect_locale(r"C:\ProgramData\KingsIsle Entertainment\Wizard101(IT)\Bin\x.exe") == "IT"
    assert BP.detect_locale(r"C:\ProgramData\KingsIsle Entertainment\Wizard101\Bin\x.exe") == "US"


# ------------------------------------------------------------------ IT vs US layout
def test_participant_layout_decision_and_tables():
    assert decide_layout(True, False) == "it" and decide_layout(False, True) == "legacy"
    assert decide_layout(True, True) is None and decide_layout(False, False) is None
    it, us = field_table("it"), field_table("legacy")
    assert (it["hand"], us["hand"]) == (272, 264) and (it["game_stats"], us["game_stats"]) == (328, 320)
    assert it["team_id"] == us["team_id"] == 144 and it["pip_count"] == us["pip_count"] == 152


def test_discovery_picks_it_family_from_signatures():
    from src.erebus_core.memory.memory_objects.game_client import IT_CAMERA_PATTERNS
    # an IT camera-switch function (selected / free / elastic / set_camera / is_freecam all inside it)
    code = (b"\x48\x8B\xBB" + struct.pack("<I", 0x22300) + b"\x48\x8B\x93" + struct.pack("<I", 0x222E0)
            + b"\x48\x8B\x03\x41\xB8\x01\x00\x00\x00\x48\x8B\xCB\x48\x3B\xFA\x75\x10"
            + b"\x48\x8B\x93" + struct.pack("<I", 0x222D0) + b"\xFF\x90" + struct.pack("<I", 0x498)
            + b"\x32\xC0\xEB\x08\xFF\x90" + struct.pack("<I", 0x498) + b"\xB0\x01\x88\x83" + struct.pack("<I", 0x22318)
            + b"\x48\x8B\x07\x33\xD2\x48\x8B\xCF\xFF\x50\x70")
    img = PEImage.parse(make_pe([(".text", 0x1000, b"\xCC" * 32 + code + b"\xCC" * 32, TEXT)]))
    fields, layout = D.discover_fields(img)
    assert layout == "it"
    assert fields["selected_camera_controller"]["value"] == 0x22300
    assert fields["free_camera_controller"]["value"] == 0x222E0
    assert fields["elastic_camera_controller"]["value"] == 0x222D0
    assert fields["set_camera_vfn"]["value"] == 0x498 and fields["is_freecam"]["value"] == 0x22318
    assert fields["root_client_object"]["source"] == "missing"
    assert IT_CAMERA_PATTERNS["is_freecam"][1] == 2


def test_cached_field_feeds_offset_lookup(monkeypatch):
    from src.erebus_core.memory.memory_object import MemoryObject

    class Prof:
        def field_value(self, name):
            return {"is_freecam": 0x22318}.get(name)

    monkeypatch.setattr(D, "profile_for_process", lambda proc, **kw: Prof())
    mo = MemoryObject.__new__(MemoryObject)
    mo._offset_lookup_cache, mo._offset_sources, mo._offset_fallbacks = {}, {}, set()
    mo.hook_handler = type("HH", (), {"process": object()})()

    async def no_scan(*a, **k):
        raise AssertionError("profile hit must not scan")
    mo.pattern_scan_offset = no_scan
    assert asyncio.run(mo.pattern_scan_offset_variants([(b"x", 3)], "is_freecam", 0x22310)) == 0x22318
    assert mo._offset_sources["is_freecam"] == "profile"


@pytest.mark.skipif(not IT_EXE.is_file(), reason="Wizard101 IT not installed")
def test_offline_discovery_on_installed_it_binary(tmp_path, monkeypatch):
    """Read-only on the game file: every exe hook site unique, IT layout, camera block + DuelManager found."""
    monkeypatch.setenv("EREBUS_HOME", str(tmp_path))
    img = PEImage.from_file(IT_EXE)
    prof = BP.BuildProfile(key="it", exe={}, locale="IT")
    D.discover(prof, IT_EXE, classes=False, image=img)
    assert prof.layout == "it"
    assert all(prof.field_value(n) for n in D.FIELD_NAMES)
    assert prof.global_rva("DuelManager")
    assert {k: v["status"] for k, v in prof.hooks.items() if v["status"] != "runtime"} == \
        dict.fromkeys(["Player", "PlayerStat", "Quest", "Client", "RootWindow", "RenderContext", "MovementTeleport",
                       "DropsToggle"], "unique")
    refl = RT.ReflectionImage(img)
    vt = refl.find_vtable("ElasticCamController")
    assert vt and refl.class_name_at_vtable(vt) == "ElasticCamController"


# ------------------------------------------------------------------ hooks
def test_jump_encoding_and_site_classification():
    j = HK.encode_jmp_rel32(0x140001000, 0x140101000, pad_to=7)
    assert j[0] == 0xE9 and j[5:] == b"\x90\x90" and HK.decode_jmp(j, 0x140001000) == 0x140101000
    a = HK.encode_jmp_abs64(0x7FF612340000)
    assert len(a) == 14 and HK.decode_jmp(a, 0) == 0x7FF612340000
    with pytest.raises(ValueError):
        HK.encode_jmp_rel32(0x10000, 0x7FF600000000)
    orig = b"\xF2\x0F\x10\x40\x58"
    site, mod = 0x140001000, (0x140000000, 0x150000000)
    assert HK.classify_site(orig, orig, site) == "clean"
    ours = HK.encode_jmp_rel32(site, 0x160000000)
    assert HK.classify_site(ours, orig, site, our_ranges=[(0x160000000, 0x160001000)]) == "ours"
    stale = HK.encode_jmp_abs64(0x7FF500000000)                                # into a dead session's cave
    assert HK.classify_site(stale, orig, site, module_range=mod) == "foreign"
    assert HK.classify_site(b"\x90" * 5, orig, site) == "modified"


class _FakeHandler:
    """Duck-typed HookHandler: records activation order, can fail one hook."""

    def __init__(self, fail=()):
        self.active, self.log, self.fail = set(), [], set(fail)
        for spec in HK.HOOKS.values():
            setattr(self, spec.activate, self._make_on(spec.hook_class))
            setattr(self, spec.deactivate, self._make_off(spec.hook_class))

    def _check_if_hook_active(self, cls):
        return cls in self.active

    def _make_on(self, cls):
        async def on(**kw):
            self.log.append(("on", cls))
            if cls in self.fail:
                raise RuntimeError("pattern failed")
            self.active.add(cls)
        return on

    def _make_off(self, cls):
        async def off():
            self.log.append(("off", cls))
            self.active.discard(cls)
        return off


def _mgr(h):
    return HK.HookManager(h, hook_classes={s.hook_class: s.hook_class for s in HK.HOOKS.values()})


def test_hook_manager_is_idempotent_and_restores_in_reverse_order():
    h = _FakeHandler()
    m = _mgr(h)

    async def run():
        assert await m.ensure("Player") and await m.ensure("Player")            # second call: no-op
        await m.ensure_all(("Client", "RootWindow"))
        assert h.log == [("on", "PlayerHook"), ("on", "ClientHook"), ("on", "RootWindowHook")]
        assert m.status()["Client"] and not m.status()["Quest"] and m.health()["level"] == "OK"
        res = await m.release_all()
        assert all(res.values()) and not h.active
        offs = [c for op, c in h.log if op == "off"]
        assert offs == ["RootWindowHook", "ClientHook", "PlayerHook"]
    asyncio.run(run())


def test_hook_manager_failure_is_isolated_and_reported():
    h = _FakeHandler(fail={"QuestHook"})
    m = _mgr(h)

    async def run():
        res = await m.ensure_all(("Player", "Quest", "Client"))
        assert res == {"Player": True, "Quest": False, "Client": True}
        assert "Quest" in m.errors and m.health()["level"] == "FAIL"
        await m.release_all()
        assert not h.active
    asyncio.run(run())


def test_code_cave_allocates_within_rel32_reach():
    from src.erebus_core import win32
    from src.erebus_core.process import MemoryRegion

    class P:
        def __init__(self):
            self.freed, self.allocs = [], []

        def virtual_query(self, addr):
            if addr < 0x140000000:
                return MemoryRegion(addr, 0x140000000 - addr, win32.MEM_FREE, 0)
            return MemoryRegion(addr, 0x10000000, win32.MEM_COMMIT, win32.PAGE_READONLY)

        def allocate(self, size, address=None):
            self.allocs.append(address)
            return address

        def free(self, p):
            self.freed.append(p)

    p = P()
    cave = HK.CodeCave(p, near=0x140001000)
    a = cave.take(40)
    b = cave.take(10)
    assert abs(a - 0x140001000) < HK.REL32_REACH and a % 0x10000 == 0 and b == a + 48
    HK.encode_jmp_rel32(0x140001000, a)                                         # reachable
    cave.close()
    assert p.freed == [a]


def test_camera_look_at_math():
    import math
    pitch, yaw = look_at((0, 0, 100), (100, 0, 100))
    assert abs(pitch) < 1e-9 and abs(yaw) < 1e-9
    pitch, yaw = look_at((0, 0, 100), (0, 100, 0))
    assert abs(yaw - math.pi / 2) < 1e-9 and pitch > 0                         # looking down
