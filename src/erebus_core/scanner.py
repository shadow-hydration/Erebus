"""AOB scanner and minimal PE32+ parser (stdlib `re` + `struct`, no pefile / regex modules).

Patterns can be written two ways and compile to the same `re` bytes pattern:
  * IDA style text:  "48 8B 05 ?? ?? ?? ?? 48 85 C0"   (`?` / `??` = any byte)
  * regex bytes:     rb"\\x48\\x8B\\x05....\\x48\\x85\\xC0"  (the form the proven ported signatures use)
Scans run over executable sections by default (much faster than walking every region of the process and immune
to matches in heap copies of code).
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field
from typing import Iterable, Optional, Union

from .errors import PatternFailed, PatternMultipleResults

IMAGE_SCN_MEM_EXECUTE = 0x20000000
IMAGE_SCN_CNT_CODE = 0x00000020
IMAGE_SCN_MEM_READ = 0x40000000
IMAGE_SCN_MEM_WRITE = 0x80000000

PatternLike = Union[str, bytes, "re.Pattern[bytes]"]
_HEX = re.compile(r"^[0-9A-Fa-f]{2}$")


def compile_pattern(pattern: PatternLike) -> "re.Pattern[bytes]":
    """IDA-style text or regex bytes -> compiled bytes regex (DOTALL so `.` matches every byte)."""
    if isinstance(pattern, re.Pattern):
        return pattern
    if isinstance(pattern, str):
        parts = []
        for tok in pattern.split():
            if tok in ("?", "??"):
                parts.append(b".")
            elif _HEX.match(tok):
                parts.append(re.escape(bytes([int(tok, 16)])))
            else:
                raise ValueError(f"bad AOB token {tok!r} in {pattern!r}")
        return re.compile(b"".join(parts), re.DOTALL)
    return re.compile(bytes(pattern), re.DOTALL)


SCAN_CHUNK = 1 << 20            # bytes searched per C call
SCAN_OVERLAP = 4096             # window past the chunk so a match starting near its end is still found whole


def iter_match_starts(rx: "re.Pattern[bytes]", buf, chunk: int = SCAN_CHUNK, overlap: int = SCAN_OVERLAP):
    """Start offsets of `rx.finditer(buf)` (same non-overlapping hits), searched in `chunk`-sized windows.

    `re` holds the GIL for a whole finditer step, so one search over a 40-200 MB region kept the asyncio backend
    thread frozen even from an executor thread (v1.1.0: "[loop] event loop stalled for 2.2s / 3.6s" while two
    clients hooked). Windows bound each C call to ~1 MB: the interpreter can switch threads between them. pos/endpos
    slice without copying. A match is owned by the window where it starts; matches longer than `overlap` (never true
    for AOB signatures) are the only case that can differ from a single pass."""
    n = len(buf)
    start, next_pos = 0, 0
    while start < n:
        own_end = min(start + chunk, n)
        for m in rx.finditer(buf, max(start, next_pos), min(own_end + overlap, n)):
            if m.start() >= own_end:
                break
            yield m.start()
            next_pos = m.end() if m.end() > m.start() else m.start() + 1
        start = own_end


def find_all(data: bytes, pattern: PatternLike, base: int = 0, limit: int | None = None) -> list[int]:
    rx = compile_pattern(pattern)
    out = []
    for s in iter_match_starts(rx, data):
        out.append(base + s)
        if limit is not None and len(out) >= limit:
            break
    return out


def find_unique(data: bytes, pattern: PatternLike, base: int = 0) -> int:
    hits = find_all(data, pattern, base, limit=2)
    if not hits:
        raise PatternFailed(pattern)
    if len(hits) > 1:
        raise PatternMultipleResults(f"pattern {pattern!r} is not unique")
    return hits[0]


def rip_target(instr_addr: int, disp: int, instr_len: int) -> int:
    """Target of a RIP-relative operand: next instruction address + signed displacement."""
    return instr_addr + instr_len + disp


@dataclass(frozen=True)
class Section:
    name: str
    virtual_address: int
    virtual_size: int
    raw_offset: int
    raw_size: int
    characteristics: int

    @property
    def executable(self) -> bool:
        return bool(self.characteristics & (IMAGE_SCN_MEM_EXECUTE | IMAGE_SCN_CNT_CODE))

    @property
    def writable(self) -> bool:
        return bool(self.characteristics & IMAGE_SCN_MEM_WRITE)

    def contains_rva(self, rva: int) -> bool:
        return self.virtual_address <= rva < self.virtual_address + max(self.virtual_size, self.raw_size)


@dataclass
class PEImage:
    """PE32+ image. `data` is either the raw file (mapped=False) or a memory image indexed by RVA (mapped=True)."""
    data: bytes
    mapped: bool = False
    image_base: int = 0
    size_of_image: int = 0
    timestamp: int = 0
    machine: int = 0
    sections: list[Section] = field(default_factory=list)

    @classmethod
    def parse(cls, data: bytes, mapped: bool = False) -> "PEImage":
        if data[:2] != b"MZ":
            raise ValueError("not a PE image (no MZ header)")
        e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
        if data[e_lfanew:e_lfanew + 4] != b"PE\x00\x00":
            raise ValueError("not a PE image (no PE signature)")
        coff = e_lfanew + 4
        machine, nsec, timestamp = struct.unpack_from("<HHI", data, coff)
        opt_size = struct.unpack_from("<H", data, coff + 16)[0]
        opt = coff + 20
        magic = struct.unpack_from("<H", data, opt)[0]
        if magic != 0x20B:
            raise ValueError("only PE32+ (x64) images are supported")
        image_base = struct.unpack_from("<Q", data, opt + 24)[0]
        size_of_image = struct.unpack_from("<I", data, opt + 56)[0]
        img = cls(data=data, mapped=mapped, image_base=image_base, size_of_image=size_of_image,
                  timestamp=timestamp, machine=machine)
        sec = opt + opt_size
        for i in range(nsec):
            off = sec + i * 40
            name = data[off:off + 8].rstrip(b"\x00").decode("ascii", "replace")
            vsize, va, rsize, rptr = struct.unpack_from("<IIII", data, off + 8)
            chars = struct.unpack_from("<I", data, off + 36)[0]
            img.sections.append(Section(name, va, vsize, rptr, rsize, chars))
        img._opt = opt
        return img

    @classmethod
    def from_file(cls, path) -> "PEImage":
        with open(path, "rb") as fh:
            return cls.parse(fh.read(), mapped=False)

    # ---- addressing ----
    def section_of(self, rva: int) -> Optional[Section]:
        return next((s for s in self.sections if s.contains_rva(rva)), None)

    def rva_to_offset(self, rva: int) -> int:
        if self.mapped:
            return rva
        s = self.section_of(rva)
        if s is None:
            if rva < (self.sections[0].raw_offset if self.sections else len(self.data)):
                return rva                       # headers
            raise ValueError(f"RVA {rva:#x} is outside every section")
        return s.raw_offset + (rva - s.virtual_address)

    def offset_to_rva(self, offset: int, section: Section) -> int:
        return offset if self.mapped else section.virtual_address + (offset - section.raw_offset)

    def read(self, rva: int, size: int) -> bytes:
        off = self.rva_to_offset(rva)
        return bytes(self.data[off:off + size])

    def u32(self, rva: int) -> int:
        return struct.unpack("<I", self.read(rva, 4))[0]

    def i32(self, rva: int) -> int:
        return struct.unpack("<i", self.read(rva, 4))[0]

    def u64(self, rva: int) -> int:
        return struct.unpack("<Q", self.read(rva, 8))[0]

    def section_data(self, section: Section) -> bytes:
        if self.mapped:
            return bytes(self.data[section.virtual_address:section.virtual_address + section.virtual_size])
        return bytes(self.data[section.raw_offset:section.raw_offset + section.raw_size])

    def executable_sections(self) -> list[Section]:
        return [s for s in self.sections if s.executable]

    def data_sections(self) -> list[Section]:
        return [s for s in self.sections if not s.executable]

    # ---- scanning (results are RVAs) ----
    def scan(self, pattern: PatternLike, sections: Iterable[Section] | None = None,
             limit: int | None = None) -> list[int]:
        out: list[int] = []
        for s in (self.executable_sections() if sections is None else sections):
            buf = self.section_data(s)
            for hit in find_all(buf, pattern, 0, None if limit is None else limit - len(out)):
                out.append(s.virtual_address + hit)
            if limit is not None and len(out) >= limit:
                break
        return out

    def scan_unique(self, pattern: PatternLike, sections: Iterable[Section] | None = None) -> int:
        hits = self.scan(pattern, sections, limit=2)
        if not hits:
            raise PatternFailed(pattern)
        if len(hits) > 1:
            raise PatternMultipleResults(f"pattern {pattern!r} is not unique")
        return hits[0]

    # ---- exports ----
    def exports(self) -> dict[str, int]:
        """Export name -> RVA (ordinal-only entries as 'Ordinal N')."""
        dd_rva, dd_size = struct.unpack_from("<II", self.data, self._opt + 112)
        if not dd_rva:
            return {}
        base_ord, nfuncs, nnames, funcs, names, ords = struct.unpack("<IIIIII", self.read(dd_rva + 16, 24))
        out: dict[str, int] = {}
        named = set()
        for i in range(nnames):
            name_rva = self.u32(names + i * 4)
            ordinal = struct.unpack("<H", self.read(ords + i * 2, 2))[0]
            raw = self.read(name_rva, 256)
            name = raw[: raw.find(b"\x00")].decode("ascii", "replace")
            out[name] = self.u32(funcs + ordinal * 4)
            named.add(ordinal)
        for i in range(nfuncs):
            if i not in named:
                out[f"Ordinal {base_ord + i}"] = self.u32(funcs + i * 4)
        return out


def read_module_image(process, module) -> PEImage:
    """Copy a loaded module (headers + sections) out of a process as a mapped PEImage."""
    head = process.read_bytes(module.lpBaseOfDll, 0x1000)
    probe = PEImage.parse(head, mapped=True)
    buf = bytearray(max(probe.size_of_image, len(head)))
    buf[: len(head)] = head
    for s in probe.sections:
        size = max(s.virtual_size, 0)
        if not size:
            continue
        try:
            buf[s.virtual_address:s.virtual_address + size] = process.read_bytes(module.lpBaseOfDll + s.virtual_address,
                                                                                 size)
        except Exception:
            continue          # unreadable (guard) pages: leave zeros
    img = PEImage.parse(bytes(buf), mapped=True)
    img.image_base = module.lpBaseOfDll
    return img


def scan_process_module(process, module_name: str, pattern: PatternLike, return_multiple: bool = False,
                        executable_only: bool = False):
    """Scan the committed readable regions of a module in a live process (absolute addresses)."""
    module = process.module_from_name(module_name)
    if module is None:
        raise ValueError(f"{module_name} module not found.")
    rx = compile_pattern(pattern)
    found: list[int] = []
    for r in process.regions(module.lpBaseOfDll, module.lpBaseOfDll + module.SizeOfImage):
        ok = r.executable if executable_only else r.readable
        if not ok:
            continue
        try:
            buf = process.read_bytes(r.BaseAddress, r.RegionSize)
        except Exception:
            continue
        found.extend(r.BaseAddress + s for s in iter_match_starts(rx, buf))
        if not return_multiple and len(found) > 1:
            break
    return found
