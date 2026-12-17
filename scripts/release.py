"""One-command release: build -> dist/erebus-v<VER>.zip (+ .sha256) -> `gh release create`.

    python scripts/release.py                # version from src/version.py
    python scripts/release.py 1.2.0          # bump src/version.py to 1.2.0 first
    python scripts/release.py --dry-run      # build + zip + hash, publish nothing
    python scripts/release.py --skip-build   # reuse an existing dist/erebus/

The zip holds the *contents* of dist/erebus/ (erebus.exe + _internal/) at its root, which is
what the in-app updater expects. Requires the GitHub CLI (`gh auth login`) for the publish step.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
APP_DIR = DIST / "erebus"
VERSION_FILE = ROOT / "src" / "version.py"
_VER_RE = re.compile(r'^APP_VERSION\s*=\s*"([^"]+)"', re.MULTILINE)
_SEMVER = re.compile(r"^\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?$")


def read_version(path: Path = VERSION_FILE) -> str:
    m = _VER_RE.search(path.read_text(encoding="utf-8"))
    if not m:
        raise SystemExit(f"APP_VERSION not found in {path}")
    return m.group(1)


def write_version(version: str, path: Path = VERSION_FILE) -> None:
    text = path.read_text(encoding="utf-8")
    path.write_text(_VER_RE.sub(f'APP_VERSION = "{version}"', text, count=1), encoding="utf-8")


def make_zip(src_dir: Path, out_zip: Path) -> Path:
    if not (src_dir / "erebus.exe").is_file():
        raise SystemExit(f"{src_dir / 'erebus.exe'} not found: run build_exe.bat first")
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    if out_zip.exists():
        out_zip.unlink()
    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(src_dir.rglob("*")):
            if p.is_file():
                z.write(p, p.relative_to(src_dir).as_posix())
    return out_zip


def write_sha256(zip_path: Path) -> Path:
    h = hashlib.sha256()
    with open(zip_path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    out = zip_path.with_name(zip_path.name + ".sha256")
    out.write_text(f"{h.hexdigest()} *{zip_path.name}\n", encoding="ascii")
    return out


def gh_command(version: str, zip_path: Path, sha_path: Path, repo: str = "") -> list:
    cmd = ["gh", "release", "create", f"v{version}", str(zip_path), str(sha_path),
           "--title", f"erebus v{version}", "--generate-notes"]
    if "-" in version:
        cmd.append("--prerelease")
    if repo:
        cmd += ["--repo", repo]
    return cmd


def _git(*args) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("version", nargs="?", help="optional X.Y.Z (also written to src/version.py)")
    ap.add_argument("--dry-run", action="store_true", help="build + zip + sha256 only, no gh release")
    ap.add_argument("--skip-build", action="store_true", help="reuse the existing dist/erebus/")
    ap.add_argument("--repo", default="", help="owner/repo for gh (default: the git origin)")
    ap.add_argument("--allow-dirty", action="store_true", help="publish even with uncommitted/unpushed changes")
    a = ap.parse_args(argv)

    if a.version:
        ver = a.version.lstrip("v")
        if not _SEMVER.match(ver):
            raise SystemExit(f"invalid version {a.version!r} (expected X.Y.Z)")
        if ver != read_version():
            write_version(ver)
            print(f"src/version.py -> {ver} (commit it before publishing)")
    ver = read_version()

    if not a.dry_run and not a.allow_dirty:
        if _git("status", "--porcelain") or _git("rev-list", "@{u}..HEAD"):
            raise SystemExit("working tree dirty or commits not pushed: commit + push first (or --allow-dirty)")

    if not a.skip_build:
        r = subprocess.run(["cmd", "/c", str(ROOT / "build_exe.bat")], cwd=ROOT)
        if r.returncode != 0:
            raise SystemExit("build failed")

    zip_path = make_zip(APP_DIR, DIST / f"erebus-v{ver}.zip")
    sha_path = write_sha256(zip_path)
    print(f"zip    : {zip_path} ({zip_path.stat().st_size / 1e6:.1f} MB)")
    print(f"sha256 : {sha_path.read_text().strip()}")

    cmd = gh_command(ver, zip_path, sha_path, a.repo)
    if a.dry_run:
        print("dry-run, not published. Would run:\n  " + " ".join(cmd))
        return 0
    return subprocess.run(cmd, cwd=ROOT).returncode


if __name__ == "__main__":
    sys.exit(main())
