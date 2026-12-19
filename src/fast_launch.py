"""v1.3.0 Fast Launcher: start Wizard101 straight from `Bin\\WizardGraphicalClient.exe`, skipping the patcher and its
endless file check, with editable arguments (default: Italian login server).

  * Fast launch  : <root>\\Bin\\WizardGraphicalClient.exe <args>   (cwd = Bin)
  * Normal launch: <root>\\Wizard101.exe                         (the official patcher; use it after a game update)

The install folder comes from `paths.ensure_game_path` (running client > saved path > registry > standard folders >
shortcuts); when that fails the user picks the `.exe` by hand (setting `fast_launch_exe`). Every failure comes back as a
`LaunchResult` with a code the UI translates (`not_found`, `permission`, `bad_args`, `error`); nothing raises."""
from __future__ import annotations

import os
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

GAME_EXE = "WizardGraphicalClient.exe"
PATCHER_EXE = "Wizard101.exe"
DEFAULT_ARGS = "-L login-it.eu.wizard101.com 12000 -A it"
# handy presets for other servers (Settings -> Fast Launcher)
ARG_PRESETS = {
    "it": DEFAULT_ARGS,
    "eu_en": "-L login.eu.wizard101.com 12000 -A en",
    "us": "-L login.us.wizard101.com 12000",
}

OK, NOT_FOUND, PERMISSION, BAD_ARGS, ERROR = "ok", "not_found", "permission", "bad_args", "error"


@dataclass
class LaunchResult:
    ok: bool
    code: str
    message: str = ""
    command: list[str] | None = None
    pid: int | None = None


def split_args(args: str | None) -> list[str]:
    """Windows-friendly split: quotes group, backslashes stay as they are. Empty -> the default arguments.
    Raises ValueError on an unbalanced quote."""
    s = (args if args is not None else "").strip() or DEFAULT_ARGS
    return shlex.split(s.replace("\\", "\\\\"), posix=True)


def exe_from_root(root) -> Path | None:
    return Path(root) / "Bin" / GAME_EXE if root else None


def resolve_exe(manual_exe: str | None = None, game_root=None) -> tuple[Path | None, str]:
    """(exe, problem). A manual `.exe` wins when it exists; else `<root>\\Bin\\WizardGraphicalClient.exe`."""
    if manual_exe:
        p = Path(manual_exe)
        if p.is_file():
            return p, ""
        if p.is_dir() and (p / "Bin" / GAME_EXE).is_file():   # a game folder was picked instead of the exe
            return p / "Bin" / GAME_EXE, ""
    exe = exe_from_root(game_root)
    if exe is not None and exe.is_file():
        return exe, ""
    where = manual_exe or (str(exe) if exe is not None else "")
    return None, f"{GAME_EXE} not found" + (f": {where}" if where else " (game folder not detected)")


def build_command(exe, args: str | None = None) -> list[str]:
    """[exe, *args]. Raises ValueError for unbalanced quotes."""
    return [str(exe), *split_args(args)]


def _popen_result(cmd: list[str], cwd: str, popen: Callable) -> LaunchResult:
    try:
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        proc = popen(cmd, cwd=cwd, close_fds=True, creationflags=flags,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return LaunchResult(True, OK, f"started {Path(cmd[0]).name}", cmd, getattr(proc, "pid", None))
    except FileNotFoundError as e:
        return LaunchResult(False, NOT_FOUND, f"{Path(cmd[0]).name} not found: {e.filename or cmd[0]}", cmd)
    except PermissionError as e:
        return LaunchResult(False, PERMISSION, f"permission denied starting {cmd[0]} ({e.strerror or e})", cmd)
    except OSError as e:
        if getattr(e, "winerror", None) in (5, 740):           # access denied / elevation required
            return LaunchResult(False, PERMISSION, f"permission denied starting {cmd[0]} ({e.strerror or e})", cmd)
        return LaunchResult(False, ERROR, f"{type(e).__name__}: {e}", cmd)


def fast_launch(*, manual_exe: str | None = None, game_root=None, args: str | None = None,
                popen: Callable = subprocess.Popen) -> LaunchResult:
    exe, problem = resolve_exe(manual_exe, game_root)
    if exe is None:
        return LaunchResult(False, NOT_FOUND, problem)
    try:
        cmd = build_command(exe, args)
    except ValueError as e:
        return LaunchResult(False, BAD_ARGS, f"invalid arguments: {e}")
    if not os.access(exe, os.X_OK) and os.name != "nt":
        return LaunchResult(False, PERMISSION, f"{exe} is not executable", cmd)
    return _popen_result(cmd, str(exe.parent), popen)


def patcher_path(manual_exe: str | None = None, game_root=None) -> Path | None:
    """<root>\\Wizard101.exe; the root comes from the game path or from the manual client exe (<root>\\Bin\\...)."""
    roots = []
    if game_root:
        roots.append(Path(game_root))
    if manual_exe:
        p = Path(manual_exe)
        roots.append(p if p.is_dir() else p.parent.parent)
    for r in roots:
        if (r / PATCHER_EXE).is_file():
            return r / PATCHER_EXE
    return None


def normal_launch(*, manual_exe: str | None = None, game_root=None,
                  popen: Callable = subprocess.Popen) -> LaunchResult:
    """The official launcher / patcher (checks and downloads updated game files)."""
    exe = patcher_path(manual_exe, game_root)
    if exe is None:
        return LaunchResult(False, NOT_FOUND, f"{PATCHER_EXE} not found" +
                            (f" in {game_root}" if game_root else " (game folder not detected)"))
    return _popen_result([str(exe)], str(exe.parent), popen)
