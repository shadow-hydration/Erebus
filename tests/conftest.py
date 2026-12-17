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


@pytest.fixture(scope="session")
def zeke_text() -> str:
    if not ZEKE.is_file():
        pytest.skip(f"{ZEKE} not present")
    return ZEKE.read_text(encoding="utf-8")
