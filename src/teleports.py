"""Fast teleports: World -> Zone -> Waypoint.

Defaults ship read-only in `data/waypoints.json`; the user's own points live in `<data dir>/user_waypoints.json`
(never overwritten by updates). Pure logic, no Qt / no game access."""
from __future__ import annotations

import json
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

from src import app_dirs
from src.settings_manager import atomic_write_text

USER_FILE = "user_waypoints.json"


def defaults_path() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1])) / "data" / "waypoints.json"


@dataclass
class Point:
    id: str
    name: str
    world: str            # world id, e.g. "WizardCity"
    zone: str             # zone id, e.g. "WizardCity/WC_Hub"
    x: float
    y: float
    z: float
    yaw: float | None = None
    user: bool = False

    def to_dict(self) -> dict:
        d = {"id": self.id, "name": self.name, "world": self.world, "zone": self.zone,
             "x": self.x, "y": self.y, "z": self.z}
        if self.yaw is not None:
            d["yaw"] = self.yaw
        return d


def norm_zone(z: str) -> str:
    return (z or "").replace("\\", "/").strip("/").lower()


def check_zone(current: str, expected: str) -> str:
    """'ok' | 'mismatch' | 'unknown' (no zone read / no expected zone -> do not block)."""
    if not norm_zone(expected) or not norm_zone(current):
        return "unknown"
    return "ok" if norm_zone(current) == norm_zone(expected) else "mismatch"


def world_of_zone(zone: str) -> str:
    z = (zone or "").replace("\\", "/").strip("/")
    return z.split("/", 1)[0] if z else ""


class TeleportBook:
    def __init__(self, defaults: Path | None = None, user: Path | None = None, catalog: dict | None = None):
        if catalog is None and defaults is None:           # production: real zones known by the navigator
            try:
                from src.zone_poi import MapData
                catalog = MapData().catalog()
            except Exception as e:                         # the page must open even without map data
                from loguru import logger
                logger.warning(f"teleports: zone catalog unavailable: {type(e).__name__}: {e}")
                catalog = {}
        self._catalog = catalog or {}
        self.defaults = Path(defaults) if defaults else defaults_path()
        self.user_path = Path(user) if user else app_dirs.app_data_dir() / USER_FILE
        self._worlds: list[dict] = []          # [{id, name, zones: [{id, name}]}]
        self._default_pts: list[Point] = []
        self._user_pts: list[Point] = []
        self._live: dict[str, list[str]] = {}   # worlds / zones seen live on the client but absent from the catalog
        self.reload()

    # ---- load / save ----
    def reload(self):
        self._worlds, self._default_pts, self._user_pts = [], [], []
        try:
            data = json.loads(self.defaults.read_text(encoding="utf-8"))
            for w in data.get("worlds", []):
                zones = []
                for z in w.get("zones", []):
                    zones.append({"id": str(z["id"]), "name": str(z.get("name") or z["id"])})
                    for p in z.get("waypoints", []):
                        self._default_pts.append(Point(str(p.get("id") or f"{z['id']}:{p['name']}"), str(p["name"]),
                                                       str(w["id"]), str(z["id"]), float(p["x"]), float(p["y"]),
                                                       float(p["z"]), _opt(p.get("yaw"))))
                self._worlds.append({"id": str(w["id"]), "name": str(w.get("name") or w["id"]), "zones": zones})
        except (OSError, ValueError, KeyError, TypeError):
            self._worlds, self._default_pts = [], []
        self._merge_catalog()
        self._merge_live()
        try:
            for p in json.loads(self.user_path.read_text(encoding="utf-8")):
                self._user_pts.append(Point(str(p["id"]), str(p["name"]), str(p.get("world") or world_of_zone(p.get("zone", ""))),
                                            str(p.get("zone", "")), float(p["x"]), float(p["y"]), float(p["z"]),
                                            _opt(p.get("yaw")), True))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError):
            self._user_pts = []                # unreadable: start empty, next save replaces it

    def _merge_catalog(self):
        """Add every zone of the navigator catalog (world id -> [(zone id, name)]) missing from the defaults."""
        by_id = {w["id"]: w for w in self._worlds}
        for wid, zones in self._catalog.items():
            w = by_id.get(wid)
            if w is None:
                w = {"id": wid, "name": wid, "zones": []}
                self._worlds.append(w); by_id[wid] = w
            known = {norm_zone(z["id"]) for z in w["zones"]}
            for zid, name in zones:
                if norm_zone(zid) not in known:
                    known.add(norm_zone(zid)); w["zones"].append({"id": zid, "name": name})

    def _merge_live(self):
        by_id = {w["id"]: w for w in self._worlds}
        for wid, zones in self._live.items():
            w = by_id.get(wid)
            if w is None:
                w = {"id": wid, "name": wid, "zones": []}
                self._worlds.append(w); by_id[wid] = w
            known = {norm_zone(z["id"]) for z in w["zones"]}
            for zid in zones:
                if norm_zone(zid) not in known:
                    known.add(norm_zone(zid)); w["zones"].append({"id": zid, "name": zid.split("/")[-1] or zid})

    def note_zone(self, zone: str) -> bool:
        """Register a zone read live from the client (new worlds / zones after the shipped catalog). True if it was new."""
        z = (zone or "").replace("\\", "/").strip("/")
        w = world_of_zone(z)
        if not w or "/" not in z:
            return False
        if any(norm_zone(x["id"]) == norm_zone(z) for ww in self._worlds if ww["id"] == w for x in ww["zones"]):
            return False
        self._live.setdefault(w, []).append(z)
        self._merge_live_one(w)
        return True

    def _merge_live_one(self, wid: str):
        keep = self._live
        self._live = {wid: keep[wid]}
        try:
            self._merge_live()
        finally:
            self._live = keep

    def _save(self):
        atomic_write_text(self.user_path, json.dumps([p.to_dict() for p in self._user_pts], indent=2))

    def add_world(self, wid: str) -> bool:
        """Register a world read live from the client (OrderedWorlds) that the catalogue does not list. True if new."""
        wid = str(wid or "").strip()
        if not wid or any(w["id"].lower() == wid.lower() for w in self._worlds):
            return False
        self._worlds.append({"id": wid, "name": wid, "zones": []})
        return True

    # ---- hierarchy ----
    def worlds(self) -> list[tuple[str, str]]:
        """[(world id, display name)] defaults first, then worlds that only exist through user points."""
        out = [(w["id"], w["name"]) for w in self._worlds]
        known = {i for i, _ in out}
        for p in self._user_pts:
            if p.world and p.world not in known:
                known.add(p.world)
                out.append((p.world, p.world))
        return out

    def zones(self, world: str | None) -> list[tuple[str, str]]:
        """[(zone id, display name)] of a world (None / '' = every world)."""
        out, seen = [], set()
        for w in self._worlds:
            if world and w["id"] != world:
                continue
            for z in w["zones"]:
                if z["id"] not in seen:
                    seen.add(z["id"]); out.append((z["id"], z["name"]))
        for p in self._user_pts:
            if (not world or p.world == world) and p.zone and p.zone not in seen:
                seen.add(p.zone); out.append((p.zone, p.zone.split("/")[-1] or p.zone))
        return out

    def locate(self, zone: str) -> tuple[str, str]:
        """Current client zone -> (world id, zone id) for the dropdowns ('' if it cannot be placed)."""
        n = norm_zone(zone)
        if not n:
            return "", ""
        for w in self._worlds:
            for z in w["zones"]:
                if norm_zone(z["id"]) == n:
                    return w["id"], z["id"]
        return world_of_zone(zone), (zone or "").replace("\\", "/").strip("/")

    def points(self, world: str = "", zone: str = "", query: str = "") -> list[Point]:
        """Filter by world / zone and a free-text query (matches world, zone or point name, case-insensitive)."""
        q = (query or "").strip().lower()
        names = {i: n for i, n in self.worlds()}
        znames = dict(self.zones(None))
        out = []
        for p in [*self._default_pts, *self._user_pts]:
            if world and p.world != world:
                continue
            if zone and norm_zone(p.zone) != norm_zone(zone):
                continue
            if q and not any(q in s.lower() for s in (p.name, p.world, names.get(p.world, ""), p.zone,
                                                      znames.get(p.zone, ""))):
                continue
            out.append(p)
        return sorted(out, key=lambda p: (p.world.lower(), p.zone.lower(), p.name.lower()))

    def get(self, pid: str) -> Point | None:
        return next((p for p in [*self._default_pts, *self._user_pts] if p.id == pid), None)

    # ---- user CRUD (defaults are read-only) ----
    def add(self, world: str, zone: str, name: str, x: float, y: float, z: float, yaw: float | None = None) -> Point:
        name = (name or "").strip()
        if not name:
            raise ValueError("waypoint name is empty")
        p = Point(uuid.uuid4().hex[:12], name, (world or world_of_zone(zone)).strip(), (zone or "").strip(),
                  float(x), float(y), float(z), _opt(yaw), True)
        self._user_pts.append(p)
        self._save()
        return p

    def update(self, pid: str, **fields) -> Point:
        p = next((q for q in self._user_pts if q.id == pid), None)
        if p is None:
            raise KeyError(pid)
        for k in ("name", "world", "zone"):
            if k in fields and fields[k] is not None:
                v = str(fields[k]).strip()
                if k == "name" and not v:
                    raise ValueError("waypoint name is empty")
                setattr(p, k, v)
        for k in ("x", "y", "z"):
            if k in fields and fields[k] is not None:
                setattr(p, k, float(fields[k]))
        if "yaw" in fields:
            p.yaw = _opt(fields["yaw"])
        self._save()
        return p

    def delete(self, pid: str) -> bool:
        n = len(self._user_pts)
        self._user_pts = [p for p in self._user_pts if p.id != pid]
        if len(self._user_pts) == n:
            return False
        self._save()
        return True


def _opt(v):
    try:
        return None if v is None or v == "" else float(v)
    except (TypeError, ValueError):
        return None
