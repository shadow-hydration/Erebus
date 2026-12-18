"""Structural offset resolution for builds whose layouts shifted (Wizard101 IT vs US).

Validation only, no hard-coded second set of offsets: pointers must lie in user space, objects must carry the
expected RTTI name, floats must be finite and inside a sensible range. Results are cached per (pid, kind)."""
from __future__ import annotations

import asyncio
import math
import struct
import time
from typing import Awaitable, Callable, Optional

PTR_MIN, PTR_MAX = 0x10000, 0x7FFFFFFFFFFF
COORD_LIMIT = 1e6          # |x|,|y|,|z| in world units
ANGLE_LIMIT = 1e3          # radians (already generous)
MIN_NONZERO = 1e-9         # smaller non-zero magnitudes are reinterpreted ints/pointers, not coordinates
DASH = "—"

_cache: dict[tuple, int] = {}


def valid_ptr(p) -> bool:
    return isinstance(p, int) and PTR_MIN < p < PTR_MAX


def sane_float(v, limit: float = COORD_LIMIT) -> bool:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return False
    return math.isfinite(v) and abs(v) < limit and (v == 0.0 or abs(v) >= MIN_NONZERO)


def sane_triple(vals, limit: float = COORD_LIMIT) -> bool:
    return len(vals) == 3 and all(sane_float(v, limit) for v in vals)


def fmt_coord(v) -> str:
    """'123.457' or an em dash when the value is not a believable coordinate (never scientific notation)."""
    return f"{float(v):.3f}" if sane_float(v) else DASH


def fmt_triple(vals, sep: str = ", ") -> str:
    vals = tuple(vals)
    return sep.join(fmt_coord(v) for v in vals) if sane_triple(vals) else sep.join([DASH] * 3)


def scan_float_triples(blob: bytes, limit: float = COORD_LIMIT, step: int = 4) -> list[int]:
    """Offsets in blob where 3 consecutive float32 are sane with at least 2 non-zero (zero padding is not data)."""
    out = []
    for off in range(0, len(blob) - 11, step):
        t = struct.unpack_from("<3f", blob, off)
        if sane_triple(t, limit) and sum(1 for v in t if v) >= 2:
            out.append(off)
    return out


def pick_best(blob: bytes, candidates: list[int], default: int) -> Optional[int]:
    """Most populated triple first (3 non-zero beats 2), then the one closest to the default offset."""
    def nz(o): return sum(1 for v in struct.unpack_from("<3f", blob, o) if v)
    return min(candidates, key=lambda o: (-nz(o), abs(o - default), o)) if candidates else None


def is_duel_name(name: str) -> bool:
    return bool(name) and "Duel" in name and "Manager" not in name and "Modifier" not in name


def is_participant_name(name: str) -> bool:
    return bool(name) and "Participant" in name


def _pid(hook_handler) -> int:
    return int(getattr(getattr(hook_handler, "process", None), "process_id", 0) or 0)


# ------------------------------------------------------------------ RTTI
async def rtti_name(hook_handler, addr: int) -> str:
    """RTTI class name of the object at addr, '' when unreadable/invalid. Never raises."""
    if not valid_ptr(addr):
        return ""
    try:
        from src.erebus_core.memory.memory_object import DynamicMemoryObject, PropertyClass

        class _P(DynamicMemoryObject, PropertyClass):
            pass
        name = await _P(hook_handler, addr).read_type_name()
        return name if name and name.isprintable() else ""
    except Exception:
        return ""


# ------------------------------------------------------------------ CombatParticipant layout (US legacy vs IT)
# Wizard101 IT (WizardGraphicalClient.exe, Wizard_1_620_0_Live): offsets taken from the game's own reflection table
# (property name -> offset registered in code, read-only audit of the binary). owner id 0x70, template 0x78,
# is_player 0x80, zone 0x88, team 0x90, school 0x94, pip count 0x98, stunned 0xbc, original team 0xe0 and the whole
# GameStats / CoreObject layouts are IDENTICAL to the legacy table. A block of CombatParticipant fields sits 8 bytes
# later on IT (and boss_mob / minion_level 8 bytes earlier). Only these fields are overridden, and only when a runtime
# probe proves the layout (the GameStats pointer lives at the IT offset and not at the legacy one).
IT_PARTICIPANT = {"player_health": 252, "max_player_health": 256, "hand": 272, "game_stats": 328, "is_minion": 416,
                  "boss_mob": 683, "minion_level": 900}   # hand +0x110 confirmed live on IT (legacy 264)
GAME_STATS_LEGACY, GAME_STATS_IT = 320, IT_PARTICIPANT["game_stats"]
_layout_cache: dict[int, str] = {}


async def participant_layout(participant) -> str:
    """'it' | 'legacy' for the process behind `participant`. Conclusive probes are cached per pid; an inconclusive one
    (null / unreadable GameStats pointer on both candidates) returns 'legacy' without caching: behaviour unchanged."""
    hh = participant.hook_handler
    pid = _pid(hh)
    if pid in _layout_cache:
        return _layout_cache[pid]
    found = set()
    for name, off in (("it", GAME_STATS_IT), ("legacy", GAME_STATS_LEGACY)):
        try:
            from src.erebus_core.memory.memory_object import Primitive
            ptr = await participant.read_value_from_offset(off, Primitive.int64)
        except Exception:
            continue
        if valid_ptr(ptr) and "GameStats" in await rtti_name(hh, ptr):
            found.add(name)
    if len(found) == 1:
        _layout_cache[pid] = next(iter(found))
        return _layout_cache[pid]
    return "legacy"


async def participant_field_offset(participant, field: str, legacy: int) -> int:
    return IT_PARTICIPANT[field] if field in IT_PARTICIPANT and await participant_layout(participant) == "it" else legacy


# ------------------------------------------------------------------ vec3 (position / orientation)
async def resolve_vec3(obj, kind: str, default: int, span: int = 0x100, limit: float = COORD_LIMIT,
                       after: Optional[int] = None) -> tuple[int, tuple]:
    """(offset, (a,b,c)) of a float triple in `obj`: the default offset when sane, else the nearest sane
    candidate (or `after`, the offset right behind a resolved position). Falls back to default when nothing fits."""
    base = await obj.read_base_address()
    blob = bytes(await obj.read_bytes(base, span))
    key = (_pid(obj.hook_handler), kind)
    tries = [o for o in (_cache.get(key), default) if o is not None]
    if after is not None:
        tries.insert(0, after)
    zero_ok = None
    for off in tries:
        if off + 12 <= len(blob):
            t = struct.unpack_from("<3f", blob, off)
            if sane_triple(t, limit):
                if any(t):
                    _cache[key] = off
                    return off, t
                zero_ok = zero_ok if zero_ok is not None else off     # all-zero: only if nothing better exists
    best = pick_best(blob, scan_float_triples(blob, limit), default)
    if best is None:
        off = zero_ok if zero_ok is not None else default
        return off, struct.unpack_from("<3f", blob, off)
    _cache[key] = best
    return best, struct.unpack_from("<3f", blob, best)


# ------------------------------------------------------------------ duel participants
async def find_participant_vector(hook_handler, duel_base: int, default: int = 80, span: int = 0x200):
    """(offset, [participant ptrs]) of the std::vector<SharedPointer<CombatParticipant>> inside a Duel, or None.
    Each 16-byte element's first qword must point at an object whose RTTI name contains 'Participant'."""
    from src.erebus_core.memory.memory_object import DynamicMemoryObject

    class _R(DynamicMemoryObject):
        pass
    r = _R(hook_handler, duel_base)
    blob = bytes(await r.read_bytes(duel_base, span))
    key = (_pid(hook_handler), "participants")
    order = [o for o in (_cache.get(key), default) if o is not None]
    order += [o for o in range(0, span - 16, 8) if o not in order]
    for off in order:
        if off + 16 > len(blob):
            continue
        begin, end = struct.unpack_from("<QQ", blob, off)
        n = (end - begin) // 16 if end > begin else 0
        if not (valid_ptr(begin) and valid_ptr(end) and (end - begin) % 16 == 0 and 1 <= n <= 32):
            continue
        try:
            raw = bytes(await r.read_bytes(begin, n * 16))
        except Exception:
            continue
        ptrs = [struct.unpack_from("<Q", raw, i * 16)[0] for i in range(n)]
        if all(valid_ptr(p) for p in ptrs) and is_participant_name(await rtti_name(hook_handler, ptrs[0])):
            _cache[key] = off
            return off, ptrs
    return None


async def participant_offset(duel, default: int = 80) -> int:
    base = await duel.read_base_address()
    if not valid_ptr(base):
        return default
    found = await find_participant_vector(duel.hook_handler, base, default)
    return found[0] if found else default


# ------------------------------------------------------------------ CombatantControl window -> participant
# The legacy CombatantControl keeps its CombatParticipant pointer at window+1888. On a shifted build that slot can hold
# a small integer / foreign pointer (reads then fail at 0x1+off, 0x200000000+off). A window pointer is only accepted when
# it is user-space AND its RTTI is a Participant; otherwise the slot is found structurally: the qword inside the window
# that equals one of the Duel's own participant pointers (vector validated by RTTI in find_participant_vector).
WINDOW_PARTICIPANT_LEGACY = 1888
WINDOW_SCAN_SPAN = 0x1000
_window_off: dict[int, int] = {}
_ptr_ok: dict[tuple[int, int], bool] = {}


async def _is_participant_ptr(hook_handler, ptr: int) -> bool:
    if not valid_ptr(ptr):
        return False
    key = (_pid(hook_handler), ptr)
    if key not in _ptr_ok:
        if len(_ptr_ok) > 512:
            _ptr_ok.clear()
        _ptr_ok[key] = is_participant_name(await rtti_name(hook_handler, ptr))
    return _ptr_ok[key]


async def window_participant_ptr(client, window) -> int:
    """Address of the CombatParticipant behind a CombatantControl window, 0 when it cannot be proven."""
    from src.erebus_core.memory.memory_object import Primitive
    hh = client.hook_handler
    pid = _pid(hh)
    for off in dict.fromkeys(o for o in (_window_off.get(pid), WINDOW_PARTICIPANT_LEGACY) if o is not None):
        try:
            ptr = await window.read_value_from_offset(off, Primitive.int64)
        except Exception:
            continue
        if await _is_participant_ptr(hh, ptr):
            _window_off[pid] = off
            return ptr
    try:
        duel_base = await client.duel.read_base_address()
        found = await find_participant_vector(hh, duel_base) if valid_ptr(duel_base) else None
        if not found:
            return 0
        known = set(found[1])
        base = await window.read_base_address()
        blob = bytes(await window.read_bytes(base, WINDOW_SCAN_SPAN))
    except Exception:
        return 0
    for off in range(0, len(blob) - 7, 8):
        q = struct.unpack_from("<Q", blob, off)[0]
        if q in known:
            _window_off[pid] = off
            return q
    return 0


async def diagnose_participant(hook_handler, ptr: int, span: int = 0x400) -> dict:
    """Read-only layout evidence of one CombatParticipant: {'layout', 'pointers': [(off, ptr, rtti)], 'error'}.
    Used by the RE Studio offset report while a duel is active."""
    d = {"layout": "", "pointers": [], "error": ""}
    try:
        from src.erebus_core.memory.memory_object import DynamicMemoryObject

        class _R(DynamicMemoryObject):
            pass
        r = _R(hook_handler, ptr)
        blob = bytes(await r.read_bytes(ptr, span))
        for off in range(0, len(blob) - 7, 8):
            q = struct.unpack_from("<Q", blob, off)[0]
            if valid_ptr(q):
                name = await rtti_name(hook_handler, q)
                if name:
                    d["pointers"].append((off, q, name))
        from src.erebus_core.memory.memory_objects.combat_participant import DynamicCombatParticipant
        d["layout"] = await participant_layout(DynamicCombatParticipant(hook_handler, ptr))
    except Exception as e:
        d["error"] = f"{type(e).__name__}: {e}"
    return d


# ------------------------------------------------------------------ diagnostics (RE Studio)
async def diagnose_duel(client) -> dict:
    """{'base','rtti','is_duel','participant_off','participants','phase_raw'}; every field best-effort."""
    d = {"base": 0, "rtti": "", "is_duel": False, "participant_off": None, "participants": [], "phase_raw": None,
         "error": ""}
    try:
        base = await client.duel.read_base_address()
        d["base"] = base
        if not valid_ptr(base):
            return d
        d["rtti"] = await rtti_name(client.hook_handler, base)
        d["is_duel"] = is_duel_name(d["rtti"])
        d["phase_raw"] = struct.unpack("<i", bytes(await client.duel.read_bytes(base + 196, 4)))[0]
        found = await find_participant_vector(client.hook_handler, base)
        if found:
            d["participant_off"] = found[0]
            d["participants"] = [(p, await rtti_name(client.hook_handler, p)) for p in found[1]]
    except Exception as e:
        d["error"] = f"{type(e).__name__}: {e}"
    return d


_duel_cache: dict[int, tuple[float, int]] = {}
DUEL_SCAN_TTL = 1.5
GC_SCAN_TTL = 30.0


async def find_duel_via_manager(hook_handler, manager_ptr: int, gid: int, budget: int = 250) -> int:
    """Duel object of the local player on a shifted build: breadth-first walk (depth<=4, <=`budget` RTTI checks) over the
    pointers reachable from the duel manager; a node qualifies when its RTTI is a Duel, it has a validated participant
    vector and one participant object stores the local player's global id (offset independent). 0 when none."""
    from src.erebus_core.memory.memory_object import DynamicMemoryObject

    class _R(DynamicMemoryObject):
        pass
    if not valid_ptr(manager_ptr) or not gid:
        return 0
    gid_b = struct.pack("<Q", gid & 0xFFFFFFFFFFFFFFFF)
    seen, level, checks = {manager_ptr}, [manager_ptr], 0
    if is_duel_name(await rtti_name(hook_handler, manager_ptr)):       # the root itself may already be the Duel
        found = await find_participant_vector(hook_handler, manager_ptr)
        for part in (found[1] if found else []):
            try:
                if gid_b in bytes(await _R(hook_handler, part).read_bytes(part, 0x180)):
                    return manager_ptr
            except Exception:
                pass
    for _depth in range(5):
        nxt = []
        for addr in level:
            try:
                blob = bytes(await _R(hook_handler, addr).read_bytes(addr, 0x80))
            except Exception:
                continue
            for i in range(0, len(blob) - 7, 8):
                p = struct.unpack_from("<Q", blob, i)[0]
                if not valid_ptr(p) or p in seen:
                    continue
                seen.add(p)
                nxt.append(p)
                if checks >= budget:
                    continue
                checks += 1
                if is_duel_name(await rtti_name(hook_handler, p)):
                    found = await find_participant_vector(hook_handler, p)
                    if found:
                        for part in found[1]:
                            try:
                                if gid_b in bytes(await _R(hook_handler, part).read_bytes(part, 0x180)):
                                    return p
                            except Exception:
                                pass
        level = nxt
        if not level:
            break
    return 0


async def gameclient_duel_roots(client) -> list[int]:
    """Current pointers stored in GameClient slots whose RTTI is Duel*/Combat* (from the bulk scan, re-read live)."""
    pid = _pid(client.hook_handler)
    sc = _gc_scan.get(pid)
    if sc is None or time.monotonic() - sc["t"] > GC_SCAN_TTL:
        sc = await scan_game_client(client)
    out = []
    for off, _p, _n in gc_hits(sc, DUEL_ROOT_KEYS):
        try:
            cur = await _read_u64(client.hook_handler, sc["base"] + off)
        except Exception:
            continue
        if valid_ptr(cur) and cur not in out:
            out.append(cur)
    return out


async def walk_duel_map(hook_handler, manager_ptr: int, limit: int = 256) -> list[int]:
    """Values (Duel pointers) of the MSVC std::map at ClientDuelManager+8 (head -> root, node: left +0, right +0x10,
    isnil byte +0x19, value pointer +0x28 - verified on the IT build's map::find). Bounded, never raises."""
    from src.erebus_core.memory.memory_object import DynamicMemoryObject

    class _R(DynamicMemoryObject):
        pass
    out: list[int] = []
    try:
        head = _u64(await _R(hook_handler, manager_ptr).read_bytes(manager_ptr + 8, 8))
        size = _u64(await _R(hook_handler, manager_ptr).read_bytes(manager_ptr + 0x10, 8))
        if not valid_ptr(head) or head % 8 or size > LIST_MAX_SIZE:
            return out
        root = _u64(await _R(hook_handler, head).read_bytes(head + 8, 8))
        stack, seen = [root], set()
        while stack and len(seen) < limit:
            node = stack.pop()
            if node in seen or not valid_ptr(node) or node % 8 or node == head:
                continue
            seen.add(node)
            raw = bytes(await _R(hook_handler, node).read_bytes(node, 0x38))
            if raw[0x19]:                                   # nil sentinel
                continue
            left, right, val = struct.unpack_from("<Q", raw, 0)[0], struct.unpack_from("<Q", raw, 0x10)[0], \
                struct.unpack_from("<Q", raw, 0x28)[0]
            if valid_ptr(val):
                out.append(val)
            stack += [left, right]
    except Exception:
        pass
    return out


async def manager_layout(hook_handler, manager_ptr: int) -> dict:
    """Raw facts of the ClientDuelManager (IT ctor 0x21383C0 / base ctor 0x20D41B0): std::map head at +8, map size at +0x10,
    std::list head at +0x28, list size at +0x30. Every field best-effort (-1 when unreadable)."""
    from src.erebus_core.memory.memory_object import DynamicMemoryObject

    class _R(DynamicMemoryObject):
        pass
    d = {"map_head": 0, "map_size": -1, "list_head": 0, "list_size": -1}
    try:
        raw = bytes(await _R(hook_handler, manager_ptr).read_bytes(manager_ptr, 0x40))
        d["map_head"], d["map_size"] = struct.unpack_from("<QQ", raw, 8)
        d["list_head"], d["list_size"] = struct.unpack_from("<QQ", raw, 0x28)
    except Exception:
        pass
    return d


LIST_MAX_NODES = 256
LIST_MAX_SIZE = 1000


def _node_ok(p: int, visited: set) -> bool:
    return valid_ptr(p) and p % 8 == 0 and p not in visited


async def walk_duel_list(hook_handler, manager_ptr: int, limit: int = LIST_MAX_NODES) -> list[int]:
    """Pointers stored in the MSVC std::list at ClientDuelManager+0x28 ({_Myhead, _Mysize}; node: _Next +0, _Prev +8,
    _Myval +0x10..). Exits at once when _Myhead is 0 / invalid, _Mysize is 0 or > 1000; stops at the sentinel, a null /
    unaligned / out-of-range pointer or an already visited node; never more than `limit` nodes. Never raises."""
    from src.erebus_core.memory.memory_object import DynamicMemoryObject

    class _R(DynamicMemoryObject):
        pass
    out: list[int] = []
    try:
        head, size = struct.unpack("<QQ", bytes(await _R(hook_handler, manager_ptr).read_bytes(manager_ptr + 0x28, 16)))
        if not valid_ptr(head) or head % 8 or size == 0 or size > LIST_MAX_SIZE:
            return out
        visited = {head}
        node = struct.unpack("<Q", bytes(await _R(hook_handler, head).read_bytes(head, 8)))[0]
        while _node_ok(node, visited) and len(visited) <= min(limit, LIST_MAX_NODES):
            visited.add(node)
            raw = bytes(await _R(hook_handler, node).read_bytes(node, 0x28))
            for i in range(0x10, 0x28, 8):
                v = struct.unpack_from("<Q", raw, i)[0]
                if valid_ptr(v) and v not in out:
                    out.append(v)
            node = struct.unpack_from("<Q", raw, 0)[0]
    except Exception:
        pass
    return out


async def duel_from_map(hook_handler, manager_ptr: int, gid: int) -> int:
    """Duel in the manager's map whose participants hold the local global id (RTTI + structure validated). 0 if none."""
    from src.erebus_core.memory.memory_object import DynamicMemoryObject

    class _R(DynamicMemoryObject):
        pass
    gid_b = struct.pack("<Q", gid & 0xFFFFFFFFFFFFFFFF)
    candidates = await walk_duel_map(hook_handler, manager_ptr)
    candidates += [c for c in await walk_duel_list(hook_handler, manager_ptr) if c not in candidates]
    for duel in candidates:
        if not is_duel_name(await rtti_name(hook_handler, duel)):
            continue
        found = await find_participant_vector(hook_handler, duel)
        for part in (found[1] if found else []):
            try:
                if gid_b in bytes(await _R(hook_handler, part).read_bytes(part, 0x180)):
                    return duel
            except Exception:
                pass
    return 0


async def duel_fallback(client, manager_ptr: int) -> int:
    """Cached (DUEL_SCAN_TTL) duel lookup for `client`: manager walk, then GameClient Duel*/Combat* roots; never raises."""
    pid = _pid(client.hook_handler)
    now = time.monotonic()
    hit = _duel_cache.get(pid)
    if hit and now - hit[0] < DUEL_SCAN_TTL:
        return hit[1]
    res = 0
    try:
        gid = await client.client_object.global_id_full()
        res = await duel_from_map(client.hook_handler, manager_ptr, gid)
        if not res:
            res = await find_duel_via_manager(client.hook_handler, manager_ptr, gid)
        if not res:
            for root in await gameclient_duel_roots(client):
                res = await find_duel_via_manager(client.hook_handler, root, gid, budget=120)
                if res:
                    break
    except Exception:
        res = 0
    _duel_cache[pid] = (now, res)
    return res


COMBAT_NODES_DEEP = ("CombatantControl", "SpellSelection", "ConfirmTargetsWindow")


async def combat_ui_visible(client, names=COMBAT_NODES_DEEP) -> bool:
    """Duel-circle UI nodes present and visible: combat evidence independent of any memory offset."""
    try:
        for n in names:
            for w in await client.root_window.get_windows_with_name(n):
                try:
                    if await effective_visible(w):
                        return True
                except Exception:
                    continue
    except Exception:
        pass
    return False


_ui_cache: dict[int, tuple[float, bool]] = {}

# --- zero-lag combat UI evidence (Wizard101 IT): cached pointer of PlanningPhaseSubWindow / SpellSelection
UI_FAST_NODES = ("PlanningPhaseSubWindow", "SpellSelection")
UI_DIRECT_PATH = ("WorldView", "PlanningPhase", "Alignment", "PlanningPhaseSubWindow")
UI_FIND_PERIOD = 2.0                       # seconds between (bounded) searches while no node is cached
UI_FIND_BUDGET = 400                       # max windows visited by one search
_ui_nodes: dict[int, dict] = {}


async def _find_combat_node(client):
    """Direct branch first, else a bounded breadth-first search (never the whole RootWindow tree)."""
    root = client.root_window
    try:
        w = root
        for n in UI_DIRECT_PATH:
            w = await w.get_child_by_name(n)
        return w
    except Exception:
        pass
    return await _bfs_find(root, UI_FAST_NODES)


async def _bfs_find(root, names):
    """Bounded breadth-first search (<= UI_FIND_BUDGET windows, depth <= 6) for the first window called one of `names`."""
    level, seen = [root], 0
    for _depth in range(6):
        nxt = []
        for parent in level:
            try:
                kids = await parent.children()
            except Exception:
                continue
            for k in kids:
                seen += 1
                if seen > UI_FIND_BUDGET:
                    return None
                try:
                    if await k.name() in names:
                        return k
                except Exception:
                    continue
                nxt.append(k)
        level = nxt
        await asyncio.sleep(0)
    return None


async def effective_visible(node, max_depth: int = 32) -> bool:
    """True only when `node` AND every ancestor carry the visible flag (a child can keep visible=True under a hidden parent).
    Bounded: at most `max_depth` ancestors, a revisited node (corrupt / circular parent link) ends the walk."""
    cur, depth, visited = node, 0, set()
    while cur is not None and depth < max_depth:
        if not await cur.is_visible():
            return False
        addr = None
        reader = getattr(cur, "read_base_address", None)
        if reader is not None:
            try:
                addr = await reader()
            except Exception:
                addr = None
        if addr is not None:
            if addr in visited:
                return True
            visited.add(addr)
        up = getattr(cur, "parent", None)
        if up is None:
            return True
        try:
            cur = await up()
        except Exception:
            return True                       # unreadable ancestor link: judge by what was readable
        depth += 1
    return True


async def ui_combat_fast(client, now: Optional[float] = None) -> bool:
    """True when the cached PlanningPhaseSubWindow/SpellSelection node is still the same node and visible.
    Cached path = 3 reads (name, flags); the node is searched at most every UI_FIND_PERIOD seconds. Never raises."""
    now = time.monotonic() if now is None else now
    st = _ui_nodes.setdefault(_pid(client.hook_handler), {"next": 0.0, "node": None})
    node = st["node"]
    if node is not None:
        try:
            if await node.name() in UI_FAST_NODES:
                return await effective_visible(node)
        except Exception:
            pass
        st["node"] = None                      # stale pointer: fall through to a (rate limited) re-search
    if now < st["next"]:
        return False
    st["next"] = now + UI_FIND_PERIOD
    try:
        st["node"] = await _find_combat_node(client)
        if st["node"] is not None:
            return await effective_visible(st["node"])
    except Exception:
        st["node"] = None
    return False


_cc_nodes: dict[int, dict] = {}


CC_FULL_PERIOD = 10.0                      # seconds between full-tree searches (the cheap bounded BFS runs every UI_FIND_PERIOD)


async def combatant_fast(client, now: Optional[float] = None) -> bool:
    """Combat evidence #2: a CombatantControl (duel circle member) that is effectively visible. The node is cached;
    while none is known a bounded BFS runs every UI_FIND_PERIOD and a full-tree search every CC_FULL_PERIOD. Never raises."""
    now = time.monotonic() if now is None else now
    st = _cc_nodes.setdefault(_pid(client.hook_handler), {"next": 0.0, "full": 0.0, "node": None})
    node = st["node"]
    if node is not None:
        try:
            if await node.name() == "CombatantControl":
                return await effective_visible(node)
        except Exception:
            pass
        st["node"] = None
    if now < st["next"]:
        return False
    st["next"] = now + UI_FIND_PERIOD
    try:
        found = await _bfs_find(client.root_window, ("CombatantControl",))
        if found is None and now >= st["full"]:
            st["full"] = now + CC_FULL_PERIOD
            for w in await client.root_window.get_windows_with_name("CombatantControl"):
                found = found or w
                if await effective_visible(w):
                    st["node"] = w
                    return True
        st["node"] = found                       # cached even if hidden now: it turns visible when a duel starts
        if found is not None:
            return await effective_visible(found)
    except Exception:
        st["node"] = None
    return False


async def in_battle_fallback(client, ttl: float = 0.5, deep: bool = False) -> bool:
    """True when the duel object validates structurally (RTTI 'Duel') or the cached combat UI node is visible.
    `deep` also walks the whole UI tree for combat nodes (thousands of reads): diagnostics only."""
    pid = _pid(client.hook_handler)
    now = time.monotonic()
    hit = _ui_cache.get(pid)
    if hit and now - hit[0] < ttl:
        res = hit[1]
    else:
        res = False
        try:
            base = await client.duel.read_base_address()
            if valid_ptr(base) and is_duel_name(await rtti_name(client.hook_handler, base)):
                res = True
        except Exception:
            pass
        _ui_cache[pid] = (now, res)
    if not res:
        res = await combatant_fast(client, now)
    if not res:
        res = await ui_combat_fast(client, now)
    if not res and deep:
        res = await combat_ui_visible(client)
    return res


# ------------------------------------------------------------------ freecam safety
CAMERA_GAMECLIENT_VFN_OFFSET = 0x478      # set_camera(...) virtual called by the camera-switch shellcode
CAMERA_REGISTER_VFN_OFFSET = 0x70         # camera->register_input_handlers(active)
_freecam_cache: dict[int, tuple[float, bool, str]] = {}
FREECAM_FAIL_TTL = 5.0


def _u64(raw: bytes, off: int = 0) -> int:
    return struct.unpack_from("<Q", bytes(raw), off)[0]


async def _read_u64(hook_handler, addr: int) -> int:
    from src.erebus_core.memory.memory_object import DynamicMemoryObject

    class _R(DynamicMemoryObject):
        pass
    return _u64(await _R(hook_handler, addr).read_bytes(addr, 8))


def _in_range(rng, addr: int) -> bool:
    return rng is None or rng[0] <= addr < rng[1]


def is_camera_name(kind: str, name: str) -> bool:
    """'free' -> FreeCameraController, 'elastic' -> ElasticCameraController (any prefix/suffix noise tolerated)."""
    return bool(name) and ("CameraController" in name or "CamController" in name) and \
        (("Free" if kind == "free" else "Elastic") in name)


CAM_SCAN_START, CAM_SCAN_SIZE = 0x0, 0x28000          # whole GameClient (US offsets 0x222C8..0x22310 are inside)
US_CAM = {"elastic_camera_controller": 0x222C8, "free_camera_controller": 0x222D8,
          "selected_camera_controller": 0x222F8, "is_freecam": 0x22310}
_layout_cache: dict[int, tuple[float, Optional[dict], str]] = {}
GC_RTTI_BUDGET = 12000                                  # max unique pointers RTTI-checked per bulk scan
GC_KEEP = ("Cam", "Duel", "Combat", "World")         # RTTI substrings kept in the scan result
DUEL_ROOT_KEYS = ("Duel", "Combat")
_gc_scan: dict[int, dict] = {}                          # pid -> {'t','base','ptrs','names'}


async def _read_blob(obj, addr: int, size: int, chunk: int = 0x4000) -> bytes:
    """Bytes [addr, addr+size): one bulk read, else `chunk`-sized reads; unreadable chunks come back as zeros."""
    try:
        blob = bytes(await obj.read_bytes(addr, size))
        if len(blob) == size:
            return blob
    except Exception:
        pass
    out = bytearray()
    for off in range(0, size, chunk):
        n = min(chunk, size - off)
        try:
            part = bytes(await obj.read_bytes(addr + off, n))
        except Exception:
            part = b""
        out += part.ljust(n, b"\0")[:n]
    return bytes(out)


async def scan_game_client(client, size: int = CAM_SCAN_SIZE, budget: int = GC_RTTI_BUDGET) -> dict:
    """One bulk read of GameClient[0:size]; every 8-aligned valid pointer is deduplicated and RTTI-read once.
    -> {'t','base','ptrs':{off:ptr},'names':{ptr:rtti (only Camera/Duel/Combat/World)}}. Yields to the loop while scanning."""
    gc = client.game_client
    base = await gc.read_base_address()
    blob = await _read_blob(gc, base, size)
    ptrs = {i: p for i in range(0, len(blob) - 7, 8) if valid_ptr(p := struct.unpack_from("<Q", blob, i)[0]) and not p & 7}
    names: dict[int, str] = {}
    for n, p in enumerate(dict.fromkeys(ptrs.values())):
        if n >= budget:
            break
        nm = await rtti_name(client.hook_handler, p)
        if nm and any(k in nm for k in GC_KEEP):
            names[p] = nm
        if n % 128 == 127:
            await asyncio.sleep(0)
    res = {"t": time.monotonic(), "base": base, "ptrs": ptrs, "names": names, "blob": blob}
    _gc_scan[_pid(client.hook_handler)] = res
    return res


def gc_hits(scan: dict, keys=GC_KEEP) -> list[tuple[int, int, str]]:
    """[(offset, pointer, rtti)] sorted by offset for scan pointers whose RTTI contains any of `keys`."""
    return [(o, p, scan["names"][p]) for o, p in sorted(scan["ptrs"].items())
            if p in scan["names"] and any(k in scan["names"][p] for k in keys)]


def pick_layout(ptrs_by_off: dict, names: dict, flag_bytes: dict) -> tuple[Optional[dict], str]:
    """Pure decision step. ptrs_by_off: {offset: pointer}; names: {pointer: rtti}; flag_bytes: {offset: byte}.
    -> ({'elastic_camera_controller': off, ...} | None, reason)."""
    def cands(kind):
        return [o for o, p in ptrs_by_off.items() if is_camera_name(kind, names.get(p, ""))]
    fc = cands("free")
    if not cands("elastic"):
        return None, "no pointer with RTTI ElasticCameraController in GameClient scan range"
    if not fc:
        return None, "no pointer with RTTI FreeCameraController in GameClient scan range"
    f = min(fc, key=lambda o: (abs(o - US_CAM["free_camera_controller"]), o))
    # `selected` aliases `elastic` (same pointer) while not in freecam: elastic is the copy that sits 0x10 before `free`
    e = min(cands("elastic"), key=lambda o: (abs(o - (f - 0x10)), o))
    # `selected` holds a pointer that equals one of the two controllers; US layout puts it +0x30 behind elastic
    sel_c = [o for o, p in ptrs_by_off.items() if o not in (e, f) and p in (ptrs_by_off[e], ptrs_by_off[f]) and abs(o - e) <= 0x100]
    if not sel_c:
        return None, "selected-camera slot not found next to the controllers"
    sel = min(sel_c, key=lambda o: (abs(o - (e + 0x30)), o))
    # is_freecam: a 0/1 byte; same distance from `elastic` as on the US build, else the nearest 0/1 byte behind `selected`
    exp = e + (US_CAM["is_freecam"] - US_CAM["elastic_camera_controller"])
    if flag_bytes.get(exp) in (0, 1):
        flag = exp
    else:
        near = [o for o, b in flag_bytes.items() if b in (0, 1) and sel < o <= sel + 0x40]
        if not near:
            return None, "is_freecam flag byte not found behind the camera slots"
        flag = min(near, key=lambda o: (abs(o - exp), o))
    return {"elastic_camera_controller": e, "free_camera_controller": f, "selected_camera_controller": sel,
            "is_freecam": flag}, ""


async def resolve_camera_layout(client, force: bool = False) -> tuple[Optional[dict], str]:
    """Bulk-scan GameClient[0:0x28000] for valid pointers whose RTTI is Elastic/FreeCameraController and install
    the found offsets in client.game_client (replacing the US fallbacks). Read-only. Failures are retried after a TTL."""
    pid = _pid(client.hook_handler)
    hit = _layout_cache.get(pid)
    now = time.monotonic()
    if hit and not force and (hit[1] is not None or now - hit[0] < FREECAM_FAIL_TTL):
        return hit[1], hit[2]
    try:
        sc = await scan_game_client(client)
        cam = {p: n for p, n in sc["names"].items() if "CameraController" in n or "CamController" in n}
        blob = sc["blob"]
        cam_offs = [o for o, p in sc["ptrs"].items() if p in cam]
        lo, hi = (min(cam_offs), max(cam_offs) + 0x200) if cam_offs else (0, 0)
        flags = {i: blob[i] for i in range(lo, min(hi, len(blob)))}
        layout, reason = pick_layout(sc["ptrs"], cam, flags) if cam else (None, "no camera controller RTTI found in GameClient")
    except Exception as e:
        layout, reason = None, f"scan error {type(e).__name__}: {e}"
    if layout:
        gc = client.game_client
        for name, off in layout.items():
            gc._offset_lookup_cache[name] = off
            getattr(gc, "_offset_fallbacks", set()).discard(name)
    _layout_cache[pid] = (now, layout, reason)
    _freecam_cache.pop(pid, None)
    return layout, reason


async def freecam_diagnose(client) -> tuple[bool, str, list]:
    """Read-only validation of everything the freecam switch relies on. -> (ok, reason, [(check, ok, detail)]).
    Nothing is written. A check list is returned for RE Studio."""
    checks: list = []

    def add(name, ok, detail=""):
        checks.append((name, bool(ok), str(detail)))
        return bool(ok)
    hh = client.hook_handler
    gc = client.game_client
    try:
        base = await gc.read_base_address()
    except Exception as e:
        add("GameClient", False, f"unreadable: {e!r}")
        return False, "game client hook inactive", checks
    if not add("GameClient", valid_ptr(base), f"0x{base:X}"):
        return False, "game client pointer invalid", checks
    rng = hh._module_range() if hasattr(hh, "_module_range") else None
    try:
        await gc.is_freecam()
        ctrls = {"elastic": await gc.elastic_camera_controller(), "free": await gc.free_camera_controller()}
    except Exception as e:
        add("camera offsets", False, repr(e))
        return False, f"camera AOB/offset unreadable ({type(e).__name__})", checks
    fb = sorted(getattr(gc, "_offset_fallbacks", ()) & {"is_freecam", "elastic_camera_controller", "free_camera_controller"})
    if fb:                                       # AOB missing: resolve the layout structurally (RTTI) instead of trusting US offsets
        layout, why = await resolve_camera_layout(client)
        if layout:
            add("camera layout (RTTI)", True, ", ".join(f"{k.replace('_camera_controller', '')}=+0x{v:X}" for k, v in layout.items()))
            try:
                ctrls = {"elastic": await gc.elastic_camera_controller(), "free": await gc.free_camera_controller()}
            except Exception as e:
                add("camera offsets", False, repr(e))
                return False, f"camera offsets unreadable after RTTI resolve ({type(e).__name__})", checks
            fb = []
        else:
            add("camera layout (RTTI)", False, why)
            return False, f"camera AOB not found ({', '.join(fb)}) and RTTI resolve failed: {why}", checks
    if not add("camera AOBs", not fb, "all patterns matched" if not fb else "pattern missing, US fallback offset would be used: " + ", ".join(fb)):
        return False, "camera AOB not found (" + ", ".join(fb) + ")", checks
    want = {"elastic": "ElasticCameraController", "free": "FreeCameraController"}
    for key, ctrl in ctrls.items():
        if ctrl is None:
            add(f"{key} controller", False, "null")
            return False, f"{key} camera controller is null", checks
        addr = await ctrl.read_base_address()
        name = await rtti_name(hh, addr) if valid_ptr(addr) else ""
        if not add(f"{key} controller", valid_ptr(addr) and is_camera_name(key, name), f"0x{addr:X} rtti={name or '-'}"):
            return False, f"{key} controller RTTI '{name}' (expected {want[key]})", checks
        try:
            vt = await _read_u64(hh, addr)
            fn = await _read_u64(hh, vt + CAMERA_REGISTER_VFN_OFFSET)
        except Exception as e:
            add(f"{key} vtable+0x70", False, repr(e))
            return False, f"{key} vtable unreadable", checks
        if not add(f"{key} vtable+0x{CAMERA_REGISTER_VFN_OFFSET:X}", valid_ptr(fn) and _in_range(rng, fn), f"0x{fn:X}"):
            return False, f"{key} camera vtable slot outside game code", checks
    try:
        vfn = await gc.set_camera_vfn_offset()
    except Exception:
        vfn = CAMERA_GAMECLIENT_VFN_OFFSET
    if "set_camera_vfn" in getattr(gc, "_offset_fallbacks", ()) and             getattr(gc, "_offset_sources", {}).get("elastic_camera_controller") == "IT AOB":
        add("set_camera slot", False, f"IT camera code found but its set_camera slot AOB did not match (would use US 0x{vfn:X})")
        return False, "IT build: set_camera vtable slot not found (refusing the US 0x478 fallback)", checks
    try:
        vt = await _read_u64(hh, base)
        fn = await _read_u64(hh, vt + vfn)
    except Exception as e:
        add("GameClient vtable", False, repr(e))
        return False, "game client vtable unreadable", checks
    if not add(f"GameClient vtable+0x{vfn:X}", valid_ptr(fn) and _in_range(rng, fn), f"0x{fn:X}"):
        return False, "game client set_camera slot outside game code", checks
    try:
        mv = await client._get_movement_update_address()
        add("movement-update AOB", valid_ptr(mv) and _in_range(rng, mv), f"0x{mv:X}")
        if not (valid_ptr(mv) and _in_range(rng, mv)):
            return False, "movement-update pattern outside game code", checks
    except Exception as e:
        add("movement-update AOB", False, type(e).__name__)
        return False, "movement-update AOB not found", checks
    return True, "", checks


async def freecam_preflight(client, force: bool = False) -> tuple[bool, str]:
    """Cached wrapper over freecam_diagnose (success cached per pid, failures retried after FREECAM_FAIL_TTL)."""
    pid = _pid(client.hook_handler)
    hit = _freecam_cache.get(pid)
    now = time.monotonic()
    if hit and not force and (hit[1] or now - hit[0] < FREECAM_FAIL_TTL):
        return hit[1], hit[2]
    try:
        ok, reason, _ = await freecam_diagnose(client)
    except Exception as e:                       # never propagate: refuse instead
        ok, reason = False, f"preflight error {type(e).__name__}: {e}"
    _freecam_cache[pid] = (now, ok, reason)
    return ok, reason


# ------------------------------------------------------------------ window text (std::wstring member of ControlText & co)
WINDOW_TEXT_DELTAS = (0, 8, -8)              # legacy offset, IT (+0x8, like the GameStats block), defensive -0x8
_text_delta: dict[int, int] = {}


async def read_window_text(window, offset: int) -> str:
    """Text of a window at `offset` (+ a validated shift on shifted builds). '' when nothing credible; never raises."""
    pid = _pid(window.hook_handler)
    deltas = [d for d in dict.fromkeys([_text_delta.get(pid), *WINDOW_TEXT_DELTAS]) if d is not None]
    try:
        base = await window.read_base_address()
    except Exception:
        return ""
    for d in deltas:
        try:
            raw = bytes(await window.read_bytes(base + offset + d, 32))
            size, cap = struct.unpack_from("<QQ", raw, 16)
            ptr = struct.unpack_from("<Q", raw, 0)[0]
            if size == 0 or size > 512 or cap < size or cap > 0x100000 or (cap >= 8 and not valid_ptr(ptr)):
                continue
            body = raw[:size * 2] if cap < 8 else bytes(await window.read_bytes(ptr, size * 2))
            s = body.decode("utf-16-le")
        except Exception:
            continue
        if s and s.isprintable():
            _text_delta[pid] = d
            return s
    return ""
