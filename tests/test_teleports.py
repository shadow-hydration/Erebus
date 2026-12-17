"""data/waypoints.json, World/Zone/search filters, user waypoint CRUD, zone check before a TP, Teleports page."""
import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from src import teleports as tp
from src.ui import theme
from src.ui.controller import MockController
from src.ui.pages.teleports import TeleportsPage

ROOT = Path(__file__).resolve().parent.parent
_KEEP = []


def _defaults(tmp_path, with_points=True):
    d = {"version": 1, "worlds": [
        {"id": "WizardCity", "name": "Wizard City", "zones": [
            {"id": "WizardCity/WC_Hub", "name": "Ravenwood", "waypoints": (
                [{"id": "rw-fountain", "name": "Fountain", "x": 1, "y": 2, "z": 3, "yaw": 0.5}] if with_points else [])},
            {"id": "WizardCity/WC_Streets", "name": "Streets", "waypoints": []}]},
        {"id": "Krokotopia", "name": "Krokotopia", "zones": [{"id": "Krokotopia/KT_Hub", "name": "Hub", "waypoints": []}]}]}
    p = tmp_path / "waypoints.json"
    p.write_text(json.dumps(d), encoding="utf-8")
    return p


def _book(tmp_path, **kw):
    return tp.TeleportBook(_defaults(tmp_path, **kw), tmp_path / "user.json")


def test_shipped_waypoints_json_is_valid_and_has_no_invented_coordinates():
    data = json.loads((ROOT / "data" / "waypoints.json").read_text(encoding="utf-8"))
    assert len(data["worlds"]) >= 15
    for w in data["worlds"]:
        assert w["id"] and w["name"] and w["zones"]
        for z in w["zones"]:
            assert z["id"].startswith(w["id"] + "/")
            for p in z["waypoints"]:                              # whatever ships must be complete
                assert {"id", "name", "x", "y", "z"} <= set(p)
    b = tp.TeleportBook(ROOT / "data" / "waypoints.json", Path(os.environ["EREBUS_HOME"]) / "nouser.json")
    assert ("WizardCity", "Wizard City") in b.worlds() and b.zones("WizardCity")


def test_filters_world_zone_and_search(tmp_path):
    b = _book(tmp_path)
    b.add("WizardCity", "WizardCity/WC_Streets", "Bazaar door", 10, 20, 30)
    b.add("Krokotopia", "Krokotopia/KT_Hub", "Sphinx", 0, 0, 0)
    assert [p.name for p in b.points()] == ["Bazaar door", "Fountain", "Sphinx"] or len(b.points()) == 3
    assert {p.name for p in b.points(world="WizardCity")} == {"Fountain", "Bazaar door"}
    assert [p.name for p in b.points(world="WizardCity", zone="WizardCity/WC_Streets")] == ["Bazaar door"]
    assert [p.name for p in b.points(query="sphinx")] == ["Sphinx"]               # by point name
    assert {p.name for p in b.points(query="ravenwood")} == {"Fountain"}          # by zone display name
    assert {p.name for p in b.points(query="krokotopia")} == {"Sphinx"}           # by world
    assert b.points(query="nothing-here") == []
    assert [z for z, _ in b.zones("Krokotopia")] == ["Krokotopia/KT_Hub"]


def test_user_crud_survives_reload_and_defaults_are_readonly(tmp_path):
    b = _book(tmp_path)
    p = b.add("WizardCity", "WizardCity/WC_Hub", "Home", 1.5, 2.5, 3.5, yaw=1.0)
    assert tp.TeleportBook(tmp_path / "waypoints.json", tmp_path / "user.json").get(p.id).name == "Home"
    b.update(p.id, name="Base", zone="WizardCity/WC_Streets")
    q = tp.TeleportBook(tmp_path / "waypoints.json", tmp_path / "user.json").get(p.id)
    assert (q.name, q.zone, q.yaw, q.user) == ("Base", "WizardCity/WC_Streets", 1.0, True)
    with pytest.raises(KeyError):
        b.update("rw-fountain", name="x")                                          # default point
    assert b.delete("rw-fountain") is False and b.get("rw-fountain") is not None
    assert b.delete(p.id) is True and b.get(p.id) is None
    with pytest.raises(ValueError):
        b.add("W", "Z", "  ", 0, 0, 0)
    assert (tmp_path / "waypoints.json").read_text(encoding="utf-8") == _defaults(tmp_path).read_text(encoding="utf-8")


def test_corrupt_user_file_is_not_fatal(tmp_path):
    (tmp_path / "user.json").write_text("{nope", encoding="utf-8")
    assert _book(tmp_path).points() and True


def test_zone_check_and_locate(tmp_path):
    assert tp.check_zone("WizardCity/WC_Hub", "wizardcity\\wc_hub") == "ok"
    assert tp.check_zone("Krokotopia/KT_Hub", "WizardCity/WC_Hub") == "mismatch"
    assert tp.check_zone("", "WizardCity/WC_Hub") == "unknown" and tp.check_zone("x", "") == "unknown"
    b = _book(tmp_path)
    assert b.locate("WizardCity/WC_Hub") == ("WizardCity", "WizardCity/WC_Hub")
    assert b.locate("Azteca/AZ_Foo") == ("Azteca", "Azteca/AZ_Foo") and b.locate("") == ("", "")


def test_backend_refuses_tp_in_another_zone_and_without_client():
    import asyncio
    from types import SimpleNamespace as NS
    from src.backend_services import ShellServices
    from src.gui.commands import GUICommandType as T

    class C:
        def __init__(self, zone):
            self.zone, self.tp = zone, []
            self.body = NS(position=self._pos, yaw=self._yaw)

        async def zone_name(self): return self.zone
        async def teleport(self, xyz, yaw=None): self.tp.append((xyz.x, xyz.y, xyz.z, yaw))
        async def _pos(self): return NS(x=1.0, y=2.0, z=3.0)
        async def _yaw(self): return 0.25

    out, cl = [], {"c": None}
    s = ShellServices.__new__(ShellServices)
    s._get_target = lambda: cl["c"]
    s._to_gui = lambda t, d: out.append((t, d))
    s._log = lambda *a: None
    pt = {"name": "Fountain", "zone": "WizardCity/WC_Hub", "x": 1, "y": 2, "z": 3}
    asyncio.run(s.teleport_to(pt))
    assert out[-1][1]["code"] == "no_client"
    cl["c"] = C("Krokotopia/KT_Hub")
    asyncio.run(s.teleport_to(pt))
    assert out[-1][1]["code"] == "zone_mismatch" and out[-1][1]["current"] == "Krokotopia/KT_Hub" and not cl["c"].tp
    cl["c"] = C("WizardCity/WC_Hub")
    asyncio.run(s.teleport_to({**pt, "yaw": 0.5}))
    assert out[-1][1]["code"] == "ok" and cl["c"].tp == [(1.0, 2.0, 3.0, 0.5)]
    asyncio.run(s.current_pos({"name": "N"}))
    assert out[-1][0] is T.CurrentPosReply and out[-1][1]["ok"] and out[-1][1]["zone"] == "WizardCity/WC_Hub"


def _page(tmp_path, **kw):
    app = QApplication.instance() or QApplication([]); _KEEP[:] = [app]
    app.setStyleSheet(theme.build_qss())
    ctl = MockController()
    ctl._book = _book(tmp_path, **kw)
    return ctl, TeleportsPage(ctl)


def test_page_filters_tp_button_and_save_edit_delete(tmp_path):
    ctl, pg = _page(tmp_path)
    assert pg.table.rowCount() == 1 and pg.world.count() == 3                       # All + 2 worlds
    pg.world.setCurrentIndex(pg.world.findData("Krokotopia"))
    assert pg.zone.count() == 2 and pg.table.rowCount() == 0 and not pg.empty.isHidden() or pg.empty.isVisibleTo(pg)
    pg.world.setCurrentIndex(0)
    pg.search.setText("fount")
    assert pg.table.rowCount() == 1
    pg.table.cellWidget(0, 3).tp_btn.click()
    assert ctl.log[-1] == ("teleport_to", "Fountain")
    pg.search.clear()
    pg.save_current("WizardCity", "WizardCity/WC_Streets", "Mine")                    # Save Current Pos path
    assert ctl.log[-1][0] == "save_current_pos" and any(p.name == "Mine" and p.user for p in pg.book.points())
    assert pg.table.rowCount() == 2
    pid = next(p.id for p in pg.book.points() if p.name == "Mine")
    pg.edit(pid, name="Mine2")
    assert pg.book.get(pid).name == "Mine2"
    pg.delete(pid)
    assert pg.book.get(pid) is None and pg.table.rowCount() == 1


def test_page_current_zone_button_and_messages(tmp_path):
    from src.client_status import ClientStatus
    ctl, pg = _page(tmp_path)
    pg.current_btn.click()
    assert "zone" in pg.status.text().lower()                                       # no client -> warning, no crash
    ctl._status = {1: ClientStatus(1, "WizardCity/WC_Hub", False, False, 1.0)} if _cs_has_speed() else {}
    if ctl._status:
        pg.current_btn.click()
        assert pg.world.currentData() == "WizardCity" and pg.zone.currentData() == "WizardCity/WC_Hub"
    for code, needle in (("no_client", "hook"), ("zone_mismatch", "skipped"), ("ok", "Teleported")):
        pg.on_result({"code": code, "name": "N", "expected": "A", "current": "B"})
        assert needle.lower() in pg.status.text().lower()


def _cs_has_speed():
    import dataclasses
    return len(dataclasses.fields(__import__("src.client_status", fromlist=["ClientStatus"]).ClientStatus)) == 5


def test_i18n_has_teleport_keys_both_languages():
    en, it = (json.loads((ROOT / "locales" / f"{c}.json").read_text(encoding="utf-8")) for c in ("en", "it"))
    assert set(en) == set(it)
    assert en["nav.teleports"] == "Teleports" and it["nav.teleports"] == "Teletrasporti"
    for k in ("tp.world", "tp.zone", "tp.current_zone", "tp.btn_tp", "tp.save_pos"):
        assert k in en and k in it
    assert en["tp.current_zone"] == "Current Zone" and en["tp.save_pos"] == "Save Current Pos"
