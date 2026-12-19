"""v1.3.0: one script folder for the user, `Documents\\Script` (`Documenti\\Script` in Italian Explorer).

`prepare()` runs at start-up (never raises):
  * creates the folder (the Documents path comes from the Windows known-folder API, see `app_dirs.scripts_dir`);
  * seeds the base scripts shipped with Erebus (`library/scripts`, `library/bot`) WITHOUT ever overwriting a user file:
    a file is copied when it is missing and was never seeded before; on an Erebus update a bundled script that changed
    replaces the user's copy only if that copy is still byte-identical to what Erebus seeded last time (untouched).
    A seeded file the user deleted is not brought back. State in `<app data>/script_seed.json`;
  * copies (never moves, never deletes) the scripts of the old internal folder `%APPDATA%\\erebus\\bots` once; a name
    that already exists with other content is copied as `<name> (old).txt`.
The Scripts page lists this folder live (plus Downloads and the extra folders), "Import" copies a downloaded script
here, the Bot page imports / exports here by default, and "Open Script folder" opens it in Explorer."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from loguru import logger

from src import app_dirs

SEED_SUBDIRS = ("scripts", "bot")
SCRIPT_EXT = ".txt"
STATE_NAME = "script_seed.json"


@dataclass
class PrepareReport:
    folder: Path | None
    ok: bool = True
    error: str = ""
    seeded: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)          # user-modified, left alone
    migrated: list[str] = field(default_factory=list)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_state(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(path: Path, state: dict):
    try:
        from src.settings_manager import atomic_write_text
        atomic_write_text(path, json.dumps(state, indent=2), backup=False)
    except OSError as e:
        logger.warning(f"[scripts] cannot save {path.name}: {e}")


def bundled_scripts(library: Path | None = None) -> list[Path]:
    lib = Path(library) if library is not None else app_dirs.library_dir()
    out: list[Path] = []
    for sub in SEED_SUBDIRS:
        d = lib / sub
        try:
            out.extend(sorted(p for p in d.glob(f"*{SCRIPT_EXT}") if p.is_file()))
        except OSError:
            continue
    return out


def _copy(src: Path, dest: Path):
    tmp = dest.with_name(dest.name + ".erebus-tmp")
    shutil.copy2(src, tmp)
    os.replace(tmp, dest)


def seed(folder: Path, sources: list[Path], state: dict, report: PrepareReport):
    """Copy the bundled scripts into `folder` without overwriting user changes (see module doc)."""
    seeded = state.setdefault("seeded", {})          # name -> sha of the copy Erebus wrote last
    for src in sources:
        name = src.name
        dest = folder / name
        try:
            new_sha = _sha(src)
            if not dest.exists():
                if name in seeded:                     # seeded before and deleted by the user: leave it deleted
                    continue
                _copy(src, dest)
                seeded[name] = new_sha
                report.seeded.append(name)
                continue
            cur = _sha(dest)
            if cur == new_sha:
                seeded[name] = new_sha
                continue
            if seeded.get(name) == cur:                # untouched older copy of ours: update it
                _copy(src, dest)
                seeded[name] = new_sha
                report.updated.append(name)
            else:                                      # the user's file (edited, or theirs with the same name)
                report.kept.append(name)
        except OSError as e:
            logger.warning(f"[scripts] seed {name}: {e}")


def _free_name(folder: Path, name: str, tag: str = "old") -> Path:
    p = folder / name
    stem, suf = Path(name).stem, Path(name).suffix
    n = 1
    while p.exists():
        p = folder / (f"{stem} ({tag}){suf}" if n == 1 else f"{stem} ({tag} {n}){suf}")
        n += 1
    return p


def migrate(old: Path, folder: Path, state: dict, report: PrepareReport):
    """Copy (never move) the scripts of the old internal folder once."""
    if state.get("migrated_from_bots") or old is None:
        return
    try:
        if old.resolve() == folder.resolve():
            state["migrated_from_bots"] = True
            return
        files = sorted(p for p in old.glob(f"*{SCRIPT_EXT}") if p.is_file()) if old.is_dir() else []
    except OSError:
        files = []
    for src in files:
        try:
            dest = folder / src.name
            if dest.exists():
                if _sha(dest) == _sha(src):
                    continue
                dest = _free_name(folder, src.name)
            shutil.copy2(src, dest)
            report.migrated.append(dest.name)
        except OSError as e:
            logger.warning(f"[scripts] migrate {src.name}: {e}")
    state["migrated_from_bots"] = True


def prepare(folder: Path | None = None, *, library: Path | None = None, old_dir: Path | None = None,
            state_file: Path | None = None) -> PrepareReport:
    """Create + seed + migrate. Never raises: on failure `ok` is False and Erebus falls back to the old folders."""
    try:
        folder = Path(folder) if folder is not None else app_dirs.scripts_dir()
    except Exception as e:
        return PrepareReport(None, False, f"{type(e).__name__}: {e}")
    rep = PrepareReport(folder)
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        rep.ok, rep.error = False, f"cannot create {folder}: {e}"
        logger.warning(f"[scripts] {rep.error}")
        return rep
    try:
        sf = Path(state_file) if state_file is not None else app_dirs.app_data_dir() / STATE_NAME
        state = _load_state(sf)
        seed(folder, bundled_scripts(library), state, rep)
        if old_dir is None:
            old_dir = app_dirs.app_data_dir() / "bots"         # not app_dirs.bots_dir(): that one creates it
        migrate(old_dir, folder, state, rep)
        _save_state(sf, state)
    except Exception as e:                                     # seeding must never stop Erebus from starting
        rep.error = f"{type(e).__name__}: {e}"
        logger.warning(f"[scripts] prepare: {rep.error}")
    if rep.seeded or rep.updated or rep.migrated:
        logger.info(f"[scripts] {folder}: {len(rep.seeded)} new, {len(rep.updated)} updated, "
                    f"{len(rep.migrated)} copied from the old folder, {len(rep.kept)} user files kept")
    return rep


def list_scripts(folder: Path) -> list[Path]:
    """The `.txt` scripts in `folder`, newest first (no validation; the Scripts page uses script_scanner)."""
    try:
        files = [p for p in Path(folder).glob(f"*{SCRIPT_EXT}") if p.is_file()]
    except OSError:
        return []
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


def open_in_explorer(folder: Path, *, opener=None) -> tuple[bool, str]:
    """Open `folder` in Explorer (created first). -> (ok, error)."""
    folder = Path(folder)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if opener is not None:
            opener(str(folder))
        elif sys.platform == "win32":
            os.startfile(str(folder))                          # noqa: S606 - a folder, shown in Explorer
        else:
            subprocess.Popen(["xdg-open", str(folder)])
        return True, ""
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"
