"""Window tiling presets (1x Focus / 2x Split / 4x Grid) for game clients."""
from __future__ import annotations

import sys
from typing import NamedTuple

PRESETS = ("focus", "split", "grid")


class Rect(NamedTuple):
    x: int
    y: int
    w: int
    h: int


def compute_tiles(preset: str, work: Rect, count: int) -> list[Rect]:
    """Rects for ``count`` windows inside ``work``. Extra windows beyond the preset's
    capacity are stacked on the last tile. focus=1 full, split=2 side-by-side, grid=2x2."""
    preset = preset.lower()
    if count <= 0:
        return []
    x, y, w, h = work
    if preset == "focus":
        tiles = [Rect(x, y, w, h)]
    elif preset == "split":
        hw = w // 2
        tiles = [Rect(x, y, hw, h), Rect(x + hw, y, w - hw, h)]
    elif preset == "grid":
        hw, hh = w // 2, h // 2
        tiles = [Rect(x, y, hw, hh), Rect(x + hw, y, w - hw, hh),
                 Rect(x, y + hh, hw, h - hh), Rect(x + hw, y + hh, w - hw, h - hh)]
    else:
        raise ValueError(f"unknown tiling preset: {preset!r} (expected one of {PRESETS})")
    return [tiles[min(i, len(tiles) - 1)] for i in range(count)]


def monitor_work_areas() -> list[Rect]:
    """Work areas (excluding taskbar) of all monitors, primary first."""
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    found: list[tuple[int, Rect]] = []
    MONITORENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HMONITOR, wintypes.HDC,
                                         ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def cb(hmon, _hdc, _rect, _lp):
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(mi)
        if ctypes.windll.user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            r = mi.rcWork
            found.append((mi.dwFlags & 1, Rect(r.left, r.top, r.right - r.left, r.bottom - r.top)))
        return 1

    ctypes.windll.user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(cb), 0)
    found.sort(key=lambda t: -t[0])  # MONITORINFOF_PRIMARY first
    return [r for _, r in found]
