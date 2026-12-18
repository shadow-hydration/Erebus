"""World lists: one static catalogue (up to Ahmarra) + the live list read from the client (`OrderedWorlds`).

Live layout (Wizard101 IT, confirmed by the offset report): `GameClient+0x227D0` points at the OrderedWorlds object;
  +0x58 : element count (0x1B = 27)
  +0x60 : std::vector<std::wstring> begin, +0x68 : end   (MSVC x64 wstring = 32 bytes:
          [0x00] 16-byte union {wchar_t buf[8] | wchar_t* ptr}, [0x10] size (u64), [0x18] capacity (u64); heap when cap >= 8)
The vector is stored newest-first (element [0] = "Ahmarra")."""
from __future__ import annotations

import struct
from typing import Awaitable, Callable, Iterable

PTR_MIN, PTR_MAX = 0x10000, 0x7FFFFFFFFFFF
ORDERED_WORLDS_GC_OFFSET = 0x227D0
COUNT_OFF, BEGIN_OFF, END_OFF = 0x58, 0x60, 0x68
WSTR_SIZE = 32
SSO_CAP = 8                      # wchar_t chars that fit inline (cap < 8 -> inline buffer)
MAX_WORLDS, MAX_NAME = 128, 64

# Static catalogue, game order (matches the shipped Teleports catalogue). Live-only worlds are appended after these.
STATIC_WORLDS = ("WizardCity", "Krokotopia", "Marleybone", "MooShu", "DragonSpire", "Grizzleheim", "Celestia", "Wysteria",
                 "Zafaria", "Avalon", "Azteca", "Khrysalis", "Polaris", "Mirage", "Empyrea", "Karamelle", "Lemuria",
                 "Novus", "Wallaru", "Aquila", "Arcanum", "Darkmoor", "Ahmarra")

_live: list[str] = []


def set_live(names: Iterable[str]):
    """Remember the worlds read from the client (empty / invalid input leaves the previous list untouched)."""
    clean = [n for n in (str(x).strip() for x in names or []) if n and len(n) <= MAX_NAME and n.isprintable()]
    if clean:
        _live[:] = list(dict.fromkeys(clean))


def live() -> list[str]:
    return list(_live)


def all_worlds() -> list[str]:
    """Static catalogue in game order, then live worlds that are not in it (nothing is invented, nothing dropped)."""
    out = list(STATIC_WORLDS)
    seen = {w.lower() for w in out}
    for w in _live:
        if w.lower() not in seen:
            out.append(w)
            seen.add(w.lower())
    return out


def _valid(p: int) -> bool:
    return PTR_MIN < p < PTR_MAX


def decode_wstring(raw32: bytes, read: Callable[[int, int], bytes]) -> str | None:
    """MSVC x64 std::wstring (32 bytes) -> text; None when the fields are not credible."""
    if len(raw32) < WSTR_SIZE:
        return None
    size, cap = struct.unpack_from("<QQ", raw32, 16)
    if size == 0 or size > MAX_NAME or cap < size or cap > 0x1000:
        return None
    try:
        if cap >= SSO_CAP:
            ptr = struct.unpack_from("<Q", raw32, 0)[0]
            if not _valid(ptr):
                return None
            data = read(ptr, size * 2)
        else:
            data = raw32[: size * 2]
        s = bytes(data).decode("utf-16-le")
    except Exception:
        return None
    return s if s and s.isprintable() else None


def decode_world_vector(base_bytes: bytes, read: Callable[[int, int], bytes]) -> list[str]:
    """`base_bytes` = OrderedWorlds object bytes (at least 0x70); `read(addr, n)` reads process memory. [] when invalid."""
    if len(base_bytes) < END_OFF + 8:
        return []
    count = struct.unpack_from("<i", base_bytes, COUNT_OFF)[0]
    begin, end = struct.unpack_from("<QQ", base_bytes, BEGIN_OFF)
    if not (_valid(begin) and _valid(end)) or end <= begin or (end - begin) % WSTR_SIZE:
        return []
    n = (end - begin) // WSTR_SIZE
    if n > MAX_WORLDS or (0 < count <= MAX_WORLDS and count != n):
        return []
    try:
        block = bytes(read(begin, n * WSTR_SIZE))
    except Exception:
        return []
    names = []
    for i in range(n):
        s = decode_wstring(block[i * WSTR_SIZE:(i + 1) * WSTR_SIZE], read)
        if s is None:
            return []                       # one bad element = wrong layout: report nothing rather than half a list
        names.append(s)
    return names


async def read_live_worlds(client, *, rtti_name: Callable[[object, int], Awaitable[str]] | None = None) -> list[str]:
    """Worlds of the hooked client, newest first, or [] (offline / layout mismatch). Read-only, never raises."""
    try:
        from src.erebus_core.memory import resolve as R
        from src.erebus_core.memory.memory_object import DynamicMemoryObject, Primitive
        gc = client.game_client
        ptr = await gc.read_value_from_offset(ORDERED_WORLDS_GC_OFFSET, Primitive.uint64)
        if not R.valid_ptr(ptr):
            return []
        name = await (rtti_name or R.rtti_name)(client.hook_handler, ptr)
        if name and "OrderedWorlds" not in name:
            return []

        class _R(DynamicMemoryObject):
            pass
        r = _R(client.hook_handler, ptr)

        async def _read(addr, n):
            return bytes(await r.read_bytes(addr, n))
        head = await _read(ptr, END_OFF + 8)
        begin, end = struct.unpack_from("<QQ", head, BEGIN_OFF)
        n = (end - begin) // WSTR_SIZE if _valid(begin) and end > begin else 0
        if not 0 < n <= MAX_WORLDS:
            return []
        # pre-read everything (the decoder is synchronous): vector block + every heap string
        block = await _read(begin, n * WSTR_SIZE)
        cache = {begin: block}
        for i in range(n):
            raw = block[i * WSTR_SIZE:(i + 1) * WSTR_SIZE]
            size, cap = struct.unpack_from("<QQ", raw, 16)
            p = struct.unpack_from("<Q", raw, 0)[0]
            if cap >= SSO_CAP and _valid(p) and 0 < size <= MAX_NAME:
                cache[p] = await _read(p, size * 2)

        def read(addr, nbytes):
            if addr in cache:
                return cache[addr][:nbytes]
            raise KeyError(addr)
        return decode_world_vector(head, read)
    except Exception:
        return []


def hub_zone(world: str) -> str:
    """First zone of `world` in the shipped teleport catalogue (prefers a *_Z00_* hub zone); '' when unknown."""
    try:
        from src.teleports import TeleportBook
        zs = [z for z, _n in TeleportBook().zones(world)]
    except Exception:
        return ""
    hub = [z for z in zs if "_Z00" in z or z.lower().endswith("hub")]
    return (hub or zs or [""])[0]
