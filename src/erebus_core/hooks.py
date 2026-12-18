"""Native x64 hook manager for Erebus.

Layers:
  * byte-level helpers - rel32 / abs64 jump encoding and decoding, site classification (clean / ours / foreign)
    used to keep every install idempotent and every restore verified;
  * `CodeCave` - executable memory allocated within +-2 GB of a target so a 5-byte `jmp rel32` can reach it;
  * `HookManager` - one per client: named, idempotent `ensure()` / `release()` of the Erebus hooks on top of the
    process-wide HookHandler (memory/handler.py), which owns the proven shellcode, the autobot code cave and the
    crash ledger (`autobot_dirty.json`: original bytes are persisted *before* any jump is written, so a crashed
    session is undone at the next start). `release_all()` restores in reverse install order; the handler's
    atexit hook restores whatever is still installed when the app exits.
"""
from __future__ import annotations

import asyncio
import struct
from dataclasses import dataclass, field
from typing import Callable, Optional

from loguru import logger

from . import win32

JMP_REL32 = 0xE9
JMP_REL32_LEN = 5
JMP_ABS64_LEN = 14                     # FF 25 00000000 <qword>
REL32_REACH = 0x7FFF0000               # keep a margin below 2 GB
ALLOC_GRANULARITY = 0x10000


# ------------------------------------------------------------------ jumps
def encode_jmp_rel32(src: int, dst: int, pad_to: int = JMP_REL32_LEN) -> bytes:
    rel = dst - (src + JMP_REL32_LEN)
    if not -0x80000000 <= rel <= 0x7FFFFFFF:
        raise ValueError(f"jmp {src:#x} -> {dst:#x} is out of rel32 range")
    return bytes([JMP_REL32]) + struct.pack("<i", rel) + b"\x90" * max(0, pad_to - JMP_REL32_LEN)


def encode_jmp_abs64(dst: int) -> bytes:
    return b"\xFF\x25\x00\x00\x00\x00" + struct.pack("<Q", dst)


def decode_jmp(code: bytes, site: int) -> Optional[int]:
    """Target of a jmp rel32 / jmp [rip+0] abs64 at `site`, None if `code` doesn't start with one."""
    if len(code) >= JMP_REL32_LEN and code[0] == JMP_REL32:
        return site + JMP_REL32_LEN + struct.unpack_from("<i", code, 1)[0]
    if len(code) >= JMP_ABS64_LEN and code[:6] == b"\xFF\x25\x00\x00\x00\x00":
        return struct.unpack_from("<Q", code, 6)[0]
    return None


def classify_site(current: bytes, original: Optional[bytes], site: int,
                  our_ranges: list[tuple[int, int]] = (), module_range: Optional[tuple[int, int]] = None) -> str:
    """'clean'   - bytes equal the known original (or no jump and nothing known)
       'ours'    - a jump into memory this manager owns (re-install is a no-op)
       'foreign' - a jump that leaves the module into memory we don't own (stale session / other tool)
       'modified'- not a jump, differs from the original."""
    if original is not None and current[:len(original)] == original:
        return "clean"
    target = decode_jmp(current, site)
    if target is None:
        return "clean" if original is None else "modified"
    if any(lo <= target < hi for lo, hi in our_ranges):
        return "ours"
    if module_range and module_range[0] <= target < module_range[1]:
        return "modified"            # in-module jump (e.g. the game's own code / an autobot cave of a live handler)
    return "foreign"


# ------------------------------------------------------------------ code cave
@dataclass
class CodeCave:
    """Executable allocation reachable by rel32 from `near`. Bump allocator, freed as a whole."""
    process: object
    near: int
    size: int = 0x1000
    base: int = 0
    used: int = 0
    _blocks: list = field(default_factory=list)

    def _candidates(self):
        start = max(0x10000, self.near - REL32_REACH) & ~(ALLOC_GRANULARITY - 1)
        end = self.near + REL32_REACH
        addr = start
        while addr < end:
            region = self.process.virtual_query(addr)
            if region.RegionSize <= 0:
                break
            if region.State == win32.MEM_FREE and region.RegionSize >= self.size:
                lo, hi = region.BaseAddress, region.BaseAddress + region.RegionSize
                if hi <= self.near:          # below the target: take the top of the region (closest)
                    cand = (hi - self.size) & ~(ALLOC_GRANULARITY - 1)
                else:                        # above / around: the first aligned address
                    cand = (max(lo, self.near) + ALLOC_GRANULARITY - 1) & ~(ALLOC_GRANULARITY - 1)
                if lo <= cand and cand + self.size <= hi:
                    yield cand
            addr = region.BaseAddress + region.RegionSize

    def open(self) -> int:
        if self.base:
            return self.base
        for cand in self._candidates():
            try:
                p = self.process.allocate(self.size, address=cand)
            except Exception:
                continue
            if p and abs(p - self.near) < REL32_REACH:
                self.base = p
                self._blocks.append(p)
                return p
            if p:
                self.process.free(p)
        raise MemoryError(f"no free executable memory within rel32 reach of {self.near:#x}")

    def take(self, n: int, align: int = 16) -> int:
        self.open()
        off = (self.used + align - 1) & ~(align - 1)
        if off + n > self.size:
            raise MemoryError("code cave exhausted")
        self.used = off + n
        return self.base + off

    def close(self) -> None:
        for p in self._blocks:
            try:
                self.process.free(p)
            except Exception:
                pass
        self._blocks.clear()
        self.base = self.used = 0


def write_code(process, address: int, data: bytes) -> None:
    """RWX -> write -> restore protection -> flush icache (Process.write_code when available)."""
    if hasattr(process, "write_code"):
        process.write_code(address, data)
        return
    old = process.protect(address, len(data), win32.PAGE_EXECUTE_READWRITE)
    try:
        process.write_bytes(address, data)
    finally:
        process.protect(address, len(data), old)


# ------------------------------------------------------------------ named hooks
@dataclass(frozen=True)
class HookSpec:
    name: str
    activate: str
    deactivate: str
    hook_class: str
    waits_for_value: bool = True


HOOKS: dict[str, HookSpec] = {s.name: s for s in (
    HookSpec("Player", "activate_player_hook", "deactivate_player_hook", "PlayerHook"),
    HookSpec("PlayerStat", "activate_player_stat_hook", "deactivate_player_stat_hook", "PlayerStatHook"),
    HookSpec("Quest", "activate_quest_hook", "deactivate_quest_hook", "QuestHook"),
    HookSpec("Client", "activate_client_hook", "deactivate_client_hook", "ClientHook"),
    HookSpec("RootWindow", "activate_root_window_hook", "deactivate_root_window_hook", "RootWindowHook"),
    HookSpec("RenderContext", "activate_render_context_hook", "deactivate_render_context_hook", "RenderContextHook"),
    HookSpec("MovementTeleport", "activate_movement_teleport_hook", "deactivate_movement_teleport_hook",
             "MovementTeleportHook"),
    HookSpec("DropsToggle", "activate_drops_toggle_hook", "deactivate_drops_toggle_hook", "DropsToggleHook", False),
    HookSpec("MouselessCursor", "activate_mouseless_cursor_hook", "deactivate_mouseless_cursor_hook",
             "MouselessCursorMoveHook", False),
)}
DEFAULT_SET = ("Player", "Quest", "PlayerStat", "Client", "RootWindow", "RenderContext", "MovementTeleport",
               "DropsToggle")


class HookManager:
    """Idempotent named hooks for one client on top of its HookHandler."""

    def __init__(self, hook_handler, hook_classes: Optional[dict] = None):
        self.handler = hook_handler
        self._classes = hook_classes
        self._order: list[str] = []
        self._lock = asyncio.Lock()
        self.errors: dict[str, str] = {}

    def _cls(self, spec: HookSpec):
        if self._classes is None:
            from .memory import hooks as H
            self._classes = {s.hook_class: getattr(H, s.hook_class) for s in HOOKS.values()}
        return self._classes[spec.hook_class]

    def is_active(self, name: str) -> bool:
        spec = HOOKS[name]
        return bool(self.handler._check_if_hook_active(self._cls(spec)))

    def status(self) -> dict[str, bool]:
        return {n: self.is_active(n) for n in HOOKS}

    async def ensure(self, name: str, *, wait_for_ready: bool = False, timeout: float | None = None) -> bool:
        """Install `name` unless it is already active. Returns True when it is active afterwards."""
        spec = HOOKS[name]
        async with self._lock:
            if self.is_active(name):
                if name not in self._order:
                    self._order.append(name)
                return True
            fn = getattr(self.handler, spec.activate)
            try:
                if spec.waits_for_value:
                    await fn(wait_for_ready=wait_for_ready, timeout=timeout)
                else:
                    await fn()
            except Exception as e:
                if type(e).__name__ == "HookAlreadyActivated":
                    pass
                else:
                    self.errors[name] = f"{type(e).__name__}: {e}"
                    logger.warning(f"[hooks] {name}: activation failed: {e}")
                    return False
            self.errors.pop(name, None)
            if name not in self._order:
                self._order.append(name)
            return self.is_active(name)

    async def ensure_all(self, names=DEFAULT_SET, **kw) -> dict[str, bool]:
        return {n: await self.ensure(n, **kw) for n in names}

    async def release(self, name: str) -> bool:
        spec = HOOKS[name]
        async with self._lock:
            if not self.is_active(name):
                if name in self._order:
                    self._order.remove(name)
                return True
            try:
                await getattr(self.handler, spec.deactivate)()
            except Exception as e:
                if type(e).__name__ != "HookNotActive":
                    self.errors[name] = f"{type(e).__name__}: {e}"
                    logger.warning(f"[hooks] {name}: restore failed: {e}")
                    return False
            if name in self._order:
                self._order.remove(name)
            return not self.is_active(name)

    async def release_all(self) -> dict[str, bool]:
        """Restore every hook in reverse install order; failures never stop the rest."""
        results = {}
        for name in list(reversed(self._order)) + [n for n in HOOKS if n not in self._order]:
            try:
                results[name] = await self.release(name)
            except Exception as e:                      # pragma: no cover - release() already guards
                results[name] = False
                logger.warning(f"[hooks] {name}: {e}")
        return results

    def health(self) -> dict:
        st = self.status()
        return {"active": [n for n, v in st.items() if v], "errors": dict(self.errors),
                "level": "FAIL" if self.errors else ("OK" if any(st.values()) else "WARN")}


def static_hook_sites(image) -> dict[str, dict]:
    """Offline check of the hook jump patterns on a PE image: {'Player': {'rva':..., 'status': 'unique'}, ...}.
    `missing`/`multiple` here means the hook would fail on that build: shown by the Engine Health dashboard."""
    from .errors import PatternFailed, PatternMultipleResults
    from .memory import hooks as H
    out = {}
    for spec in HOOKS.values():
        cls = getattr(H, spec.hook_class)
        pattern = getattr(cls, "pattern", None)
        module = getattr(cls, "module", "WizardGraphicalClient.exe")
        if not pattern or (module and module.lower() != "wizardgraphicalclient.exe"):
            out[spec.name] = {"rva": None, "status": "runtime"}      # resolved in user32 / at hook time
            continue
        try:
            out[spec.name] = {"rva": image.scan_unique(pattern), "status": "unique"}
        except PatternMultipleResults:
            out[spec.name] = {"rva": None, "status": "multiple"}
        except PatternFailed:
            out[spec.name] = {"rva": None, "status": "missing"}
    return out
