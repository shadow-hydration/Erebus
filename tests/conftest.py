import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# never touch the real %APPDATA%\erebus from tests
os.environ.setdefault("EREBUS_HOME", tempfile.mkdtemp(prefix="sh_tests_"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import importlib.abc

import pytest

# Erebus v1.1.0 runs on its native engine (src/erebus_core). Make any accidental import of the old runtime
# dependencies fail loudly in the test session, even though they may still be installed in the venv.
BLOCKED_MODULES = ("wizwalker", "wizsprinter", "pymem", "janus", "appdirs", "aiofiles", "pefile")


class _BlockLegacyRuntime(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split(".")[0] in BLOCKED_MODULES:
            raise ImportError(f"{fullname} is not a runtime dependency of Erebus anymore (use src.erebus_core)")
        return None


sys.meta_path.insert(0, _BlockLegacyRuntime())

ZEKE = Path.home() / "Downloads" / "All_Zeke-Eloise_quests.txt"  # read-only input, never modified


@pytest.fixture(autouse=True)
def _dispose_top_level_widgets():
    """Destroy every top-level widget a test leaves behind.

    Many UI tests call ``app.setStyleSheet(...)``; Qt re-polishes every live widget on
    each call, so leaked windows made the full suite progressively slower until it
    looked hung (and made timing-sensitive tests such as test_hotkeys_live flaky).
    """
    yield
    if "PyQt6.QtWidgets" not in sys.modules:
        return
    from PyQt6.QtCore import QCoreApplication, QEvent
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance()
    if app is None:
        return
    for w in app.topLevelWidgets():
        try:
            w.hide()
            w.deleteLater()
        except RuntimeError:
            pass
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)


@pytest.fixture(scope="session")
def zeke_text() -> str:
    if not ZEKE.is_file():
        pytest.skip(f"{ZEKE} not present")
    return ZEKE.read_text(encoding="utf-8")
