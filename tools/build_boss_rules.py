"""Regenerate data/boss_rules.json: boss cheats from the Wizard101 Central Wiki + EN / IT names from the game files.

    .venv\\Scripts\\python tools\\build_boss_rules.py [--game "C:\\ProgramData\\KingsIsle Entertainment\\Wizard101(IT)"]
        [--out data\\boss_rules.json] [--cache .cache\\wiki_bosses] [--refresh] [--limit N] [--from-cache]
        [--import-export Wizard101+Central-export.xml] [--delay 0.5] [--no-game]

Developer-side only: Erebus never goes online for this while playing (the JSON ships inside erebus.exe).

1. Wiki (MediaWiki API https://wiki.wizard101central.com/wiki/api.php, clear User-Agent, one request at a time):
   every member of `Category:Cheating Bosses` (`cmcontinue` paging, non-creature / meta pages dropped), then the
   wikitext of 50 titles per request (`prop=revisions&rvprop=content&rvslots=main`) with a 0.5 s pause between
   batches. Every page is cached in `.cache/wiki_bosses/` (ignored by git): `--from-cache` rebuilds instantly without
   network, `--refresh` re-downloads, `--limit` stops after N bosses.
   If the API cannot be reached (e.g. the site's bot protection answers 403), pages saved by hand work too:
   Special:Export of the category in a browser -> `--import-export <file.xml>` fills the same cache.
2. Parser: boss name (without `Creature:`), world / location from the page templates, canonical wiki URL and the
   cheats (a `== Cheats ==` section at any level, or a `cheats` template parameter). Wiki markup is cleaned (links,
   templates such as {{School|..}} / {{Spell|..}} / {{Icon|..}}, HTML, bold / italic), the cheats are split into short
   points and each one is tagged forbidden / interrupt / round / phase / tip (src.boss_rules.classify); `summary` is one
   line for the compact banner.
3. Root.wad: the EN creature name is looked up in the game's creature name tables (`WizardMobs.lang`,
   `WCNameplates.lang`, any `*Mobs*` / `*Nameplate*` table of Locale/en-US); a hit gives the `lang_key`
   (`WizardMobs_00000032`) and the Italian name from Locale_it-Root.wad (same key). No certain hit: the boss is kept
   with its EN name and `lang_keys: []` (works on EN clients and in the manual search).
Without a wiki snapshot (no network, no cache, no export) the script still writes a valid file: a short curated list
of well-known cheating bosses WITHOUT rules (nothing invented), each pointing to its wiki page."""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import boss_rules as BR  # noqa: E402

API = "https://wiki.wizard101central.com/wiki/api.php"
CATEGORY = "Category:Cheating Bosses"
USER_AGENT = ("ErebusBossRulesBuilder/1.2.4 (offline boss-rules snapshot for a Wizard101 helper app; "
              "batched MediaWiki API reads, 50 titles per request, 0.5 s pause)")
BATCH = 50
DEFAULT_DELAY = 0.5
DEFAULT_GAME = r"C:\ProgramData\KingsIsle Entertainment\Wizard101(IT)"
ATTRIBUTION = ("Boss cheats: Wizard101 Central Wiki (https://wiki.wizard101central.com), Category:Cheating Bosses. "
               "Each record links its page; open it for the complete, up-to-date text.")
SKIP_PREFIXES = ("Category:", "Template:", "User:", "User talk:", "File:", "Image:", "Help:", "Talk:",
                 "Wizard101 Central Wiki:", "Wizard101 Central:", "MediaWiki:", "Special:", "Module:", "Portal:")
KEEP_PREFIXES = ("Creature:",)
CREATURE_TABLES = ("WizardMobs", "WCNameplates")              # first: the most specific creature name tables
CREATURE_TABLE_RX = re.compile(r"(mobs|nameplate)", re.I)
MAX_RULE = 400
MIN_RULE = 6

# No wiki snapshot at all: a few well-known cheating bosses, names + world only (no cheat text is ever invented here).
CURATED = (
    ("Shane von Shane", "Darkmoor"),
    ("Yevgeny NightCreeper", "Darkmoor"),
    ("Malistaire the Undying", "Darkmoor"),
    ("Xibalba", "Azteca"),
    ("Morganthe", "Khrysalis"),
)


# ====================================================================== wikitext cleaning
def _find_templates(text: str) -> list[tuple[int, int]]:
    """Top-level {{...}} spans (start, end) with proper nesting."""
    spans, depth, start, i = [], 0, -1, 0
    while i < len(text) - 1:
        two = text[i:i + 2]
        if two == "{{":
            if depth == 0:
                start = i
            depth += 1
            i += 2
            continue
        if two == "}}" and depth:
            depth -= 1
            i += 2
            if depth == 0:
                spans.append((start, i))
            continue
        i += 1
    return spans


def split_params(inner: str) -> list[str]:
    """'Name|a|b=c' -> ['Name', 'a', 'b=c'] splitting only at depth 0 ({{ }} and [[ ]] keep their pipes)."""
    out, cur, depth, i = [], [], 0, 0
    while i < len(inner):
        two = inner[i:i + 2]
        if two in ("{{", "[["):
            depth += 1
            cur.append(two)
            i += 2
            continue
        if two in ("}}", "]]") and depth:
            depth -= 1
            cur.append(two)
            i += 2
            continue
        if inner[i] == "|" and depth == 0:
            out.append("".join(cur))
            cur = []
            i += 1
            continue
        cur.append(inner[i])
        i += 1
    out.append("".join(cur))
    return out


def template_params(text: str) -> list[tuple[str, dict[str, str]]]:
    """[(template name, {param: raw value})] of every top-level template of the page (positional params as '1', '2')."""
    out = []
    for a, b in _find_templates(text):
        parts = split_params(text[a + 2:b - 2])
        name = parts[0].strip()
        params: dict[str, str] = {}
        pos = 0
        for p in parts[1:]:
            m = re.match(r"^\s*([A-Za-z0-9 _-]+?)\s*=(.*)$", p, re.S)
            if m:
                params[m.group(1).strip().lower()] = m.group(2).strip()
            else:
                pos += 1
                params[str(pos)] = p.strip()
        out.append((name, params))
    return out


_NOISE_TEMPLATES = {"clear", "-", "toc", "notoc", "br", "stub", "cleanup", "reflist", "clr", "-n"}


def _template_text(inner: str) -> str:
    parts = split_params(inner)
    name = parts[0].strip()
    low = name.lower()
    if low in _NOISE_TEMPLATES or low.startswith(("#", "infobox", "creatureinfobox", "navbox")):
        return ""
    positional = [p.strip() for p in parts[1:] if not re.match(r"^\s*[A-Za-z0-9 _-]+\s*=", p)]
    if positional:
        return positional[-1] if low in ("color", "colour", "font") else positional[0]
    return name.split(":")[-1]                                 # {{Pip}} -> 'Pip', {{Fire}} -> 'Fire'


def strip_templates(text: str) -> str:
    """Innermost first, so {{Spell|{{Icon|Fire}} Dragon}} -> 'Fire Dragon'."""
    rx = re.compile(r"\{\{([^{}]*)\}\}")
    for _ in range(20):
        new = rx.sub(lambda m: _template_text(m.group(1)), text)
        if new == text:
            break
        text = new
    return text.replace("{{", "").replace("}}", "")


def _link_text(m: re.Match) -> str:
    target, _bar, label = m.group(1).partition("|")
    t = target.strip()
    if re.match(r"^(file|image|category|media)\s*:", t, re.I):
        return ""
    if label.strip():
        return label.split("|")[-1].strip()
    t = t.lstrip(":")
    return re.sub(r"^[A-Za-z ]+:", "", t).split("#")[0].strip() or t


def clean_wikitext(text: str) -> str:
    """Wiki markup -> plain text (no raw residue): comments, templates, links, external links, bold / italic, HTML."""
    s = str(text or "")
    s = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    s = re.sub(r"<ref[^>]*/>", "", s, flags=re.I)
    s = re.sub(r"<ref[^>]*>.*?</ref>", "", s, flags=re.I | re.S)
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.I)
    s = strip_templates(s)
    for _ in range(3):
        s = re.sub(r"\[\[([^\[\]]*)\]\]", _link_text, s)
    s = re.sub(r"\[(https?://[^\s\]]+)\s+([^\]]+)\]", r"\2", s)
    s = re.sub(r"\[(https?://[^\s\]]+)\]", "", s)
    s = re.sub(r"'{2,5}", "", s)
    s = re.sub(r"</?[A-Za-z][^>]*>", "", s)
    s = html.unescape(s).replace("\xa0", " ")
    s = re.sub(r"__[A-Z]+__", "", s)
    s = re.sub(r"[ \t]+", " ", s)
    s = "\n".join(line.strip() for line in s.splitlines())
    return re.sub(r"\n{3,}", "\n\n", s).strip()


# ====================================================================== cheats extraction
_CHEAT_HEAD = re.compile(r"^(={2,5})\s*(?:boss\s+)?(cheats?|cheating|cheat information|cheat info)\s*:?\s*\1\s*$",
                         re.I | re.M)
_CHEAT_PARAM = re.compile(r"^(cheats?|cheating|cheatinfo|cheat info|cheatnotes|cheat notes)\d*$")


def cheats_section(wikitext: str) -> str:
    """Raw text of the `== Cheats ==` section (any heading level) up to the next heading of the same or a higher
    level; else the `cheats` parameter of the page's templates; '' when the page has none."""
    m = _CHEAT_HEAD.search(wikitext or "")
    if m:
        level = len(m.group(1))
        rest = wikitext[m.end():]
        nxt = re.search(r"^(={2,%d})[^=].*?\1\s*$" % level, rest, re.M)
        body = rest[:nxt.start()] if nxt else rest
        if body.strip():
            return body.strip()
    vals = []
    for _name, params in template_params(wikitext or ""):
        for k, v in params.items():
            if _CHEAT_PARAM.match(k.replace(" ", "")) and v.strip():
                vals.append(v.strip())
    return "\n".join(vals)


def _sentences(s: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z\"'(])", s)
    return [p.strip() for p in parts if p.strip()]


def split_rules(raw: str) -> list[str]:
    """Bullets / numbered items / <br> lines -> one point each; a long paragraph is split into sentences."""
    text = clean_wikitext(raw)
    items: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        line = re.sub(r"^[*#:;]+\s*", "", line).strip()
        line = re.sub(r"^[-•]\s+", "", line)
        if not line or re.match(r"^(=+.*=+|see also|notes?:?)$", line, re.I):
            continue
        if len(line) > 220:
            items.extend(_sentences(line))
        else:
            items.append(line)
    out = []
    for it in items:
        it = re.sub(r"\s+", " ", it).strip(" -–—:;")
        if len(it) < MIN_RULE:
            continue
        if len(it) > MAX_RULE:
            it = it[:MAX_RULE - 1].rstrip() + "…"
        out.append(it)
    return out


def page_name(title: str) -> str:
    t = re.sub(r"^creature\s*:\s*", "", str(title or ""), flags=re.I).strip()
    return re.sub(r"\s*\((?:creature|boss)\)\s*$", "", t, flags=re.I).strip()


_WORLD_KEYS = ("world",)
_LOC_KEYS = ("location", "area", "zone", "subarea", "dungeon", "instance")


def page_meta(wikitext: str) -> dict:
    world, location = "", ""
    for _name, params in template_params(wikitext or ""):
        for k in _WORLD_KEYS:
            if not world and params.get(k):
                world = clean_wikitext(params[k]).split("\n")[0].strip()
        for k in _LOC_KEYS:
            if not location and params.get(k):
                location = clean_wikitext(params[k]).split("\n")[0].strip()
    return {"world": world, "location": location}


def parse_page(title: str, wikitext: str) -> dict | None:
    """One wiki page -> a boss record (names_en, world, location, wiki_url, summary, rules), or None when it is not a
    creature page with cheats."""
    if not title or title.startswith(SKIP_PREFIXES) or re.match(r"^#redirect", wikitext or "", re.I):
        return None
    name = page_name(title)
    if not name:
        return None
    rules = BR.clean_rules([{"text": r} for r in split_rules(cheats_section(wikitext))])
    meta = page_meta(wikitext)
    return {"id": BR.slug(name), "names_en": [name], "names_it": [], "lang_keys": [], "aliases": [],
            "world": meta["world"], "location": meta["location"], "wiki_url": BR.wiki_url(title),
            "summary": BR.make_summary(rules), "rules": rules, "source": "wiki"}


# ====================================================================== wiki access (developer side only)
class WikiBlocked(RuntimeError):
    pass


def _session():
    import requests
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
    return s


def _api(session, params: dict) -> dict:
    r = session.get(API, params={**params, "format": "json", "formatversion": "2"}, timeout=30)
    ctype = r.headers.get("content-type", "")
    if r.status_code != 200 or "json" not in ctype:
        m = re.search(r"<title>(.*?)</title>", r.text or "", re.I | re.S)
        what = re.sub(r"\s+", " ", m.group(1)).strip() if m else (ctype or "no content type")
        if "cloudflare" in (r.text or "").lower() or r.headers.get("server", "").lower() == "cloudflare":
            what += " - Cloudflare bot protection"
        raise WikiBlocked(f"HTTP {r.status_code}: {what}")
    return r.json()


def wanted_title(title: str) -> bool:
    if title.startswith(KEEP_PREFIXES):
        return True
    return not title.startswith(SKIP_PREFIXES) and ":" not in title


def category_members(session, delay: float) -> list[str]:
    titles, cont = [], None
    while True:
        params = {"action": "query", "list": "categorymembers", "cmtitle": CATEGORY, "cmlimit": "500",
                  "cmtype": "page"}
        if cont:
            params["cmcontinue"] = cont
        data = _api(session, params)
        titles += [m["title"] for m in data.get("query", {}).get("categorymembers", []) if wanted_title(m["title"])]
        cont = (data.get("continue") or {}).get("cmcontinue")
        if not cont:
            return titles
        time.sleep(delay)


def fetch_wikitext(session, titles: list[str]) -> dict[str, str]:
    """{requested title: wikitext} for up to BATCH titles in one request (redirects followed)."""
    data = _api(session, {"action": "query", "prop": "revisions", "rvprop": "content", "rvslots": "main",
                          "redirects": "1", "titles": "|".join(titles)})
    q = data.get("query", {})
    back = {}
    for m in q.get("normalized", []) + q.get("redirects", []):
        back[m["to"]] = back.get(m["from"], m["from"])
    out = {}
    for p in q.get("pages", []):
        revs = p.get("revisions") or []
        if not revs:
            continue
        slot = (revs[0].get("slots") or {}).get("main") or {}
        out[back.get(p["title"], p["title"])] = slot.get("content") or revs[0].get("content") or ""
    return out


def _cache_file(cache: Path, title: str) -> Path:
    return cache / (re.sub(r"[^A-Za-z0-9._-]+", "_", title).strip("_")[:120] + ".json")


def cache_put(cache: Path, title: str, wikitext: str):
    cache.mkdir(parents=True, exist_ok=True)
    _cache_file(cache, title).write_text(json.dumps({"title": title, "wikitext": wikitext,
                                                     "fetched": int(time.time())}, ensure_ascii=False),
                                         encoding="utf-8")


def cache_get(cache: Path, title: str) -> str | None:
    try:
        return json.loads(_cache_file(cache, title).read_text(encoding="utf-8"))["wikitext"]
    except (OSError, ValueError, KeyError):
        return None


def cache_all(cache: Path) -> dict[str, str]:
    out = {}
    for p in sorted(cache.glob("*.json")) if cache.is_dir() else []:
        if p.name.startswith("_"):
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            out[d["title"]] = d["wikitext"]
        except (OSError, ValueError, KeyError):
            continue
    return out


def import_export(path: Path, cache: Path) -> list[str]:
    """MediaWiki Special:Export XML (saved from a browser) -> cache. Returns the imported titles."""
    import xml.etree.ElementTree as ET
    titles = []
    for _ev, el in ET.iterparse(str(path), events=("end",)):
        if el.tag.rsplit("}", 1)[-1] != "page":
            continue
        title = text = None
        for ch in el.iter():
            tag = ch.tag.rsplit("}", 1)[-1]
            if tag == "title":
                title = ch.text or ""
            elif tag == "text":
                text = ch.text or ""
        if title and text is not None and wanted_title(title):
            cache_put(cache, title, text)
            titles.append(title)
        el.clear()
    return titles


def download(cache: Path, refresh: bool, limit: int | None, delay: float) -> tuple[dict[str, str], str]:
    session = _session()
    members = category_members(session, delay)
    (cache / "_members.json").parent.mkdir(parents=True, exist_ok=True)
    (cache / "_members.json").write_text(json.dumps(members, ensure_ascii=False, indent=0), encoding="utf-8")
    if limit:
        members = members[:limit]
    pages = {t: w for t in members if not refresh and (w := cache_get(cache, t)) is not None}
    todo = [t for t in members if t not in pages]
    for i in range(0, len(todo), BATCH):
        chunk = todo[i:i + BATCH]
        got = fetch_wikitext(session, chunk)
        for t, w in got.items():
            cache_put(cache, t, w)
            pages[t] = w
        print(f"  wiki: {min(i + BATCH, len(todo))}/{len(todo)} pages")
        if i + BATCH < len(todo):
            time.sleep(delay)
    return pages, f"api {datetime.now(timezone.utc):%Y-%m-%d}"


# ====================================================================== Root.wad (game files, read only)
class GameNames:
    """EN creature name -> lang keys (+ IT names) from the game's lang tables."""

    def __init__(self, game: Path):
        from src.deck_view import WadIndex, parse_lang
        gd = Path(game) / "Data" / "GameData"
        root = WadIndex(gd / "Root.wad")
        loc_it = gd / "Locale_it-Root.wad"
        it_wad = WadIndex(loc_it) if loc_it.exists() else None
        names = [n for n in root.names() if n.startswith("Locale/en-US/") and n.endswith(".lang")]
        files = sorted((n.split("/")[-1][:-5] for n in names
                        if CREATURE_TABLE_RX.search(n.split("/")[-1])),
                       key=lambda f: (f not in CREATURE_TABLES, CREATURE_TABLES.index(f) if f in CREATURE_TABLES
                                      else 0, f))
        self.files = files
        self.en: dict[str, list[str]] = {}
        self.it: dict[str, str] = {}
        for f in files:
            table = parse_lang(root.get(f"Locale/en-US/{f}.lang"))
            it_name = f"Locale/it/{f}.lang"
            it_table = {}
            for w in (it_wad, root):
                if w is not None and it_name in w:
                    it_table = parse_lang(w.get(it_name))
                    if it_table:
                        break
            for k, v in table.items():
                n = BR.norm(v)
                if not n:
                    continue
                key = f"{f}_{k}"
                self.en.setdefault(n, [])
                if key not in self.en[n]:
                    self.en[n].append(key)
                iv = (it_table.get(k) or "").strip()
                if iv and iv.isprintable():
                    self.it[key] = iv

    def match(self, name: str) -> tuple[list[str], list[str]]:
        keys = self.en.get(BR.norm(name), [])
        its = []
        for k in keys:
            v = self.it.get(k)
            if v and v not in its:
                its.append(v)
        return list(keys), its


def cross_reference(records: list[dict], names: GameNames | None) -> tuple[int, int]:
    """Fill lang_keys / names_it / aliases in place. Returns (bosses with a lang key, bosses with an IT name)."""
    n_key = n_it = 0
    if names is None:
        return 0, 0
    for r in records:
        keys, its = [], []
        for n in r["names_en"]:
            k, i = names.match(n)
            keys += [x for x in k if x not in keys]
            its += [x for x in i if x not in its]
        r["lang_keys"] = keys
        r["names_it"] = its
        r["aliases"] = sorted({BR.norm(x) for x in r["names_en"] + its} - {""})
        n_key += bool(keys)
        n_it += bool(its)
    return n_key, n_it


# ====================================================================== main
def curated_records() -> list[dict]:
    return [{"id": BR.slug(n), "names_en": [n], "names_it": [], "lang_keys": [], "aliases": [], "world": w,
             "location": "", "wiki_url": BR.wiki_url("Creature:" + n), "summary": "", "rules": [], "source": "curated"}
            for n, w in CURATED]


def build(pages: dict[str, str]) -> list[dict]:
    recs: dict[str, dict] = {}
    for title, text in sorted(pages.items()):
        r = parse_page(title, text)
        if r is not None and r["id"] not in recs:
            recs[r["id"]] = r
    return list(recs.values())


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--game", default=DEFAULT_GAME, help="Wizard101 install (Root.wad) for the EN / IT names")
    ap.add_argument("--no-game", action="store_true", help="skip the Root.wad cross-reference")
    ap.add_argument("--out", default=str(ROOT / "data" / "boss_rules.json"))
    ap.add_argument("--cache", default=str(ROOT / ".cache" / "wiki_bosses"))
    ap.add_argument("--refresh", action="store_true", help="download every page again")
    ap.add_argument("--limit", type=int, default=None, help="only the first N bosses of the category")
    ap.add_argument("--from-cache", action="store_true", help="no network: rebuild from the local cache")
    ap.add_argument("--import-export", default=None, help="MediaWiki Special:Export XML saved from a browser")
    ap.add_argument("--delay", type=float, default=DEFAULT_DELAY, help="pause between API requests (s)")
    a = ap.parse_args(argv)
    cache = Path(a.cache)
    status, origin, error = "wiki", "", ""
    pages: dict[str, str] = {}
    if a.import_export:
        got = import_export(Path(a.import_export), cache)
        print(f"imported {len(got)} pages from {a.import_export}")
    if a.from_cache or a.import_export:
        pages, origin = cache_all(cache), "cache"
    else:
        try:
            pages, origin = download(cache, a.refresh, a.limit, max(0.4, a.delay))
        except Exception as e:                              # network / bot protection: say it, fall back
            error = f"{type(e).__name__}: {e}"
            print(f"WIKI UNREACHABLE: {error}", file=sys.stderr)
            pages, origin = cache_all(cache), "cache (wiki unreachable)"
    if a.limit:
        pages = dict(list(sorted(pages.items()))[:a.limit])
    records = build(pages)
    if not records:
        status = "curated"
        records = curated_records()
        print("no wiki snapshot: writing the curated boss list WITHOUT rules (nothing invented)", file=sys.stderr)
    names = None
    if not a.no_game:
        try:
            names = GameNames(Path(a.game))
        except Exception as e:
            print(f"Root.wad not readable ({type(e).__name__}: {e}): EN names only", file=sys.stderr)
    n_key, n_it = cross_reference(records, names)
    with_rules = sum(1 for r in records if r["rules"])
    out = {"schema": BR.SCHEMA, "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "status": status, "source": {"wiki": API, "category": CATEGORY, "origin": origin or "none",
                                         "error": error, "game_tables": names.files if names else []},
           "attribution": ATTRIBUTION,
           "counts": {"bosses": len(records), "with_rules": with_rules, "lang_keys": n_key, "names_it": n_it},
           "bosses": sorted(records, key=lambda r: r["id"])}
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(records)} bosses ({with_rules} with rules, status {status}), {n_key} with a lang key, "
          f"{n_it} with an Italian name -> {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
