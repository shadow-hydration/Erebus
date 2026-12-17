"""Saved waypoints (name, zone, XYZ) persisted atomically in the erebus data dir."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from src import app_dirs
from src.settings_manager import atomic_write_text


@dataclass
class Waypoint:
    name: str
    zone: str
    x: float
    y: float
    z: float


class WaypointStore:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else app_dirs.app_data_dir() / "waypoints.json"
        self._items: dict[str, Waypoint] = {}
        self._load()

    def _load(self):
        try:
            for d in json.loads(self.path.read_text(encoding="utf-8")):
                w = Waypoint(str(d["name"]), str(d.get("zone", "")), float(d["x"]), float(d["y"]), float(d["z"]))
                self._items[w.name.lower()] = w
        except FileNotFoundError:
            pass
        except (ValueError, KeyError, TypeError, OSError):
            self._items = {}  # unreadable file: start empty, next save replaces it (a .bak is kept)

    def _save(self):
        atomic_write_text(self.path, json.dumps([asdict(w) for w in self.all()], indent=2))

    def all(self) -> list[Waypoint]:
        return sorted(self._items.values(), key=lambda w: (w.zone.lower(), w.name.lower()))

    def get(self, name: str) -> Waypoint | None:
        return self._items.get(name.strip().lower())

    def save(self, name: str, zone: str, x: float, y: float, z: float) -> Waypoint:
        name = name.strip()
        if not name:
            raise ValueError("waypoint name is empty")
        w = Waypoint(name, zone, float(x), float(y), float(z))
        self._items[name.lower()] = w
        self._save()
        return w

    def delete(self, name: str) -> bool:
        if self._items.pop(name.strip().lower(), None) is None:
            return False
        self._save()
        return True
