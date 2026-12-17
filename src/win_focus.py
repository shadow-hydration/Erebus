"""Bring a game window to the foreground (Windows). Safe: never raises, no-op for a dead/invalid handle."""
from __future__ import annotations

import sys

SW_RESTORE = 9


def focus_window(hwnd: int, api=None) -> bool:
    """Restore if minimised, then SetForegroundWindow (with the usual thread-attach trick when the OS refuses).
    `api` is a user32-like object (tests inject a fake)."""
    if not hwnd:
        return False
    try:
        u = api
        if u is None:
            if sys.platform != "win32":
                return False
            import ctypes
            u = ctypes.windll.user32
        if not u.IsWindow(hwnd):
            return False
        if u.IsIconic(hwnd):
            u.ShowWindow(hwnd, SW_RESTORE)
        if u.SetForegroundWindow(hwnd):
            return True
        fg = u.GetForegroundWindow()                                  # refused: attach to the current foreground thread
        cur = u.GetWindowThreadProcessId(fg, None) if fg else 0
        me = u.GetWindowThreadProcessId(hwnd, None)
        if cur and me and cur != me:
            u.AttachThreadInput(cur, me, True)
            try:
                u.BringWindowToTop(hwnd)
                return bool(u.SetForegroundWindow(hwnd))
            finally:
                u.AttachThreadInput(cur, me, False)
        return False
    except Exception:
        return False
