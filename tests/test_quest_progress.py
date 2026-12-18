"""Mainline storyline progress: language-independent matching and counts, plus the header badge."""
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from src import quest_progress as qp
from src.ui import theme
from src.ui.controller import MockController
from src.ui.widgets.quest_badge import QuestProgressBadge

RAW = {"worlds": [{"id": "W", "zones": [
    {"id": "W/Z1", "quests": [{"id": 1, "key": "k1", "title": {"en": "First", "it": "Primo"}}, {"key": "k2"}]},
    {"id": "W/Z2", "quests": [{"key": "k3"}, {"key": "k4"}, {"key": "k5", "title": {"en": "Last", "it": "Ultimo"}}]},
    {"id": "W/Z3", "quests": [{"key": "k6"}]}]}]}


@pytest.fixture
def data(tmp_path):
    f = tmp_path / "m.json"; f.write_text(json.dumps(RAW), encoding="utf-8")
    return qp.ProgressData.load(f)


def q(key=None, id=None, title=None, mainline=True):
    return {"key": key, "id": id, "title": title, "mainline": mainline}


def test_first_middle_last_quest_of_zone_and_world(data):
    r = qp.compute(data, "W/Z1", q("k1"), [])
    assert (r["status"], r["zone_quests_left"], r["world_zones_left"], r["world_quests_left"]) == ("matched", 2, 2, 6)
    r = qp.compute(data, "W/Z2", q("k4"), [])
    assert (r["zone_quests_left"], r["world_zones_left"], r["world_quests_left"]) == (2, 1, 3)
    r = qp.compute(data, "W/Z3", q("k6"), [])
    assert (r["zone_quests_left"], r["world_zones_left"], r["world_quests_left"]) == (1, 0, 1)


def test_match_is_language_independent_id_key_then_title(data):
    assert qp.compute(data, "W/Z1", q(id=1), [])["world_quests_left"] == 6                 # by id, no key
    assert qp.compute(data, "W/Z2", q("k5", title="Ultimo"), [], "it")["zone_quests_left"] == 1   # key wins over title
    assert qp.compute(data, "W/Z2", q(title="Ultimo"), [], "it")["status"] == "matched"     # title fallback, IT
    assert qp.compute(data, "W/Z2", q(title="Last"), [], "en")["status"] == "matched"       # title fallback, EN
    assert qp.compute(data, "W/Z2", q(title="Ultimo"), [], "en")["status"] == "side_quest_or_unknown"


def test_side_quest_tracked_falls_back_to_active_mainline(data):
    r = qp.compute(data, "W/Z2", q("side", mainline=False), [q("side", mainline=False), q("k4")])
    assert r["status"] == "matched" and r["quest"] == "k4" and r["world_quests_left"] == 3
    r = qp.compute(data, "W/Z2", q("side", mainline=False), [q("other")])
    assert r["status"] == "side_quest_or_unknown" and r["world_quests_left"] is None
    r = qp.compute(data, "W/Z2", None, [])
    assert r["status"] == "side_quest_or_unknown"


def test_no_client_no_data_and_missing_file(data, tmp_path):
    assert qp.compute(data, "", None, [], has_client=False)["status"] == "no_client"
    assert qp.compute(data, "Other/Z", q("k1"), [])["status"] == "no_data"
    assert qp.ProgressData.load(tmp_path / "nope.json").worlds == {}
    assert qp.ProgressData.load().worlds is not None                       # shipped file parses


def test_quest_in_other_zone_leaves_zone_count_unknown(data):
    r = qp.compute(data, "W/Z1", q("k4"), [])
    assert r["zone_quests_left"] is None and r["world_zones_left"] == 1


def _app():
    app = QApplication.instance() or QApplication([]); app.setStyleSheet(theme.build_qss()); return app


def test_badge_updates_text_tooltip_and_dedups(data):
    from src.client_status import ClientStatus
    _KEEP = _app()
    ctl = MockController()
    ctl._status = {1: ClientStatus(1, "W/Z2", False, False, 1.0)}
    b = QuestProgressBadge(ctl, data, poll_ms=3_600_000)
    b.resize(1000, 24); b.show(); _KEEP.processEvents()
    ctl.mock_quests = {"ok": True, "zone": "W/Z2", "tracked": q("k4"), "active": [q("k4")]}
    b.poll()
    assert ("quest_progress",) in ctl.log
    # v1.1.1: the storyline counts come first, then `World · Zone` (no side-quest catalog for this fake world)
    assert b.label.text() == "Zone: 2 quests · World: 3 quests · 1 zones   |   W · Z2"
    assert "W/Z2" in b.toolTip() and "k4" in b.toolTip()
    r = b.result
    b.on_raw(dict(ctl.mock_quests))
    assert b.result is r                                                    # identical payload: nothing recomputed
    b.resize(220, 24); _KEEP.processEvents(); b._fit()
    assert b.label.text() == "2 · 3 · 1"                                    # narrow window: compact form
    b.resize(40, 24); _KEEP.processEvents(); b._fit()
    assert b.label.text().endswith("…")                                     # v1.1.1: elided, never cut mid-glyph
    b.resize(220, 24); _KEEP.processEvents()
    ctl.mock_quests = {"ok": True, "zone": "W/Z2", "tracked": q("x", mainline=False), "active": []}
    b.poll()
    assert b.label.text() == "W · Z2" and "W/Z2" in b.toolTip()          # no counts: compact World · Zone, not a bare dash
    ctl._status = {}
    b.poll()
    assert b.result["status"] == "no_client" and b.label.text() == ""
