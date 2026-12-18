"""Side-quest counters for the HUD / header: `<World> done/total · <Zone> done/total`.

Where the numbers come from (verified on the Wizard101 IT client, build Wizard_1_620_0_Live):
  * The client never holds the list of completed quests: `QuestClientManager` only has the ACTIVE quests (each with
    a `QuestTitle_*` lang key, no internal name), `CharacterRegistry` only the tracked quest / goal ids, and the
    server-side badge progress (`BadgeInfoList`) is not in memory unless the Badges page was opened. So the number of
    COMPLETED quests is not readable: it is shown as `?`. Nothing is guessed.
  * The only per-quest list the client ships is in Root.wad `Badges/**`: the game's own "Finish all <World> side
    quests" badges are requirement trees whose leaves are the side quests (`AH-FORB-SIDE-001_Complete` +
    `QuestTitle_*`). `tools/build_quest_catalog.py` turns them into `data/quest_catalog.json`; the totals here are
    counted from that tree. Main-story quests are NOT listed anywhere in the client files (the server defines them;
    mainline badges only name the last quest of a chapter), so they are not part of the total.
  * An OR group (e.g. "the school spell quest", one per school) counts once, like the badge does.
  * Zone totals: the zone code inside the entry name (`FORB`) is matched to one zone folder of the world
    (`AH_Z06_ForbiddenCity`); interiors (`AH_Z06I02_...`) count with their parent zone. A zone without a uniquely
    matched code shows `?` instead of a number.

Pure logic (no Qt, no game access)."""
from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROP_OR = 1
_ENTRY_RX = re.compile(r"^(?P<entry>.+?)_Complete$")
_ZONE_RX = re.compile(r"^(?P<world>[A-Za-z]+)_Z(?P<num>\d+)(?:I\d+)?(?:_|$)")


def data_path() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1])) / "data" / "quest_catalog.json"


# ------------------------------------------------------------------ zone keys
def zone_key(zone_path: str) -> tuple[str, str]:
    """('AH', 'Z06') for 'Ahmarra/AH_Z06_ForbiddenCity' and for its interiors ('.../AH_Z06I02_RuinedGallery');
    older worlds without a Zxx number use the folder itself: ('WC', 'WC_Hub'). ('', '') if unparsable."""
    seg = (zone_path or "").replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    m = _ZONE_RX.match(seg)
    if m:
        return m["world"].upper(), f"Z{int(m['num']):02d}"
    m = re.match(r"^([A-Za-z]+)_\w+$", seg)
    return (m[1].upper(), seg) if m else ("", "")


def world_dir(zone_path: str) -> str:
    return (zone_path or "").replace("\\", "/").split("/", 1)[0]


def camel_tokens(name: str) -> list[str]:
    """'AkashicCityY' -> ['akashic', 'city', 'y']; 'IslandOfTheStorm_B' -> ['island', 'of', 'the', 'storm', 'b']."""
    out = []
    for part in re.split(r"[^A-Za-z0-9]+", name or ""):
        out += [t.lower() for t in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", part)]
    return [t for t in out if t]


# quest-name codes that describe the kind of quest, not a place: never matched to a zone
GENERIC_CODES = {"main", "side", "misc", "explorer", "explore", "spell", "train", "info", "xtra", "opt"}


def match_zone_code(code: str, zones: dict[str, str]) -> str | None:
    """Zone key whose folder name the quest zone code abbreviates, only when exactly one zone matches.
    `zones` = {zone key: folder name}. Rule 1: the code starts a word of the name (FORB -> ForbiddenCity,
    STORM -> IslandOfTheStorm). Rule 2 (only if rule 1 finds nothing): a one-letter word equals the code's first
    letter (YELLOW -> AkashicCityY)."""
    c = (code or "").lower()
    if len(c) < 2 or c in GENERIC_CODES or c.isdigit():
        return None

    def desc(folder):                                  # drop the 'AH_Z06_' prefix
        return re.sub(r"^[A-Za-z]+_Z\d+(?:I\d+)?_", "", folder)

    hits = {k for k, f in zones.items() if any(t.startswith(c) for t in camel_tokens(desc(f)) if len(t) > 1)}
    if not hits:
        hits = {k for k, f in zones.items() if c[0] in [t for t in camel_tokens(desc(f)) if len(t) == 1]}
    return next(iter(hits)) if len(hits) == 1 else None


# ------------------------------------------------------------------ badge tree -> slots
def _get(node, key, default=None):
    try:
        v = node[key]
    except (KeyError, TypeError, IndexError):
        return default
    return default if v is None else v


def _text(v) -> str:
    return v.decode("latin-1", "replace") if isinstance(v, (bytes, bytearray)) else str(v or "")


AMBIGUOUS = {"entry": "*ambiguous*", "title": ""}


def badge_slots(name: str, badges: dict, _seen: frozenset = frozenset()) -> list[list[dict]]:
    """Requirement slots of a badge: each slot is a list of alternative quests ({entry, title}); the badge needs one
    quest per slot. Nested lists and `ReqHasBadge` references are expanded; children joined with ROP_OR merge into
    the previous slot. ORing whole groups of quests (Wizard City's legacy tree: 'main quest X OR all side quests OR
    ...') has no single count: that slot gets the AMBIGUOUS marker and the world total becomes unknown."""
    if name in _seen or name not in badges:
        return []
    return _slots(_get(badges[name], "m_requirements"), badges, _seen | {name})


def _slots(node, badges, seen) -> list[list[dict]]:
    if node is None:
        return []
    kids = _get(node, "m_requirements")
    if isinstance(kids, list):                                   # RequirementList
        out: list[list[dict]] = []
        for kid in kids:
            sub = _slots(kid, badges, seen)
            if not sub:
                continue
            if out and int(_get(kid, "m_operator", 0) or 0) == ROP_OR:
                merged = out[-1] + [q for s in sub for q in s]
                if len(sub) > 1:                                 # OR with a group of several quests
                    merged.append(AMBIGUOUS)
                out[-1] = merged
            else:
                out += sub
        return out
    entry = _text(_get(node, "m_entryName", ""))
    if entry:
        m = _ENTRY_RX.match(entry)
        return [[{"entry": m["entry"] if m else entry, "title": _text(_get(node, "m_displayName", ""))}]]
    badge = _text(_get(node, "m_badgeName", ""))
    if badge:
        return badge_slots(badge, badges, seen)
    return []


def entry_codes(entry: str) -> tuple[str, str]:
    """('AH', 'FORB') for 'AH-FORB-SIDE-001'."""
    parts = (entry or "").split("-")
    return (parts[0].upper(), parts[1].upper()) if len(parts) >= 3 else ((parts[0].upper() if parts else ""), "")


SIDE_ROOT_RX = re.compile(r"^(FinishAll\w*Side(?:Quests|line)|Finish\w*Sideline|\w+-Complete-Side\w*)$", re.I)


def build_catalog(badges: dict, zone_folders: dict[str, list[str]], *, client: str = "", doc: str = "") -> dict:
    """Catalog JSON from deserialized badge templates ({badge name: tree}) and the zone folders of every world
    ({world dir: ['AH_Z06_ForbiddenCity', ...]} from the GameData wad names)."""
    roots = sorted(n for n in badges if SIDE_ROOT_RX.match(n))
    referenced = set()
    for n in roots:                                            # roots used by another root are not roots
        referenced |= _badge_refs(_get(badges[n], "m_requirements"))
    roots = [n for n in roots if n not in referenced]
    candidates: dict[str, list[tuple[int, str]]] = {}      # code -> [(folders with that code, world dir)]
    for wdir, folders in zone_folders.items():
        if wdir.lower().startswith("housing"):
            continue
        codes = [zone_key(f"{wdir}/{f}")[0] for f in folders]
        codes = [c for c in codes if c]
        if codes:
            top = max(set(codes), key=codes.count)
            candidates.setdefault(top, []).append((codes.count(top), wdir))

    def pick_dir(code: str, filter_name: str) -> str:
        """The world folder of a badge: the one named like the badge's world filter ('Darkmoor', not the 'G14_DM'
        gauntlet that reuses DM_ zone names), else the folder with the most zones of that code."""
        cands = candidates.get(code, [])
        flat = re.sub(r"[^a-z]", "", (filter_name or "").lower())
        named = [d for _n, d in cands if flat and re.sub(r"[^a-z]", "", d.lower()) == flat]
        return named[0] if named else (max(cands)[1] if cands else "")

    worlds: dict[str, dict] = {}
    for root in roots:
        slots = badge_slots(root, badges)
        if not slots:
            continue
        prefixes = [entry_codes(q["entry"])[0] for s in slots for q in s if q is not AMBIGUOUS]
        code = max(set(prefixes), key=prefixes.count)
        wdir = pick_dir(code, _text(_get(badges[root], "m_badgeFilterName", "")))
        w = worlds.setdefault(code, {"world_dir": wdir, "badges": [], "slots": []})
        w["badges"].append(root)
        w["slots"] += slots
    for code, w in worlds.items():
        folders = zone_folders.get(w["world_dir"], [])
        zones: dict[str, str] = {}
        for f in sorted(folders, key=lambda f: (bool(re.search(r"_Z\d+I\d+", f)), f)):     # zone before interiors
            wc, zk = zone_key(f"{w['world_dir']}/{f}")
            if zk and wc == code and not re.search(r"_Z\d+I\d+", f):
                zones.setdefault(zk, f)
        code_map = {}
        quests, per_zone, unmapped, ambiguous = [], {}, {}, False
        for s in w.pop("slots"):
            if AMBIGUOUS in s:
                ambiguous = True
                s = [q for q in s if q is not AMBIGUOUS]
            zks = set()
            for q in s:
                zc = entry_codes(q["entry"])[1]
                if zc not in code_map:
                    code_map[zc] = match_zone_code(zc, zones)
                zks.add(code_map[zc])
            zk = zks.pop() if len(zks) == 1 else None
            if zk:
                per_zone[zk] = per_zone.get(zk, 0) + 1
            else:
                label = "+".join(sorted({entry_codes(q["entry"])[1] for q in s}))
                unmapped[label] = unmapped.get(label, 0) + 1
            for q in s:
                quests.append({"entry": q["entry"], "title": q["title"], "zone": zk, "alt": len(s) > 1})
        w["ambiguous"] = ambiguous
        w["total"] = None if ambiguous else sum(per_zone.values()) + sum(unmapped.values())
        if ambiguous:
            per_zone = {}                                        # no reliable count anywhere in this world
        w["zones"] = {k: {"total": n, "dir": zones.get(k, ""),
                          "codes": sorted(c for c, z in code_map.items() if z == k)} for k, n in sorted(per_zone.items())}
        w["unmapped"] = unmapped
        w["quests"] = quests
    return {"version": 1, "client": client, "doc": doc, "worlds": worlds}


def _badge_refs(node) -> set[str]:
    if node is None:
        return set()
    kids = _get(node, "m_requirements")
    if isinstance(kids, list):
        out = set()
        for k in kids:
            out |= _badge_refs(k)
        return out
    b = _text(_get(node, "m_badgeName", ""))
    return {b} if b else set()


# ------------------------------------------------------------------ runtime
@dataclass
class Catalog:
    worlds: dict = field(default_factory=dict)
    client: str = ""
    _by_title: dict = field(default_factory=dict)

    @staticmethod
    def load(path: Path | None = None) -> "Catalog":
        try:
            raw = json.loads(Path(path or data_path()).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return Catalog()
        worlds = raw.get("worlds") if isinstance(raw, dict) else None
        cat = Catalog(dict(worlds or {}), str(raw.get("client", "")) if isinstance(raw, dict) else "")
        for code, w in cat.worlds.items():
            for q in w.get("quests", []):
                if q.get("title"):
                    cat._by_title.setdefault(q["title"], (code, q.get("zone")))
        return cat

    def world_for(self, zone_path: str) -> str:
        """Catalog world code of a zone path ('' if the world has no side-quest badge)."""
        wc = zone_key(zone_path)[0]
        if wc in self.worlds:
            return wc
        wdir = world_dir(zone_path).lower()
        return next((c for c, w in self.worlds.items() if str(w.get("world_dir", "")).lower() == wdir and wdir), "")


def counts(cat: Catalog, zone_path: str, active_titles: list[str] | None = None) -> dict:
    """{world, zone_key, zone_dir, world_total, zone_total, world_done, zone_done, world_active, zone_active, badges}.
    Totals are None when unknown; `*_done` is always None (the client does not keep completed quests)."""
    out = {"world": "", "zone_key": "", "zone_dir": "", "world_total": None, "zone_total": None,
           "world_done": None, "zone_done": None, "world_active": 0, "zone_active": 0, "badges": []}
    code = cat.world_for(zone_path)
    if not code:
        return out
    w = cat.worlds[code]
    zk = zone_key(zone_path)[1]
    z = (w.get("zones") or {}).get(zk) if zk else None
    total = w.get("total")
    out.update(world=code, zone_key=zk, zone_dir=(z or {}).get("dir", ""),
               world_total=None if total is None else int(total),
               zone_total=int(z["total"]) if z else None, badges=list(w.get("badges") or []))
    for t in set(active_titles or []):
        hit = cat._by_title.get(t)
        if hit and hit[0] == code:
            out["world_active"] += 1
            if zk and hit[1] == zk:
                out["zone_active"] += 1
    return out


def fmt_pair(done, total) -> str:
    """'?/24', '3/24', '?/?'."""
    return f"{'?' if done is None else done}/{'?' if total is None else total}"


def readable_zone(folder_or_path: str) -> str:
    """'Ahmarra/AH_Z06_ForbiddenCity' -> 'Forbidden City' (fallback when the game's display name is unavailable)."""
    seg = (folder_or_path or "").replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    seg = re.sub(r"^[A-Za-z]+_Z\d+(?:I\d+)?_", "", seg)
    seg = re.sub(r"^[A-Z]{2,3}_", "", seg)
    return _spaced(seg) or seg


def _spaced(name: str) -> str:
    """'ForbiddenCity' -> 'Forbidden City', 'Survey_Camp' -> 'Survey Camp'; 'Z2' stays 'Z2'."""
    return " ".join(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", (name or "").replace("_", " ")).split())


def readable_world(world_segment: str) -> str:
    return _spaced(world_segment) or (world_segment or "")


def overlay_text(c: dict, world_name: str, zone_name: str, show_counts: bool = True) -> str:
    """`Ahmarra ?/24  ·  Forbidden City ?/2`; just `Ahmarra · Forbidden City` without counts / catalog data."""
    if not show_counts or not c.get("world"):
        return " · ".join(p for p in (world_name, zone_name) if p)
    left = f"{world_name} {fmt_pair(c.get('world_done'), c.get('world_total'))}".strip()
    right = f"{zone_name} {fmt_pair(c.get('zone_done'), c.get('zone_total'))}".strip() if zone_name else ""
    return "  ·  ".join(p for p in (left, right) if p)
