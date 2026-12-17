from pathlib import Path

from src import paths
from src.paths import GamePathResolver, validate_game_path, GAME_EXE


def make_install(root: Path) -> Path:
    (root / "Bin").mkdir(parents=True)
    (root / "Bin" / GAME_EXE).write_bytes(b"MZ")
    (root / "Data" / "GameData").mkdir(parents=True)
    return root


def none():
    return []


def test_validate_requires_exe_and_gamedata(tmp_path):
    good = make_install(tmp_path / "ok")
    assert validate_game_path(good) == (True, "ok")
    no_data = tmp_path / "nodata"
    (no_data / "Bin").mkdir(parents=True)
    (no_data / "Bin" / GAME_EXE).write_bytes(b"")
    ok, why = validate_game_path(no_data)
    assert not ok and "GameData" in why
    assert not validate_game_path(tmp_path / "missing")[0]
    assert not validate_game_path(None)[0]


def test_process_strategy_wins_over_saved(tmp_path):
    running = make_install(tmp_path / "Wizard101(IT)")
    saved = make_install(tmp_path / "old")
    r = GamePathResolver(process_exes=lambda: [running / "Bin" / GAME_EXE], registry=none, standard=none, shortcuts=none)
    st = r.resolve(str(saved))
    assert st.valid and st.source == "process" and st.path == running


def test_saved_then_registry_then_standard_then_shortcut(tmp_path):
    a, b, c, d = (make_install(tmp_path / n) for n in "abcd")
    r = GamePathResolver(process_exes=none, registry=lambda: [b], standard=lambda: [c], shortcuts=lambda: [d])
    assert r.resolve(str(a)).source == "saved"
    assert r.resolve(None).source == "registry"
    assert GamePathResolver(process_exes=none, registry=none, standard=lambda: [c], shortcuts=lambda: [d]).resolve(None).source == "standard"
    assert GamePathResolver(process_exes=none, registry=none, standard=none, shortcuts=lambda: [d]).resolve(None).source == "shortcut"


def test_invalid_saved_path_falls_through_and_none_reports_reason(tmp_path):
    bad = tmp_path / "bad"
    bad.mkdir()
    r = GamePathResolver(process_exes=none, registry=none, standard=none, shortcuts=none)
    st = r.resolve(str(bad))
    assert not st.valid and st.path is None and "NOT FOUND" in st.detail and "saved" in st.detail


def test_broken_strategy_does_not_break_others(tmp_path):
    good = make_install(tmp_path / "g")

    def boom():
        raise OSError("registry exploded")
    st = GamePathResolver(process_exes=boom, registry=boom, standard=lambda: [good], shortcuts=none).resolve(None)
    assert st.valid and st.source == "standard"


def test_localized_install_dir_is_found_by_standard_glob(tmp_path, monkeypatch):
    base = tmp_path / "ProgramData" / "KingsIsle Entertainment"
    make_install(base / "Wizard101(IT)")
    monkeypatch.setenv("ProgramData", str(tmp_path / "ProgramData"))
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path / "none86"))
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "none"))
    st = GamePathResolver(process_exes=none, registry=none, shortcuts=none).resolve(None)
    assert st.valid and st.path.name == "Wizard101(IT)"
