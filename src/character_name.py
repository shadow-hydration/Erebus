"""Active wizard name for a hooked client, readable in any in-game state.

Source chain (first plausible value wins, result cached per client):
  1. `WizPlayerNameBehavior` (matched by read_type_name) on client_object: std::string/std::wstring full name @+0x120 ("Player2 WizardB");
     fallback first @+0x170 + last @+0x190. Plain memory read, no UI, works anywhere in-game.
  2. `client_object.debug_name()` (CoreObject debug name, often a placeholder).
  3. `client.wizard_name` set earlier by the project (character-select screen).
  4. social party entry, UI `TitleScroll`, bounded UI scan (fallbacks).
`BasicChatPlayer.name_blob` is a packed blob and is deliberately not used.

Cache: pid -> (co.character_id, name), i.e. keyed by (pid, character_id); dropped when the
character_id changes or is 0 (character select). `social_systems_manager.player_gid` is not used
(it read as unreadable on live clients).

Everything is validated (`looks_like_name`) so an engine placeholder such as "Player Object" never
becomes a window title; any failure yields "" silently so the caller falls back to `<prefix>-N`.
`dump_candidates` ('Diagnose name') logs only the clean sources above.
"""
from __future__ import annotations

import asyncio
import re
import struct
import time

_READ_TIMEOUT = 1.5
_NAME_RE = re.compile(r"^[^\W\d_][\w'’ -]{1,39}$", re.UNICODE)
_PLACEHOLDER = ("player", "object", "template", "default", "wizard101", "client", "null", "none")


def looks_like_name(value) -> bool:
    if not isinstance(value, str):
        return False
    v = value.strip()
    if not _NAME_RE.match(v):
        return False
    low = v.lower()
    return not any(low == p or low.startswith(p + " ") or low.endswith(" " + p) for p in _PLACEHOLDER)


async def _from_debug_name(client) -> str:
    return (await asyncio.wait_for(client.client_object.debug_name(), _READ_TIMEOUT) or "").strip()


_NAME_BEHAVIOR = "WizPlayerNameBehavior"
_OFF_FULL, _OFF_FIRST, _OFF_LAST = 0x120, 0x170, 0x190
_MAX_BEHAVIORS = 60


async def _name_behavior(client):
    """The WizPlayerNameBehavior object of client_object, or None."""
    behs = await asyncio.wait_for(client.client_object.inactive_behaviors(), _READ_TIMEOUT)
    for b in behs[:_MAX_BEHAVIORS]:
        # vtable class name (what the old dump matched on) first; template name as fallback
        if await _safe(b.read_type_name()) == _NAME_BEHAVIOR or await _safe(b.behavior_name()) == _NAME_BEHAVIOR:
            return b
    return None


async def read_text_field(obj, offset: int):
    """(text, raw_head_hex) of an MSVC std::string OR std::wstring at obj+offset.
    narrow: SSO cap 15, size in bytes; wide: SSO cap 7, size in UTF-16 chars. ("", hex) if neither fits."""
    base = await obj.read_base_address() + offset
    head = bytes(await obj.read_bytes(base, 32))
    size, cap = _u64(head, 16), _u64(head, 24)
    if not 0 < size <= 256 or cap < size:
        return "", head.hex()
    for width, enc, sso_cap in ((1, "utf-8", 15), (2, "utf-16-le", 7)):
        n = size * width
        try:
            data = await obj.read_bytes(_u64(head), n) if cap > sso_cap else head[:n]
            t = bytes(data).decode(enc)
        except Exception:
            continue
        if t and t.isprintable():
            return t, head.hex()
    return "", head.hex()


async def name_behavior_fields(client) -> dict:
    """{'full': str, 'first': str, 'last': str} read from WizPlayerNameBehavior; {} if absent."""
    b = await _name_behavior(client)
    if b is None:
        return {}
    out = {}
    for key, off in (("full", _OFF_FULL), ("first", _OFF_FIRST), ("last", _OFF_LAST)):
        t, _raw = await _safe_pair(read_text_field(b, off))
        out[key] = clean_text(t)
    return out


async def _safe_pair(coro):
    r = await _safe(coro)
    return r if isinstance(r, tuple) else ("", "")


async def name_behavior_report(client) -> str:
    """'found=<bool>; +0x120=<text|''> raw=<head hex>; ...' for Diagnose name."""
    b = await _safe(_name_behavior(client))
    if not b:
        return "WizPlayerNameBehavior found=False"
    parts = ["WizPlayerNameBehavior found=True"]
    for off in (_OFF_FULL, _OFF_FIRST, _OFF_LAST):
        t, raw = await _safe_pair(read_text_field(b, off))
        parts.append(f"+0x{off:x}={t!r} raw={raw}")
    return "; ".join(parts)


async def _safe_bytes(coro) -> bytes:
    r = await _safe(coro)
    return r if isinstance(r, (bytes, bytearray)) else b""


async def _from_name_behavior(client) -> str:
    f = await name_behavior_fields(client)
    if looks_like_name(f.get("full")):
        return f["full"]
    return f"{f.get('first', '')} {f.get('last', '')}".strip() if f else ""


_TAG_RE = re.compile(r"<[^>]*>")
_NODE_KEYS = ("titlescroll", "name", "title", "wizard", "player", "character", "nameplate")
_SCAN_NODE_CAP, _SCAN_DEPTH, _SCAN_BUDGET = 600, 7, 1.5
_FULL_DEPTH, _FULL_BUDGET = 30, 8.0
_MAX_PARTY_ENTRIES = 128
_CACHE: dict = {}          # pid -> (character_id, name); dropped when character_id changes / is 0


def clean_text(value) -> str:
    """Strip DML markup (<center>..</center>, <color ..>) and control chars from UI text."""
    if not isinstance(value, str):
        return ""
    return _TAG_RE.sub("", value).replace(chr(0), "").strip()


# ---------------------------------------------------------------- raw memory helpers
def _u64(b: bytes, o: int = 0) -> int:
    return struct.unpack_from("<Q", b, o)[0]


def decode_name_bytes(raw: bytes) -> str:
    """Best-effort text of a raw name field: utf-8, then utf-16-le; "" if neither is printable."""
    if not raw:
        return ""
    for enc in ("utf-8", "utf-16-le"):
        try:
            t = raw.decode(enc).rstrip(chr(0))
        except UnicodeDecodeError:
            continue
        if t and t.isprintable():
            return t
    return ""


async def raw_string(obj, offset: int) -> bytes:
    """Raw bytes of the MSVC std::string at obj+offset (no decoding: a *packed* name is binary and
    `read_string_from_offset` silently turns undecodable utf-8 into ""). b"" if empty/implausible."""
    base = await obj.read_base_address() + offset
    head = await obj.read_bytes(base, 32)
    size = _u64(head, 16)
    if not 0 < size <= 256:
        return b""
    if size >= 16:
        return await obj.read_bytes(_u64(head), size)
    return bytes(head[:size])


# ---------------------------------------------------------------- UI scan
async def _is_visible(win) -> bool:
    try:
        return bool(await win.is_visible())
    except Exception:
        return True


async def scan_ui(client, keys=None, *, cap=None, depth=_FULL_DEPTH, budget=_FULL_BUDGET) -> list:
    """BFS over root_window pruning invisible branches. [(path, window_name, cleaned_text)] for every
    visible node with non-empty text (restricted to key-matching names if `keys`). Never raises."""
    out, seen = [], 0
    deadline = time.monotonic() + budget
    try:
        root = client.root_window
        queue = [(str(await root.name() or "root"), root, 0)]
    except Exception:
        return out
    while queue and (cap is None or seen < cap) and time.monotonic() < deadline:
        path, win, d = queue.pop(0)
        try:
            kids = await win.children() if d < depth else []
        except Exception:
            continue
        for kid in kids:
            seen += 1
            try:
                nm = await kid.name()
            except Exception:
                continue
            if not await _is_visible(kid):
                continue
            p = f"{path}/{nm}"
            if keys is None or any(k in (nm or "").lower() for k in keys):
                try:
                    txt = clean_text(await kid.maybe_text())
                except Exception:
                    txt = ""
                if txt and txt.isprintable():
                    out.append((p, nm, txt))
            queue.append((p, kid, d + 1))
    return out


async def scan_ui_nodes(client, keys=_NODE_KEYS) -> list:
    """Key-filtered, bounded variant used by the periodic title loop."""
    return await scan_ui(client, keys, cap=_SCAN_NODE_CAP, depth=_SCAN_DEPTH, budget=_SCAN_BUDGET)


async def _from_ui_scan(client) -> str:
    for _p, _nm, txt in await scan_ui_nodes(client):
        if looks_like_name(txt):
            return txt
    return ""


# ---------------------------------------------------------------- party (social) data
async def party_raw_entries(client) -> list:
    """[dict(gid, raw, mine, level, count, kind)] from the adventure party list; raw = undecoded bytes."""
    ssm = client.social_systems_manager
    me = await ssm.player_gid()
    plist = await ssm.adventure_party_list()
    rows = []
    if plist is None:
        return rows
    for party in await plist.adventure_party_list():
        try:
            count = await party.adventure_party_member_count()
        except Exception:
            count = -1
        ogid = await party.owner_gid()
        if ogid == me:
            rows.append(dict(gid=me, raw=await raw_string(party, 0x68), mine=True, level=0, count=count, kind="owner"))
        if not 0 <= count <= _MAX_PARTY_ENTRIES:     # garbage list header: do not walk it
            rows.append(dict(gid=ogid, raw=b"", mine=False, level=-1, count=count, kind="BAD-COUNT"))
            continue
        for entry in (await party.adventure_party_member_list())[:_MAX_PARTY_ENTRIES]:
            gid = await entry.character_gid()
            rows.append(dict(gid=gid, raw=await raw_string(entry, 0x58), mine=gid == me,
                             level=await entry.level(), count=count, kind="member"))
    return rows


async def party_entries(client) -> list:
    """[(gid, name_text, is_me)] decoded from party_raw_entries."""
    return [(r["gid"], decode_name_bytes(r["raw"]), r["mine"]) for r in await party_raw_entries(client)]


async def _from_party(client) -> str:
    for _gid, name, mine in await asyncio.wait_for(party_entries(client), _READ_TIMEOUT):
        if mine and looks_like_name(clean_text(name)):
            return clean_text(name)
    return ""


async def _from_ui(client) -> str:
    from src.utils import set_wizard_name_from_character_screen
    await asyncio.wait_for(set_wizard_name_from_character_screen(client), _READ_TIMEOUT)
    return (getattr(client, "wizard_name", None) or "").strip()


async def _safe(coro):
    try:
        return await coro
    except (asyncio.CancelledError, KeyboardInterrupt, SystemExit):
        raise
    except BaseException:                      # incl. AssertionError / memory errors: silent
        return ""


# ---------------------------------------------------------------- cache per (pid, character_id)
def _pid(client):
    return getattr(client, "process_id", None) or id(client)


async def _character_id(client):
    """int character_id (0 = no character, e.g. character select) or None if unreadable."""
    try:
        return int(await asyncio.wait_for(client.client_object.character_id(), _READ_TIMEOUT))
    except (asyncio.CancelledError, KeyboardInterrupt, SystemExit):
        raise
    except BaseException:
        return None


def clear_cache(client=None):
    if client is None:
        _CACHE.clear()
    else:
        _CACHE.pop(_pid(client), None)


async def read_character_name(client) -> str:
    pid, cid = _pid(client), await _character_id(client)
    if cid is not None:
        hit = _CACHE.get(pid)
        if hit and hit[0] != cid:                  # other PG or char-select (id 0): forget
            _CACHE.pop(pid, None)
            client.wizard_name = None
        elif hit and cid and looks_like_name(hit[1]):
            client.wizard_name = hit[1]
            return hit[1]
        if not cid:
            client.wizard_name = None
    name = clean_text(await _safe(_from_name_behavior(client)))
    if not looks_like_name(name):
        name = clean_text(await _safe(_from_debug_name(client)))
    if not looks_like_name(name):
        name = ""
        cached = getattr(client, "wizard_name", None)
        if looks_like_name(cached):
            name = cached.strip()
    if not name:
        for src in (_from_party, _from_ui, _from_ui_scan):
            n = clean_text(await _safe(src(client)))
            if looks_like_name(n):
                name = n
                break
    if not name:
        return ""
    client.wizard_name = name
    if cid:
        _CACHE[pid] = (cid, name)
    return name


# ---------------------------------------------------------------- diagnostics
async def dump_candidates(client) -> dict:
    """Clean, real sources only, for the 'Diagnose name' button: {label: (value, accepted)}."""
    out = {"name_behavior": await _safe(_from_name_behavior(client)),
           "debug_name": await _safe(_from_debug_name(client)),
           "wizard_name(attr)": getattr(client, "wizard_name", None) or "",
           "party(self)": await _safe(_from_party(client)),
           "TitleScroll(UI)": await _safe(_from_ui(client))}
    for label, getter in (("object_name", lambda: client.client_object.object_name()),
                          ("display_key", lambda: client.client_object.display_key())):
        out[label] = await _safe(asyncio.wait_for(getter(), _READ_TIMEOUT)) or ""
    res = {k: (v, looks_like_name(v)) for k, v in out.items()}
    f = await _safe(name_behavior_fields(client)) or {}
    for k in ("full", "first", "last"):
        res[f"WizPlayerNameBehavior.{k}"] = (f.get(k, ""), looks_like_name(f.get(k, "")))
    res["WizPlayerNameBehavior.raw"] = (await name_behavior_report(client), False)
    cid = await _character_id(client)
    res["character_id"] = (f"{cid} (0x{cid:x})" if isinstance(cid, int) else "unreadable", False)
    hit = _CACHE.get(_pid(client))
    res["cache(pid,character_id)"] = (repr(hit) if hit else "empty", bool(hit))
    return res
