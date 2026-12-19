"""v1.3.0: Fast Launcher, Italian translation .wad manager, Documents\\Script, bot fixes (`loop`, mass clickwindow logs,
no TP spam, `mass waitfor` closures). Temporary folders and fake clients only: the real game, the real Documents folder
and real processes are never touched. Fictional names."""
from __future__ import annotations

import asyncio
import json
import os
import types
from pathlib import Path

import pytest

from src import app_dirs, fast_launch as FL, script_dirs as SD, wad_manager as WM
from src.bot_runner import BotRunner, BotState, compile_legacy, detect_mode, LegacySyntaxError
from src.erebus_core import XYZ
from src.script_scanner import classify_text, KIND_BOT, KIND_LEGACY

from tests.test_mass_clickwindow_tp_guard import Win, mk, DOWN   # noqa: F401  (fake clients + fixture)

ROOT = Path(__file__).resolve().parents[1]
run = asyncio.run


# ====================================================================== Fast Launcher
def _game(tmp_path: Path, patcher: bool = True) -> Path:
    root = tmp_path / "Wizard101(IT)"
    (root / "Bin").mkdir(parents=True)
    (root / "Bin" / "WizardGraphicalClient.exe").write_bytes(b"MZ")
    (root / "Data" / "GameData").mkdir(parents=True)
    if patcher:
        (root / "Wizard101.exe").write_bytes(b"MZ")
    return root


class Popen:
    def __init__(self, exc=None):
        self.calls, self.exc = [], exc

    def __call__(self, cmd, **kw):
        if self.exc:
            raise self.exc
        self.calls.append((cmd, kw))
        return types.SimpleNamespace(pid=4242)


def test_default_args_are_the_italian_server():
    assert FL.DEFAULT_ARGS == "-L login-it.eu.wizard101.com 12000 -A it"
    assert FL.split_args(None) == ["-L", "login-it.eu.wizard101.com", "12000", "-A", "it"]
    assert FL.split_args("   ") == FL.split_args(None)


def test_fast_launch_default_command(tmp_path):
    root, p = _game(tmp_path), Popen()
    res = FL.fast_launch(game_root=root, args=None, popen=p)
    assert res.ok and res.code == FL.OK and res.pid == 4242
    cmd, kw = p.calls[0]
    assert cmd == [str(root / "Bin" / "WizardGraphicalClient.exe"), "-L", "login-it.eu.wizard101.com", "12000", "-A", "it"]
    assert kw["cwd"] == str(root / "Bin")


def test_fast_launch_custom_args_and_quoted_paths(tmp_path):
    root, p = _game(tmp_path), Popen()
    res = FL.fast_launch(game_root=root, args='-L login.us.wizard101.com 12000 -X "C:\\Some Dir\\x"', popen=p)
    assert res.ok and p.calls[0][0][1:] == ["-L", "login.us.wizard101.com", "12000", "-X", "C:\\Some Dir\\x"]


def test_fast_launch_manual_exe_wins_and_a_folder_is_accepted(tmp_path):
    root, other = _game(tmp_path), _game(tmp_path / "o")
    p = Popen()
    FL.fast_launch(manual_exe=str(other / "Bin" / "WizardGraphicalClient.exe"), game_root=root, popen=p)
    FL.fast_launch(manual_exe=str(other), game_root=None, popen=p)
    assert [c[0][0] for c in p.calls] == [str(other / "Bin" / "WizardGraphicalClient.exe")] * 2


def test_fast_launch_errors_are_clear(tmp_path):
    res = FL.fast_launch(game_root=None, popen=Popen())
    assert not res.ok and res.code == FL.NOT_FOUND and "game folder not detected" in res.message
    res = FL.fast_launch(manual_exe=str(tmp_path / "nope.exe"), popen=Popen())
    assert res.code == FL.NOT_FOUND and "nope.exe" in res.message
    root = _game(tmp_path)
    assert FL.fast_launch(game_root=root, args='-L "unbalanced', popen=Popen()).code == FL.BAD_ARGS
    res = FL.fast_launch(game_root=root, popen=Popen(PermissionError(13, "Access is denied")))
    assert res.code == FL.PERMISSION and "Access is denied" in res.message
    err = OSError(22, "elevation required"); err.winerror = 740
    assert FL.fast_launch(game_root=root, popen=Popen(err)).code == FL.PERMISSION
    assert FL.fast_launch(game_root=root, popen=Popen(FileNotFoundError(2, "x", "WizardGraphicalClient.exe"))).code == FL.NOT_FOUND


def test_normal_launch_uses_the_patcher(tmp_path):
    root, p = _game(tmp_path), Popen()
    res = FL.normal_launch(game_root=root, popen=p)
    assert res.ok and p.calls[0][0] == [str(root / "Wizard101.exe")] and p.calls[0][1]["cwd"] == str(root)
    p2 = Popen()                                    # root found from the manual client exe
    assert FL.normal_launch(manual_exe=str(root / "Bin" / "WizardGraphicalClient.exe"), popen=p2).ok
    assert FL.normal_launch(game_root=_game(tmp_path / "np", patcher=False), popen=Popen()).code == FL.NOT_FOUND


# ====================================================================== .wad translation
ORIG = b"KIWAD" + b"\x02" * 64 + b"original italian text"
TRAN = b"KIWAD" + b"\x02" * 64 + b"traduzione fino ad Ahmarra"


def _wad_setup(tmp_path, running=None, original: bool = True):
    root = _game(tmp_path)
    target = root / "Data" / "GameData" / WM.DEFAULT_TARGET
    if original:
        target.write_bytes(ORIG)
    src = tmp_path / "Traduzione_Ahmarra.wad"
    src.write_bytes(TRAN)
    live = running if running is not None else []
    m = WM.WadManager(root, tmp_path / "store", running=lambda: live)
    return m, target, src, live


def test_wad_import_validates_the_file(tmp_path):
    m, target, src, _ = _wad_setup(tmp_path)
    (tmp_path / "empty.wad").write_bytes(b"")
    (tmp_path / "junk.wad").write_bytes(b"PK\x03\x04 not a wad")
    for path, code in ((tmp_path / "missing.wad", "invalid_file"), (tmp_path / "empty.wad", "empty_file"),
                       (tmp_path / "junk.wad", "not_wad"), ("", "invalid_file")):
        with pytest.raises(WM.WadError) as ei:
            m.import_wad(path)
        assert ei.value.code == code
    st = m.import_wad(src)
    assert st.translation and st.translation_name == src.name and st.state == WM.ORIGINAL
    assert target.read_bytes() == ORIG                        # importing never touches the game


def test_wad_apply_backs_up_then_restore_returns_the_original(tmp_path):
    m, target, src, _ = _wad_setup(tmp_path)
    m.import_wad(src)
    st = m.apply()
    assert st.state == WM.TRANSLATION and st.backup and target.read_bytes() == TRAN
    assert m.backup_path.read_bytes() == ORIG
    st = m.apply()                                             # again: the backup stays the ORIGINAL
    assert m.backup_path.read_bytes() == ORIG
    st = m.restore()
    assert st.state == WM.ORIGINAL and target.read_bytes() == ORIG
    assert not list(target.parent.glob("*.erebus-tmp"))
    # a fresh manager (Erebus restarted) sees the same state
    m2 = WM.WadManager(m.game_root, m.store, running=lambda: [])
    assert m2.status().state == WM.ORIGINAL and m2.status().backup


def test_wad_blocked_while_the_game_runs(tmp_path):
    m, target, src, live = _wad_setup(tmp_path)
    m.import_wad(src)
    live.append("WizardGraphicalClient.exe")
    with pytest.raises(WM.WadError) as ei:
        m.apply()
    assert ei.value.code == "game_running" and "WizardGraphicalClient.exe" in str(ei.value)
    assert target.read_bytes() == ORIG and not m.backup_path.exists()
    live.clear(); m.apply()
    live.append("Wizard101.exe")                               # the patcher counts too
    with pytest.raises(WM.WadError) as ei:
        m.restore()
    assert ei.value.code == "game_running" and target.read_bytes() == TRAN


def test_wad_blocked_when_the_process_list_cannot_be_read(tmp_path):
    root = _game(tmp_path)
    (root / "Data" / "GameData" / WM.DEFAULT_TARGET).write_bytes(ORIG)
    src = tmp_path / "t.wad"; src.write_bytes(TRAN)

    def broken():
        raise OSError("process snapshot failed")
    m = WM.WadManager(root, tmp_path / "store", running=broken)
    m.import_wad(src)
    with pytest.raises(WM.WadError) as ei:
        m.apply()
    assert ei.value.code == "game_check_failed"
    assert (root / "Data" / "GameData" / WM.DEFAULT_TARGET).read_bytes() == ORIG


def test_wad_archive_that_did_not_exist_is_removed_on_restore(tmp_path):
    m, target, src, _ = _wad_setup(tmp_path, original=False)
    m.import_wad(src)
    assert m.status().state == WM.MISSING
    m.apply()
    assert target.read_bytes() == TRAN and m.absent_marker.exists()
    m.restore()
    assert not target.exists()


def test_wad_game_update_refreshes_the_backup(tmp_path):
    m, target, src, _ = _wad_setup(tmp_path)
    m.import_wad(src); m.apply()
    newer = b"KIWAD" + b"\x03" * 64 + b"patched by the game"
    target.write_bytes(newer)                                  # the patcher put a newer official file back
    assert m.status().state == WM.ORIGINAL
    m.apply()
    assert m.backup_path.read_bytes() == newer
    m.restore()
    assert target.read_bytes() == newer


def test_wad_restore_without_backup_and_apply_without_import(tmp_path):
    m, target, src, _ = _wad_setup(tmp_path)
    with pytest.raises(WM.WadError) as ei:
        m.apply()
    assert ei.value.code == "no_translation"
    with pytest.raises(WM.WadError) as ei:
        m.restore()
    assert ei.value.code == "no_backup"
    nogame = WM.WadManager(None, tmp_path / "s2", running=lambda: [])
    assert nogame.status().state == WM.NO_GAME
    with pytest.raises(WM.WadError) as ei:
        nogame.apply()
    assert ei.value.code == "no_game"


def test_wad_same_named_archive_is_the_target(tmp_path):
    m, target, src, _ = _wad_setup(tmp_path)
    other = target.parent / "Locale_it-Mob.wad"; other.write_bytes(ORIG)
    named = tmp_path / "Locale_it-Mob.wad"; named.write_bytes(TRAN)
    assert m.target_for("Locale_it-Mob.wad") == "Locale_it-Mob.wad" and m.target_for("x.wad") == WM.DEFAULT_TARGET
    m.import_wad(named); m.apply()
    assert other.read_bytes() == TRAN and target.read_bytes() == ORIG


def test_local_wad_folders(tmp_path):
    (tmp_path / "patches").mkdir(); (tmp_path / "translations").mkdir()
    (tmp_path / "patches" / "a.wad").write_bytes(TRAN)
    (tmp_path / "translations" / "empty.wad").write_bytes(b"")
    dirs = WM.local_wad_dirs(tmp_path)
    assert [p.name for p in WM.find_local_wads(dirs)] == ["a.wad"]


def test_running_game_processes_filter():
    from src.paths import running_game_processes
    assert running_game_processes({"explorer.exe", "wizardgraphicalclient.exe"}) == ["WizardGraphicalClient.exe"]
    assert running_game_processes({"WIZARD101.EXE"}) == ["Wizard101.exe"]
    assert running_game_processes(set()) == []


# ====================================================================== Documents\Script
def _lib(tmp_path: Path) -> Path:
    lib = tmp_path / "library"
    for sub, names in (("scripts", ("farm.txt", "quest.txt")), ("bot", ("tpl.txt",)), ("combat", ("c.txt",))):
        (lib / sub).mkdir(parents=True)
        for n in names:
            (lib / sub / n).write_text(f"###shadow_expertmode\nlog {n} v1\n", encoding="utf-8")
    return lib


def _prep(tmp_path, lib, old=None):
    return SD.prepare(tmp_path / "Documents" / "Script", library=lib, old_dir=old or tmp_path / "nobots",
                      state_file=tmp_path / "state.json")


def test_scripts_folder_created_and_seeded(tmp_path):
    lib = _lib(tmp_path)
    rep = _prep(tmp_path, lib)
    folder = tmp_path / "Documents" / "Script"
    assert rep.ok and rep.folder == folder and folder.is_dir()
    assert sorted(p.name for p in folder.iterdir()) == ["farm.txt", "quest.txt", "tpl.txt"]   # combat configs stay
    assert sorted(rep.seeded) == ["farm.txt", "quest.txt", "tpl.txt"]
    assert [p.name for p in SD.list_scripts(folder)] and len(SD.list_scripts(folder)) == 3


def test_seed_never_overwrites_user_changes(tmp_path):
    lib = _lib(tmp_path)
    _prep(tmp_path, lib)
    folder = tmp_path / "Documents" / "Script"
    (folder / "farm.txt").write_text("my own edit\n", encoding="utf-8")
    (folder / "quest.txt").unlink()                             # the user deleted it
    for n in ("farm.txt", "quest.txt", "tpl.txt"):              # Erebus update: new bundled versions
        sub = "bot" if n == "tpl.txt" else "scripts"
        (lib / sub / n).write_text(f"###shadow_expertmode\nlog {n} v2\n", encoding="utf-8")
    rep = _prep(tmp_path, lib)
    assert (folder / "farm.txt").read_text(encoding="utf-8") == "my own edit\n" and rep.kept == ["farm.txt"]
    assert not (folder / "quest.txt").exists()                  # not brought back
    assert "v2" in (folder / "tpl.txt").read_text(encoding="utf-8") and rep.updated == ["tpl.txt"]   # untouched: updated


def test_user_file_with_a_bundled_name_is_kept(tmp_path):
    lib = _lib(tmp_path)
    folder = tmp_path / "Documents" / "Script"; folder.mkdir(parents=True)
    (folder / "farm.txt").write_text("theirs\n", encoding="utf-8")
    rep = _prep(tmp_path, lib)
    assert (folder / "farm.txt").read_text(encoding="utf-8") == "theirs\n" and "farm.txt" in rep.kept


def test_old_bots_folder_is_copied_once_never_moved(tmp_path):
    lib = _lib(tmp_path)
    old = tmp_path / "appdata" / "bots"; old.mkdir(parents=True)
    (old / "mine.txt").write_text("log mine\n", encoding="utf-8")
    (old / "farm.txt").write_text("log old farm\n", encoding="utf-8")       # name clash, other content
    rep = _prep(tmp_path, lib, old)
    folder = tmp_path / "Documents" / "Script"
    assert (folder / "mine.txt").exists() and (folder / "farm (old).txt").read_text(encoding="utf-8") == "log old farm\n"
    assert (old / "mine.txt").exists() and (old / "farm.txt").exists()        # originals untouched
    assert sorted(rep.migrated) == ["farm (old).txt", "mine.txt"]
    (folder / "mine.txt").unlink()
    assert _prep(tmp_path, lib, old).migrated == [] and not (folder / "mine.txt").exists()   # once only


def test_prepare_never_raises(tmp_path):
    blocker = tmp_path / "file"; blocker.write_text("x")
    rep = SD.prepare(blocker / "Script", library=_lib(tmp_path), state_file=tmp_path / "s.json")
    assert not rep.ok and "cannot create" in rep.error


def test_scripts_dir_resolution(monkeypatch, tmp_path):
    monkeypatch.setenv("EREBUS_SCRIPTS_DIR", str(tmp_path / "X"))
    assert app_dirs.scripts_dir() == tmp_path / "X"
    monkeypatch.delenv("EREBUS_SCRIPTS_DIR")
    monkeypatch.setenv("EREBUS_HOME", str(tmp_path / "home"))
    assert app_dirs.scripts_dir() == tmp_path / "home" / "Script"           # tests / smoke never use real Documents
    monkeypatch.delenv("EREBUS_HOME")
    docs = app_dirs.documents_dir()
    assert app_dirs.scripts_dir() == docs / "Script" and docs.is_absolute()  # read-only API call, nothing created


def test_open_in_explorer_uses_the_opener(tmp_path):
    seen = []
    ok, err = SD.open_in_explorer(tmp_path / "Script", opener=seen.append)
    assert ok and not err and seen == [str(tmp_path / "Script")] and (tmp_path / "Script").is_dir()
    ok, err = SD.open_in_explorer(tmp_path / "S2", opener=lambda p: (_ for _ in ()).throw(OSError("denied")))
    assert not ok and "denied" in err


def test_scanner_lists_the_script_folder(tmp_path):
    from src.script_scanner import BotScriptScanner
    lib = _lib(tmp_path); _prep(tmp_path, lib)
    folder = tmp_path / "Documents" / "Script"
    s = BotScriptScanner(downloads=tmp_path / "dl", library=folder)
    assert {i.name for i in s.scan()} == {"farm.txt", "quest.txt", "tpl.txt"}
    (folder / "new.txt").write_text("###shadow_expertmode\nsleep 1\n", encoding="utf-8")
    assert "new.txt" in {i.name for i in s.scan()}
    dest = s.import_to_library(tmp_path / "Documents" / "Script" / "new.txt")
    assert dest.parent == folder and dest.name == "new (1).txt"


# ====================================================================== `loop`
@pytest.fixture
def fake_vm(monkeypatch):
    from src.shadowlang import vm
    monkeypatch.setattr(vm, "upgrade_clients", lambda c: c)


def _runner(clients, events):
    return BotRunner(lambda: clients, lambda k, p: events.append((k, p)))


def _logs(events):
    return [str(p.get("msg", "")).strip() for k, p in events if k == "log"]


def _client():
    return types.SimpleNamespace(window_handle=1, title="Wizard-A")


async def _wait(cond, timeout=5.0):
    loop = asyncio.get_running_loop(); end = loop.time() + timeout
    while not cond():
        if loop.time() > end:
            raise AssertionError("timed out")
        await asyncio.sleep(0.02)


NO_MARKER_LOOP = "log start\nloop {\n  log tick\n  sleep 0.02\n}\n"


def test_loop_root_cause_runner_and_scanner_agree():
    # the tester's script: ShadowLang `loop {` without the marker line. Listed as ShadowLang, run as legacy before.
    assert classify_text(NO_MARKER_LOOP)[:2] == (KIND_BOT, True)
    assert detect_mode(NO_MARKER_LOOP)[0] == "shadowlang"
    assert detect_mode("loop 2\nlog x\nendloop\n")[0] == "legacy"
    assert classify_text("loop 2\nlog x\nendloop\n")[:2] == (KIND_LEGACY, True)
    for p in sorted((ROOT / "library").rglob("*.txt")):        # every bundled script: kind == engine that runs it
        text = p.read_text(encoding="utf-8")
        kind, valid = classify_text(text)[:2]
        if kind in (KIND_BOT, KIND_LEGACY):
            assert valid, p.name
            assert (kind == KIND_BOT) == (detect_mode(text)[0] == "shadowlang"), p.name


def test_no_marker_shadowlang_loop_runs_two_iterations_and_stops_clean(fake_vm):
    ev = []

    async def go():
        r = _runner([_client()], ev)
        assert await r.start(NO_MARKER_LOOP, "loop.txt")
        await _wait(lambda: _logs(ev).count("tick") >= 2)
        assert r.status.state == BotState.RUNNING and r.status.error is None
        await r.stop()
        assert not r.active and r.status.state == BotState.STOPPED and r._vm is None
        n = _logs(ev).count("tick")
        await asyncio.sleep(0.1)
        assert _logs(ev).count("tick") == n                      # nothing runs after Stop
        assert asyncio.all_tasks() == {asyncio.current_task()}, "no zombie tasks"
    run(go())
    assert not any("IndexError" in m for m in _logs(ev))


@pytest.mark.parametrize("text", [
    "###shadow_expertmode\nLOOP {\n  log tick\n  sleep 0.01\n}\n",         # upper case
    "###shadow_expertmode\nloop\n{\n  log tick\n  sleep 0.01\n}\n",        # brace on the next line
])
def test_shadowlang_loop_spellings(fake_vm, text):
    ev = []

    async def go():
        r = _runner([_client()], ev)
        assert await r.start(text, "l.txt")
        await _wait(lambda: _logs(ev).count("tick") >= 2)
        await r.stop()
    run(go())


def test_shadowlang_loop_n_is_times_n(fake_vm):
    ev = []

    async def go():
        r = _runner([_client()], ev)
        assert await r.start("###shadow_expertmode\nloop 2 {\n  log tick\n}\nlog done\n", "l2.txt")
        await _wait(lambda: not r.active)
        assert r.status.state == BotState.STOPPED
    run(go())
    assert _logs(ev).count("tick") == 2 and "done" in _logs(ev)


def test_legacy_loop_n_endloop_runs_exactly_n(mk):
    ev = []

    async def go():
        r = _runner([mk()], ev)
        assert await r.start("log begin\nloop 2\n  log tick\nendloop\nlog done\n", "legacy.txt")
        await _wait(lambda: not r.active)
        assert r.status.state == BotState.STOPPED and r.status.error is None
    run(go())
    logs = _logs(ev)
    assert logs.count("tick") == 2 and logs.index("done") > logs.index("begin")


def test_legacy_endless_loop_stop_and_break(mk):
    ev = []

    async def go():
        r = _runner([mk()], ev)
        assert await r.start("Loop:\n  log tick\n  sleep 0.01\nEndLoop\n", "endless.txt")
        await _wait(lambda: _logs(ev).count("tick") >= 2)
        await r.stop()
        assert r.status.state == BotState.STOPPED and not r.active
        assert asyncio.all_tasks() == {asyncio.current_task()}
        ev.clear()
        assert await r.start("loop\n  log once\n  break\nendloop\nlog after\n", "brk.txt")
        await _wait(lambda: not r.active)
    run(go())
    assert _logs(ev).count("once") == 1 and "after" in _logs(ev)


def test_legacy_loop_syntax_errors_are_reported_before_running():
    with pytest.raises(LegacySyntaxError) as ei:
        compile_legacy(["log a", "endloop"])
    assert ei.value.line == 2
    with pytest.raises(LegacySyntaxError):
        compile_legacy(["break"])
    ops = compile_legacy(["loop", "log a"])                     # unclosed loop: repeats to the end of the file
    assert [o.kind for o in ops] == ["loop", "cmd", "endloop"] and ops[0].jump == 3
    kind, valid, err, line = classify_text("loop 3\nlog a\nendloop\nendloop\n")
    assert kind == KIND_LEGACY and not valid and line == 4


def test_instant_loops_are_paced_no_spin_no_spam(fake_vm, mk):
    ev = []

    async def go():
        for text in ("###shadow_expertmode\nloop {\n  log spin\n}\n", "loop\nlog spin\nendloop\n"):
            r = _runner([mk()], ev)
            assert await r.start(text, "spin.txt")
            await asyncio.sleep(0.3)
            await r.stop()
    run(go())
    assert 2 <= _logs(ev).count("spin") <= 40          # ~0.3 s at >= 20 ms (shadowlang) / 50 ms (legacy) per iteration


def test_legacy_kill_line_stops_cleanly(mk):
    ev = []

    async def go():
        r = _runner([mk()], ev)
        assert await r.start("log a\nkill\nlog never\n", "k.txt")
        await _wait(lambda: not r.active)
        assert r.status.state == BotState.STOPPED
    run(go())
    assert "never" not in _logs(ev) and any("killed by script" in m for m in _logs(ev))


def test_legacy_unknown_client_is_a_readable_error(mk):
    from src.command_parser import parse_command
    with pytest.raises(ValueError) as ei:
        run(parse_command([mk()], "p7 sendkey W 0.1"))
    assert "unknown command or client 'p7'" in str(ei.value)


# ====================================================================== mass clickwindow through the bot runner
def test_bot_mass_clickwindow_one_client_has_the_window_the_other_not(mk, fake_vm):
    for script in ("mass clickwindow ['WorldView', 'btnOk']\nlog after\n",
                   "###shadow_expertmode\nmass clickwindow ['WorldView', 'btnOk']\nlog after\n"):
        a, b = mk(button=Win("btnOk")), mk()
        ev = []

        async def go():
            r = _runner([a, b], ev)
            assert await r.start(script, "click.txt")
            await _wait(lambda: not r.active)
            assert r.status.state == BotState.STOPPED, r.status.error      # one missing window never stops the bot
        run(go())
        logs = "\n".join(_logs(ev))
        assert a.mouse_handler.sent.count(DOWN) == 1 and b.mouse_handler.sent.count(DOWN) == 0
        assert f"{a.title}: clicked WorldView/btnOk" in logs                 # per-client lines reach the Scripts console
        assert f"{b.title}: window not found WorldView/btnOk" in logs
        assert "after" in logs
        if not script.startswith("###"):
            assert "clicked on 1/2 client(s)" in logs                         # legacy summary line


# ====================================================================== teleports: no spam
def test_friend_tp_without_contact_in_a_loop_stops_once_no_spam(mk, monkeypatch):
    from src import tp_guard as TG
    from src import utils as U
    calls = []

    async def no_friends(client, **kw):
        calls.append(client.title)
        raise ValueError("No friends online")
    monkeypatch.setattr(U, "teleport_to_friend_from_list", no_friends)
    monkeypatch.setattr(TG, "GUARD", TG.FriendTpGuard(sleep=lambda s: asyncio.sleep(0)))
    a, b = mk(), mk()
    ev = []

    async def go():
        r = _runner([a, b], ev)
        assert await r.start("loop\nmass friendtp Fictional Friend\nendloop\n", "ftp.txt")
        await _wait(lambda: not r.active)
        assert r.status.state == BotState.ERROR and "TeleportFailed" in r.status.error
        assert "No friends online" in r.status.error
    run(go())
    assert sorted(calls) == sorted([a.title, b.title])          # one try per client: final error, not retried
    # the same target again right away: cooldown, no click at all
    with pytest.raises(TG.TeleportFailed) as ei:
        run(TG.friend_teleport(a, name="Fictional Friend"))
    assert "skipped" in str(ei.value) and len(calls) == 2


def test_quest_tp_without_target_in_a_loop_teleports_nobody(mk):
    ev = []
    cs = [mk(), mk()]
    for c in cs:
        c.quest_xyz = XYZ(0.0, 0.0, 0.0)

    async def go():
        r = _runner(cs, ev)
        assert await r.start("loop 3\nmass tp quest\nendloop\nlog done\n", "qtp.txt")
        await _wait(lambda: not r.active)
        assert r.status.state == BotState.STOPPED
    run(go())
    skipped = [m for m in _logs(ev) if "teleport skipped" in m]
    assert all(not c.teleports for c in cs) and len(skipped) == 3 and "done" in _logs(ev)


@pytest.mark.parametrize("line", ["mass tp XYZ(nan, 1, 1)", "mass tp XYZ(0, 0, 0)"])
def test_invalid_xyz_is_never_written(mk, line):
    from src.command_parser import parse_command
    from src.erebus_core import Orient
    cs = [mk(), mk()]
    for c in cs:
        async def pos(): return XYZ(10.0, 20.0, 30.0)
        async def ori(): return Orient(0.0, 0.0, 0.0)
        c.body = types.SimpleNamespace(position=pos, orientation=ori)
    run(parse_command(cs, line))
    assert all(not c.teleports for c in cs)


# ====================================================================== VM fixes
def test_mass_waitfor_checks_every_client(monkeypatch, fake_vm):
    from src.bot_runner import compile_script
    from src.shadowlang import vm as V
    seen = []

    async def in_battle(self):
        seen.append(self.title)
        return True
    monkeypatch.setattr(V.Client, "in_battle", in_battle)
    cs = [types.SimpleNamespace(title="Wizard-A", window_handle=1), types.SimpleNamespace(title="Wizard-B", window_handle=2)]
    v = V.VM(cs)
    v.program = compile_script("###shadow_expertmode\nmass waitforbattle\n")
    v.running = True

    async def go():
        for _ in range(20):
            if not v.running:
                break
            await v.step()
    run(go())
    assert sorted(set(seen)) == ["Wizard-A", "Wizard-B"]          # before: only the last client, twice


def test_vm_reset_and_stop_leave_no_tasks(fake_vm):
    from src.shadowlang import vm as V
    v = V.VM([])
    v._scheduler.add_task(V.Task()); v._scheduler.add_task(V.Task())
    v._scheduler.current_task_index = 2

    async def go():
        v._scheduler.tasks[0].waitfor = asyncio.create_task(asyncio.sleep(3600))
        w = v._scheduler.tasks[0].waitfor
        v.reset()
        await asyncio.sleep(0)
        assert w.cancelled() and len(v._scheduler.tasks) == 1 and v._scheduler.current_task_index == 0
        v._scheduler.tasks[0].waitfor = asyncio.create_task(asyncio.sleep(3600))
        w2 = v._scheduler.tasks[0].waitfor
        v.kill()
        await asyncio.sleep(0)
        assert w2.cancelled() and v.killed
    run(go())


# ====================================================================== UI (MockController)
_KEEP: list = []


def _app():
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    _KEEP[:] = [app]                                   # a collected QApplication crashes the next widget
    return app


def test_launcher_page_fast_and_normal_launch_buttons():
    _app()
    from src.ui.controller import MockController
    from src.ui.pages.launcher import LauncherPage
    ctl = MockController()
    p = LauncherPage(ctl)
    p.launch_bar.fast_btn.click()
    assert "WizardGraphicalClient.exe" in p.launch_bar.status.text()
    p.launch_bar.normal_btn.click()
    assert ("launch", "fast") in ctl.log and ("launch", "normal") in ctl.log
    assert "Wizard101.exe" in p.launch_bar.status.text()
    assert "login-it.eu.wizard101.com" in p.launch_bar.args_lbl.text()
    assert not p.launch_bar.pick_exe(str(Path(__file__)))        # not the game exe: refused
    assert ctl.setting("fast_launch_exe") is None


def test_settings_fast_launch_args_saved_live_and_validated():
    _app()
    from src.ui.controller import MockController
    from src.ui.pages.settings import SettingsPage
    ctl = MockController()
    st = SettingsPage(ctl)
    assert st.fl_args.text() == FL.DEFAULT_ARGS
    assert st.save_fast_args("-L login.us.wizard101.com 12000") and ctl.setting("fast_launch_args") == "-L login.us.wizard101.com 12000"
    assert not st.save_fast_args('-L "broken') and ctl.setting("fast_launch_args") == "-L login.us.wizard101.com 12000"
    st.reset_fast_args()
    assert ctl.setting("fast_launch_args") == FL.DEFAULT_ARGS
    assert ("apply_settings",) not in [x[:1] for x in ctl.log]     # GUI-only: no backend restart


def test_settings_wad_card_states():
    _app()
    from src.ui.controller import MockController
    from src.ui.pages.settings import SettingsPage
    ctl = MockController()
    st = SettingsPage(ctl)
    assert ("wad", "status", None) in ctl.log
    base = {"target": "Locale_it-Root.wad", "target_path": "", "translation_name": "t.wad"}
    st.on_wad_result({"action": "apply", "ok": True, "status": dict(base, state="translation", translation=True, backup=True)})
    assert "Locale_it-Root.wad" in st.wad_state.text() and st.wad_restore_btn.isEnabled() and not st.wad_apply_btn.isEnabled()
    st.on_wad_result({"action": "apply", "ok": False, "code": "game_running", "message": "Wizard101 is running",
                      "status": dict(base, state="original", translation=True, backup=True)})
    assert "Wizard101 is running" in st.wad_msg.text() and st.wad_apply_btn.isEnabled() and not st.wad_restore_btn.isEnabled()


def test_scripts_page_open_folder_and_refresh():
    _app()
    from src.ui.controller import MockController
    from src.ui.pages.scripts import ScriptsPage
    ctl = MockController()
    p = ScriptsPage(ctl)
    p.folder_btn.click()
    assert ("open_scripts",) in ctl.log and str(app_dirs.scripts_dir()) in p.folder_lbl.text()
    p.reload_btn.click()
    assert any(x[0] == "rescan" for x in ctl.log)


def test_locales_have_every_new_key():
    en = json.loads((ROOT / "locales" / "en.json").read_text(encoding="utf-8"))
    it = json.loads((ROOT / "locales" / "it.json").read_text(encoding="utf-8"))
    new = [k for k in en if k.startswith(("launch.", "wad.")) or k in ("scripts.open_folder", "scripts.refresh_list")]
    assert len(new) > 50 and all(k in it for k in new)
    assert it["scripts.open_folder"] == "Apri cartella Script" and it["scripts.refresh_list"] == "Aggiorna lista"


def test_version_readme_and_schedule():
    from src.version import APP_VERSION
    assert APP_VERSION == "1.3.0"
    assert 'version = "1.3.0"' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    vi = (ROOT / "version_info.txt").read_text(encoding="utf-8")
    assert "filevers=(1, 3, 0, 0)" in vi and "u'ProductVersion', u'1.3.0.0'" in vi
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "**Version 1.3.0**" in readme and "### New in 1.3.0" in readme and "login-it.eu.wizard101.com" in readme
    sched = (ROOT / "RELEASE_SCHEDULE.md").read_text(encoding="utf-8")
    assert "### v1.3.0: 19 dic 2026" in sched and "**IT**" in sched.split("v1.3.0: 19 dic")[1]      # public on 19 dic 2026
    for d, v in (("mer 23 dic 2026", "v1.3.1"), ("dom 27 dic 2026", "v1.3.2"), ("gio 31 dic 2026", "v1.3.3"),
                 ("lun 4 gen 2027", "v1.4.0")):                                   # then every 4 days
        assert f"**{d}** | {v} |" in sched, d
