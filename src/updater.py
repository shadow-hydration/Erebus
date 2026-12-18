"""Auto-update from GitHub Releases (public or private repo). No Qt, no network at import time.

Flow: check_for_update -> ReleaseInfo -> stage_update (download zip [+ .sha256] into `_update_staging/`,
verify, extract) -> launch_apply (detached `_update_apply.bat` waits for this PID to exit, swaps
`erebus.exe` + `_internal/`, restarts). User data (settings.json lives in %APPDATA%,
`updater_token.local`, vault/profiles/scripts/logs) is never touched: only the exe and `_internal/` are replaced.

Private repos: assets are downloaded through the API asset endpoint (`asset["url"]`, Accept:
application/octet-stream, Bearer token), never through `browser_download_url` (404 on private repos).
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from src.version import APP_VERSION

DEFAULT_REPO = ""             # empty = the official Erebus repository (by id); Settings -> Updates: owner/repo
DEFAULT_REPO_ID = 1501155626  # official Erebus GitHub repository: stable across owner / repo renames
RELEASES_PAGE = "https://github.com/{repo}/releases/latest"
API_BASE = "https://api.github.com"
TOKEN_FILE = "updater_token.local"
TOKEN_ENV = "EREBUS_GH_TOKEN"
STAGING_DIR = "_update_staging"
APPLY_SCRIPT = "_update_apply.bat"
EXE_NAME = "erebus.exe"
CHECK_TIMEOUT = 6
DOWNLOAD_TIMEOUT = 30
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")


class UpdateError(Exception):
    pass


# ---------------------------------------------------------------- semver
def parse_semver(text: str) -> tuple:
    """'v1.2.3-beta.1' -> (1, 2, 3, pre) comparable with `<`. A release sorts above its pre-releases."""
    m = _SEMVER_RE.match((text or "").strip())
    if not m:
        raise ValueError(f"not a semver: {text!r}")
    major, minor, patch, pre = int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4)
    if pre is None:
        return (major, minor, patch, 1, ())
    parts = tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in pre.split("."))
    return (major, minor, patch, 0, parts)


def is_newer(remote: str, local: str = APP_VERSION) -> bool:
    try:
        return parse_semver(remote) > parse_semver(local)
    except ValueError:
        return False


# ---------------------------------------------------------------- locations / token
def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_root() -> Path:
    """Folder holding erebus.exe (frozen) or the repo root (source run)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def token_path(root: Optional[Path] = None) -> Path:
    return (root or app_root()) / TOKEN_FILE


def load_token(root: Optional[Path] = None, environ=None) -> str:
    """Token from `updater_token.local` (first line), else $EREBUS_GH_TOKEN, else ''."""
    p = token_path(root)
    try:
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                return line.strip()
    except OSError:
        pass
    return ((environ if environ is not None else os.environ).get(TOKEN_ENV) or "").strip()


def save_token(token: str, root: Optional[Path] = None) -> None:
    token = (token or "").strip()
    if not token:
        clear_token(root)
        return
    p = token_path(root)
    p.write_text(token + "\n", encoding="utf-8")


def clear_token(root: Optional[Path] = None) -> None:
    try:
        token_path(root).unlink()
    except FileNotFoundError:
        pass


def valid_repo(repo: str) -> bool:
    return bool(_REPO_RE.match((repo or "").strip()))


# ---------------------------------------------------------------- HTTP
class _DropAuthOnCrossHost(urllib.request.HTTPRedirectHandler):
    """GitHub redirects asset downloads to a pre-signed storage URL that rejects an extra Authorization."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlparse(newurl).netloc != urllib.parse.urlparse(req.full_url).netloc:
            new.headers.pop("Authorization", None)
            new.unredirected_hdrs.pop("Authorization", None)
        return new


_default_opener = urllib.request.build_opener(_DropAuthOnCrossHost)


def _open(url: str, token: str, accept: str, timeout: float, opener=None):
    headers = {"Accept": accept, "User-Agent": "erebus-updater",
               "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    try:
        return (opener or _default_opener.open)(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        hint = " (private repo: set a token with Contents: Read-only)" if e.code in (401, 403, 404) and not token else ""
        raise UpdateError(f"GitHub HTTP {e.code}{hint}") from e
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        raise UpdateError(f"network error: {getattr(e, 'reason', e)}") from e


@dataclass
class Asset:
    name: str
    url: str                 # API endpoint (works on private repos)
    size: int = 0


@dataclass
class ReleaseInfo:
    tag: str
    version: str
    name: str = ""
    notes: str = ""
    html_url: str = ""
    zip_asset: Optional[Asset] = None
    sha_asset: Optional[Asset] = None
    assets: list = field(default_factory=list)


def parse_release(data: dict) -> ReleaseInfo:
    tag = str(data.get("tag_name") or "")
    assets = [Asset(str(a.get("name", "")), str(a.get("url", "")), int(a.get("size") or 0))
              for a in data.get("assets") or []]
    zip_a = next((a for a in assets if re.fullmatch(r"erebus-v.+\.zip", a.name)), None)
    sha_a = next((a for a in assets if zip_a and a.name == zip_a.name + ".sha256"), None)
    return ReleaseInfo(tag=tag, version=tag.lstrip("v"), name=str(data.get("name") or tag),
                       notes=str(data.get("body") or ""), html_url=str(data.get("html_url") or ""),
                       zip_asset=zip_a, sha_asset=sha_a, assets=assets)


def fetch_latest(repo: str = DEFAULT_REPO, token: str = "", timeout: float = CHECK_TIMEOUT, opener=None) -> ReleaseInfo:
    import json
    repo = (repo or "").strip()
    if repo and not valid_repo(repo):
        raise UpdateError(f"invalid repo {repo!r} (expected owner/repo)")
    # /releases/latest only ever returns the newest published release: drafts and pre-releases are excluded
    url = f"{API_BASE}/repos/{repo}/releases/latest" if repo else f"{API_BASE}/repositories/{DEFAULT_REPO_ID}/releases/latest"
    with _open(url, token, "application/vnd.github+json", timeout, opener) as r:
        return parse_release(json.loads(r.read().decode("utf-8")))


def download_page(rel: Optional["ReleaseInfo"], repo: str = DEFAULT_REPO) -> str:
    """Page the update banner opens: the release page itself, else the repo's latest-release page."""
    url = str(getattr(rel, "html_url", "") or "")
    if url.startswith("https://github.com/"):
        return url
    repo = (repo or "").strip()
    return RELEASES_PAGE.format(repo=repo) if valid_repo(repo) else ""


def changelog_excerpt(notes: str, max_lines: int = 8, max_chars: int = 600) -> str:
    """First non-empty lines of the release notes (markdown headings / bullets kept readable), trimmed."""
    out, size = [], 0
    for raw in (notes or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("<!--"):
            continue
        line = line.lstrip("#").strip() if line.startswith("#") else line
        if size + len(line) > max_chars or len(out) >= max_lines:
            out.append("…")
            break
        out.append(line)
        size += len(line)
    return "\n".join(out)


def check_for_update(repo: str = DEFAULT_REPO, token: str = "", current: str = APP_VERSION,
                     timeout: float = CHECK_TIMEOUT, opener=None) -> Optional[ReleaseInfo]:
    """ReleaseInfo when the latest release is newer than `current`, else None. Raises UpdateError."""
    rel = fetch_latest(repo, token, timeout, opener)
    return rel if is_newer(rel.tag, current) else None


# ---------------------------------------------------------------- download / verify
def download_asset(asset: Asset, token: str, dest: Path, progress: Optional[Callable[[int, int], None]] = None,
                   timeout: float = DOWNLOAD_TIMEOUT, opener=None) -> Path:
    """Stream `asset.url` (API endpoint, Accept: octet-stream) to `dest`."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    with _open(asset.url, token, "application/octet-stream", timeout, opener) as r:
        hdrs = getattr(r, "headers", None)
        total = int((hdrs.get("Content-Length") if hdrs else None) or asset.size or 0)
        done = 0
        with open(tmp, "wb") as f:
            while True:
                chunk = r.read(1 << 16)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total or done)
    os.replace(tmp, dest)
    return dest


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_sha_file(text: str, filename: str = "") -> str:
    """First 64-hex token of a `sha256sum`-style file (optionally the line naming `filename`)."""
    best = ""
    for line in text.splitlines():
        m = re.match(r"^\s*([0-9a-fA-F]{64})\b\s*\*?(.*)$", line)
        if not m:
            continue
        if not best:
            best = m.group(1).lower()
        if filename and m.group(2).strip().lstrip("*") == filename:
            return m.group(1).lower()
    return best


def verify_zip(zip_path: Path, expected_sha: str = "") -> None:
    """Raise UpdateError unless the zip is a valid archive (and matches `expected_sha` when given)."""
    if expected_sha and sha256_file(zip_path) != expected_sha.lower():
        raise UpdateError("SHA-256 mismatch: download corrupted or tampered")
    try:
        with zipfile.ZipFile(zip_path) as z:
            bad = z.testzip()
    except zipfile.BadZipFile as e:
        raise UpdateError("invalid zip archive") from e
    if bad:
        raise UpdateError(f"corrupted zip entry: {bad}")


def safe_extract(zip_path: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    root = dest.resolve()
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            target = (dest / info.filename).resolve()
            if root != target and root not in target.parents:
                raise UpdateError(f"unsafe path in zip: {info.filename}")
        z.extractall(dest)


def find_payload_root(extracted: Path) -> Path:
    """Folder containing erebus.exe (zip root, or a single top-level folder)."""
    if (extracted / EXE_NAME).is_file():
        return extracted
    for sub in extracted.iterdir():
        if sub.is_dir() and (sub / EXE_NAME).is_file():
            return sub
    raise UpdateError(f"{EXE_NAME} not found in the update archive")


def stage_update(release: ReleaseInfo, token: str, install_dir: Optional[Path] = None,
                 progress: Optional[Callable[[int, int], None]] = None, opener=None) -> Path:
    """Download + verify + extract into <install_dir>/_update_staging/payload. Returns the payload folder."""
    if release.zip_asset is None:
        raise UpdateError("release has no erebus-vX.Y.Z.zip asset")
    staging = (install_dir or app_root()) / STAGING_DIR
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    zip_path = download_asset(release.zip_asset, token, staging / release.zip_asset.name, progress, opener=opener)
    expected = ""
    if release.sha_asset is not None:
        sha_path = download_asset(release.sha_asset, token, staging / release.sha_asset.name, opener=opener)
        expected = parse_sha_file(sha_path.read_text(encoding="utf-8", errors="replace"), release.zip_asset.name)
        if not expected:
            raise UpdateError("unreadable .sha256 file")
    verify_zip(zip_path, expected)
    payload = staging / "payload"
    safe_extract(zip_path, payload)
    return find_payload_root(payload)


# ---------------------------------------------------------------- swap script
def _bat_quote(path) -> str:
    return str(path).replace("%", "%%")


def build_apply_script(pid: int, staging_dir, install_dir, payload_dir=None, exe_name: str = EXE_NAME) -> str:
    """Contents of `_update_apply.bat`: wait for `pid` to exit, swap exe + _internal, clean up, restart.
    Only `exe_name` and `_internal\\` are replaced: settings, token, vault/profiles/scripts/logs are untouched."""
    st, dst = _bat_quote(staging_dir), _bat_quote(install_dir)
    src = _bat_quote(payload_dir) if payload_dir else f"{st}\\payload"
    return "\r\n".join([
        "@echo off",
        "setlocal",
        f'set "PID={int(pid)}"',
        f'set "STAGING={st}"',
        f'set "SRC={src}"',
        f'set "DST={dst}"',
        f'set "EXE={exe_name}"',
        "set /a TRIES=0",
        ":wait",
        r'"%SystemRoot%\System32\tasklist.exe" /FI "PID eq %PID%" /NH /FO CSV 2>NUL | "%SystemRoot%\System32\find.exe" """%PID%""" >NUL',
        "if errorlevel 1 goto swap",
        "set /a TRIES+=1",
        "if %TRIES% GEQ 120 goto restart",
        r'"%SystemRoot%\System32\ping.exe" -n 2 127.0.0.1 >NUL',
        "goto wait",
        ":swap",
        r'"%SystemRoot%\System32\ping.exe" -n 2 127.0.0.1 >NUL',
        'if exist "%SRC%\\_internal" robocopy "%SRC%\\_internal" "%DST%\\_internal" /MIR /R:10 /W:1 /NFL /NDL /NJH /NJS /NP >NUL',
        "if errorlevel 8 goto restart",
        'copy /Y "%SRC%\\%EXE%" "%DST%\\%EXE%" >NUL',
        'rmdir /S /Q "%STAGING%"',
        ":restart",
        'start "" "%DST%\\%EXE%"',
        '(goto) 2>NUL & del "%~f0"',
        "",
    ])


def write_apply_script(pid: int, staging_dir: Path, install_dir: Path, payload_dir: Optional[Path] = None) -> Path:
    path = install_dir / APPLY_SCRIPT
    path.write_text(build_apply_script(pid, staging_dir, install_dir, payload_dir), encoding="ascii", errors="replace")
    return path


def launch_apply(staging_dir: Path, install_dir: Optional[Path] = None, payload_dir: Optional[Path] = None,
                 pid: Optional[int] = None, popen=subprocess.Popen) -> Path:
    """Write and start the swap script detached. The caller must then close the app normally."""
    install_dir = install_dir or app_root()
    script = write_apply_script(pid or os.getpid(), staging_dir, install_dir, payload_dir)
    flags = 0
    if os.name == "nt":
        # CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW: hidden private console that outlives this process.
        # (DETACHED_PROCESS is deliberately not used: console children such as tasklist/find hang without a console.)
        flags = 0x00000200 | 0x08000000
    popen(["cmd", "/c", str(script)], cwd=str(install_dir), creationflags=flags, close_fds=True,
          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return script
