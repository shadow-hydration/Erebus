"""v1.2.4: Mini-Map clear of the Friends button / list (+ live offsets), Deck Viewer without the switched-off item cards
and readable Treasure Card names, the wiki -> boss_rules.json builder (parser, batching, cache, export import), the
live boss matcher (lang key / IT / EN, quest goal / duel enemies, custom merge, anti-spam) and the Boss Rules popup.
No real network call anywhere (fake sessions / simulated wikitext); fictional names only."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from src import boss_rules as BR
from src import deck_view as DV
from src import overlay_prefs as OP

ROOT = Path(__file__).resolve().parents[1]
_KEEP: list = []


def _app():
    from PyQt6.QtWidgets import QApplication
    from src.ui import theme
    app = QApplication.instance() or QApplication([])
    _KEEP[:] = [app]
    app.setStyleSheet(theme.build_qss())
    return app


def run(coro):
    return asyncio.run(coro)


def _overlap(a, b) -> bool:
    return OP.rects_overlap(a, b)


# ===================================================================== 1. Mini-Map position
SIZES = [(800, 600), (1024, 768), (1280, 720), (1600, 900), (1920, 1080)]


@pytest.mark.parametrize("size", SIZES)
def test_minimap_default_is_clear_of_friends_hud_and_boss_popup(size):
    aw, ah = size
    anchor = (100, 50, aw, ah)
    x, y, w, h = OP.minimap_default_geometry(anchor)
    dx = OP.MINIMAP_DEFAULT_OFFSET[0]                                     # v1.2.5: 340 (was 270)
    assert OP.MINIMAP_DEFAULT_OFFSET[1] == 48 and dx >= 270
    assert x + w == 100 + aw - dx and y == 50 + 48                       # right edge dx px left of the game's edge
    friends = (100 + aw - OP.FRIENDS_RESERVE, 50, OP.FRIENDS_RESERVE, ah)  # Friends button + open Friends list
    assert not _overlap((x, y, w, h), friends)
    hud = (100 + OP.HUD_DEFAULT_OFFSET[0], 50 + OP.HUD_DEFAULT_OFFSET[1], 360, 24)
    assert not _overlap((x, y, w, h), hud)
    px, py = OP.boss_popup_position(anchor, (420, 120), hud, (x, y, w, h))
    popup = (px, py, 420, 120)
    assert not _overlap(popup, (x, y, w, h)) and not _overlap(popup, hud)
    assert 100 <= px and px + 420 <= 100 + aw and 50 <= py


def test_minimap_offsets_clamp_and_drag_round_trip():
    anchor = (0, 0, 1600, 900)
    assert OP.minimap_offset_xy() == OP.MINIMAP_DEFAULT_OFFSET
    assert OP.minimap_offset_xy("x", True) == OP.MINIMAP_DEFAULT_OFFSET
    assert OP.minimap_offset_xy(-5, 99999) == (0, OP.MINIMAP_OFFSET_Y_RANGE[1])
    assert OP.minimap_position(anchor, (240, 240), (400, 100)) == (1600 - 240 - 400, 100)
    assert OP.minimap_position((0, 0, 500, 400), (240, 240), (1500, 800)) == (0, 160)     # kept inside the window
    rect = (900, 120, 260, 260)
    assert OP.minimap_offset_from_rect(anchor, rect) == (1600 - 1160, 120)
    x, y = OP.minimap_position(anchor, (260, 260), OP.minimap_offset_from_rect(anchor, rect))
    assert (x, y) == (900, 120)


def test_minimap_rect_offsets_win_over_a_legacy_geometry():
    anchor, screens = (0, 0, 1920, 1080), [(0, 0, 1920, 1080)]
    s = {"minimap_geometry": [50, 60, 300, 300]}
    assert OP.minimap_rect(s.get, anchor, screens) == (50, 60, 300, 300)                 # a v1.2.3 drag stays put
    s["minimap_offset_x"] = 400
    assert OP.minimap_rect(s.get, anchor, screens) == (1920 - 300 - 400, 48, 300, 300)  # size kept, offsets win
    assert OP.minimap_rect({}.get, anchor, screens) == OP.minimap_default_geometry(anchor)


def test_minimap_overlay_follows_offsets_live_and_a_drag_saves_them():
    from src.ui.controller import MockController
    from src.ui.minimap import MinimapOverlay
    _app()
    ctl = MockController()
    game = [(0, 0, 1600, 900)]
    mm = MinimapOverlay(ctl, lambda: game[0])
    w = mm.width()
    assert (mm.x(), mm.y()) == (1600 - w - OP.MINIMAP_DEFAULT_OFFSET[0], 48)
    ctl.save_local_setting("minimap_offset_x", 500)
    assert mm.x() == 1600 - w - 500 and mm.y() == 48                      # applied live, no restart
    ctl.save_local_setting("minimap_offset_y", 120)
    assert mm.y() == 120
    game[0] = (200, 100, 1600, 900)                                       # the game window moved
    mm.follow_game()
    assert (mm.x(), mm.y()) == (200 + 1600 - w - 500, 100 + 120)
    ctl.save_local_setting("minimap_locked", False)
    mm.move(200 + 700, 100 + 60)                                          # user drag
    mm._save_geometry()
    assert ctl.setting("minimap_offset_x") == 1600 - 700 - w and ctl.setting("minimap_offset_y") == 60
    assert ctl.setting("minimap_geometry")[2:] == [w, mm.height()]
    mm.close()


def test_settings_overlays_minimap_offset_boxes_and_boss_controls():
    from src.ui.controller import MockController
    from src.ui.pages.settings import SettingsPage
    _app()
    ctl = MockController()
    p = SettingsPage(ctl)
    assert (p.mm_x.value(), p.mm_y.value()) == OP.MINIMAP_DEFAULT_OFFSET
    p.mm_x.setValue(310)
    p.mm_y.setValue(64)
    assert ctl.setting("minimap_offset_x") == 310 and ctl.setting("minimap_offset_y") == 64
    ctl.save_local_setting("minimap_offset_x", 333)                       # a drag elsewhere mirrors into the box
    assert p.mm_x.value() == 333
    p.mm_reset_btn.click()
    assert (ctl.setting("minimap_offset_x"), ctl.setting("minimap_offset_y")) == OP.MINIMAP_DEFAULT_OFFSET
    assert p.boss_enabled.isChecked() and p.boss_timeout.value() == 12
    assert (p.boss_timeout.minimum(), p.boss_timeout.maximum()) == (5, 30)
    p.boss_timeout.setValue(20)
    p.boss_enabled.setChecked(False)
    assert ctl.setting("boss_rules_timeout_sec") == 20 and ctl.setting("boss_rules_enabled") is False
    assert "minimap_offset" in p.layout_keys() and "boss_rules" in p.layout_keys()


def test_new_settings_defaults():
    from src.settings_manager import DEFAULT_SETTINGS
    assert DEFAULT_SETTINGS["minimap_offset_x"] is None and DEFAULT_SETTINGS["minimap_offset_y"] is None
    assert DEFAULT_SETTINGS["boss_rules_enabled"] is True and DEFAULT_SETTINGS["boss_rules_timeout_sec"] == 12
    assert BR.clamp_timeout(2) == 5 and BR.clamp_timeout(99) == 30 and BR.clamp_timeout("x") == 12


# ===================================================================== 2. Deck Viewer
def _deck_rows():
    """9 normal cards + 7 item cards (1 kept on, 6 switched off with the red X) = 16 entries in the deck list."""
    rows = [{"template_id": 100 + i, "enchantment": 0, "copies": 1} for i in range(9)]
    rows += [{"template_id": 900, "enchantment": 0, "copies": 1}]                      # item card ON
    rows += [{"template_id": 901 + i, "enchantment": 0, "copies": 1} for i in range(5)]  # item cards OFF
    rows += [{"template_id": 910, "enchantment": 0, "copies": 1}]                      # item card OFF
    return rows


def test_switched_off_item_cards_leave_the_count():
    rows = _deck_rows()
    excl = DV.merge_exclusions({901: 1, 902: 1, 903: 1, 904: 1, 905: 1, 910: 1}, None)
    out = DV.apply_exclusions(rows, excl)
    cards = [DV.DeckCard(r["template_id"], f"Card {r['template_id']}", copies=r["copies"],
                         disabled=r["disabled"], school="Fire", pips=2) for r in out]
    s = DV.summarize(cards, [])
    assert s.total == 10 and s.disabled == 6 and s.unique == 10
    assert s.schools == {"Fire": 10} and s.pips_known == 10
    assert DV.sort_cards(cards)[-1].disabled and not DV.sort_cards(cards)[0].disabled
    assert len(DV.active_cards(cards)) == 10


def test_exclusions_split_copies_and_ignore_junk():
    rows = [{"template_id": 7, "enchantment": 0, "copies": 3}, {"template_id": 8, "enchantment": 0, "copies": 1}]
    out = DV.apply_exclusions(rows, {7: 2, 99: 4})                         # id 99 not in the deck: ignored
    assert out == [{"template_id": 7, "enchantment": 0, "copies": 1, "disabled": False},
                   {"template_id": 7, "enchantment": 0, "copies": 2, "disabled": True},
                   {"template_id": 8, "enchantment": 0, "copies": 1, "disabled": False}]
    assert DV.apply_exclusions(rows, {7: 10})[0] == {"template_id": 7, "enchantment": 0, "copies": 3, "disabled": True}
    assert DV.merge_exclusions({}, [(5, 1), (5, 2), (0, 1), (6, 999), ("x", 1)]) == {5: 3}
    assert DV.merge_exclusions({5: 1}, [(6, 1)]) == {5: 1}                 # live map wins over the serialized list
    assert DV.merge_exclusions(None, None) == {}
    d = DV.DeckCard(1, copies=2, disabled=True).to_dict()
    assert DV.DeckCard.from_dict(d).disabled and not DV.DeckCard.from_dict({"template_id": 1}).disabled


class _Entry:
    def __init__(self, tid, q=1):
        self.tid, self.q = tid, q

    async def template_id(self): return self.tid
    async def quantity(self): return self.q
    async def enchantment(self): return 0


class _Deck:
    def __init__(self, rows, live=None, serialized=None, fail=False):
        self.rows, self.live, self.ser, self.fail = rows, live, serialized, fail

    async def spell_list(self): return [_Entry(r["template_id"], r["copies"]) for r in self.rows]

    async def exclusion_map(self):
        if self.fail:
            raise RuntimeError("unreadable")
        return dict(self.live or {})

    async def exclusion_list(self):
        if self.fail:
            raise RuntimeError("unreadable")
        return list(self.ser or [])


class _Co:
    async def try_get_treasure_book_behavior(self): return None
    async def try_get_spellbook_behavior(self): return None


class _Client:
    client_object = _Co()


@pytest.mark.parametrize("live,ser,state", [({901: 1, 902: 1, 903: 1, 904: 1, 905: 1, 910: 1}, None, "ok"),
                                            ({}, [(901, 1), (902, 1), (903, 1), (904, 1), (905, 1), (910, 1)], "ok")])
def test_read_deck_reads_the_exclusion_map_then_the_serialized_list(monkeypatch, live, ser, state):
    deck = _Deck(_deck_rows(), live, ser)

    async def fake_find(_co): return deck, None
    monkeypatch.setattr(DV, "find_deck", fake_find)
    snap = run(DV.read_deck(_Client(), DV.SpellCatalog(None), "it"))
    main = [DV.DeckCard.from_dict(d) for d in snap["main"]]
    assert snap["sections"]["exclusions"] == state
    assert DV.summarize(main).total == 10 and sum(c.copies for c in main if c.disabled) == 6
    assert "Item cards switched off (6)" in DV.summary_text({**snap, "client": "p1"}, lambda k, **kw: {
        "deck.copy.disabled": "Item cards switched off ({n})"}.get(k, k).format(**kw))


def test_read_deck_unreadable_exclusions_count_everything(monkeypatch):
    deck = _Deck(_deck_rows(), fail=True)

    async def fake_find(_co): return deck, None
    monkeypatch.setattr(DV, "find_deck", fake_find)
    snap = run(DV.read_deck(_Client(), DV.SpellCatalog(None), "en"))
    assert snap["sections"]["exclusions"] == "unavailable" and len(snap["main"]) == 16


def test_exclusion_map_reader_walks_the_tree():
    from src.erebus_core.memory.memory_object import Primitive
    from src.erebus_core.memory.memory_objects.deck_behavior import ClientDeckBehavior
    mem: dict[tuple[int, str], object] = {}
    base, head = 0x1000, 0x2000
    nodes = {0x3000: (0x3100, 0x3200, 901, 1), 0x3100: (head, head, 902, 2), 0x3200: (head, head, 910, 1)}

    def put(addr, prim, v): mem[(addr, prim.name)] = v
    put(head + 0x8, Primitive.uint64, 0x3000)
    put(head + 0x19, Primitive.bool, True)
    for n, (left, right, key, val) in nodes.items():
        put(n, Primitive.uint64, left); put(n + 0x10, Primitive.uint64, right)
        put(n + 0x19, Primitive.bool, False); put(n + 0x1C, Primitive.uint32, key); put(n + 0x20, Primitive.uint16, val)

    class Fake(ClientDeckBehavior):
        def __init__(self): pass
        async def read_value_from_offset(self, off, prim):
            return {0x88: head, 0x90: 3}[off]
        async def read_typed(self, addr, prim):
            return mem[(addr, prim.name)]
    assert run(Fake().exclusion_map()) == {901: 1, 902: 2, 910: 1}


def test_deck_page_columns_and_dimmed_disabled_rows():
    from PyQt6.QtWidgets import QHeaderView
    from src.ui.controller import MockController
    from src.ui.pages import deck as DP
    _app()
    ctl = MockController()
    page = DP.DeckPage(ctl)
    for kind, table in (("main", page.main_table), ("tc", page.tc_table)):
        hh = table.horizontalHeader()
        assert hh.sectionResizeMode(0) == QHeaderView.ResizeMode.Stretch
        assert hh.sectionResizeMode(1) == QHeaderView.ResizeMode.Fixed and table.columnWidth(1) == DP.COMPACT_W[1]
        assert hh.sectionResizeMode(2) == QHeaderView.ResizeMode.Fixed and table.columnWidth(2) == DP.COMPACT_W[2]
        assert hh.sectionResizeMode(3) == QHeaderView.ResizeMode.ResizeToContents
        assert table.isColumnHidden(4) == (kind == "tc")                   # Type only in the main table
        assert table.minimumWidth() == DP.table_min_width(kind)
    tcs = [{"template_id": 50 + i, "name": n, "internal": n, "school": "Storm", "kind": "Damage", "pips": 3,
            "xpip": False, "copies": 2, "enchantment": 0}
           for i, n in enumerate(("Astral Thunderbolt Surge", "Blizzard Requiem Gale", "Briarwood Spiral"))]
    main = [{"template_id": 1, "name": "Spark", "internal": "Spark", "school": "Fire", "kind": "Damage", "pips": 1,
             "xpip": False, "copies": 9, "enchantment": 0},
            {"template_id": 2, "name": "Gear Shield", "internal": "GearShield", "school": "Ice", "kind": "Ward",
             "pips": 0, "xpip": False, "copies": 1, "enchantment": 0},
            {"template_id": 3, "name": "Gear Blade", "internal": "GearBlade", "school": "Fire", "kind": "Charm",
             "pips": 0, "xpip": False, "copies": 6, "enchantment": 0, "disabled": True}]
    ctl.deck_changed.emit({"ok": True, "client": "p1", "deck_name": "Test", "main": main, "tc": tcs,
                           "sections": {"main": "ok", "tc": "ok", "pips": "ok", "names": "localized",
                                        "exclusions": "ok"}})
    assert page.main_title.text().endswith("(10)") and page.summary().total == 10
    last = page.main_table.rowCount() - 1
    item = page.main_table.item(last, 0)
    assert item.font().italic() and "(off)" in item.text() or "(disattivata)" in item.text()
    assert page.main_note.isVisibleTo(page) and "6" in page.main_note.text()
    page.tc_table.resize(DP.table_min_width("tc"), 200)
    page.tc_table.show()
    from PyQt6.QtWidgets import QApplication
    QApplication.processEvents()
    assert page.tc_table.columnWidth(0) >= DP.CARD_MIN_W - 30                # names readable, not 'As...'
    assert page.tc_table.item(0, 0).text() == "Astral Thunderbolt Surge"
    page.tc_table.hide()


# ===================================================================== 3. wiki -> boss_rules.json builder
import importlib.util as _ilu  # noqa: E402

_spec = _ilu.spec_from_file_location("build_boss_rules", ROOT / "tools" / "build_boss_rules.py")
BB = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(BB)

WIKITEXT = """{{CreatureInfobox
|name = Grimlord Vexen
|world = [[Shadowfen]]
|location = [[Shadowfen#Hollow Keep|Hollow Keep]]
|school = {{School|Death}}
|health = 40,000
}}
'''Grimlord Vexen''' is a boss of the [[Hollow Keep]].<!-- editor note -->

== Cheats ==
* '''Do not''' cast [[Spell:Feint|Feint]] on him: he answers with {{Spell|Sudden Gloom}}.
* If you heal, he will '''immediately''' cast a {{Icon|Death}} Death trap on the healer.
* Every 3 rounds he summons a [[Creature:Bone Minion|Bone Minion]].<br/>At 50% health he casts a global.
* Use <span style="color:red">shields</span> &amp; stay calm.

== Drops ==
* Some hat
"""

WIKITEXT_PARAM = """{{Creature
|world = Coldmere
|zone = Frost Hall
|cheats = At the start of the battle he casts a 20% blade.<br>Whoever casts a dispel is stunned.
}}"""


def test_clean_wikitext_strips_links_templates_html_and_bold():
    s = BB.clean_wikitext("'''Do not''' use [[Spell:Feint|Feint]] or [[Tower Shield]] {{School|Fire}} {{Icon|Pip}} "
                          "<b>x</b> [[File:a.png|thumb]] [https://e.x/y label] &amp; {{Clear}} [[Category:Bosses]]")
    assert s == "Do not use Feint or Tower Shield Fire Pip x label &"
    assert BB.clean_wikitext("{{Spell|{{Icon|Fire}} Dragon}}") == "Fire Dragon"
    for bad in ("[[", "]]", "{{", "}}", "'''", "<", "&amp;"):
        assert bad not in BB.clean_wikitext(WIKITEXT)


def test_cheats_section_and_template_parameter():
    sec = BB.cheats_section(WIKITEXT)
    assert "Feint" in sec and "Some hat" not in sec
    assert "20% blade" in BB.cheats_section(WIKITEXT_PARAM)
    assert BB.cheats_section("== Drops ==\n* nothing") == ""
    nested = "=== Cheats ===\n* Rule one here\n==== Notes ====\n* still inside\n== Other ==\n* outside"
    got = BB.cheats_section(nested)
    assert "still inside" in got and "outside" not in got


def test_split_and_classify_rules():
    rules = BB.split_rules(BB.cheats_section(WIKITEXT))
    assert rules == ["Do not cast Feint on him: he answers with Sudden Gloom.",
                     "If you heal, he will immediately cast a Death Death trap on the healer.",
                     "Every 3 rounds he summons a Bone Minion.",
                     "At 50% health he casts a global.",
                     "Use shields & stay calm."]
    assert [BR.classify(r) for r in rules] == ["forbidden", "forbidden", "round", "phase", "tip"]
    assert BR.classify("He interrupts every spell cast late") == "interrupt"
    assert BR.classify("Casts Sudden Gloom immediately after a heal") == "interrupt"
    assert BR.classify("No blades allowed") == "forbidden"
    assert BR.classify("On round 4 he casts a shield") == "round"
    assert BR.classify("When a minion is defeated he heals") == "phase"
    assert BR.classify("Bring a balance wizard") == "tip"
    assert [BR.classify(x) for x in ("Non lanciare Finta", "Interrompe ogni cura", "Al turno 3 evoca uno scagnozzo",
                                     "Sotto il 50% di salute lancia un globale", "Porta un guaritore")] == \
        ["forbidden", "interrupt", "round", "phase", "tip"]
    long = "First sentence is here. " * 12
    assert len(BB.split_rules(long)) == 12


def test_parse_page_record_shape():
    r = BB.parse_page("Creature:Grimlord Vexen", WIKITEXT)
    assert r["names_en"] == ["Grimlord Vexen"] and r["id"] == "grimlord-vexen"
    assert r["world"] == "Shadowfen" and r["location"] == "Hollow Keep"
    assert r["wiki_url"] == "https://wiki.wizard101central.com/wiki/Creature:Grimlord_Vexen"
    assert [x["tag"] for x in r["rules"]] == ["forbidden", "forbidden", "round", "phase", "tip"]
    assert r["summary"].startswith("Do not cast Feint on him") and len(r["summary"]) <= BR.SUMMARY_MAX
    p = BB.parse_page("Creature:Ice Warden (Boss)", WIKITEXT_PARAM)
    assert p["names_en"] == ["Ice Warden"] and p["world"] == "Coldmere" and p["location"] == "Frost Hall"
    assert [x["tag"] for x in p["rules"]] == ["round", "forbidden"]
    assert BB.parse_page("Category:Bosses", "x") is None and BB.parse_page("Creature:X", "#REDIRECT [[Y]]") is None
    assert BB.wanted_title("Creature:Grimlord Vexen") and not BB.wanted_title("Template:Creature")


class _Resp:
    def __init__(self, data=None, status=200, text=None, ctype="application/json"):
        self.status_code, self._data = status, data
        self.text = text if text is not None else json.dumps(data)
        self.headers = {"content-type": ctype}

    def json(self): return self._data


class _FakeSession:
    """Category paging (cmcontinue) + revisions; records every request (no network)."""

    def __init__(self, titles):
        self.titles, self.calls = titles, []

    def get(self, url, params=None, timeout=None):
        assert url == BB.API
        self.calls.append(dict(params))
        if params.get("list") == "categorymembers":
            start = int(params.get("cmcontinue") or 0)
            chunk = self.titles[start:start + 60]
            data = {"query": {"categorymembers": [{"title": t} for t in chunk]}}
            if start + 60 < len(self.titles):
                data["continue"] = {"cmcontinue": str(start + 60)}
            return _Resp(data)
        titles = params["titles"].split("|")
        pages = [{"title": t, "revisions": [{"slots": {"main": {"content": WIKITEXT.replace("Grimlord Vexen", t[9:])}}}]}
                 for t in titles]
        return _Resp({"query": {"pages": pages}})


def test_download_pages_categories_batches_of_50_and_caches(tmp_path, monkeypatch):
    titles = [f"Creature:Boss {i:03d}" for i in range(120)] + ["Category:Sub", "Template:Creature", "User:Someone"]
    sess = _FakeSession(titles)
    monkeypatch.setattr(BB, "_session", lambda: sess)
    sleeps = []
    monkeypatch.setattr(BB.time, "sleep", lambda s: sleeps.append(s))
    pages, origin = BB.download(tmp_path, refresh=False, limit=None, delay=0.5)
    cat_calls = [c for c in sess.calls if c.get("list") == "categorymembers"]
    rev_calls = [c for c in sess.calls if c.get("prop") == "revisions"]
    assert len(cat_calls) == 3 and cat_calls[1]["cmcontinue"] == "60"
    assert [len(c["titles"].split("|")) for c in rev_calls] == [50, 50, 20]
    assert all(c["rvslots"] == "main" and c["rvprop"] == "content" for c in rev_calls)
    assert len(pages) == 120 and origin.startswith("api") and sleeps and min(sleeps) >= 0.4
    sess.calls.clear()
    pages2, _o = BB.download(tmp_path, refresh=False, limit=10, delay=0.5)       # cached: no revisions request
    assert len(pages2) == 10 and not [c for c in sess.calls if c.get("prop") == "revisions"]
    assert len(BB.cache_all(tmp_path)) == 120
    assert "Erebus" in BB.USER_AGENT and "@" not in BB.USER_AGENT


def test_blocked_wiki_is_reported_and_the_build_never_invents_rules(tmp_path, monkeypatch, capsys):
    class Blocked:
        def get(self, *a, **k):
            return _Resp(None, 403, "<html><title>Attention Required! | Cloudflare</title></html>", "text/html")
    monkeypatch.setattr(BB, "_session", lambda: Blocked())
    out = tmp_path / "boss_rules.json"
    assert BB.main(["--out", str(out), "--cache", str(tmp_path / "c"), "--no-game"]) == 0
    d = json.loads(out.read_text(encoding="utf-8"))
    assert "WIKI UNREACHABLE" in capsys.readouterr().err and "403" in d["source"]["error"]
    assert d["status"] == "curated" and d["bosses"] and all(b["rules"] == [] for b in d["bosses"])


def test_from_cache_and_special_export_import(tmp_path):
    xml = tmp_path / "export.xml"
    xml.write_text(f"""<mediawiki xmlns="http://www.mediawiki.org/xml/export-0.11/">
 <page><title>Creature:Grimlord Vexen</title><revision><text>{WIKITEXT.replace('&', '&amp;').replace('<', '&lt;')}</text></revision></page>
 <page><title>Template:Creature</title><revision><text>x</text></revision></page>
</mediawiki>""", encoding="utf-8")
    out = tmp_path / "rules.json"
    assert BB.main(["--import-export", str(xml), "--cache", str(tmp_path / "c"), "--out", str(out), "--no-game"]) == 0
    d = json.loads(out.read_text(encoding="utf-8"))
    assert d["status"] == "wiki" and [b["id"] for b in d["bosses"]] == ["grimlord-vexen"]
    assert d["bosses"][0]["rules"][0]["text"].startswith("Do not cast Feint")
    out2 = tmp_path / "rules2.json"
    assert BB.main(["--from-cache", "--cache", str(tmp_path / "c"), "--out", str(out2), "--no-game"]) == 0
    assert json.loads(out2.read_text(encoding="utf-8"))["bosses"] == d["bosses"]


def test_cross_reference_with_game_names():
    class Names:
        files = ["WizardMobs"]
        def match(self, name):
            return ({"Grimlord Vexen": (["WizardMobs_00009901"], ["Signore Cupo Vexen"])}).get(name, ([], []))
    recs = [BB.parse_page("Creature:Grimlord Vexen", WIKITEXT), BB.parse_page("Creature:Ice Warden", WIKITEXT_PARAM)]
    assert BB.cross_reference(recs, Names()) == (1, 1)
    assert recs[0]["lang_keys"] == ["WizardMobs_00009901"] and recs[0]["names_it"] == ["Signore Cupo Vexen"]
    assert recs[1]["lang_keys"] == [] and recs[1]["names_en"] == ["Ice Warden"]           # kept for EN clients


def test_bundled_boss_rules_json_is_valid_and_shipped():
    d = json.loads((ROOT / "data" / "boss_rules.json").read_text(encoding="utf-8"))
    assert d["schema"] == BR.SCHEMA and d["bosses"] and "Wizard101 Central" in d["attribution"]
    for b in d["bosses"]:
        assert b["names_en"] and b["wiki_url"].startswith(BR.WIKI_BASE)
        assert all(r["tag"] in BR.TAGS and r["text"] for r in b["rules"])
        assert all(BR.is_lang_key(k) for k in b["lang_keys"])
        if d["status"] == "curated":
            assert b["rules"] == []                                         # nothing invented without the wiki
    db = BR.BossDB(ROOT / "data" / "boss_rules.json", ROOT / "missing_custom.json")
    assert len(db) == len(d["bosses"])
    spec = (ROOT / "erebus.spec").read_text(encoding="utf-8")
    assert "('data', 'data')" in spec
    gi = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "\n.*\n" in gi or ".cache" in gi                                 # .cache/wiki_bosses never committed


# ===================================================================== 4. matcher + custom merge + anti-spam
SHIPPED = {"schema": 1, "status": "wiki", "bosses": [
    {"id": "grimlord-vexen", "names_en": ["Grimlord Vexen"], "names_it": ["Signore Cupo Vexen"],
     "lang_keys": ["WizardMobs_00009901"], "world": "Shadowfen", "wiki_url": BR.wiki_url("Creature:Grimlord Vexen"),
     "rules": [{"text": "Do not cast Feint", "tag": "forbidden"}, {"text": "Every 3 rounds a minion", "tag": "round"}]},
    {"id": "mordrake-the-hollow", "names_en": ["Mordrake the Hollow"], "names_it": ["Mordràke il Vuoto"],
     "lang_keys": [], "world": "Coldmere", "rules": [{"text": "Bring shields"}]},
    {"id": "ice-warden", "names_en": ["Ice Warden"], "world": "Coldmere", "rules": []},
]}


def test_norm_and_lookup_by_key_it_en_and_text():
    assert BR.norm("  Mordràke  il Vuoto!! (Rank 12)") == "mordrake il vuoto"
    assert BR.norm("Creature:Grimlord Vexen") == "grimlord vexen"
    db = BR.BossDB.from_data(SHIPPED)
    assert db.match_key("WizardMobs_00009901").id == "grimlord-vexen"
    assert db.match_key("wizardmobs_00009901").id == "grimlord-vexen" and db.match_key("not a key") is None
    assert db.match_name("MORDRAKE IL VUOTO").id == "mordrake-the-hollow"            # IT, accents / case ignored
    assert db.match_name("mordrake the hollow").id == "mordrake-the-hollow"          # EN
    assert db.match_text("Sconfiggi Signore Cupo Vexen nella Rocca").id == "grimlord-vexen"
    assert db.match_text("Defeat the Ice Wardens") is None                            # whole words only
    assert db.match_text("Talk to Ice Warden") .id == "ice-warden"
    assert [r.id for r in db.search("vuoto")] == ["mordrake-the-hollow"]
    assert [r.id for r in db.search("", "Coldmere")] == ["mordrake-the-hollow", "ice-warden"]
    assert db.worlds() == ["Coldmere", "Shadowfen"]
    assert db.get("mordrake-the-hollow").rules[0]["tag"] == "tip"                    # classified when missing


def test_quest_goal_and_duel_participants_trigger_the_match():
    db = BR.BossDB.from_data(SHIPPED)
    w = BR.BossWatch(db)
    quest = {"ok": True, "zone": "Shadowfen/SF_Keep", "tracked": {"id": 5, "key": "QuestTitle_00009001",
             "title": "A dark keep", "goals": [{"id": 1, "key": "Goal_00000042", "text": "Defeat the boss",
                                                "args": ["WizardMobs_00009901"], "arg_text": ["Signore Cupo Vexen"]}]}}
    hit = w.on_quest(quest)
    assert hit.record.id == "grimlord-vexen" and hit.source == "quest" and hit.via == "key"
    w2 = BR.BossWatch(db)
    quest2 = {"ok": True, "zone": "Coldmere/CM_Hall", "tracked": {"id": 6, "key": "QuestTitle_00009002", "goals": [
        {"id": 1, "key": "Goal_00000043", "text": "Sconfiggi Mordràke il Vuoto"}]}}
    hit2 = w2.on_quest(quest2)
    assert hit2.record.id == "mordrake-the-hollow" and hit2.via == "text"
    assert w2.on_quest({"ok": False}) is None and w2.on_quest({"ok": True, "tracked": None}) is None
    duel = {"client": "Erebus-1", "zone": "Shadowfen/SF_Keep", "in_battle": True,
            "enemies": [{"name": "Bone Minion", "key": "WizardMobs_00000001"},
                        {"name": "Nome Sconosciuto", "key": "WizardMobs_00009901"}]}
    d = BR.BossWatch(db).on_duel(duel)
    assert d.record.id == "grimlord-vexen" and d.via == "key" and d.source == "duel"
    by_name = BR.BossWatch(db).on_duel({"in_battle": True, "zone": "z", "enemies": [{"name": "Mordrake the Hollow",
                                                                                     "key": ""}]})
    assert by_name.record.id == "mordrake-the-hollow" and by_name.via == "name"
    assert BR.BossWatch(db).on_duel({"in_battle": True, "enemies": [{"name": "Bone Minion", "key": ""}]}) is None


def test_anti_spam_same_duel_zone_quest():
    db = BR.BossDB.from_data(SHIPPED)
    w = BR.BossWatch(db)
    duel = {"client": "Erebus-1", "zone": "Shadowfen/SF_Keep", "in_battle": True,
            "enemies": [{"name": "Grimlord Vexen", "key": ""}]}
    first = w.on_duel(duel)
    assert first is not None
    w.dismiss(first.record.id, first.context)
    for _ in range(3):
        assert w.on_duel(duel) is None                                     # same duel: never again
    assert w.on_duel({**duel, "in_battle": False}) is None
    again = w.on_duel(duel)                                                # a new duel
    assert again is not None and again.context != first.context
    q = {"ok": True, "zone": "Shadowfen/SF_Keep", "tracked": {"id": 5, "key": "QuestTitle_1", "goals": [
        {"id": 1, "key": "Goal_1", "text": "Defeat Grimlord Vexen"}]}}
    assert w.on_quest(q) is not None and w.on_quest(q) is None             # same zone + quest goal: once
    assert w.on_quest({**q, "zone": "Shadowfen/SF_Other"}) is not None      # zone changed
    q2 = {**q, "tracked": {**q["tracked"], "goals": [{"id": 2, "key": "Goal_2", "text": "Defeat Grimlord Vexen"}]}}
    assert w.on_quest({**q2, "zone": "Shadowfen/SF_Other"}) is not None    # quest goal changed


def test_custom_file_merges_translates_adds_and_hides(tmp_path):
    bundled, custom = tmp_path / "boss_rules.json", tmp_path / "boss_rules_custom.json"
    bundled.write_text(json.dumps(SHIPPED), encoding="utf-8")
    custom.write_text(json.dumps({"schema": 1, "bosses": [
        {"names_en": ["Grimlord Vexen"], "names_it": ["Vexen il Torvo"],
         "rules": [{"text": "Non lanciare Finta: risponde con Oscurità Improvvisa", "tag": "forbidden"}]},
        {"names_en": ["Frost Hag"], "names_it": ["Strega del Gelo"], "lang_keys": ["WCNameplates_00009999"],
         "world": "Coldmere", "rules": ["Interrompe ogni cura"]},
        {"id": "ice-warden", "hidden": True}]}), encoding="utf-8")
    db = BR.BossDB(bundled, custom)
    g = db.get("grimlord-vexen")
    assert g.names_it == ["Signore Cupo Vexen", "Vexen il Torvo"] and g.lang_keys == ["WizardMobs_00009901"]
    assert [r["text"] for r in g.rules] == ["Non lanciare Finta: risponde con Oscurità Improvvisa"]
    assert g.source == "wiki+custom" and g.summary.startswith("Non lanciare Finta")
    assert db.match_name("Vexen il Torvo").id == "grimlord-vexen"
    hag = db.match_key("WCNameplates_00009999")
    assert hag.id == "frost-hag" and hag.source == "custom" and hag.rules[0]["tag"] == "interrupt"
    assert db.get("ice-warden") is None                                     # hidden by the user
    saved = db.save_custom({"names_en": ["Mordrake the Hollow"], "rules": BR.parse_rule_lines(
        "[vietato] Niente lame\n[round] Round 2: scudo\nPorta un guaritore")})
    assert saved.id == "mordrake-the-hollow" and [r["tag"] for r in saved.rules] == ["forbidden", "round", "tip"]
    assert (tmp_path / "boss_rules_custom.bak").exists() or custom.with_suffix(".json.bak").exists()
    assert BR.BossDB(bundled, custom).get("mordrake-the-hollow").rules[0]["text"] == "Niente lame"
    assert db.delete_custom("mordrake-the-hollow") and db.get("mordrake-the-hollow").rules[0]["text"] == "Bring shields"
    with pytest.raises(ValueError):
        db.save_custom({"names_en": []})


def test_custom_path_is_in_the_user_data_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("EREBUS_HOME", str(tmp_path))
    assert BR.custom_path() == tmp_path / "boss_rules_custom.json"
    assert BR.bundled_path().name == "boss_rules.json" and BR.bundled_path().parent.name == "data"


# ===================================================================== 5. Boss Rules popup
class _Clock:
    def __init__(self): self.t = 1000.0
    def __call__(self): return self.t


def _popup():
    from src.ui.widgets.boss_rules_popup import BossRulesPopup
    _app()
    p = BossRulesPopup(lambda: (0, 0, 1280, 720), lambda: (None, (900, 48, 240, 240)))
    p.clock = _Clock()
    opened = []
    p.open_url = opened.append
    return p, opened


def test_popup_flags_never_steal_focus():
    from PyQt6.QtCore import Qt
    p, _o = _popup()
    f = p.windowFlags()
    assert f & Qt.WindowType.WindowStaysOnTopHint and f & Qt.WindowType.Tool
    assert f & Qt.WindowType.WindowDoesNotAcceptFocus and f & Qt.WindowType.FramelessWindowHint
    assert p.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    p.close()


def test_popup_auto_hide_hover_pause_expand_pin_and_dismiss():
    db = BR.BossDB.from_data(SHIPPED)
    rec = db.get("grimlord-vexen")
    p, opened = _popup()
    expired, dismissed = [], []
    p.expired.connect(expired.append); p.dismissed.connect(dismissed.append)
    p.show_record(rec, "duel", ("duel", "c", "z", 1), 12)
    assert p.isVisible() and p.state == "compact" and p.remaining_ms() == 12000 and not p.area.isVisibleTo(p)
    assert p.name.text() in ("Grimlord Vexen", "Signore Cupo Vexen") and "Feint" in p.summary.toolTip()
    assert not OP.rects_overlap((p.x(), p.y(), p.width(), p.height()), (900, 48, 240, 240))   # clear of the map
    p.clock.t += 5
    p.tick()
    assert p.remaining_ms() == 7000 and p.isVisible()
    p.enterEvent(None)                                                    # mouse over: paused at once
    p.clock.t += 60
    p.tick()
    assert p.paused and p.remaining_ms() == 7000 and p.isVisible()
    p.leaveEvent(None)
    p.clock.t += 7.2
    p.tick()
    assert not p.isVisible() and p.state == "hidden" and expired == ["grimlord-vexen"]
    # expanded: every rule with its badge, countdown restarted
    p.show_record(rec, "duel", ("duel", "c", "z", 2), 12)
    p.clock.t += 8
    p.read_btn.click()
    assert p.state == "expanded" and p.area.isVisibleTo(p) and p.remaining_ms() == 12000
    assert p.rule_count() == 2 and p.rules_lay.count() >= 2
    # pin: no auto-hide, draggable
    p.pin_btn.click()
    assert p.pinned and not p.bar.isVisibleTo(p)
    p.clock.t += 500
    p.tick()
    assert p.isVisible()
    assert p.open_wiki() == rec.url() and opened == [rec.url()]
    p.close_btn.click()
    assert not p.isVisible() and dismissed == ["grimlord-vexen"]
    p.pin_btn.click()
    assert not p.pinned
    p.close()


def test_service_live_signals_anti_spam_toggle_and_preview():
    from src.ui.controller import MockController
    from src.ui.widgets.boss_rules_popup import BossRulesService
    _app()
    ctl = MockController()
    svc = BossRulesService(ctl, db=BR.BossDB.from_data(SHIPPED), anchor_fn=lambda: (0, 0, 1280, 720))
    shown = []
    svc.shown.connect(shown.append)
    duel = {"client": "Erebus-1", "zone": "Shadowfen/SF_Keep", "in_battle": True, "hp": 10, "max_hp": 10,
            "enemies": [{"name": "Signore Cupo Vexen", "key": ""}]}
    ctl.duel_live.emit(duel)
    assert svc.popup.isVisible() and svc.popup.record.id == "grimlord-vexen" and len(shown) == 1
    svc.popup.close_btn.click()
    ctl.duel_live.emit({**duel, "hp": 8})                                  # same duel, HP changed: no re-show
    assert not svc.popup.isVisible() and len(shown) == 1
    ctl.save_local_setting("boss_rules_enabled", False)
    ctl.duel_live.emit({**duel, "in_battle": False})
    ctl.duel_live.emit(duel)                                               # new duel but alerts off
    assert not svc.popup.isVisible() and len(shown) == 1
    ctl.save_local_setting("boss_rules_enabled", True)
    ctl.save_local_setting("boss_rules_timeout_sec", 7)
    ctl.quest_progress_changed.emit({"ok": True, "zone": "Coldmere/CM_Hall", "tracked": {
        "id": 9, "key": "QuestTitle_00009003", "goals": [{"id": 1, "key": "Goal_9", "text": "Find Mordrake the Hollow"}]}})
    assert svc.popup.isVisible() and svc.popup.record.id == "mordrake-the-hollow" and svc.popup.timeout_ms == 7000
    svc.show_record(svc.db.get("grimlord-vexen"))                         # manual: always shown
    assert svc.popup.record.id == "grimlord-vexen" and svc.popup.source == "manual"
    rec = svc.preview()
    assert rec.id == "grimlord-vexen" and svc.popup.isVisible()           # a real boss with rules
    empty = BossRulesService(MockController(), db=BR.BossDB.from_data({}))
    prev = empty.preview()
    assert prev.id == "__preview__" and len(prev.rules) == 5 and empty.popup.isVisible()
    empty.popup.close(); svc.popup.close()


def test_popup_glass_theme_and_settings_preview_button():
    from src.ui import theme
    from src.ui.controller import MockController
    from src.ui.pages.settings import SettingsPage
    from src.ui.widgets.boss_rules_popup import boss_rules_service
    _app()
    ctl = MockController()
    svc = boss_rules_service(ctl, db=BR.BossDB.from_data(SHIPPED), anchor_fn=lambda: (0, 0, 1024, 680))
    page = SettingsPage(ctl)
    old = theme.THEME_NAME
    try:
        for name in ("classic", "liquid_glass"):
            theme.set_theme(name)
            page.boss_preview_btn.click()
            assert svc.popup.isVisible()
            svc.popup.expand()
            img = svc.popup.grab()
            assert not img.isNull() and img.width() == svc.popup.width()
    finally:
        theme.set_theme(old)
        svc.popup.close()
    ctl.save_local_setting("hud_bg_opacity", 0.6)
    assert svc.popup.windowOpacity() == pytest.approx(1.0, abs=0.01)
    assert OP.boss_popup_opacity(0) == 0.88 and OP.boss_popup_opacity("x") == 0.88


def test_quests_page_boss_rules_dialog_search_aot_and_custom(tmp_path):
    from src.ui.controller import MockController
    from src.ui.widgets.boss_rules_dialog import BossRulesDialog
    from src.ui.widgets.boss_rules_popup import BossRulesService
    _app()
    bundled = tmp_path / "b.json"
    bundled.write_text(json.dumps(SHIPPED), encoding="utf-8")
    ctl = MockController()
    svc = BossRulesService(ctl, db=BR.BossDB(bundled, tmp_path / "boss_rules_custom.json"),
                           anchor_fn=lambda: (0, 0, 1280, 720))
    dlg = BossRulesDialog(ctl, service=svc)
    assert dlg.list.count() == 3
    dlg.search.setText("vuoto")
    assert dlg.list.count() == 1 and dlg.current().id == "mordrake-the-hollow"
    assert dlg.show_in_aot() and svc.popup.isVisible() and svc.popup.record.id == "mordrake-the-hollow"
    dlg.search.setText("")
    dlg.world.setCurrentIndex(dlg.world.findData("Shadowfen"))
    assert dlg.list.count() == 1 and dlg.current().id == "grimlord-vexen"
    dlg.start_edit(dlg.current())
    dlg.ed_it.setText("Vexen il Torvo")
    dlg.ed_rules.setPlainText("[vietato] Niente Finta\nRound 3: evoca un servitore")
    saved = dlg.save_edit()
    assert saved.id == "grimlord-vexen" and [r["tag"] for r in saved.rules] == ["forbidden", "round"]
    assert json.loads((tmp_path / "boss_rules_custom.json").read_text(encoding="utf-8"))["bosses"][0]["id"] \
        == "grimlord-vexen"
    assert dlg.open_wiki().startswith(BR.WIKI_BASE)
    dlg.close(); svc.popup.close()


def test_quests_page_has_the_boss_rules_button():
    from src.ui.controller import MockController
    from src.ui.pages.quests import QuestsPage
    _app()
    page = QuestsPage(MockController())
    assert "quests_boss_rules" in page.layout_keys() and page.boss_btn.text()


# ===================================================================== 6. backend payloads
def test_duel_live_carries_the_enemies_with_lang_keys():
    from src import duel_report as DR
    lives = []

    class Cl:
        title = "Wizard A"

    async def fight(_c): return True
    async def zone(_c): return "Shadowfen/SF_Keep"
    async def rnd(_c): return 1

    async def read(_c):
        return [DR.FighterObs("me", "Wizard A", "ally", 100, 100, 3, me=True, local=True),
                DR.FighterObs("9", "Grimlord Vexen", "enemy", 5000, 5000, 2, lang_key="WizardMobs_00009901"),
                DR.FighterObs("10", "Bone Minion", "enemy", 500, 500, 1),
                DR.FighterObs("11", "Bone Minion", "enemy", 500, 500, 1)]
    c = Cl()
    tr = DR.DuelTracker(get_client=lambda: c, in_battle=fight, read_fighters=read, zone_of=zone, round_of=rnd,
                        live=lives.append, report=lambda r: None, key_of=lambda _c: "Erebus-1", clock=lambda: 1.0)
    run(tr.poll())
    assert lives[-1]["enemies"] == [{"name": "Grimlord Vexen", "key": "WizardMobs_00009901"},
                                    {"name": "Bone Minion", "key": ""}]
    hit = BR.BossWatch(BR.BossDB.from_data(SHIPPED)).on_duel(lives[-1])
    assert hit.record.id == "grimlord-vexen" and hit.via == "key"


def test_enemy_lang_keys_from_the_entity_templates(monkeypatch):
    from src import duel_report as DR
    DR._KEYS.clear(); DR._KEY_SCAN["at"] = 0.0

    class Tpl:
        def __init__(self, k): self.k = k
        async def display_name(self): return self.k

    class Ent:
        def __init__(self, gid, key): self.gid, self.key = gid, key
        async def global_id_full(self): return self.gid
        async def object_template(self): return Tpl(self.key)

    class Cl:
        async def get_base_entity_list(self):
            return [Ent(9, "WizardMobs_00009901"), Ent(10, ""), Ent(77, "WizardMobs_1")]
    got = run(DR.enemy_lang_keys(Cl(), ["9", "10", "12"]))
    assert got == {"9": "WizardMobs_00009901", "10": "", "12": ""}
    assert "77" not in DR._KEYS                                            # only the duel's members are kept


def test_quest_goals_payload_resolves_keys_and_madlib_args():
    from src.backend_services import ShellServices

    class Arg:
        def __init__(self, v): self.v = v
        async def maybe_data_str(self): return self.v

    class Mad:
        async def entries(self): return [Arg("WizardMobs_00009901"), Arg("\x00bad"), Arg("3")]

    class Goal:
        async def name_lang_key(self): return "Goal_00000042"
        async def goal_status(self): return False
        async def madlib_block(self): return Mad()

    class Q:
        async def goal_data(self): return {7: Goal()}

    svc = ShellServices.__new__(ShellServices)

    async def titles(keys): return {"Goal_00000042": "Sconfiggi {target}", "WizardMobs_00009901": "Signore Cupo Vexen"}
    svc._qp_titles = titles
    goals = run(svc._qp_goals(Q()))
    assert goals == [{"id": 7, "key": "Goal_00000042", "status": False, "args": ["WizardMobs_00009901", "3"],
                      "text": "Sconfiggi {target}", "arg_text": ["Signore Cupo Vexen", "3"]}]
    hit = BR.BossWatch(BR.BossDB.from_data(SHIPPED)).on_quest(
        {"ok": True, "zone": "z", "tracked": {"id": 1, "key": "QuestTitle_1", "goals": goals}})
    assert hit.record.id == "grimlord-vexen" and hit.via == "key"


# ===================================================================== 7. release
def test_version_locales_readme_and_schedule():
    from src.version import APP_VERSION
    assert tuple(int(x) for x in APP_VERSION.split(".")) >= (1, 2, 4)                  # v1.2.5 is a later patch
    assert f'version = "{APP_VERSION}"' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    vi = (ROOT / "version_info.txt").read_text(encoding="utf-8")
    assert f"u'ProductVersion', u'{APP_VERSION}.0'" in vi
    en = json.loads((ROOT / "locales" / "en.json").read_text(encoding="utf-8"))
    it = json.loads((ROOT / "locales" / "it.json").read_text(encoding="utf-8"))
    assert set(en) == set(it)
    for k in ("settings.minimap_offset_x", "settings.boss_rules_enabled", "bossrules.tag.forbidden",
              "deck.disabled_tag", "quests.boss_rules", "bossrules.read_rules"):
        assert en[k] and it[k]
    assert it["settings.minimap_offset_x"] == "Offset X Mini-Mappa" and it["bossrules.tag.forbidden"] == "Vietato"
    assert it["settings.boss_rules_enabled"] == "Avviso Regole Boss (AOT)"
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"**Version {APP_VERSION}**" in readme and "### New in 1.2.4" in readme
    sched = (ROOT / "RELEASE_SCHEDULE.md").read_text(encoding="utf-8")
    assert "### v1.2.4 (inclusa in v1.3.0, 19 dic 2026)" in sched      # 19 dic 2026: folded into v1.3.0


def test_no_wizwalker_and_no_real_network_in_new_code():
    for f in ("src/boss_rules.py", "src/ui/widgets/boss_rules_popup.py", "src/ui/widgets/boss_rules_dialog.py",
              "tools/build_boss_rules.py"):
        s = (ROOT / f).read_text(encoding="utf-8")
        assert "wizwalker" not in s.lower()
    s = (ROOT / "src" / "boss_rules.py").read_text(encoding="utf-8")
    assert "requests" not in s and "urlopen" not in s                     # the app itself never goes online
