"""Native translucent backdrop of the main window for the Liquid Glass 3D theme (v1.1.2).

Only DwmSetWindowAttribute is used: no window-style, frame or WA_TranslucentBackground change, so the native frame,
resize and the always-on-top pin keep working exactly as with the classic theme.

  * Windows 11 22H2+ (build >= 22621): DWMWA_SYSTEMBACKDROP_TYPE (38) = Acrylic (3) or Mica (2)
  * Windows 11 21H2 (22000..22620):    undocumented DWMWA_MICA_EFFECT (1029) = 1 (Mica only)
  * Windows 10 / anything else / non-Windows / offscreen Qt: nothing is called -> "unsupported"
The backdrop shows in the window frame / title bar (the caption colour is reset to the system default so it is not
painted over); the client area keeps the Qt-drawn glass of `theme.glass_qss`. `plan()` is pure and unit tested."""
from __future__ import annotations

import sys

DWMWA_CAPTION_COLOR = 35
DWMWA_SYSTEMBACKDROP_TYPE = 38
DWMWA_MICA_EFFECT = 1029
DWMSBT_NONE, DWMSBT_MAINWINDOW, DWMSBT_TRANSIENTWINDOW = 1, 2, 3
DWMWA_COLOR_DEFAULT = 0xFFFFFFFF
BUILD_SYSTEMBACKDROP = 22621
BUILD_MICA_LEGACY = 22000
MODES = ("acrylic", "mica", "none")


def windows_build() -> int:
    if sys.platform != "win32":
        return 0
    try:
        return int(sys.getwindowsversion().build)
    except Exception:
        return 0


def plan(build: int, mode: str) -> tuple[str, list[tuple[int, int]]]:
    """(effective mode, [(attribute, value), ...]) for a Windows build and a wanted mode."""
    mode = mode if mode in MODES else "none"
    if build >= BUILD_SYSTEMBACKDROP:
        if mode == "none":
            return "none", [(DWMWA_SYSTEMBACKDROP_TYPE, DWMSBT_NONE)]
        value = DWMSBT_TRANSIENTWINDOW if mode == "acrylic" else DWMSBT_MAINWINDOW
        return mode, [(DWMWA_SYSTEMBACKDROP_TYPE, value), (DWMWA_CAPTION_COLOR, DWMWA_COLOR_DEFAULT)]
    if build >= BUILD_MICA_LEGACY:
        if mode == "none":
            return "none", [(DWMWA_MICA_EFFECT, 0)]
        return "mica", [(DWMWA_MICA_EFFECT, 1), (DWMWA_CAPTION_COLOR, DWMWA_COLOR_DEFAULT)]
    return ("none" if mode == "none" else "unsupported"), []


def apply_backdrop(widget, mode: str = "acrylic", build: int | None = None) -> str:
    """Apply the backdrop to a top-level widget; returns the mode really applied ('acrylic' | 'mica' | 'none') or
    'unsupported'. Never raises: any failure (old Windows, no HWND, offscreen platform) is a silent 'unsupported'."""
    if sys.platform != "win32":
        return "unsupported"
    try:
        from PyQt6.QtWidgets import QApplication
        if QApplication.platformName() not in ("windows", ""):
            return "unsupported"
        effective, calls = plan(windows_build() if build is None else build, mode)
        if not calls:
            return effective
        import ctypes
        from ctypes import wintypes
        hwnd = wintypes.HWND(int(widget.winId()))
        dwm = ctypes.windll.dwmapi
        ok = False
        for attr, value in calls:
            v = ctypes.c_uint(value) if value > 0x7FFFFFFF else ctypes.c_int(value)
            res = dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))
            if attr in (DWMWA_SYSTEMBACKDROP_TYPE, DWMWA_MICA_EFFECT):
                ok = res == 0
        return effective if ok else "unsupported"
    except Exception:
        return "unsupported"


def apply_theme_window(widget) -> str:
    """Backdrop matching the current theme: Acrylic (fallback Mica) for Liquid Glass 3D, none + dark caption for the
    classic theme. Returns the applied mode."""
    from src.ui import theme
    if sys.platform != "win32" or widget is None:
        return "unsupported"
    try:
        from PyQt6.QtWidgets import QApplication
        if QApplication.platformName() not in ("windows", ""):
            return "unsupported"                       # offscreen / minimal (tests, smoke): no native window touched
    except Exception:
        return "unsupported"
    if theme.is_glass():
        return apply_backdrop(widget, "acrylic")
    got = apply_backdrop(widget, "none")
    try:
        from src.ui.window import apply_dark_titlebar
        apply_dark_titlebar(widget)
    except Exception:
        pass
    return got
