"""Mouseless clicks (MouselessCursorMoveHook) with safety guards (v1.2.2).

Bug fixed: fleeing / re-entering the same dungeon could leave the combat nodes (Focus, Pass, Flee, cards) in the UI
tree hidden, with a rectangle collapsed to (0, 0, 0, 0): their centre is the top-left corner of the game window,
where the Crown Shop button is. Clicking it opened the Crown Shop and, with the hook still active, the real mouse was
frozen in the game. Now:
  * a UI node is clicked only when it and every ancestor are visible, the client is not loading and its scaled
    rectangle is a real one (both sides > MIN_SIDE px, not at (0, 0)) whose centre is outside the Crown Shop corner
    (unless the node itself is the Crown Shop, by name);
  * every click / mouse move runs inside try / finally: the button-up is always sent, the hook use is counted
    (`_busy`) and an exception releases the hook;
  * the managed reference count never goes below 0 and `reset()` brings it back to 0 and deactivates the hook (zone
    change, loading, exception, runner stop, Crown Shop open);
  * a watchdog deactivates the hook when it stays active IDLE_RELEASE_S without a click in progress; the next click
    activates it again by itself, so long `async with mouse_handler:` blocks keep working;
  * a visible Crown Shop window releases the hook at once and refuses clicks (`CrownShopOpen`); runners check
    `runner_paused(client)` and wait instead of clicking in a loop.
`UnsafeClick` is a ValueError: callers that already handled "window not found" treat a refused click the same way."""
from __future__ import annotations

import asyncio
import ctypes
import ctypes.wintypes
import re
import time
from typing import Optional

from loguru import logger

from src import erebus_core
from src.erebus_core import user32
from src.erebus_core.memory.hooks import MouselessCursorMoveHook

MIN_SIDE = 4                              # px: a scaled rectangle this thin is not a clickable control
CROWN_SHOP_BOX = (0, 0, 115, 100)         # client px at UI scale 1.0: the Crown Shop button, top-left corner
CROWN_RX = re.compile(r"crown", re.I)     # node names of the Crown Shop button / window
CROWN_WINDOW_MIN = (300, 200)             # a visible 'crown' window at least this big = the shop is open
CROWN_CHECK_TTL_S = 0.5
IDLE_RELEASE_S = 1.5                      # watchdog: hook active this long with no click in progress -> released
WATCHDOG_TICK_S = 0.25
LOG_PERIOD_S = 10.0

WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_RBUTTONDOWN = 0x200, 0x201, 0x204


class UnsafeClick(ValueError):
    """A click refused by the guards (hidden / degenerate / Crown Shop corner / loading)."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class CrownShopOpen(UnsafeClick):
    """The Crown Shop window is open: the mouseless hook was released, nothing is clicked."""


def crown_box(ui_scale: float = 1.0) -> tuple[int, int, int, int]:
    """The protected Crown Shop corner in client px. It only grows with the UI scale, never shrinks: on the first
    battle tick the UI scale can still read low / stale (e.g. 0.5 -> a 57 x 50 box let a click at (80, 70) through
    while the real button still covered it)."""
    s = ui_scale if isinstance(ui_scale, (int, float)) and not isinstance(ui_scale, bool) and 0.25 <= ui_scale <= 4 else 1.0
    s = max(1.0, s)
    x1, y1, x2, y2 = CROWN_SHOP_BOX
    return int(x1 * s), int(y1 * s), int(x2 * s), int(y2 * s)


def point_problem(x: int, y: int, ui_scale: float = 1.0, *, allow_crown: bool = False) -> Optional[str]:
    """Why a click at client (x, y) is unsafe, or None."""
    if x < 0 or y < 0:
        return f"point ({x}, {y}) outside the client area"
    if (x, y) == (0, 0):
        return "point (0, 0): collapsed rectangle"
    if not allow_crown:
        bx1, by1, bx2, by2 = crown_box(ui_scale)
        if bx1 <= x < bx2 and by1 <= y < by2:
            return f"point ({x}, {y}) on the Crown Shop button"
    return None


def rect_problem(rect, ui_scale: float = 1.0, *, allow_crown: bool = False) -> Optional[str]:
    """Why clicking the centre of a scaled rectangle is unsafe, or None."""
    try:
        x1, y1, x2, y2 = int(rect.x1), int(rect.y1), int(rect.x2), int(rect.y2)
    except Exception:
        return "unreadable rectangle"
    w, h = x2 - x1, y2 - y1
    if w <= MIN_SIDE or h <= MIN_SIDE:
        return f"degenerate rectangle ({x1}, {y1}, {x2}, {y2})"
    return point_problem(x1 + w // 2, y1 + h // 2, ui_scale, allow_crown=allow_crown)


async def runner_paused(client) -> bool:
    """For runners (Combat, Sigil, Questing, Dialogue): True while the Crown Shop is open on `client` (the mouseless
    hook is released then). Never raises; a client without a mouse handler is never paused."""
    mh = getattr(client, "mouse_handler", None)
    if mh is None or not hasattr(mh, "crown_shop_open"):
        return False
    try:
        if await mh.crown_shop_open():
            await mh.reset("Crown Shop open")
            return True
    except Exception:
        return False
    return False


async def _visible(window) -> bool:
    from src.erebus_core.memory.resolve import effective_visible
    try:
        return bool(await effective_visible(window))
    except Exception:
        return False


class MouseHandler:
    """
    Handles clicking/moving the mouse position
    """

    def __init__(self, client: "src.erebus_core.Client"):
        self.client = client
        self.click_lock = None
        self.click_predelay = 0.02
        self._ref_lock = None             # activate / deactivate transitions (lazy: no loop in __init__)
        self._ref_count = 0               # managed users (`async with mouse_handler:`)
        self._busy = 0                    # clicks / moves in progress
        self._last_use = 0.0
        self._zone: Optional[str] = None  # zone when the hook was activated
        self._watchdog_task: Optional[asyncio.Task] = None
        self._crown = (0.0, False)        # (checked at, open)
        self._logged: dict[str, float] = {}
        # Make our app dpi aware so scaling works for free
        ctypes.windll.shcore.SetProcessDpiAwareness(2)

    # ------------------------------------------------------------------ hook state
    def _lock(self) -> asyncio.Lock:
        if self._ref_lock is None:
            self._ref_lock = asyncio.Lock()
        return self._ref_lock

    def hook_active(self) -> bool:
        try:
            return bool(self.client.hook_handler._check_if_hook_active(MouselessCursorMoveHook))
        except Exception:
            return False

    def _log(self, key: str, msg: str, level: str = "warning"):
        now = time.monotonic()
        if now - self._logged.get(key, -1e9) >= LOG_PERIOD_S:
            self._logged[key] = now
            getattr(logger, level)(f"[mouseless] {getattr(self.client, 'title', '?')}: {msg}")

    async def _read_zone(self) -> Optional[str]:
        reader = getattr(self.client, "zone_name", None)
        if reader is None:
            return None
        try:
            return await reader()
        except Exception:
            return None

    async def __aenter__(self):
        async with self._lock():
            if not self.hook_active():
                await self._activate_mouseless()
            self._ref_count += 1
            self._last_use = time.monotonic()

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        async with self._lock():
            self._ref_count = max(0, self._ref_count - 1)
            if self._ref_count == 0 and self._busy == 0 and self.hook_active():
                await self._safe_deactivate("released")

    async def _activate_mouseless(self):
        await self.client.hook_handler.activate_mouseless_cursor_hook()
        self._last_use = time.monotonic()
        self._zone = await self._read_zone()
        self._start_watchdog()

    async def _deactivate_mouseless(self):
        await self.client.hook_handler.deactivate_mouseless_cursor_hook()

    async def _safe_deactivate(self, reason: str):
        try:
            await self._deactivate_mouseless()
        except Exception as e:
            self._log("deactivate", f"deactivate failed ({reason}): {e!r}")

    async def _ensure_active(self):
        if not self.hook_active():
            async with self._lock():
                if not self.hook_active():
                    await self._activate_mouseless()

    async def reset(self, reason: str = "") -> bool:
        """Reference count back to 0 and the hook released (zone change, loading, exception, runner stop, Crown Shop).
        Returns True when the hook was active. A click in progress finishes first (it holds the click lock)."""
        self._ref_count = 0
        if not self.hook_active():
            return False
        async with self._lock():
            if self.hook_active():
                await self._safe_deactivate(reason)
                self._log(f"reset:{reason}", f"mouseless released ({reason or 'reset'})", "info")
                return True
        return False

    async def activate_mouseless(self):
        """
        Activates the mouseless hook (unmanaged; tolerant: already active is fine)
        """
        await self._ensure_active()

    async def deactivate_mouseless(self):
        """
        Deactivates the mouseless hook (unmanaged); kept while a managed user or a click still needs it
        """
        async with self._lock():
            if self._ref_count == 0 and self._busy == 0 and self.hook_active():
                await self._safe_deactivate("unmanaged deactivate")

    # ------------------------------------------------------------------ watchdog
    def _start_watchdog(self):
        if self._watchdog_task is not None and not self._watchdog_task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._watchdog_task = loop.create_task(self._watchdog())

    async def _environment_problem(self) -> Optional[str]:
        """'Crown Shop open' / 'loading' / 'zone change' / None. Never raises."""
        try:
            if await self.crown_shop_open():
                return "Crown Shop open"
        except Exception:
            pass
        loading = getattr(self.client, "is_loading", None)
        if loading is not None:
            try:
                if await loading():
                    return "loading"
            except Exception:
                pass
        zone = await self._read_zone()
        if zone is not None and self._zone is not None and zone != self._zone:
            return "zone change"
        return None

    async def watchdog_tick(self) -> Optional[str]:
        """One watchdog step: the reason the hook was released, or None."""
        if not self.hook_active() or self._busy:
            return None
        reason = None
        if time.monotonic() - self._last_use >= IDLE_RELEASE_S:
            reason = "idle"
        else:
            reason = await self._environment_problem()
        if reason and not self._busy:
            await self.reset(reason)
            if reason == "zone change":
                self._zone = await self._read_zone()
            return reason
        return None

    async def _watchdog(self):
        try:
            while self.hook_active():
                await asyncio.sleep(WATCHDOG_TICK_S)
                await self.watchdog_tick()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self._log("watchdog", f"watchdog error, releasing: {e!r}")
            await self.reset("watchdog error")

    # ------------------------------------------------------------------ Crown Shop
    async def crown_shop_open(self) -> bool:
        """True when a big visible window named like the Crown Shop is open (root children and one level below;
        cached CROWN_CHECK_TTL_S). Never raises."""
        now = time.monotonic()
        at, cached = self._crown
        if now - at < CROWN_CHECK_TTL_S:
            return cached
        found = False
        root = getattr(self.client, "root_window", None)
        try:
            level = list(await root.children()) if root is not None else []
            for depth in range(2):
                nxt = []
                for w in level:
                    try:
                        name = await w.name()
                    except Exception:
                        continue
                    if name and CROWN_RX.search(name) and await w.is_visible():
                        r = await w.window_rectangle()
                        if r.x2 - r.x1 >= CROWN_WINDOW_MIN[0] and r.y2 - r.y1 >= CROWN_WINDOW_MIN[1]:
                            found = True
                            break
                    if depth == 0:
                        try:
                            nxt.extend(await w.children())
                        except Exception:
                            pass
                if found:
                    break
                level = nxt
        except Exception:
            found = False
        if found and not cached:
            self._log("crown", "Crown Shop window open: mouseless released, runners paused until it is closed")
        self._crown = (time.monotonic(), found)
        return found

    # ------------------------------------------------------------------ guards
    async def _ui_scale(self) -> float:
        try:
            return float(await self.client.render_context.ui_scale())
        except Exception:
            return 1.0

    async def _check_state(self):
        """Refuse every click while the Crown Shop is open or the client is loading; a zone change resets the count.
        A click from the Combat worker is refused while the Combat module is off (src.combat_optin)."""
        from src.combat_optin import click_block_reason
        owner = click_block_reason()
        if owner:
            raise UnsafeClick(owner)
        problem = await self._environment_problem()
        if problem == "Crown Shop open":
            await self.reset(problem)
            raise CrownShopOpen(problem)
        if problem == "loading":
            await self.reset(problem)
            raise UnsafeClick(problem)
        if problem == "zone change":
            await self.reset(problem)
            self._zone = await self._read_zone()

    async def _safe_center(self, window, *, allow_crown_shop: bool = False) -> tuple[int, int]:
        try:
            name = await window.name()
        except Exception:
            name = ""
        explicit = allow_crown_shop or bool(name and CROWN_RX.search(name))
        if not await _visible(window):
            raise UnsafeClick(f"{name or 'window'}: hidden (node or an ancestor)")
        try:
            rect = await window.scale_to_client()
        except Exception as e:
            raise UnsafeClick(f"{name or 'window'}: rectangle unreadable ({e!r})")
        problem = rect_problem(rect, await self._ui_scale(), allow_crown=explicit)
        if problem:
            raise UnsafeClick(f"{name or 'window'}: {problem}")
        return rect.center()

    def _refused(self, e: UnsafeClick):
        self._log(f"refused:{type(e).__name__}:{e.reason[:40]}", f"click refused: {e.reason}")

    # ------------------------------------------------------------------ public API
    async def set_mouse_position_to_window(
        self, window: "src.erebus_core.memory.window.DynamicWindow", **kwargs
    ):
        """
        Set the mouse position to a window (hover); a hidden / degenerate window is skipped, never hovered at (0, 0)
        kwargs are passed to set_mouse_position
        """
        try:
            center = await self._safe_center(window, allow_crown_shop=kwargs.pop("allow_crown_shop", False))
        except UnsafeClick as e:
            self._log(f"hover:{e.reason[:40]}", f"hover skipped: {e.reason}", "debug")
            return None
        return await self.set_mouse_position(*center, **kwargs)

    async def click_window(
        self, window: "src.erebus_core.memory.window.DynamicWindow", *, allow_crown_shop: bool = False, **kwargs
    ):
        """
        Click a window (only when it is really clickable, see the module doc)
        kwargs are passed to .click

        Raises:
            UnsafeClick (a ValueError) / CrownShopOpen: the click was refused
        """
        try:
            await self._check_state()
            center = await self._safe_center(window, allow_crown_shop=allow_crown_shop)
        except UnsafeClick as e:
            self._refused(e)
            raise
        await self._click(*center, **kwargs)

    async def click_window_with_name(self, name: str, **kwargs):
        """
        Click a window with a name; with several matches the only visible one is used

        Raises:
            ValueError: If no or too many windows where found (UnsafeClick if none is visible)
        """
        possible_window = await self.client.root_window.get_windows_with_name(name)

        if not possible_window:
            raise ValueError(f"Window with name {name} not found.")

        if len(possible_window) > 1:
            visible = [w for w in possible_window if await _visible(w)]
            if not visible:
                e = UnsafeClick(f"{name}: {len(possible_window)} windows, none visible")
                self._refused(e)
                raise e
            if len(visible) > 1:
                raise ValueError(f"Multiple windows with name {name}.")
            possible_window = visible

        await self.click_window(possible_window[0], **kwargs)

    async def click(
        self,
        x: int,
        y: int,
        *,
        right_click: bool = False,
        sleep_duration: float = 0.0,
        use_post: bool = False,
        allow_crown_shop: bool = False,
    ):
        """
        Send a click to a certain x and y (client coordinates); refused on the Crown Shop corner, at (0, 0), while
        loading or while the Crown Shop is open
        """
        try:
            await self._check_state()
            problem = point_problem(int(x), int(y), await self._ui_scale(), allow_crown=allow_crown_shop)
            if problem:
                raise UnsafeClick(problem)
        except UnsafeClick as e:
            self._refused(e)
            raise
        await self._click(x, y, right_click=right_click, sleep_duration=sleep_duration, use_post=use_post)

    async def _click(self, x: int, y: int, *, right_click: bool = False, sleep_duration: float = 0.0,
                     use_post: bool = False):
        button_down_message = WM_RBUTTONDOWN if right_click else WM_LBUTTONDOWN
        send_method = user32.PostMessageW if use_post else user32.SendMessageW

        # so MouseHandler can be inited in sync funcs like other __init__s
        if self.click_lock is None:
            self.click_lock = asyncio.Lock()

        # prevent multiple clicks from happening at the same time
        async with self.click_lock:
            self._busy += 1
            down, ok = False, False
            try:
                await self._ensure_active()
                await self._move(x, y)
                await asyncio.sleep(self.click_predelay)
                down = True                                    # set first: a failing send may still have pressed it
                self._send(send_method, button_down_message, 1, 0)
                if sleep_duration > 0:
                    await asyncio.sleep(sleep_duration)
                ok = True
            finally:
                try:
                    if down:                                   # never leave the button pressed in the game
                        self._send(send_method, button_down_message + 1, 0, 0)
                    if self.hook_active():                     # move the mouse outside of the client area
                        await self._move(-100, -100)
                except Exception as e:
                    ok = False
                    self._log("cleanup", f"click cleanup failed: {e!r}")
                finally:
                    self._busy = max(0, self._busy - 1)
                    self._last_use = time.monotonic()
                    if not ok:
                        await self.reset("exception during click")

    async def set_mouse_position(
        self,
        x: int,
        y: int,
        *,
        convert_from_client: bool = True,
        use_post: bool = False,
    ):
        """
        Set's the mouse position to a certain x y relative to the
        top left corner of the client (activates the hook when the watchdog released it); skipped for the Combat
        worker while the Combat module is off
        """
        from src.combat_optin import click_block_reason
        owner = click_block_reason()
        if owner:
            self._log(f"move:{owner}", f"mouse move skipped: {owner}", "debug")
            return None
        self._busy += 1
        ok = False
        try:
            await self._ensure_active()
            res = await self._move(x, y, convert_from_client=convert_from_client, use_post=use_post)
            ok = True
            return res
        finally:
            self._busy = max(0, self._busy - 1)
            self._last_use = time.monotonic()
            if not ok:
                await self.reset("exception during mouse move")

    # ------------------------------------------------------------------ low level (patched in tests)
    def _send(self, method, message: int, wparam: int, lparam: int):
        return method(self.client.window_handle, message, wparam, lparam)

    def _to_screen(self, x: int, y: int) -> tuple[int, int]:
        point = ctypes.wintypes.tagPOINT(x, y)
        # https://docs.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-clienttoscreen
        if user32.ClientToScreen(self.client.window_handle, ctypes.byref(point)) == 0:
            raise RuntimeError("Client to screen conversion failed")
        return point.x, point.y

    async def _move(self, x: int, y: int, *, convert_from_client: bool = True, use_post: bool = False):
        send_method = user32.PostMessageW if use_post else user32.SendMessageW
        if convert_from_client:
            x, y = self._to_screen(x, y)
        res = await self.client.hook_handler.write_mouse_position(x, y)
        # position doesn't matter here; sending mouse move so that items are highlighted
        self._send(send_method, WM_MOUSEMOVE, 0, 0)
        return res
