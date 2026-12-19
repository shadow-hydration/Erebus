"""Erebus 1.0.0 rebrand: names, version resource, build outputs, no leftovers of the old name."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OLD = "shadow" + "[-_ ]?" + "hydration"          # built from pieces so this file itself stays clean


def _tracked():
    out = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True,
                         check=True).stdout.splitlines()
    return [f for f in out if (ROOT / f).is_file()]


def test_version_and_metadata():
    from src.version import APP_VERSION
    assert APP_VERSION == "1.2.4"
    vi = (ROOT / "version_info.txt").read_text(encoding="utf-8")
    assert "u'FileVersion', u'1.2.4.0'" in vi and "u'ProductVersion', u'1.2.4.0'" in vi
    assert "filevers=(1, 2, 4, 0)" in vi and "prodvers=(1, 2, 4, 0)" in vi
    assert "u'ProductName', u'Erebus'" in vi and "u'InternalName', u'Erebus'" in vi
    assert "u'OriginalFilename', u'erebus.exe'" in vi
    py = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'name = "erebus"' in py and 'version = "1.2.4"' in py


def test_build_outputs_named_erebus():
    spec = (ROOT / "erebus.spec").read_text(encoding="utf-8")
    assert spec.count("name='erebus'") == 2 and "erebus.py" in spec and "('data', 'data')" in spec
    bat = (ROOT / "build_exe.bat").read_text(encoding="utf-8")
    assert "dist\\erebus\\erebus.exe" in bat and "erebus.spec" in bat
    for f in ("erebus.py", "assets/icon.ico", "assets/logo.png"):
        assert (ROOT / f).is_file()


def test_ui_brand_and_data_dir():
    from src import app_dirs
    from src.ui import theme
    assert theme.APP_NAME == "Erebus" and app_dirs.APP_NAME.lower() == "erebus"
    import json
    for lc in ("en", "it"):
        d = json.loads((ROOT / "locales" / f"{lc}.json").read_text(encoding="utf-8"))
        assert "Erebus" in d["lang.license_text"]


def test_report_header_and_smoke_use_new_name():
    from src.re_studio import readers
    assert readers.report_text([], "").startswith("Erebus offset / AOB report")
    smoke = (ROOT / "tests" / "gui_smoke.py").read_text(encoding="utf-8")
    assert '"Erebus", "1.2.4"' in smoke and "EREBUS_HOME" in smoke


def test_no_trace_of_the_previous_project_name():
    rx = re.compile(OLD, re.I)
    bad = []
    for f in _tracked():
        if rx.search(f):
            bad.append(f"name: {f}")
            continue
        try:
            text = (ROOT / f).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if rx.search(text):
            bad.append(f)
    assert not bad, bad
