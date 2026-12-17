import subprocess
import sys
from pathlib import Path


import os

import pytest


@pytest.mark.parametrize("lang", ["en", "it"])
def test_gui_builds_and_handles_backend_events_headless(lang):
    script = Path(__file__).with_name("gui_smoke.py")
    r = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=90,
                       env={**os.environ, "SMOKE_LANG": lang})
    assert r.returncode == 0 and "GUI SMOKE OK" in r.stdout, r.stdout + r.stderr
