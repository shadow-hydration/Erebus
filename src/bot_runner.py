"""Tracked bot execution: real start / pause / resume / stop, exact error reporting.

One BotRunner owns at most one bot task. Everything here runs on the backend
asyncio loop; the GUI only sends commands and receives ``emit`` events.
"""
from __future__ import annotations

import asyncio
import contextlib
import enum
import re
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


SHADOWLANG, LEGACY = "shadowlang", "legacy"
# modules whose log lines belong in the Scripts console while a bot runs (v1.3.0: the per-client clickwindow / TP lines
# and the legacy `log` command never reached it before)
BOT_LOG_MODULES = ("src.shadowlang", "src.command_parser", "src.window_click", "src.tp_guard")


def detect_mode(text: str) -> tuple[str, Any]:
    """(mode, compiled program or None): the ONE decision used both by the Scripts list and by the runner.

    v1.3.0 fix (`loop` "not valid"): the scanner accepted ShadowLang written without the `###shadow_expertmode` line
    (it compiles), but the runner chose the engine only by that line, so such a script ran in the legacy line parser,
    which read `loop {` as a client name (IndexError, 'list index out of range'). Now: marker -> ShadowLang; every
    line a legacy command (incl. legacy `loop` / `endloop`) -> legacy; otherwise ShadowLang when it compiles; else
    legacy (its errors are reported per line)."""
    from src.script_scanner import legacy_ok
    if text.lstrip().startswith(EXPERTMODE_MARKER):
        return SHADOWLANG, None
    if legacy_ok(text):
        return LEGACY, None
    try:
        return SHADOWLANG, compile_script(text)
    except DIAG_ERRORS:
        return LEGACY, None


# ---------------------------------------------------------------- legacy loop blocks (v1.3.0)
_LOOP_RX = re.compile(r"^loop(?:\s+(\d+))?\s*:?\s*$", re.I)
_ENDLOOP_RX = re.compile(r"^(?:endloop|end\s+loop|loopend|end_loop)\s*$", re.I)
_BREAK_RX = re.compile(r"^(?:break|exitloop)\s*$", re.I)
_KILL_WORDS = {"kill", "killbot", "stop", "stopbot", "end", "exit"}
LEGACY_MIN_ITERATION_S = 0.05    # one legacy loop iteration never repeats faster than this (no busy spin / log spam)


class LegacySyntaxError(ValueError):
    def __init__(self, msg: str, line: int):
        super().__init__(f"{msg} (Line: {line})")
        self.line = line


@dataclass
class _Op:
    kind: str           # cmd | loop | endloop | break | kill
    line: int
    raw: str = ""
    count: int | None = None
    jump: int = -1      # loop -> index after its endloop; endloop -> index of its loop


def compile_legacy(lines: list[str]) -> list[_Op]:
    """Lines -> ops with matched `loop [N]` / `endloop` blocks (case-insensitive, `loop:` accepted, `break` exits the
    innermost loop). A `loop` without `endloop` repeats up to the end of the file."""
    ops: list[_Op] = []
    stack: list[int] = []
    for i, raw in enumerate(lines, start=1):
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        if m := _LOOP_RX.match(s):
            n = int(m.group(1)) if m.group(1) else None
            if n is not None and n < 1:
                raise LegacySyntaxError("loop count must be >= 1", i)
            stack.append(len(ops))
            ops.append(_Op("loop", i, s, n))
        elif _ENDLOOP_RX.match(s):
            if not stack:
                raise LegacySyntaxError("endloop without loop", i)
            start = stack.pop()
            ops.append(_Op("endloop", i, s, jump=start))
            ops[start].jump = len(ops)
        elif _BREAK_RX.match(s):
            if not stack:
                raise LegacySyntaxError("break outside of a loop", i)
            ops.append(_Op("break", i, s))
        elif s.split()[0].lower() in _KILL_WORDS and len(s.split()) == 1:
            ops.append(_Op("kill", i, s))
        else:
            ops.append(_Op("cmd", i, raw))
    while stack:                                   # unclosed loop: up to the end of the file
        start = stack.pop()
        ops.append(_Op("endloop", ops[start].line, "<end of file>", jump=start))
        ops[start].jump = len(ops)
    return ops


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
        mode, program = await asyncio.to_thread(detect_mode, text)
        expert = mode == SHADOWLANG
        try:
            if expert and program is None:
                program = await asyncio.to_thread(compile_script, text)
            elif not expert:
                compile_legacy(text.splitlines())          # loop / endloop pairing checked before anything runs
        except (*DIAG_ERRORS, LegacySyntaxError) as e:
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
                filter=lambda r: (r["name"] or "").startswith(BOT_LOG_MODULES) or r["extra"].get("bot"),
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
        """Legacy line bot: one command per line, plus `loop [N]` ... `endloop` blocks (v1.3.0)."""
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
        src_text = "\n".join(lines)
        try:
            ops = compile_legacy(lines)
        except LegacySyntaxError as e:
            diag = format_diagnostic(name, e, src_text, e.line)
            self._set(state=BotState.ERROR, error=diag, line=e.line)
            self._log("error", diag)
            return
        loop = asyncio.get_running_loop()
        counters: dict[int, int] = {}          # loop op index -> iterations started
        started: dict[int, float] = {}         # loop op index -> start time of the current iteration
        ip = 0
        while ip < len(ops):
            await self._gate.wait()
            op = ops[ip]
            if op.line != self.status.line:
                self.status.line = op.line
                self._emit("state", self.status.as_dict())
            if op.kind == "loop":
                n = counters.get(ip, 0)
                if op.count is not None and n >= op.count:
                    counters.pop(ip, None)
                    ip = op.jump
                    continue
                counters[ip] = n + 1
                started[ip] = loop.time()
                if op.count is None or op.count > 1:
                    logger.bind(bot=True).debug(f"loop line {op.line}: iteration {n + 1}"
                                                + (f"/{op.count}" if op.count else ""))
                ip += 1
            elif op.kind == "endloop":
                spent = loop.time() - started.get(op.jump, 0.0)
                if spent < LEGACY_MIN_ITERATION_S:     # a loop of instant lines never spins / floods the log
                    await asyncio.sleep(LEGACY_MIN_ITERATION_S - spent)
                await asyncio.sleep(0)
                ip = op.jump
            elif op.kind == "break":
                inner = max(k for k in counters if k < ip < ops[k].jump)    # innermost enclosing loop
                counters.pop(inner, None)
                ip = ops[inner].jump
            elif op.kind == "kill":
                self._log("info", f"{name}: killed by script (line {op.line})")
                self._set(state=BotState.STOPPED)
                return
            else:
                try:
                    await parse_command(self._get_clients(), op.raw)
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    diag = format_diagnostic(name, e, src_text, op.line)
                    self._set(state=BotState.ERROR, error=diag, line=op.line)
                    self._log("error", diag)
                    return
                ip += 1
        self._log("info", f"{name}: finished")
        self._set(state=BotState.STOPPED)
