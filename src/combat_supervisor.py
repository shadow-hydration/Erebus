"""Supervised per-client combat worker: never dies silently, logs every battle and every (throttled) error."""
from __future__ import annotations

import asyncio
import time

from loguru import logger

REPEAT_LOG_PERIOD = 30.0


async def _paused(client) -> bool:
    if getattr(client, "mouse_handler", None) is None:
        return False
    from src.erebus_core.mouse_handler import runner_paused
    return await runner_paused(client)


async def supervise_combat(client, is_target, is_frozen, make_battle, poll: float = 1.0, retry: float = 2.0, stop_after=None):
    """Loop forever (or until `stop_after()` is true, for tests): when `client` is a target and in battle, run
    `make_battle(client).handle_combat()`. Any exception is logged with its traceback and the worker restarts."""
    last_sig, last_t, repeats = None, 0.0, 0
    first = True                                   # a client already in battle when Combat is switched on starts at once
    while stop_after is None or not stop_after():
        try:
            if not first:
                await asyncio.sleep(poll)
            first = False
            if not is_target(client) or is_frozen():
                continue
            if await _paused(client):                  # v1.2.2: Crown Shop open: hook released, wait instead of clicking
                continue
            if not await client.in_battle():
                continue
            try:
                phase = (await client.duel.duel_phase()).name
            except Exception:
                phase = "?"
            try:
                duel = f"0x{await client.duel.read_base_address():X}"
            except Exception:
                duel = "?"
            logger.info(f"[combat] {client.title}: battle started (duel={duel}, phase={phase})")
            await make_battle(client).handle_combat()
            logger.info(f"[combat] {client.title}: battle ended")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            sig, now = (type(e).__name__, str(e)[:80]), time.monotonic()
            repeats = repeats + 1 if sig == last_sig else 0
            if sig != last_sig or now - last_t > REPEAT_LOG_PERIOD:
                logger.exception(f"[combat] {client.title}: error in combat loop (repeat {repeats}): {e!r}")
                last_t = now
            last_sig = sig
            await asyncio.sleep(retry)
