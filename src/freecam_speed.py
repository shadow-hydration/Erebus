"""Freecam speed via the mouse wheel (Minecraft-spectator style).

Pure pieces (`scale_speed`, `should_handle`, `FreecamSpeed`) + `WheelHook`, a low-level mouse hook that only exists while
the freecam is on and the option is enabled. The hook callback does O(1) work (decode + hand over to `post`); the real
work runs on the main asyncio loop. The hook never swallows input (always CallNextHookEx).

Backends: `memory-offset` (primary, only when a verified f32 `SPEED_OFFSET` is set) and `software-delta` (default /
fallback, always available): a ~60 Hz loop reads the free camera position P and adds `(P - P_prev) * (mult - 1)`, so
both acceleration (>1x) and slow-down (<1x) work with the game's own movement keys."""
from __future__ import annotations

import sys
import threading

from loguru import logger

FACTOR = 1.2
SPEED_MIN, SPEED_MAX, SPEED_DEFAULT = 0.05, 20.0, 1.0
SETTING_KEY = "freecam_scroll_speed"
SPEED_OFFSET: int | None = None            # verified f32 offset inside the free camera controller (None = unresolved)
DELTA_HZ = 60.0
TP_THRESHOLD = 600.0                       # |delta| above this per tick = teleport / first frame -> ignored
BACKEND_OFFSET, BACKEND_DELTA = "memory-offset", "software-delta"


def active_backend() -> str:
    return BACKEND_OFFSET if SPEED_OFFSET is not None else BACKEND_DELTA


class DeltaScaler:
    """Pure software-delta math. `step(pos, mult)` -> new position to write, or None (nothing to write).

    `prev` is the position we expect the camera at after our last write; the next read minus `prev` is exactly what the
    game moved this tick."""

    def __init__(self, threshold: float = TP_THRESHOLD):
        self.threshold = float(threshold)
        self.prev: tuple | None = None

    def reset(self):
        self.prev = None

    def step(self, pos, mult: float):
        p = (float(pos[0]), float(pos[1]), float(pos[2]))
        prev, self.prev = self.prev, p
        if prev is None or abs(mult - 1.0) < 1e-9:
            return None
        d = (p[0] - prev[0], p[1] - prev[1], p[2] - prev[2])
        mag = (d[0] * d[0] + d[1] * d[1] + d[2] * d[2]) ** 0.5
        if mag == 0.0 or mag > self.threshold:          # idle, or a teleport / activation jump: resync only
            return None
        k = mult - 1.0
        new = (p[0] + d[0] * k, p[1] + d[1] * k, p[2] + d[2] * k)
        self.prev = new
        return new


async def run_software_delta(get_client, get_mult, is_on, hz: float = DELTA_HZ, scaler: DeltaScaler | None = None,
                             sleep=None):
    """Light ~60 Hz loop; runs until cancelled. `get_client()` -> client | None, `get_mult()` -> float, `is_on()` -> bool.
    Never raises (errors are logged at DEBUG and the loop keeps going)."""
    import asyncio
    sleep = sleep or asyncio.sleep
    sc = scaler or DeltaScaler()
    logger.info(f"[freecam] speed backend: {BACKEND_DELTA} ({hz:.0f} Hz)")
    cam, cam_client, last_err = None, None, ""
    try:
        while True:
            await sleep(1.0 / hz)
            try:
                c, m = get_client(), float(get_mult())
                if not is_on() or c is None or abs(m - 1.0) < 1e-9:
                    sc.reset()
                    cam = cam_client = None
                    continue
                if cam is None or c is not cam_client:
                    cam, cam_client = await c.game_client.free_camera_controller(), c
                    sc.reset()
                pos = await cam.position()
                new = sc.step((pos.x, pos.y, pos.z), m)
                if new is not None:
                    from src.erebus_core import XYZ
                    await cam.write_position(XYZ(*new))
            except asyncio.CancelledError:
                raise
            except Exception as e:
                cam = cam_client = None
                sc.reset()
                if repr(e) != last_err:
                    last_err = repr(e)
                    logger.debug(f"[freecam] software-delta tick failed: {e!r}")
    finally:
        logger.info(f"[freecam] speed backend stopped: {BACKEND_DELTA}")

WH_MOUSE_LL, WM_MOUSEWHEEL, WM_MBUTTONDOWN, WM_QUIT = 14, 0x020A, 0x0207, 0x0012
WHEEL, MIDDLE = "wheel", "middle"


def scale_speed(cur, notches: float, lo: float = SPEED_MIN, hi: float = SPEED_MAX) -> float:
    """cur * FACTOR**notches clamped to [lo, hi] (never <= 0). Bad input -> default."""
    try:
        x = float(cur)
    except (TypeError, ValueError):
        x = SPEED_DEFAULT
    if not x == x or x <= 0:
        x = SPEED_DEFAULT
    return min(max(x * FACTOR ** notches, lo), hi)


def should_handle(*, enabled: bool, freecam_on: bool, wizard_foreground: bool) -> bool:
    return bool(enabled and freecam_on and wizard_foreground)


def wheel_notches(mouse_data: int) -> float:
    """MSLLHOOKSTRUCT.mouseData high word (signed 16 bit) / WHEEL_DELTA(120)."""
    d = (int(mouse_data) >> 16) & 0xFFFF
    return (d - 0x10000 if d & 0x8000 else d) / 120.0


class FreecamSpeed:
    """Speed state. `handle(kind, notches)` is called on the main loop; returns the new value or None if ignored."""

    def __init__(self, *, enabled=lambda: True, freecam_on=lambda: False, wizard_foreground=lambda: False,
                 on_change=lambda v: None):
        self.value = SPEED_DEFAULT
        self._enabled, self._on, self._fg, self._changed = enabled, freecam_on, wizard_foreground, on_change

    def handle(self, kind: str, notches: float = 0.0):
        if not should_handle(enabled=self._enabled(), freecam_on=self._on(), wizard_foreground=self._fg()):
            return None
        if kind == MIDDLE:
            new = SPEED_DEFAULT
        elif kind == WHEEL and notches:
            new = scale_speed(self.value, notches)
        else:
            return None
        if new != self.value:
            logger.info(f"[freecam] speed {self.value:.2f}x -> {new:.2f}x ({kind})")
            self.value = new
            self._changed(new)
        return new

    def reset(self):
        if self.value != SPEED_DEFAULT:
            logger.debug(f"[freecam] speed {self.value:.2f}x -> {SPEED_DEFAULT:.2f}x (reset)")
        self.value = SPEED_DEFAULT
        self._changed(self.value)


async def write_speed(client, value: float) -> bool:
    """memory-offset backend; False (no-op) while no verified offset exists -> software-delta does the work."""
    if SPEED_OFFSET is None:
        return False
    try:
        from src.erebus_core.memory.memory_object import Primitive
        free = await client.game_client.free_camera_controller()
        await free.write_value_to_offset(SPEED_OFFSET, float(value), Primitive.float32)
        return True
    except Exception as e:
        logger.debug(f"[freecam] speed write failed: {e!r}")
        return False


class Win32MouseHook:
    """WH_MOUSE_LL on a dedicated thread. install()/pump()/quit()/uninstall() all run on that thread except quit()."""

    def __init__(self):
        self._h = None
        self._tid = 0
        self._proc = None

    def install(self, cb) -> bool:
        import ctypes
        from ctypes import wintypes as w
        u, k = ctypes.windll.user32, ctypes.windll.kernel32
        proc_t = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, w.WPARAM, w.LPARAM)

        class MSLL(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long), ("mouseData", w.DWORD), ("flags", w.DWORD),
                        ("time", w.DWORD), ("extra", ctypes.c_size_t)]

        u.CallNextHookEx.argtypes = [w.HHOOK, ctypes.c_int, w.WPARAM, w.LPARAM]
        u.CallNextHookEx.restype = ctypes.c_ssize_t
        u.SetWindowsHookExW.argtypes = [ctypes.c_int, proc_t, w.HINSTANCE, w.DWORD]
        u.SetWindowsHookExW.restype = w.HHOOK
        k.GetModuleHandleW.argtypes = [w.LPCWSTR]
        k.GetModuleHandleW.restype = w.HMODULE
        u.UnhookWindowsHookEx.argtypes = [w.HHOOK]
        u.PostThreadMessageW.argtypes = [w.DWORD, w.UINT, w.WPARAM, w.LPARAM]
        self._u = u

        def _proc(n, wp, lp):
            try:
                if n >= 0:
                    if wp == WM_MOUSEWHEEL:
                        cb(WHEEL, wheel_notches(ctypes.cast(lp, ctypes.POINTER(MSLL)).contents.mouseData))
                    elif wp == WM_MBUTTONDOWN:
                        cb(MIDDLE, 0.0)
            except Exception:
                pass
            return u.CallNextHookEx(None, n, wp, lp)

        self._proc = proc_t(_proc)                                  # keep alive
        self._tid = k.GetCurrentThreadId()
        self._h = u.SetWindowsHookExW(WH_MOUSE_LL, self._proc, k.GetModuleHandleW(None), 0)
        return bool(self._h)

    def pump(self):
        import ctypes
        from ctypes import wintypes as w
        msg = w.MSG()
        while self._u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass

    def quit(self):
        if self._tid:
            self._u.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)

    def uninstall(self):
        if self._h:
            self._u.UnhookWindowsHookEx(self._h)
            self._h = None


class WheelHook:
    """Idempotent start/stop around a backend; `post(kind, notches)` is called ON THE HOOK THREAD and must only hand
    the event to the main loop (e.g. loop.call_soon_threadsafe)."""

    def __init__(self, post, backend_factory=Win32MouseHook):
        self._post, self._factory = post, backend_factory
        self._thread: threading.Thread | None = None
        self._backend = None
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> bool:
        with self._lock:
            if self.running:
                return True
            if self._factory is Win32MouseHook and sys.platform != "win32":
                return False
            logger.info("[freecam] mouse wheel listener starting")
            ready, ok = threading.Event(), []
            backend = self._backend = self._factory()

            def run():
                try:
                    ok.append(bool(backend.install(self._post)))
                except Exception:
                    ok.append(False)
                ready.set()
                try:
                    if ok[0]:
                        backend.pump()
                finally:
                    try:
                        backend.uninstall()
                    except Exception:
                        pass

            self._thread = threading.Thread(target=run, name="freecam-wheel-hook", daemon=True)
            self._thread.start()
            ready.wait(2.0)
            if not (ok and ok[0]):
                self._thread.join(1.0)
                self._thread = self._backend = None
                logger.warning("[freecam] mouse wheel hook could not be installed")
                return False
            return True

    def stop(self):
        with self._lock:
            t, b = self._thread, self._backend
            self._thread = self._backend = None
        if t is None:
            return
        logger.info("[freecam] mouse wheel listener stopped")
        try:
            b.quit()
        except Exception:
            pass
        t.join(2.0)
