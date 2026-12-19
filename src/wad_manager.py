"""v1.3.0: Italian translation `.wad` (community translation up to Ahmarra): import, apply, restore the original.

The translation replaces one game archive, by default `Data\\GameData\\Locale_it-Root.wad` (the Italian text archive of
the IT client). An imported file whose name matches an existing archive in `Data\\GameData` replaces that one instead.

Safety:
  * nothing is written while Wizard101 (client or patcher) runs, nor when the process list cannot be read;
  * before the first apply the current file is backed up (`<app data>\\translations\\backup\\<name>.orig`); after a game
    update the new original replaces an older backup, the translation itself is never stored as "original";
  * an archive that did not exist before is recorded as absent, so "Restore original" deletes it again;
  * every write is a copy to a temp file next to the target + `os.replace` (no half-written archive), checked by SHA-256;
  * an imported file must exist, be non-empty and start with the KIWAD signature.
Note: a normal launch (patcher) puts the official file back; re-apply the translation afterwards, or use Fast launch.
Every failure is a `WadError` with a code the UI translates."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

DEFAULT_TARGET = "Locale_it-Root.wad"
WAD_MAGIC = b"KIWAD"
LOCAL_DIR_NAMES = ("patches", "translations")

ORIGINAL, TRANSLATION, MISSING, NO_GAME = "original", "translation", "missing", "no_game"


class WadError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass
class WadStatus:
    state: str                    # original | translation | missing | no_game
    target: str                   # archive name in Data\GameData
    target_path: str
    translation: bool             # an imported translation is stored
    translation_name: str         # file name it was imported from
    backup: bool                  # original backed up (or recorded as absent)

    def as_dict(self) -> dict:
        return dict(self.__dict__)


def sha256(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(chunk), b""):
            h.update(b)
    return h.hexdigest()


def validate_wad(path) -> Path:
    """The file exists, is not empty and is a KingsIsle archive (KIWAD); raises WadError otherwise."""
    p = Path(str(path or "")).expanduser()
    if not str(path or "").strip() or not p.is_file():
        raise WadError("invalid_file", f"file not found: {p}")
    try:
        size = p.stat().st_size
        with open(p, "rb") as f:
            head = f.read(len(WAD_MAGIC))
    except OSError as e:
        raise WadError("io", f"cannot read {p.name}: {e}") from e
    if size == 0:
        raise WadError("empty_file", f"{p.name} is empty")
    if head != WAD_MAGIC:
        raise WadError("not_wad", f"{p.name} is not a Wizard101 .wad archive (no KIWAD header)")
    return p


def local_wad_dirs(app_dir: Path | None = None) -> list[Path]:
    """`patches\\` and `translations\\` next to Erebus (exe folder, or the source tree)."""
    if app_dir is None:
        app_dir = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
    return [Path(app_dir) / n for n in LOCAL_DIR_NAMES]


def find_local_wads(dirs: Iterable[Path]) -> list[Path]:
    out: list[Path] = []
    for d in dirs:
        try:
            out.extend(sorted(p for p in Path(d).glob("*.wad") if p.is_file() and p.stat().st_size > 0))
        except OSError:
            continue
    return out


def _atomic_copy(src: Path, dest: Path):
    tmp = dest.with_name(dest.name + ".erebus-tmp")
    try:
        shutil.copyfile(src, tmp)
        os.replace(tmp, dest)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


class WadManager:
    def __init__(self, game_root, store_dir, *, running: Callable[[], list] | None = None):
        self.game_root = Path(game_root) if game_root else None
        self.store = Path(store_dir)
        if running is None:
            from src.paths import running_game_processes
            running = running_game_processes
        self._running = running
        self._state = self._load()

    # ---- paths / state ----
    @property
    def state_file(self) -> Path: return self.store / "state.json"
    @property
    def target_name(self) -> str: return str(self._state.get("target") or DEFAULT_TARGET)
    @property
    def gamedata(self) -> Path | None: return self.game_root / "Data" / "GameData" if self.game_root else None
    @property
    def target_path(self) -> Path | None: return self.gamedata / self.target_name if self.gamedata else None
    @property
    def translation_path(self) -> Path: return self.store / "translation" / self.target_name
    @property
    def backup_path(self) -> Path: return self.store / "backup" / (self.target_name + ".orig")
    @property
    def absent_marker(self) -> Path: return self.store / "backup" / (self.target_name + ".absent")

    def _load(self) -> dict:
        try:
            d = json.loads(self.state_file.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self):
        self.store.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_name("state.json.tmp")
        tmp.write_text(json.dumps(self._state, indent=2), encoding="utf-8")
        os.replace(tmp, self.state_file)

    def _hash(self, path: Path) -> str | None:
        """SHA-256 cached by (size, mtime) so a status check does not re-read a big archive."""
        try:
            st = path.stat()
        except OSError:
            return None
        cache = self._state.setdefault("hash_cache", {})
        key = str(path).lower()
        sig = [st.st_size, st.st_mtime_ns]
        hit = cache.get(key)
        if hit and hit.get("sig") == sig:
            return hit["sha"]
        sha = sha256(path)
        cache[key] = {"sig": sig, "sha": sha}
        return sha

    # ---- checks ----
    def ensure_game_closed(self):
        try:
            live = list(self._running() or [])
        except Exception as e:
            raise WadError("game_check_failed", f"cannot check whether Wizard101 is running ({e}); "
                                                f"close the game and try again") from e
        if live:
            raise WadError("game_running", "Wizard101 is running (" + ", ".join(live) + "): close the game first")

    def _need_game(self):
        if self.gamedata is None or not self.gamedata.is_dir():
            raise WadError("no_game", "Wizard101 folder not found (Data\\GameData missing): set the game path first")

    # ---- actions ----
    def target_for(self, source_name: str) -> str:
        """An archive of the game with the same name is replaced; anything else replaces Locale_it-Root.wad."""
        if self.gamedata is not None and source_name and (self.gamedata / source_name).is_file():
            return source_name
        return DEFAULT_TARGET

    def import_wad(self, path) -> WadStatus:
        """Store a translation .wad (validated) for later apply; the game folder is not touched."""
        src = validate_wad(path)
        target = self.target_for(src.name)
        if target != self.target_name and self.status().state == TRANSLATION:
            raise WadError("other_active", f"the translation of {self.target_name} is active: restore it first")
        self._state["target"] = target
        dest = self.translation_path
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            _atomic_copy(src, dest)
        except OSError as e:
            raise WadError("io", f"cannot store {src.name}: {e}") from e
        self._state["translation_name"] = src.name
        self._state["translation_sha"] = self._hash(dest)
        self._state["imported_at"] = time.time()
        self._save()
        return self.status()

    def apply(self) -> WadStatus:
        self._need_game()
        if not self.translation_path.is_file():
            raise WadError("no_translation", "no translation imported yet: import a .wad first")
        self.ensure_game_closed()
        validate_wad(self.translation_path)
        target, tr_sha = self.target_path, self._hash(self.translation_path)
        try:
            self.backup_path.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                cur = self._hash(target)
                if cur != tr_sha:                                     # the game's own file: keep it as the original
                    if not self.backup_path.is_file() or self._hash(self.backup_path) != cur:
                        _atomic_copy(target, self.backup_path)
                        self._hash(self.backup_path)
                    self.absent_marker.unlink(missing_ok=True)
            elif not self.backup_path.is_file():
                self.absent_marker.write_text("absent before the first apply\n", encoding="utf-8")
            _atomic_copy(self.translation_path, target)
        except PermissionError as e:
            raise WadError("permission", f"permission denied writing {target} ({e.strerror or e}): "
                                         f"close the game or run Erebus as administrator") from e
        except OSError as e:
            raise WadError("io", f"cannot write {target}: {e}") from e
        if self._hash(target) != tr_sha:
            raise WadError("io", f"{target.name}: copy check failed (SHA-256 differs)")
        self._state["applied_at"] = time.time()
        self._save()
        return self.status()

    def restore(self) -> WadStatus:
        self._need_game()
        if not self.backup_path.is_file() and not self.absent_marker.is_file():
            raise WadError("no_backup", "no backup of the original file: use the normal launch (patcher) to repair it")
        self.ensure_game_closed()
        target = self.target_path
        try:
            if self.backup_path.is_file():
                _atomic_copy(self.backup_path, target)
            elif target.exists():
                target.unlink()
        except PermissionError as e:
            raise WadError("permission", f"permission denied writing {target} ({e.strerror or e})") from e
        except OSError as e:
            raise WadError("io", f"cannot restore {target}: {e}") from e
        self._state["restored_at"] = time.time()
        self._save()
        return self.status()

    def status(self) -> WadStatus:
        tr = self.translation_path.is_file()
        backup = self.backup_path.is_file() or self.absent_marker.is_file()
        name = str(self._state.get("translation_name") or "")
        target = self.target_path
        if target is None or not self.gamedata.is_dir():
            state = NO_GAME
        elif not target.exists():
            state = MISSING
        else:   # anything but the translation is the game's own file (also a newer one after a game update)
            state = TRANSLATION if tr and self._hash(target) == self._hash(self.translation_path) else ORIGINAL
        try:
            self._save()                                     # hash cache
        except OSError:
            pass
        return WadStatus(state, self.target_name, str(target or ""), tr, name, backup)
