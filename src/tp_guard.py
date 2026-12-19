"""Teleport guards: no "TP spam a vuoto" (v1.2.5 fix).

The pattern seen in older bot forks: a teleport whose target has no contact / no reachable position is retried by a loop
(questing, a bot line in a loop, a held hotkey) with no limit, so the client keeps clicking the friend list or
teleporting to nowhere. Here:
  * `xyz_problem` validates a raw XYZ before it is written (missing, non-finite, absurdly far, or the (0, 0, 0) that a
    client without a quest target reports);
  * `friend_teleport` wraps the friend-list teleport: at most `attempts` tries with a short backoff, no retry when it
    cannot succeed (no friends online, friend not in the list, click refused by the guards, bad arguments), a time
    limit per try, and after a failure a growing cooldown for that client + target, so a caller in a loop gets one
    readable `TeleportFailed` instead of a new click storm.
`TeleportFailed` is a ValueError: callers that already handled the old ValueErrors keep working."""
from __future__ import annotations

import asyncio
import math
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional

from loguru import logger

MAX_COORD = 1_000_000.0           # wizard101 zones are a few 10k units across
ATTEMPTS = 3
BACKOFF_S = (1.0, 2.0)            # sleep before try 2, try 3
TRY_TIMEOUT_S = 30.0              # one friend-list teleport (opens the list, pages, confirms) never takes this long
COOLDOWN_S = (15.0, 30.0, 60.0, 120.0)   # after the 1st, 2nd, 3rd, 4th+ failed call for the same client + target

# errors that a retry cannot fix (message fragments of utils.teleport_to_friend_from_list)
_FINAL_FRAGMENTS = ("no friends online", "could not find friend", "must specify", "must both be defined",
                    "online friends list not found")


class TeleportFailed(ValueError):
    def __init__(self, message: str, *, attempts: int = 0, retry_in: float = 0.0):
        super().__init__(message)
        self.attempts, self.retry_in = attempts, retry_in


def xyz_problem(xyz) -> Optional[str]:
    """Why `xyz` is not a usable teleport target, or None."""
    if xyz is None:
        return "no target position"
    try:
        x, y, z = float(xyz.x), float(xyz.y), float(xyz.z)
    except Exception:
        return f"not a position: {xyz!r}"
    if not all(math.isfinite(v) for v in (x, y, z)):
        return f"invalid position ({x}, {y}, {z})"
    if max(abs(x), abs(y), abs(z)) > MAX_COORD:
        return f"position out of range ({x:.0f}, {y:.0f}, {z:.0f})"
    if x == 0.0 and y == 0.0 and z == 0.0:
        return "no target position (0, 0, 0)"
    return None


def check_xyz(xyz, who: str = "") -> bool:
    """True when `xyz` can be teleported to; otherwise logs why (once per call) and returns False."""
    problem = xyz_problem(xyz)
    if problem:
        logger.warning(f"[tp] {who + ': ' if who else ''}teleport skipped - {problem}")
        return False
    return True


def _is_final(e: BaseException) -> bool:
    from src.erebus_core.mouse_handler import UnsafeClick
    if isinstance(e, UnsafeClick):
        return True
    return isinstance(e, ValueError) and any(f in str(e).lower() for f in _FINAL_FRAGMENTS)


@dataclass
class _Fails:
    count: int = 0
    until: float = 0.0
    last: str = ""


@dataclass
class FriendTpGuard:
    attempts: int = ATTEMPTS
    backoff: tuple = BACKOFF_S
    timeout: float = TRY_TIMEOUT_S
    cooldown: tuple = COOLDOWN_S
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], Awaitable] = asyncio.sleep
    _fails: dict = field(default_factory=dict)

    def reset(self):
        self._fails.clear()

    def blocked_for(self, key) -> float:
        f = self._fails.get(key)
        return max(0.0, f.until - self.clock()) if f else 0.0

    async def run(self, key, who: str, target: str, do_tp: Callable[[], Awaitable]) -> int:
        """Run `do_tp` with the limits above; returns the try that succeeded, raises TeleportFailed."""
        wait = self.blocked_for(key)
        if wait > 0:
            f = self._fails[key]
            raise TeleportFailed(f"Friend TP {who} -> {target}: skipped, the last try failed ({f.last}); "
                                 f"next try in {wait:.0f}s", retry_in=wait)
        last = ""
        tries = 0
        for i in range(max(1, self.attempts)):
            tries = i + 1
            if i:
                await self.sleep(self.backoff[min(i - 1, len(self.backoff) - 1)])
            try:
                await asyncio.wait_for(do_tp(), self.timeout)
                if key in self._fails:
                    del self._fails[key]
                if i:
                    logger.info(f"[tp] Friend TP {who} -> {target}: ok at try {tries}")
                return tries
            except asyncio.CancelledError:
                raise
            except asyncio.TimeoutError:
                last = f"no answer in {self.timeout:.0f}s"
            except Exception as e:
                last = str(e) or type(e).__name__
                if _is_final(e):
                    logger.warning(f"[tp] Friend TP {who} -> {target}: {last} (not retried)")
                    break
            logger.warning(f"[tp] Friend TP {who} -> {target}: try {tries}/{self.attempts} failed - {last}")
        f = self._fails.setdefault(key, _Fails())
        f.count += 1
        f.last = last
        cd = self.cooldown[min(f.count - 1, len(self.cooldown) - 1)]
        f.until = self.clock() + cd
        raise TeleportFailed(f"Friend TP {who} -> {target} failed after {tries} tr{'y' if tries == 1 else 'ies'}: "
                             f"{last}. Not retried for {cd:.0f}s", attempts=tries, retry_in=cd)


GUARD = FriendTpGuard()


async def friend_teleport(client, *, name: str = None, icon_list: int = None, icon_index: int = None,
                          guard: FriendTpGuard = None, teleport=None) -> int:
    """Friend-list teleport of `client` with the guard (mouseless hook held for the whole try)."""
    from src.window_click import client_label
    g = guard or GUARD
    if teleport is None:
        from src.utils import teleport_to_friend_from_list as teleport
    if name is not None:
        name = str(name).strip()
        if not name:
            raise TeleportFailed(f"Friend TP {client_label(client)}: empty friend name")
    target = name if name else f"icon {icon_list}/{icon_index}"
    key = (getattr(client, "window_handle", id(client)), target.casefold())

    async def _do():
        async with client.mouse_handler:
            await teleport(client, name=name, icon_list=icon_list, icon_index=icon_index)

    return await g.run(key, client_label(client), target, _do)


# ---------------------------------------------------------------- v1.3.0: the Friend TP hotkey (Ctrl+8)
LEADER_ICON = (1, 50)           # the friend icon the old hotkey looked for (it had to be given to p1 by hand)
# a key press is a deliberate retry: short cooldown, so the 2nd press is not lost in the 15 s anti-loop window
HOTKEY_GUARD = FriendTpGuard(attempts=2, backoff=(1.0,), cooldown=(3.0,))


async def friend_tp_to_leader(client, leader_name: str = "", *, guard: FriendTpGuard = None, teleport=None) -> str:
    """Teleport `client` to p1 through its friends list: by p1's character name first (no special friend icon needed),
    then by friend icon 1/50 (the old convention). Returns how it was found; raises TeleportFailed with a readable
    reason that says what to check."""
    from src.window_click import client_label
    g = guard or HOTKEY_GUARD
    tried = []
    leader_name = (leader_name or "").strip()
    if leader_name:
        try:
            await friend_teleport(client, name=leader_name, guard=g, teleport=teleport)
            return "name"
        except TeleportFailed as e:
            tried.append(str(e))
            if "no friends online" in str(e).lower():
                raise TeleportFailed(f"Friend TP {client_label(client)}: its online friends list is empty - p1 must be "
                                     f"in {client_label(client)}'s friends list and online ({e})") from e
            if "could not find friend" not in str(e).lower():
                raise
    try:
        await friend_teleport(client, icon_list=LEADER_ICON[0], icon_index=LEADER_ICON[1], guard=g, teleport=teleport)
        return "icon"
    except TeleportFailed as e:
        hint = (f"p1 ({leader_name}) is not in its online friends list and no friend has icon "
                f"{LEADER_ICON[0]}/{LEADER_ICON[1]}" if leader_name else
                f"p1's name is unknown and no friend has icon {LEADER_ICON[0]}/{LEADER_ICON[1]}")
        if "no friends online" in str(e).lower():
            hint = "its online friends list is empty - p1 must be its friend and online"
        raise TeleportFailed(f"Friend TP {client_label(client)}: {hint} ({e})") from e
