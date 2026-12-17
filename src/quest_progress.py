"""Mainline storyline progress: quests / zones left in the current zone and world.

Pure logic, no Qt / no game access. Data: `data/mainline_progress.json`
  {"worlds": [{"id": "<world id>", "zones": [{"id": "<zone id>", "quests": [{"id": int?, "key": str?, "title": {lang: str}?}]}]}]}
Quest identity is language-independent first (id, then `name_lang_key`); the title is only a last-resort fallback."""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

from src.teleports import norm_zone, world_of_zone

MATCHED, SIDE, NO_CLIENT, NO_DATA = "matched", "side_quest_or_unknown", "no_client", "no_data"


def data_path() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1])) / "data" / "mainline_progress.json"


@dataclass
class QuestRef:
    id: int | None = None
    key: str = ""
    title: dict = field(default_factory=dict)       # lang -> text


@dataclass
class ProgressData:
    worlds: dict[str, list[tuple[str, list[QuestRef]]]] = field(default_factory=dict)   # world -> [(zone id, quests)]

    @staticmethod
    def load(path: Path | None = None) -> "ProgressData":
        try:
            raw = json.loads(Path(path or data_path()).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return ProgressData()
        out: dict = {}
        for w in raw.get("worlds", []) if isinstance(raw, dict) else []:
            zones = []
            for z in w.get("zones", []):
                qs = [QuestRef(q.get("id"), str(q.get("key") or ""), dict(q.get("title") or {}))
                      for q in z.get("quests", []) if isinstance(q, dict)]
                zones.append((str(z["id"]), qs))
            out[str(w["id"])] = zones
        return ProgressData(out)

    def world_of(self, zone: str) -> str:
        n = norm_zone(zone)
        for wid, zones in self.worlds.items():
            if any(norm_zone(zid) == n for zid, _ in zones):
                return wid
        w = world_of_zone(zone)
        return next((x for x in self.worlds if x.lower() == w.lower()), "")


def _same(ref: QuestRef, q: dict, lang: str) -> bool:
    if ref.id is not None and q.get("id") is not None and ref.id == q["id"]:
        return True
    if ref.key and q.get("key") and ref.key == q["key"]:
        return True
    title = (q.get("title") or "").strip().lower()
    if title and not q.get("key") and q.get("id") is None:
        names = [ref.title.get(lang, "")] if lang in ref.title else list(ref.title.values())
        return any(title == n.strip().lower() for n in names if n)
    return False


def _locate(zones, q: dict, lang: str):
    for zi, (_zid, qs) in enumerate(zones):
        for qi, ref in enumerate(qs):
            if _same(ref, q, lang):
                return zi, qi
    return None


def compute(data: ProgressData, zone: str, tracked: dict | None, active: list[dict] | None = None,
            lang: str = "en", has_client: bool = True) -> dict:
    """tracked / active items: {"id": int?, "key": str?, "title": str?, "mainline": bool?}.
    Counts include the quest in progress (quests left = this one and every later one)."""
    base = {"status": NO_CLIENT, "world": "", "zone": zone or "", "quest": "", "zone_quests_left": None,
            "world_zones_left": None, "world_quests_left": None}
    if not has_client or not zone:
        return base
    world = data.world_of(zone)
    base["world"] = world or world_of_zone(zone)
    zones = data.worlds.get(world)
    if not zones:
        return {**base, "status": NO_DATA}
    zi = next((i for i, (zid, _) in enumerate(zones) if norm_zone(zid) == norm_zone(zone)), None)
    cands = [q for q in ([tracked] if tracked else []) + [a for a in (active or []) if a is not tracked]]
    pos = None
    for q in cands:                           # tracked first; a tracked side quest falls through to the other active quests
        hit = _locate(zones, q, lang)
        if hit is not None:
            pos, base["quest"] = hit, str(q.get("key") or q.get("title") or q.get("id") or "")
            break
    if pos is None:
        return {**base, "status": SIDE}
    qz, qi = pos
    left_here = len(zones[qz][1]) - qi
    return {**base, "status": MATCHED, "quest_zone": zones[qz][0],
            "zone_quests_left": left_here if zi is None or zi == qz else None,
            "world_zones_left": len(zones) - qz - 1,
            "world_quests_left": left_here + sum(len(qs) for _, qs in zones[qz + 1:])}
