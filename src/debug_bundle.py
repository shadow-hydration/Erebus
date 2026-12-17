"""Export Debug Bundle: one shareable .txt (app info, last offset report, log tail) with personal data masked."""
from __future__ import annotations

import getpass
import os
import platform
import re
import time
from pathlib import Path

from src.version import APP_VERSION

LOG_TAIL_LINES = 250
_USER_PATH = re.compile(r"(?i)([A-Z]:[\\/]+Users[\\/]+)([^\\/\"'<>|:]+(?=[\\/])|[^\\/\s\"'<>|:]+)")
_POSIX_HOME = re.compile(r"(/(?:home|Users)/)([^/\s\"']+)")
_UID_KV = re.compile(r"(?i)\b(user_?id|uid|gid|owner_?id|account_?id)(\s*[=:]\s*)(\d{5,})")
_BIG_NUM = re.compile(r"(?<![\w.])\d{10,}(?![\w.])")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_TOKEN = re.compile(r"(?i)\b(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")


def mask_id(v) -> str:
    s = str(v)
    return "****" if len(s) <= 4 else "*" * (len(s) - 4) + s[-4:]


def anonymize(text: str) -> str:
    """Mask user-profile paths, account / user ids, long numeric ids, e-mails, tokens and the OS login name."""
    if not text:
        return text
    text = _USER_PATH.sub(lambda m: m.group(1) + "<user>", text)
    text = _POSIX_HOME.sub(lambda m: m.group(1) + "<user>", text)
    text = _UID_KV.sub(lambda m: f"{m.group(1)}{m.group(2)}{mask_id(m.group(3))}", text)
    text = _BIG_NUM.sub(lambda m: mask_id(m.group()), text)
    text = _EMAIL.sub("<email>", text)
    text = _TOKEN.sub("<token>", text)
    try:
        login = getpass.getuser()
    except Exception:
        login = ""
    if login and len(login) >= 3:
        text = re.sub(re.escape(login), "<user>", text, flags=re.I)
    return text


def current_log(logs_dir: Path) -> Path | None:
    logs = [p for p in Path(logs_dir).glob("*.log") if p.is_file()] if Path(logs_dir).is_dir() else []
    return max(logs, key=lambda p: p.stat().st_mtime) if logs else None


def log_tail(path: Path | None, lines: int = LOG_TAIL_LINES) -> str:
    if path is None:
        return ""
    try:
        data = Path(path).read_bytes()[-2_000_000:]
    except OSError:
        return ""
    return "\n".join(data.decode("utf-8", "replace").splitlines()[-lines:])


def build_bundle(*, language: str, clients: int, health_report: str, log_text: str, version: str = APP_VERSION) -> str:
    sections = [
        ("App", "\n".join((f"version: {version}", f"os: {platform.platform()}", f"python: {platform.python_version()}",
                           f"language: {language}", f"hooked clients: {clients}",
                           f"generated: {time.strftime('%Y-%m-%d %H:%M:%S')}"))),
        ("Offset & AOB Health", health_report.strip() or "(no report yet: run 'Verify offsets & AOB' first)"),
        (f"Log (last {LOG_TAIL_LINES} lines)", log_text.strip() or "(no log found)"),
    ]
    body = "\n\n".join(f"===== {title} =====\n{text}" for title, text in sections)
    return anonymize(body) + "\n"


def write_bundle(folder: Path, content: str) -> Path:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"debug-bundle-{time.strftime('%Y%m%d-%H%M%S')}.txt"
    out.write_text(content, encoding="utf-8")
    return out
