import hashlib
from pathlib import Path

import pytest

from src.script_scanner import BotScriptScanner, KIND_BOT, KIND_UNKNOWN, KIND_COMBAT
from tests.conftest import ZEKE

GOOD = "###shadow_expertmode\nsetvar X = 1\nsleep 1\nkill\n"


def test_classifies_valid_invalid_and_random(tmp_path):
    dl, lib = tmp_path / "dl", tmp_path / "lib"
    dl.mkdir(); lib.mkdir()
    (dl / "good.txt").write_text(GOOD)
    (dl / "broken.txt").write_text("###shadow_expertmode\nsleep 1\nthis is not a command\n")
    (dl / "SHA256SUMS.txt").write_text("3fda91cb73e539186c738b24f5d07480538318bb99488da22642abc051d7344f  a.zip\n")
    (dl / "notes.txt").write_text("buy milk\ncall mom\n")
    (dl / "empty.txt").write_text("")
    (lib / "lib_bot.txt").write_text(GOOD)
    s = BotScriptScanner(downloads=dl, library=lib)

    found = {i.name: i for i in s.scan()}
    assert set(found) == {"good.txt", "lib_bot.txt"}
    assert found["good.txt"].kind == KIND_BOT and found["good.txt"].valid and found["good.txt"].origin == "DOWNLOADS"
    assert found["lib_bot.txt"].origin == "LIBRARY"

    allf = {i.name: i for i in s.scan(include_unrecognized=True)}
    assert not allf["broken.txt"].valid and allf["broken.txt"].error_line == 3 and allf["broken.txt"].kind == KIND_BOT
    assert allf["SHA256SUMS.txt"].kind == KIND_UNKNOWN and allf["notes.txt"].kind == KIND_UNKNOWN
    assert "empty.txt" not in allf


def test_combat_config_detected(tmp_path):
    (tmp_path / "cc.txt").write_text("any<damage> @ enemy | any<heal> @ self\n")
    info = BotScriptScanner(downloads=tmp_path, library=tmp_path / "lib").scan()
    assert [i.kind for i in info] == [KIND_COMBAT]


def test_import_to_library_copies_and_never_overwrites(tmp_path):
    dl, lib = tmp_path / "dl", tmp_path / "lib"
    dl.mkdir()
    src = dl / "good.txt"
    src.write_text(GOOD)
    before = hashlib.sha256(src.read_bytes()).hexdigest()
    s = BotScriptScanner(downloads=dl, library=lib)
    d1, d2 = s.import_to_library(src), s.import_to_library(src)
    assert d1.name == "good.txt" and d2.name == "good (1).txt"
    assert hashlib.sha256(src.read_bytes()).hexdigest() == before and src.exists()


def test_cache_invalidates_on_modification(tmp_path):
    f = tmp_path / "a.txt"
    f.write_text(GOOD)
    s = BotScriptScanner(downloads=tmp_path, library=tmp_path / "lib")
    assert s.scan()[0].valid
    f.write_text(GOOD + "nonsense line here\n")
    assert not s.scan(include_unrecognized=True)[0].valid


@pytest.mark.skipif(not ZEKE.is_file(), reason="All_Zeke-Eloise_quests.txt not in Downloads")
def test_real_zeke_script_in_downloads_is_recognized_and_junk_rejected():
    s = BotScriptScanner(downloads=ZEKE.parent, library=Path(__file__).parent / "_no_lib")
    found = {i.name: i for i in s.scan()}
    z = found["All_Zeke-Eloise_quests.txt"]
    assert z.valid and z.kind == KIND_BOT and z.origin == "DOWNLOADS" and z.preview
    assert not any(n.startswith("SHA256SUMS") for n in found), "checksum files must be discarded"
