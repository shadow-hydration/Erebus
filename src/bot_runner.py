"""Tracked bot execution: real start / pause / resume / stop, exact error reporting.

One BotRunner owns at most one bot task. Everything here runs on the backend
asyncio loop; the GUI only sends commands and receives ``emit`` events.
"""
from __future__ import annotations

import asyncio
import contextlib
import enum
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from loguru import logger

from src.shadowlang.ir import Compiler, CompilerError
from src.shadowlang.parser import ParserError
from src.shadowlang.sem import SemError
from src.shadowlang.tokenizer import TokenizerError

EXPERTMODE_MARKER = "###shadow_expertmode"
DIAG_ERRORS = (TokenizerError, ParserError, SemError, CompilerError)
# Movement keys released on stop so a cancelled `sendkey` can never leave one held.
_RELEASE_KEY_NAMES = ("W", "A", "S", "D", "Q", "E", "X", "SPACEBAR")


class BotState(enum.Enum):
    IDLE = "idle"
    RUNNING = "running"
    PAUSED = "paused"
    STOPPED = "stopped"
    ERROR = "error"


@dataclass
class BotStatus:
    state: BotState = BotState.IDLE
    name: str = ""
    line: int | None = None
    error: str | None = None
    started_at: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"state": self.state.value, "name": self.name, "line": self.line,
                "error": self.error, "started_at": self.started_at}


def format_diagnostic(name: str, exc: BaseException, text: str, line: int | None = None) -> str:
    """'<file>:<line>: <Type>: <message>' plus the offending source line when known. An ExceptionGroup (a ShadowLang
    TaskGroup over several clients) is shown as its first real error, e.g. a TeleportFailed, not 'unhandled errors'."""
    more = 0
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        more += len(exc.exceptions) - 1
        exc = exc.exceptions[0]
    msg = str(exc).strip()
    if more:
        msg = f"{msg} (+{more} more)" if "\n" not in msg else msg.replace("\n", f" (+{more} more)\n", 1)
    if line is None:  # parser/tokenizer errors carry 'Line: N' in the message
        import re
        m = re.search(r"Line:\s*(\d+)", msg) or re.search(r"line_info.*?line=?(\d+)", msg)
        if m:
            line = int(m.group(1))
    head = f"{name}:{line}" if line else name
    out = f"{head}: {type(exc).__name__}: {msg.splitlines()[0] if msg else ''}"
    if line:
        lines = text.splitlines()
        if 0 < line <= len(lines):
            out += f"\n    > {lines[line - 1].strip()}"
    return out


def compile_script(text: str):
    """Tokenize+parse+analyze+compile. Raises one of DIAG_ERRORS on invalid scripts."""
    return Compiler.from_text(text).compile()


class BotRunner:
    def __init__(self, get_clients: Callable[[], list], emit: Callable[[str, Any], None]):
        self._get_clients = get_clients
        self._emit = emit
        self._task: asyncio.Task | None = None
        self._gate = asyncio.Event()
        self._gate.set()
        self.status = BotStatus()
        self._vm = None

    # -- events -----------------------------------------------------------
    def _log(self, level: str, msg: str):
        self._emit("log", {"level": level, "msg": msg, "ts": time.time()})

    def _set(self, **kw):
        for k, v in kw.items():
            setattr(self.status, k, v)
        self._emit("state", self.status.as_dict())

    @property
    def active(self) -> bool:
        return self._task is not None and not self._task.done()

    # -- control ----------------------------------------------------------
    async def start(self, text: str, name: str) -> bool:
        if self.active:
            await self.stop()
        clients = list(self._get_clients() or [])
        if not clients:
            self._set(state=BotState.ERROR, name=name, line=None, error="no hooked clients")
            self._log("error", f"{name}: cannot start - no hooked clients (hook a client from the Launcher tab)")
            return False
        unhooked = await self._unhooked_clients(clients)
        if unhooked:
            detail = "; ".join(f"{t}: {why}" for t, why in unhooked)
            msg = f"Client rilevati ma hook memoria non attivo ({detail})"
            self._set(state=BotState.ERROR, name=name, line=None, error=msg)
            self._log("error", f"{name}: cannot start - {msg}")
            return False
        expert = text.lstrip().startswith(EXPERTMODE_MARKER)
        program = None
        if expert:
            try:
                program = await asyncio.to_thread(compile_script, text)
            except DIAG_ERRORS as e:
                diag = format_diagnostic(name, e, text)
                self._set(state=BotState.ERROR, name=name, error=diag)
                self._log("error", diag)
                return False
        self._gate.set()
        self._set(state=BotState.RUNNING, name=name, line=None, error=None, started_at=time.time())
        self._log("info", f"{name}: started ({'shadowlang' if expert else 'legacy'}, {len(clients)} client(s))")
        self._task = asyncio.create_task(self._run(text, name, program, clients), name=f"bot:{name}")
        return True

    @staticmethod
    async def _unhooked_clients(clients) -> list[tuple[str, str]]:
        """[(title, reason)] for clients whose memory hooks are not really active.
        Uses the registry state; for windows it doesn't know, probes one memory read."""
        from src.client_registry import registry
        bad = []
        for c in clients:
            title = getattr(c, "title", "?")
            entry = registry.get(getattr(c, "window_handle", 0))
            if entry is not None:
                if entry.hook_state != "ok":
                    bad.append((title, entry.last_error or entry.hook_state))
                continue
            obj = getattr(c, "client_object", None)
            if obj is None:                 # not a wizwalker client (tests / stubs)
                continue
            try:
                await asyncio.wait_for(obj.speed_multiplier(), 2.0)
            except Exception as e:
                bad.append((title, f"{type(e).__name__}"))
        return bad

    def pause(self):
        if self.active and self.status.state == BotState.RUNNING:
            self._gate.clear()
            self._set(state=BotState.PAUSED)
            self._log("info", f"{self.status.name}: paused")

    def resume(self):
        if self.active and self.status.state == BotState.PAUSED:
            self._gate.set()
            self._set(state=BotState.RUNNING)
            self._log("info", f"{self.status.name}: resumed")

    async def stop(self):
        task = self._task
        if task is None:
            return
        self._task = None
        if not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        await self._cleanup()
        if self.status.state in (BotState.RUNNING, BotState.PAUSED):
            self._set(state=BotState.STOPPED)
            self._log("info", f"{self.status.name}: stopped")

    async def _cleanup(self):
        """Release held keys and drop the VM; never raises."""
        self._gate.set()
        vm, self._vm = self._vm, None
        if vm is not None:
            with contextlib.suppress(Exception):
                vm.kill()
        try:
            from src.erebus_core import Keycode, utils as wwutils
            keys = [getattr(Keycode, n) for n in _RELEASE_KEY_NAMES if hasattr(Keycode, n)]
            for c in list(self._get_clients() or []):
                for k in keys:
                    with contextlib.suppress(Exception):
                        wwutils._send_keyup(c.window_handle, k)
        except Exception as e:
            logger.debug(f"bot cleanup: key release skipped: {e!r}")

    # -- execution --------------------------------------------------------
    async def _run(self, text: str, name: str, program, clients):
        sink_id = None
        try:
            sink_id = logger.add(
                lambda m: self._emit("log", {"level": m.record["level"].name.lower(),
                                              "msg": m.record["message"], "ts": time.time()}),
                level="DEBUG", format="{message}",
                filter=lambda r: r["name"].startswith("src.shadowlang") or r["extra"].get("bot"),
            )
            if program is not None:
                await self._run_vm(text, name, program)
            else:
                await self._run_legacy(text, name)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # never let a bot die silently
            diag = format_diagnostic(name, e, text, self.status.line)
            logger.opt(exception=e).debug("bot crashed")
            self._set(state=BotState.ERROR, error=diag)
            self._log("error", diag)
        finally:
            if sink_id is not None:
                with contextlib.suppress(ValueError):
                    logger.remove(sink_id)
            if self.status.state in (BotState.RUNNING, BotState.PAUSED):
                self._set(state=BotState.STOPPED)
            await self._cleanup()

    async def _run_vm(self, text: str, name: str, program):
        from src.shadowlang import vm
        v = vm.VM(self._get_clients())
        v.program = program
        self._vm = v
        v.running = True
        last_line = None
        while v.running:
            await self._gate.wait()
            try:
                ip = v.current_task.ip
                line = v.program[ip].line if 0 <= ip < len(v.program) else None
                if line != last_line and line is not None:
                    last_line = line
                    self.status.line = line
                    self._emit("state", self.status.as_dict())
                await v.step()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                diag = format_diagnostic(name, e, text, last_line)
                self._set(state=BotState.ERROR, error=diag, line=last_line)
                self._log("error", diag)
                return
        self._log("info", f"{name}: {'killed by script' if v.killed else 'finished'}")
        self._set(state=BotState.STOPPED)

    async def _run_legacy(self, text: str, name: str):
        from src.command_parser import parse_command
        from src.tokenizer import tokenize
        from src.utils import read_webpage
        lines: list[str] = []
        for raw in text.splitlines():  # expand `webpage|pull|embed <url>` lines up-front
            toks = tokenize(raw)
            if toks and toks[0].lower() in ("webpage", "pull", "embed") and len(toks) > 1:
                fetched = await asyncio.to_thread(read_webpage, toks[1])
                if not fetched:
                    raise RuntimeError(f"could not download bot from {toks[1]}")
                lines.extend(fetched)
            else:
                lines.append(raw)
        for i, raw in enumerate(lines, start=1):
            await self._gate.wait()
            if not raw.strip() or raw.lstrip().startswith("#"):
                continue
            self.status.line = i
            self._emit("state", self.status.as_dict())
            try:
                await parse_command(self._get_clients(), raw)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                diag = format_diagnostic(name, e, text, i)
                self._set(state=BotState.ERROR, error=diag, line=i)
                self._log("error", diag)
                return
        self._log("info", f"{name}: finished")
        self._set(state=BotState.STOPPED)
