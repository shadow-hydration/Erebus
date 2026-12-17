import asyncio
import atexit
import ctypes
import json
import os
import re
import struct
import threading
import time
from pathlib import Path
from typing import Any
import warnings

import pymem
import pymem.exception
from loguru import logger

from wizwalker import HookAlreadyActivated, HookNotActive, HookNotReady
from wizwalker.errors import HookStateError, PatternFailed
from .hooks import (
    ChatHook,
    ChatSendHook,
    ClientHook,
    MouselessCursorMoveHook,
    PlayerHook,
    PlayerStatHook,
    QuestHook,
    RootWindowHook,
    RenderContextHook,
    MovementTeleportHook,
    DropsToggleHook,
    MemoryHook
)
from .memory_reader import MemoryReader, Primitive


# --- process-wide registry: ONE HookHandler per game process --------------------
# The autobot pattern is overwritten (zeroed) by the first handler that prepares it
# and only restored in close(). A second handler for the same process would then fail
# the pattern scan forever, so every Client for a pid shares one handler.
_SHARED: dict = {}                 # pid -> (create_time, HookHandler)
_SHARED_LOCK = threading.Lock()


def _state_file() -> Path:
    home = os.environ.get("EREBUS_HOME") or ""
    if home and not os.path.isabs(home):
        home = ""                      # a relative path would follow the CWD between launches: never use it
    if not home:
        home = os.path.join(os.environ.get("APPDATA", str(Path.home())), "erebus")
    home = os.path.abspath(home)
    return Path(home) / "autobot_dirty.json"


PROC_RIGHTS = 0x0008 | 0x0010 | 0x0020 | 0x0400     # VM_OPERATION | VM_READ | VM_WRITE | QUERY_INFORMATION


def _k32():
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k.GetExitCodeProcess.restype = wintypes.BOOL
    return k


def _handle_alive(handle) -> bool:
    """True only if the handle is valid AND the process is still running (GetExitCodeProcess == STILL_ACTIVE)."""
    try:
        from ctypes import wintypes
        code = wintypes.DWORD()
        return bool(_k32().GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259
    except Exception:
        return False


def _open_process(pid: int):
    try:
        h = _k32().OpenProcess(PROC_RIGHTS, False, pid)
        return h or None
    except Exception:
        return None


def ensure_process_handle(process) -> bool:
    """Make `process.process_handle` usable for unhooking. A closed/invalid handle (WinError 6) is replaced by a
    fresh OpenProcess with VM_READ|VM_WRITE|VM_OPERATION|QUERY_INFORMATION. False => the process is really gone."""
    if _handle_alive(getattr(process, "process_handle", None)):
        return True
    pid = getattr(process, "process_id", 0)
    h = _open_process(pid)
    if h and _handle_alive(h):
        process.process_handle = h
        logger.warning(f"[unhook] pid {pid}: process handle was invalid, reopened")
        return True
    if h:
        try:
            _k32().CloseHandle(h)
        except Exception:
            pass
    return False


def _proc_create_time(pid: int):
    """Process creation time (FILETIME ticks) via Win32; None if unavailable."""
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        h = k32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return None
        try:
            c, e, k, u = (wintypes.FILETIME() for _ in range(4))
            if not k32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e),
                                       ctypes.byref(k), ctypes.byref(u)):
                return None
            return (c.dwHighDateTime << 32) | c.dwLowDateTime
        finally:
            k32.CloseHandle(h)
    except Exception:
        return None


_DIRTY_LOCK = threading.Lock()
RECOVERY_GRACE = 0.2          # seconds game threads get to leave the hook code before bytes are rewritten
MAX_JUMP_BYTES = 32


def _read_dirty() -> dict:
    f = _state_file()
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except FileNotFoundError:
        logger.debug(f"[autobot-state] {f}: file absent")
        return {}
    except Exception as e:
        logger.warning(f"[autobot-state] {f}: unreadable ({e!r}), treated as empty")
        return {}


def _write_dirty(data: dict):
    """Atomic: write a sibling temp file, then os.replace (a crash never leaves a half-written state file)."""
    try:
        f = _state_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f"{f.name}.{os.getpid()}.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(data))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, f)
    except Exception as e:
        logger.error(f"[autobot-state] could not write {_state_file()}: {e!r}")


def _mark_dirty(pid: int, addr: int, original: bytes = b"", jump_size: int = 0, alloc_address=None, hooks=None):
    """Record, BEFORE the autobot region is zeroed, everything needed to undo it after a crash:
    pid + process create time (PID reuse guard), patch address, original bytes (hex), jump size, alloc address
    and (kept up to date by the handler) the hook jumps that point into the region."""
    ct = _proc_create_time(pid)
    with _DIRTY_LOCK:
        d = _read_dirty()
        d[str(pid)] = {"pid": pid, "create_time": ct, "process_create_time": ct, "addr": addr,
                       "patch_address": addr, "original_bytes": bytes(original).hex(),
                       "jump_size": int(jump_size), "alloc_address": alloc_address if alloc_address is not None else addr,
                       "hooks": list(hooks or []), "patches": []}
        logger.info(f"[autobot-state] pid {pid}: recording backup of {len(original)} bytes at {hex(addr)} in {_state_file()}")
        _write_dirty(d)


def _update_dirty_hooks(pid: int, hooks: list, jump_size: int = 0, patches=None):
    with _DIRTY_LOCK:
        d = _read_dirty()
        rec = d.get(str(pid))
        if rec is None:
            return
        rec["hooks"] = list(hooks)
        if patches is not None:
            rec["patches"] = list(patches)
        if jump_size:
            rec["jump_size"] = int(jump_size)
        _write_dirty(d)


def _clear_dirty(pid: int, reason: str = ""):
    with _DIRTY_LOCK:
        d = _read_dirty()
        if d.pop(str(pid), None) is not None:
            logger.info(f"[autobot-state] pid {pid}: record removed ({reason or 'restored'})")
            _write_dirty(d)


def _prune_dirty():
    """Drop records whose process is gone or whose pid was reused. A record is KEPT whenever the process
    cannot be proven different (e.g. create time temporarily unreadable) - losing it loses the only backup."""
    with _DIRTY_LOCK:
        d = _read_dirty()
        keep = {}
        for k, rec in d.items():
            try:
                pid = int(k)
            except ValueError:
                logger.warning(f"[autobot-state] ignoring record with bad key {k!r}")
                continue
            ct = _proc_create_time(pid)
            if ct is None:
                h = _open_process(pid)
                if h:
                    try:
                        _k32().CloseHandle(h)
                    except Exception:
                        pass
                    keep[k] = rec
                    logger.info(f"[autobot-state] pid {pid}: create_time unreadable but process exists, record kept")
                else:
                    logger.info(f"[autobot-state] pid {pid}: record ignored, process no longer exists")
            elif rec.get("create_time") == ct:
                keep[k] = rec
            else:
                logger.info(f"[autobot-state] pid {pid}: record ignored, create_time differs "
                            f"(file {rec.get('create_time')} vs live {ct}: pid reused)")
        if keep != d:
            _write_dirty(keep)


def _was_dirty(pid: int) -> bool:
    rec = _read_dirty().get(str(pid))
    return bool(rec) and rec.get("create_time") == _proc_create_time(pid)


def _stale_record(pid: int, patch_address=None):
    """The state record usable for recovery: same pid + process create time (+ patch address when given)
    and a stored copy of the original bytes. None otherwise (=> refuse to touch memory); the reason is logged."""
    rec = _read_dirty().get(str(pid))
    if rec is None:
        logger.warning(f"[autobot-state] pid {pid}: no record in {_state_file()} (file absent or pid not listed)")
        return None
    if not isinstance(rec, dict) or rec.get("pid", pid) != pid:
        logger.warning(f"[autobot-state] pid {pid}: malformed record")
        return None
    live = _proc_create_time(pid)
    if rec.get("create_time") is None or rec.get("create_time") != live:
        logger.warning(f"[autobot-state] pid {pid}: record ignored, create_time mismatch (file {rec.get('create_time')} vs live {live})")
        return None
    stored = rec.get("patch_address", rec.get("addr"))
    if patch_address is not None and stored != patch_address:
        logger.warning(f"[autobot-state] pid {pid}: record ignored, patch_address {stored} != {patch_address}")
        return None
    try:
        original = bytes.fromhex(rec.get("original_bytes") or "")
    except ValueError:
        logger.warning(f"[autobot-state] pid {pid}: original_bytes not hex")
        return None
    if not original or not isinstance(stored, int):
        logger.warning(f"[autobot-state] pid {pid}: record has no original bytes / patch address")
        return None
    logger.info(f"[autobot-state] pid {pid}: usable record (patch_address {hex(stored)}, {len(original)} backup bytes)")
    return rec


def write_code_bytes(process, address: int, data: bytes):
    """Write into executable memory: VirtualProtectEx(RWX) -> write -> restore protection -> flush icache."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    from ctypes import wintypes
    k32.VirtualProtectEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD,
                                     ctypes.POINTER(wintypes.DWORD)]
    k32.VirtualProtectEx.restype = wintypes.BOOL
    k32.FlushInstructionCache.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t]
    k32.FlushInstructionCache.restype = wintypes.BOOL
    handle = process.process_handle
    old, tmp = wintypes.DWORD(), wintypes.DWORD()
    if not k32.VirtualProtectEx(handle, address, len(data), 0x40, ctypes.byref(old)):   # PAGE_EXECUTE_READWRITE
        raise OSError(f"VirtualProtectEx failed at {hex(address)}")
    try:
        process.write_bytes(address, data, len(data))
    finally:
        k32.VirtualProtectEx(handle, address, len(data), old.value, ctypes.byref(tmp))
        k32.FlushInstructionCache(handle, address, len(data))


class _HookRegistry(dict):
    """`HookHandler._active_hooks`: mirrors every hook jump (address + original bytes) into the state file as
    soon as a hook is registered / removed, so a crash can be undone hook-first, autobot-second."""

    def __init__(self, owner):
        super().__init__()
        self._owner = owner

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        self._owner._persist_hooks()

    def pop(self, *args):
        r = super().pop(*args)
        self._owner._persist_hooks()
        return r


def restore_all_autobots():
    """Synchronously unhook + restore every live handler (atexit / signals).

    Leaving a hook jump patched into the game after the launcher dies makes the NEXT
    session's autobot pattern scan fail (region already zeroed)."""
    with _SHARED_LOCK:
        handlers = [h for _, h in _SHARED.values()]
    for h in handlers:
        try:
            # another close() (backend thread) is mid-teardown: let it finish, never race it
            for _ in range(100):
                if not h._closing:
                    break
                time.sleep(0.1)
            if h._closing or h._autobot_address is None:
                continue
            logger.info(f"atexit: pid {h.process.process_id} still hooked, unhooking")
            loop = asyncio.new_event_loop()
            try:
                loop.run_until_complete(h.close())
            finally:
                loop.close()
        except Exception:
            pass


atexit.register(restore_all_autobots)


def get_shared_handler(process: pymem.Pymem, client):
    pid = process.process_id
    if os.environ.get("EREBUS_NO_HOOK") == "1":
        raise HookStateError("no-hook mode (--no-hook / EREBUS_NO_HOOK=1): memory hooking is disabled")
    ct = _proc_create_time(pid)
    _prune_dirty()
    with _SHARED_LOCK:
        cur = _SHARED.get(pid)
        if cur is not None and cur[0] == ct:
            return cur[1]
        h = HookHandler(process, client)
        _SHARED[pid] = (ct, h)
        return h


# noinspection PyUnresolvedReferences
class HookHandler(MemoryReader):
    """
    Manages hooks
    """

    AUTOBOT_PATTERN = (
        rb"\x48\x89\x5C\x24.\x48\x89\x74\x24.\x48\x89\x7C\x24."
        rb"\x55\x41\x54\x41\x55\x41\x56\x41\x57"
        rb"\x48\x8D\xAC\x24....\x48\x81\xEC...."
        rb"\x48\x8B\x05....\x48\x33\xC4\x48\x89\x85...."
        rb"\x4C\x8B\xF1.......\x80......\x0F\x84...."
    )
    # rounded down
    AUTOBOT_SIZE = 4100

    def __init__(self, process: pymem.Pymem, client):
        super().__init__(process)

        self.client = client

        self._autobot_address = None
        self._autobot_lock = None
        self._original_autobot_bytes = b""
        self._autobot_pos = 0

        # TODO: Is this signature correct?
        self._active_hooks = _HookRegistry(self)
        self._base_addrs = {}

        self._hook_cache = {}
        self._extra_patches = {}           # addr -> (original bytes, label): every non-jump .text patch (collision JEs, ...)

    def _register_patch(self, addr: int, original: bytes, label: str = "", expect=None) -> bool:
        """Record an in-place .text patch (address + the ORIGINAL bytes) in autobot_dirty.json so a crashed session can be
        undone. `expect` (bytes prefix) guards against saving already-patched bytes as 'original'."""
        original = bytes(original or b"")
        if not original or (expect is not None and not original.startswith(expect)):
            logger.warning(f"[autobot-state] pid {self.process.process_id}: not recording {label or hex(addr)}: bytes "
                           f"{original.hex()} look already patched")
            return False
        if not hasattr(self, "_extra_patches"):
            self._extra_patches = {}
        self._extra_patches[addr] = (original, label)
        self._persist_hooks()
        return True

    def _unregister_patch(self, addr: int):
        if getattr(self, "_extra_patches", None) is not None and self._extra_patches.pop(addr, None) is not None:
            self._persist_hooks()

    def _persist_hooks(self):
        """Mirror the live hook jumps into autobot_dirty.json (no-op until the autobot region is patched)."""
        if self._autobot_address is None:
            return
        hooks, jump_size = [], 0
        for h in list(dict.values(self._active_hooks)):
            orig, addr = getattr(h, "jump_original_bytecode", None), getattr(h, "jump_address", None)
            if orig and isinstance(addr, int):
                hooks.append({"address": addr, "original_bytes": bytes(orig).hex()})
                jump_size = max(jump_size, len(orig))
        patches = [{"address": a, "original_bytes": bytes(o).hex(), "label": lab}
                   for a, (o, lab) in list(getattr(self, "_extra_patches", {}).items())]
        _update_dirty_hooks(self.process.process_id, hooks, jump_size, patches)

    async def _write_code(self, address: int, data: bytes):
        write_code_bytes(self.process, address, data)

    def _module_range(self):
        try:
            m = pymem.process.module_from_name(self.process.process_handle, "WizardGraphicalClient.exe")
            return m.lpBaseOfDll, m.lpBaseOfDll + m.SizeOfImage
        except Exception:
            return None

    async def _recover_stale_autobot(self, rec: dict) -> bool:
        """Undo a patch left by a dead session: restore its hook jumps first (so nothing jumps into the region),
        wait a grace period, then write back the saved original autobot bytes. Raises HookStateError if the
        record fails validation or a write fails; never writes anything before validation passes."""
        pid = self.process.process_id
        addr = rec.get("patch_address", rec.get("addr"))
        original = bytes.fromhex(rec["original_bytes"])
        if not re.match(self.AUTOBOT_PATTERN, original, re.DOTALL):      # must be the real function prologue
            raise HookStateError(f"pid {pid}: saved autobot backup is not the expected function prologue; "
                                 f"restart this game client")
        rng = self._module_range()
        in_mod = (lambda a: True) if rng is None else (lambda a: rng[0] <= a < rng[1])
        if not in_mod(addr):
            raise HookStateError(f"pid {pid}: saved autobot address is outside the game module; restart this game client")
        hooks = []
        for h in rec.get("hooks") or []:
            try:
                ha, hb = int(h["address"]), bytes.fromhex(h["original_bytes"])
            except (KeyError, TypeError, ValueError):
                continue
            if hb and len(hb) <= MAX_JUMP_BYTES and in_mod(ha):
                hooks.append((ha, hb))
        patches = self._record_patches(rec, in_mod)
        try:
            for ha, hb in reversed(hooks):
                await self._write_verified(ha, hb)
            await self._restore_record_patches(patches)
            await asyncio.sleep(RECOVERY_GRACE)
            await self._write_code(addr, original)
            await asyncio.sleep(RECOVERY_GRACE)
        except HookStateError:
            raise
        except Exception as e:
            raise HookStateError(f"pid {pid}: stale autobot recovery failed ({e}); restart this game client") from None
        logger.info(f"Recovered stale autobot patch for pid {pid} ({len(hooks)} hook jump(s), "
                    f"{len(patches)} extra patch(es) restored)")
        return True

    @staticmethod
    def _record_patches(rec: dict, in_mod) -> list:
        out = []
        for p in rec.get("patches") or []:
            try:
                pa, pb = int(p["address"]), bytes.fromhex(p["original_bytes"])
            except (KeyError, TypeError, ValueError):
                continue
            if pb and len(pb) <= MAX_JUMP_BYTES and in_mod(pa):
                out.append((pa, pb))
        return out

    async def _write_verified(self, addr: int, data: bytes):
        """Write `data` into code and read it back; HookStateError when the bytes did not stick."""
        await self._write_code(addr, data)
        try:
            now = bytes(await self.read_bytes(addr, len(data)))
        except Exception:
            return                                   # cannot verify (process gone): the write itself reported success
        if now != bytes(data):
            raise HookStateError(f"pid {self.process.process_id}: read-back mismatch at {hex(addr)} "
                                 f"({now.hex()} != {bytes(data).hex()}); restart this game client")

    async def _restore_record_patches(self, patches: list):
        """Undo every saved in-place patch (reverse order); bytes already original are left alone."""
        for pa, pb in reversed(patches):
            try:
                cur = bytes(await self.read_bytes(pa, len(pb)))
            except Exception:
                cur = None
            if cur != pb:
                await self._write_verified(pa, pb)

    async def _restore_live_patches(self):
        """close(): force back any registered patch whose hook did not undo it (unhook error / crash mid-teardown)."""
        pending = list(getattr(self, "_extra_patches", {}).items())
        for addr, (orig, label) in reversed(pending):
            try:
                cur = bytes(await self.read_bytes(addr, len(orig)))
                if cur != orig:
                    await self._write_verified(addr, orig)
                    logger.warning(f"[unhook] pid {self.process.process_id}: restored leftover patch {label or hex(addr)}")
                self._unregister_patch(addr)
            except Exception as e:
                logger.warning(f"[unhook] pid {self.process.process_id}: patch {label or hex(addr)} NOT restored: {e!r}")

    async def _get_open_autobot_address(self, size: int) -> int:
        if self._autobot_pos + size > self.AUTOBOT_SIZE:
            raise RuntimeError("Somehow went over autobot size")

        addr = self._autobot_address + self._autobot_pos
        self._autobot_pos += size

        logger.debug(
            f"Allocating autobot address {addr}; autobot position is now {self._autobot_pos}"
        )
        return addr

    async def _get_autobot_address(self):
        pid = self.process.process_id
        try:
            addr = await self.pattern_scan(
                self.AUTOBOT_PATTERN, module="WizardGraphicalClient.exe"
            )
        except PatternFailed as e:
            rec = _stale_record(pid)
            if rec is not None:
                await self._recover_stale_autobot(rec)
                try:
                    addr = await self.pattern_scan(
                        self.AUTOBOT_PATTERN, module="WizardGraphicalClient.exe"
                    )
                except PatternFailed:
                    raise HookStateError(
                        f"pid {pid}: autobot pattern still missing after recovery; restart this game client"
                    ) from None
                self._autobot_address = addr
                return
            if _was_dirty(pid):
                raise HookStateError(
                    f"pid {pid}: autobot region was patched by an earlier session that "
                    f"exited without cleanup and no backup of the original bytes exists; "
                    f"restart this game client"
                ) from None
            raise HookStateError(
                f"pid {pid}: autobot pattern not found (different game build, or the "
                f"client was hooked by another tool); restart the client"
            ) from None
        if addr is None:
            raise HookStateError(f"pid {pid}: autobot pattern scan returned nothing")

        rec = _stale_record(pid)                   # autobot intact but a dead session may have left .text patches behind
        if rec is not None and rec.get("patches"):
            rng = self._module_range()
            in_mod = (lambda a: True) if rng is None else (lambda a: rng[0] <= a < rng[1])
            try:
                await self._restore_record_patches(self._record_patches(rec, in_mod))
                logger.info(f"Recovered {len(rec['patches'])} stale patch(es) for pid {pid}")
            except Exception as e:
                raise HookStateError(f"pid {pid}: stale patch recovery failed ({e}); restart this game client") from None

        self._autobot_address = addr

    # noinspection PyTypeChecker
    async def _prepare_autobot(self):
        if self._autobot_address is None:
            await self._get_autobot_address()

            # we only need to write back the pattern
            self._original_autobot_bytes = await self.read_bytes(
                self._autobot_address, len(self.AUTOBOT_PATTERN)
            )
            logger.debug(
                f"Got original bytes {self._original_autobot_bytes} from autobot"
            )
            _mark_dirty(self.process.process_id, self._autobot_address, self._original_autobot_bytes,
                        jump_size=5, alloc_address=self._autobot_address)
            self._persist_hooks()
            await self.write_bytes(self._autobot_address, b"\x00" * self.AUTOBOT_SIZE)

    async def _rewrite_autobot(self, grace: float = 0.5):
        if self._autobot_address is not None:
            compare_bytes = await self.read_bytes(
                self._autobot_address, len(self.AUTOBOT_PATTERN)
            )
            # Give some time for execution point to leave hooks
            if grace:
                await asyncio.sleep(grace)

            # Only write if the pattern isn't there
            if compare_bytes != self._original_autobot_bytes:
                logger.debug(
                    f"Rewriting bytes {self._original_autobot_bytes} to autobot"
                )
                await self.write_bytes(
                    self._autobot_address, self._original_autobot_bytes
                )

    async def _allocate_autobot_bytes(self, size: int) -> int:
        address = await self._get_open_autobot_address(size)

        return address

    _closing = False
    CLOSE_GRACE = 0.5

    async def close(self):
        """Deterministic teardown: (1) restore every hook jump, (2) grace so game threads
        leave the codecave, (3) free hook memory, (4) only then restore the autobot bytes.
        Re-entrant calls (atexit during close) are no-ops."""
        if self._closing:
            return
        self._closing = True
        pid = self.process.process_id
        try:
            hooks = list(self._active_hooks.values())
            if hooks or self._autobot_address is not None:
                logger.info(f"[unhook] pid {pid}: removing {len(hooks)} hook(s)")
            for hook in hooks:
                hook._defer_release = True
            for hook in reversed(hooks):
                try:
                    await hook.unhook()
                except Exception as e:
                    logger.warning(f"[unhook] pid {pid}: {type(hook).__name__}: {e}")
            if hooks:
                await asyncio.sleep(self.CLOSE_GRACE)
            for hook in hooks:
                await hook.release_deferred()
            self._active_hooks = _HookRegistry(self)
            self._base_addrs = {}
            await self._restore_live_patches()
            if self._autobot_address is not None:
                logger.info(f"[unhook] pid {pid}: restoring autobot region")
                await self._restore_autobot_verified(pid)
            if self._autobot_address is not None and not self._autobot_restored:
                return                      # restore failed: keep address + dirty record so atexit / next start can retry
            self._autobot_pos = 0
            self._autobot_address = None
            self._autobot_restored = False
        finally:
            self._closing = False

    _autobot_restored = False

    def ensure_handle(self) -> bool:
        return ensure_process_handle(self.process)

    async def _restore_autobot_verified(self, pid: int):
        """Write the original bytes back, re-read them, and drop the dirty record ONLY if they match
        (or the process no longer exists). Any failure keeps the record."""
        original = bytes(self._original_autobot_bytes or b"")
        last = None
        for attempt in (1, 2):
            try:
                if not self.ensure_handle():
                    break                                   # process gone
                await self._rewrite_autobot(grace=0)
                now = bytes(await self.read_bytes(self._autobot_address, len(original)))
                if now == original:
                    self._autobot_restored = True
                    _clear_dirty(pid, "autobot bytes verified restored")
                    return
                last = f"read-back mismatch ({now[:10].hex()} != {original[:10].hex()})"
            except Exception as e:
                last = repr(e)
                logger.warning(f"[unhook] pid {pid}: autobot restore attempt {attempt} failed: {e!r}")
        if not self.ensure_handle():
            self._autobot_restored = True
            _clear_dirty(pid, "process no longer exists")
            return
        logger.error(f"[unhook] pid {pid}: autobot NOT restored ({last}); keeping autobot_dirty.json record for recovery")

    async def _check_for_autobot(self):
        if self._autobot_lock is None:
            self._autobot_lock = asyncio.Lock()

        # this is so it isn't prepared more than once at the same time
        async with self._autobot_lock:
            await self._prepare_autobot()

    def _check_if_hook_active(self, hook_type) -> bool:
        return hook_type in self._active_hooks

    def _get_hook_by_type(self, hook_type) -> MemoryHook:
        return self._active_hooks.get(hook_type, None)

    async def _read_hook_base_addr(self, addr_name: str, hook_name: str):
        addr = self._base_addrs.get(addr_name)
        if addr is None:
            raise HookNotActive(hook_name)

        try:
            return await self.read_typed(addr, Primitive.int64)
        except pymem.exception.MemoryReadError:
            raise HookNotReady(hook_name)

    HOOK_NAMES = {
        "player_struct": "PlayerHook", "player_stat_struct": "PlayerStatHook", "quest_struct": "QuestHook",
        "current_client": "ClientHook", "current_root_window": "RootWindowHook", "current_render_context": "RenderContextHook",
    }
    WAIT_LOG_FIRST = 5.0                 # seconds before the first "still waiting" line
    WAIT_LOG_PERIOD = 15.0               # then one line per period (never every 0.5 s)

    def _hook_name_of(self, address: int) -> str:
        for key, addr in self._base_addrs.items():
            if addr == address:
                return self.HOOK_NAMES.get(key, key)
        return hex(address)

    # wait for an addr to be set and not 0
    async def _wait_for_value(self, address: int, timeout: int = None, name: str = None):
        name = name or self._hook_name_of(address)
        start = time.monotonic()

        async def _wait_for_value_task():
            next_log = self.WAIT_LOG_FIRST
            while True:
                try:
                    value = await self.read_typed(address, Primitive.int64)
                except pymem.exception.MemoryReadError:
                    value = 0
                if value != 0:
                    logger.debug(f"{name}: address {hex(address)} is set")
                    return
                waited = time.monotonic() - start
                if waited >= next_log:
                    logger.info(f"[hook] {name} not written yet after {waited:.0f}s "
                                f"(pid {getattr(self.process, 'process_id', '?')}; character select / loading?)")
                    next_log = waited + self.WAIT_LOG_PERIOD
                await asyncio.sleep(0.5)

        try:
            await asyncio.wait_for(_wait_for_value_task(), timeout)
        except (TimeoutError, asyncio.TimeoutError):
            raise TimeoutError(f"Hook value {name} took too long")

    async def wait_hooks_ready(self, timeout: float = None):
        """Wait (read only, nothing is written or patched) until every hook value of the already installed hooks is set.
        Raises TimeoutError naming the hook still waiting; safe to call again (retry) or to cancel."""
        names = ["player_struct", "player_stat_struct", "current_client", "current_root_window", "current_render_context"]
        tasks = [asyncio.create_task(self._wait_for_value(self._base_addrs[n], timeout, self.HOOK_NAMES[n]))
                 for n in names if n in self._base_addrs]
        try:
            await asyncio.gather(*tasks)
        finally:
            for t in tasks:
                if not t.done():
                    t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    # TODO: make this faster
    async def activate_all_hooks(
        self, *, wait_for_ready: bool = True, timeout: float = None
    ):
        """
        Activate all hooks but mouseless

        Keyword Args:
            wait_for_ready: Wait for hook values to be written
            timeout: How long to wait for hook values to be written (None for no timeout)
        """
        await self.activate_player_hook(wait_for_ready=False)
        # quest hook is not written if the quest arrow is off
        await self.activate_quest_hook()
        await self.activate_player_stat_hook(wait_for_ready=False)
        await self.activate_client_hook(wait_for_ready=False)
        await self.activate_root_window_hook(wait_for_ready=False)
        await self.activate_render_context_hook(wait_for_ready=False)
        await self.activate_movement_teleport_hook(wait_for_ready=False)
        await self.activate_drops_toggle_hook(wait_for_ready=False)

        if wait_for_ready:
            await self.wait_hooks_ready(timeout)

    async def activate_player_hook(
        self, *, wait_for_ready: bool = True, timeout: float = None
    ):
        """
        Activate player hook

        Keyword Args:
            wait_for_ready: Wait for hook values to be written
            timeout: How long to wait for hook values to be written (None for no timeout)
        """
        if self._check_if_hook_active(PlayerHook):
            raise HookAlreadyActivated("Player")

        await self._check_for_autobot()

        player_hook = PlayerHook(self)
        await player_hook.hook()

        self._active_hooks[PlayerHook] = player_hook
        self._base_addrs["player_struct"] = player_hook.player_struct

        if wait_for_ready:
            await self._wait_for_value(player_hook.player_struct, timeout)

    async def deactivate_player_hook(self):
        """
        Deactivate player hook
        """
        if not self._check_if_hook_active(PlayerHook):
            raise HookNotActive("Player")

        hook = self._active_hooks.pop(PlayerHook)
        await hook.unhook()

        del self._base_addrs["player_struct"]

    async def read_current_player_base(self) -> int:
        """
        Read player base address

        Returns:
            The player base address
        """
        return await self._read_hook_base_addr("player_struct", "Player")

    async def activate_quest_hook(
        self, *, wait_for_ready: bool = False, timeout: float = None
    ):
        """
        Activate quest hook

        Keyword Args:
            wait_for_ready: Wait for hook values to be written
            timeout: How long to wait for hook values to be written (None for no timeout)
        """
        if self._check_if_hook_active(QuestHook):
            raise HookAlreadyActivated("Quest")

        await self._check_for_autobot()

        quest_hook = QuestHook(self)
        await quest_hook.hook()

        self._active_hooks[QuestHook] = quest_hook
        self._base_addrs["quest_struct"] = quest_hook.cord_struct

        if wait_for_ready:
            await self._wait_for_value(quest_hook.cord_struct, timeout)

    async def deactivate_quest_hook(self):
        """
        Deactivate quest hook
        """
        if not self._check_if_hook_active(QuestHook):
            raise HookNotActive("Quest")

        hook = self._active_hooks.pop(QuestHook)
        await hook.unhook()

        del self._base_addrs["quest_struct"]

    async def read_current_quest_base(self) -> int:
        """
        Read quest base address

        Returns:
            The quest base address
        """
        return await self._read_hook_base_addr("quest_struct", "Quest")

    async def activate_player_stat_hook(
        self, *, wait_for_ready: bool = True, timeout: float = None
    ):
        """
        Activate player stat hook

        Keyword Args:
            wait_for_ready: Wait for hook values to be written
            timeout: How long to wait for hook values to be written (None for no timeout)
        """
        if self._check_if_hook_active(PlayerStatHook):
            raise HookAlreadyActivated("Player stat")

        await self._check_for_autobot()

        player_stat_hook = PlayerStatHook(self)
        await player_stat_hook.hook()

        self._active_hooks[PlayerStatHook] = player_stat_hook
        self._base_addrs["player_stat_struct"] = player_stat_hook.stat_addr

        if wait_for_ready:
            await self._wait_for_value(player_stat_hook.stat_addr, timeout)

    async def deactivate_player_stat_hook(self):
        """
        Deactivate player stat hook
        """
        if not self._check_if_hook_active(PlayerStatHook):
            raise HookNotActive("Player stat")

        hook = self._active_hooks.pop(PlayerStatHook)
        await hook.unhook()

        del self._base_addrs["player_stat_struct"]

    async def read_current_player_stat_base(self) -> int:
        """
        Read player stat base address

        Returns:
            The player stat base address
        """
        return await self._read_hook_base_addr("player_stat_struct", "Player stat")

    async def activate_client_hook(
        self, *, wait_for_ready: bool = True, timeout: float = None
    ):
        """
        Activate client hook

        Keyword Args:
            wait_for_ready: Wait for hook values to be written
            timeout: How long to wait for hook values to be written (None for no timeout)
        """
        if self._check_if_hook_active(ClientHook):
            raise HookAlreadyActivated("Client")

        await self._check_for_autobot()

        client_hook = ClientHook(self)
        await client_hook.hook()

        self._active_hooks[ClientHook] = client_hook
        self._base_addrs["current_client"] = client_hook.current_client_addr

        if wait_for_ready:
            await self._wait_for_value(client_hook.current_client_addr, timeout)

    async def deactivate_client_hook(self):
        """
        Deactivate client hook
        """
        if not self._check_if_hook_active(ClientHook):
            raise HookNotActive("Client")

        hook = self._active_hooks.pop(ClientHook)
        await hook.unhook()

        del self._base_addrs["current_client"]

    async def read_current_client_base(self) -> int:
        """
        Read cureent client base address

        Returns:
            The current client base address
        """
        return await self._read_hook_base_addr("current_client", "Client")

    async def activate_root_window_hook(
        self, *, wait_for_ready: bool = True, timeout: float = None
    ):
        """
        Activate root window hook

        Keyword Args:
            wait_for_ready: Wait for hook values to be written
            timeout: How long to wait for hook values to be written (None for no timeout)
        """
        if self._check_if_hook_active(RootWindowHook):
            raise HookAlreadyActivated("Root window")

        await self._check_for_autobot()

        root_window_hook = RootWindowHook(self)
        await root_window_hook.hook()

        self._active_hooks[RootWindowHook] = root_window_hook
        self._base_addrs[
            "current_root_window"
        ] = root_window_hook.current_root_window_addr

        if wait_for_ready:
            await self._wait_for_value(
                root_window_hook.current_root_window_addr, timeout
            )

    async def deactivate_root_window_hook(self):
        """
        Deactivate root window hook
        """
        if not self._check_if_hook_active(RootWindowHook):
            raise HookNotActive("Root window")

        hook = self._active_hooks.pop(RootWindowHook)
        await hook.unhook()

        del self._base_addrs["current_root_window"]

    async def read_current_root_window_base(self) -> int:
        """
        Read current root window base address

        Returns:
            The current root window base address
        """
        return await self._read_hook_base_addr("current_root_window", "Root window")

    async def activate_render_context_hook(
        self, *, wait_for_ready: bool = True, timeout: float = None
    ):
        """
        Activate render context hook

        Keyword Args:
            wait_for_ready: Wait for hook values to be written
            timeout: How long to wait for hook values to be written (None for no timeout)
        """
        if self._check_if_hook_active(RenderContextHook):
            raise HookAlreadyActivated("Render context")

        await self._check_for_autobot()

        render_context_hook = RenderContextHook(self)
        await render_context_hook.hook()

        self._active_hooks[RenderContextHook] = render_context_hook
        self._base_addrs[
            "current_render_context"
        ] = render_context_hook.current_render_context_addr

        if wait_for_ready:
            await self._wait_for_value(
                render_context_hook.current_render_context_addr, timeout
            )

    async def deactivate_render_context_hook(self):
        """
        Deactivate render context hook
        """
        if not self._check_if_hook_active(RenderContextHook):
            raise HookNotActive("Render context")

        hook = self._active_hooks.pop(RenderContextHook)
        await hook.unhook()

        del self._base_addrs["current_render_context"]

    async def read_current_render_context_base(self) -> int:
        """
        Read current render context base address

        Returns:
            The current render context base address
        """
        return await self._read_hook_base_addr(
            "current_render_context", "Render context"
        )

    async def activate_movement_teleport_hook(
            self, *, wait_for_ready: bool = False, timeout: float = None
    ):
        """
        Activate movement teleport hook

        wait_for_ready is useless for this hook

        Keyword Args:
            wait_for_ready: Wait for hook values to be written
            timeout: How long to wait for hook values to be written (None for no timeout)
        """
        if self._check_if_hook_active(MovementTeleportHook):
            raise HookAlreadyActivated("Movement teleport")

        await self._check_for_autobot()

        movement_teleport_hook = MovementTeleportHook(self)
        await movement_teleport_hook.hook()

        self._active_hooks[MovementTeleportHook] = movement_teleport_hook
        self._base_addrs[
            "teleport_helper"
        ] = movement_teleport_hook.teleport_helper

    async def deactivate_movement_teleport_hook(self):
        """
        Deactivate movement teleport hook
        """
        if not self._check_if_hook_active(MovementTeleportHook):
            raise HookNotActive("Movement teleport")

        hook = self._active_hooks.pop(MovementTeleportHook)
        await hook.unhook()

        del self._base_addrs["teleport_helper"]

    async def read_teleport_helper(self) -> int:
        """
        Read teleport helper base address

        Returns:
            The teleport helper base address
        """
        addr = self._base_addrs.get("teleport_helper")
        if addr is None:
            raise HookNotActive("Movement teleport")

        return addr

    async def activate_drops_toggle_hook(
        self, *, wait_for_ready: bool = False, timeout: float = None
    ):
        
        if self._check_if_hook_active(DropsToggleHook):
            raise HookAlreadyActivated("Drops toggle")

        await self._check_for_autobot()

        drops_toggle_hook = DropsToggleHook(self)
        await drops_toggle_hook.hook()

        self._active_hooks[DropsToggleHook] = drops_toggle_hook
        self._base_addrs["disable_drops_bool"] = drops_toggle_hook.disable_drops_bool

    async def deactivate_drops_toggle_hook(self):

        if not self._check_if_hook_active(DropsToggleHook):
            raise HookNotActive("Drops toggle")

        drops_toggle_hook = self._active_hooks.pop(DropsToggleHook)
        await drops_toggle_hook.unhook()

        del self._base_addrs["disable_drops_bool"]

    async def read_disable_drops_bool(self) -> int:
        addr = self._base_addrs.get("disable_drops_bool")

        if addr is None:
            raise HookNotActive("Drops toggle")

        return addr

    # nothing to wait for in this hook
    async def activate_mouseless_cursor_hook(self):
        """
        Activate mouseless cursor hook
        """
        if self._check_if_hook_active(MouselessCursorMoveHook):
            raise HookAlreadyActivated("Mouseless cursor")

        await self._check_for_autobot()

        mouseless_cursor_hook = MouselessCursorMoveHook(self, self._hook_cache)
        await mouseless_cursor_hook.hook()

        self._active_hooks[MouselessCursorMoveHook] = mouseless_cursor_hook
        self._base_addrs["mouse_position"] = mouseless_cursor_hook.mouse_pos_addr

        await self.write_mouse_position(0, 0)

    async def deactivate_mouseless_cursor_hook(self):
        """
        Deactivate mouseless cursor hook
        """
        if not self._check_if_hook_active(MouselessCursorMoveHook):
            raise HookNotActive("Mouseless cursor")

        hook = self._active_hooks.pop(MouselessCursorMoveHook)
        await hook.unhook()

        del self._base_addrs["mouse_position"]

    # TODO: 2.0 switch this to a helper object like movement teleport and quest
    async def write_mouse_position(self, x: int, y: int):
        """
        Write mouse position to memory

        Args:
            x: x position of mouse
            y: y position of mouse
        """
        addr = self._base_addrs.get("mouse_position")
        if addr is None:
            raise HookNotActive("Mouseless cursor")

        packed_position = struct.pack("<ii", x, y)

        await self.write_bytes(addr, packed_position)

    async def activate_chat_hook(
        self, *, wait_for_ready: bool = True, timeout: float = None
    ):
        """Activate the chat hook to capture incoming directed chat messages.

        The hook fires on every incoming MSG_DirectedChat, extracting the
        sender's GID and message text to persistent export buffers.

        Keyword Args:
            wait_for_ready: Wait for the first message to arrive
            timeout: How long to wait (None for no timeout)
        """
        if self._check_if_hook_active(ChatHook):
            raise HookAlreadyActivated("Chat")

        await self._check_for_autobot()

        chat_hook = ChatHook(self)
        await chat_hook.hook()

        self._active_hooks[ChatHook] = chat_hook
        self._base_addrs["chat_owner"] = chat_hook.chat_owner_addr
        self._base_addrs["recv_source_gid"] = chat_hook.recv_source_gid
        self._base_addrs["recv_message_buf"] = chat_hook.recv_message_buf
        self._base_addrs["recv_message_len"] = chat_hook.recv_message_len
        self._base_addrs["recv_counter"] = chat_hook.recv_counter

        if wait_for_ready:
            await self._wait_for_value(chat_hook.recv_counter, timeout)

    async def deactivate_chat_hook(self):
        """Deactivate the chat hook."""
        if not self._check_if_hook_active(ChatHook):
            raise HookNotActive("Chat")

        hook = self._active_hooks.pop(ChatHook)
        await hook.unhook()

        del self._base_addrs["chat_owner"]
        del self._base_addrs["recv_source_gid"]
        del self._base_addrs["recv_message_buf"]
        del self._base_addrs["recv_message_len"]
        del self._base_addrs["recv_counter"]

    async def read_chat_owner_base(self) -> int:
        """Read the chat owner (chat module) base address.

        Returns:
            The chat module base address
        """
        return await self._read_hook_base_addr("chat_owner", "Chat")

    async def activate_chat_send_hook(self):
        """Activate the chat send hook on the main game loop.

        This hooks the game's main loop so that send_msg() executes
        on the main thread where chat operations are safe.
        """
        if self._check_if_hook_active(ChatSendHook):
            raise HookAlreadyActivated("Chat send")

        await self._check_for_autobot()

        hook = ChatSendHook(self)
        await hook.hook()

        self._active_hooks[ChatSendHook] = hook
        self._base_addrs["send_trigger"] = hook.send_trigger
        self._base_addrs["send_struct"] = hook.send_struct
        self._base_addrs["buddy_trigger"] = hook.buddy_trigger
        self._base_addrs["buddy_obj"] = hook.buddy_obj

    async def deactivate_chat_send_hook(self):
        """Deactivate the chat send hook."""
        if not self._check_if_hook_active(ChatSendHook):
            raise HookNotActive("Chat send")

        hook = self._active_hooks.pop(ChatSendHook)
        await hook.unhook()

        del self._base_addrs["send_trigger"]
        del self._base_addrs["send_struct"]
        del self._base_addrs["buddy_trigger"]
        del self._base_addrs["buddy_obj"]
