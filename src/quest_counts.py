"""Quest counters for the HUD / header / Quests page: `<Zone> done/total · <World> done/total`.

Where the numbers come from (checked on the Wizard101 IT client, build Wizard_1_620_0_Live):
  * The client never holds the list of completed quests: `QuestClientManager` only has the ACTIVE quests (each with
    a `QuestTitle_*` lang key and a `mainline` flag, no internal name), `CharacterRegistry` only the tracked quest /
    goal ids, and the server-side badge progress (`BadgeInfoList`) is not in memory unless the Badges page was opened.
    So COMPLETED quests come only from the local tracker (src.quest_tracker): auto-detected when an active quest leaves
    the quest log, or ticked by hand. Without tracked data the HUD shows `?` - nothing is guessed.
  * Side quests: Root.wad `Badges/**` has the game's own "Finish all <World> side quests" badges, requirement trees
    whose leaves are the side quests (`AH-FORB-SIDE-001_Complete` + `QuestTitle_*`). That list is complete.
  * Main-story quests: the client ships no per-quest list. The "Finish all <World> (main) quests" badges and a few
    others name the LAST quest of each storyline chapter (`AH-FLOOD-MAIN-013`); quest names are numbered per chapter,
    so chapter `FLOOD` has main quests 001..013. Those are listed as main quests; the ones only implied by the number
    are `derived` (no title in the files). Chapters whose last quest no badge names are not counted.
  * An OR group (e.g. "the school spell quest", one per school) counts once, like the badge does.
  * Zones: the zone code inside the quest name (`FORB`) is matched to one zone of the world: `AH_Z06_ForbiddenCity`
    (key `Z06`, interiors `AH_Z06I02_...` count with it) or, for older worlds without Zxx numbers, a folder path
    (`MS_Death` for `DTH1`..`DTH3`, `WC_Streets/WC_Unicorn` for `UNICORN`). A quest whose code matches no single zone
    is counted in the world only ("unassigned").

v1.2.3 (same catalog version, extra fields):
  * The zone files (`gamedata.bin`, `triggers.xml` of every world wad) hold requirement nodes `<quest>_Complete` +
    the quest's `QuestTitle_*` key: they give the title key of main quests no badge names (the client reports that
    key for an active quest, identically on the IT and the US client) and chapters no badge names (AH-DARK-MAIN-*).
    Root.wad has no quest templates (quests are server-side), so there is no prerequisite graph in the files.
  * `chain`: storyline order of each world (build_chain): quest numbers inside a chapter, numbered zones in number
    order across chapters. The tracker marks every main quest before the active one as done (storyline).
  * Active quests are matched by learned quest id, then lang key, then IT / EN title (Catalog.match).

`tools/build_quest_catalog.py` writes `data/quest_catalog.json` (catalog version 2). Pure logic (no Qt, no game)."""
from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

CATALOG_VERSION = 2
ROP_OR = 1
_ENTRY_RX = re.compile(r"^(?P<entry>.+?)_Complete$")
_ZONE_RX = re.compile(r"^(?P<world>[A-Za-z]+)_Z(?P<num>\d+)(?:I\d+)?(?:_|$)")
_INTERIOR_RX = re.compile(r"_Z\d+I\d+")
_SKIP_RX = re.compile(r"gauntlet|arena|treasuretower|tutorial|^QA_|^G\d+_", re.I)
SCOPES = ("all", "main", "side")


def data_path() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1])) / "data" / "quest_catalog.json"


# ------------------------------------------------------------------ zone keys / paths
def _segments(zone_path: str) -> list[str]:
    return [s for s in (zone_path or "").replace("\\", "/").strip("/").split("/") if s]


def zone_key(zone_path: str) -> tuple[str, str]:
    """('AH', 'Z06') for 'Ahmarra/AH_Z06_ForbiddenCity' and for its interiors ('.../AH_Z06I02_RuinedGallery');
    older worlds without a Zxx number use the folder itself: ('WC', 'WC_Hub'). ('', '') if unparsable."""
    segs = _segments(zone_path)
    seg = segs[-1] if segs else ""
    m = _ZONE_RX.match(seg)
    if m:
        return m["world"].upper(), f"Z{int(m['num']):02d}"
    m = re.match(r"^([A-Za-z]+)_\w+$", seg)
    return (m[1].upper(), seg) if m else ("", "")


def world_dir(zone_path: str) -> str:
    segs = _segments(zone_path)
    return segs[0] if segs else ""


def rel_path(zone_path: str) -> str:
    """'MooShu/MS_Death/MS_Death_Zone1' -> 'MS_Death/MS_Death_Zone1' (world dropped, 'Interiors' kept)."""
    return "/".join(_segments(zone_path)[1:])


def is_interior(folder: str) -> bool:
    return bool(_INTERIOR_RX.search(folder or ""))


def camel_tokens(name: str) -> list[str]:
    """'AkashicCityY' -> ['akashic', 'city', 'y']; 'IslandOfTheStorm_B' -> ['island', 'of', 'the', 'storm', 'b']."""
    out = []
    for part in re.split(r"[^A-Za-z0-9]+", name or ""):
        out += [t.lower() for t in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", part)]
    return [t for t in out if t]


# quest-name codes that describe the kind of quest, not a place: never matched to a zone
GENERIC_CODES = {"main", "side", "misc", "explorer", "explore", "spell", "train", "info", "xtra", "opt", "bonus",
                 "tut", "intro", "lore"}


def _desc(folder: str) -> str:
    return re.sub(r"^[A-Za-z]+_Z\d+(?:I\d+)?_", "", folder)


def match_zone_code(code: str, zones: dict[str, str]) -> str | None:
    """Zone key whose folder name the quest zone code abbreviates, only when exactly one zone matches.
    `zones` = {zone key: folder name}. Rule 1: the code starts a word of the name (FORB -> ForbiddenCity,
    STORM -> IslandOfTheStorm). Rule 2 (only if rule 1 finds nothing): a one-letter word equals the code's first
    letter (YELLOW -> AkashicCityY)."""
    c = (code or "").lower()
    if len(c) < 2 or c in GENERIC_CODES or c.isdigit():
        return None
    hits = {k for k, f in zones.items() if any(t.startswith(c) for t in camel_tokens(_desc(f)) if len(t) > 1)}
    if not hits:
        hits = {k for k, f in zones.items() if c[0] in [t for t in camel_tokens(_desc(f)) if len(t) == 1]}
    return next(iter(hits)) if len(hits) == 1 else None


def _abbreviates(code: str, token: str) -> int:
    """2 = the token starts with the code (PLAG -> plague), 1 = the code's letters appear in order in the token and it
    starts with the same letter (DTH -> death, PYM -> pyramid), 0 = no match."""
    if len(token) < 2 or not code or token[0] != code[0]:
        return 0
    if token.startswith(code):
        return 2
    it = iter(token)
    return 1 if all(ch in it for ch in code) else 0


def match_path_code(code: str, paths: list[str]) -> str | None:
    """Folder path (relative to the world) a quest zone code abbreviates, for worlds without Zxx zones.
    Only the last folder name of each path is compared. Ties: a trailing digit of the code picks the folder with that
    number (DTH1 -> MS_Death_Zone1_...), then the shortest path; several equally good paths fall back to their
    common parent folder (PYM1 -> KT_Pyramid). None when nothing (or only the world itself) matches."""
    raw = (code or "").lower()
    letters = re.sub(r"\d+$", "", raw)
    digit = raw[len(letters):]
    if len(letters) < 2 or letters in GENERIC_CODES:
        return None
    best, hits = 0, []
    for p in paths:
        toks = camel_tokens(_desc(p.rsplit("/", 1)[-1]))
        words = [t for t in toks if not t.isdigit()]
        score = max((_abbreviates(letters, t) for t in words), default=0)
        if score < 2 and any("".join(words[i:j]).startswith(letters)        # NEWV -> New Vicorgia
                             for i in range(len(words)) for j in range(i + 2, len(words) + 1)):
            score = 2
        if score and score >= best:
            if score > best:
                best, hits = score, []
            hits.append((p, toks))
    if not hits:
        return None
    if digit and len(hits) > 1:
        num = [(p, t) for p, t in hits if str(int(digit)) in t]
        if len(num) == 1:
            return num[0][0]
    if len(hits) == 1:
        return hits[0][0]
    depth = min(p.count("/") for p, _ in hits)
    shallow = [p for p, _ in hits if p.count("/") == depth]
    if len(shallow) == 1:                                # MS_Death over MS_Death/MS_Death_Zone2_...
        return shallow[0]
    leaves = [(p, p.rsplit("/", 1)[-1].lower()) for p, _ in hits]
    roots = [p for p, leaf in leaves if all(other.startswith(leaf) for _q, other in leaves)]
    if len(roots) == 1:                                  # WC_Triton vs WC_Triton_Underwater: the base zone
        return roots[0]
    parts = [p.split("/") for p, _ in hits]
    common = []
    for segs in zip(*parts):
        if len(set(segs)) != 1:
            break
        common.append(segs[0])
    return "/".join(common) or None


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
    ...') gets the AMBIGUOUS marker: every quest of such a slot is then counted on its own."""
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


_MAIN_RX = re.compile(r"^(?P<w>[A-Za-z]+)-(?P<z>[A-Za-z0-9]+)-MAIN-(?P<n>\d+)(?:-(?P<alt>[A-Za-z0-9]+))?$", re.I)


def is_main_entry(entry: str) -> bool:
    parts = (entry or "").upper().split("-")
    return len(parts) >= 3 and "MAIN" in parts[1:3]


SIDE_ROOT_RX = re.compile(r"^(FinishAll\w*Side(?:Quests|line)|Finish\w*Sideline|\w+-Complete-Side\w*)$", re.I)


def _all_entries(node, out: list):
    if isinstance(node, dict):
        e = node.get("m_entryName")
        if e:
            m = _ENTRY_RX.match(_text(e))
            out.append({"entry": m["entry"] if m else _text(e), "title": _text(node.get("m_displayName", ""))})
        for v in node.values():
            _all_entries(v, out)
    elif isinstance(node, list):
        for v in node:
            _all_entries(v, out)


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


class _Zones:
    """Zone units of one world: Zxx keys for numbered zones, folder paths for the others."""

    def __init__(self, code: str, wdir: str, folders: list[str]):
        self.code = code
        self.z: dict[str, str] = {}                              # 'Z06' -> 'AH_Z06_ForbiddenCity'
        paths: set[str] = set()                                  # other exterior folders + their parent folders
        for f in sorted(folders, key=lambda f: (is_interior(f), f.count("/"), f)):
            segs = f.split("/")
            leaf = segs[-1]
            if is_interior(leaf) or any(s.lower() == "interiors" or _SKIP_RX.search(s) for s in segs):
                continue                                         # interiors, gauntlets, arenas, towers: not zones
            wc, zk = zone_key(f"{wdir}/{f}")
            if zk.startswith("Z") and _ZONE_RX.match(leaf):
                if wc == code:
                    self.z.setdefault(zk, f)
                continue
            for i in range(1, len(segs) + 1):
                if not _ZONE_RX.match(segs[i - 1]):
                    paths.add("/".join(segs[:i]))
        self.paths = sorted(paths)

    def match(self, zone_code: str) -> str | None:
        if not zone_code:
            return None
        if self.z:
            hit = match_zone_code(zone_code, self.z)
            if hit:
                return hit
            by_folder = {f: k for k, f in self.z.items()}
            folder = match_path_code(zone_code, list(by_folder))    # abbreviations (DTH -> Death) on Zxx folders
            if folder in by_folder:
                return by_folder[folder]
        return match_path_code(zone_code, self.paths) if self.paths else None

    def dir_of(self, key: str) -> str:
        return self.z.get(key, key)


_ZONE_MAIN_RX = re.compile(r"^(?P<w>[A-Z]{2,3})-(?P<z>[A-Z0-9]+)-MAIN-(?P<n>\d{3})$")
_BRIDGE_RX = re.compile(r"^(PRE|POST|MID)[A-Z]", re.I)      # AR-PREAH-MAIN-001: hand-over quests between worlds


def zone_chapters(mentioned) -> dict[tuple[str, str], set[int]]:
    """{(world code, chapter): main quest numbers} named in the zone files. A chapter not named by any badge is only
    trusted with >= 2 distinct numbers covering at least half of 1..max (AH-FORD-MAIN-003 alone is a typo)."""
    out: dict[tuple[str, str], set[int]] = {}
    for e in mentioned or []:
        m = _ZONE_MAIN_RX.match(str(e).upper())
        if m and not _BRIDGE_RX.match(m["z"]):
            out.setdefault((m["w"], m["z"]), set()).add(int(m["n"]))
    return out


def norm_key(key) -> str:
    """Language-independent quest key: 'QuestTitle_00002291' / 'questtitle_00002291' / '00002291' -> '00002291'."""
    s = str(key or "").strip()
    return re.sub(r"^questtitle_", "", s, flags=re.I).upper()


def norm_text(text) -> str:
    """Quest title as shown (IT or EN): accents, case, punctuation and spacing ignored."""
    import unicodedata
    s = "".join(c for c in unicodedata.normalize("NFKD", str(text or "")) if not unicodedata.combining(c))
    return " ".join(re.sub(r"[\W_]+", " ", s.casefold()).split())        # ’ and ' both split words


def build_chain(code: str, quests: list[dict], zone_keys) -> tuple[list[list[str]], str]:
    """v1.2.3: storyline order of a world's main quests, as segments of main groups: inside a segment every quest
    comes after the previous ones. Quests are numbered per chapter (AH-BLUE-MAIN-001..004). Worlds with numbered
    zones (AH_Z00..Z10) play their zones in number order, so the chapters of those zones form ONE segment in zone
    order; two chapters sharing a zone, chapters tied to no single zone and older worlds (folder zones, order not in
    the files) keep one segment per chapter. Returns (segments, source)."""
    chapters: dict[str, list[tuple[int, str, str | None]]] = {}
    for q in quests:
        m = _MAIN_RX.match(q.get("entry", ""))
        if not q.get("main") or not m or m["alt"] or m["w"].upper() != code:
            continue
        lst = chapters.setdefault(m["z"].upper(), [])
        if q["group"] not in [g for _n, g, _z in lst]:
            lst.append((int(m["n"]), q["group"], q.get("zone")))
    numbered = any(re.fullmatch(r"Z\d+", k or "") for k in zone_keys)
    by_zone: dict[str, list[str]] = {}
    for ch, lst in chapters.items():
        zones = {z for _n, _g, z in lst}
        if numbered and len(zones) == 1 and re.fullmatch(r"Z\d+", next(iter(zones)) or ""):
            by_zone.setdefault(next(iter(zones)), []).append(ch)
    main_seg: list[str] = []
    single = set()
    for zk in sorted(by_zone, key=_zone_sort):
        if len(by_zone[zk]) == 1:
            ch = by_zone[zk][0]
            main_seg += [g for _n, g, _z in sorted(chapters[ch])]
            single.add(ch)
    segs = [main_seg] if main_seg else []
    segs += [[g for _n, g, _z in sorted(chapters[ch])] for ch in sorted(chapters) if ch not in single]
    return segs, ("zone-order" if main_seg else "chapter")


def build_catalog(badges: dict, zone_folders: dict[str, list[str]], *, client: str = "", doc: str = "",
                  zone_quests: dict | None = None) -> dict:
    """Catalog JSON (version 2) from deserialized badge templates ({badge name: tree}) and the exterior zone folders
    of every world ({world dir: ['AH_Z06_ForbiddenCity', 'MS_Death/MS_Death_Zone1_BurialGround', ...]}).
    v1.2.3 `zone_quests` (tools/build_quest_catalog.zone_quest_refs): {'titles': {quest: [QuestTitle keys]},
    'mentioned': [quest names]} from the zone files - the title key of main quests no badge names (matched against the
    client's active quests) and the chapters / last numbers no badge names."""
    zq = zone_quests or {}
    ztitles = {str(k): sorted(set(v)) for k, v in (zq.get("titles") or {}).items() if v}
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

    # main-story chapters: the highest numbered MAIN quest any badge names, per (world code, chapter code)
    chapters: dict[tuple[str, str], dict[int, list[dict]]] = {}
    for name in sorted(badges):
        found: list[dict] = []
        _all_entries(_get(badges[name], "m_requirements"), found)
        for q in found:
            m = _MAIN_RX.match(q["entry"])
            if m:
                chapters.setdefault((m["w"].upper(), m["z"]), {}).setdefault(int(m["n"]), [])
                lst = chapters[(m["w"].upper(), m["z"])][int(m["n"])]
                if q["entry"] not in [x["entry"] for x in lst]:
                    lst.append(q)
    for (wc, zc), nums in zone_chapters(zq.get("mentioned")).items():
        top = max(nums)
        if (wc, zc) in chapters:                                 # AH-BALE-MAIN-009 after the badge's 008
            chapters[(wc, zc)].setdefault(top, [])
        elif len(nums) >= 2 and 2 * len(nums) >= top:
            chapters[(wc, zc)] = {top: []}
    for (code, _z) in chapters:
        if code not in worlds:
            wdir = pick_dir(code, "")
            if wdir:
                worlds[code] = {"world_dir": wdir, "badges": [], "slots": []}

    for code, w in worlds.items():
        zs = _Zones(code, w["world_dir"], zone_folders.get(w["world_dir"], []))
        code_map: dict[str, str | None] = {}

        def zone_of(entry: str) -> str | None:
            zc = entry_codes(entry)[1]
            if zc not in code_map:
                code_map[zc] = zs.match(zc)
            return code_map[zc]

        quests: list[dict] = []
        seen: dict[str, dict] = {}
        for i, s in enumerate(w.pop("slots")):
            ambiguous = AMBIGUOUS in s
            s = [q for q in s if q is not AMBIGUOUS and q["entry"] not in seen]
            if not s:
                continue
            alt = len(s) > 1 and not ambiguous
            group = f"or:{s[0]['entry']}" if alt else ""
            for q in s:
                rec = {"entry": q["entry"], "title": q["title"], "zone": zone_of(q["entry"]),
                       "main": is_main_entry(q["entry"]), "derived": False, "alt": alt,
                       "group": group or q["entry"]}
                seen[q["entry"]] = rec
                quests.append(rec)
        has_main = False
        for (wc, zc), nums in sorted(chapters.items()):
            if wc != code:
                continue
            has_main = True
            for n in range(1, max(nums) + 1):
                group = f"main:{wc}-{zc}-{n:03d}"
                real = nums.get(n, [])
                if not real:
                    entry = f"{wc}-{zc}-MAIN-{n:03d}"
                    if entry not in seen:
                        rec = {"entry": entry, "title": "", "zone": zone_of(entry), "main": True, "derived": True,
                               "alt": False, "group": group}
                        seen[entry] = rec
                        quests.append(rec)
                    continue
                for q in real:
                    if q["entry"] in seen:                       # already listed by a side badge (old trees)
                        seen[q["entry"]].update(main=True, group=group)
                        continue
                    rec = {"entry": q["entry"], "title": q["title"], "zone": zone_of(q["entry"]), "main": True,
                           "derived": False, "alt": len(real) > 1, "group": group}
                    seen[q["entry"]] = rec
                    quests.append(rec)
        for q in quests:
            q["side"] = not q["main"]
            keys = ztitles.get(q["entry"], [])
            if not q["title"] and keys:                          # title key from the zone files (v1.2.3)
                q["title"], keys = keys[0], keys[1:]
                q["derived"] = False
            alt = [k for k in keys if k != q["title"]]
            if alt:
                q["alt_titles"] = alt
        groups: dict[str, dict] = {}
        for q in quests:
            g = groups.setdefault(q["group"], {"zones": set(), "main": q["main"]})
            g["zones"].add(q["zone"])
        for q in quests:                                       # an OR group spread over zones is world-level only
            if len(groups[q["group"]]["zones"]) > 1:
                q["zone"] = None
        per_zone: dict[str, dict] = {}
        unmapped: dict[str, int] = {}
        main_n = side_n = 0
        counted = set()
        for q in quests:
            if q["group"] in counted:
                continue
            counted.add(q["group"])
            main_n += q["main"]
            side_n += not q["main"]
            if q["zone"]:
                z = per_zone.setdefault(q["zone"], {"total": 0, "main": 0, "side": 0})
                z["total"] += 1
                z["main" if q["main"] else "side"] += 1
            else:
                label = entry_codes(q["entry"])[1] or "?"
                unmapped[label] = unmapped.get(label, 0) + 1
        zones = {}
        for k in sorted(set(zs.z) | set(per_zone)):
            z = per_zone.get(k, {"total": 0, "main": 0, "side": 0})
            zones[k] = {**z, "dir": zs.dir_of(k), "codes": sorted(c for c, v in code_map.items() if v == k)}
        chain, source = build_chain(code, quests, zs.z)
        w.update(total=main_n + side_n, main=main_n, side=side_n, main_known=has_main, zones=zones,
                 unmapped=unmapped, quests=quests, ambiguous=False, chain=chain, chain_source=source)
    return {"version": CATALOG_VERSION, "client": client, "doc": doc, "worlds": worlds}


# ------------------------------------------------------------------ runtime
def scope_ok(q: dict, scope: str) -> bool:
    return scope == "all" or (scope == "main") == bool(q.get("main"))


@dataclass
class Catalog:
    worlds: dict = field(default_factory=dict)
    client: str = ""
    version: int = 1
    _by_title: dict = field(default_factory=dict)               # norm lang key -> (world code, zone key, group, entry)
    _by_entry: dict = field(default_factory=dict)               # entry -> same tuple
    _by_name: dict = field(default_factory=dict)                # norm IT / EN title -> tuple, None when ambiguous
    _chain_pos: dict = field(default_factory=dict)              # (code, group) -> (segment, index)

    @staticmethod
    def load(path: Path | None = None) -> "Catalog":
        try:
            raw = json.loads(Path(path or data_path()).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return Catalog()
        if not isinstance(raw, dict):
            return Catalog()
        worlds = raw.get("worlds") if isinstance(raw.get("worlds"), dict) else {}
        cat = Catalog(dict(worlds), str(raw.get("client", "")), int(raw.get("version", 1) or 1))
        for code, w in cat.worlds.items():
            for q in w.get("quests", []):
                q.setdefault("main", False)
                q.setdefault("side", not q["main"])
                q.setdefault("group", f"or:{code}" if q.get("alt") else q.get("entry", ""))
                hit = (code, q.get("zone"), q["group"], q.get("entry", ""))
                if q.get("entry"):
                    cat._by_entry.setdefault(q["entry"], hit)
                for k in [q.get("title")] + list(q.get("alt_titles") or []):
                    if k:
                        cat._by_title.setdefault(norm_key(k), hit)
                for name in {norm_text(v) for v in (q.get("names") or {}).values()} - {""}:
                    prev = cat._by_name.get(name, hit)
                    cat._by_name[name] = hit if prev is not None and prev[2:] == hit[2:] else None
            for si, seg in enumerate(w.get("chain") or []):
                for i, g in enumerate(seg):
                    cat._chain_pos.setdefault((code, g), (si, i))
        return cat

    # ---- active quests (v1.2.3) ----
    def match(self, item, ids: dict | None = None):
        """Catalog quest of one active quest read from the client ({id, key, title, mainline} or a bare lang key):
        1. the quest id (QuestClientManager key, the same on every client language) when it was matched before
           (`ids`: {str(id): entry}, learned by src.quest_tracker); 2. the title lang key (`QuestTitle_00002291`, the
           same on the IT and the US client); 3. the shown title, compared with the catalog's IT and EN names.
        (world code, zone key, group, entry) or None."""
        if isinstance(item, str):
            item = {"key": item}
        if not isinstance(item, dict):
            return None
        qid = item.get("id")
        if ids and qid is not None:
            e = ids.get(str(qid))
            if e in self._by_entry:
                return self._by_entry[e]
        k = norm_key(item.get("key"))
        if k and k in self._by_title:
            return self._by_title[k]
        n = norm_text(item.get("title"))
        return self._by_name.get(n) if n else None

    def chain_pos(self, code: str, group: str):
        return self._chain_pos.get((code, group))

    def predecessors(self, code: str, entry: str) -> set[str]:
        """Main groups that come before `entry` in its storyline segment (empty when it is in no segment)."""
        hit = self._by_entry.get(entry)
        pos = self.chain_pos(code, hit[2]) if hit and hit[0] == code else None
        if pos is None:
            return set()
        seg = (self.worlds[code].get("chain") or [])[pos[0]]
        return set(seg[:pos[1]])

    def segment_zones(self, code: str, entry: str) -> set[str]:
        """Zones ('' = unassigned) whose main quests share the storyline segment of `entry`."""
        hit = self._by_entry.get(entry)
        pos = self.chain_pos(code, hit[2]) if hit and hit[0] == code else None
        if pos is None:
            return set()
        seg = set((self.worlds[code].get("chain") or [])[pos[0]])
        return {q.get("zone") or "" for q in self.world_quests(code) if q.get("group") in seg}

    # ---- lookups ----
    def world_for(self, zone_path: str) -> str:
        """Catalog world code of a zone path ('' if the world has no quest list)."""
        wdir = world_dir(zone_path).lower()
        by_dir = next((c for c, w in self.worlds.items() if wdir and str(w.get("world_dir", "")).lower() == wdir), "")
        if by_dir:
            return by_dir
        wc = zone_key(zone_path)[0]
        return wc if wc in self.worlds else ""

    def zone_for(self, code: str, zone_path: str) -> str:
        """Zone key of the catalog for a client zone path: the Zxx number of the folder or interior
        (`Ahmarra/Interiors/AH_Z07I07_ZandersAkasha` -> Z07), the deepest catalog folder containing it
        (`MooShu/MS_Death/MS_Death_Zone1_BurialGround` -> MS_Death), else a zone whose quest codes abbreviate the
        folder name (interiors of older worlds). '' when nothing fits."""
        w = self.worlds.get(code) or {}
        zones = w.get("zones") or {}
        if not zones or not zone_path:
            return ""
        segs = _segments(zone_path)
        for seg in reversed(segs[1:]):
            m = _ZONE_RX.match(seg)
            if m and m["world"].upper() == code:
                k = f"Z{int(m['num']):02d}"
                if k in zones:
                    return k
        rel = "/".join(segs[1:])
        best = ""
        for k in zones:
            if not re.fullmatch(r"Z\d+", k) and (rel == k or rel.startswith(k + "/")) and len(k) > len(best):
                best = k                                         # folder-path zone containing the client's zone
        if best:
            return best
        leaf_toks = [t for s in segs[1:] if s.lower() != "interiors" for t in camel_tokens(_desc(s))]
        hits = set()
        for k, z in zones.items():
            for c in z.get("codes") or []:
                letters = re.sub(r"\d+$", "", c.lower())
                if len(letters) >= 3 and letters not in GENERIC_CODES and any(
                        _abbreviates(letters, t) == 2 for t in leaf_toks if not t.isdigit()):
                    hits.add(k)
        return next(iter(hits)) if len(hits) == 1 else ""

    def world_quests(self, code: str) -> list[dict]:
        return list((self.worlds.get(code) or {}).get("quests") or [])

    def lookup_title(self, key: str):
        return self._by_title.get(norm_key(key)) if key else None

    def lookup_entry(self, entry: str):
        return self._by_entry.get(entry)

    def totals(self, code: str, zone: str | None = None, scope: str = "all") -> int | None:
        """Distinct quests (OR groups once) of a world, or of one zone of it ('' = unassigned ones)."""
        w = self.worlds.get(code)
        if not w:
            return None
        if self.version < 2 and zone is None and scope == "all":
            t = w.get("total")
            return None if t is None else int(t)
        groups = set()
        for q in w.get("quests") or []:
            if not scope_ok(q, scope):
                continue
            if zone is not None and (q.get("zone") or "") != zone:
                continue
            groups.add(q["group"])
        return len(groups)

    def zone_order(self, code: str) -> list[str]:
        return sorted((self.worlds.get(code) or {}).get("zones") or {}, key=_zone_sort)


def _zone_sort(k: str):
    m = re.match(r"^Z(\d+)$", k)
    return (0, int(m[1]), "") if m else (1, 0, k.lower())


def active_hits(cat: Catalog, active, ids: dict | None = None) -> list[tuple[dict, tuple]]:
    """[(active item, catalog hit)] of the client's active quests that are in the catalog (one per quest group)."""
    out, seen = [], set()
    for a in active or []:
        hit = cat.match(a, ids)
        if hit and hit[2] not in seen:
            seen.add(hit[2])
            out.append((a if isinstance(a, dict) else {"key": a}, hit))
    return out


def counts(cat: Catalog, zone_path: str, active_titles: list | None = None, progress=None,
           scope: str = "all", ids: dict | None = None) -> dict:
    """{world, zone_key, zone_dir, world_total, zone_total, world_done, zone_done, world_active, zone_active, badges,
    main_known, active_entries, main_active, source}. Totals are None when unknown (no catalog world / zone not
    attributable / a zone with no known quest). `*_done` is None unless `progress` (src.quest_tracker.CharacterView)
    has tracked data or a storyline position for that world / zone. `active_titles`: the client's active quests
    (dicts {id, key, title, mainline} or bare lang keys), matched by id / lang key / IT-EN title (Catalog.match).
    `source`: 'storyline' (a main quest of this world was seen in the quest log), 'tracked' (local ticks /
    auto-detected completions only) or '' (nothing)."""
    out = {"world": "", "zone_key": "", "zone_dir": "", "world_total": None, "zone_total": None,
           "world_done": None, "zone_done": None, "world_active": 0, "zone_active": 0, "badges": [],
           "main_known": False, "active_entries": [], "main_active": [], "source": ""}
    code = cat.world_for(zone_path)
    if not code:
        return out
    w = cat.worlds[code]
    zk = cat.zone_for(code, zone_path)
    z = (w.get("zones") or {}).get(zk) if zk else None
    wt = cat.totals(code, None, scope)
    zt = cat.totals(code, zk, scope) if z else None
    out.update(world=code, zone_key=zk, zone_dir=str((z or {}).get("dir", "")),
               world_total=wt if wt else None, zone_total=zt if zt else None,
               badges=list(w.get("badges") or []), main_known=bool(w.get("main_known")))
    if progress is not None:
        out["world_done"] = progress.done(cat, code, None, scope)
        if out["zone_total"] is not None:
            out["zone_done"] = progress.done(cat, code, zk, scope)
        out["source"] = progress.source(code) if hasattr(progress, "source") else ""
    for _a, hit in active_hits(cat, active_titles, ids):
        if hit[0] == code:
            out["world_active"] += 1
            out["active_entries"].append(hit[3])
            if cat.chain_pos(code, hit[2]) is not None or str(hit[2]).startswith("main:"):
                out["main_active"].append(hit[3])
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
    """'ForbiddenCity' -> 'Forbidden City', 'Survey_Camp' -> 'Survey Camp', 'SkallofWar' -> 'Skall of War' (v1.3.0:
    a lower-case `of` glued between two words); 'Z2' stays 'Z2'."""
    s = re.sub(r"(?<=[a-z]{3})of(?=[A-Z])", " of ", (name or "").replace("_", " "))
    return " ".join(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", s).split())


def _last_seg(path: str) -> str:
    return (path or "").replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def sub_zone(zone_path: str, zone_dir: str, sub_name: str | None = None) -> str:
    """v1.3.0: the interior / sub-zone the client is in when it is NOT the catalog zone its quests count with
    ('Ahmarra/Interiors/AH_Z10I05_SkallofWar' counted with Dark Water Trench -> 'Skall of War'); '' when the client
    stands in the catalog zone itself or the zone is not in the catalog. `sub_name`: the game's display name."""
    seg, dseg = _last_seg(zone_path), _last_seg(zone_dir)
    if not seg or not dseg or seg.lower() == dseg.lower():
        return ""
    return (sub_name or "").strip() or readable_zone(zone_path)


def zone_with_sub(zone_name: str, sub: str) -> str:
    """'Dark Water Trench (Skall of War)'; just the zone when there is no sub-zone or it has the same name."""
    sub = (sub or "").strip()
    if not sub or not zone_name or sub.lower() == zone_name.strip().lower():
        return zone_name or sub
    return f"{zone_name} ({sub})"


def readable_world(world_segment: str) -> str:
    return _spaced(world_segment) or (world_segment or "")


def lang_of(language: str) -> str:
    return "it" if (language or "").lower().startswith("it") else "en"


def zone_label(cat: Catalog, code: str, key: str, language: str = "en") -> str:
    """Display name of a catalog zone: the game's name stored by the generator, else the cleaned folder name."""
    z = ((cat.worlds.get(code) or {}).get("zones") or {}).get(key) or {}
    names = z.get("names") or {}
    return names.get(lang_of(language)) or names.get("en") or readable_zone(str(z.get("dir") or key))


def world_label(cat: Catalog, code: str, language: str = "en") -> str:
    w = cat.worlds.get(code) or {}
    names = w.get("names") or {}
    return names.get(lang_of(language)) or names.get("en") or readable_world(str(w.get("world_dir") or code))


def quest_label(q: dict, language: str = "en", fallback_main: str = "Main quest {n}") -> str:
    names = q.get("names") or {}
    name = names.get(lang_of(language)) or names.get("en")
    if name:
        return name
    m = _MAIN_RX.match(q.get("entry", ""))
    if q.get("derived") and m:
        return fallback_main.format(n=int(m["n"]), chapter=m["z"])
    return q.get("entry") or q.get("title") or "?"


def overlay_text(c: dict, world_name: str, zone_name: str, show_counts: bool = True,
                 labels: tuple[str, str] = ("Z", "W")) -> str:
    """`Ahmarra · Zanders Akasha  ·  Z ?/7  ·  W 3/41`; just `Ahmarra · Zanders Akasha` without counts / catalog."""
    names = " · ".join(p for p in (world_name, zone_name) if p)
    if not show_counts or not c.get("world"):
        return names
    zl, wl = labels
    z = f"{zl} {fmt_pair(c.get('zone_done'), c.get('zone_total'))}"
    w = f"{wl} {fmt_pair(c.get('world_done'), c.get('world_total'))}"
    return "  ·  ".join(p for p in (names, z, w) if p)


def compact_text(c: dict, labels: tuple[str, str] = ("Z", "W")) -> str:
    """`Z ?/7 · W 3/41` (narrow header)."""
    if not c.get("world"):
        return ""
    return (f"{labels[0]} {fmt_pair(c.get('zone_done'), c.get('zone_total'))} · "
            f"{labels[1]} {fmt_pair(c.get('world_done'), c.get('world_total'))}")
