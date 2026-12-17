"""Pure byte decoding for the RE Studio memory viewer (no wizwalker, no Qt): typed rows, diff, struct export."""
from __future__ import annotations

import math
import re
import struct
from dataclasses import dataclass, field

PTR_MIN, PTR_MAX = 0x100000000, 0x7FFFFFFFFFFF   # 64-bit user-mode heap/module addresses (hi dword != 0)
ROW = 8                       # bytes per grid row
_RUN_U8 = re.compile(rb"[\x20-\x7e]{4,}")
_RUN_U16 = re.compile(rb"(?:[\x20-\x7e]\x00){4,}")


def is_ptr(v: int) -> bool:
    return PTR_MIN <= v <= PTR_MAX


def is_float_like(raw: int, f: float) -> bool:
    """A dword that is more plausibly a float than an integer (never for 0 / small ints)."""
    if raw < 0x10000 or raw >= 0xFFFF0000 or not math.isfinite(f):
        return False
    return 1e-4 <= abs(f) <= 1e7


def strings_in(data: bytes) -> list[tuple[int, str, str]]:
    """[(offset, 'u8'|'u16', text)] printable runs >= 4 chars."""
    out = [(m.start(), "u8", m.group().decode("ascii")) for m in _RUN_U8.finditer(data)]
    out += [(m.start(), "u16", m.group().decode("utf-16-le")) for m in _RUN_U16.finditer(data)]
    return sorted(out)


@dataclass
class Row:
    off: int
    raw: bytes
    i32: tuple = ()
    u64: int = 0
    f32: tuple = ()
    ptr: int = 0
    text: str = ""
    changed: tuple = ()               # one bool per byte
    rtti: str = ""

    @property
    def hex(self) -> str:
        return self.raw.hex(" ").upper()

    @property
    def is_changed(self) -> bool:
        return any(self.changed)


def decode_rows(data: bytes, prev: bytes | None = None, rtti: dict | None = None) -> list[Row]:
    """8-byte rows with Int32 x2 / UInt64 / Float x2 / pointer / string-run columns; `prev` marks changed bytes."""
    runs: dict[int, str] = {}
    for off, kind, text in strings_in(data):
        runs.setdefault(off // ROW, f"{kind}:{text[:40]}")
    rows = []
    for off in range(0, len(data), ROW):
        raw = bytes(data[off:off + ROW])
        pad = raw.ljust(ROW, b"\x00")
        i32 = struct.unpack("<2i", pad)
        u64 = struct.unpack("<Q", pad)[0]
        f32 = struct.unpack("<2f", pad)
        if prev is not None and len(prev) >= off + len(raw):
            old = prev[off:off + len(raw)]
            changed = tuple(a != b for a, b in zip(raw, old))
        else:
            changed = (False,) * len(raw)
        rows.append(Row(off, raw, i32, u64, f32, u64 if is_ptr(u64) else 0, runs.get(off // ROW, ""), changed,
                        (rtti or {}).get(off, "")))
    return rows


def changed_offsets(old: bytes, new: bytes) -> list[int]:
    return [i for i, (a, b) in enumerate(zip(old, new)) if a != b]


def ptr_candidates(data: bytes) -> list[int]:
    """Row offsets whose qword looks like a pointer (candidates for RTTI resolution)."""
    return [o for o in range(0, len(data) - 7, ROW) if is_ptr(struct.unpack_from("<Q", data, o)[0])]


# ---------------------------------------------------------------- struct export
def _fields(data: bytes, rtti: dict | None = None):
    """[(offset, size, kind, comment)] kind in ptr/f32/i32."""
    out, off = [], 0
    rtti = rtti or {}
    while off + 4 <= len(data):
        if off % 8 == 0 and off + 8 <= len(data):
            q = struct.unpack_from("<Q", data, off)[0]
            if is_ptr(q):
                out.append((off, 8, "ptr", rtti.get(off, "")))
                off += 8
                continue
        raw = struct.unpack_from("<I", data, off)[0]
        f = struct.unpack_from("<f", data, off)[0]
        out.append((off, 4, "f32" if is_float_like(raw, f) else "i32", ""))
        off += 4
    return out


def _name(off: int, kind: str) -> str:
    return f"{kind}_{off:03X}"


def to_python_struct(name: str, data: bytes, rtti: dict | None = None) -> str:
    ctype = {"ptr": "c_uint64", "f32": "c_float", "i32": "c_int32"}
    lines = [f"class {name}(ctypes.Structure):", "    _pack_ = 1", "    _fields_ = ["]
    for off, _size, kind, note in _fields(data, rtti):
        lines.append(f'        ("{_name(off, kind)}", ctypes.{ctype[kind]}),  # +0x{off:X}' + (f" -> {note}" if note else ""))
    lines.append("    ]")
    return "\n".join(lines)


def to_c_struct(name: str, data: bytes, rtti: dict | None = None) -> str:
    ctype = {"ptr": "uint64_t", "f32": "float", "i32": "int32_t"}
    lines = [f"struct {name} {{"]
    for off, _size, kind, note in _fields(data, rtti):
        lines.append(f"    {ctype[kind]} {_name(off, kind)};  // +0x{off:X}" + (f" -> {note}" if note else ""))
    lines.append("};")
    return "\n".join(lines)


def offsets_text(rows: list[Row], base: int = 0) -> str:
    """Changed rows as '+0xOFF  old-hex' lines for pasting into notes."""
    return "\n".join(f"+0x{r.off:X}  {r.hex}" + (f"  [{r.rtti}]" if r.rtti else "") for r in rows if r.is_changed)


def parse_addr(text: str) -> int:
    t = (text or "").strip().replace("`", "").replace("_", "")
    return int(t, 16) if t.lower().startswith("0x") or re.search(r"[a-fA-F]", t) else int(t or "0")
