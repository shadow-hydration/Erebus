"""No upstream-brand leftovers in tracked files or names."""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_NEEDLE = "dei" + "mos"


def test_no_stray_references():
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines()
    bad = []
    for f in files:
        if _NEEDLE in f.lower():
            bad.append(f"name: {f}")
            continue
        p = ROOT / f
        if not p.is_file():
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if _NEEDLE in text.lower():
            bad.append(f)
    assert not bad, bad


def test_no_stray_images():
    assert not (ROOT / "erebus.ico").exists() and not (ROOT / "erebus.png").exists()
