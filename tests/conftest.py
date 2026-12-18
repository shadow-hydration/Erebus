import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# never touch the real %APPDATA%\erebus from tests
os.environ.setdefault("EREBUS_HOME", tempfile.mkdtemp(prefix="sh_tests_"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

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
