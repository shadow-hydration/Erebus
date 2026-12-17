"""Per-user data locations for erebus (isolated from any other install)."""
import os
from pathlib import Path

APP_NAME = "erebus"


def app_data_dir() -> Path:
    override = os.environ.get("EREBUS_HOME")
    if override:
        base = Path(override)
    else:
        appdata = os.environ.get("APPDATA")
        base = (Path(appdata) if appdata else Path.home() / "AppData" / "Roaming") / APP_NAME
    base.mkdir(parents=True, exist_ok=True)
    return base


def _sub(name: str) -> Path:
    p = app_data_dir() / name
    p.mkdir(parents=True, exist_ok=True)
    return p


def library_dir() -> Path:
    """Bundled ready-made presets/scripts (library/combat, library/bot, library/scripts); read-only."""
    import sys
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1])) / "library"


def library_script_dirs() -> list[Path]:
    """Bundled folders the Scripts tab scans in addition to Downloads and the user library."""
    return [d for d in (library_dir() / n for n in ("scripts", "bot", "combat")) if d.is_dir()]


def bots_dir() -> Path:
    return _sub("bots")


def logs_dir() -> Path:
    return _sub("logs")


def profiles_dir() -> Path:
    return _sub("profiles")


def settings_file() -> Path:
    return app_data_dir() / "settings.json"


def theme_file() -> Path:
    return app_data_dir() / "theme.json"


def downloads_dir() -> Path:
    """Windows 'Downloads' known folder; falls back to ~/Downloads."""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class GUID(ctypes.Structure):
                _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD),
                            ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]

            fid = GUID(0x374DE290, 0x123F, 0x4565,
                       (ctypes.c_ubyte * 8)(0x91, 0x64, 0x39, 0xC4, 0x92, 0x5E, 0x46, 0x7B))
            out = ctypes.c_wchar_p()
            res = ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(fid), 0, None, ctypes.byref(out))
            if res == 0 and out.value:
                path = Path(out.value)
                ctypes.windll.ole32.CoTaskMemFree(out)
                return path
        except Exception:
            pass
    return Path.home() / "Downloads"
