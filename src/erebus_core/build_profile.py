"""Per-build offset cache: %APPDATA%\\Erebus\\build_profiles\\<key>.json (override root with EREBUS_HOME).

The key is the SHA-256 of WizardGraphicalClient.exe (hashed once per file version: an index keyed by
path+size+mtime avoids re-hashing ~60 MB on every start). A patched game gets a new key, so stale offsets are
never reused; the IT and US builds have different hashes and therefore separate profiles.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

SCHEMA = 1
_LOCK = threading.Lock()
IT_PATH_MARKERS = re.compile(r"(\(IT\)|[\\/_ -]IT[\\/_ -]|italia|gameforge)", re.IGNORECASE)


def erebus_home() -> Path:
    home = os.environ.get("EREBUS_HOME") or ""
    if home and os.path.isabs(home):
        return Path(home)
    return Path(os.environ.get("APPDATA") or Path.home()) / "Erebus"


def profiles_root() -> Path:
    return erebus_home() / "build_profiles"


def _atomic_write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1, sort_keys=True)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _read_json(path: Path) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def sha256_file(path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while block := fh.read(chunk):
            h.update(block)
    return h.hexdigest()


def pe_timestamp(path) -> int:
    try:
        with open(path, "rb") as fh:
            head = fh.read(0x400)
        e = int.from_bytes(head[0x3C:0x40], "little")
        return int.from_bytes(head[e + 8:e + 12], "little") if head[e:e + 4] == b"PE\x00\x00" else 0
    except OSError:
        return 0


def fingerprint(exe_path) -> dict:
    """{'path','size','mtime_ns','pe_timestamp','sha256'}; sha256 comes from the index when size+mtime match."""
    p = Path(exe_path)
    st = p.stat()
    index_file = profiles_root() / "fingerprints.json"
    ident = f"{str(p.resolve()).lower()}|{st.st_size}|{st.st_mtime_ns}"
    with _LOCK:
        index = _read_json(index_file)
        digest = index.get(ident)
    if not digest:
        digest = sha256_file(p)
        with _LOCK:
            index = _read_json(index_file)
            index[ident] = digest
            if len(index) > 64:                  # keep the index small: newest entries win
                index = dict(list(index.items())[-64:])
            _atomic_write(index_file, index)
    return {"path": str(p), "size": st.st_size, "mtime_ns": st.st_mtime_ns, "pe_timestamp": pe_timestamp(p),
            "sha256": digest}


def profile_key(fp: dict) -> str:
    if fp.get("sha256"):
        return fp["sha256"]
    return f"ts-{fp.get('pe_timestamp', 0):08x}-{fp.get('size', 0)}"


def detect_locale(exe_path) -> str:
    """'IT' for the Italian distribution (its install folder is marked), else 'US'."""
    return "IT" if IT_PATH_MARKERS.search(str(exe_path)) else "US"


@dataclass
class BuildProfile:
    key: str
    exe: dict
    locale: str = "US"
    layout: str = "us"                            # 'it' | 'us' (camera/GameClient AOB family that matched)
    participant_layout: str = ""                  # 'it' | 'legacy', confirmed by a live probe
    created: float = field(default_factory=time.time)
    updated: float = field(default_factory=time.time)
    erebus_version: str = ""
    classes: dict = field(default_factory=dict)   # name -> {'vtable_rva', 'source'}
    fields: dict = field(default_factory=dict)    # name -> {'value', 'source'}
    globals: dict = field(default_factory=dict)   # name -> {'rva', 'source'}
    hooks: dict = field(default_factory=dict)     # name -> {'rva', 'status'}
    notes: list = field(default_factory=list)
    schema: int = SCHEMA

    # ---- persistence ----
    @property
    def path(self) -> Path:
        return profiles_root() / f"{self.key}.json"

    def save(self) -> Path:
        self.updated = time.time()
        with _LOCK:
            _atomic_write(self.path, asdict(self))
        return self.path

    @classmethod
    def load(cls, key: str) -> Optional["BuildProfile"]:
        d = _read_json(profiles_root() / f"{key}.json")
        if not d or d.get("schema") != SCHEMA or d.get("key") != key:
            return None
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in known})

    # ---- queries ----
    def field_value(self, name: str) -> Optional[int]:
        v = self.fields.get(name)
        return v.get("value") if isinstance(v, dict) else None

    def vtable_rva(self, class_name: str) -> Optional[int]:
        v = self.classes.get(class_name)
        return v.get("vtable_rva") if isinstance(v, dict) else None

    def global_rva(self, name: str) -> Optional[int]:
        v = self.globals.get(name)
        return v.get("rva") if isinstance(v, dict) else None

    def short_hash(self) -> str:
        return self.key[:12]

    def summary(self) -> dict:
        def count(d, k):
            return sum(1 for v in d.values() if isinstance(v, dict) and v.get(k) is not None)
        return {"key": self.short_hash(), "locale": self.locale, "layout": self.layout,
                "participant_layout": self.participant_layout or "?",
                "classes": f"{count(self.classes, 'vtable_rva')}/{len(self.classes)}",
                "fields": f"{count(self.fields, 'value')}/{len(self.fields)}",
                "globals": f"{count(self.globals, 'rva')}/{len(self.globals)}",
                "hooks": f"{sum(1 for v in self.hooks.values() if v.get('status') == 'unique')}/{len(self.hooks)}"}


def load_or_create(exe_path, discover=None, erebus_version: str = "") -> BuildProfile:
    """Cached profile for this exe, or a new one filled by `discover(profile, exe_path)` and saved."""
    fp = fingerprint(exe_path)
    key = profile_key(fp)
    prof = BuildProfile.load(key)
    if prof is not None:
        return prof
    prof = BuildProfile(key=key, exe=fp, locale=detect_locale(exe_path), erebus_version=erebus_version)
    if discover is not None:
        discover(prof, exe_path)
    prof.save()
    return prof


def list_profiles() -> list[BuildProfile]:
    out = []
    root = profiles_root()
    if root.is_dir():
        for f in sorted(root.glob("*.json")):
            if f.name == "fingerprints.json":
                continue
            p = BuildProfile.load(f.stem)
            if p:
                out.append(p)
    return out
