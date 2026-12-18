"""Async READ-ONLY readers over a hooked wizwalker client. Nothing here may call a write_* API
(enforced by tests/test_re_studio.py)."""
from __future__ import annotations

import asyncio
import math
import re
import struct
import time

from loguru import logger

from src.re_studio.decode import is_ptr, ptr_candidates

MODULE = "WizardGraphicalClient.exe"
_RTTI_OK = re.compile(r"^[A-Za-z_][\w:<>,\s\*]{1,120}$")
_READ_TIMEOUT = 2.0
MAX_ENTITIES = 2500
MAX_UI_NODES = 6000
MAX_RTTI_PER_VIEW = 48


def _probe_cls():
    from src.erebus_core.memory.memory_object import DynamicMemoryObject, PropertyClass

    class _Probe(DynamicMemoryObject, PropertyClass):
        """Raw object at an address: base_address from DynamicMemoryObject, read_type_name from PropertyClass."""
    return _Probe


def probe(client, addr: int):
    return _probe_cls()(client.hook_handler, int(addr))


async def rtti_of(client, addr: int) -> tuple[str, int]:
    """(RTTI class name or '', vtable address) of the object at addr. Never raises."""
    try:
        p = probe(client, addr)
        vt = struct.unpack("<Q", bytes(await asyncio.wait_for(p.read_bytes(addr, 8), _READ_TIMEOUT)))[0]
        if not is_ptr(vt):
            return "", 0
        name = await asyncio.wait_for(p.read_type_name(), _READ_TIMEOUT)
        return (name, vt) if name and _RTTI_OK.match(name) else ("", vt)
    except Exception:
        return "", 0


async def module_info(client) -> dict:
    m = client.hook_handler.process.module_from_name(MODULE)
    return {"name": MODULE, "base": int(m.lpBaseOfDll), "size": int(m.SizeOfImage)}


async def read_memory(client, addr: int, size: int) -> bytes:
    return bytes(await probe(client, addr).read_bytes(addr, size))


async def resolve_rtti_in(client, data: bytes) -> dict:
    """{row_offset: 'Class'} for qwords in `data` that point at an object whose vtable gives an RTTI name."""
    out = {}
    for off in ptr_candidates(data)[:MAX_RTTI_PER_VIEW]:
        target = struct.unpack_from("<Q", data, off)[0]
        name, _vt = await rtti_of(client, target)
        if name:
            out[off] = name
    return out


# ---------------------------------------------------------------- entities
async def _entity_row(client, obj, player_addr: int, ppos) -> dict:
    addr = await obj.read_base_address()
    row = {"address": addr, "local": addr == player_addr, "name": "", "global_id": 0, "template_id": 0,
           "rtti": "", "vtable": 0, "distance": None}
    for key, fn in (("global_id", obj.global_id_full), ("template_id", obj.template_id_full)):
        try:
            row[key] = int(await fn())
        except Exception:
            pass
    for fn in (obj.debug_name, obj.display_key):
        try:
            t = (await fn() or "").strip()
            if t and t.isprintable():
                row["name"] = t
                break
        except Exception:
            continue
    row["rtti"], row["vtable"] = await rtti_of(client, addr)
    try:
        loc = await obj.location()
        if ppos is not None:
            d = math.dist((loc.x, loc.y, loc.z), (ppos.x, ppos.y, ppos.z))
            row["distance"] = round(d, 1)
    except Exception:
        pass
    return row


async def list_entities(client, budget: float = 12.0) -> list[dict]:
    from src.erebus_core.memory.memory_objects.client_object import DynamicClientObject
    hh = client.hook_handler
    player_addr = await client.client_object.read_base_address()
    try:
        ppos = await client.client_object.location()
    except Exception:
        ppos = None
    rows = [await _entity_row(client, client.client_object, player_addr, ppos)]
    rows[0]["local"] = True
    deadline = time.monotonic() + budget
    try:
        objs = await client.get_base_entity_list() or []
    except Exception as e:
        logger.debug(f"re_studio: entity list failed: {e}")
        objs = []
    for o in objs[:MAX_ENTITIES]:
        if time.monotonic() > deadline:
            break
        try:
            addr = await o.read_base_address()
            if addr == player_addr:
                continue
            rows.append(await _entity_row(client, DynamicClientObject(hh, addr), player_addr, ppos))
        except Exception:
            continue
    rows.sort(key=lambda r: (not r["local"], r["distance"] if r["distance"] is not None else 1e18))
    return rows


# ---------------------------------------------------------------- behaviours
_SHARED_VEC_OFFSETS = range(0x80, 0x200, 8)


async def _vector_elems(client, obj_blob: bytes, off: int) -> list[int]:
    """Pointers of a shared vector (16-byte elements) stored at obj+off, [] if it does not look like one."""
    start, end = struct.unpack_from("<QQ", obj_blob, off)
    size = end - start
    if not (is_ptr(start) and is_ptr(end)) or size <= 0 or size % 16 or size // 16 > 400:
        return []
    raw = await read_memory(client, start, size)
    return [p for p in struct.unpack(f"<{size // 8}Q", raw)[0::2] if is_ptr(p)]


async def behavior_tree(client, addr: int) -> dict:
    """Base object + inactive_behaviors (verified +0xE0) + heuristically discovered other behaviour vectors."""
    from src.erebus_core.memory.memory_objects.behavior_instance import DynamicBehaviorInstance
    blob = await read_memory(client, addr, 0x200)
    cls, vt = await rtti_of(client, addr)
    out = {"address": addr, "rtti": cls, "vtable": vt, "inactive": [], "active": []}
    seen: set[int] = set()
    for off in _SHARED_VEC_OFFSETS:
        try:
            elems = await _vector_elems(client, blob, off)
        except Exception:
            continue
        if not elems:
            continue
        items = []
        for e in elems[:200]:
            name, evt = await rtti_of(client, e)
            tmpl = ""
            try:
                tmpl = await asyncio.wait_for(DynamicBehaviorInstance(client.hook_handler, e).behavior_name(),
                                              _READ_TIMEOUT) or ""
            except Exception:
                pass
            items.append({"address": e, "rtti": name, "vtable": evt, "template": tmpl, "vector_offset": off})
        if off == 0xE0:
            out["inactive"] = items
        elif any(i["rtti"].lower().endswith(("behavior", "behaviour")) for i in items):
            out["active"] += [i for i in items if i["address"] not in seen]
        seen.update(i["address"] for i in items)
    return out


# ---------------------------------------------------------------- UI tree
async def ui_tree(client, budget: float = 14.0) -> list[dict]:
    """Flat node list (DFS order): id, parent id, name, cls, text, rect, visible, address, path."""
    root = client.root_window
    nodes: list[dict] = []
    deadline = time.monotonic() + budget
    stack = [(root, -1, [])]
    while stack and len(nodes) < MAX_UI_NODES and time.monotonic() < deadline:
        win, parent, path = stack.pop()
        try:
            addr = await win.read_base_address()
            name = str(await win.name() or "")
        except Exception:
            continue
        node = {"id": len(nodes), "parent": parent, "name": name, "cls": "", "text": "", "rect": None,
                "visible": True, "address": addr, "path": path + [name]}
        try:
            node["cls"] = await win.maybe_read_type_name()
        except Exception:
            pass
        try:
            t = await win.maybe_text()
            node["text"] = t if t and t.isprintable() else ""
        except Exception:
            pass
        try:
            r = await win.window_rectangle()
            node["rect"] = (r.x1, r.y1, r.x2, r.y2)
        except Exception:
            pass
        try:
            node["visible"] = bool(await win.is_visible())
        except Exception:
            pass
        nodes.append(node)
        try:
            kids = await win.children()
        except Exception:
            kids = []
        for k in reversed(kids):
            stack.append((k, node["id"], node["path"]))
    return nodes


# ---------------------------------------------------------------- health
def _row(name, status, address=0, value="", detail="", base=0):
    rva = address - base if base and address and base <= address < base + 0x10000000 else 0
    return {"name": name, "status": status, "address": address, "rva": rva, "value": str(value), "detail": detail}


async def _try(coro, timeout=_READ_TIMEOUT):
    try:
        return await asyncio.wait_for(coro, timeout), ""
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"


COMBAT_UI_NODES = ("CombatUI", "PlanningPhaseWindow", "PlanningPhaseSubWindow", "Card", "Card1", "PassButton", "PassWindow",
                   "CombatantControl", "SpellSelection", "WaitingForOthers", "ConfirmTargetsWindow", "ConfirmTargetsConfirm")


def duel_row_status(is_duel_class: bool, base_addr, phase_name) -> str:
    """Status of the `client.duel` row (presentation only; the lookup itself is untouched).
    Out of combat (phase ended / no active duel) a missing duel is expected -> INFO, never FAIL."""
    if is_duel_class:
        return "OK"
    if base_addr:
        return "WARN"
    return "INFO" if phase_name in (None, "ended") else "FAIL"


async def effective_visible_count(wins) -> int:
    """How many windows are visible themselves AND through every ancestor up to RootWindow."""
    from src.erebus_core.memory.resolve import effective_visible
    n = 0
    for w in wins or []:
        ok, _e = await _try(effective_visible(w))
        n += 1 if ok else 0
    return n


async def combat_diagnostics(client) -> list[dict]:
    """Rows explaining exactly why Stats / Combat consider the client in or out of combat. Read-only."""
    from src.erebus_core.memory import resolve as R
    rows: list[dict] = []
    base_addr, err = await _try(client.duel.read_base_address())
    raw = f"0x{base_addr:X}" if isinstance(base_addr, int) else ""
    cls = await rtti_of(client, base_addr) if R.valid_ptr(base_addr) else ("", 0)
    ph, ph_err = await _try(client.duel.duel_phase())
    ph_name = getattr(ph, "name", ph) if ph is not None else None
    rows.append(_row("client.duel", duel_row_status(R.is_duel_name(cls[0]), base_addr, ph_name),
                     base_addr or 0, f"raw={raw or '-'} rtti={cls[0] or '-'}",
                     err or ("" if base_addr else "no active duel (not in combat)" if ph_name in (None, "ended")
                             else "duel base is 0 while a duel phase is active: lookup failed")))
    err = ph_err
    rows.append(_row("duel_phase", "OK" if ph is not None else "FAIL", 0, getattr(ph, "name", ph) if ph is not None else "", err))
    dd, err = await _try(R.diagnose_duel(client), 15.0)
    dd = dd or {}
    parts = dd.get("participants") or []
    rows.append(_row("participants", "OK" if parts else "WARN", 0,
                     f"{len(parts)} @+0x{dd['participant_off']:X}" if dd.get("participant_off") is not None else "none",
                     "; ".join(f"0x{a:X}={n}" for a, n in parts[:8]) or err or dd.get("error", "")))
    reason = []
    try:
        ib = await asyncio.wait_for(client.in_battle(deep=True), _READ_TIMEOUT * 3)
    except Exception as e:
        ib = None
        reason.append(f"in_battle raised {type(e).__name__}: {e}")
    if ib is False:
        if not R.valid_ptr(base_addr or 0):
            reason.append("no valid duel pointer")
        elif not R.is_duel_name(cls[0]):
            reason.append(f"duel RTTI '{cls[0]}' is not a Duel")
        reason.append("no visible combat UI node")
    rows.append(_row("in_battle", "OK" if ib else "WARN", 0, str(ib), "; ".join(reason) if not ib else
                     "Stats and Combat see this client in combat"))
    try:
        ld, ld_why = await asyncio.wait_for(client.is_loading_detail(), _READ_TIMEOUT * 3)
    except Exception as e:
        ld, ld_why = None, f"is_loading raised {type(e).__name__}: {e}"
    rows.append(_row("is_loading", "WARN" if ld else "OK", 0, str(ld), ld_why))
    try:
        from src.utils import is_visible_by_path as _ivp
        from src.paths import advance_dialog_path as _adp
        dlg = await asyncio.wait_for(_ivp(client, _adp), _READ_TIMEOUT * 3)
        dlg_why = "WorldView/wndDialogMain/btnRight effectively visible (node + all ancestors)" if dlg else             "WorldView/wndDialogMain/btnRight missing or hidden (node or an ancestor)"
    except Exception as e:
        dlg, dlg_why = None, f"in_dialogue raised {type(e).__name__}: {e}"
    rows.append(_row("in_dialogue", "WARN" if dlg else "OK", 0, str(dlg), dlg_why))
    rows.append(_row("client.in_combat", "OK" if getattr(client, "in_combat", False) else "WARN", 0,
                     str(getattr(client, "in_combat", None)), "flag read by the Combat runner (updated every 100 ms); " + ("in_battle(): " + ("; ".join(reason) if reason else "combat evidence found") if ib is not None else "in_battle unavailable")))
    for name in COMBAT_UI_NODES:
        wins, err = await _try(client.root_window.get_windows_with_name(name))
        vis = await effective_visible_count(wins)          # node AND all ancestors up to RootWindow
        rows.append(_row(f"UI {name}", "OK" if vis else "WARN", 0, f"{len(wins or [])} found, {vis} visible", err))
    rows.extend(await spell_selection_tree(client))
    return rows


async def _node_line(w, depth):
    name, _ = await _try(w.name())
    typ, _ = await _try(w.maybe_read_type_name())
    vis, _ = await _try(w.is_visible())
    return f"{'  ' * depth}{name or '?'} [{typ or '?'}] {'visible' if vis else ('hidden' if vis is not None else 'vis?')}"


async def spell_selection_tree(client, max_children: int = 14) -> list[dict]:
    """Synthetic tree of the SpellSelection node (or ConfirmTargetsWindow): the node, its parent's other children
    (siblings) and its first children / grandchildren, so card and Pass-button paths can be mapped on the IT build."""
    rows: list[dict] = []
    for name in ("SpellSelection", "ConfirmTargetsWindow"):
        wins, err = await _try(client.root_window.get_windows_with_name(name), _READ_TIMEOUT * 3)
        if not wins:
            continue
        w = wins[0]
        lines = ["node: " + await _node_line(w, 0)]
        parent, _e = await _try(w.parent())
        if parent is not None:
            lines.append("parent: " + (await _node_line(parent, 0)))
            sibs, _e = await _try(parent.children())
            for s in (sibs or [])[:max_children]:
                if s is not w:
                    lines.append("sibling: " + await _node_line(s, 0))
        kids, _e = await _try(w.children())
        for k in (kids or [])[:max_children]:
            lines.append("child: " + await _node_line(k, 0))
            gk, _e = await _try(k.children())
            for g in (gk or [])[:6]:
                lines.append("  grandchild: " + await _node_line(g, 1))
        if len(kids or []) > max_children:
            lines.append(f"... {len(kids) - max_children} more children")
        rows.append(_row(f"UI tree {name}", "OK", 0, f"{len(kids or [])} children", "\n".join(lines)))
    return rows


async def gameclient_rtti_rows(client, base: int = 0, max_rows: int = 30) -> list[dict]:
    """GameClient+0x... slots (0x0..0x28000) whose RTTI contains Camera / Duel / Combat / World (max `max_rows`)."""
    from src.erebus_core.memory import resolve as R
    sc, err = await _try(R.scan_game_client(client), 30.0)
    if not sc:
        return [_row("GameClient RTTI scan (Camera/Duel)", "FAIL", 0, "", err or "scan failed", base)]
    hits = R.gc_hits(sc)
    rows = [_row("GameClient RTTI scan (Camera/Duel)", "OK" if hits else "WARN", sc["base"],
                 f"{len(hits)} hits in {len(sc['ptrs'])} pointers (0x0..0x28000)", "" if hits else "no Camera/Duel/Combat/World RTTI", base)]
    for off, ptr, name in hits[:max_rows]:
        rows.append(_row(f"  GameClient+0x{off:X}", "OK", sc["base"] + off, name, f"-> 0x{ptr:X}", base))
    if len(hits) > max_rows:
        rows.append(_row("  ...", "OK", 0, f"{len(hits) - max_rows} more", "", base))
    for off, ptr, name in hits:
        if any(k in name for k in WORLD_DUMP_KEYS):
            rows.extend(await world_dump_rows(client, f"GameClient+0x{off:X} {name}", ptr, base))
    return rows


# ---- read-only layout dump of OrderedWorlds / WorldHubZoneMapper (layout unverified: dump first, decode later) ----
WORLD_DUMP_KEYS = ("OrderedWorlds", "WorldHubZoneMapper")
_DUMP_BYTES, _DUMP_DEREF, _DUMP_ELEMS = 0x80, 12, 6


def ascii_preview(raw: bytes, min_len: int = 3, limit: int = 48) -> str:
    """First printable-ASCII run of at least `min_len` bytes in `raw` ('' if none)."""
    run = bytearray()
    for b in bytes(raw) + b"\x00":
        if 32 <= b < 127:
            run.append(b)
            continue
        if len(run) >= min_len:
            return run[:limit].decode("ascii")
        run.clear()
    return ""


def vector_span(begin: int, end: int, max_bytes: int = 0x4000) -> int:
    """Element-byte span if (begin, end) look like a std::vector pointer pair, else 0."""
    from src.erebus_core.memory import resolve as R
    return end - begin if R.valid_ptr(begin) and R.valid_ptr(end) and 0 < end - begin <= max_bytes and not (end - begin) & 7 else 0


async def _read_raw(client, addr: int, n: int) -> bytes:
    from src.erebus_core.memory.memory_object import DynamicMemoryObject

    class _R(DynamicMemoryObject):
        pass
    return bytes(await _R(client.hook_handler, addr).read_bytes(addr, n))


async def world_dump_rows(client, label: str, ptr: int, base: int = 0) -> list[dict]:
    """First qwords of the object, each valid pointer's RTTI / readable string, and vector-like pointer pairs with their first
    elements. Read-only, every read bounded and wrapped; failures become rows, never exceptions."""
    import struct
    from src.erebus_core.memory import resolve as R
    raw, err = await _try(_read_raw(client, ptr, _DUMP_BYTES), 4.0)
    if not raw:
        return [_row(f"  dump {label}", "WARN", ptr, "", err or "unreadable", base)]
    q = [struct.unpack_from("<Q", raw, i)[0] for i in range(0, len(raw) - 7, 8)]
    rows = [_row(f"  dump {label}", "OK", ptr, f"{len(q)} qwords", " ".join(f"+{i * 8:X}:{v:X}" for i, v in enumerate(q)), base)]
    pre = ascii_preview(raw)
    if pre:
        rows.append(_row("    inline text", "OK", ptr, pre, "", base))
    shown = 0
    for i, v in enumerate(q):
        if shown >= _DUMP_DEREF or not R.valid_ptr(v):
            continue
        shown += 1
        nm = await R.rtti_name(client.hook_handler, v)
        tgt, _e = await _try(_read_raw(client, v, 0x40), 3.0)
        txt = ascii_preview(tgt) if tgt else ""
        rows.append(_row(f"    +0x{i * 8:X} -> 0x{v:X}", "OK", v, nm or txt or "?", f"rtti={nm or '-'} text={txt or '-'}", base))
        nxt = q[i + 1] if i + 1 < len(q) else 0
        span = vector_span(v, nxt)
        if span:
            els = []
            for k in range(min(span // 8, _DUMP_ELEMS)):
                e, _e = await _try(_read_raw(client, v + k * 8, 8), 3.0)
                ev = struct.unpack("<Q", e)[0] if e else 0
                t2, _e = await _try(_read_raw(client, ev, 0x40), 3.0) if R.valid_ptr(ev) else (None, "")
                els.append(f"[{k}] {ev:X} {ascii_preview(t2) if t2 else ''}")
            rows.append(_row(f"    +0x{i * 8:X}..+0x{i * 8 + 8:X} vector-like", "OK", v, f"{span // 8} slots", "; ".join(els), base))
    return rows


async def combat_ui_chain_rows(client, max_children: int = 24) -> list[dict]:
    """RootWindow -> ... -> PlanningPhaseSubWindow chain, siblings of its parent (HP / pip / combatant bars) and PassWindow children."""
    from src.erebus_core.memory import resolve as R
    node, err = await _try(R._find_combat_node(client), 10.0)
    if node is None:
        return [_row("UI chain PlanningPhaseSubWindow", "WARN", 0, "not found", err or "node absent (not created yet on this build?)")]
    chain, cur = [], node
    for _ in range(24):
        nm, _e = await _try(cur.name())
        chain.append(nm or "?")
        cur, _e = await _try(cur.parent())
        if cur is None:
            break
    lines = ["chain: " + " -> ".join(reversed(chain))]
    parent, _e = await _try(node.parent())
    if parent is not None:
        lines.append("parent: " + await _node_line(parent, 0))
        sibs, _e = await _try(parent.children())
        for sb in (sibs or [])[:max_children]:
            lines.append("parent-sibling: " + await _node_line(sb, 0))
        gp, _e = await _try(parent.parent())
        if gp is not None:
            lines.append("grandparent: " + await _node_line(gp, 0))
            for sb in ((await _try(gp.children()))[0] or [])[:max_children]:
                lines.append("grandparent-child: " + await _node_line(sb, 0))
    rows = [_row("UI chain PlanningPhaseSubWindow", "OK", 0, " -> ".join(reversed(chain)), "\n".join(lines))]
    wins, _e = await _try(node.get_windows_with_name("PassWindow"), 6.0)
    for w in (wins or [])[:1]:
        kids, _e = await _try(w.children())
        rows.append(_row("UI PassWindow children", "OK", 0, f"{len(kids or [])} children",
                         "\n".join(["node: " + await _node_line(w, 0)] + ["child: " + await _node_line(k, 0) for k in (kids or [])[:max_children]])))
    return rows


AOB_SOURCES = {"US AOB": "US AOB", "IT AOB": "IT AOB", "AOB": "AOB", "profile": "build profile (offline AOB)"}


def classify_offset(name: str, cached, source: str | None, fallbacks=(), rtti_layout=None) -> tuple[str, str, str]:
    """(level, how, note) of one GameClient offset, shared by the `camera offset` and `build match` rows so the report
    can no longer say OK and WARN about the same resolved offset.

    v1.1.0 counted only live-scan sources as OK: on the IT client the offsets come from the build profile (the same AOBs
    run offline on this exact exe), so every `build match` row said "AOB missing: static US fallback" while the
    `camera offset` rows of the very same offsets said OK (AOB)."""
    if cached is None:
        return "WARN", "unresolved", "offset not resolved yet"
    if rtti_layout and name in rtti_layout:
        return "OK", "RTTI scan", ""
    if source in AOB_SOURCES:
        return "OK", AOB_SOURCES[source], ""
    if source == "fallback" or name in set(fallbacks or ()):
        return "WARN", "static US fallback", "AOB missing and no RTTI layout: static US offset in use"
    return "OK", "resolved", ""            # value cached by a path that does not tag its source (e.g. a direct read)


def _rtti_layout(client) -> dict:
    try:
        from src.erebus_core.memory import resolve as R
        return (R._layout_cache.get(R._pid(client.hook_handler)) or (0, None, ""))[1] or {}
    except Exception:
        return {}


async def build_match_rows(client, base: int = 0) -> list[dict]:
    """Which AOB variant (US / IT) resolved every camera offset + the set_camera vtable slot, and how client.duel is
    reached (manager global, std::map entries, their RTTI). Read-only."""
    from src.erebus_core.memory import resolve as R
    from src.erebus_core.memory.memory_object import Primitive
    rows: list[dict] = []
    gc = client.game_client
    lay = _rtti_layout(client)
    for nm, label in (("elastic_camera_controller", "ElasticCamController"), ("free_camera_controller", "FreeCamController"),
                      ("selected_camera_controller", "selected controller"), ("is_freecam", "is_freecam"),
                      ("root_client_object", "root client object")):
        off, err = await _try(getattr(gc, nm)() if nm != "is_freecam" else gc.is_freecam())
        cached = getattr(gc, "_offset_lookup_cache", {}).get(nm)
        level, how, note = classify_offset(nm, cached, getattr(gc, "_offset_sources", {}).get(nm),
                                           getattr(gc, "_offset_fallbacks", ()), lay)
        rows.append(_row(f"build match {label}", level, 0,
                         f"GameClient+0x{cached:X} via {how}" if cached is not None else "unresolved",
                         err or note, base))
    vfn, err = await _try(gc.set_camera_vfn_offset())
    rows.append(_row("build match GameClient set_camera vtable slot", "OK" if vfn else "WARN", 0,
                     f"+0x{vfn:X} via {getattr(gc, '_offset_sources', {}).get('set_camera_vfn', '?')}" if vfn else "",
                     err or "US 0x478 / IT 0x498", base))
    # duel: manager global + map
    try:
        mgr_addr = await client.duel._manager_address()
    except Exception as e:
        mgr_addr, err = 0, f"{type(e).__name__}: {e}"
    if not mgr_addr:
        rows.append(_row("build match DuelManager global", "FAIL", 0, "", err or "pattern not found", base))
        return rows
    ptr, _e = await _try(client.duel.read_typed(mgr_addr, Primitive.int64))
    rows.append(_row("build match DuelManager global", "OK" if R.valid_ptr(ptr or 0) else "WARN", mgr_addr,
                     f"-> 0x{(ptr or 0):X}", "pattern: mov rcx,[rip+g]; call map::find; nop; mov rcx,[rsi+..]; test rcx,rcx", base))
    vals = await R.walk_duel_map(client.hook_handler, ptr) if R.valid_ptr(ptr or 0) else []
    lay = await R.manager_layout(client.hook_handler, ptr) if R.valid_ptr(ptr or 0) else {}
    lst = await R.walk_duel_list(client.hook_handler, ptr) if R.valid_ptr(ptr or 0) else []
    rows.append(_row("build match DuelManager layout", "OK" if lay.get("map_size", -1) >= 0 else "WARN", 0,
                     f"map head=0x{lay.get('map_head', 0):X} size={lay.get('map_size', -1)}; list head=0x{lay.get('list_head', 0):X} "
                     f"size={lay.get('list_size', -1)} ({len(lst)} ptr)", "ClientDuelManager: map +8/size +0x10, list +0x28/size +0x30", base))
    names = [(v, await rtti_of(client, v)) for v in vals[:8]]
    rows.append(_row("build match DuelManager std::map (+8)", "OK" if vals else "WARN", 0, f"{len(vals)} duel(s)",
                     "; ".join(f"0x{v:X}={n[0] or '?'}" for v, n in names) or "empty map: no duel known to this client", base))
    return rows


async def _guard(name, fn, rows, timeout, on_rows=None):
    """Run one check group with a hard timeout: a timeout / exception becomes a WARN / FAIL row, rows already produced
    stay, and the partial result list is flushed to `on_rows` so the UI shows every other check at once."""
    try:
        await asyncio.wait_for(fn(), timeout)
    except asyncio.CancelledError:
        raise
    except (asyncio.TimeoutError, TimeoutError):
        rows.append(_row(name, "WARN", 0, "", f"check timed out after {timeout:g}s (skipped, other checks continue)"))
    except Exception as e:
        rows.append(_row(name, "FAIL", 0, "", f"{type(e).__name__}: {e}"))
    if on_rows is not None:
        try:
            on_rows(list(rows))
        except Exception:
            pass


HEALTH_TIMEOUT = 3.0          # one simple check / group
HEAVY_TIMEOUT = 15.0          # UI-tree / RTTI-scan groups that legitimately walk many windows


async def health_check(client, scan: bool = True, on_rows=None) -> list[dict]:
    """Offset & AOB checks on a hooked client. Always returns rows (partial ones are flushed to `on_rows`); never raises."""
    rows: list[dict] = []
    try:
        mod = await asyncio.wait_for(module_info(client), HEALTH_TIMEOUT)
    except Exception as e:
        return [_row("BaseAddress", "FAIL", detail=f"{MODULE} not found: {type(e).__name__}: {e}")]
    base = mod["base"]
    rows.append(_row("BaseAddress", "OK" if base else "FAIL", base, f"size 0x{mod['size']:X}", MODULE, base))
    if on_rows:
        on_rows(list(rows))

    async def g_root():
        from src.erebus_core.memory import resolve as R
        # RootWindow
        addr, err = await _try(client.root_window.read_base_address())
        if addr:
            cls, _ = await rtti_of(client, addr)
            rows.append(_row("RootWindow", "OK" if cls else "WARN", addr, cls or "RTTI unreadable",
                             "" if cls else "address resolved but RTTI name empty", base))
        else:
            rows.append(_row("RootWindow", "FAIL", 0, "", err or "hook inactive / zero address"))


    async def g_player():
        from src.erebus_core.memory import resolve as R
        # LocalPlayer
        paddr, err = await _try(client.client_object.read_base_address())
        if paddr:
            cls, _ = await rtti_of(client, paddr)
            gid, _e = await _try(client.client_object.global_id_full())
            rows.append(_row("LocalPlayer", "OK" if cls else "WARN", paddr, f"{cls} gid={gid}", "", base))
        else:
            rows.append(_row("LocalPlayer", "FAIL", 0, "", err or "player hook inactive"))


    async def g_name():
        from src.erebus_core.memory import resolve as R
        # WizPlayerNameBehavior
        from src import character_name as cn
        beh, err = await _try(cn._name_behavior(client), 6.0)
        if beh is None:
            rows.append(_row("WizPlayerNameBehavior", "FAIL", 0, "", err or "behavior not found on client_object"))
        else:
            baddr = await beh.read_base_address()
            rows.append(_row("WizPlayerNameBehavior", "OK", baddr, "found", "", base))
            for off in (cn._OFF_FULL, cn._OFF_FIRST, cn._OFF_LAST):
                res, err = await _try(cn.read_text_field(beh, off))
                text = cn.clean_text(res[0]) if res else ""
                rows.append(_row(f"WizPlayerNameBehavior+0x{off:X}", "OK" if text else "WARN", baddr + off, text,
                                 err or ("" if text else "empty (offset moved, or this field is unused)"), base))


    async def g_duel():
        from src.erebus_core.memory import resolve as R
        # duel / combat (RTTI-validated, offsets as actually resolved on this build)
        from src.erebus_core.memory import resolve as R
        ph, err = await _try(client.duel.duel_phase())
        rows.append(_row("Duel state", "OK" if ph is not None else "WARN", 0, getattr(ph, "name", ph) if ph is not None else "",
                         err or "", base))
        dd, err = await _try(R.diagnose_duel(client), 15.0)
        dd = dd or {}
        if dd.get("base"):
            rows.append(_row("Duel", "OK" if dd.get("is_duel") else "WARN", dd["base"], dd.get("rtti") or "RTTI unreadable",
                             f"phase@+0xC4 raw={dd.get('phase_raw')} (default offset 196)" + (f"; {dd['error']}" if dd.get("error") else ""), base))
            po = dd.get("participant_off")
            if po is None:
                rows.append(_row("CombatParticipant list", "FAIL", dd["base"], "",
                                 "no std::vector of '*Participant*' RTTI objects within Duel+0x200 (layout changed?)", base))
            else:
                kinds = sorted({n for _a, n in dd["participants"]})
                note = "default offset" if po == 80 else f"SHIFTED from default 0x50"
                rows.append(_row("CombatParticipant list", "OK" if po == 80 else "WARN", dd["base"] + po,
                                 f"+0x{po:X} x{len(dd['participants'])} {','.join(kinds)}", note, base))
                # in combat only: RTTI of the pointers inside the first participant + layout verdict (read-only)
                pd, perr = await _try(R.diagnose_participant(client.hook_handler, dd["participants"][0][0]), 15.0)
                pd = pd or {}
                ptrs = ", ".join(f"+0x{o:X}={n}" for o, _p, n in pd.get("pointers", [])[:12])
                rows.append(_row("CombatParticipant[0] layout", "OK" if pd.get("layout") == "it" or (pd.get("layout") == "legacy" and ptrs) else "WARN",
                                 dd["participants"][0][0], f"{pd.get('layout') or '?'}; {ptrs or 'no RTTI pointers'}",
                                 pd.get("error") or perr or "GameStats @+0x148 = IT, @+0x140 = legacy", base))
        else:
            ui = await R.combat_ui_visible(client)
            rows.append(_row("Duel", "OK" if ui else "WARN", 0, "combat UI visible" if ui else "not in combat",
                             err or ("duel object not resolvable but CombatantControl UI is up" if ui else ""), base))


    async def g_pos():
        from src.erebus_core.memory import resolve as R
        # position / orientation (garbage-filtered; shows the offset that actually yields sane floats)
        pos, err = await _try(client.body.position())
        pok = pos is not None and R.sane_triple((pos.x, pos.y, pos.z))
        boff, _e = await _try(R.resolve_vec3(client.body, "body_pos", 88))
        rows.append(_row("Position", "OK" if pok else "WARN", 0,
                         R.fmt_triple((pos.x, pos.y, pos.z)) if pos is not None else "",
                         err or (f"+0x{boff[0]:X}" + ("" if boff[0] == 88 else " SHIFTED from default 0x58") if boff else ""), base))
        ori, err = await _try(client.body.orientation())
        ook = ori is not None and R.sane_triple((ori.pitch, ori.roll, ori.yaw), R.ANGLE_LIMIT)
        rows.append(_row("Orientation", "OK" if ook else "WARN", 0,
                         R.fmt_triple((ori.pitch, ori.roll, ori.yaw)) if ori is not None else "", err or "", base))


    async def g_combat():
        rows.extend(await combat_diagnostics(client))

    async def g_gc():
        rows.extend(await gameclient_rtti_rows(client, base))

    async def g_build():
        rows.extend(await build_match_rows(client, base))

    async def g_chain():
        rows.extend(await combat_ui_chain_rows(client))

    async def g_cam():
        from src.erebus_core.memory import resolve as R
        # camera / freecam (read-only validation of everything the freecam switch would touch)
        fc, err = await _try(R.freecam_diagnose(client), 20.0)
        if fc is None:
            rows.append(_row("Camera / Freecam", "FAIL", 0, "", err))
        else:
            ok, reason, checks = fc
            rows.append(_row("Camera / Freecam", "OK" if ok else "FAIL", 0,
                             "compatible" if ok else "REFUSED: " + reason,
                             "freecam allowed" if ok else "freecam is blocked on this build (incompatible IT camera offset/hook)", base))
            for name, cok, detail in checks:
                rows.append(_row(f"  camera: {name}", "OK" if cok else "FAIL", 0, detail, "", base))
            gc = client.game_client
            gcache = getattr(gc, "_offset_lookup_cache", {})
            lay = _rtti_layout(client)
            for nm, label in (("elastic_camera_controller", "ElasticCameraController"), ("free_camera_controller", "FreeCameraController"),
                              ("is_freecam", "is_freecam")):
                off = gcache.get(nm)
                level, how, _note = classify_offset(nm, off, getattr(gc, "_offset_sources", {}).get(nm),
                                                    getattr(gc, "_offset_fallbacks", ()), lay)
                rows.append(_row(f"camera offset {label}", level, 0,
                                 f"GameClient+0x{off:X} ({how})" if off is not None else "not resolved yet",
                                 "differs from US 0x%X" % R.US_CAM[nm] if off is not None and off != R.US_CAM[nm] else "", base))


    async def g_tp():
        from src.erebus_core.memory import resolve as R
        # teleport
        try:
            from src.erebus_core.memory.hooks import MovementTeleportHook
            active = client.hook_handler._check_if_hook_active(MovementTeleportHook)
            rows.append(_row("Teleport hook", "OK" if active else "WARN", 0, "active" if active else "inactive",
                             "" if active else "activated on demand (not an error)", base))
        except Exception as e:
            rows.append(_row("Teleport hook", "WARN", detail=str(e)))

        # autobot hook
        ab = getattr(client.hook_handler, "_autobot_address", None)
        hooks = list(dict.values(client.hook_handler._active_hooks)) if hasattr(client.hook_handler, "_active_hooks") else []
        rows.append(_row("Autobot hook", "OK" if ab else "WARN", ab or 0, f"{len(hooks)} hook(s) active" if ab else "not patched",
                         "" if ab else "no hook activated yet", base))


    async def g_aob(cls):
        from src.erebus_core.memory import hooks as H
        active_types = set(dict.keys(client.hook_handler._active_hooks))
        pat = getattr(cls, "pattern", None)
        if not pat:
            return
        if cls in active_types:
            rows.append(_row(f"AOB {cls.__name__}", "OK", 0, "hooked", "pattern already patched by an active hook", base))
            return
        a, err = await _try(client.hook_handler.pattern_scan(pat, module=getattr(cls, "module", MODULE)), 8.0)
        if a:
            rows.append(_row(f"AOB {cls.__name__}", "OK", a, "1 match", "", base))
        else:
            msg = err.split(": ", 1)[-1][:90]
            rows.append(_row(f"AOB {cls.__name__}", "FAIL", 0, "", "pattern not found (client updated?) " + msg))

    async def g_mouseless():
        from src.erebus_core.memory import hooks as H
        M = H.MouselessCursorMoveHook
        active = M in set(dict.keys(client.hook_handler._active_hooks))
        for label, pat, required in (("bool_one", M.BOOL_ONE_PATTERN, True), ("bool_two", M.BOOL_TWO_PATTERN, False)):
            name = f"AOB MouselessCursorMoveHook.{label}"
            if active:
                rows.append(_row(name, "OK", 0, "hooked", "mouseless active: pattern already patched", base))
                continue
            a, err = await _try(client.hook_handler.pattern_scan(pat, module=MODULE), 8.0)
            if a:
                rows.append(_row(name, "OK", a, "1 match", "", base))
            elif required:
                rows.append(_row(name, "FAIL", 0, "", "pattern not found (mouse_handler will fail) " + err.split(": ", 1)[-1][:90]))
            else:
                rows.append(_row(name, "WARN", 0, "", "optional (absent on IT): mouseless works without it"))

    G = lambda name, fn, t=HEALTH_TIMEOUT: _guard(name, fn, rows, t, on_rows)
    await G("RootWindow", g_root)
    await G("LocalPlayer", g_player)
    await G("WizPlayerNameBehavior", g_name, 9.0)
    await G("Duel / combat state", g_duel, HEAVY_TIMEOUT)
    await G("Position / Orientation", g_pos)
    await G("Combat diagnostics", g_combat, HEAVY_TIMEOUT)
    await G("GameClient RTTI scan", g_gc, HEAVY_TIMEOUT)
    await G("Build match (DuelManager / camera)", g_build, HEAVY_TIMEOUT)
    await G("Combat UI chain", g_chain, HEAVY_TIMEOUT)
    await G("Camera / Freecam", g_cam, HEAVY_TIMEOUT)
    await G("Teleport / Autobot hook", g_tp)
    if scan:
        from src.erebus_core.memory import hooks as H
        await G("AOB MouselessCursorMoveHook", g_mouseless, 20.0)
        for cls in (H.PlayerHook, H.PlayerStatHook, H.QuestHook, H.ClientHook, H.RootWindowHook, H.RenderContextHook,
                    H.MovementTeleportHook, H.DropsToggleHook):
            await G(f"AOB {cls.__name__}", lambda c=cls: g_aob(c), 10.0)
    return rows


def report_text(rows: list[dict], client_label: str = "") -> str:
    lines = [f"Erebus offset / AOB report {client_label}".strip(), ""]
    for r in rows:
        a = f"0x{r['address']:X}" if r.get("address") else "-"
        rva = f" RVA 0x{r['rva']:X}" if r.get("rva") else ""
        lines.append(f"[{r['status']:<4}] {r['name']:<34} {a:<18}{rva:<16} {r.get('value', '')}  {r.get('detail', '')}".rstrip())
    return "\n".join(lines)
