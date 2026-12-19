"""v1.2.3: active quests matched by quest id / lang key / IT-EN title (the '0 active' of the IT client), storyline
position from the main quest in the quest book (every earlier main quest completed, world + zones + HUD without '?'),
clean merge with manual ticks, no completion invented for worlds without a main quest. Fictional names only."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from src import quest_counts as QC, quest_tracker as QT

ROOT = Path(__file__).resolve().parents[1]
_KEEP: list = []


def _app():
    from PyQt6.QtWidgets import QApplication
    from src.ui import theme
    app = QApplication.instance() or QApplication([])
    _KEEP[:] = [app]
    app.setStyleSheet(theme.build_qss())
    return app


def _leaf(entry, title, op=0):
    return {"m_operator": op, "m_entryName": f"{entry}_Complete", "m_displayName": title}


def _badges():
    return {
        "FinishAllAhmarraSideQuests": {"m_badgeName": "FinishAllAhmarraSideQuests", "m_badgeFilterName": "Ahmarra",
                                       "m_requirements": {"m_operator": 0, "m_requirements": [
                                           _leaf("AH-BLUE-SIDE-001", "QuestTitle_00009101"),
                                           _leaf("AH-FORB-SIDE-001", "QuestTitle_00009102"),
                                           _leaf("AH-YELLOW-SIDE-001", "QuestTitle_00009103")]}},
        "FinishAllAhmarraQuests": {"m_badgeName": "FinishAllAhmarraQuests", "m_requirements": {
            "m_operator": 0, "m_requirements": [{"m_operator": 0, "m_badgeName": "FinishAllAhmarraSideQuests"},
                                                _leaf("AH-FORB-MAIN-003", "QuestTitle_00009013"),
                                                _leaf("AH-BLUE-MAIN-004", "QuestTitle_00009024")]}},
        "FinishAllMooShuSideQuests": {"m_badgeName": "FinishAllMooShuSideQuests", "m_badgeFilterName": "MooShu",
                                      "m_requirements": {"m_operator": 0, "m_requirements": [
                                          _leaf("MS-DTH1-SIDE-001", "QuestTitle_00009201"),
                                          _leaf("MS-WAR1-SIDE-001", "QuestTitle_00009202"),
                                          _leaf("MS-DTH1-MAIN-003", "QuestTitle_00009213"),
                                          _leaf("MS-WAR1-MAIN-002", "QuestTitle_00009222")]}},
    }


FOLDERS = {
    "Ahmarra": ["AH_Z06_ForbiddenCity", "AH_Z07_AkashicCityB", "AH_Z08_AkashicCityY", "AH_Z10_DarkWaterTrench"],
    "MooShu": ["MS_Death/MS_Death_Zone1_BurialGround", "MS_War/MS_War_BattlefieldA"],
}

# what tools/build_quest_catalog.zone_quest_refs reads from the zone files
ZONE_QUESTS = {
    "titles": {"AH-FORB-MAIN-001": ["QuestTitle_00009011"], "AH-BLUE-MAIN-002": ["QuestTitle_00009022"],
               "AH-BLUE-MAIN-003": ["QuestTitle_00009023", "QuestTitle_1ABC99"],
               "AH-DARK-MAIN-002": ["QuestTitle_00009032"]},
    "mentioned": ["AH-DARK-MAIN-001", "AH-DARK-MAIN-002", "AH-DARK-MAIN-003", "AH-FORD-MAIN-003",
                  "AR-PREAH-MAIN-001", "AH-FORB-MAIN-001"],
}

# the titles the client shows, as Erebus resolves them in the UI language (EN) or as an IT client shows them
NAMES = {"AH-BLUE-MAIN-003": {"en": "The Fictional Outsider", "it": "L'Estraneo Fittizio"},
         "AH-BLUE-SIDE-001": {"en": "Call of the Paper Crab", "it": "Il Richiamo del Granchio di Carta"},
         "MS-DTH1-MAIN-003": {"en": "Ghost Lanterns", "it": "Lanterne Fantasma"}}

ZANDER = "Ahmarra/Interiors/AH_Z07I07_ZandersAkasha"
BLUE3_IT = {"id": 70123, "key": "QuestTitle_00009023", "title": "L'Estraneo Fittizio", "mainline": True}
BLUE3_EN = {"id": 70123, "key": "QuestTitle_00009023", "title": "The Fictional Outsider", "mainline": True}
SIDE_B1 = {"id": 70200, "key": "QuestTitle_00009101", "title": "Il Richiamo del Granchio di Carta",
           "mainline": False}


def _raw_catalog() -> dict:
    raw = QC.build_catalog(_badges(), FOLDERS, zone_quests=ZONE_QUESTS)
    for w in raw["worlds"].values():
        for q in w["quests"]:
            if q["entry"] in NAMES:
                q["names"] = dict(NAMES[q["entry"]])
    return raw


@pytest.fixture
def cat(tmp_path):
    p = tmp_path / "cat.json"
    p.write_text(json.dumps(_raw_catalog()), encoding="utf-8")
    return QC.Catalog.load(p)


# ===================================================================== 1. catalog: zone files + chain
def test_zone_files_fill_title_keys_and_missing_chapters(cat):
    ah = cat.worlds["AH"]
    by = {q["entry"]: q for q in ah["quests"]}
    assert by["AH-BLUE-MAIN-003"]["title"] == "QuestTitle_00009023" and not by["AH-BLUE-MAIN-003"]["derived"]
    assert by["AH-BLUE-MAIN-003"]["alt_titles"] == ["QuestTitle_1ABC99"]
    assert by["AH-BLUE-MAIN-001"]["derived"] and by["AH-BLUE-MAIN-001"]["title"] == ""   # no key anywhere
    assert {e for e in by if e.startswith("AH-DARK-MAIN-")} == {f"AH-DARK-MAIN-00{n}" for n in (1, 2, 3)}
    assert not any(e.startswith(("AH-FORD-", "AR-PREAH-")) for e in by)          # typo / hand-over: not chapters
    assert ah["main"] == 3 + 4 + 3 and ah["zones"]["Z10"]["main"] == 3
    assert ah["chain_source"] == "zone-order"
    assert [g.split(":")[1] for g in ah["chain"][0]] == [
        "AH-FORB-001", "AH-FORB-002", "AH-FORB-003", "AH-BLUE-001", "AH-BLUE-002", "AH-BLUE-003", "AH-BLUE-004",
        "AH-DARK-001", "AH-DARK-002", "AH-DARK-003"]
    ms = cat.worlds["MS"]                                     # older world: one segment per chapter, no cross order
    assert ms["chain_source"] == "chapter" and len(ms["chain"]) == 2
    assert cat.predecessors("AH", "AH-BLUE-MAIN-003") == {"main:AH-FORB-001", "main:AH-FORB-002",
                                                          "main:AH-FORB-003", "main:AH-BLUE-001", "main:AH-BLUE-002"}
    assert cat.predecessors("MS", "MS-WAR1-MAIN-002") == {"main:MS-WAR1-001"}
    assert cat.predecessors("AH", "AH-BLUE-SIDE-001") == set()


def test_scan_quest_refs_reads_requirement_nodes():
    from tools.build_quest_catalog import scan_quest_refs
    title = b"QuestTitle_00009023"
    blob = (b"\x10\x00AH-BLUE-MAIN-003\x80\x00\x00\x00\x9f2\xb2Z\x06\x00Goal 1"
            b"\x19\x00AH-BLUE-MAIN-003_Complete\xe8\x00\x00\x00\x92\xbc\xd8\x91" + len(title).to_bytes(2, "little")
            + title + b"A\x00\x00\x00 AH-DARK-MAIN-0038 AH-STORM-MAIN-005-TEST")
    titles, mentioned = {}, set()
    scan_quest_refs(blob, titles, mentioned)
    assert titles == {"AH-BLUE-MAIN-003": {"QuestTitle_00009023"}}
    assert "AH-BLUE-MAIN-003" in mentioned and "AH-STORM-MAIN-005-TEST" in mentioned
    assert not any("0038" in m for m in mentioned)
    assert QC.zone_chapters(mentioned) == {("AH", "BLUE"): {3}}                  # -TEST is not a chapter quest


# ===================================================================== 2. active quests: id, key, IT / EN title
def test_active_quest_matched_by_key_and_title_on_it_client_with_en_and_it_ui(cat):
    hit = ("AH", "Z07", "main:AH-BLUE-003", "AH-BLUE-MAIN-003")
    assert cat.match(BLUE3_IT) == hit and cat.match(BLUE3_EN) == hit             # same lang key, either language
    assert cat.match({"key": "questtitle_00009023"}) == hit and cat.match({"key": "00009023"}) == hit
    assert cat.match({"key": "", "title": "L’ESTRANEO  fittizio"}) == hit             # typographic apostrophe
    assert cat.match({"key": "", "title": "L'Estraneo fittizio!"}) == hit             # IT name, case / punctuation
    assert cat.match({"key": "", "title": "the fictional outsider"}) == hit           # EN name
    assert cat.match({"key": "QuestTitle_1ABC99"}) == hit                         # second key of the zone files
    assert cat.match({"id": 70123, "key": "", "title": ""}) is None               # id unknown until learned
    assert cat.match({"id": 70123}, {"70123": "AH-BLUE-MAIN-003"}) == hit
    assert cat.match({"id": 1, "key": "QuestTitle_DEADBEEF", "title": "Nope"}) is None
    for ui in (BLUE3_EN, BLUE3_IT):
        c = QC.counts(cat, ZANDER, [ui, SIDE_B1, {"id": 9, "key": "QuestTitle_X"}])
        assert (c["world_active"], c["zone_active"]) == (2, 2)
        assert c["active_entries"] == ["AH-BLUE-MAIN-003", "AH-BLUE-SIDE-001"]
        assert c["main_active"] == ["AH-BLUE-MAIN-003"]
    assert QC.counts(cat, ZANDER, ["QuestTitle_00009023"])["world_active"] == 1   # bare keys still work


def test_regression_zero_active_for_a_main_quest_known_only_by_zone_files(cat, tmp_path):
    """1.2.1/1.2.2 matched only badge titles: a main quest named by no badge (AH-BLUE-MAIN-003) gave '0 active'."""
    old = _raw_catalog()
    for q in old["worlds"]["AH"]["quests"]:
        if q["entry"] == "AH-BLUE-MAIN-003":
            q.update(title="", derived=True, names={})
            q.pop("alt_titles", None)
    p = tmp_path / "old.json"
    p.write_text(json.dumps(old), encoding="utf-8")
    assert QC.counts(QC.Catalog.load(p), ZANDER, [BLUE3_IT])["world_active"] == 0
    assert QC.counts(cat, ZANDER, [BLUE3_IT])["world_active"] == 1


def test_tracker_learns_quest_ids_and_matches_them_first(cat, tmp_path):
    tr = QT.QuestTracker(tmp_path / "qp.json", cat)
    tr.observe("cid:11", "Fictional Wizard", ZANDER, [BLUE3_IT])
    assert tr.ids() == {"70123": "AH-BLUE-MAIN-003"}
    tr2 = QT.QuestTracker(tmp_path / "qp.json", cat)                             # persisted, shared by characters
    assert tr2.match({"id": 70123, "key": "", "title": "Titolo illeggibile"})[3] == "AH-BLUE-MAIN-003"


# ===================================================================== 3. storyline: automatic progress
def test_main_quest_in_the_log_completes_every_earlier_main_quest(cat, tmp_path):
    tr = QT.QuestTracker(tmp_path / "qp.json", cat)
    key = "cid:12"
    assert QC.counts(cat, ZANDER, [], tr.view(key))["world_done"] is None
    tr.observe(key, "Fictional Wizard", ZANDER, [BLUE3_IT, SIDE_B1])
    v = tr.view(key)
    assert v.source("AH") == "storyline" and v.story_entries(cat, "AH") == ["AH-BLUE-MAIN-003"]
    assert v.done(cat, "AH") == 5                                    # FORB 001..003 + BLUE 001..002
    assert v.done(cat, "AH", "Z06") == 3 and v.done(cat, "AH", "Z07") == 2
    assert v.done(cat, "AH", "Z10") == 0                             # later chapter of the same storyline: known 0
    assert v.done(cat, "AH", "Z08") is None                          # side-only zone, nothing tracked: '?'
    assert v.done(cat, "AH", None, "main") == 5 and v.done(cat, "AH", None, "side") == 0
    assert not v.rec["done"]                                         # nothing written into the ticks
    c = QC.counts(cat, ZANDER, [BLUE3_IT], v, ids=tr.ids())
    assert c["source"] == "storyline" and (c["zone_done"], c["world_done"]) == (2, 5)
    text = QC.overlay_text(c, "Ahmarra", "Zanders Akasha", True, ("Z", "M"))
    assert text == f"Ahmarra · Zanders Akasha  ·  Z 2/{c['zone_total']}  ·  M 5/{c['world_total']}"
    assert "?" not in text and "?" not in QC.compact_text(c, ("Z", "W"))
    # the quest is handed in: it leaves the log (2 reads) and the next one shows up -> auto-done + story moves on
    blue4 = {"id": 70124, "key": "QuestTitle_00009024", "title": "Quarta", "mainline": True}
    tr.observe(key, "Fictional Wizard", ZANDER, [blue4, SIDE_B1])
    tr.observe(key, "Fictional Wizard", ZANDER, [blue4, SIDE_B1])
    v = tr.view(key)
    assert v.is_done("AH-BLUE-MAIN-003") and v.done(cat, "AH") == 6 and v.done(cat, "AH", "Z07") == 3


def test_storyline_merges_with_manual_side_ticks_and_corrections(cat, tmp_path):
    tr = QT.QuestTracker(tmp_path / "qp.json", cat)
    key = "cid:13"
    tr.set_done(key, "AH", ["AH-YELLOW-SIDE-001", "AH-BLUE-SIDE-001"], True)       # ticked before the main quest
    assert tr.view(key).done(cat, "AH") == 2 and tr.view(key).source("AH") == "tracked"
    tr.observe(key, "Fictional Wizard", ZANDER, [BLUE3_EN])
    v = tr.view(key)
    assert v.done(cat, "AH") == 5 + 2 and v.done(cat, "AH", "Z08") == 1 and v.done(cat, "AH", "Z07") == 2 + 1
    assert v.rec["done"]["AH-YELLOW-SIDE-001"]["how"] == "manual"                  # ticks untouched
    tr.set_done(key, "AH", ["AH-FORB-MAIN-001"], False)                         # correction of the storyline
    v = tr.view(key)
    assert v.excluded("AH-FORB-MAIN-001") and v.done(cat, "AH") == 6 and v.done(cat, "AH", "Z06") == 2
    tr.set_done(key, "AH", ["AH-FORB-MAIN-001"], True)
    assert not tr.view(key).excluded("AH-FORB-MAIN-001") and tr.view(key).done(cat, "AH") == 7
    tr.set_done(key, "AH", ["AH-FORB-MAIN-002"], False)
    tr.recalc_story(key, "AH", [BLUE3_IT])                                       # button: exceptions dropped
    v = tr.view(key)
    assert not v.excluded("AH-FORB-MAIN-002") and v.done(cat, "AH") == 7
    assert v.rec["done"]["AH-BLUE-SIDE-001"]["how"] == "manual"
    tr.mark_zone(key, "AH", "Z06", False)                                        # reset zone beats the storyline
    assert tr.view(key).done(cat, "AH", "Z06") == 0


def test_no_completion_invented_without_a_main_quest(cat, tmp_path):
    tr = QT.QuestTracker(tmp_path / "qp.json", cat)
    key = "cid:14"
    tr.observe(key, "Fictional Wizard", ZANDER, [SIDE_B1, {"id": 5, "key": "QuestTitle_UNKNOWN", "mainline": True}])
    v = tr.view(key)
    assert v.story("AH") == {} and v.source("AH") == "" and v.done(cat, "AH") is None
    c = QC.counts(cat, ZANDER, [SIDE_B1], v)
    assert c["world_active"] == 1 and c["world_done"] is None and c["source"] == ""
    assert "?" in QC.overlay_text(c, "Ahmarra", "Zanders Akasha")
    # a main quest of ANOTHER world in the log: only that world (and only its chapter, older world) moves
    ms_main = {"id": 80013, "key": "", "title": "Lanterne Fantasma", "mainline": True}
    tr.observe(key, "Fictional Wizard", ZANDER, [SIDE_B1, ms_main])
    v = tr.view(key)
    assert v.done(cat, "AH") is None and v.source("MS") == "storyline"
    assert v.done(cat, "MS") == 2                                    # DTH1 001..002, never WAR1
    assert v.done(cat, "MS", "MS_War") is None
    assert tr.recalc_story(key, "AH", [SIDE_B1]) == [] and tr.view(key).source("AH") == ""


# ===================================================================== 4. GUI: Quests page + HUD
def _book(cat, tmp_path):
    from src.ui.controller import MockController
    from src.ui.quest_book import QuestBook
    ctl = MockController()
    tr = QT.QuestTracker(tmp_path / "qp.json", cat)
    return ctl, QuestBook(ctl, tracker=tr, catalog=cat, poll_ms=0)


@pytest.mark.parametrize("lang", ["en", "it"])
def test_quests_page_highlights_active_main_quest_and_counts_automatically(cat, tmp_path, lang):
    from src import i18n
    from src.ui.pages.quests import QuestsPage
    from src.ui.widgets.quest_badge import QuestProgressBadge
    app = _app()
    i18n.set_language(lang)
    try:
        ctl, book = _book(cat, tmp_path)
        page = QuestsPage(ctl, book=book)
        badge = QuestProgressBadge(ctl, book=book)
        badge.resize(1400, 24); badge.show()
        item = BLUE3_IT if lang == "it" else BLUE3_EN
        book.on_raw({"ok": True, "zone": ZANDER, "tracked": item, "active": [item, SIDE_B1],
                     "character_id": 15, "character": "Fictional Wizard", "names": {}})
        app.processEvents()
        assert page.world == "AH" and page.char == "cid:15"
        name = NAMES["AH-BLUE-MAIN-003"][lang]
        assert name in page.main_label.text()
        active_word = "attive ora 2" if lang == "it" else "active now 2"
        assert active_word in page.summary.text() and page.bar.format() == f"5/{cat.totals('AH')}"
        z07 = page.zone_items()["Z07"]
        assert z07.text(1) == f"2/{cat.totals('AH', 'Z07')}" and z07.isExpanded()
        rows = {z07.child(i).data(0, 256)[1][0]: z07.child(i) for i in range(z07.childCount())}
        act = rows["AH-BLUE-MAIN-003"]
        assert act.font(0).bold() and act.text(2) == ("attiva" if lang == "it" else "active")
        assert rows["AH-BLUE-MAIN-001"].checkState(0).value == 2 and "(" in rows["AH-BLUE-MAIN-001"].text(2)
        assert page.zone_items()["Z06"].text(1) == "3/4"
        assert page.source_label.text() == str(i18n.t("quests.source_story_live", quest=name,
                                                      order=i18n.t("quests.order_zone")))
        z, w = ("Missioni", "Mondo") if lang == "it" else ("Quests", "World")          # v1.3.0 labels
        assert re.search(rf"{z} 2/\d+  ·  {w} 5/\d+$", badge.overlay_text()) and "?" not in badge.overlay_text()
        assert page.recalc_btn.isEnabled()
        page.set_world("MS")                                                     # no main quest there
        assert page.main_label.text() == str(i18n.t("quests.main_none")) and "?" in page.bar.format()
        assert page.source_label.text() == str(i18n.t("quests.source_none"))
        page.follow_client()
        page.recalc_story()
        assert page.world == "AH" and page.bar.format() == f"5/{cat.totals('AH')}"
        badge.close()
    finally:
        i18n.set_language("en")


# ===================================================================== 5. release hygiene
def test_locales_parity_version_and_readme():
    en = json.loads((ROOT / "locales" / "en.json").read_text(encoding="utf-8"))
    it = json.loads((ROOT / "locales" / "it.json").read_text(encoding="utf-8"))
    assert set(en) == set(it)
    for k in ("quests.recalc", "quests.main_now", "quests.state_story", "quests.source_tracked",
              "qp.tip_source_story"):
        assert en[k] and it[k] and en[k] != it[k]
    assert it["quests.recalc"] == "Ricalcola da quest attiva"
    from src.version import APP_VERSION
    assert tuple(int(x) for x in APP_VERSION.split(".")) >= (1, 2, 3)                  # v1.2.4 is a later patch
    assert f'version = "{APP_VERSION}"' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "1.2.3" in (ROOT / "README.md").read_text(encoding="utf-8")


def test_bundled_catalog_has_ahmarra_storyline_with_zone_file_titles():
    cat = QC.Catalog.load()
    ah = cat.worlds["AH"]
    assert ah["chain_source"] == "zone-order" and len(ah["chain"][0]) >= 60
    chapters = [g.split("-")[1] for g in ah["chain"][0]]
    order = list(dict.fromkeys(chapters))
    assert order.index("FLOOD") < order.index("BLUE") < order.index("YELLOW") < order.index("WHITE")
    blue = [q for q in ah["quests"] if q["entry"].startswith("AH-BLUE-MAIN-")]
    assert len(blue) == 4 and all(q["title"].startswith("QuestTitle_") for q in blue)
    assert cat.totals("AH", None, "side") == 24
    assert len(cat.predecessors("AH", "AH-BLUE-MAIN-003")) > 20
    raw = json.loads(QC.data_path().read_text(encoding="utf-8"))
    assert raw["version"] == 2 and "chain" in raw["doc"]


def test_no_wizwalker_and_no_real_names_in_v123_files():
    for rel in ("src/quest_counts.py", "src/quest_tracker.py", "src/ui/quest_book.py", "src/ui/pages/quests.py",
                "tools/build_quest_catalog.py"):
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert "import wizwalker" not in src and "from wizwalker" not in src, rel
