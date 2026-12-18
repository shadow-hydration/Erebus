"""Regenerate data/quest_catalog.json from the game's own badge templates (run after a game patch).

    .venv\\Scripts\\python tools\\build_quest_catalog.py --game "C:\\ProgramData\\KingsIsle Entertainment\\Wizard101(IT)"
        [--types %APPDATA%\\Erebus\\types\\Wizard_1_620_0_Live.json] [--out data\\quest_catalog.json]

Reads Root.wad `Badges/**.xml` with katsuba + the wiztype TypeList Erebus already caches (entity_collision), and the
zone folder names from the GameData wad file names. Read-only: no game process is touched."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import quest_counts as QC  # noqa: E402

DOC = ("Side quests per world, from the game's 'Finish all <World> side quests' badge templates (Root.wad Badges/**). "
       "total = badge requirement slots (an OR group counts once). zones = slots whose quest zone code maps to exactly "
       "one zone folder. Main-story quests are not listed in the client files and are not included. Completed quests "
       "are not stored by the client, so the app shows them as '?'. Regenerate with tools/build_quest_catalog.py.")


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
    out: dict[str, set[str]] = {}
    for p in gamedata.glob("*.wad"):
        parts = p.stem.split("-")
        if len(parts) == 2 and not parts[1].endswith("WorldData") and "_" in parts[1]:     # <World>-<Zone>.wad
            out.setdefault(parts[0], set()).add(parts[1])
    return {k: sorted(v) for k, v in out.items()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--game", required=True)
    ap.add_argument("--types", default=str(Path(os.environ.get("APPDATA", "")) / "Erebus" / "types"))
    ap.add_argument("--out", default=str(QC.data_path()))
    a = ap.parse_args(argv)
    from katsuba.op import STATEFUL_FLAGS, Serializer, SerializerOptions, TypeList
    from katsuba.wad import Archive
    types = Path(a.types)
    if types.is_dir():
        types = max(types.glob("*.json"), key=lambda p: p.stat().st_mtime)
    opts = SerializerOptions(); opts.flags |= STATEFUL_FLAGS; opts.shallow = False; opts.skip_unknown_types = True
    ser = Serializer(opts, TypeList.open(str(types)))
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
    cat = QC.build_catalog(badges, zone_folders(gamedata), client=client, doc=DOC)
    Path(a.out).write_text(json.dumps(cat, indent=1, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    for code, w in sorted(cat["worlds"].items()):
        zones = ", ".join(f"{k}({'/'.join(z['codes'])}->{z['dir']})={z['total']}" for k, z in w["zones"].items())
        total = "?" if w["total"] is None else w["total"]
        print(f"{code:4} {w['world_dir']:12} total={total:>3}  zones: {zones}  unmapped: {w['unmapped']}")
    print(f"{len(badges)} badges read ({bad} unreadable), {len(cat['worlds'])} worlds -> {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
