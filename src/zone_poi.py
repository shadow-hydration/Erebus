"""Points of interest of the current zone (zone doors, teleporters / sigils, NPCs / shops) and the real zone catalog.

Pure logic, no Qt / no game access. Two sources feed the Teleports page:
  * live  : entities read from the hooked client (`classify` on their template names);
  * map   : static data shipped with the navigator (`traversalData/gates_list.txt`, `uniqueObjectLocations.txt`,
            `interactiveTeleporters.txt`, `displayZones.txt`) -> exits / spiral doors even if the entity scan fails.
"""
from __future__ import annotations

import math
import re
import sys
from dataclasses import dataclass
from pathlib import Path

CATEGORIES = ("door", "teleporter", "npc")
_KEYWORDS_NPC = ("vendor", "shop", "merchant", "trainer", "instructor", "banker", "stylist", "tailor", "npc",
                 "professor", "librarian", "crafter", "bazaar", "auction", "pet_")
_TOKENS_NAV = ("TELEPORT", "TELEPORTER", "SIGIL", "SPIRAL", "NANAVATOR", "STREAMPORTAL")
_MERGE_RADIUS = 250.0          # a live POI hides a map POI of the same category this close to it
_MAX_ENTITIES = 600


@dataclass
class Poi:
    id: str
    name: str
    category: str              # door | teleporter | npc
    x: float
    y: float
    z: float
    source: str = "live"       # live | map
    dest: str = ""             # destination zone id for doors / teleporters when known
    dist: float | None = None

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "category": self.category, "x": self.x, "y": self.y, "z": self.z,
                "source": self.source, "dest": self.dest, "dist": self.dist}

    @staticmethod
    def from_dict(d: dict) -> "Poi":
        return Poi(str(d["id"]), str(d["name"]), str(d["category"]), float(d["x"]), float(d["y"]), float(d["z"]),
                   str(d.get("source", "live")), str(d.get("dest", "")), d.get("dist"))


# ---------------------------------------------------------------- names / classification
def clean_name(object_name: str, display_name: str = "") -> str:
    """Readable label: display name if any, else the template name without prefixes / separators."""
    d = (display_name or "").strip()
    if d and not d.startswith("<"):
        return d
    s = (object_name or "").strip()
    s = re.sub(r"^(NPC|Door|ZoneDoor|Zone Door)[\s_\-:]+", "", s, flags=re.I)
    s = re.sub(r"[_\-]+", " ", s)
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", s)
    return re.sub(r"\s+", " ", s).strip().title() or (object_name or "")


def classify(object_name: str, display_name: str = "") -> str | None:
    """'door' | 'teleporter' | 'npc' | None (ignored entity: mobs, wisps, props...)."""
    n = (object_name or "").strip()
    if not n:
        return None
    low = n.lower()
    if low.startswith(("wisp", "chest", "mob", "critter")) or "wisp" in low:
        return None
    tokens = {t for t in re.split(r"[^A-Za-z0-9]+", n.upper()) if t}
    if tokens & set(_TOKENS_NAV) or "sigil" in low or "spiral" in low:
        return "teleporter"
    if any(k in low for k in ("door", "gate", "portal")) or "zone" in tokens:
        return "door"
    if any(k in low for k in _KEYWORDS_NPC):
        return "npc"
    return None


def distance(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return math.dist(a, b)


def zone_display(zone: str) -> str:
    return (zone or "").replace("\\", "/").rstrip("/").split("/")[-1].replace("_", " ")


# ---------------------------------------------------------------- static navigator data
def traversal_dir() -> Path | None:
    here = Path(__file__).resolve().parents[1]
    cands = [Path(getattr(sys, "_MEIPASS", here)) / "wizwalker" / "extensions" / "wizsprinter" / "traversalData",
             here / "libs" / "wizsprinter" / "wizwalker" / "extensions" / "wizsprinter" / "traversalData"]
    return next((c for c in cands if (c / "gates_list.txt").is_file()), None)


def _lines(path: Path):
    try:
        yield from path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return


def _world_of(line: str) -> str | None:
    return line.split("-", 1)[1].strip() if line.startswith("WORLD -") else None


class MapData:
    """Static zone graph: exits (zone doors), spiral doors, interactive teleporters and real zone names."""

    def __init__(self, base: Path | None = None):
        self.base = Path(base) if base else traversal_dir()
        self.doors: dict[str, list[Poi]] = {}
        self.teleporters: dict[str, list[Poi]] = {}
        self.zone_names: dict[str, dict[str, str]] = {}      # world -> {zone id: display}
        if self.base is not None:
            self._load()

    @staticmethod
    def _key(zone: str) -> str:
        return (zone or "").replace("\\", "/").strip("/").lower()

    def _add(self, store: dict, zone: str, poi: Poi):
        store.setdefault(self._key(zone), []).append(poi)

    def _note_zone(self, zone: str, display: str = ""):
        zone = (zone or "").strip()
        if "/" not in zone:
            return
        world = zone.split("/", 1)[0]
        names = self.zone_names.setdefault(world, {})
        if zone not in names or (display and names[zone] == zone_display(zone)):
            names[zone] = display or zone_display(zone)

    def _load(self):
        for line in _lines(self.base / "displayZones.txt"):
            p = line.strip().split(";")
            if len(p) >= 3:
                self._note_zone(p[1], p[2].strip().title())
        for line in _lines(self.base / "gates_list.txt"):
            p = line.strip().split(";")
            if len(p) < 6 or p[0] in ("END",) or line.startswith("WORLD"):
                continue
            try:
                x, y, z = float(p[1]), float(p[2]), float(p[3])
            except ValueError:
                continue
            here, dest = p[4].strip(), p[5].strip()
            self._note_zone(here); self._note_zone(dest)
            self._add(self.doors, here, Poi(f"map:door:{here}>{dest}:{x:.0f},{y:.0f}", f"→ {zone_display(dest)}", "door",
                                            x, y, z, "map", dest))
        for line in _lines(self.base / "uniqueObjectLocations.txt"):
            p = line.strip().split(";")
            if len(p) >= 5 and p[0] == "ZONEDOOR":
                try:
                    x, y, z = float(p[1]), float(p[2]), float(p[3])
                except ValueError:
                    continue
                self._note_zone(p[4])
                self._add(self.teleporters, p[4], Poi(f"map:spiral:{p[4]}", "Spiral Door", "teleporter", x, y, z, "map"))
        for line in _lines(self.base / "interactiveTeleporters.txt"):
            p = line.strip().split(";")
            if len(p) >= 5 and p[0].startswith("interactiveTeleporter"):
                try:
                    x, y, z = float(p[1]), float(p[2]), float(p[3])
                except ValueError:
                    continue
                self._note_zone(p[4])
                self._add(self.teleporters, p[4], Poi(f"map:itp:{p[4]}:{p[0]}", "Teleporter", "teleporter", x, y, z, "map"))

    def pois(self, zone: str) -> list[Poi]:
        k = self._key(zone)
        return [*self.doors.get(k, []), *self.teleporters.get(k, [])]

    def catalog(self) -> dict[str, list[tuple[str, str]]]:
        """world id -> [(zone id, display name)] for every zone the navigator knows."""
        return {w: sorted(z.items(), key=lambda kv: kv[1].lower()) for w, z in self.zone_names.items()}


# ---------------------------------------------------------------- merge live + map
def build_pois(zone: str, pos: tuple[float, float, float] | None, live: list[Poi], static: list[Poi]) -> list[Poi]:
    """Live POIs first; a map POI is added only if no live POI of the same category is within `_MERGE_RADIUS`.
    Result sorted door -> teleporter -> npc, nearest first (distance filled when `pos` is known)."""
    out = list(live)
    for s in static:
        if not any(l.category == s.category and distance((l.x, l.y, l.z), (s.x, s.y, s.z)) <= _MERGE_RADIUS
                   for l in live):
            out.append(s)
    if pos is not None:
        for p in out:
            p.dist = distance(pos, (p.x, p.y, p.z))
    order = {c: i for i, c in enumerate(CATEGORIES)}
    return sorted(out, key=lambda p: (order.get(p.category, 9), p.dist if p.dist is not None else 0.0, p.name.lower()))


def filter_pois(pois: list[Poi], query: str = "", category: str = "") -> list[Poi]:
    q = (query or "").strip().lower()
    return [p for p in pois if (not category or p.category == category)
            and (not q or q in p.name.lower() or q in p.category or q in zone_display(p.dest).lower())]


async def read_live_pois(client, *, limit: int = _MAX_ENTITIES) -> list[Poi]:
    """Scan the client's entity list; unreadable entities are skipped. Needs a hooked client (async memory reads)."""
    out: list[Poi] = []
    ents = await client.get_base_entity_list() or []
    for e in list(ents)[:limit]:
        try:
            name = await e.object_name()
            cat = classify(name or "")
            if cat is None:
                continue
            disp = ""
            try:
                disp = await e.display_name() or ""
            except Exception:
                pass
            loc = await e.location()
            gid = await e.global_id_full()
            out.append(Poi(f"live:{gid}", clean_name(name, disp), cat, float(loc.x), float(loc.y), float(loc.z), "live"))
        except Exception:
            continue
    return out
