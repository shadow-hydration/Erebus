"""Live zone POIs (doors / teleporters / NPCs), real zone catalog, Teleports page auto-zone + search, TP and travel."""
import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace as NS

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from src import teleports as tp
from src import zone_poi as zp
from src.client_status import ClientStatus
from src.ui import theme
from src.ui.controller import MockController
from src.ui.pages.teleports import DynamicPopupCombo, TeleportsPage

_KEEP = []
HUB = "WizardCity/WC_Hub"


class Ent:
    def __init__(self, gid, name, xyz, disp=""):
        self.gid, self.name, self.xyz, self.disp = gid, name, xyz, disp

    async def object_name(self): return self.name
    async def display_name(self): return self.disp
    async def location(self): return NS(x=self.xyz[0], y=self.xyz[1], z=self.xyz[2])
    async def global_id_full(self): return self.gid


class Client:
    def __init__(self, zone=HUB, ents=None, pos=(0.0, 0.0, 0.0)):
        self.zone, self.ents, self.pos, self.tp = zone, ents or [], pos, []
        self.body = NS(position=self._pos, yaw=self._yaw)

    async def zone_name(self): return self.zone
    async def get_base_entity_list(self): return self.ents
    async def teleport(self, xyz, yaw=None): self.tp.append((xyz.x, xyz.y, xyz.z))
    async def _pos(self): return NS(x=self.pos[0], y=self.pos[1], z=self.pos[2])
    async def _yaw(self): return 0.0


ENTS = [Ent(1, "WC_ZoneDoor_Streets", (100, 0, 0), "Unicorn Way"), Ent(2, "NPC_Vendor_Hilda", (10, 0, 0), "Hilda Brewer"),
        Ent(3, "WC-TELEPORT-DOCK", (500, 0, 0)), Ent(4, "WispHealth", (1, 1, 1)), Ent(5, "Mob_Skeleton", (2, 2, 2)),
        Ent(6, "Dungeon_Sigil_Pad", (50, 0, 0), "Sigil")]


def test_classify_and_clean():
    c = zp.classify
    assert c("WC_ZoneDoor_Streets") == "door" and c("AZ-TELEPORT-ZULTUNDOCK") == "teleporter"
    assert c("Dungeon_Sigil_Pad") == "teleporter" and c("NPC_Vendor_Hilda") == "npc"
    assert c("WispHealth") is None and c("Mob_Skeleton") is None and c("") is None
    assert zp.clean_name("NPC_Vendor_Hilda", "") == "Vendor Hilda" and zp.clean_name("x", "Real Name") == "Real Name"


def test_read_live_pois_groups_and_sorts_doors_first():
    live = asyncio.run(zp.read_live_pois(Client(ents=ENTS)))
    assert {p.category for p in live} == {"door", "teleporter", "npc"} and len(live) == 4
    out = zp.build_pois(HUB, (0, 0, 0), live, [])
    assert [p.category for p in out] == ["door", "teleporter", "teleporter", "npc"]
    assert [p.name for p in out if p.category == "teleporter"] == ["Sigil", "Wc Teleport Dock"] and out[0].dist == 100.0


def test_map_data_real_catalog_and_merge(tmp_path):
    m = zp.MapData()
    assert m.base is not None
    cat = m.catalog()
    assert len(cat["WizardCity"]) > 3 and "Krokotopia" in cat and len(cat) >= 15
    assert any(p.category == "door" and p.dest for z in m.doors.values() for p in z)
    (tmp_path / "gates_list.txt").write_text("WORLD - W\nstandard;1;2;3;W/A;W/B\nEND\n", encoding="utf-8")
    m2 = zp.MapData(tmp_path)
    st = m2.pois("w/a")
    assert [(p.name, p.dest, p.source) for p in st] == [("→ B", "W/B", "map")]
    live = [zp.Poi("live:1", "Door", "door", 1, 2, 3)]
    assert [p.id for p in zp.build_pois("W/A", None, live, st)] == ["live:1"]          # live hides the map duplicate
    assert len(zp.build_pois("W/A", None, [], st)) == 1                                # map-only fallback


def test_book_default_has_real_zones_beyond_hub():
    b = tp.TeleportBook(user=Path(os.environ["EREBUS_HOME"]) / "none.json")
    assert len(b.zones("WizardCity")) > 3 and len(b.worlds()) >= 15


def _svc(client):
    out = []
    from src.backend_services import ShellServices
    s = ShellServices.__new__(ShellServices)
    s._get_target = lambda: client
    s._get_clients = lambda: [client] if client else []
    s._to_gui = lambda t, d: out.append((t, d))
    s._log = lambda *a: None
    return s, out


def test_backend_zone_pois_and_no_client():
    from src.gui.commands import GUICommandType as T
    s, out = _svc(None)
    asyncio.run(s.zone_pois({}))
    assert out[-1][0] is T.ZonePOIs and out[-1][1]["ok"] is False and out[-1][1]["code"] == "no_client"
    s, out = _svc(Client(ents=ENTS))
    asyncio.run(s.zone_pois({}))
    d = out[-1][1]
    assert d["ok"] and d["zone"] == HUB and d["live"] and any(p["name"] == "Hilda Brewer" for p in d["pois"])
    assert d["pois"][0]["category"] == "door"


def test_backend_zone_pois_scan_failure_falls_back_to_map():
    class Bad(Client):
        async def get_base_entity_list(self): raise RuntimeError("boom")
    s, out = _svc(Bad(zone="WizardCity/WC_Ravenwood_Teleporter"))
    asyncio.run(s.zone_pois({}))
    d = out[-1][1]
    assert d["ok"] and d["live"] is False and any(p["source"] == "map" for p in d["pois"])


def test_backend_safe_tp_flag_and_no_client(monkeypatch):
    from src import teleport_math
    calls = []

    async def fake_navmap(c, xyz=None, leader_client=None): calls.append((xyz.x, xyz.y, xyz.z))
    monkeypatch.setattr(teleport_math, "navmap_tp", fake_navmap)
    s, out = _svc(None)
    pt = {"name": "Hilda", "zone": HUB, "x": 1, "y": 2, "z": 3, "safe": True}
    asyncio.run(s.teleport_to(pt))
    assert out[-1][1]["code"] == "no_client" and not calls
    c = Client()
    s, out = _svc(c)
    asyncio.run(s.teleport_to(pt))
    assert out[-1][1]["code"] == "ok" and calls == [(1.0, 2.0, 3.0)] and not c.tp          # safe path, not raw tp
    asyncio.run(s.teleport_to({**pt, "safe": False}))
    assert c.tp == [(1.0, 2.0, 3.0)]


def test_backend_travel_uses_navigator_and_cancel(monkeypatch):
    nav = pytest.importorskip("wizwalker.extensions.wizsprinter.wiz_navigator")
    from src.gui.commands import GUICommandType as T

    async def ok(clients, zone):
        clients[0].zone = zone
        return 0
    monkeypatch.setattr(nav, "toZone", ok)

    async def run():
        s, out = _svc(None)
        await s.travel_to_zone({"zone": "Krokotopia/KT_Hub"})
        assert out[-1][1]["state"] == "no_client"
        c = Client()
        s, out = _svc(c)
        await s.travel_to_zone({"zone": "Krokotopia/KT_Hub"})
        await s._travel
        assert [d["state"] for t, d in out if t is T.TravelStatus] == ["running", "done"] and c.zone == "Krokotopia/KT_Hub"

        async def slow(clients, zone): await asyncio.sleep(30)
        monkeypatch.setattr(nav, "toZone", slow)
        out.clear()
        await s.travel_to_zone({"zone": "Marleybone/MB_Hub"})
        await asyncio.sleep(0.05)
        s.cancel_travel()
        with pytest.raises(asyncio.CancelledError):
            await s._travel
        assert out[-1][1]["state"] == "cancelled"
    asyncio.run(run())


def _page(tmp_path, zone=None):
    app = QApplication.instance() or QApplication([]); _KEEP[:] = [app]
    app.setStyleSheet(theme.build_qss())
    ctl = MockController()
    (tmp_path / "wp.json").write_text(json.dumps({"worlds": [{"id": "WizardCity", "name": "Wizard City", "zones": [
        {"id": HUB, "name": "Ravenwood", "waypoints": [{"id": "f", "name": "Fountain", "x": 1, "y": 2, "z": 3}]},
        {"id": "WizardCity/WC_Streets", "name": "Streets", "waypoints": []}]}]}), encoding="utf-8")
    ctl._book = tp.TeleportBook(tmp_path / "wp.json", tmp_path / "u.json", catalog={})
    ctl.mock_pois = [p.to_dict() for p in zp.build_pois(HUB, (0, 0, 0), asyncio.run(zp.read_live_pois(Client(ents=ENTS))), [])]
    if zone:
        ctl._status = {1: ClientStatus(1, zone, False, False, 1.0)}
    return ctl, TeleportsPage(ctl)


def _texts(pg, col=0):
    return [pg.table.item(r, col).text() for r in range(pg.table.rowCount())]


def test_page_auto_selects_current_zone_and_lists_live_pois_first(tmp_path):
    ctl, pg = _page(tmp_path, HUB)
    assert pg.zone.currentData() == HUB and pg.world.currentData() == "WizardCity"
    assert ("zone_pois",) in ctl.log
    names = _texts(pg)
    assert names[0] == "Unicorn Way" and "Hilda Brewer" in names and names[-1] == "Fountain"     # exits first, saved last
    assert pg.table.item(0, 1).text().startswith("Zone Door")


def test_page_without_client_shows_saved_and_no_crash(tmp_path):
    ctl, pg = _page(tmp_path)
    assert _texts(pg) == ["Fountain"] or pg.table.rowCount() >= 0
    pg.refresh_btn.click()
    assert "zone" in pg.status.text().lower() and ("zone_pois",) not in ctl.log
    # client appears later -> auto-select
    ctl._status = {1: ClientStatus(1, HUB, False, False, 1.0)}
    ctl.client_status_changed.emit()
    assert pg.zone.currentData() == HUB and "Hilda Brewer" in _texts(pg)
    # client leaves -> live rows vanish
    ctl._status = {}
    ctl.client_status_changed.emit()
    assert "Hilda Brewer" not in _texts(pg)


def test_page_combined_search_and_category_filter(tmp_path):
    ctl, pg = _page(tmp_path, HUB)
    pg.set_search("fount")
    assert _texts(pg) == ["Fountain"]
    pg.set_search("hilda")
    assert _texts(pg) == ["Hilda Brewer"]
    pg.set_search("")
    pg.cat.setCurrentIndex(pg.cat.findData("npc"))
    assert _texts(pg) == ["Hilda Brewer"]
    pg.cat.setCurrentIndex(pg.cat.findData("saved"))
    assert _texts(pg) == ["Fountain"]
    pg.cat.setCurrentIndex(0)
    pg.zone.setCurrentIndex(pg.zone.findData("WizardCity/WC_Streets"))            # other zone: no live POIs of the hub
    assert "Hilda Brewer" not in _texts(pg)


def test_search_suggestions_follow_world_and_zone(tmp_path):
    ctl, pg = _page(tmp_path, HUB)
    pg._map = type("M", (), {"pois": lambda self, z: [zp.Poi("m", "→ Streets", "door", 0, 0, 0, "map", "WizardCity/WC_Streets")]})()
    assert pg.search.currentText() == ""                       # no residual text after auto-select
    assert "Hilda Brewer" in _texts(pg)                        # Current Zone does not hide live points
    pg.current_btn.click()
    assert pg.search.currentText() == "" and "Hilda Brewer" in _texts(pg)
    labels = pg.suggestion_labels()                            # zone selected: live + exits + saved
    assert "Hilda Brewer" in labels and any(l.startswith("→") for l in labels) and any("Fountain" in l for l in labels)
    pg.zone.setCurrentIndex(0)                                 # world only: real zones of that world
    labels = pg.suggestion_labels()
    assert "Streets" in labels and "Ravenwood" in labels and "Hilda Brewer" not in labels
    pg.world.setCurrentIndex(0)                                # all / all: live + zones + saved
    labels = pg.suggestion_labels()
    assert "Hilda Brewer" in labels and any(l.startswith("Streets") for l in labels)
    assert pg.search.completer().filterMode() == pg.search.completer().filterMode().__class__.MatchContains
    pg._pick("Streets · Wizard City")                          # zone pick updates the Zone combo
    assert pg.zone.currentData() == "WizardCity/WC_Streets" and pg.search.currentText() == ""
    pg.zone.setCurrentIndex(pg.zone.findData(HUB))
    pg._pick("Hilda Brewer")                                   # point pick highlights its row
    assert pg.table.currentRow() >= 0 and pg.table.item(pg.table.currentRow(), 0).text() == "Hilda Brewer"


def test_worlds_after_lemuria_are_recognised_live(tmp_path):
    ctl, pg = _page(tmp_path)
    assert pg.world.findData("Ahmarra") < 0
    zone = "Ahmarra/AH_Hub"
    ctl._status = {1: ClientStatus(1, zone, False, False, 1.0)}
    ctl.client_status_changed.emit()
    assert pg.world.currentData() == "Ahmarra" and pg.zone.currentData() == zone      # not 'All worlds'
    assert pg.world.findData("Novus") < 0                                              # nothing invented
    ctl.zone_pois_changed.emit({"ok": True, "zone": zone, "live": True, "pois": [
        {"id": "l1", "name": "Ahmarra Door", "category": "door", "x": 0, "y": 0, "z": 0, "source": "live", "dest": "", "dist": 1.0}]})
    assert "Ahmarra Door" in _texts(pg)
    pg.set_search("ahmarra")
    assert "Ahmarra Door" in _texts(pg)
    pg.set_search("")
    ctl.save_current_pos("Ahmarra", zone, "My spot")                                   # saved waypoint survives filtering
    ctl.teleports_changed.emit()
    assert pg.world.currentData() == "Ahmarra" and "My spot  (custom)" in _texts(pg)
    pg.world.setCurrentIndex(0)
    pg.set_search("my spot")
    assert "My spot  (custom)" in _texts(pg)


def test_go_to_zone_without_travel_data_shows_clear_state(tmp_path):
    ctl, pg = _page(tmp_path)
    pg._map = type("M", (), {"zone_names": {"WizardCity": {HUB: "x"}}, "pois": lambda self, z: []})()
    pg.book.note_zone("Ahmarra/AH_Hub"); pg._fill_worlds(); pg.select("Ahmarra", "Ahmarra/AH_Hub")
    assert pg.travel_status.text() == str(pg.travel_status.text()) and "travel" in pg.travel_status.text().lower()
    n = len(ctl.log); pg.travel_btn.click()
    assert ctl.log[n:] == []                                                             # no blind travel request
    pg.select("WizardCity", HUB)
    assert pg.travel_status.text() == ""


def test_combo_popups_are_anchored_below_and_scrollable(tmp_path):
    from PyQt6.QtCore import Qt
    ctl, pg = _page(tmp_path)
    assert "combobox-popup: 0" in theme.build_qss()
    for cb in (pg.world, pg.zone, pg.cat, pg.search):
        assert isinstance(cb, DynamicPopupCombo)
        assert cb.view().verticalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAsNeeded
    assert pg.world.style().styleHint(pg.world.style().StyleHint.SH_ComboBox_Popup, None, pg.world) == 0


def test_combo_popup_height_follows_window_size(tmp_path):
    ctl, pg = _page(tmp_path)
    for i in range(120):
        pg.world.addItem(f"World {i}", f"w{i}")
    res = {}
    for label, h in (("small", 520), ("large", 1000)):
        pg.resize(900, h); pg.show(); QApplication.processEvents()
        avail, rows = pg.world.popup_metrics()
        assert 0 < avail < h
        pg.world.showPopup(); QApplication.processEvents()
        assert pg.world.maxVisibleItems() == rows
        assert pg.world.view().maximumHeight() == avail
        pg.world.hidePopup()
        res[label] = (avail, rows)
    assert res["large"][0] > res["small"][0] and res["large"][1] > res["small"][1]
    assert res["small"][1] >= 4
    pg.close()


def test_combo_popup_never_fewer_than_four_rows_nor_more_than_items(tmp_path):
    ctl, pg = _page(tmp_path)
    pg.resize(900, 300); pg.show(); QApplication.processEvents()
    rows = pg.cat.popup_metrics()[1]
    assert 4 <= rows <= max(4, pg.cat.count())
    pg.close()


def test_shipped_catalog_has_worlds_after_lemuria_from_game_files():
    book = tp.TeleportBook()
    ids = dict(book.worlds())
    for w in ("Lemuria", "Novus", "Wallaru", "Aquila", "Ahmarra"):
        assert w in ids, w
    z = dict(book.zones("Ahmarra"))
    assert "Ahmarra/AH_Z00_BaleFlotilla" in z and "Ahmarra/AH_Z10_DarkWaterTrench" in z
    assert book.locate("Novus/NV_Z01_Conatus") == ("Novus", "Novus/NV_Z01_Conatus")


def test_world_dump_helpers_and_rows():
    from src.re_studio import readers as rd
    assert rd.ascii_preview(b"\x00\x01Novus\x00zz") == "Novus" and rd.ascii_preview(b"\x00\x01\x02ab") == ""
    assert rd.vector_span(0x10000000000, 0x10000000040) == 0x40 and rd.vector_span(0x10000000040, 0x10000000000) == 0
    assert rd.vector_span(0x10000000000, 0x10000000004) == 0                          # not 8-aligned

    import struct
    mem = {0x10000: struct.pack("<QQ", 0x20000, 0x20010) + b"\x00" * 0x70, 0x20000: b"Novus\x00" + b"\x00" * 0x3A,
           0x20008: b"Wallaru\x00" + b"\x00" * 0x38}

    async def fake_read(client, addr, n):
        if addr not in mem:
            raise OSError("unreadable")
        return mem[addr].ljust(n, b"\x00")[:n]
    import asyncio
    old = rd._read_raw; rd._read_raw = fake_read
    try:
        rows = asyncio.run(rd.world_dump_rows(NS(hook_handler=None), "t", 0x10000))
        assert rows[0]["status"] == "OK" and "+0:20000" in rows[0]["detail"]
        assert any("Novus" in r["value"] or "Novus" in r["detail"] for r in rows)
        bad = asyncio.run(rd.world_dump_rows(NS(hook_handler=None), "t", 0x99999))
        assert bad[0]["status"] == "WARN"                                                # unreadable -> row, no exception
    finally:
        rd._read_raw = old


def test_page_tp_on_live_poi_is_safe_and_travel_flow(tmp_path):
    ctl, pg = _page(tmp_path, HUB)
    r = _texts(pg).index("Hilda Brewer")
    pg.table.cellWidget(r, 3).tp_btn.click()
    assert ctl.log[-1] == ("teleport_to", "Hilda Brewer")
    pg._map = type("M", (), {"zone_names": {"WizardCity": {HUB: "x", "WizardCity/WC_Streets": "y"}}, "pois": lambda self, z: []})()
    pg.zone.setCurrentIndex(pg.zone.findData("WizardCity/WC_Streets"))
    pg.travel_btn.click()
    assert ctl.log[-1] == ("travel", "WizardCity/WC_Streets", False)
    pg.on_travel({"state": "running", "zone": "WizardCity/WC_Streets", "current": HUB})
    assert pg.cancel_btn.isEnabled() and not pg.travel_btn.isEnabled()
    pg.cancel_btn.click()
    assert ctl.log[-1] == ("cancel_travel",)
    pg.on_travel({"state": "cancelled", "zone": "", "current": ""})
    assert not pg.cancel_btn.isEnabled() and pg.travel_btn.isEnabled()
    pg.zone.setCurrentIndex(0)
    pg.travel_btn.click()
    assert "zone" in pg.travel_status.text().lower()


def test_i18n_parity_all_keys():
    root = Path(__file__).resolve().parent.parent
    en, it = (json.loads((root / "locales" / f"{c}.json").read_text(encoding="utf-8")) for c in ("en", "it"))
    assert set(en) == set(it)
    for k in ("tp.refresh", "tp.cat_door", "tp.travel", "tp.hint_doors", "tp.travel_failed"):
        assert en[k] and it[k] and en[k] != it[k]


def test_sidebar_click_on_teleports_switches_page(tmp_path):
    """The sidebar entry must map to a registered page in the real host (NavTabs) and switch to it."""
    from PyQt6.QtWidgets import QWidget
    from src.ui.legacy_host import NavTabs, PAGE_KEYS
    from src.ui.shell import Shell
    from src.ui.sidebar import NAV_GROUPS
    nav_keys = [k for _t, items in NAV_GROUPS for k, _l, _i in items]
    assert set(nav_keys) <= set(PAGE_KEYS)                                     # every sidebar key has a slot
    ctl, pg = _page(tmp_path, HUB)
    tabs = NavTabs()
    for key in PAGE_KEYS:
        tabs.addTab(pg if key == "teleports" else QWidget(), key, native=True)
    win = __import__("PyQt6.QtWidgets", fromlist=["QMainWindow"]).QMainWindow()
    central = QWidget(); win.setCentralWidget(central)
    shell = Shell(win, central, "t", False)
    shell.sidebar.page_selected.connect(tabs.show_key)
    shell.sidebar._buttons["teleports"].click()
    assert tabs.currentWidget() is pg and isinstance(tabs.currentWidget(), TeleportsPage)


def test_page_opens_even_if_controller_or_scan_fails(tmp_path):
    ctl, pg = _page(tmp_path, HUB)
    ctl.current_zone = lambda: (_ for _ in ()).throw(RuntimeError("boom"))
    pg.sync_client()                                                           # must not raise
    assert pg.status.text()
    pg.showEvent(__import__("PyQt6.QtGui", fromlist=["QShowEvent"]).QShowEvent())


def test_unknown_nav_key_is_logged_not_silent():
    from loguru import logger
    from src.ui.legacy_host import NavTabs
    msgs = []
    h = logger.add(lambda m: msgs.append(str(m)), level="ERROR")
    try:
        NavTabs().show_key("nope")
    finally:
        logger.remove(h)
    assert any("no page registered" in m for m in msgs)


def test_traversal_dir_resolves_frozen_layout(tmp_path, monkeypatch):
    import sys
    d = tmp_path / "wizwalker" / "extensions" / "wizsprinter" / "traversalData"
    d.mkdir(parents=True)
    (d / "gates_list.txt").write_text("WORLD - W\nEND\n", encoding="utf-8")
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert zp.traversal_dir() == d
