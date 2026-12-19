import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from src.ui import theme
from src.ui.controller import MockController
from src.ui.pages.camera import CameraPage
from src.ui.pages.flythrough import FlythroughPage
from src.ui.pages.hotkeys import HotkeysPage, StateLabel
from src.ui.pages.stats import StatsPage, readout_text
from src.ui.pages.workspace import WorkspacePage
from src.ui.pages.scripts import ScriptsPage, banner_text, hook_precheck
from src.ui.window import MainWindow


_KEEP = []


def _app():
    app = QApplication.instance() or QApplication([])
    _KEEP[:] = [app]            # QApplication must outlive every widget (GC would abort the process)
    app.setStyleSheet(theme.build_qss())
    return app


def test_scripts_page_select_run_pause_stop_import():
    _app()
    ctl = MockController(); ctl.rescan()
    p = ScriptsPage(ctl)
    assert p.table.rowCount() == 2 and p.banner.text().startswith("Found 2")       # v1.3.0: the rows shown
    p.table.selectRow(0)
    assert p.run_btn.isEnabled() and p.import_btn.isEnabled() and not p.pause_btn.isEnabled()
    p.run_btn.click()
    assert ("run", "C:/dl/farm_loop.txt") in ctl.log and p.pause_btn.isEnabled() and "running" in p.status.text()
    p.pause_btn.click()
    assert p.pause_btn.text() == "Resume"
    p.pause_btn.click(); p.stop_btn.click()
    assert ctl.log[-1] == ("stop",) and not p.stop_btn.isEnabled()
    p.import_btn.click(); assert ("import", "C:/dl/farm_loop.txt") in ctl.log
    p.table.selectRow(1)
    assert not p.run_btn.isEnabled() and "unexpected token" in p.preview.toPlainText()
    p.test_btn.click()
    assert ("hook_test",) in ctl.log and "player hook" in p.console.toPlainText()
    p.show_bad.setChecked(True)
    assert ctl.show_invalid() is True


def test_scripts_helpers_and_precheck():
    assert banner_text([{"origin": "DOWNLOADS", "valid": True}]).startswith("Found 1 script(s): 1 in Downloads")
    assert banner_text([]) == ""
    c = MockController().clients()
    assert "hooked" in hook_precheck(c)[0] and hook_precheck([])[1] == theme.WARN


def test_hotkeys_page_bind_clear_reset_and_toggle_state():
    _app()
    ctl = MockController()
    tags: dict = {}
    p = HotkeysPage(ctl, widget_tags=tags)
    assert p.key_labels["toggle_speed"].text() == "F5" and p.key_labels["quest_tp"].text() == "unbound"
    lbl = [v for k, v in tags.items() if k.endswith("Status")]
    assert len(lbl) == 11 and all(isinstance(x, StateLabel) for x in lbl)
    lbl[0].setChecked(True); assert lbl[0].isChecked() and theme.OK in lbl[0].styleSheet()
    ctl.rebind("quest_tp", "F9", ["Ctrl"])
    assert p.key_labels["quest_tp"].text() == "Ctrl+F9"
    p.add_dynamic_row("custom_x"); assert "custom_x" in p.key_labels
    p.clear("quest_tp"); assert p.key_labels["quest_tp"].text() == "unbound"
    ctl.reset_hotkeys(); assert p.key_labels["quest_tp"].text() == "unbound" and p.key_labels["toggle_speed"].text() == "F5"
    ctl.trigger("toggle_speed"); assert ("trigger", "toggle_speed") in ctl.log
    p.update_multi_client_state(2); assert p._multi[0].isEnabled()
    p.update_multi_client_state(0); assert not p._multi[0].isEnabled()
    assert {"add_dynamic_hk_row", "static_ids", "update_multi_client_state", "retheme"} <= set(p.exports())


def test_pilot_window_uses_native_pages():
    _app()
    w = MainWindow(MockController())
    assert isinstance(w._pages["scripts"], ScriptsPage) and isinstance(w._pages["hotkeys"], HotkeysPage)
    assert [type(w._pages[k]) for k in ("workspace", "camera", "stats", "flythrough")] == [
        WorkspacePage, CameraPage, StatsPage, FlythroughPage]
    w.close()


def test_workspace_profile_waypoints_tiling():
    _app()
    ctl = MockController()
    p = WorkspacePage(ctl)
    assert p.profile.currentText() == "Questing" and p.bot_edit.text() == "q.txt" and p.speed.value() == 5.0
    p.bot_edit.setText("b.txt"); p.speed.setValue(7.5)
    p.apply_btn.click()
    assert ctl.profile("Questing") == {"bot": "b.txt", "combat": "", "speed": 7.5}
    assert ("apply_profile", "Questing") in ctl.log
    p.apply_profile("Pet"); assert p.profile.currentText() == "Pet" and ("apply_profile", "Pet") in ctl.log
    assert p.speed.value() == 1.0                                    # Pet default
    p.name_edit.setText("Home"); p.save_btn.click()
    assert ("save_waypoint", "Home") in ctl.log and p.table.rowCount() == 1 and p.name_edit.text() == ""
    assert not p.tp_btn.isEnabled()
    p.table.selectRow(0); assert p.tp_btn.isEnabled() and p.del_btn.isEnabled()
    p.tp_btn.click(); assert ("tp_waypoint", "Home") in ctl.log
    p.del_btn.click(); assert ("del_waypoint", "Home") in ctl.log and p.table.rowCount() == 0
    p.monitor.setCurrentIndex(1); p.tile_btns["grid"].click()
    assert ("tile", "grid", 1) in ctl.log
    ex = p.exports(); assert ex["waypoints"] is ctl.waypoints()
    ex["set_waypoints"]([dict(name="A", zone="Z", x=0, y=0, z=0)]); assert p.table.rowCount() == 1


def test_camera_page_tags_reset_and_set():
    _app()
    ctl, tags = MockController(), {}
    p = CameraPage(ctl, tags)
    assert {"CamXInput", "CamYawInput", "CamRollInput", "CamEntityGIDInput", "CamMaxInput"} <= set(tags)
    tags["CamXInput"].setText("1.5"); tags["CamDistanceInput"].setText("200")
    p.reset_btns["roll"].click(); p.reset_btns["entity"].click()
    assert tags["CamRollInput"].text() == "0" and tags["CamEntityInput"].text() == "Player Object"
    p.reset_btns["gid"].click(); assert ("fetch_gid",) in ctl.log
    p.set_btn.click()
    sent = [e for e in ctl.log if e[0] == "set_camera"][0][1]
    assert sent["x"] == "1.5" and sent["distance"] == "200" and sent["roll"] == "0"
    for b, ev in ((p.populate_btn, "populate_camera"), (p.copy_btn, "copy_camera"), (p.collision_btn, "camera_collision")):
        b.click(); assert (ev,) in ctl.log
    assert sum(1 for e in ctl.log if e[0] == "bind") == 4


def test_stats_page_request_readout_and_exports():
    _app()
    ctl, tags = MockController(), {}
    p = StatsPage(ctl, tags, refresh_ms=10_000)
    assert {"DamageInput", "SchoolInput", "CritStatus"} <= set(tags)
    assert p.selection_valid() is False
    p.duel_circle.set_ally_count(2); p.duel_circle.set_enemy_count(2)
    assert p.selection_valid()
    tags["DamageInput"].setText("1,200 dmg"); tags["SchoolInput"].setCurrentText("Fire")
    p.send_request(view_side="enemy")
    ev = [e for e in ctl.log if e[0] == "stats"][-1]
    assert ev[3] == "1200" and ev[4] == "Fire" and ev[5] is True and ev[6] is False and ev[7] == "enemy"
    assert p.pending_view_side[0] == "enemy"
    ex = p.exports()
    ex["last_calc_school"][0] = "Fire"
    ex["last_stat_response"][0] = [{"key": "est_dmg", "value": "5,000 vs Boss"}, {"key": "name", "value": "Wizard - L170"}]
    ex["update_damage_readout"]()
    assert "Wizard" in p.readout.text() and "5,000" in p.readout.text() and "1200 damage" in p.readout.text()
    assert readout_text([], "", "", True) == ""
    p.view_side("ally")
    ex["update_stat_popup_rows"]([{"key": "health", "label": "Health", "value": "9000"}, {"key": "zzz", "label": "X", "value": "1"}])
    assert p._popup.grid.count() == 6 and p._popup.data[0]["value"] == "9000"
    p.swapped[0] = True; p.send_request()
    assert [e for e in ctl.log if e[0] == "stats"][-1][6] is True
    p.timer.stop(); p._popup.close()


def test_flythrough_page_toggle_and_files(tmp_path):
    _app()
    ctl, tags = MockController(), {}
    p = FlythroughPage(ctl, tags)
    assert tags["flythrough_creator"] is p.editor
    p.editor.setPlainText("cam 0 0 0")
    p.toggle_btn.click(); assert ("fly_run", "cam 0 0 0") in ctl.log
    p.exports()["set_running"](True)
    assert p.toggle_btn.text() == "kill flythrough"
    p.toggle_btn.click(); assert ("fly_kill",) in ctl.log
    p.set_running(False); assert p.toggle_btn.text() == "execute flythrough"
    f = tmp_path / "fly.txt"
    assert p.save_file(str(f)) and f.read_text(encoding="utf-8") == "cam 0 0 0"
    p.editor.clear(); assert p.load_file(str(f)) and p.editor.toPlainText() == "cam 0 0 0"
    assert ctl.recent("flythrough") == [str(f)] and not p.load_file(str(tmp_path / "missing.txt"))
    assert ("bind", "toggle_flythrough") in ctl.log


def test_stats_page_scroll_and_selected_participant_detail():
    from PyQt6.QtCore import Qt
    _app()
    ctl = MockController()
    p = StatsPage(ctl, {}, refresh_ms=10_000)
    assert p.scroll.verticalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAsNeeded
    assert p.scroll.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    ro = {"allies": [{"side": "ally", "name": "Me", "hp": 5, "max_hp": 10, "cards": ["Fire Cat", "Imp"], "cards_kind": "hand", "local": True},
                     {"side": "ally", "name": "Friend", "hp": 5, "max_hp": 10, "cards_kind": "history", "history": []}],
          "enemies": [{"side": "enemy", "name": "Boss", "hp": 9, "max_hp": 9, "cards_kind": "history", "history": ["Meteor"]}]}
    p.duel_circle.set_ally_count(2); p.duel_circle.set_enemy_count(1)
    p._on_roster(ro)
    txt = lambda: " | ".join(lb.text() for lb in p.detail.findChildren(__import__("PyQt6.QtWidgets", fromlist=["QLabel"]).QLabel))
    assert "Me" in txt() and "(2)" in txt() and "Fire Cat" in txt()             # default selection: ally slot 1 = local hand
    p._on_roster_click("allies", 1)
    assert p.duel_circle.selected_caster() == 2 and "Friend" in txt() and "server" in txt()
    p._on_roster_click("enemies", 0)
    assert p.duel_circle.selected_target() == 1 and "Boss" in txt() and "Meteor" in txt()
    p._swap()                                                                    # same participant stays selected
    assert "Boss" in txt()
