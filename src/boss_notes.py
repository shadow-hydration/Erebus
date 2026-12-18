"""Boss notes / cheats for the Stats page.

Two layers, merged by boss name (case-insensitive, extra spaces ignored):
  * shipped `data/boss_cheats.json`  (structure only: no invented cheats),
  * the user's `%APPDATA%/Erebus/boss_cheats.json` (notes written from the UI; wins over the shipped entry).
Saving is atomic (temp file + replace) and keeps a `.bak` of the previous user file."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

SCHEMA = 1
MAX_NOTE = 4000


def bundled_path() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1])) / "data" / "boss_cheats.json"


def user_path() -> Path:
    from src import app_dirs
    return app_dirs.app_data_dir() / "boss_cheats.json"


def norm(name: str) -> str:
    """Lookup key: lower case, single spaces, trailing rank / count tags like '(Rank 12)' or '#2' removed."""
    s = re.sub(r"\s*(\(.*?\)|#\d+)\s*$", "", str(name or ""))
    return re.sub(r"\s+", " ", s).strip().lower()


@dataclass
class BossEntry:
    name: str
    cheats: list[str] = field(default_factory=list)      # one line per cheat / mechanic
    notes: str = ""                                       # free text (strategy, deck, team setup)
    updated: float = 0.0
    source: str = "user"                                  # user | bundled

    def to_json(self) -> dict:
        return {"name": self.name, "cheats": list(self.cheats), "notes": self.notes, "updated": self.updated}

    @staticmethod
    def from_json(name: str, d: dict, source: str) -> "BossEntry | None":
        if not isinstance(d, dict):
            return None
        cheats = [str(c).strip() for c in d.get("cheats") or [] if str(c).strip()] \
            if isinstance(d.get("cheats"), list) else []
        try:
            updated = float(d.get("updated") or 0)
        except (TypeError, ValueError):
            updated = 0.0
        return BossEntry(str(d.get("name") or name), cheats, str(d.get("notes") or "")[:MAX_NOTE], updated, source)


def _read(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    bosses = data.get("bosses") if isinstance(data, dict) else None
    return bosses if isinstance(bosses, dict) else {}


class BossNotes:
    def __init__(self, bundled: Path | None = None, user: Path | None = None):
        self.bundled = bundled if bundled is not None else bundled_path()
        self.user = user if user is not None else user_path()
        self._bundled: dict[str, BossEntry] = {}
        self._user: dict[str, BossEntry] = {}
        self.reload()

    def reload(self):
        self._bundled = self._load(self.bundled, "bundled")
        self._user = self._load(self.user, "user")

    @staticmethod
    def _load(path: Path, source: str) -> dict[str, BossEntry]:
        out = {}
        for name, d in _read(path).items():
            e = BossEntry.from_json(name, d, source)
            if e is not None and norm(e.name):
                out[norm(e.name)] = e
        return out

    def get(self, name: str) -> BossEntry | None:
        k = norm(name)
        return self._user.get(k) or self._bundled.get(k)

    def names(self) -> list[str]:
        merged = {**self._bundled, **self._user}
        return sorted((e.name for e in merged.values()), key=str.lower)

    def set(self, name: str, cheats: list[str], notes: str) -> BossEntry:
        k = norm(name)
        if not k:
            raise ValueError("empty boss name")
        e = BossEntry(re.sub(r"\s+", " ", name).strip(), [c.strip() for c in cheats if c.strip()],
                      notes.strip()[:MAX_NOTE], time.time(), "user")
        self._user[k] = e
        self.save()
        return e

    def delete(self, name: str) -> bool:
        if self._user.pop(norm(name), None) is None:
            return False
        self.save()
        return True

    def save(self):
        self.user.parent.mkdir(parents=True, exist_ok=True)
        payload = {"schema": SCHEMA, "bosses": {e.name: e.to_json() for e in
                                                sorted(self._user.values(), key=lambda x: x.name.lower())}}
        tmp = self.user.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        if self.user.exists():
            try:
                shutil.copyfile(self.user, self.user.with_suffix(".json.bak"))   # the user file never disappears
            except OSError:
                pass
        os.replace(tmp, self.user)
