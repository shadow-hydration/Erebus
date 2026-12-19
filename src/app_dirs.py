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


FOLDERID_DOWNLOADS = (0x374DE290, 0x123F, 0x4565, (0x91, 0x64, 0x39, 0xC4, 0x92, 0x5E, 0x46, 0x7B))
FOLDERID_DOCUMENTS = (0xFDD39AD0, 0x238F, 0x46AF, (0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7))
SCRIPTS_FOLDER_NAME = "Script"


def known_folder(fid: tuple) -> Path | None:
    """A Windows known folder through SHGetKnownFolderPath (follows OneDrive redirection, user names with spaces or
    accents, a Documents folder moved to another drive). None when unavailable (not Windows, API error)."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD),
                        ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]

        guid = GUID(fid[0], fid[1], fid[2], (ctypes.c_ubyte * 8)(*fid[3]))
        out = ctypes.c_wchar_p()
        res = ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out))
        try:
            if res == 0 and out.value:
                return Path(out.value)
        finally:
            if out:
                ctypes.windll.ole32.CoTaskMemFree(out)
    except Exception:
        pass
    return None


def downloads_dir() -> Path:
    """Windows 'Downloads' known folder; falls back to ~/Downloads."""
    return known_folder(FOLDERID_DOWNLOADS) or Path.home() / "Downloads"


def documents_dir() -> Path:
    """The user's real Documents folder ('Documenti' in Italian Explorer); falls back to ~/Documents."""
    return known_folder(FOLDERID_DOCUMENTS) or Path.home() / "Documents"


def scripts_dir() -> Path:
    """v1.3.0: the user's script folder, `Documents\\Script`. `EREBUS_SCRIPTS_DIR` overrides it; with `EREBUS_HOME`
    set (portable / tests / GUI smoke) it is `<EREBUS_HOME>\\Script`, so a test never touches the real Documents.
    Not created here (src.script_dirs.prepare does it)."""
    override = os.environ.get("EREBUS_SCRIPTS_DIR")
    if override:
        return Path(override)
    home = os.environ.get("EREBUS_HOME")
    if home:
        return Path(home) / SCRIPTS_FOLDER_NAME
    return documents_dir() / SCRIPTS_FOLDER_NAME
