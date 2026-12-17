"""Command-line flags: --no-hook and --smoke-test [seconds].

--no-hook      GUI only: the backend is not started, so nothing scans/patches game memory, hooks a client,
               installs hotkeys or renames game windows. Also enabled by EREBUS_NO_HOOK=1.
--smoke-test N (implies --no-hook) builds the full GUI, verifies it, quits cleanly after N seconds (default 5)
               with exit code 0 (1 if the verification failed). Never needs taskkill / Stop-Process.
"""
from __future__ import annotations

import argparse
import os
import queue
import threading

NO_HOOK_ENV = "EREBUS_NO_HOOK"
DEFAULT_SMOKE_SECONDS = 5.0


def parse_cli(argv=None, environ=None):
    """-> (no_hook: bool, smoke_seconds: float | None). Unknown arguments are ignored."""
    env = os.environ if environ is None else environ
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("--no-hook", action="store_true")
    ap.add_argument("--smoke-test", nargs="?", const=DEFAULT_SMOKE_SECONDS, default=None, type=float)
    a, _ = ap.parse_known_args(argv)
    smoke = a.smoke_test
    if smoke is not None and smoke <= 0:
        smoke = DEFAULT_SMOKE_SECONDS
    no_hook = bool(a.no_hook) or smoke is not None or env.get(NO_HOOK_ENV) == "1"
    return no_hook, smoke


def start_stub_backend(from_gui: "queue.Queue", to_gui: "queue.Queue", log=None) -> threading.Thread:
    """Minimal stand-in for the hooking backend: only answers the close handshake so the GUI can exit."""
    from src.gui.commands import GUICommand, GUICommandType

    def run():
        if log:
            log("NO-HOOK mode: backend disabled, no game memory is read, patched or hooked")
        while True:
            com = from_gui.get()
            if com.com_type in (GUICommandType.AttemptedClose, GUICommandType.Close):
                to_gui.put(GUICommand(GUICommandType.Close))
                return

    t = threading.Thread(target=run, daemon=True, name="no-hook-backend")
    t.start()
    return t
