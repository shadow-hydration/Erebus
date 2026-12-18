"""Local tracker of COMPLETED quests per character (v1.2.1).

The Wizard101 client keeps no list of completed quests in memory (only the active quest log, see
src.quest_counts), so completions are recorded here:
  * auto: an active quest that leaves the quest log on MISSING_POLLS consecutive reads is completed. A catalog quest
    (matched by its `QuestTitle_*` lang key) marks its catalog entry; any other quest (main-story quests are mostly
    not in the client files) is kept as a `learned` completion of the world / zone the wizard was in. An empty read
    right after a non-empty one (loading screen, client restarting) is ignored, never "everything completed".
  * manual: tick / untick single quests, "mark zone completed" / "reset zone" to align quests finished before Erebus.

  * storyline (v1.2.3): an active MAIN quest of the catalog's storyline (Catalog.chain) is stored per world
    (`story`); every main quest before it in the chain counts as completed, in the world and in each zone, without
    being written into the ticks (`done`). Ticks / auto-detections are merged on top; unticking a quest the storyline
    implies stores an exception (`undone`). A world with no main quest ever seen in the log keeps only the ticks.
  * quest ids (v1.2.3): the client's quest id of a matched active quest is remembered (`ids`, shared by every
    character): the next reads match it by id first, whatever the language of the client or of Erebus.

Storage: `<app data>/quest_progress.json` (%APPDATA%\\Erebus, outside the repo), keyed by the character id read from
the client (`cid:<n>`) or, without it, by the normalised wizard name. Pure logic (no Qt, no game access)."""
from __future__ import annotations

import json
import os
import re
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from src import quest_counts as QC

STORE_VERSION = 1
MISSING_POLLS = 2                    # reads in a row without the quest before it counts as completed


def store_path() -> Path:
    from src.app_dirs import app_data_dir
    return app_data_dir() / "quest_progress.json"


def normalize_name(name: str) -> str:
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", s).strip().lower()


def char_key(character_id=None, name: str = "") -> str:
    """'cid:123' from the client's character id, else 'name:<normalised name>', '' when neither is known."""
    try:
        cid = int(character_id or 0)
    except (TypeError, ValueError):
        cid = 0
    if cid > 0:
        return f"cid:{cid}"
    n = normalize_name(name)
    return f"name:{n}" if n else ""


def _empty(name: str = "") -> dict:
    return {"name": name, "done": {}, "learned": {}, "aligned": {}, "active": [], "missing": {}, "seen": {},
            "story": {}, "undone": {}, "updated": 0.0}


@dataclass
class CharacterView:
    """Read-only view of one character's record, used by quest_counts.counts and the Quests page."""
    rec: dict

    def is_done(self, entry: str) -> bool:
        return entry in (self.rec.get("done") or {})

    # ---- storyline (v1.2.3) ----
    def story(self, code: str) -> dict:
        """{entry: first seen} of the main quests of a world seen active in the quest log."""
        return dict((self.rec.get("story") or {}).get(code) or {})

    def story_entries(self, cat: QC.Catalog, code: str) -> list[str]:
        """Story entries of a world, furthest first (by chain position)."""
        def pos(e):
            hit = cat.lookup_entry(e)
            return cat.chain_pos(code, hit[2]) if hit else None
        return sorted((e for e in self.story(code) if pos(e) is not None), key=lambda e: pos(e), reverse=True)

    def excluded(self, entry: str) -> bool:
        return entry in (self.rec.get("undone") or {})

    def implied_groups(self, cat: QC.Catalog, code: str) -> set[str]:
        """Main groups completed according to the storyline: everything before each story entry in its segment."""
        out: set[str] = set()
        for e in self.story(code):
            out |= cat.predecessors(code, e)
        return out

    def story_zones(self, cat: QC.Catalog, code: str) -> set[str]:
        out: set[str] = set()
        for e in self.story(code):
            out |= cat.segment_zones(code, e)
        return out

    def is_implied(self, cat: QC.Catalog, code: str, entry: str, implied: set | None = None) -> bool:
        hit = cat.lookup_entry(entry)
        groups = self.implied_groups(cat, code) if implied is None else implied
        return bool(hit) and hit[2] in groups and not self.excluded(entry)

    def source(self, code: str) -> str:
        """'storyline' / 'tracked' / '' for a world (see quest_counts.counts)."""
        if self.story(code):
            return "storyline"
        return "tracked" if self.has_world(code) else ""

    def aligned(self, code: str, zone: str | None) -> bool:
        return zone in ((self.rec.get("aligned") or {}).get(code) or [])

    def has_world(self, code: str) -> bool:
        r = self.rec
        return (any(v.get("world") == code for v in (r.get("done") or {}).values())
                or any(v.get("world") == code for v in (r.get("learned") or {}).values())
                or bool((r.get("aligned") or {}).get(code)))

    def has_zone(self, code: str, zone: str) -> bool:
        r = self.rec
        return (self.aligned(code, zone)
                or any(v.get("world") == code and (v.get("zone") or "") == zone for v in (r.get("done") or {}).values())
                or any(v.get("world") == code and (v.get("zone") or "") == zone
                       for v in (r.get("learned") or {}).values()))

    def learned(self, code: str, zone: str | None = None, scope: str = "all") -> list[dict]:
        out = []
        for k, v in (self.rec.get("learned") or {}).items():
            if v.get("world") != code or not QC.scope_ok(v, scope):
                continue
            if zone is not None and (v.get("zone") or "") != zone:
                continue
            out.append({"key": k, **v})
        return out

    def done(self, cat: QC.Catalog, code: str, zone: str | None = None, scope: str = "all") -> int | None:
        """Completed quests of a world (zone None) or of one zone of it; None = no tracked data there ('?').
        Ticks + auto-detections + (v1.2.3) the main quests the storyline position implies; a zone is known from
        the storyline when its main quests are in the segment of the active main quest."""
        story = bool(self.story(code))
        if not self.has_world(code) and not story:
            return None
        if zone is not None and not self.has_zone(code, zone) and not (story and zone in self.story_zones(cat, code)):
            return None
        total = cat.totals(code, zone, scope) or 0
        implied = self.implied_groups(cat, code) if story else set()
        groups = set()
        for q in cat.world_quests(code):
            if not QC.scope_ok(q, scope) or (zone is not None and (q.get("zone") or "") != zone):
                continue
            if self.is_done(q["entry"]) or (q["group"] in implied and not self.excluded(q["entry"])):
                groups.add(q["group"])
        return min(total, len(groups) + len(self.learned(code, zone, scope)))


class QuestTracker:
    def __init__(self, path: Path | None = None, catalog: QC.Catalog | None = None):
        self.path = Path(path) if path else store_path()
        self.catalog = catalog if catalog is not None else QC.Catalog.load()
        self.data = self._load()

    # ---- storage ----
    def _load(self) -> dict:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = None
        if not isinstance(raw, dict) or not isinstance(raw.get("characters"), dict):
            return {"version": STORE_VERSION, "characters": {}, "ids": {}}
        if not isinstance(raw.get("ids"), dict):
            raw["ids"] = {}
        for k, rec in list(raw["characters"].items()):
            if not isinstance(rec, dict):
                del raw["characters"][k]
                continue
            base = _empty()
            base.update(rec)
            raw["characters"][k] = base
        return raw

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=1, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self.path)

    def record(self, key: str, name: str = "") -> dict:
        chars = self.data["characters"]
        if key not in chars:
            chars[key] = _empty(name)
        elif name and not chars[key].get("name"):
            chars[key]["name"] = name
        return chars[key]

    def characters(self) -> list[tuple[str, str]]:
        return sorted(((k, str(v.get("name") or k)) for k, v in self.data["characters"].items()),
                      key=lambda kv: kv[1].lower())

    def view(self, key: str) -> CharacterView | None:
        rec = self.data["characters"].get(key) if key else None
        return CharacterView(rec) if rec is not None else None

    def ids(self) -> dict:
        """{str(client quest id): catalog entry} learned from matched active quests."""
        return self.data.setdefault("ids", {})

    def match(self, item):
        return self.catalog.match(item, self.ids())

    def _learn(self, rec: dict, active: list, now: float) -> bool:
        """Learn quest ids and the storyline position from one read; True when something changed."""
        changed = False
        ids = self.ids()
        story = rec.setdefault("story", {})
        for a, hit in QC.active_hits(self.catalog, [a for a in active or [] if isinstance(a, dict)], ids):
            code, _z, group, entry = hit
            qid = a.get("id")
            if qid is not None and ids.get(str(qid)) != entry:
                ids[str(qid)] = entry
                changed = True
            if self.catalog.chain_pos(code, group) is not None and entry not in story.get(code, {}):
                story.setdefault(code, {})[entry] = now
                changed = True
        return changed

    # ---- auto-detection ----
    def observe(self, key: str, name: str, zone_path: str, active: list[dict], now: float | None = None) -> list[str]:
        """Feed one read of the quest log. Returns the lang keys that were just marked completed."""
        if not key:
            return []
        now = time.time() if now is None else now
        rec = self.record(key, name)
        cur = {str(a.get("key")) for a in active or [] if isinstance(a, dict) and a.get("key")}
        prev = set(rec.get("active") or [])
        if not cur and len(prev) >= 2:
            return []                                        # empty read after a full log: not trustworthy
        code = self.catalog.world_for(zone_path)
        zone = self.catalog.zone_for(code, zone_path) if code else ""
        learned = self._learn(rec, active, now)
        seen = rec.setdefault("seen", {})
        for a in active or []:
            if isinstance(a, dict) and a.get("key"):
                hit = self.match(a)
                seen[str(a["key"])] = {"main": bool(a.get("mainline")), "title": str(a.get("title") or ""),
                                       "world": code, "zone": zone, "entry": hit[3] if hit else ""}
        missing = rec.setdefault("missing", {})
        for k in list(missing):
            if k in cur:
                del missing[k]                               # back in the log: it was a bad read
        for k in prev - cur:
            missing[k] = int(missing.get(k, 0)) + 1
        completed = sorted(k for k, n in missing.items() if n >= MISSING_POLLS)
        for k in completed:
            del missing[k]
            self._complete_key(rec, k, code, zone, now)
        changed = learned or bool(completed) or rec.get("active") != sorted(cur | set(missing))
        rec["active"] = sorted(cur | set(missing))
        if changed:
            rec["updated"] = now
            self.save()
        return completed

    def _complete_key(self, rec: dict, k: str, code: str, zone: str, now: float):
        info = rec.get("seen", {}).pop(k, {}) or {}
        hit = (self.catalog.lookup_entry(info["entry"]) if info.get("entry") else None) or self.catalog.lookup_title(k)
        if hit:
            w, z, _g, entry = hit
            rec["done"][entry] = {"at": now, "how": "auto", "world": w, "zone": z or ""}
            return
        rec["learned"][k] = {"at": now, "how": "auto", "world": code or info.get("world", ""),
                             "zone": zone if code else info.get("zone", ""), "main": bool(info.get("main")),
                             "title": info.get("title", "")}

    # ---- manual ----
    def set_done(self, key: str, code: str, entries: list[str], done: bool, now: float | None = None):
        if not key:
            return
        now = time.time() if now is None else now
        rec = self.record(key)
        by_entry = {q["entry"]: q for q in self.catalog.world_quests(code)}
        implied = CharacterView(rec).implied_groups(self.catalog, code)
        undone = rec.setdefault("undone", {})
        for e in entries:
            if done and e in by_entry:
                rec["done"][e] = {"at": now, "how": "manual", "world": code, "zone": by_entry[e].get("zone") or ""}
                undone.pop(e, None)
            elif not done:
                rec["done"].pop(e, None)
                if e in by_entry and by_entry[e]["group"] in implied:
                    undone[e] = now                          # a correction of the storyline: kept unticked
        rec["updated"] = now
        self.save()

    def recalc_story(self, key: str, code: str, active: list, now: float | None = None) -> list[str]:
        """'Recalculate from the active quest': the storyline position of a world becomes the main quests of that
        world in the given quest-log read (older positions and storyline exceptions are dropped; ticks are kept).
        No main quest of the world in the log -> no storyline for it (ticks only). Returns the new story entries."""
        if not key or not code:
            return []
        now = time.time() if now is None else now
        rec = self.record(key)
        story = rec.setdefault("story", {})
        story.pop(code, None)
        entries = []
        for a, hit in QC.active_hits(self.catalog, [a for a in active or [] if isinstance(a, dict)], self.ids()):
            if hit[0] == code and self.catalog.chain_pos(code, hit[2]) is not None:
                story.setdefault(code, {})[hit[3]] = now
                entries.append(hit[3])
                if a.get("id") is not None:
                    self.ids()[str(a["id"])] = hit[3]
        world = {q["entry"] for q in self.catalog.world_quests(code)}
        for e in [e for e in rec.get("undone", {}) if e in world]:
            del rec["undone"][e]
        rec["updated"] = now
        self.save()
        return entries

    def unlearn(self, key: str, lang_key: str):
        rec = self.data["characters"].get(key)
        if rec and rec.get("learned", {}).pop(lang_key, None) is not None:
            self.save()

    def mark_zone(self, key: str, code: str, zone: str, done: bool, scope: str = "all", now: float | None = None):
        """'Mark zone completed' (done=True) / 'Reset zone' (done=False) for the quests of one zone ('' = the
        unassigned ones). Either way the zone counts as aligned: it then shows a number instead of '?'."""
        if not key:
            return
        now = time.time() if now is None else now
        rec = self.record(key)
        quests = [q for q in self.catalog.world_quests(code) if (q.get("zone") or "") == zone and QC.scope_ok(q, scope)]
        entries = [q["entry"] for q in quests]
        undone = rec.setdefault("undone", {})
        if done:
            for e in entries:
                rec["done"].setdefault(e, {"at": now, "how": "manual", "world": code, "zone": zone})
                undone.pop(e, None)
        else:
            implied = CharacterView(rec).implied_groups(self.catalog, code)
            for q in quests:
                rec["done"].pop(q["entry"], None)
                if q["group"] in implied:
                    undone[q["entry"]] = now
            for k in [k for k, v in rec["learned"].items() if v.get("world") == code and (v.get("zone") or "") == zone
                      and QC.scope_ok(v, scope)]:
                del rec["learned"][k]
        al = rec.setdefault("aligned", {}).setdefault(code, [])
        if zone not in al:
            al.append(zone)
        rec["updated"] = now
        self.save()
