import json

from src.settings_manager import SettingsManager


def test_save_is_atomic_and_keeps_backup(tmp_path):
    p = tmp_path / "settings.json"
    s = SettingsManager(str(p))
    s.set_setting("speed_multiplier", 3.0)
    s.set_setting("speed_multiplier", 4.0)
    assert json.loads(p.read_text())["settings"]["speed_multiplier"] == 4.0
    assert json.loads(p.with_name("settings.json.bak").read_text())["settings"]["speed_multiplier"] == 3.0
    assert not list(tmp_path.glob("*.tmp")), "temp files must not be left behind"


def test_recovers_from_corrupt_file_using_backup(tmp_path):
    p = tmp_path / "settings.json"
    s = SettingsManager(str(p))
    s.set_setting("speed_multiplier", 2.5)
    s.set_setting("use_potions", False)  # .bak now holds the 2.5 version
    p.write_text("{ not json", encoding="utf-8")
    s2 = SettingsManager(str(p))
    assert s2.recovered_from == "backup"
    assert s2.get_setting("speed_multiplier") == 2.5
    assert json.loads(p.read_text())  # main file rewritten as valid JSON
    assert p.with_name("settings.json.corrupt").exists()


def test_recovers_to_defaults_when_everything_is_corrupt(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text("\x00\x00garbage", encoding="utf-8")
    p.with_name("settings.json.bak").write_text("[1,2,3]", encoding="utf-8")  # valid JSON, wrong shape
    s = SettingsManager(str(p))
    assert s.recovered_from == "defaults"
    assert s.get_setting("speed_multiplier") == 5.0
    assert s.get_hotkeys()


def test_failed_write_leaves_previous_file_intact(tmp_path, monkeypatch):
    import src.settings_manager as sm
    p = tmp_path / "settings.json"
    s = SettingsManager(str(p))
    s.set_setting("speed_multiplier", 7.0)
    monkeypatch.setattr(sm.os, "replace", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    try:
        s.set_setting("speed_multiplier", 9.0)
    except OSError:
        pass
    monkeypatch.undo()
    assert json.loads(p.read_text())["settings"]["speed_multiplier"] == 7.0
    assert not list(tmp_path.glob("*.tmp"))


def test_default_theme_is_erebus_palette():
    from src.settings_manager import DEFAULT_THEME
    assert DEFAULT_THEME["bg_color"] == "#0D0F12" and DEFAULT_THEME["button_color"] == "#4DA3D9"
