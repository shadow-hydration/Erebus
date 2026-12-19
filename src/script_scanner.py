"""BotScriptScanner: finds and validates bot ``.txt`` files in Downloads + the local library.

Validation is done with the real ShadowLang pipeline (tokenizer -> parser -> semantic
analysis -> compiler), the legacy command set, and the combat-config grammar, so random
``.txt`` files are never reported as bots.
"""
from __future__ import annotations

import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from src import app_dirs

MAX_BYTES = 2 * 1024 * 1024
EXPERTMODE_MARKER = "###shadow_expertmode"
KIND_BOT = "Bot Script (ShadowLang)"
KIND_LEGACY = "Bot Script (legacy)"
KIND_COMBAT = "Combat Config"
KIND_UNKNOWN = "Unrecognized"

_LEGACY_WORDS = {
    "kill", "killbot", "stop", "stopbot", "end", "exit", "sleep", "wait", "delay", "log", "debug", "print",
    "teleport", "tp", "setpos", "walkto", "goto", "sendkey", "press", "presskey", "waitfordialog",
    "waitfordialogue", "waitforbattle", "waitforcombat", "waitforzonechange", "wait_for_zone_change",
    "waitforfree", "usepotion", "buypotions", "refillpotions", "buypots", "refillpots", "logoutandin",
    "relog", "click", "clickwindow", "waitforwindow", "waitforpath", "friendtp", "friendteleport",
    "entitytp", "entityteleport", "tozone", "to_zone", "mass", "webpage", "pull", "embed", "x1", "x2",
    "x3", "x4", "glideto", "rotatingglideto", "orbit", "lookat", "setorient",
    # v1.3.0 legacy loop blocks: `loop [N]` / `loop:` ... `endloop`, `break`
    "loop", "loop:", "endloop", "loopend", "end_loop", "break", "exitloop",
}
_CLIENT_RX = re.compile(r"^(?:p\d+(?::p\d+)*|except)$", re.I)


@dataclass
class ScriptInfo:
    path: Path
    name: str
    kind: str
    origin: str                 # 'DOWNLOADS' | 'LIBRARY' | 'EXTRA'
    valid: bool
    mtime: float
    size: int
    error: str | None = None
    error_line: int | None = None
    preview: list[str] = field(default_factory=list)

    @property
    def status(self) -> str:
        if self.valid:
            return "OK"
        return f"line {self.error_line}" if self.error_line else "error"


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _preview(text: str, n: int = 6) -> list[str]:
    out = []
    for line in text.splitlines():
        s = line.strip()
        if s and not s.startswith("#"):
            out.append(s[:100])
            if len(out) >= n:
                break
    return out


def _error_line(exc: BaseException) -> int | None:
    m = re.search(r"Line:\s*(\d+)", str(exc))
    return int(m.group(1)) if m else None


def legacy_ok(text: str) -> bool:
    """Every non-comment line looks like a legacy command; a `loop` line must be `loop`, `loop N` or `loop:` (a
    `loop {` line is ShadowLang)."""
    cmds = 0
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        words = s.split()
        head = words[0].lower()
        if head not in _LEGACY_WORDS and not _CLIENT_RX.match(head):
            return False
        if head in ("loop", "loop:") and not re.match(r"^loop(?:\s+\d+)?\s*:?\s*$", s, re.I):
            return False
        cmds += 1
    return cmds > 0


_legacy_ok = legacy_ok      # pre-1.3.0 name


def _combat_ok(text: str) -> tuple[bool, str | None]:
    s = text.strip()
    if not s or not ("|" in s or "@" in s or "any<" in s or re.search(r"###\s*p\s*\d+", s)):
        return False, "no combat-config syntax"
    try:
        from lark import Lark
        from src.erebus_core.sprinter.combat_backends.config_backend import get_sprinty_grammar
        from src.config_combat import delegate_combat_configs
        parser = Lark(get_sprinty_grammar())
        for cfg in delegate_combat_configs(s).values():
            parser.parse(cfg)
        return True, None
    except Exception as e:
        return False, f"{type(e).__name__}: {str(e).splitlines()[0] if str(e) else ''}"


def classify_text(text: str) -> tuple[str, bool, str | None, int | None]:
    """-> (kind, valid, error, error_line)"""
    from src.bot_runner import DIAG_ERRORS, LegacySyntaxError, compile_legacy, compile_script
    stripped = text.lstrip()
    if stripped.startswith(EXPERTMODE_MARKER):
        try:
            compile_script(text)
            return KIND_BOT, True, None, None
        except DIAG_ERRORS as e:
            return KIND_BOT, False, f"{type(e).__name__}: {str(e).splitlines()[0]}", _error_line(e)
    # v1.3.0: same decision as BotRunner (bot_runner.detect_mode), so a script listed as ShadowLang always RUNS as
    # ShadowLang (before, ShadowLang without the marker line ran in the legacy parser: `loop {` -> IndexError)
    if legacy_ok(text):
        try:
            compile_legacy(text.splitlines())
            return KIND_LEGACY, True, None, None
        except LegacySyntaxError as e:
            return KIND_LEGACY, False, f"{type(e).__name__}: {str(e).splitlines()[0]}", e.line
    try:  # ShadowLang without the marker line
        if stripped:
            compile_script(text)
            return KIND_BOT, True, None, None
    except DIAG_ERRORS:
        pass
    except Exception:
        pass
    ok, err = _combat_ok(text)
    if ok:
        return KIND_COMBAT, True, None, None
    return KIND_UNKNOWN, False, err or "not a recognized bot or combat file", None


class BotScriptScanner:
    def __init__(self, downloads: Path | None = None, library: Path | None = None,
                 extra_dirs: list[Path] | None = None):
        self.downloads = Path(downloads) if downloads is not None else app_dirs.downloads_dir()
        self.library = Path(library) if library is not None else app_dirs.bots_dir()
        self.extra_dirs = [Path(p) for p in (extra_dirs or [])]
        self._cache: dict[tuple[str, float, int], ScriptInfo] = {}

    def _sources(self):
        yield "DOWNLOADS", self.downloads
        yield "LIBRARY", self.library
        for d in self.extra_dirs:
            yield "EXTRA", d

    def inspect(self, path: Path, origin: str) -> ScriptInfo | None:
        try:
            st = path.stat()
        except OSError:
            return None
        key = (str(path), st.st_mtime, st.st_size)
        cached = self._cache.get(key)
        if cached is not None:
            if cached.origin != origin:
                cached = ScriptInfo(**{**cached.__dict__, "origin": origin})
            return cached
        if st.st_size == 0 or st.st_size > MAX_BYTES:
            return None
        try:
            text = read_text(path)
            kind, valid, err, line = classify_text(text)
        except Exception as e:  # a bad file must never break the scan
            kind, valid, err, line, text = KIND_UNKNOWN, False, f"{type(e).__name__}: {e}", None, ""
        info = ScriptInfo(path, path.name, kind, origin, valid, st.st_mtime, st.st_size, err, line, _preview(text))
        self._cache[key] = info
        return info

    def scan(self, include_unrecognized: bool = False) -> list[ScriptInfo]:
        found: dict[str, ScriptInfo] = {}
        for origin, folder in self._sources():
            try:
                files = [p for p in folder.glob("*.txt") if p.is_file()]
            except OSError:
                continue
            for p in files:
                info = self.inspect(p, origin)
                if info is None:
                    continue
                if not info.valid and not include_unrecognized:
                    continue  # junk and syntax-broken files are hidden unless asked for
                found[str(p).lower()] = info
        return sorted(found.values(), key=lambda i: i.mtime, reverse=True)

    def import_to_library(self, path: Path) -> Path:
        """Copy into the library (original untouched); never overwrites an existing file."""
        src = Path(path)
        self.library.mkdir(parents=True, exist_ok=True)
        dest = self.library / src.name
        n = 1
        while dest.exists():
            dest = self.library / f"{src.stem} ({n}){src.suffix}"
            n += 1
        shutil.copy2(src, dest)
        return dest
