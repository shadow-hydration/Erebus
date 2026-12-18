"""Last five Cherax pages (Bot, Combat, Dev Utils, Console, Settings) + controller updater flow + release script."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import hashlib

from PyQt6.QtWidgets import QApplication, QCheckBox

from src import updater
from src.ui import theme
from src.ui.controller import Controller, MockController
from src.ui.pages.bot import BotPage
from src.ui.pages.combat import CombatPage
from src.ui.pages.console import ConsolePage, parse_line
from src.ui.pages.dev_utils import DevUtilsPage
from src.ui.pages.settings import SettingsPage
from src.ui.sidebar import NAV_GROUPS
from src.ui.window import MainWindow
from src.version import APP_VERSION

_KEEP = []


def _app():
    app = QApplication.instance() or QApplication([])
    _KEEP[:] = [app]
    app.setStyleSheet(theme.build_qss())
    return app


def test_all_sidebar_pages_are_native_in_pilot_window():
    _app()
    w = MainWindow(MockController())
    keys = [k for _, items in NAV_GROUPS for k, _l, _i in items]
    assert len(keys) == 17                                   # + Radar (v1.1.0), + Deck (v1.1.2), + Quests (v1.2.1)
    from src.ui.pages.base import PlaceholderPage
    assert not any(isinstance(p, PlaceholderPage) for p in w._pages.values())
    assert [type(w._pages[k]) for k in ("devutils", "bot", "combat", "console", "settings")] == [
        DevUtilsPage, BotPage, CombatPage, ConsolePage, SettingsPage]
    assert APP_VERSION in w.titlebar.text.text()


def test_bot_page_tags_exports_toggle_and_publish():
    _app()
    ctl = MockController(); tags = {}
    p = BotPage(ctl, tags)
    assert tags["bot_creator"] is p.editor
    p.editor.setPlainText("sleep 1")
    p.toggle_btn.click()
    assert ("execute_bot", "sleep 1") in ctl.log
    p.exports()["set_running"](True)
    assert p.running and p.toggle_btn.text() == "kill bot"
    p.toggle_btn.click(); assert ctl.log[-1] == ("stop",)
    p.exports()["set_running"](False); assert not p.running
    p.search_btn.click(); assert ("search_bots",) in ctl.log
    p.publish_btn.click(); assert ("publish_bot", "sleep 1") in ctl.log
    p.editor.setPlainText("  "); n = len(ctl.log); p.publish_btn.click(); assert len(ctl.log) == n
    ids = [e[1] for e in ctl.log if e[0] == "bind"]
    assert "toggle_bot" in ids and "recent imports" in ids


def test_bot_page_import_export_roundtrip(tmp_path):
    _app()
    ctl = MockController(); p = BotPage(ctl, {})
    p.editor.setPlainText("hello")
    f = tmp_path / "b.txt"
    assert p.save_file(str(f)) and p.load_file(str(f)) and p.editor.toPlainText() == "hello"
    assert ctl.recent("bot") == [str(f)] and not p.load_file(str(tmp_path / "missing.txt"))


def test_combat_page_apply_playstyles():
    _app()
    ctl = MockController(); tags = {}
    p = CombatPage(ctl, tags)
    assert tags["combat_config"] is p.editor
    p.editor.setPlainText("cfg"); p.apply_btn.click()
    assert ("set_playstyles", "cfg") in ctl.log


def test_dev_utils_tags_actions_and_mass_state():
    _app()
    ctl = MockController(); tags = {}
    p = DevUtilsPage(ctl, tags)
    for t in ("XInput", "YInput", "ZInput", "YawInput", "EntityTPInput", "EntityTPGIDInput", "ZoneInput",
              "WorldInput", "scale", "PetWorldInput"):
        assert t in tags
    p.inputs["XInput"].setText("1"); p.inputs["YInput"].setText("2"); p.inputs["ZInput"].setText("3")
    p.tp_btn.click()
    assert ("custom_tp", {"x": "1", "y": "2", "z": "3", "yaw": "", "entity": "", "gid": ""}) in ctl.log
    p.inputs["ZoneInput"].setText("Ravenwood"); p.zone_btn.click(); p.mass_zone()
    assert ("zone", False, "Ravenwood") in ctl.log and ("zone", True, "Ravenwood") in ctl.log
    p.inputs["WorldInput"].setCurrentText("Krokotopia"); p.world_btn.click()
    assert ("world", False, "Krokotopia") in ctl.log
    p.bazaar_btn.click(); p.potions_btn.click(); assert ("bazaar", False) in ctl.log and ("potions", False) in ctl.log
    p.inputs["scale"].setText("2"); p.scale_btn.click(); assert ("scale", "2") in ctl.log
    p.pet_combo.setCurrentText("Mooshu"); assert ("pet_world", "Mooshu") in ctl.log
    assert not any(b.isEnabled() for b in p.mass_buttons)
    p.exports()["update_mass_state"](2); assert all(b.isEnabled() for b in p.mass_buttons)
    p.diag_btn.click()
    ids = {e[1] for e in ctl.log if e[0] == "bind"}
    assert {"custom tp", "go to zone", "go to world", "go to bazaar", "refill potions", "set scale"} <= ids
    from PyQt6.QtWidgets import QLabel
    p.add_re_tool("Probe", QLabel("x")); assert p.re_empty.isHidden()


def test_console_levels_search_autoscroll_clear_and_copy_without_clients():
    _app()
    ctl = MockController(); tags = {}
    p = ConsolePage(ctl, tags)
    assert tags["-CONSOLE-"] is p.view
    for lvl, msg in (("DEBUG", "dbg line"), ("INFO", "info line"), ("WARNING", "warn line"), ("ERROR", "err line")):
        p.sink.write(f"2026-01-01 00:00:00.000 | {lvl: <8} | mod:fn:1 - {msg}\n")
    assert len(p.buffer) == 4 and "err line" in p.view.toPlainText() and p.count.text().startswith("4 / 4")
    p.level_btns["DEBUG"].setChecked(False)
    assert "dbg line" not in p.view.toPlainText() and "info line" in p.view.toPlainText()
    p.search.setText("warn")
    assert p.view.toPlainText().strip().endswith("warn line") and "info line" not in p.view.toPlainText()
    p.search.setText(""); p.level_btns["DEBUG"].setChecked(True)
    assert p.autoscroll.isChecked()
    p.sink.copy()                                                     # legacy CopyConsole path, 0 clients hooked
    text = [e for e in ctl.log if e[0] == "copy_text"][-1][1]
    assert text.startswith("```\n") and text.endswith("```") and "dbg line" in text   # whole buffer, ignores filters
    p.copy_btn.click(); assert sum(1 for e in ctl.log if e[0] == "copy_text") == 2
    p.toggle_expanded(); assert "mod:fn:1" in p.view.toPlainText()
    p.sink.toggle_show_expanded_logs(); assert not p.expanded
    p.clear_btn.click(); assert len(p.buffer) == 0 and p.view.toPlainText() == ""
    assert parse_line("x | SUCCESS  | m:f:2 - ok")[2] == "INFO" and parse_line("\x1b[31mplain\x1b[0m")[0] == "plain"
    ids = [e[1] for e in ctl.log if e[0] == "bind"]
    assert "copy logs" in ids


def test_console_sink_is_thread_safe():
    _app()
    import threading
    p = ConsolePage(MockController())
    t = threading.Thread(target=lambda: p.sink.write("a | INFO | m:f:1 - from thread\n")); t.start(); t.join()
    QApplication.processEvents()
    assert len(p.buffer) == 1


def test_settings_page_load_save_and_restart_note():
    _app()
    ctl = MockController(); p = SettingsPage(ctl)
    assert "speed_multiplier" not in p.w and p.w["use_potions"].isChecked()
    p.w["use_potions"].setChecked(False); p.w["client_to_follow"].setCurrentText("p2")
    changed = p.save()
    assert changed == {"use_potions": False, "client_to_follow": "p2"}
    assert ("apply_settings", changed) in ctl.log and p.restart_note.isHidden()
    p.w["overlay_mode"].setChecked(False); p.w["font_size"].setValue(12)
    p.save(); assert not p.restart_note.isHidden()
    ctl._s["overlay_mode"] = False
    assert p.save() == {}                                              # nothing new to apply
    assert f"v{APP_VERSION}" in p.version_lbl.text() and isinstance(p.w["update_check_on_start"], QCheckBox)


def test_settings_updater_card_token_repo_and_check():
    _app()
    ctl = MockController(); p = SettingsPage(ctl)
    assert p.token_edit.echoMode().name == "Password"
    p.token_edit.setText("ghp_x"); p.token_save_btn.click()
    assert ("save_token", True) in ctl.log and p.token_edit.text() == "" and "saved" in p.token_state.text()
    p.token_clear_btn.click(); assert ("clear_token",) in ctl.log and "No token" in p.token_state.text()
    p.repo_edit.setText("me/other"); p.check_btn.click()
    assert ("apply_settings", {"update_repo": "me/other"}) in ctl.log and ("check_updates", True) in ctl.log
    assert not p.check_btn.isEnabled()
    class Rel: version = "9.9.9"
    ctl.update_checked.emit(Rel(), "", True)
    assert p.check_btn.isEnabled() and "9.9.9" in p.update_status.text() and not p.open_btn.isHidden()
    ctl.update_checked.emit(None, "boom", True); assert "boom" in p.update_status.text()
    ctl.update_checked.emit(None, "", True); assert "up to date" in p.update_status.text()


def test_sidebar_badge_follows_update_checked():
    _app()
    ctl = MockController(); w = MainWindow(ctl)
    assert w.sidebar.update_btn.isHidden()
    class Rel: version = "1.2.0"
    ctl.update_checked.emit(Rel(), "", False)
    assert not w.sidebar.update_btn.isHidden() and w.sidebar.update_btn.text() == "Update v1.2.0 available"
    ctl.update_checked.emit(None, "", False); assert w.sidebar.update_btn.isHidden()


# ---------------------------------------------------------------- controller update flow (no network)
class _Rel:
    version, tag = "1.2.0", "v1.2.0"


def test_controller_check_emits_release_or_error(monkeypatch):
    ctl = Controller(); got = []
    ctl.update_checked.connect(lambda r, e, m: got.append((r, e, m)))
    monkeypatch.setattr(updater, "load_token", lambda *a, **k: "T")
    seen = {}
    def fake_check(repo, token, current):
        seen.update(repo=repo, token=token, current=current); return _Rel()
    monkeypatch.setattr(updater, "check_for_update", fake_check)
    ctl._do_check(True)
    assert got[-1][0].version == "1.2.0" and got[-1][2] is True and ctl.available_update() is not None
    assert seen == {"repo": updater.DEFAULT_REPO, "token": "T", "current": APP_VERSION}
    def boom(*a, **k): raise updater.UpdateError("offline")
    monkeypatch.setattr(updater, "check_for_update", boom)
    ctl._do_check(False); assert got[-1][:2] == (None, "offline")


def test_controller_download_install_not_frozen_and_frozen(monkeypatch, tmp_path):
    ctl = Controller(); ctl._update = _Rel(); out = []
    ctl.update_staged.connect(lambda p, e: out.append((p, e)))
    ctl.update_status.connect(lambda s: out.append(s))
    closed = []; ctl.close_requested.connect(lambda: closed.append(1))
    monkeypatch.setattr(updater, "load_token", lambda *a, **k: "")
    monkeypatch.setattr(updater, "stage_update", lambda rel, tok, progress=None: tmp_path / "payload")
    ctl._do_download(); assert out[-1] == (str(tmp_path / "payload"), "")
    monkeypatch.setattr(updater, "is_frozen", lambda: False)
    assert ctl.install_update() is False and not closed and "only active in the .exe" in out[-1]
    monkeypatch.setattr(updater, "is_frozen", lambda: True)
    launched = {}
    monkeypatch.setattr(updater, "launch_apply", lambda staging, payload_dir=None, **k: launched.update(s=staging, p=payload_dir))
    assert ctl.install_update() is True and closed == [1] and launched["p"] == tmp_path / "payload"
    def bad(*a, **k): raise updater.UpdateError("SHA-256 mismatch")
    monkeypatch.setattr(updater, "stage_update", bad)
    ctl._do_download(); assert out[-1] == ("", "SHA-256 mismatch")


def test_update_dialog_flow(monkeypatch):
    _app()
    from src.ui.update_dialog import UpdateDialog
    ctl = MockController()
    rel = updater.parse_release({"tag_name": "v1.2.0", "body": "- fix things", "assets": []})
    d = UpdateDialog(ctl, rel)
    assert "fix things" in d.notes.toPlainText() and "1.2.0" in d.windowTitle()
    monkeypatch.setattr(updater, "is_frozen", lambda: False)
    d.go_btn.click(); assert ".exe" in d.status.text() and d.go_btn.isEnabled()
    monkeypatch.setattr(updater, "is_frozen", lambda: True)
    started = []; ctl.download_update = lambda: started.append(1)
    d.go_btn.click(); assert started and not d.go_btn.isEnabled() and not d.progress.isHidden()
    ctl.update_progress.emit(50, 200); assert d.progress.value() == 25
    ctl.update_staged.emit("", "SHA-256 mismatch"); assert "SHA-256" in d.status.text() and d.go_btn.isEnabled()


def test_version_is_single_source():
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    assert re.search(rf'APP_VERSION\s*=\s*"{re.escape(APP_VERSION)}"', (root / "src" / "version.py").read_text())
    assert "APP_VERSION" in (root / "erebus.py").read_text(encoding="utf-8")
    assert f'version = "{APP_VERSION}"' in (root / "pyproject.toml").read_text(encoding="utf-8")


# ---------------------------------------------------------------- release script
def test_release_zip_sha_and_gh_command(tmp_path):
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("release", Path(__file__).resolve().parents[1] / "scripts" / "release.py")
    rel = importlib.util.module_from_spec(spec); spec.loader.exec_module(rel)
    app = tmp_path / "app"; (app / "_internal").mkdir(parents=True)
    (app / "erebus.exe").write_bytes(b"MZ"); (app / "_internal" / "x.dll").write_bytes(b"d")
    z = rel.make_zip(app, tmp_path / "erebus-v1.2.0.zip")
    sha = rel.write_sha256(z)
    import zipfile
    assert sorted(zipfile.ZipFile(z).namelist()) == ["_internal/x.dll", "erebus.exe"]
    digest = hashlib.sha256(z.read_bytes()).hexdigest()
    assert sha.read_text() == f"{digest} *{z.name}\n" and updater.parse_sha_file(sha.read_text(), z.name) == digest
    updater.verify_zip(z, digest)                                                  # what the updater will do
    cmd = rel.gh_command("1.2.0", z, sha, "o/r")
    assert cmd[:4] == ["gh", "release", "create", "v1.2.0"] and "--generate-notes" in cmd and cmd[-2:] == ["--repo", "o/r"]
    assert "--title" in cmd and "erebus v1.2.0" in cmd and "--prerelease" not in cmd
    assert "--prerelease" in rel.gh_command("1.2.0-rc.1", z, sha)


def test_hotkey_action_ids_match_legacy_slugs_with_real_registry():
    """Native pages bind through the real ActionRegistry: ids must be the legacy ones (slug of the button label)."""
    import queue
    import re
    from src.gui.actions import ActionRegistry
    from src.lang import load_lang
    from src.ui.controller import QueueController
    from src.ui.pages.flythrough import FlythroughPage
    _app()
    tl = load_lang("en")
    reg = ActionRegistry(None, tl, queue.Queue(), "", "", lambda *a: None)
    ctl = QueueController(queue.Queue(), None, reg, tl)
    FlythroughPage(ctl, {}); BotPage(ctl, {}); CombatPage(ctl, {}); DevUtilsPage(ctl, {}); ConsolePage(ctl, {})
    slug = lambda t: re.sub(r"[^a-z0-9]+", "_", t.lower()).strip("_")
    want = {"toggle_flythrough", "toggle_bot", slug(tl("search_bots")),
            slug(tl("import_bot")), slug(tl("export_bot")), slug(tl("publish_bot")), slug(tl("import_playstyle")),
            slug(tl("export_playstyle")), slug(tl("set_playstyles")), slug(tl("custom_tp")), slug(tl("go_to_zone")),
            slug(tl("go_to_world")), slug(tl("go_to_bazaar")), slug(tl("refill_potions")), slug(tl("set_scale")),
            slug(tl("mass_go_to_zone")), slug(tl("mass_go_to_world")), slug(tl("mass_go_to_bazaar")),
            slug(tl("mass_refill_potions")), slug(tl("copy_logs"))}
    assert want <= set(reg.meta), want - set(reg.meta)
    r = slug(tl("recent_imports"))
    assert {r, f"{r}_1", f"{r}_2"} <= set(reg.meta)          # flythrough, bot, combat in legacy creation order
    assert reg.callbacks["toggle_bot"].__self__.__class__ is BotPage
