"""v1.2.1: HUD offset X / Y (clear of the Crown Shop button), quest catalog v2 (all worlds / zones, main + side,
robust zone lookup for interiors and sub-zones), local completed-quest tracker per character, Quests page.
Fictional names only."""
from __future__ import annotations

import json

import pytest

from src import overlay_prefs as OP, quest_counts as QC, quest_tracker as QT


_KEEP: list = []


def _app():
    from PyQt6.QtWidgets import QApplication
    from src.ui import theme
    app = QApplication.instance() or QApplication([])
    _KEEP[:] = [app]                                    # a collected QApplication crashes the next widget
    app.setStyleSheet(theme.build_qss())
    return app


# ===================================================================== 1. HUD offset
def test_hud_default_offset_clears_the_crown_shop_and_new_keys_win():
    assert OP.HUD_DEFAULT_OFFSET == (124, 8) and 115 <= OP.HUD_DEFAULT_OFFSET[0] <= 130
    assert OP.hud_offset_xy() == (124, 8)
    assert OP.hud_offset_xy(300, 40) == (300, 40)
    assert OP.hud_offset_xy(9999, -5) == (600, 0)                       # clamped to the Settings ranges
    assert OP.hud_offset_xy("bad", None) == (124, 8)
    assert OP.hud_offset_xy(None, None, [12, 8]) == (124, 8)             # the old default is not a user choice
    assert OP.hud_offset_xy(None, None, [250, 30]) == (250, 30)          # a dragged v1.2.0 bar keeps its place
    assert OP.hud_offset_xy(140, None, [250, 30]) == (140, 30)
    store = {"hud_offset_x": 200, "hud_offset_y": None, "hud_offset": [12, 8]}
    assert OP.hud_offset_from_settings(store.get) == (200, 8)
    from src.settings_manager import DEFAULT_SETTINGS
    assert DEFAULT_SETTINGS["hud_offset_x"] is None and DEFAULT_SETTINGS["hud_offset_y"] is None
    assert OP.hud_position((100, 50, 1280, 720), (300, 24), OP.hud_offset_xy()) == (224, 58)


def test_hud_offset_applies_live_from_settings_page():
    from src.gui.shell import Hud
    from src.ui.controller import MockController
    from src.ui.pages.settings import SettingsPage
    _app()
    ctl = MockController()
    hud = Hud()
    assert hud.offset == (124, 8)
    keys = {"hud_offset", "hud_offset_x", "hud_offset_y"}
    ctl.settings_changed.connect(lambda ch: hud.configure(offset=OP.hud_offset_from_settings(ctl.setting))
                                 if keys & set(ch) else None)
    page = SettingsPage(ctl)
    assert (page.hud_x.value(), page.hud_y.value()) == (124, 8)
    assert page.hud_x.maximum() == 600 and page.hud_y.maximum() == 200
    page.hud_x.setValue(310)
    page.hud_y.setValue(44)
    assert ctl.setting("hud_offset_x") == 310 and ctl.setting("hud_offset_y") == 44
    assert hud.offset == (310, 44)
    hud.show(); hud.anchor((0, 0, 1600, 900))
    assert (hud.x(), hud.y()) == (310, 44)
    page.reset_hud_position()
    assert hud.offset == (124, 8) and (page.hud_x.value(), page.hud_y.value()) == (124, 8)
    hud.close()


# ===================================================================== 2. catalog v2
def _leaf(entry, title, op=0):
    return {"m_operator": op, "m_entryName": f"{entry}_Complete", "m_displayName": title}


def _badges():
    spell = {"m_operator": 0, "m_requirements": [_leaf("AH-SPELL-FIRE-190", "QT_SF", 1),
                                                 _leaf("AH-SPELL-ICE-190", "QT_SI", 1)]}
    return {
        "FinishAllAhmarraSideQuests": {"m_badgeName": "FinishAllAhmarraSideQuests", "m_badgeFilterName": "Ahmarra",
                                       "m_requirements": {"m_operator": 0, "m_requirements": [
                                           _leaf("AH-BLUE-SIDE-001", "QT_B1"), _leaf("AH-BLUE-SIDE-002", "QT_B2"),
                                           _leaf("AH-FORB-SIDE-001", "QT_F1"), spell]}},
        "FinishAllAhmarraQuests": {"m_badgeName": "FinishAllAhmarraQuests", "m_requirements": {
            "m_operator": 0, "m_requirements": [{"m_operator": 0, "m_badgeName": "FinishAllAhmarraSideQuests"},
                                                _leaf("AH-BLUE-MAIN-004", "QT_BM4"),
                                                _leaf("AH-FORB-MAIN-002", "QT_FM2")]}},
        "FinishAllMooShuSideQuests": {"m_badgeName": "FinishAllMooShuSideQuests", "m_badgeFilterName": "MooShu",
                                      "m_requirements": {"m_operator": 0, "m_requirements": [
                                          _leaf("MS-DTH1-SIDE-001", "QT_D1"), _leaf("MS-DTH2-SIDE-001", "QT_D2"),
                                          _leaf("MS-WAR1-SIDE-001", "QT_W1"), _leaf("MS-CAT-SIDE-001", "QT_C1")]}},
    }


FOLDERS = {
    "Ahmarra": ["AH_Z06_ForbiddenCity", "AH_Z07_AkashicCityB", "AH_Z08_AkashicCityY", "AH_Z10_DarkWaterTrench"],
    "MooShu": ["MS_Catmandu", "MS_Death/MS_Death_Hub_RuinedTemple", "MS_Death/MS_Death_Zone1_BurialGround",
               "MS_Death/MS_Death_Zone2_HauntedVillage", "MS_War/MS_War_BattlefieldA", "MS_War/MS_War_BattlefieldB",
               "MS_Death/Interiors/MS_Death_Zone1_Crypt"],
    "Housing_Test": ["AH_Z07_Fake"],
}


@pytest.fixture
def cat(tmp_path):
    p = tmp_path / "cat.json"
    p.write_text(json.dumps(QC.build_catalog(_badges(), FOLDERS)), encoding="utf-8")
    return QC.Catalog.load(p)


def test_catalog_v2_lists_main_and_side_quests_per_zone(cat):
    ah = cat.worlds["AH"]
    assert cat.version == 2 and ah["world_dir"] == "Ahmarra"
    # side: B1 B2 F1 + spell OR group (1) = 4; main: BLUE 001..004 + FORB 001..002 = 6
    assert (ah["side"], ah["main"], ah["total"]) == (4, 6, 10)
    assert ah["zones"]["Z07"]["total"] == 6 and ah["zones"]["Z07"]["main"] == 4
    assert ah["zones"]["Z06"]["total"] == 3 and ah["zones"]["Z10"]["total"] == 0   # every Zxx zone is listed
    derived = [q["entry"] for q in ah["quests"] if q["derived"]]
    assert derived == ["AH-BLUE-MAIN-001", "AH-BLUE-MAIN-002", "AH-BLUE-MAIN-003", "AH-FORB-MAIN-001"]
    real = next(q for q in ah["quests"] if q["entry"] == "AH-BLUE-MAIN-004")
    assert real["main"] and not real["side"] and not real["derived"] and real["title"] == "QT_BM4"
    assert all(q["side"] and not q["main"] for q in ah["quests"] if "-SIDE-" in q["entry"])
    assert cat.totals("AH", None, "main") == 6 and cat.totals("AH", None, "side") == 4
    assert cat.totals("AH", "Z07", "side") == 2 and cat.totals("AH", "", "all") == 1        # spell: unassigned
    ms = cat.worlds["MS"]                                                # older world: folder-path zones
    assert set(ms["zones"]) == {"MS_Death/MS_Death_Zone1_BurialGround", "MS_Death/MS_Death_Zone2_HauntedVillage",
                                "MS_War", "MS_Catmandu"}


def test_zone_lookup_for_recent_worlds_interiors_and_subzones(cat):
    assert QC.zone_key("Ahmarra/Interiors/AH_Z07I07_ZandersAkasha") == ("AH", "Z07")
    assert cat.world_for("Ahmarra/Interiors/AH_Z07I07_ZandersAkasha") == "AH"
    assert cat.zone_for("AH", "Ahmarra/Interiors/AH_Z07I07_ZandersAkasha") == "Z07"
    assert cat.zone_for("AH", "Ahmarra/AH_Z07_AkashicCityB") == "Z07"
    assert cat.zone_for("AH", "Ahmarra/AH_Z99_Nowhere") == ""
    assert cat.zone_for("MS", "MooShu/MS_War/MS_War_BattlefieldB") == "MS_War"
    assert cat.zone_for("MS", "MooShu/MS_Death/MS_Death_Zone1_BurialGround/Sub") == \
        "MS_Death/MS_Death_Zone1_BurialGround"
    assert cat.zone_for("MS", "MooShu/Interiors/MS_Catmandu_Shop") == "MS_Catmandu"   # by quest code (CAT)
    c = QC.counts(cat, "Ahmarra/Interiors/AH_Z07I07_ZandersAkasha", ["QT_B1", "QT_X"])
    assert (c["world"], c["zone_key"], c["world_total"], c["zone_total"]) == ("AH", "Z07", 10, 6)
    assert (c["world_done"], c["zone_done"], c["world_active"], c["zone_active"]) == (None, None, 1, 1)
    assert c["zone_total"] != 0 and c["world_total"] != 0
    side = QC.counts(cat, "Ahmarra/Interiors/AH_Z07I07_ZandersAkasha", scope="side")
    assert (side["world_total"], side["zone_total"]) == (4, 2)
    z10 = QC.counts(cat, "Ahmarra/AH_Z10_DarkWaterTrench")             # a zone without known quests: ?/?, never 0
    assert z10["zone_total"] is None and z10["world_total"] == 10


def test_hud_text_formats_unknown_done_and_tracked_done(cat, tmp_path):
    c = QC.counts(cat, "Ahmarra/Interiors/AH_Z07I07_ZandersAkasha")
    assert QC.overlay_text(c, "Ahmarra", "Zanders Akasha", True, ("Z", "M")) == \
        "Ahmarra · Zanders Akasha  ·  Z ?/6  ·  M ?/10"
    assert QC.compact_text(c, ("Z", "M")) == "Z ?/6 · M ?/10"
    assert QC.overlay_text(c, "Ahmarra", "Zanders Akasha", show_counts=False) == "Ahmarra · Zanders Akasha"
    tr = QT.QuestTracker(tmp_path / "qp.json", cat)
    tr.set_done("cid:7", "AH", ["AH-BLUE-SIDE-001", "AH-BLUE-MAIN-001"], True)
    c = QC.counts(cat, "Ahmarra/Interiors/AH_Z07I07_ZandersAkasha", progress=tr.view("cid:7"))
    assert QC.overlay_text(c, "Ahmarra", "Zanders Akasha", True, ("Z", "M")) == \
        "Ahmarra · Zanders Akasha  ·  Z 2/6  ·  M 2/10"
    f = QC.counts(cat, "Ahmarra/AH_Z06_ForbiddenCity", progress=tr.view("cid:7"))
    assert (f["zone_done"], f["world_done"]) == (None, 2)              # nothing tracked in that zone yet: '?'
    none = QC.counts(cat, "Nowhere/NW_Z01_Somewhere")
    assert none["world"] == "" and QC.overlay_text(none, "Nowhere", "Somewhere") == "Nowhere · Somewhere"


def test_bundled_catalog_has_every_world_and_ahmarra_zanders_akasha():
    cat = QC.Catalog.load()
    assert cat.version == 2 and cat.client.startswith("Wizard_")
    assert {"AH", "WL", "NV", "LM", "DM", "WC", "MS", "KT", "AR"} <= set(cat.worlds)
    assert sum(w["total"] for w in cat.worlds.values()) >= 800
    c = QC.counts(cat, "Ahmarra/Interiors/AH_Z07I07_ZandersAkasha")
    assert c["world"] == "AH" and c["zone_key"] == "Z07"
    assert c["world_total"] >= 24 and c["zone_total"] >= 3              # never 0/0 here again
    assert cat.totals("AH", None, "side") == 24 and cat.totals("AH", None, "main") > 0
    assert QC.zone_label(cat, "AH", "Z07", "it") == "Città Akashica (Blu)"
    for zone in ("Wallaru/WL_Z05_Wobbegong_JT", "Novus/NV_Z04_NewVicorgia", "Lemuria/LM_Z07_Heap",
                 "Darkmoor/DM_Z01_Graveyard", "MooShu/MS_War/MS_War_BattlefieldA"):
        c = QC.counts(cat, zone)
        assert c["world"] and c["world_total"], zone


# ===================================================================== 3. tracker
ACTIVE = [{"id": 1, "key": "QT_B1", "mainline": False}, {"id": 2, "key": "QT_LEARN", "mainline": True,
                                                          "title": "Fictional Main Quest"}]
ZANDER = "Ahmarra/Interiors/AH_Z07I07_ZandersAkasha"


def test_tracker_auto_detects_quests_leaving_the_log(cat, tmp_path):
    p = tmp_path / "qp.json"
    tr = QT.QuestTracker(p, cat)
    key = QT.char_key(4242, "Fictional Wizard")
    assert key == "cid:4242" and QT.char_key(None, "Ébony  Fictional") == "name:ebony fictional"
    assert QT.char_key(0, "") == ""
    assert tr.observe(key, "Fictional Wizard", ZANDER, ACTIVE) == []
    assert tr.observe(key, "Fictional Wizard", ZANDER, []) == []        # empty read after a full log: ignored
    one = [ACTIVE[1]]
    assert tr.observe(key, "Fictional Wizard", ZANDER, one) == []       # missing once: not yet
    assert tr.observe(key, "Fictional Wizard", ZANDER, one) == ["QT_B1"]
    v = tr.view(key)
    assert v.is_done("AH-BLUE-SIDE-001") and v.rec["done"]["AH-BLUE-SIDE-001"]["how"] == "auto"
    assert tr.observe(key, "Fictional Wizard", ZANDER, [{"id": 3, "key": "QT_OTHER"}]) == []
    assert tr.observe(key, "Fictional Wizard", ZANDER, [{"id": 3, "key": "QT_OTHER"}]) == ["QT_LEARN"]
    learned = tr.view(key).learned("AH", "Z07")
    assert learned[0]["key"] == "QT_LEARN" and learned[0]["main"] and learned[0]["title"] == "Fictional Main Quest"
    assert tr.view(key).done(cat, "AH", "Z07") == 2 and tr.view(key).done(cat, "AH", "Z07", "side") == 1
    back = QT.QuestTracker(p, cat)                                      # persisted as JSON
    assert back.view(key).is_done("AH-BLUE-SIDE-001") and back.characters() == [(key, "Fictional Wizard")]
    raw = json.loads(p.read_text(encoding="utf-8"))
    assert raw["version"] == 1 and key in raw["characters"]


def test_tracker_quest_back_in_log_is_not_completed(cat, tmp_path):
    tr = QT.QuestTracker(tmp_path / "qp.json", cat)
    tr.observe("cid:1", "Wizard A", ZANDER, ACTIVE)
    tr.observe("cid:1", "Wizard A", ZANDER, [ACTIVE[1]])
    assert tr.observe("cid:1", "Wizard A", ZANDER, ACTIVE) == []         # a bad read: it came back
    assert tr.observe("cid:1", "Wizard A", ZANDER, ACTIVE) == []
    assert not tr.view("cid:1").rec["done"]
    tr.observe("cid:2", "Wizard B", ZANDER, ACTIVE)                      # another character: separate record
    assert tr.view("cid:2").rec["active"] == ["QT_B1", "QT_LEARN"] and tr.view("cid:1").rec["name"] == "Wizard A"


def test_tracker_manual_ticks_and_zone_mark_reset(cat, tmp_path):
    p = tmp_path / "qp.json"
    tr = QT.QuestTracker(p, cat)
    k = "name:wizard c"
    assert tr.view(k) is None
    tr.set_done(k, "AH", ["AH-FORB-SIDE-001"], True)
    v = tr.view(k)
    assert v.done(cat, "AH", "Z06") == 1 and v.done(cat, "AH", "Z07") is None
    tr.set_done(k, "AH", ["AH-FORB-SIDE-001"], False)
    assert tr.view(k).done(cat, "AH", "Z06") is None
    tr.mark_zone(k, "AH", "Z07", True)
    assert tr.view(k).done(cat, "AH", "Z07") == 6 and tr.view(k).done(cat, "AH") == 6
    tr.mark_zone(k, "AH", "Z07", False)
    assert tr.view(k).done(cat, "AH", "Z07") == 0                       # aligned: 0, not '?'
    tr.mark_zone(k, "AH", "", True)                                      # the unassigned OR group counts once
    assert tr.view(k).done(cat, "AH", "") == 1
    tr.mark_zone(k, "AH", "Z06", True, scope="main")
    assert tr.view(k).done(cat, "AH", "Z06") == 2 and tr.view(k).done(cat, "AH", "Z06", "side") == 0
    assert QT.QuestTracker(p, cat).view(k).done(cat, "AH", "Z06") == 2


def test_tracker_survives_a_broken_file(cat, tmp_path):
    p = tmp_path / "qp.json"
    p.write_text("{not json", encoding="utf-8")
    tr = QT.QuestTracker(p, cat)
    assert tr.characters() == []
    tr.set_done("cid:9", "AH", ["AH-BLUE-SIDE-002"], True)
    assert json.loads(p.read_text(encoding="utf-8"))["characters"]["cid:9"]["done"]


# ===================================================================== 4. GUI: badge + Quests page
def _book(cat, tmp_path):
    from src.ui.controller import MockController
    from src.ui.quest_book import QuestBook
    ctl = MockController()
    tr = QT.QuestTracker(tmp_path / "qp.json", cat)
    return ctl, QuestBook(ctl, tracker=tr, catalog=cat, poll_ms=0)


def test_badge_shows_zone_and_world_counts(cat, tmp_path):
    from src import i18n
    from src.ui.widgets.quest_badge import QuestProgressBadge
    _app()
    i18n.set_language("it")
    try:
        ctl, book = _book(cat, tmp_path)
        b = QuestProgressBadge(ctl, book=book)
        b.resize(1200, 24); b.show()
        book.on_raw({"ok": True, "zone": ZANDER, "tracked": None, "active": [], "character_id": 5,
                     "character": "Wizard D", "names": {"world": "Ahmarra", "zone": "Akasha di Zander"}})
        assert b.label.text() == "Ahmarra · Akasha di Zander (Zanders Akasha)  ·  Missioni ?/6  ·  Mondo ?/10"   # v1.3.0: interior shown
        book.mark_zone("cid:5", "AH", "Z07", True)
        assert b.label.text() == "Ahmarra · Akasha di Zander (Zanders Akasha)  ·  Missioni 6/6  ·  Mondo 6/10"
        book.on_raw({"ok": False, "code": "not_ready"})
        assert "Missioni 6/6" in b.label.text()                          # hooks restarting: last good text
        book.on_raw({"ok": False, "code": "no_client"})
        assert b.label.text() == ""
    finally:
        i18n.set_language("en")


def test_quests_page_lists_all_zones_highlights_current_and_edits(cat, tmp_path):
    from PyQt6.QtCore import Qt
    from src.ui.pages.quests import QuestsPage
    app = _app()
    ctl, book = _book(cat, tmp_path)
    page = QuestsPage(ctl, book=book)
    book.on_raw({"ok": True, "zone": ZANDER, "tracked": None, "active": [{"id": 1, "key": "QT_B2"}],
                 "character_id": 6, "character": "Wizard E", "names": {}})
    app.processEvents()
    assert page.world == "AH" and page.char == "cid:6"
    zones = page.zone_items()
    assert {"Z06", "Z07", "Z08", "Z10", ""} <= set(zones)
    assert zones["Z07"].font(0).bold() and zones["Z07"].isExpanded()
    assert zones["Z07"].text(1) == "?/6" and zones["Z07"].childCount() == 6
    states = [zones["Z07"].child(i).text(2) for i in range(6)]
    assert "active" in states
    page.tree.setCurrentItem(zones["Z07"])
    page.mark_selected_zone(True)
    app.processEvents()
    assert page.zone_items()["Z07"].text(1) == "6/6" and "6/10" in page.bar.format()
    it = page.zone_items()["Z07"].child(0)
    it.setCheckState(0, Qt.CheckState.Unchecked)                         # manual untick
    app.processEvents()
    assert page.zone_items()["Z07"].text(1) == "5/6"
    page.set_scope("side")
    assert page.zone_items()["Z07"].childCount() == 2
    page.tree.setCurrentItem(page.zone_items()["Z07"])
    page.mark_selected_zone(False)
    app.processEvents()
    assert page.zone_items()["Z07"].text(1) == "0/2"
    page.set_world("MS")
    assert "MS_War" in page.zone_items() and page.world == "MS"
    page.follow_client()
    assert page.world == "AH"
