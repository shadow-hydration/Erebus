"""MSVC x64 RTTI: class name <-> vtable, on a PE image (file or memory copy) or a live object.

Layout (x64, CompleteObjectLocator signature 1, all references are image-relative RVAs):
    vtable[-1]                -> CompleteObjectLocator (absolute pointer)
    COL  +0x00 u32 signature (1) | +0x04 u32 offset | +0x08 u32 cdOffset
         +0x0C i32 TypeDescriptor RVA | +0x10 i32 ClassHierarchyDescriptor RVA | +0x14 i32 self RVA
    TypeDescriptor +0x00 vftable ptr | +0x08 spare | +0x10 mangled name ".?AVName@@" (".?AU" for structs)
Class names are stable across patches while code bytes move, so RTTI anchors survive game updates.
"""
from __future__ import annotations

import struct
from typing import Iterable, Optional

from .scanner import PEImage, Section

COL_SIGNATURE_X64 = 1


def mangle(class_name: str, struct_kw: bool = False) -> bytes:
    """'Bar::Foo' -> b'.?AVFoo@Bar@@' (namespaces are written innermost first)."""
    parts = class_name.split("::")[::-1]
    return (b".?AU" if struct_kw else b".?AV") + "@".join(parts).encode("ascii") + b"@@"


def demangle(mangled: str | bytes) -> str:
    """'.?AVFoo@Bar@@' -> 'Bar::Foo'; templates and unknown forms are returned unchanged."""
    if isinstance(mangled, bytes):
        mangled = mangled.decode("ascii", "replace")
    if not (mangled.startswith(".?AV") or mangled.startswith(".?AU")) or not mangled.endswith("@@") \
            or "?$" in mangled:
        return mangled
    return "::".join(p for p in mangled[4:-2].split("@")[::-1] if p)


def _find_all(buf: bytes, needle: bytes, align: int = 1) -> Iterable[int]:
    i = buf.find(needle)
    while i != -1:
        if i % align == 0:
            yield i
        i = buf.find(needle, i + 1)


class RTTIImage:
    """RTTI queries over a PEImage. Results are RVAs (add the module base for live addresses)."""

    def __init__(self, image: PEImage):
        self.img = image
        self._data_secs = image.data_sections()
        self._rdata = [s for s in self._data_secs if not s.writable] or self._data_secs
        self._buf_cache: dict[str, bytes] = {}

    def _buf(self, s: Section) -> bytes:
        if s.name not in self._buf_cache:
            self._buf_cache[s.name] = self.img.section_data(s)
        return self._buf_cache[s.name]

    # ---- name -> type descriptor -> COL -> vtable ----
    def type_descriptors(self, class_name: str) -> list[int]:
        out = []
        for struct_kw in (False, True):
            needle = mangle(class_name, struct_kw) + b"\x00"
            for s in self._data_secs:
                for off in _find_all(self._buf(s), needle):
                    out.append(s.virtual_address + off - 0x10)
        return out

    def complete_object_locators(self, td_rva: int) -> list[tuple[int, int]]:
        """[(col_rva, offset_of_subobject)] for every COL that references the type descriptor."""
        out = []
        needle = struct.pack("<i", td_rva)
        for s in self._rdata:
            buf = self._buf(s)
            for off in _find_all(buf, needle, align=4):
                col_off = off - 0x0C
                if col_off < 0 or col_off + 0x18 > len(buf):
                    continue
                sig, sub_off, _cd, _td, _chd, self_rva = struct.unpack_from("<IIIiii", buf, col_off)
                col_rva = s.virtual_address + col_off
                if sig == COL_SIGNATURE_X64 and self_rva == col_rva:
                    out.append((col_rva, sub_off))
        return out

    def vtables_for_col(self, col_rva: int) -> list[int]:
        needle = struct.pack("<Q", self.img.image_base + col_rva)
        out = []
        for s in self._rdata:
            for off in _find_all(self._buf(s), needle, align=8):
                out.append(s.virtual_address + off + 8)
        return out

    def find_vtable(self, class_name: str) -> Optional[int]:
        """RVA of the primary (offset 0) vtable of `class_name`, None when the class has no RTTI here."""
        for td in self.type_descriptors(class_name):
            cols = sorted(self.complete_object_locators(td), key=lambda c: c[1])
            for col_rva, _sub in cols:
                vts = self.vtables_for_col(col_rva)
                if vts:
                    return vts[0]
        return None

    def find_vtables(self, class_names: Iterable[str]) -> dict[str, Optional[int]]:
        return {n: self.find_vtable(n) for n in class_names}

    # ---- vtable -> name ----
    def class_name_at_vtable(self, vtable_rva: int) -> Optional[str]:
        try:
            col_va = self.img.u64(vtable_rva - 8)
            col_rva = col_va - self.img.image_base
            sig, _o, _cd, td_rva, _chd, self_rva = struct.unpack("<IIIiii", self.img.read(col_rva, 0x18))
            if sig != COL_SIGNATURE_X64 or self_rva != col_rva:
                return None
            raw = self.img.read(td_rva + 0x10, 256)
        except (ValueError, struct.error):
            return None
        end = raw.find(b"\x00")
        return demangle(raw[:end]) if end > 0 else None


GET_CLASS_NAME_LEA_OFFSET = 63          # lea rcx,[rip+name] inside the reflected GetClassName body
_LEA_RIP = (b"\x48\x8D\x05", b"\x48\x8D\x0D", b"\x48\x8D\x15", b"\x4C\x8D\x05", b"\x4C\x8D\x0D")


class ReflectionImage:
    """KingsIsle PropertyClass reflection: vtable[0] -> (jmp thunk ->) GetClassName body whose
    `lea rcx,[rip+"ClassName"]` sits at +63. Most game classes ship a mangled type descriptor but no
    CompleteObjectLocator, so this is the anchor that identifies them; it is what the proven
    `read_type_name` reads live."""

    THUNK_WINDOW = 0x20000

    def __init__(self, image: PEImage):
        self.img = image
        self._text = image.executable_sections()
        self._rdata = [s for s in image.data_sections() if not s.writable] or image.data_sections()
        self._bufs: dict[str, bytes] = {}

    def _buf(self, s: Section) -> bytes:
        if s.name not in self._bufs:
            self._bufs[s.name] = self.img.section_data(s)
        return self._bufs[s.name]

    def name_strings(self, name: str) -> list[int]:
        needle = b"\x00" + name.encode("ascii") + b"\x00"
        return [s.virtual_address + off + 1 for s in self._rdata for off in _find_all(self._buf(s), needle)]

    def lea_refs(self, target_rva: int) -> list[int]:
        """RVAs of `lea reg,[rip+disp32]` whose target is target_rva (searched by displacement, not by index)."""
        out = []
        for s in self._text:
            buf = self._buf(s)
            for op in _LEA_RIP:
                # disp = target - (site + 7)  ->  search every site whose disp matches: scan op occurrences
                i = buf.find(op)
                while i != -1:
                    if i + 7 <= len(buf):
                        disp = struct.unpack_from("<i", buf, i + 3)[0]
                        if s.virtual_address + i + 7 + disp == target_rva:
                            out.append(s.virtual_address + i)
                    i = buf.find(op, i + 1)
        return out

    def _code_refs(self, func_rva: int) -> list[int]:
        """Slots in read-only data holding func (or a jmp thunk to func) as an absolute pointer."""
        def qword_slots(rva):
            needle = struct.pack("<Q", self.img.image_base + rva)
            return [s.virtual_address + off for s in self._rdata for off in _find_all(self._buf(s), needle, 8)]
        slots = qword_slots(func_rva)
        if slots:
            return slots
        for s in self._text:
            buf = self._buf(s)
            lo = max(0, func_rva - s.virtual_address - self.THUNK_WINDOW)
            hi = min(len(buf) - 5, func_rva - s.virtual_address + self.THUNK_WINDOW)
            i = buf.find(b"\xE9", lo, hi)
            while i != -1:
                if s.virtual_address + i + 5 + struct.unpack_from("<i", buf, i + 1)[0] == func_rva:
                    slots += qword_slots(s.virtual_address + i)
                i = buf.find(b"\xE9", i + 1, hi)
        return slots

    def find_vtable(self, class_name: str) -> Optional[int]:
        for name_rva in self.name_strings(class_name):
            for lea in self.lea_refs(name_rva):
                func = lea - GET_CLASS_NAME_LEA_OFFSET
                if self.img.read(func - 1, 1) not in (b"\xCC", b"\xC3"):     # must start a function
                    continue
                for slot in self._code_refs(func):
                    if self.class_name_at_vtable(slot) == class_name:
                        return slot
        return None

    def find_vtables(self, class_names: Iterable[str]) -> dict[str, Optional[int]]:
        return {n: self.find_vtable(n) for n in class_names}

    def class_name_at_vtable(self, vtable_rva: int) -> Optional[str]:
        try:
            func = self.img.u64(vtable_rva) - self.img.image_base
            head = self.img.read(func, 5)
            if head[:1] == b"\xE9":
                func = func + 5 + struct.unpack("<i", head[1:5])[0]
            lea = func + GET_CLASS_NAME_LEA_OFFSET
            if self.img.read(lea, 3) not in _LEA_RIP:
                return None
            target = lea + 7 + self.img.i32(lea + 3)
            raw = self.img.read(target, 96)
        except (ValueError, struct.error):
            return None
        end = raw.find(b"\x00")
        try:
            name = raw[:end].decode("ascii") if end > 0 else ""
        except UnicodeDecodeError:
            return None
        return name if name.isidentifier() else None


def find_class_vtable(image: PEImage, class_name: str) -> tuple[Optional[int], str]:
    """(vtable RVA, source) trying the reflected GetClassName first, then MSVC RTTI."""
    vt = ReflectionImage(image).find_vtable(class_name)
    if vt is not None:
        return vt, "reflection"
    vt = RTTIImage(image).find_vtable(class_name)
    return (vt, "msvc-rtti") if vt is not None else (None, "missing")


def class_name_of_object(memory, obj_address: int, module_base: int) -> Optional[str]:
    """Live RTTI name of a polymorphic object (`memory` is an erebus_core MemoryView). None when it isn't one."""
    from .errors import MemoryReadError
    try:
        vtable = memory.read_ptr(obj_address)
        col = memory.read_ptr(vtable - 8)
        if memory.read_u32(col) != COL_SIGNATURE_X64:
            return None
        td_rva = memory.read_i32(col + 0x0C)
        name = memory.read_cstring(module_base + td_rva + 0x10, 256, "ascii")
    except MemoryReadError:
        return None
    return demangle(name) if name.startswith(".?A") else None
