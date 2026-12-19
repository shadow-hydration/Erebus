"""Boss Rules (v1.2.4): local database of boss cheats + live matcher for the always-on-top popup.

Data (100 % offline while playing):
  * shipped `data/boss_rules.json`, built by `tools/build_boss_rules.py` from the Wizard101 Central Wiki (MediaWiki API,
    `Category:Cheating Bosses`) and cross-referenced with the game's own `Root.wad` lang tables (EN / IT names,
    `WizardMobs_*` / `WCNameplates_*` lang keys);
  * the user's `boss_rules_custom.json` in the Erebus data folder (never in the repo): new bosses, translations, own
    rules. A custom record with rules replaces the shipped rules of that boss; names / keys are added.

Live detection (GUI side, from two client signals the backend already sends):
  a) the tracked quest (`quest_progress_changed`): its title and the text / madlib arguments of its active goals
     (a goal argument that is a lang key is matched as a key);
  b) the tracked client's duel (`duel_live`): every enemy's lang key first, then its name (IT / EN, normalized).
`BossWatch` keeps the anti-spam state: one alert per boss per context (same duel, same zone + quest goal); closing
it (or letting it time out) keeps it away until the duel / zone / quest changes. Opening a boss by hand always works.

Pure module (no Qt, no game access): unit tested."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable

SCHEMA = 1
TAGS = ("forbidden", "interrupt", "round", "phase", "tip")
TAG_PRIORITY = {t: i for i, t in enumerate(TAGS)}
TIMEOUT_RANGE = (5, 30)
DEFAULT_TIMEOUT_S = 12
MIN_NAME_LEN = 4                    # a normalized name shorter than this is never searched inside a text
SUMMARY_MAX = 140
CUSTOM_FILE = "boss_rules_custom.json"
WIKI_BASE = "https://wiki.wizard101central.com/wiki/"
_LANG_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9-]*_[0-9A-Fa-f]{4,}$")


# ====================================================================== text helpers
def norm(s) -> str:
    """Matching key: accents removed, lower case, punctuation -> space, single spaces; a 'Creature:' prefix and a
    trailing '(Rank n)' / '#2' tag are dropped. 'Malìstaire  l'Immortale!' -> 'malistaire l immortale'."""
    s = str(s or "")
    s = re.sub(r"^\s*creature\s*:\s*", "", s, flags=re.I)
    s = re.sub(r"\s*(\([^)]*\)|#\d+)\s*$", "", s)
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).lower()
    s = re.sub(r"[^0-9a-z]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def is_lang_key(s) -> bool:
    return isinstance(s, str) and bool(_LANG_KEY.match(s.strip()))


def clamp_timeout(v) -> int:
    if isinstance(v, bool):
        return DEFAULT_TIMEOUT_S
    try:
        f = float(v)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT_S
    if f != f:
        return DEFAULT_TIMEOUT_S
    return int(min(TIMEOUT_RANGE[1], max(TIMEOUT_RANGE[0], round(f))))


def wiki_url(title: str) -> str:
    from urllib.parse import quote
    t = str(title or "").strip()
    if t and ":" not in t.split("/")[0]:
        t = "Creature:" + t
    return WIKI_BASE + quote(t.replace(" ", "_"), safe=":/()'!,_-.")


# ====================================================================== rule classification
_RX = {
    "forbidden": re.compile(
        r"\b(do not|don'?t|never|avoid|must not|should not|shouldn'?t|cannot|can'?t|not allowed|forbidden|"
        r"punish\w*|no (blades?|traps?|heals?|healing|shields?|feints?|auras?|globals?|wards?|charms?|minions?|"
        r"prisms?|dispels?|stuns?)|if (you|anyone|a player|someone) (casts?|uses?|heals?|blades?|traps?|"
        r"shields?|feints?|stuns?|prisms?|dispels?)|whoever (casts?|uses?))\b", re.I),
    "interrupt": re.compile(
        r"\b(interrupt\w*|immediately|instantly|in response|responds?|counters?|goes? first|out of turn|"
        r"before (you|your|the players?) (can )?(cast|act)|late(ly)? cast|whenever|every time|each time)\b", re.I),
    "round": re.compile(
        r"\b(rounds?|turns?|first round|start of (the )?(battle|duel|fight)|beginning of (the )?(battle|duel|fight)|"
        r"every (other|\d+(st|nd|rd|th)?) (round|turn)s?)\b", re.I),
    "phase": re.compile(
        r"(\d+\s?%|\bpercent\b|\bhealth\b|\bhp\b|\bbelow\b|\bhalf\b|\bdefeated\b|\bdies\b|\bdie\b|\bdeath of\b|"
        r"\bkilled\b|\bminions?\b|\bsummons?\b|\bphase\b|\brevives?\b|\brespawns?\b)", re.I),
}
# Italian wording of the user's own rules (boss_rules_custom.json); matched on accent-free text (norm-like).
_RX_IT = {
    "forbidden": re.compile(
        r"\b(non (lanciare|usare|curare|curarti|mettere|attaccare|giocare)|mai|evita\w*|vietat\w*|proibit\w*|"
        r"punisc\w*|niente (lame|trappole|cure|scudi|finte|aure|globali|prismi|stordimenti)|"
        r"se (lanci|usi|curi|qualcuno (lancia|usa|cura)))\b", re.I),
    "interrupt": re.compile(
        r"\b(interromp\w*|interrupt|subito|immediatamente|all'istante|in risposta|risponde|ogni volta|"
        r"fuori turno|va per primo)\b", re.I),
    "round": re.compile(r"\b(round|turn[oi]|inizio (della battaglia|del duello|dello scontro))\b", re.I),
    "phase": re.compile(
        r"(\d+\s?%|\b(salute|vita|sotto|meta|sconfitt\w*|muore|morto|uccis\w*|scagnozz\w*|servitor\w*|evoca\w*|"
        r"fase|resuscit\w*|rinasc\w*)\b)", re.I),
}


def classify(text: str) -> str:
    """Automatic tag of one cheat line: forbidden > interrupt > round > phase > tip (first rule that matches;
    English wiki wording, or the Italian wording of a custom rule)."""
    s = str(text or "")
    plain = "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch))
    for tag in ("forbidden", "interrupt", "round", "phase"):
        if _RX[tag].search(s) or _RX_IT[tag].search(plain):
            return tag
    return "tip"


def make_summary(rules: list[dict], limit: int = SUMMARY_MAX) -> str:
    """One line for the compact banner: the two most important rules (forbidden, then interrupt, ...), shortened."""
    if not rules:
        return ""
    ranked = sorted(enumerate(rules), key=lambda ir: (TAG_PRIORITY.get(ir[1].get("tag"), 9), ir[0]))
    parts = [re.sub(r"\s+", " ", str(r.get("text") or "")).strip() for _i, r in ranked[:2]]
    s = " · ".join(p.rstrip(".") for p in parts if p)
    return s if len(s) <= limit else s[:limit - 1].rstrip(" ,;:·") + "…"


def clean_rules(rules) -> list[dict]:
    out, seen = [], set()
    for r in rules or []:
        if isinstance(r, str):
            r = {"text": r}
        if not isinstance(r, dict):
            continue
        text = re.sub(r"\s+", " ", str(r.get("text") or "")).strip()
        if not text or norm(text) in seen:
            continue
        seen.add(norm(text))
        tag = r.get("tag") if r.get("tag") in TAGS else classify(text)
        out.append({"text": text, "tag": tag})
    return out


def parse_rule_lines(text: str) -> list[dict]:
    """Rules typed in the Quests page editor: one per line, optional '[tag]' prefix (forbidden / interrupt / round /
    phase / tip, or their Italian badge names), else classified automatically."""
    aliases = {"vietato": "forbidden", "fase": "phase", "consiglio": "tip", "turno": "round"}
    out = []
    for line in str(text or "").splitlines():
        line = line.strip().lstrip("*-•").strip()
        if not line:
            continue
        m = re.match(r"^\[(\w+)\]\s*(.+)$", line)
        tag = None
        if m:
            k = m.group(1).lower()
            tag = k if k in TAGS else aliases.get(k)
            if tag:
                line = m.group(2).strip()
        out.append({"text": line, "tag": tag or classify(line)})
    return clean_rules(out)


# ====================================================================== records
def _strs(v) -> list[str]:
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, (list, tuple)):
        return []
    out = []
    for x in v:
        x = re.sub(r"\s+", " ", str(x or "")).strip()
        if x and x not in out:
            out.append(x)
    return out


def slug(name: str) -> str:
    return norm(name).replace(" ", "-")


@dataclass
class BossRecord:
    id: str
    names_en: list[str] = field(default_factory=list)
    names_it: list[str] = field(default_factory=list)
    lang_keys: list[str] = field(default_factory=list)
    aliases: list[str] = field(default_factory=list)
    world: str = ""
    location: str = ""
    wiki_url: str = ""
    summary: str = ""
    rules: list[dict] = field(default_factory=list)
    source: str = "wiki"            # wiki | curated | custom | wiki+custom
    hidden: bool = False            # a custom record can hide a shipped boss

    @staticmethod
    def from_json(d: dict, source: str = "") -> "BossRecord | None":
        if not isinstance(d, dict):
            return None
        en, it = _strs(d.get("names_en") or d.get("name")), _strs(d.get("names_it"))
        rid = str(d.get("id") or slug((en or it or [""])[0]))
        if not rid or not (en or it):
            return None
        rules = clean_rules(d.get("rules"))
        return BossRecord(rid, en, it, [k for k in _strs(d.get("lang_keys")) if is_lang_key(k)], _strs(d.get("aliases")),
                          str(d.get("world") or ""), str(d.get("location") or ""), str(d.get("wiki_url") or ""),
                          str(d.get("summary") or "") or make_summary(rules), rules,
                          str(source or d.get("source") or "wiki"), d.get("hidden") is True)

    def to_json(self) -> dict:
        return asdict(self)

    def names(self) -> list[str]:
        return [*self.names_en, *self.names_it, *self.aliases]

    def display_name(self, lang: str = "en") -> str:
        first = (self.names_it if str(lang or "").startswith("it") else []) or self.names_en or self.names_it
        return first[0] if first else self.id

    def url(self) -> str:
        return self.wiki_url or (wiki_url(self.names_en[0]) if self.names_en else "")


def merge_record(base: BossRecord | None, custom: BossRecord) -> BossRecord:
    """Custom over shipped: names / keys / aliases added, non-empty fields and a non-empty rule list replace."""
    if base is None:
        custom.source = "custom"
        return custom
    out = BossRecord(base.id, _strs(base.names_en + custom.names_en), _strs(base.names_it + custom.names_it),
                     _strs(base.lang_keys + custom.lang_keys), _strs(base.aliases + custom.aliases),
                     custom.world or base.world, custom.location or base.location, custom.wiki_url or base.wiki_url,
                     "", custom.rules or base.rules, f"{base.source}+custom", custom.hidden)
    if custom.rules:
        out.summary = custom.summary or make_summary(custom.rules)
    else:
        out.summary = custom.summary or base.summary
    return out


# ====================================================================== database
def bundled_path() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1])) / "data" / "boss_rules.json"


def custom_path() -> Path:
    from src import app_dirs
    return app_dirs.app_data_dir() / CUSTOM_FILE


def _read(path: Path | None) -> dict:
    if path is None:
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


class BossDB:
    def __init__(self, bundled: Path | None = None, custom: Path | None = None, *, load: bool = True):
        self.bundled = bundled if bundled is not None else bundled_path()
        self.custom = custom if custom is not None else custom_path()
        self.meta: dict = {}
        self.records: dict[str, BossRecord] = {}
        self._bundled_raw: dict = {}
        self._custom_raw: list[dict] = []
        self._by_key: dict[str, str] = {}
        self._by_name: dict[str, str] = {}
        self._names_sorted: list[tuple[str, str]] = []
        if load:
            self.reload()

    @classmethod
    def from_data(cls, bundled: dict, custom: dict | None = None) -> "BossDB":
        """In-memory database (tests, preview): the custom layer is kept in memory only."""
        db = cls(Path("."), Path("."), load=False)
        db.custom = None
        db._load_dicts(bundled or {}, custom or {})
        return db

    def reload(self):
        self._load_dicts(_read(self.bundled), _read(self.custom))

    def _load_dicts(self, bundled: dict, custom: dict):
        self._bundled_raw = bundled
        self.meta = {k: v for k, v in bundled.items() if k != "bosses"}
        recs: dict[str, BossRecord] = {}
        for d in bundled.get("bosses") or []:
            r = BossRecord.from_json(d)
            if r is not None:
                recs[r.id] = r
        self._custom_raw = [d for d in custom.get("bosses") or [] if isinstance(d, dict)]
        for d in self._custom_raw:
            if d.get("hidden") is True and d.get("id") and str(d["id"]) in recs:
                recs[str(d["id"])].hidden = True                 # {"id": ..., "hidden": true}: hide a shipped boss
                continue
            c = BossRecord.from_json(d, "custom")
            if c is None:
                continue
            base = recs.get(c.id) or self._find(recs, c)
            merged = merge_record(base, c)
            if base is not None and base.id != merged.id:
                recs.pop(base.id, None)
            recs[merged.id] = merged
        self.records = {k: r for k, r in recs.items() if not r.hidden}
        self._index()

    @staticmethod
    def _find(recs: dict[str, BossRecord], c: BossRecord) -> BossRecord | None:
        keys, names = set(c.lang_keys), {norm(n) for n in c.names() if norm(n)}
        for r in recs.values():
            if keys & set(r.lang_keys) or names & {norm(n) for n in r.names()}:
                return r
        return None

    def _index(self):
        self._by_key, self._by_name = {}, {}
        for r in self.records.values():
            for k in r.lang_keys:
                self._by_key.setdefault(k.lower(), r.id)
            for n in r.names():
                if norm(n):
                    self._by_name.setdefault(norm(n), r.id)
        self._names_sorted = sorted(((n, i) for n, i in self._by_name.items() if len(n) >= MIN_NAME_LEN),
                                    key=lambda ni: -len(ni[0]))

    # ---- lookups ----
    def __len__(self) -> int:
        return len(self.records)

    def get(self, rid: str) -> BossRecord | None:
        return self.records.get(rid)

    def match_key(self, key) -> BossRecord | None:
        if not is_lang_key(key):
            return None
        rid = self._by_key.get(str(key).strip().lower())
        return self.records.get(rid) if rid else None

    def match_name(self, name) -> BossRecord | None:
        rid = self._by_name.get(norm(name))
        return self.records.get(rid) if rid else None

    def match_text(self, text) -> BossRecord | None:
        """Longest boss name (IT / EN / alias) contained as whole words in `text` (quest title / goal text)."""
        hay = f" {norm(text)} "
        if len(hay) < MIN_NAME_LEN + 2:
            return None
        for n, rid in self._names_sorted:
            if f" {n} " in hay:
                return self.records.get(rid)
        return None

    def worlds(self) -> list[str]:
        return sorted({r.world for r in self.records.values() if r.world}, key=str.lower)

    def search(self, query: str = "", world: str = "") -> list[BossRecord]:
        words = norm(query).split()
        out = []
        for r in self.records.values():
            if world and r.world != world:
                continue
            hay = " ".join(norm(x) for x in (*r.names(), r.world, r.location))
            if all(w in hay for w in words):
                out.append(r)
        return sorted(out, key=lambda r: (not r.rules, r.display_name().lower()))

    def first_with_rules(self) -> BossRecord | None:
        return next((r for r in self.search() if r.rules), None)

    # ---- user file ----
    def custom_records(self) -> list[dict]:
        return [dict(d) for d in self._custom_raw]

    def save_custom(self, rec: dict) -> BossRecord:
        """Add / replace one record of the user's boss_rules_custom.json (atomic write, previous file kept as .bak)."""
        c = BossRecord.from_json(rec, "custom")
        if c is None:
            raise ValueError("a boss needs at least one name")
        raw = [d for d in self._custom_raw if str(d.get("id") or slug((_strs(d.get("names_en")) or
                                                                      _strs(d.get("names_it")) or [""])[0])) != c.id]
        entry = {k: v for k, v in c.to_json().items() if k not in ("source",) and v not in ("", [], False)}
        entry["id"] = c.id
        entry["updated"] = round(time.time(), 1)
        raw.append(entry)
        self._write_custom(raw)
        return self.records.get(c.id) or c

    def delete_custom(self, rid: str) -> bool:
        raw = [d for d in self._custom_raw if str(d.get("id") or "") != rid]
        if len(raw) == len(self._custom_raw):
            return False
        self._write_custom(raw)
        return True

    def _write_custom(self, raw: list[dict]):
        if self.custom is None:
            self._load_dicts(self._bundled_raw, {"bosses": raw})
            return
        path = Path(self.custom)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"schema": SCHEMA, "bosses": raw}, ensure_ascii=False, indent=1), encoding="utf-8")
        if path.exists():
            try:
                shutil.copyfile(path, path.with_suffix(".json.bak"))
            except OSError:
                pass
        os.replace(tmp, path)
        self.reload()


# ====================================================================== live matcher + anti-spam
@dataclass
class Hit:
    record: BossRecord
    source: str                     # quest | duel | manual
    context: tuple
    via: str                        # key | name | text
    matched: str = ""


def _goals(tracked: dict) -> list[dict]:
    return [g for g in tracked.get("goals") or [] if isinstance(g, dict)]


def _goal_strings(tracked: dict) -> tuple[list[str], list[str]]:
    """(lang keys, texts) of the tracked quest: its title, then every goal's text and madlib arguments (raw lang keys
    and resolved names). The client's goal status flag is not trusted: all goals of the tracked quest are read."""
    keys, texts = [], []
    if not isinstance(tracked, dict):
        return keys, texts
    for v in (tracked.get("title"),):
        if isinstance(v, str) and v.strip():
            texts.append(v)
    for g in _goals(tracked):
        for v in [g.get("text"), *(g.get("args") or []), *(g.get("arg_text") or [])]:
            if not isinstance(v, str) or not v.strip():
                continue
            v = v.strip()
            bucket = keys if is_lang_key(v) else texts
            if v not in bucket:
                bucket.append(v)
    return keys, texts


class BossWatch:
    def __init__(self, db: BossDB):
        self.db = db
        self._shown: dict[str, tuple] = {}
        self._duel_n = 0
        self._in_duel = False
        self.zone = ""

    def reset(self):
        self._shown.clear()

    # ---- signals ----
    def on_quest(self, payload: dict) -> Hit | None:
        if not isinstance(payload, dict) or not payload.get("ok"):
            return None
        tracked = payload.get("tracked") if isinstance(payload.get("tracked"), dict) else None
        self.zone = str(payload.get("zone") or self.zone)
        if not tracked:
            return None
        keys, texts = _goal_strings(tracked)
        goals = tuple(sorted(str(g.get("key") or g.get("id") or "") for g in _goals(tracked)))
        ctx = ("quest", self.zone, str(tracked.get("key") or tracked.get("id") or ""), goals)
        for k in keys:
            r = self.db.match_key(k)
            if r is not None:
                return self._offer(Hit(r, "quest", ctx, "key", k))
        for txt in texts:
            r = self.db.match_name(txt) or self.db.match_text(txt)
            if r is not None:
                return self._offer(Hit(r, "quest", ctx, "text", txt))
        return None

    def on_duel(self, payload: dict) -> Hit | None:
        if not isinstance(payload, dict):
            return None
        fight = payload.get("in_battle") is True
        if fight and not self._in_duel:
            self._duel_n += 1                               # a new duel: a new context
        self._in_duel = fight
        if payload.get("zone"):
            self.zone = str(payload["zone"])
        if not fight:
            return None
        ctx = ("duel", str(payload.get("client") or ""), self.zone, self._duel_n)
        enemies = [e for e in payload.get("enemies") or [] if isinstance(e, dict)]
        for e in enemies:                                   # lang key first: same on IT / EN clients
            r = self.db.match_key(e.get("key"))
            if r is not None:
                return self._offer(Hit(r, "duel", ctx, "key", str(e.get("key"))))
        for e in enemies:
            r = self.db.match_name(e.get("name"))
            if r is not None:
                return self._offer(Hit(r, "duel", ctx, "name", str(e.get("name") or "")))
        return None

    # ---- anti-spam ----
    def _offer(self, hit: Hit) -> Hit | None:
        if self._shown.get(hit.record.id) == hit.context:
            return None                                     # already shown / closed in this duel / zone / quest
        self._shown[hit.record.id] = hit.context
        return hit

    def dismiss(self, rid: str, context: tuple | None = None):
        """✕ / 'I read it': keep it away for the context it was shown in (or the last one recorded)."""
        if context is not None:
            self._shown[rid] = context

    def suppressed(self, rid: str, context: tuple) -> bool:
        return self._shown.get(rid) == context


def preview_record(lang: str = "en", db: BossDB | None = None, tl=None) -> BossRecord:
    """Settings -> 'Preview popup': a real boss with rules when the database has one, else a labelled example
    (example text only, no boss: nothing is invented)."""
    r = db.first_with_rules() if db is not None else None
    if r is not None:
        return r
    tl = tl or (lambda k, **kw: k)
    rules = [{"text": str(tl(f"bossrules.preview.rule_{t}")), "tag": t} for t in TAGS]
    return BossRecord("__preview__", [str(tl("bossrules.preview.name"))], [], [], [], "", "", "",
                      str(tl("bossrules.preview.summary")), rules, "preview")
