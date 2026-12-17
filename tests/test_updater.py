import hashlib
import io
import json
import urllib.request
import zipfile

import pytest

from src import updater as u


def test_parse_semver_and_is_newer():
    assert u.parse_semver("v1.2.3") == u.parse_semver("1.2.3")
    assert u.is_newer("v1.10.0", "1.9.9") and u.is_newer("2.0.0", "1.99.99")
    assert not u.is_newer("1.1.0", "1.1.0") and not u.is_newer("1.0.9", "1.1.0")
    assert u.is_newer("1.1.0", "1.1.0-rc.1") and not u.is_newer("1.1.0-rc.2", "1.1.0")
    assert u.is_newer("1.1.0-rc.10", "1.1.0-rc.9")
    assert not u.is_newer("not-a-version", "1.0.0")
    with pytest.raises(ValueError):
        u.parse_semver("1.2")


def test_token_file_env_and_clear(tmp_path):
    assert u.load_token(tmp_path, environ={}) == ""
    assert u.load_token(tmp_path, environ={u.TOKEN_ENV: " envtok "}) == "envtok"
    u.save_token("  filetok ", tmp_path)
    assert (tmp_path / u.TOKEN_FILE).read_text().strip() == "filetok"
    assert u.load_token(tmp_path, environ={u.TOKEN_ENV: "envtok"}) == "filetok"
    u.save_token("", tmp_path)                                   # empty = remove
    assert not (tmp_path / u.TOKEN_FILE).exists()
    u.clear_token(tmp_path)                                      # idempotent


def test_valid_repo():
    assert u.valid_repo("owner/repo")
    assert not u.valid_repo("nope") and not u.valid_repo("a/b/c") and not u.valid_repo("a/b c")


class _Resp(io.BytesIO):
    def __init__(self, data: bytes, headers=None):
        super().__init__(data)
        self.headers = headers or {}


def _zip_bytes(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, d in files.items():
            z.writestr(n, d)
    return buf.getvalue()


PAYLOAD = _zip_bytes({"erebus.exe": b"MZ-new", "_internal/lib.dll": b"dll-new"})
RELEASE = {
    "tag_name": "v1.2.0", "name": "v1.2.0", "body": "- notes here", "html_url": "https://x/r",
    "assets": [
        {"name": "erebus-v1.2.0.zip", "url": "https://api.github.com/repos/o/r/releases/assets/11",
         "browser_download_url": "https://github.com/o/r/releases/download/v1.2.0/erebus-v1.2.0.zip", "size": len(PAYLOAD)},
        {"name": "erebus-v1.2.0.zip.sha256", "url": "https://api.github.com/repos/o/r/releases/assets/12", "size": 90},
    ],
}


def _opener(sha: str | None = None, calls=None):
    sha = hashlib.sha256(PAYLOAD).hexdigest() if sha is None else sha

    def op(req, timeout=None):
        if calls is not None:
            calls.append((req.full_url, dict(req.header_items())))
        if req.full_url.endswith("/releases/latest"):
            return _Resp(json.dumps(RELEASE).encode())
        if req.full_url.endswith("/assets/11"):
            return _Resp(PAYLOAD, {"Content-Length": str(len(PAYLOAD))})
        if req.full_url.endswith("/assets/12"):
            return _Resp(f"{sha} *erebus-v1.2.0.zip\n".encode())
        raise AssertionError(req.full_url)
    return op


def test_fetch_and_check_for_update():
    rel = u.fetch_latest("o/r", "tok", opener=_opener())
    assert rel.version == "1.2.0" and rel.zip_asset.name.endswith(".zip") and rel.sha_asset.name.endswith(".sha256")
    assert u.check_for_update("o/r", "", "1.1.0", opener=_opener()).tag == "v1.2.0"
    assert u.check_for_update("o/r", "", "1.2.0", opener=_opener()) is None
    with pytest.raises(u.UpdateError):
        u.fetch_latest("bad repo", "", opener=_opener())


def test_private_repo_download_uses_api_asset_url_with_bearer(tmp_path):
    calls = []
    rel = u.parse_release(RELEASE)
    seen = []
    u.download_asset(rel.zip_asset, "SECRET", tmp_path / "a.zip", progress=lambda d, t: seen.append((d, t)),
                     opener=_opener(calls=calls))
    url, hdrs = calls[0]
    assert url == "https://api.github.com/repos/o/r/releases/assets/11"      # API endpoint, NOT browser_download_url
    assert "browser_download_url" not in url and "github.com/o/r/releases/download" not in url
    assert hdrs["Accept"] == "application/octet-stream" and hdrs["Authorization"] == "Bearer SECRET"
    assert (tmp_path / "a.zip").read_bytes() == PAYLOAD and seen[-1] == (len(PAYLOAD), len(PAYLOAD))
    assert not (tmp_path / "a.zip.part").exists()


def test_no_token_sends_no_authorization(tmp_path):
    calls = []
    u.download_asset(u.parse_release(RELEASE).zip_asset, "", tmp_path / "a.zip", opener=_opener(calls=calls))
    assert "Authorization" not in calls[0][1]


def test_redirect_to_other_host_drops_authorization():
    h = u._DropAuthOnCrossHost()
    req = urllib.request.Request("https://api.github.com/x", headers={"Authorization": "Bearer T", "Accept": "a"})
    new = h.redirect_request(req, None, 302, "Found", {}, "https://objects.example.net/blob?sig=1")
    assert "Authorization" not in new.headers and new.get_header("Accept") == "a"
    same = h.redirect_request(req, None, 302, "Found", {}, "https://api.github.com/y")
    assert same.get_header("Authorization") == "Bearer T"


def test_sha_parse_and_verify(tmp_path):
    digest = hashlib.sha256(PAYLOAD).hexdigest()
    assert u.parse_sha_file(f"{digest} *erebus-v1.2.0.zip\n", "erebus-v1.2.0.zip") == digest
    assert u.parse_sha_file(f"{digest.upper()}  other.zip\n") == digest
    assert u.parse_sha_file("garbage") == ""
    z = tmp_path / "p.zip"; z.write_bytes(PAYLOAD)
    u.verify_zip(z, digest); u.verify_zip(z)
    with pytest.raises(u.UpdateError, match="SHA-256"):
        u.verify_zip(z, "0" * 64)
    bad = tmp_path / "bad.zip"; bad.write_bytes(b"not a zip")
    with pytest.raises(u.UpdateError, match="invalid zip"):
        u.verify_zip(bad)


def test_safe_extract_blocks_zip_slip(tmp_path):
    z = tmp_path / "evil.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("../escape.txt", "x")
    with pytest.raises(u.UpdateError, match="unsafe"):
        u.safe_extract(z, tmp_path / "out")
    assert not (tmp_path / "escape.txt").exists()


def test_stage_update_end_to_end_and_checksum_failure(tmp_path):
    rel = u.parse_release(RELEASE)
    seen = []
    payload = u.stage_update(rel, "T", tmp_path, progress=lambda d, t: seen.append(d), opener=_opener())
    assert (payload / "erebus.exe").read_bytes() == b"MZ-new" and (payload / "_internal" / "lib.dll").exists()
    assert payload.parent.name == u.STAGING_DIR and seen
    with pytest.raises(u.UpdateError, match="SHA-256"):
        u.stage_update(rel, "T", tmp_path, opener=_opener(sha="f" * 64))
    rel.zip_asset = None
    with pytest.raises(u.UpdateError, match="no erebus"):
        u.stage_update(rel, "T", tmp_path, opener=_opener())


def test_stage_update_without_sha_asset_still_validates_zip(tmp_path):
    rel = u.parse_release(RELEASE); rel.sha_asset = None
    assert (u.stage_update(rel, "", tmp_path, opener=_opener()) / u.EXE_NAME).exists()


def test_http_errors_become_update_error():
    import urllib.error

    def boom(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, None)
    with pytest.raises(u.UpdateError, match="private repo"):
        u.fetch_latest("o/r", "", opener=boom)

    def down(req, timeout=None):
        raise urllib.error.URLError("offline")
    with pytest.raises(u.UpdateError, match="network"):
        u.fetch_latest("o/r", "", opener=down)


def test_apply_script_content():
    s = u.build_apply_script(4242, r"C:\App\_update_staging", r"C:\App", r"C:\App\_update_staging\payload")
    assert 'set "PID=4242"' in s and r'set "DST=C:\App"' in s and r'set "SRC=C:\App\_update_staging\payload"' in s
    assert "timeout" not in s                                          # `timeout` fails without a console (stdin redirected)
    assert 'tasklist.exe" /FI "PID eq %PID%"' in s and 'find.exe" """%PID%"""' in s   # waits for exit, no PATH lookups
    assert r'robocopy "%SRC%\_internal" "%DST%\_internal" /MIR' in s   # only _internal is mirrored
    assert 'copy /Y "%SRC%\\%EXE%"' in s and 'rmdir /S /Q "%STAGING%"' in s and 'start "" "%DST%\\%EXE%"' in s
    assert "settings.json" not in s and u.TOKEN_FILE not in s          # user data never referenced
    assert s.index(":swap") < s.index("robocopy") < s.index("copy /Y") < s.index("rmdir") < s.index('start ""')
    assert "100%" not in u.build_apply_script(1, r"C:\100%\s", r"C:\100%\i").replace("100%%", "")


def test_launch_apply_writes_script_and_spawns_detached(tmp_path):
    spawned = {}

    def fake_popen(cmd, **kw):
        spawned["cmd"], spawned["kw"] = cmd, kw
    staging = tmp_path / u.STAGING_DIR
    script = u.launch_apply(staging, tmp_path, staging / "payload", pid=999, popen=fake_popen)
    assert script == tmp_path / u.APPLY_SCRIPT and script.read_text().count("999") >= 1
    assert spawned["cmd"][:2] == ["cmd", "/c"] and spawned["cmd"][2] == str(script)
    assert spawned["kw"]["close_fds"] is True and spawned["kw"]["cwd"] == str(tmp_path)
    if u.os.name == "nt":
        assert spawned["kw"]["creationflags"] == 0x00000200 | 0x08000000   # new process group + hidden console


def test_not_frozen_from_source():
    assert u.is_frozen() is False and (u.app_root() / "src" / "version.py").exists()
