"""OrderedWorlds: the client's world list (std::vector<std::wstring>, newest first) on the native engine.

Locating the object is patch-resilient: the GameClient is scanned for a pointer whose object has the
OrderedWorlds vtable discovered offline (build profile); the field offset found that way is cached in the profile,
and the last known offset (0x227D0 on the IT build) is only a hint tried first.
"""
from __future__ import annotations

import struct
from typing import Optional

from .errors import MemoryReadError
from .process import MemoryView, is_user_ptr

ORDERED_WORLDS_HINT = 0x227D0
COUNT_OFF, BEGIN_OFF, END_OFF = 0x58, 0x60, 0x68
WSTR_SIZE = 32
MAX_WORLDS, MAX_NAME = 128, 64
GAMECLIENT_SPAN = 0x28000


def read_ordered_worlds(mem: MemoryView, obj: int) -> list[str]:
    """Names in the OrderedWorlds object at `obj` ([] when the layout doesn't hold). Never follows a dirty pointer."""
    try:
        count = mem.read_i32(obj + COUNT_OFF)
        names = mem.read_std_vector(obj + BEGIN_OFF, WSTR_SIZE, reader=mem.read_std_wstring, max_items=MAX_WORLDS)
    except MemoryReadError:
        return []
    if 0 < count <= MAX_WORLDS and count != len(names):
        return []
    if any(not n or len(n) > MAX_NAME or not n.isprintable() for n in names):
        return []
    return names


def find_object_field(mem: MemoryView, owner: int, vtable_va: int, span: int = GAMECLIENT_SPAN,
                      hint: Optional[int] = None, chunk: int = 0x4000) -> Optional[int]:
    """Offset inside `owner` of the first pointer to an object whose vtable is `vtable_va` (hint checked first)."""
    def is_target(ptr: int) -> bool:
        if not is_user_ptr(ptr):
            return False
        try:
            return mem.read_u64(ptr) == vtable_va
        except MemoryReadError:
            return False

    if hint is not None:
        try:
            if is_target(mem.read_u64(owner + hint)):
                return hint
        except MemoryReadError:
            pass
    def blobs():
        for base in range(0, span, chunk):
            try:
                yield base, mem.read_bytes(owner + base, min(chunk, span - base))
                continue
            except MemoryReadError:
                pass
            for page in range(base, min(base + chunk, span), 0x1000):     # partially readable chunk: per page
                try:
                    yield page, mem.read_bytes(owner + page, min(0x1000, span - page))
                except MemoryReadError:
                    continue

    for base, blob in blobs():
        for i in range(0, len(blob) - 7, 8):
            p = struct.unpack_from("<Q", blob, i)[0]
            if is_user_ptr(p) and is_target(p):
                return base + i
    return None


def locate_ordered_worlds(mem: MemoryView, gameclient: int, module_base: int, profile=None) -> Optional[int]:
    """Address of the OrderedWorlds object; updates `profile` with the discovered GameClient field offset."""
    cached = profile.field_value("gameclient.ordered_worlds") if profile else None
    vt_rva = profile.vtable_rva("OrderedWorlds") if profile else None
    if cached is not None:
        try:
            ptr = mem.read_u64(gameclient + cached)
            if is_user_ptr(ptr) and (vt_rva is None or mem.read_u64(ptr) == module_base + vt_rva):
                return ptr
        except MemoryReadError:
            pass
    if vt_rva is None:
        try:
            ptr = mem.read_u64(gameclient + ORDERED_WORLDS_HINT)
        except MemoryReadError:
            return None
        return ptr if is_user_ptr(ptr) else None
    off = find_object_field(mem, gameclient, module_base + vt_rva, hint=ORDERED_WORLDS_HINT)
    if off is None:
        return None
    if profile is not None:
        profile.fields["gameclient.ordered_worlds"] = {"value": off, "source": "vtable scan"}
        try:
            profile.save()
        except OSError:
            pass
    return mem.read_u64(gameclient + off)
