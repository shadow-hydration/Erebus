"""Deck Viewer (v1.1.2): read-only view of the selected client's equipped deck and Treasure Card book.

Three layers, each one optional so a missing piece degrades to an honest "unknown" instead of an invented value:

1. client memory (read only)    - the equipped deck item's `BasicDeckBehavior` spell list (SpellData: template id,
                                   enchantment, copies) and the player's `BasicTreasureBookBehavior` list (owned TCs).
                                   Pip costs come from the SpellTemplates the client keeps loaded for trained spells
                                   (`BasicSpellbookBehavior`), read with the same SpellRank reader the hand cards use
                                   since v1.1.0 (`duel_roster._rank_pips`).
2. local game files (read only) - Root.wad: TemplateManifest (template id -> `Spells/<file>.xml`), the spell file's
                                   m_name / m_displayName / m_sMagicSchoolName / m_sTypeName (verified on the IT
                                   client files), and Locale/<lang>/Spells.lang for the localised card name.
3. pure aggregation (this file) - copies grouping, totals, average pip cost (known costs only), school distribution,
                                   filter / search and the clipboard summary. No Qt, no game access: unit tested.

v1.2.4: the deck's spell list also holds the item cards granted by the gear, enabled or not. The ones switched off in
the spellbook (red X) are in the deck behavior's `m_exclusionMap` (template id -> copies switched off; serialized copy
in `m_serializedExclusionList`). Those copies are split into `disabled` rows: shown dimmed, never counted in the
totals, the average or the school bars, so the count matches the cards that can really be drawn in a duel.
"""
from __future__ import annotations

import struct
import threading
import zlib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable

# game school order (Deck Viewer bars / filter); anything else is grouped under its own name after these
SCHOOLS = ("Fire", "Ice", "Storm", "Myth", "Life", "Death", "Balance", "Star", "Sun", "Moon", "Shadow")
SCHOOL_COLORS = {"Fire": "#F2643A", "Ice": "#7CC6F2", "Storm": "#B07CF2", "Myth": "#F2D04A", "Life": "#5FD38A",
                 "Death": "#A0A6B4", "Balance": "#D9A35B", "Star": "#F5E27A", "Sun": "#F7A93B", "Moon": "#9FB4F5",
                 "Shadow": "#8E7BB8"}
MAX_COPIES = 99                 # one SpellData entry never holds more copies than that: anything above is a misread
MAX_ENTRIES = 400               # deck / book list cap (a corrupt list never makes the reader spin)
MAX_LOADED_TEMPLATES = 1500     # spellbook SpellTemplates scanned for pip costs


# ====================================================================== model
@dataclass
class DeckCard:
    template_id: int
    name: str = ""              # localised display name, else internal name, else 'Spell #id'
    internal: str = ""          # template file stem / m_name
    school: str = ""            # '' = unknown
    kind: str = ""              # m_sTypeName (Damage, AOE, Heal, Charm, ...); '' = unknown
    pips: int | None = None     # None = unknown (never shown as 0)
    xpip: bool = False
    copies: int = 1
    enchantment: int = 0
    disabled: bool = False      # v1.2.4: item card copies switched off in the spellbook (not in the playable deck)

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict) -> "DeckCard":
        pips = d.get("pips")
        return DeckCard(int(d.get("template_id") or 0), str(d.get("name") or ""), str(d.get("internal") or ""),
                        str(d.get("school") or ""), str(d.get("kind") or ""),
                        None if pips is None else int(pips), bool(d.get("xpip")), max(1, int(d.get("copies") or 1)),
                        int(d.get("enchantment") or 0), d.get("disabled") is True)

    def label(self) -> str:
        return self.name or self.internal or (f"Spell #{self.template_id}" if self.template_id else "?")


def sane_copies(q) -> int:
    """Copies of one SpellData entry: 0 / negative / implausible reads count as one copy."""
    try:
        q = int(q)
    except (TypeError, ValueError):
        return 1
    return q if 1 <= q <= MAX_COPIES else 1


def group_entries(entries: Iterable[dict]) -> list[dict]:
    """Raw SpellData rows ({template_id, quantity, enchantment}) -> one row per (template id, enchantment) with the
    copies summed, first-seen order. Rows without a template id are dropped."""
    out: dict[tuple[int, int], dict] = {}
    for e in entries or ():
        try:
            tid = int(e.get("template_id") or 0)
            ench = int(e.get("enchantment") or 0)
        except (TypeError, ValueError, AttributeError):
            continue
        if tid <= 0:
            continue
        row = out.setdefault((tid, ench), {"template_id": tid, "enchantment": ench, "copies": 0})
        row["copies"] += sane_copies(e.get("quantity", 1))
    return list(out.values())


def merge_exclusions(live: dict | None = None, serialized: Iterable | None = None) -> dict[int, int]:
    """{template id: copies switched off}: the live `m_exclusionMap` when it reads non-empty, else the serialized
    `m_serializedExclusionList` [(id, qty)]. Implausible ids / counts are dropped."""
    def clean(pairs) -> dict[int, int]:
        out: dict[int, int] = {}
        for tid, q in pairs:
            try:
                tid, q = int(tid), int(q)
            except (TypeError, ValueError):
                continue
            if tid > 0 and 1 <= q <= MAX_COPIES:
                out[tid] = min(MAX_COPIES, out.get(tid, 0) + q)
        return out
    got = clean((live or {}).items()) if isinstance(live, dict) else {}
    if got:
        return got
    try:
        return clean(list(serialized or ()))
    except (TypeError, ValueError):
        return {}


def apply_exclusions(rows: list[dict], exclusions: dict[int, int] | None) -> list[dict]:
    """Grouped deck rows -> the same rows with the switched-off item card copies moved to `disabled` rows (one per
    template id / enchantment, right after the active one). An id excluded more times than it is in the deck only
    disables the copies present; ids not in the deck are ignored."""
    left = {int(k): int(v) for k, v in (exclusions or {}).items()}
    out: list[dict] = []
    for r in rows or []:
        tid, copies = int(r.get("template_id") or 0), int(r.get("copies") or 0)
        off = min(copies, left.get(tid, 0))
        if off:
            left[tid] -= off
        if copies - off > 0:
            out.append({**r, "copies": copies - off, "disabled": False})
        if off:
            out.append({**r, "copies": off, "disabled": True})
    return out


def active_cards(cards: Iterable[DeckCard]) -> list[DeckCard]:
    return [c for c in cards if not c.disabled]


def school_key(school: str) -> tuple:
    return (SCHOOLS.index(school), "") if school in SCHOOLS else (len(SCHOOLS), school or "~")


def sort_cards(cards: list[DeckCard]) -> list[DeckCard]:
    """School order of the game, then pip cost (unknown last), then name; disabled item cards last."""
    return sorted(cards, key=lambda c: (c.disabled, school_key(c.school), c.pips is None, c.pips or 0,
                                        c.label().lower()))


@dataclass
class DeckSummary:
    total: int = 0                          # main deck copies that can be drawn (disabled item cards excluded)
    unique: int = 0
    tc_total: int = 0                       # Treasure Card copies
    avg_pips: float | None = None           # over main deck copies with a known, fixed cost
    pips_known: int = 0                     # copies that entered the average
    schools: dict = field(default_factory=dict)      # school -> copies (main deck), game order
    disabled: int = 0                       # v1.2.4: item card copies switched off (not in the totals)

    def to_dict(self) -> dict:
        return asdict(self)


def summarize(main: list[DeckCard], tcs: list[DeckCard] | None = None) -> DeckSummary:
    s = DeckSummary()
    s.disabled = sum(c.copies for c in main if c.disabled)
    main = active_cards(main)
    s.total = sum(c.copies for c in main)
    s.unique = len(main)
    s.tc_total = sum(c.copies for c in tcs or [])
    known = [(c.pips, c.copies) for c in main if c.pips is not None and not c.xpip]
    s.pips_known = sum(n for _p, n in known)
    s.avg_pips = round(sum(p * n for p, n in known) / s.pips_known, 2) if s.pips_known else None
    dist: dict[str, int] = {}
    for c in main:
        dist[c.school or ""] = dist.get(c.school or "", 0) + c.copies
    s.schools = {k: dist[k] for k in sorted(dist, key=lambda k: school_key(k))}
    return s


def schools_present(*lists: list[DeckCard]) -> list[str]:
    seen = {c.school for lst in lists for c in lst if c.school}
    return sorted(seen, key=school_key)


def filter_cards(cards: Iterable[DeckCard], school: str = "", query: str = "") -> list[DeckCard]:
    """Cards of `school` ('' = all) whose display or internal name contains every word of `query`."""
    words = [w for w in (query or "").lower().split() if w]
    out = []
    for c in cards:
        if school and c.school != school:
            continue
        hay = f"{c.name} {c.internal}".lower()
        if any(w not in hay for w in words):
            continue
        out.append(c)
    return out


def bar_fractions(dist: dict, width: int = 100) -> dict:
    """School -> bar length (0..width) proportional to its share of the deck; a present school is never 0."""
    total = sum(v for v in dist.values() if v > 0)
    if not total:
        return {k: 0 for k in dist}
    return {k: (max(1, round(width * v / total)) if v > 0 else 0) for k, v in dist.items()}


def copies_text(n: int) -> str:
    return f"×{n}" if n > 1 else ""


def pips_text(c: DeckCard) -> str:
    if c.xpip:
        return "X"
    return "?" if c.pips is None else str(c.pips)


def summary_text(snap: dict, tr=lambda k, **kw: k) -> str:
    """Plain-text deck summary for the clipboard (one line per card, `×n` copies, pips, school)."""
    main = [DeckCard.from_dict(d) for d in snap.get("main") or []]
    tcs = [DeckCard.from_dict(d) for d in snap.get("tc") or []]
    s = summarize(main, tcs)
    head = [tr("deck.copy.title", client=snap.get("client") or "-")]
    if snap.get("deck_name"):
        head.append(tr("deck.copy.deck", name=snap["deck_name"]))
    avg = "-" if s.avg_pips is None else f"{s.avg_pips:.2f}"
    head.append(tr("deck.copy.totals", total=s.total, unique=s.unique, tc=s.tc_total, avg=avg))
    if s.schools:
        head.append(", ".join(f"{k or '?'} {v}" for k, v in s.schools.items()))

    def block(title, cards):
        lines = [title]
        for c in sort_cards(cards):
            cp = f" x{c.copies}" if c.copies > 1 else ""
            school = c.school or "?"
            lines.append(f"  {c.label()}{cp}  [{pips_text(c)}p {school}{' ' + c.kind if c.kind else ''}]")
        return lines
    out = head + [""] + block(tr("deck.copy.main", n=s.total), active_cards(main))
    if s.disabled:
        out += [""] + block(tr("deck.copy.disabled", n=s.disabled), [c for c in main if c.disabled])
    out += [""] + block(tr("deck.copy.tc", n=s.tc_total), tcs)
    return "\n".join(out)


# ====================================================================== game files (Root.wad)
_PROP_NAME, _PROP_DISPLAY, _PROP_SCHOOL, _PROP_TYPE = 0x665CD49C, 0x91D8BC92, 0x79563758, 0xD56E74F1
_SPELL_PROPS = {_PROP_NAME: "internal", _PROP_DISPLAY: "display_key", _PROP_SCHOOL: "school", _PROP_TYPE: "kind"}


def _bits(d: bytes, p: int, n: int) -> int:
    v = int.from_bytes(d[p // 8:(p + n) // 8 + 2], "little") >> (p % 8)
    return v & ((1 << n) - 1)


def bind_payload(data: bytes) -> bytes:
    """Object stream of a KingsIsle BINd file (uncompressed, or zlib when flag 0x08 is set)."""
    if data[:4] != b"BINd":
        raise ValueError("not a BINd file")
    flags = struct.unpack_from("<I", data, 4)[0]
    if flags & 0x08 and len(data) > 0x0D and data[8] == 1:
        return zlib.decompress(data[0x0D:])
    return data[8:]


def parse_spell_file(data: bytes) -> dict:
    """{'internal', 'display_key', 'school', 'kind'} (only those found) from a `Spells/*.xml` BINd SpellTemplate.

    Top-level properties are [u32 size in bits][u32 property hash][value], each re-aligned to a byte; the four strings
    sit before the first bit-packed field on every spell file of the IT client (checked on a 400-file sample), so the
    walk stops as soon as they are found or the stream stops making sense."""
    d = bind_payload(data)
    out: dict[str, str] = {}
    if len(d) < 8:
        return out
    end = min(_bits(d, 32, 32), len(d) * 8)
    p = 64
    while p + 64 <= end and len(out) < len(_SPELL_PROPS):
        size, h = _bits(d, p, 32), _bits(d, p + 32, 32)
        if size < 64 or p + size > end:
            break
        key = _SPELL_PROPS.get(h)
        if key and size % 8 == 0 and p % 8 == 0:
            v = d[(p + 64) // 8:(p + size) // 8]
            if v and not v[0] & 1 and (v[0] >> 1) + 1 == len(v):
                out[key] = v[1:].decode("utf-8", "replace")
        p = (p + size + 7) // 8 * 8
    return out


def parse_lang(raw: bytes) -> dict[str, str]:
    """W101 .lang (UTF-16-LE): '1:<File>' header, then [key, '', value] triples."""
    try:
        lines = raw.decode("utf-16-le").lstrip("﻿").split("\r\n")
    except UnicodeDecodeError:
        return {}
    out, i = {}, 1
    while i + 2 < len(lines):
        k = lines[i].strip()
        if k:
            out[k] = lines[i + 2]
        i += 3
    return out


class WadIndex:
    """Synchronous, indexed reader of one KIWAD archive (the async `file_readers.Wad` scans the whole journal for
    every file). Read only; thread-safe for concurrent `get`."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._files: dict[str, tuple[int, int, int, bool]] = {}
        self._lock = threading.Lock()
        with open(self.path, "rb") as fp:
            fp.seek(5)
            version, count = struct.unpack("<ll", fp.read(8))
            if version >= 2:
                fp.read(1)
            for _ in range(count):
                offset, size, zsize = struct.unpack("<lll", fp.read(12))
                is_zip = struct.unpack("?", fp.read(1))[0]
                fp.read(4)                                        # crc
                n = struct.unpack("<l", fp.read(4))[0]
                name = fp.read(n).decode("utf-8", "replace")[:-1]
                self._files[name] = (offset, size, zsize, is_zip)

    def __contains__(self, name: str) -> bool:
        return name in self._files

    def names(self) -> list[str]:
        return list(self._files)

    def get(self, name: str) -> bytes:
        offset, size, _zsize, is_zip = self._files[name]
        with self._lock, open(self.path, "rb") as fp:
            fp.seek(offset)
            raw = fp.read(size)
        if is_zip:
            try:
                return zlib.decompress(raw)
            except zlib.error:
                return raw
        return raw


def wad_locale(lang: str) -> str:
    """Erebus UI language -> Root.wad locale folder (the IT client ships Locale/it and Locale/en-US)."""
    lang = (lang or "en").lower()
    return "en-US" if lang.startswith("en") else lang.split("-")[0]


class SpellCatalog:
    """template id -> card facts from the client's own files. Lazily opened, everything cached; every miss is None."""

    def __init__(self, install_dir: Path | str | None):
        self.install = Path(install_dir) if install_dir else None
        self._wad: WadIndex | None = None
        self._paths: dict[int, str] | None = None
        self._spells: dict[int, dict] = {}
        self._langs: dict[tuple[str, str], dict] = {}
        self._lock = threading.RLock()
        self.error = ""

    def _root(self) -> WadIndex | None:
        if self._wad is None and not self.error:
            try:
                if self.install is None:
                    raise FileNotFoundError("game path unknown")
                self._wad = WadIndex(self.install / "Data" / "GameData" / "Root.wad")
            except Exception as e:
                self.error = f"{type(e).__name__}: {e}"
        return self._wad

    def template_path(self, tid: int) -> str | None:
        with self._lock:
            if self._paths is None:
                self._paths = {}
                root = self._root()
                if root is not None and "TemplateManifest.xml" in root:
                    try:
                        from src.erebus_core.utils import parse_template_manifest_entries
                        self._paths = parse_template_manifest_entries(bind_payload(root.get("TemplateManifest.xml")))
                    except Exception as e:
                        self.error = f"TemplateManifest: {type(e).__name__}: {e}"
            return self._paths.get(int(tid))

    def spell(self, tid: int) -> dict:
        """{'path', 'internal', 'display_key', 'school', 'kind'} - only the facts that could be read."""
        tid = int(tid)
        with self._lock:
            if tid in self._spells:
                return self._spells[tid]
            info: dict = {}
            path = self.template_path(tid)
            if path:
                info["path"] = path
                info["internal"] = Path(path).stem
                root = self._root()
                if root is not None and path in root:
                    try:
                        info.update({k: v for k, v in parse_spell_file(root.get(path)).items() if v})
                    except Exception:
                        pass
            self._spells[tid] = info
            return info

    def lang(self, token: str, locale: str) -> str | None:
        """'Spells_00000665' -> localised text (locale first, en-US as fallback), None when not found."""
        if not token or "_" not in token:
            return None
        lf, key = token.split("_", 1)
        for loc in dict.fromkeys((locale, "en-US")):
            with self._lock:
                ck = (loc, lf)
                if ck not in self._langs:
                    table = {}
                    root = self._root()
                    name = f"Locale/{loc}/{lf}.lang"
                    if root is not None and name in root:
                        try:
                            table = parse_lang(root.get(name))
                        except Exception:
                            table = {}
                    self._langs[ck] = table
                txt = self._langs[ck].get(key)
            if txt and txt.isprintable():
                return txt
        return None

    def card(self, row: dict, locale: str) -> DeckCard:
        tid = int(row["template_id"])
        info = self.spell(tid)
        name = self.lang(info.get("display_key", ""), locale) or info.get("internal") or ""
        return DeckCard(tid, name, info.get("internal", ""), info.get("school", ""), info.get("kind", ""),
                        None, False, int(row.get("copies") or 1), int(row.get("enchantment") or 0),
                        row.get("disabled") is True)


# ====================================================================== client memory (async, read only)
async def _call(obj, name: str, default=None):
    from src.duel_roster import _opt
    return await _opt(obj, name, default, f"deck {name}")


async def _spell_rows(behavior) -> list[dict]:
    rows = []
    for entry in (await behavior.spell_list() or [])[:MAX_ENTRIES]:
        tid = await _call(entry, "template_id", 0)
        if not isinstance(tid, int) or tid <= 0:
            continue
        rows.append({"template_id": tid, "quantity": await _call(entry, "quantity", 1),
                     "enchantment": await _call(entry, "enchantment", 0)})
    return rows


async def find_deck(client_object):
    """(ClientDeckBehavior | None, deck item | None): the equipped item that carries a `BasicDeckBehavior`."""
    from src.erebus_core.memory.memory_objects.deck_behavior import ClientDeckBehavior
    equip = await client_object.try_get_equipment_behavior()
    if equip is None:
        return None, None
    for item in (await equip.item_list() or [])[:64]:
        try:
            beh = await item.search_behavior_by_name("BasicDeckBehavior")
            if beh:
                return ClientDeckBehavior(item.hook_handler, await beh.read_base_address()), item
        except Exception:
            continue
    return None, None


async def deck_display_key(item) -> str:
    """Lang key of the deck item's name ('Items_00027822'). Equipment items are plain `CoreObject`s whose
    `object_template()` is a `CoreTemplate` without `display_name` (v1.1.2 read '' on every IT client): the template is
    re-read as a `DynamicWizGameObjectTemplate` (display name at +168, verified live on two IT clients)."""
    from src.erebus_core.memory.memory_objects.game_object_template import DynamicWizGameObjectTemplate
    core = await item.object_template()
    if core is None:
        return ""
    if not hasattr(core, "display_name"):
        core = DynamicWizGameObjectTemplate(core.hook_handler, await core.read_base_address())
    key = await core.display_name()
    return key if isinstance(key, str) and key.isprintable() else ""


async def loaded_pip_costs(client_object) -> dict[str, tuple[int, bool]]:
    """{template m_name: (pips, xpip)} from the SpellTemplates the spellbook keeps loaded (trained spells)."""
    from src.duel_roster import _rank_pips
    from src.erebus_core.memory.memory_objects.spell_template import DynamicSpellTemplate
    book = await client_object.try_get_spellbook_behavior()
    if book is None:
        return {}
    out: dict[str, tuple[int, bool]] = {}
    for addr in (await book.read_shared_linked_list(112) or [])[:MAX_LOADED_TEMPLATES]:
        if not addr:
            continue
        tpl = DynamicSpellTemplate(book.hook_handler, addr)
        name = await _call(tpl, "name", "")
        if not isinstance(name, str) or not name or not name.isprintable() or name in out:
            continue
        got = await _rank_pips(await _call(tpl, "spell_rank", None))
        if got is not None:
            out[name] = got
    return out


async def deck_exclusions(deck) -> tuple[dict[int, int], str]:
    """(switched-off item cards {template id: copies}, state 'ok' | 'none' | 'unavailable'): the live exclusion map,
    else the serialized exclusion list. Read only; every failure degrades to 'unavailable' (nothing excluded)."""
    import asyncio
    live = serialized = None
    errors = 0
    try:
        live = await asyncio.wait_for(deck.exclusion_map(), 2.0)
    except Exception:
        errors += 1
    try:
        serialized = await asyncio.wait_for(deck.exclusion_list(), 2.0)
    except Exception:
        errors += 1
    got = merge_exclusions(live, serialized)
    if got:
        return got, "ok"
    return {}, ("unavailable" if errors == 2 else "none")


async def read_deck(client, catalog: SpellCatalog, locale: str) -> dict:
    """Snapshot for the Deck page. Raises HookNotActive / HookNotReady untouched (caller answers `not_ready`)."""
    import asyncio
    co = client.client_object
    sections = {"main": "unavailable", "tc": "unavailable", "pips": "unavailable", "names": "unavailable"}
    deck_name, main_rows, tc_rows = "", [], []
    deck, item = await find_deck(co)
    if deck is not None:
        main_rows = group_entries(await _spell_rows(deck))
        sections["main"] = "ok" if main_rows else "empty"
        excl, sections["exclusions"] = await deck_exclusions(deck)
        main_rows = apply_exclusions(main_rows, excl)
        try:
            key = await deck_display_key(item)
            deck_name = (await asyncio.to_thread(catalog.lang, key, locale)) if key else ""
        except Exception:
            deck_name = ""
    book = None
    try:
        book = await co.try_get_treasure_book_behavior()
    except Exception as e:
        from src.backend_services import hook_not_ready
        if hook_not_ready(e):
            raise
    if book is not None:
        tc_rows = group_entries(await _spell_rows(book))
        sections["tc"] = "ok" if tc_rows else "empty"
    main = await asyncio.to_thread(lambda: [catalog.card(r, locale) for r in main_rows])
    tcs = await asyncio.to_thread(lambda: [catalog.card(r, locale) for r in tc_rows])
    if any(c.internal for c in main + tcs):
        sections["names"] = "localized" if any(c.name and c.name != c.internal for c in main + tcs) else "internal"
    try:
        costs = await asyncio.wait_for(loaded_pip_costs(co), 6.0) if main or tcs else {}
    except Exception:
        costs = {}
    for c in main + tcs:
        hit = costs.get(c.internal)
        if hit is not None:
            c.pips, c.xpip = hit
    if costs:
        sections["pips"] = "ok"
    return {"ok": True, "deck_name": deck_name or "", "main": [c.to_dict() for c in sort_cards(main)],
            "tc": [c.to_dict() for c in sort_cards(tcs)], "sections": sections,
            "catalog_error": catalog.error}
