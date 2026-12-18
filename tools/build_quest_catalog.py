"""Regenerate data/quest_catalog.json from the game's own files (run after a game patch).

    .venv\\Scripts\\python tools\\build_quest_catalog.py --game "C:\\ProgramData\\KingsIsle Entertainment\\Wizard101(IT)"
        [--types %APPDATA%\\Erebus\\types\\Wizard_1_620_0_Live.json] [--out data\\quest_catalog.json] [--no-names]

Reads Root.wad `Badges/**.xml` with katsuba + the wiztype TypeList Erebus already caches (entity_collision), the
exterior zone folders from the GameData wad file names (`<World>-<Zone>[-<Sub>...].wad`, interiors excluded), the
quest names / QuestTitle keys of every world wad's zone files (v1.2.3, zone_quest_refs, ~20 s) and - unless
--no-names - the quest titles (Locale/<en-US|it>/QuestTitle.lang) and the game's world / zone display names.
Catalog version 2 (see src/quest_counts.py). Read-only: no game process is touched."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import quest_counts as QC  # noqa: E402

DOC = ("Quests per world from the game files (Root.wad Badges/**). Side quests: every leaf of the 'Finish all <World> "
       "side quests' badges (complete list). Main quests: the client ships no per-quest list; the badges name the last "
       "quest of each storyline chapter (AH-FLOOD-MAIN-013) and quests are numbered per chapter, so 001..013 are "
       "listed - the ones only implied by the number are 'derived' (no title). Chapters no badge names are missing. "
       "An OR group (one quest per school) counts once. zones: Zxx zones (interiors count with their zone) or folder "
       "paths for older worlds; quests whose code matches no single zone are counted in the world only. Completed "
       "quests are not stored by the client: Erebus tracks them locally per character. v1.2.3: the zone files "
       "(gamedata.bin / triggers.xml) add the QuestTitle key of main quests no badge names and the chapters no badge "
       "names; 'chain' = storyline order per world (quest numbers inside a chapter, numbered zones in number order; "
       "older worlds: inside each chapter only). Root.wad has no quest templates / prerequisite graph. Regenerate with "
       "tools/build_quest_catalog.py.")

LOCALES = {"en": "en-US", "it": "it"}


def _plain(x):
    if isinstance(x, dict):
        return {k: _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_plain(v) for v in x]
    if isinstance(x, (bytes, bytearray)):
        return bytes(x).decode("latin-1", "replace")
    if isinstance(x, (int, float, str, bool)) or x is None:
        return x
    try:
        return {k: _plain(v) for k, v in dict(x).items()}
    except Exception:
        return repr(x)


def zone_folders(gamedata: Path) -> dict[str, list[str]]:
    """{world dir: exterior folder paths relative to the world} from `<World>-<A>[-<B>...].wad` names."""
    out: dict[str, set[str]] = {}
    for p in gamedata.glob("*.wad"):
        parts = p.stem.split("-")
        if len(parts) < 2 or parts[1].lower() == "interiors" or parts[-1].endswith("WorldData"):
            continue
        if not any("_" in s for s in parts[1:]):
            continue
        out.setdefault(parts[0], set()).add("/".join(parts[1:]))
    return {k: sorted(v) for k, v in out.items()}


_REF_RX = re.compile(rb"(?<![A-Za-z0-9-])([A-Za-z]{2,3}-[A-Za-z0-9]+-(?:MAIN|SIDE)-\d{3}(?:-[A-Za-z0-9]+)?)"
                     rb"(_Complete)?(?![A-Za-z0-9])")


def scan_quest_refs(blob: bytes, titles: dict[str, set], mentioned: set):
    """v1.2.3: quest names in one serialized zone file. Requirement nodes store `<quest>_Complete` (m_entryName) and,
    right after it, the quest's `QuestTitle_*` lang key (m_displayName: u32 bit size, u32 property hash, u16 length,
    text) - the same key the client reports as the active quest's name_lang_key. Every name is also collected."""
    for m in _REF_RX.finditer(blob):
        entry = m.group(1).decode("ascii")
        mentioned.add(entry)
        if not m.group(2):
            continue
        p = m.end()
        if p + 10 > len(blob):
            continue
        n = int.from_bytes(blob[p + 8:p + 10], "little")
        s = blob[p + 10:p + 10 + n]
        if 12 <= n <= 40 and s.startswith(b"QuestTitle_") and re.fullmatch(rb"QuestTitle_[0-9A-Za-z]+", s):
            titles.setdefault(entry, set()).add(s.decode("ascii"))


def zone_quest_refs(gamedata: Path) -> dict:
    """{'titles': {quest: [QuestTitle keys]}, 'mentioned': [quest names]} from every world wad's .bin / .xml files
    (zone data, triggers). Housing and test wads are skipped."""
    from src.deck_view import WadIndex
    titles: dict[str, set] = {}
    mentioned: set = set()
    for wad in sorted(gamedata.glob("*.wad")):
        if "-" not in wad.stem or wad.stem.lower().startswith(("housing", "locale", "root")):
            continue
        try:
            idx = WadIndex(wad)
        except Exception:
            continue
        for name in list(idx._files):
            if not name.lower().endswith((".bin", ".xml")):
                continue
            try:
                scan_quest_refs(idx.get(name), titles, mentioned)
            except Exception:
                continue
    return {"titles": {k: sorted(v) for k, v in sorted(titles.items())}, "mentioned": sorted(mentioned)}


def _lang_table(root, gamedata: Path, locale: str, langfile: str) -> dict[str, str]:
    """A .lang table: the localized client's own `Locale_<xx>-Root.wad` first (the IT client keeps the up-to-date
    Italian files there; katsuba rejects its CRC, the project's WadIndex reads it), then Root.wad."""
    from src.deck_view import WadIndex, parse_lang
    name = f"Locale/{locale}/{langfile}.lang"
    loc_wad = gamedata / f"Locale_{locale.split('-')[0]}-Root.wad"
    if loc_wad.exists():
        try:
            idx = WadIndex(loc_wad)
            if name in idx._files:
                return parse_lang(idx.get(name))
        except Exception:
            pass
    try:
        return parse_lang(bytes(root[name]))
    except Exception:
        return {}


def add_names(cat: dict, root, gamedata: Path, type_list) -> dict:
    """Quest titles from QuestTitle.lang, world names from WorldNames.lang, zone names from each zone wad's
    gamedata.bin `m_zoneDisplayName` (en + it); missing ones stay absent (the app cleans the folder name)."""
    from katsuba.op import Serializer, SerializerOptions
    from katsuba.wad import Archive
    wopts = SerializerOptions(); wopts.shallow = False; wopts.skip_unknown_types = True
    ser = Serializer(wopts, type_list)                   # gamedata.bin: plain flags (see entity_collision)
    tables: dict[tuple[str, str], dict] = {}

    def table(locale: str, f: str) -> dict:
        if (locale, f) not in tables:
            tables[(locale, f)] = _lang_table(root, gamedata, locale, f)
        return tables[(locale, f)]

    def lang(token: str, locale: str) -> str | None:
        if not token or "_" not in token:
            return None
        f, key = token.split("_", 1)
        v = (table(locale, f).get(key) or "").strip()
        return v or None

    def zone_token(wdir: str, rel: str) -> str:
        wad = gamedata / f"{wdir}-{rel.replace('/', '-')}.wad"
        if not wad.exists():
            return ""
        flags = ser.flags
        try:
            data = _plain(Archive.mmap(str(wad)).deserialize("gamedata.bin", ser))
            return str(data.get("m_zoneDisplayName") or "") if isinstance(data, dict) else ""
        except Exception:
            return ""
        finally:
            ser.flags = flags

    for _code, w in cat["worlds"].items():
        for q in w["quests"]:
            names = {k: v for k, loc in LOCALES.items() if (v := lang(q.get("title", ""), loc))}
            if names:
                q["names"] = names
        wn = {k: v for k, loc in LOCALES.items()
              if (v := (table(loc, "WorldNames").get(w["world_dir"]) or "").strip())}
        if wn:
            w["names"] = wn
        for _key, z in w["zones"].items():
            tok = zone_token(w["world_dir"], z["dir"])
            zn = {k: v for k, loc in LOCALES.items() if (v := lang(tok, loc))}
            if zn:
                z["names"] = zn
    return cat


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--game", required=True)
    ap.add_argument("--types", default=str(Path(os.environ.get("APPDATA", "")) / "Erebus" / "types"))
    ap.add_argument("--out", default=str(QC.data_path()))
    ap.add_argument("--no-names", action="store_true")
    a = ap.parse_args(argv)
    from katsuba.op import STATEFUL_FLAGS, Serializer, SerializerOptions, TypeList
    from katsuba.wad import Archive
    types = Path(a.types)
    if types.is_dir():
        types = max(types.glob("*.json"), key=lambda p: p.stat().st_mtime)
    opts = SerializerOptions(); opts.flags |= STATEFUL_FLAGS; opts.shallow = False; opts.skip_unknown_types = True
    type_list = TypeList.open(str(types))
    ser = Serializer(opts, type_list)
    gamedata = Path(a.game) / "Data" / "GameData"
    root = Archive.mmap(str(gamedata / "Root.wad"))
    badges, bad = {}, 0
    for path in root.iter_glob("Badges/**/*.xml"):
        flags = ser.flags
        try:
            obj = _plain(root.deserialize(path, ser))
        except Exception:
            bad += 1
            continue
        finally:
            ser.flags = flags
        name = obj.get("m_badgeName") if isinstance(obj, dict) else None
        if name:
            badges[name] = obj
    client = re.sub(r"\.json$", "", types.name)
    refs = zone_quest_refs(gamedata)
    cat = QC.build_catalog(badges, zone_folders(gamedata), client=client, doc=DOC, zone_quests=refs)
    if not a.no_names:
        add_names(cat, root, gamedata, type_list)
    Path(a.out).write_text(json.dumps(cat, indent=1, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    nq = nz = 0
    for code, w in sorted(cat["worlds"].items()):
        nq += w["total"]
        nz += len(w["zones"])
        zones = ", ".join(f"{k}={z['total']}" for k, z in w["zones"].items())
        print(f"{code:4} {w['world_dir']:12} total={w['total']:>3} (main {w['main']}, side {w['side']})  "
              f"zones[{len(w['zones'])}]: {zones}  unassigned: {w['unmapped']}")
    print(f"{len(badges)} badges read ({bad} unreadable), {len(cat['worlds'])} worlds, {nz} zones, {nq} quests "
          f"-> {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
