"""Persistent per-window registry: stable index, window title and hook state.

Single source of truth for everything keyed by a game window (hwnd/pid):
  * a stable index (1, 2, ...) assigned once per live window, never recomputed from
    Z-order / focus / current title;
  * the REAL window title (``<prefix>-<n>``) written idempotently, with the original
    title saved first and restored on exit;
  * auto-hook retry state (bounded exponential backoff, "failed" until the user retries).

No GUI / asyncio dependencies; Win32 only through ctypes.
"""
from __future__ import annotations

import atexit
import ctypes
import re
import signal
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass, field

from loguru import logger

TITLE_PREFIX = "Erebus"      # default real-window title prefix (setting: client_title_prefix)
DEFAULT_ORIGINAL_TITLE = "Wizard101"   # fallback when the saved title was already ours
TITLE_MODES = ("prefix", "original", "character")
TITLE_SEP = " — "                  # "Erebus-1 — <Wizard>"
HOOK_MAX_ATTEMPTS = 5
HOOK_BACKOFF_BASE = 0.6
HOOK_BACKOFF_MAX = 30.0

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.IsWindow.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.SetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]

_LEGACY_RE = re.compile(r"^[pP]\d+$")


def _get_title(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, buf, 256)
    return buf.value


def _set_title(hwnd: int, title: str):
    user32.SetWindowTextW(hwnd, title)


def _pid_of(hwnd: int) -> int:
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


@dataclass
class ClientEntry:
    hwnd: int
    pid: int
    index: int
    original_title: str
    assigned_title: str
    hook_state: str = "pending"        # pending | ok | failed
    attempts: int = 0
    next_retry: float = 0.0
    last_error: str = ""
    first_seen: float = field(default_factory=time.monotonic)
    character: str = ""                # active wizard name ("" = unknown / not in game)


class ClientRegistry:
    def __init__(self, prefix: str = TITLE_PREFIX):
        self._prefix = prefix
        self._mode = "prefix"
        self._show_prefix = True       # character mode: "<prefix>-N — Name" vs just "Name"
        self._entries: dict[int, ClientEntry] = {}
        self._lock = threading.RLock()
        self._exit_installed = False

    # -- config -----------------------------------------------------------
    @property
    def prefix(self) -> str:
        return self._prefix

    def set_prefix(self, prefix: str):
        prefix = (prefix or "").strip() or TITLE_PREFIX
        with self._lock:
            if prefix == self._prefix:
                return
            self._prefix = prefix
            for e in self._entries.values():
                self._refresh(e)

    def _title_for(self, index: int) -> str:
        return f"{self._prefix}-{index}"

    # -- title mode (live) ---------------------------------------------------
    @property
    def mode(self) -> str:
        return self._mode

    def _compose(self, e: ClientEntry) -> str:
        base = self._title_for(e.index)
        if self._mode == "original":
            return e.original_title
        if self._mode == "character" and e.character:
            return f"{base}{TITLE_SEP}{e.character}" if self._show_prefix else e.character
        return base

    def _refresh(self, e: ClientEntry):
        e.assigned_title = self._compose(e)
        self.apply_title(e.hwnd)

    def set_title_mode(self, mode: str, show_prefix: bool | None = None):
        """Switch title mode live; rewrites only titles that actually change."""
        mode = mode if mode in TITLE_MODES else "prefix"
        with self._lock:
            if show_prefix is not None:
                self._show_prefix = bool(show_prefix)
            self._mode = mode
            for e in self._entries.values():
                self._refresh(e)

    def set_character(self, hwnd: int, name: str | None) -> bool:
        """Record the active wizard name. Only touches the window when it changed
        AND the mode shows it. Returns True if the stored name changed."""
        name = (name or "").strip()
        with self._lock:
            e = self._entries.get(hwnd)
            if e is None or e.character == name:
                return False
            e.character = name
            if self._mode == "character":
                self._refresh(e)
            return True

    def _is_ours(self, title: str) -> bool:
        return (
            bool(_LEGACY_RE.match(title))
            or title == self._prefix
            or title.startswith(self._prefix + "-")
            or title.startswith(TITLE_PREFIX + "-")
        )

    # -- lifecycle --------------------------------------------------------
    def prune(self):
        """Drop entries whose window closed or whose hwnd now belongs to another pid."""
        with self._lock:
            for hwnd in list(self._entries):
                e = self._entries[hwnd]
                if not user32.IsWindow(hwnd) or _pid_of(hwnd) != e.pid:
                    self._entries.pop(hwnd, None)

    def assign(self, hwnd: int) -> ClientEntry:
        """Idempotent: first call fixes the index; later calls only re-assert the title."""
        with self._lock:
            self.prune()
            pid = _pid_of(hwnd)
            e = self._entries.get(hwnd)
            if e is None:
                used = {x.index for x in self._entries.values()}
                idx = 1
                while idx in used:
                    idx += 1
                current = _get_title(hwnd)
                # Only a real game title is worth restoring; anything else is one of our
                # own titles (or a wizard name) left by an earlier launcher session.
                is_game = "wizard101" in current.lower() and not self._is_ours(current)
                original = current if is_game else DEFAULT_ORIGINAL_TITLE
                e = ClientEntry(hwnd, pid, idx, original, self._title_for(idx))
                e.assigned_title = self._compose(e)
                self._entries[hwnd] = e
                logger.info(f"[registry] {hwnd:#x} pid={pid} -> {e.assigned_title} (original '{original}')")
            self.apply_title(hwnd)
            return e

    def assign_many(self, hwnds) -> list[ClientEntry]:
        """Deterministic: new windows are indexed by (pid, hwnd), never by focus/Z-order."""
        with self._lock:
            new = sorted((h for h in hwnds if h not in self._entries),
                         key=lambda h: (_pid_of(h), h))
            known = [h for h in hwnds if h in self._entries]
            return [self.assign(h) for h in known + new]

    def get(self, hwnd: int) -> ClientEntry | None:
        return self._entries.get(hwnd)

    def label(self, hwnd: int) -> str:
        """Short label for logs/UI only (P1, P2); the real title is erebus-N."""
        e = self._entries.get(hwnd)
        return f"P{e.index}" if e else "P?"

    def entries(self) -> list[ClientEntry]:
        with self._lock:
            return sorted(self._entries.values(), key=lambda e: e.index)

    def apply_title(self, hwnd: int) -> bool:
        """SetWindowText only when the live title differs. True if it wrote."""
        e = self._entries.get(hwnd)
        if e is None or not user32.IsWindow(hwnd):
            return False
        if _get_title(hwnd) == e.assigned_title:
            return False
        _set_title(hwnd, e.assigned_title)
        return True

    def restore(self, hwnd: int, forget: bool = True):
        with self._lock:
            e = self._entries.get(hwnd)
            if e is None:
                return
            try:
                if user32.IsWindow(hwnd) and _get_title(hwnd) != e.original_title:
                    _set_title(hwnd, e.original_title)
            except Exception:
                pass
            if forget:
                self._entries.pop(hwnd, None)

    def restore_all(self):
        with self._lock:
            for hwnd in list(self._entries):
                self.restore(hwnd)

    # -- hook state / backoff --------------------------------------------
    def hook_ok(self, hwnd: int):
        e = self._entries.get(hwnd)
        if e:
            e.hook_state, e.attempts, e.last_error = "ok", 0, ""

    def hook_failed_attempt(self, hwnd: int, error: str) -> bool:
        """Record a failed hook. Returns True if another retry is allowed (backoff set),
        False once HOOK_MAX_ATTEMPTS is reached (state -> 'failed', logged once)."""
        e = self._entries.get(hwnd)
        if e is None:
            return False
        e.attempts += 1
        e.last_error = error
        if e.attempts >= HOOK_MAX_ATTEMPTS:
            if e.hook_state != "failed":
                e.hook_state = "failed"
                logger.error(
                    f"[hook] {e.assigned_title} (pid {e.pid}): hook failed after "
                    f"{e.attempts} attempts - {error}. Use Retry/Hook to try again."
                )
            return False
        e.hook_state = "pending"
        e.next_retry = time.monotonic() + min(HOOK_BACKOFF_BASE * (2 ** (e.attempts - 1)), HOOK_BACKOFF_MAX)
        return True

    def mark_failed(self, hwnd: int, error: str):
        """Manual hook attempt failed: stop (no auto-retry) until the user retries."""
        e = self._entries.get(hwnd)
        if e:
            e.hook_state, e.last_error = "failed", error

    def may_try_hook(self, hwnd: int) -> bool:
        e = self._entries.get(hwnd)
        if e is None:
            return True
        return e.hook_state != "failed" and time.monotonic() >= e.next_retry

    def reset_hook(self, hwnd: int):
        """User clicked Retry/Hook."""
        e = self._entries.get(hwnd)
        if e:
            e.hook_state, e.attempts, e.next_retry, e.last_error = "pending", 0, 0.0, ""

    def hook_ready(self, hwnd: int) -> bool:
        e = self._entries.get(hwnd)
        return bool(e and e.hook_state == "ok")

    # -- exit handling ----------------------------------------------------
    def install_exit_hooks(self):
        """Restore titles on atexit, SIGINT/SIGTERM and console close."""
        if self._exit_installed:
            return
        self._exit_installed = True
        atexit.register(self.restore_all)

        def _wrap(signum):
            prev = signal.getsignal(signum)

            def handler(s, frame):
                self.restore_all()
                if callable(prev):
                    prev(s, frame)
                elif prev == signal.SIG_DFL:
                    signal.signal(s, signal.SIG_DFL)
                    raise SystemExit(128 + s) if s != signal.SIGINT else KeyboardInterrupt()
            try:
                signal.signal(signum, handler)
            except ValueError:      # not the main thread
                pass

        for sig in (signal.SIGINT, signal.SIGTERM):
            _wrap(sig)
        for name in ("SIGBREAK",):
            if hasattr(signal, name):
                _wrap(getattr(signal, name))

        try:
            HandlerRoutine = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)

            def _ctrl(ctrl_type):
                # CTRL_CLOSE/LOGOFF/SHUTDOWN: process dies right after this returns.
                if ctrl_type in (2, 5, 6):
                    self.restore_all()
                return False
            self._ctrl_cb = HandlerRoutine(_ctrl)      # keep a ref
            ctypes.windll.kernel32.SetConsoleCtrlHandler(self._ctrl_cb, True)
        except Exception:
            pass


registry = ClientRegistry()
