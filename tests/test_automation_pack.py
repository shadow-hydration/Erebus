"""Ready-made automation library (library/combat, library/bot, library/scripts) against the real parsers/runner."""
import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from src import app_dirs
from src.bot_runner import BotRunner, BotState, compile_script
from src.script_scanner import BotScriptScanner, KIND_BOT, KIND_COMBAT, read_text

LIB = Path(__file__).resolve().parent.parent / "library"
COMBAT = sorted((LIB / "combat").glob("*.txt"))
BOTS = sorted((LIB / "bot").glob("*.txt"))
SCRIPTS = sorted((LIB / "scripts").glob("*.txt"))

EXPECTED_COMBAT = ["01_fast_mob_farm", "02_boss_solo_standard", "03_duo_hitter", "04_duo_support", "05_leveling_low_level"]
EXPECTED_BOT = ["template_boss_farm", "template_dg_loop", "template_quest_assist"]
EXPECTED_SCRIPTS = ["auto_quest_leveling", "dungeon_farmer", "mob_boss_repeater", "multibox_dialoghi_quest",
                    "multibox_farm_boss_loop", "multibox_ingresso_dungeon", "multibox_sync_combattimento",
                    "multiclient_sync_follow", "potion_wisp_refill", "reagent_chest_collector"]   # v1.3.0: +4 multibox


def test_pack_contents_are_complete():
    assert [p.stem for p in COMBAT] == EXPECTED_COMBAT
    assert [p.stem for p in BOTS] == EXPECTED_BOT
    assert [p.stem for p in SCRIPTS] == EXPECTED_SCRIPTS
    assert (LIB / "README.md").is_file()


@pytest.mark.parametrize("path", COMBAT, ids=lambda p: p.name)
def test_combat_presets_pass_the_real_combat_parser(path):
    from src.config_combat import StrCombatConfigProvider, delegate_combat_configs
    cfgs = delegate_combat_configs(read_text(path))
    assert cfgs, "no client section"
    for i, cfg in cfgs.items():
        provider = StrCombatConfigProvider(cfg)                       # Lark grammar + TreeToConfig + expansion
        assert provider.config.infinite_rounds, f"{path.name} p{i + 1}: needs a catch-all round"


@pytest.mark.parametrize("path", COMBAT, ids=lambda p: p.name)
def test_combat_presets_are_recognised_by_the_scanner(path):
    info = BotScriptScanner(downloads=path.parent / "nope", library=path.parent / "nope2", extra_dirs=[path.parent]).inspect(path, "EXTRA")
    assert info.kind == KIND_COMBAT and info.valid, info.error


@pytest.mark.parametrize("path", BOTS + SCRIPTS, ids=lambda p: p.name)
def test_bot_files_compile_with_shadowlang(path):
    text = read_text(path)
    assert text.lstrip().startswith("###shadow_expertmode")
    assert len(compile_script(text)) > 3


@pytest.mark.parametrize("path", BOTS + SCRIPTS, ids=lambda p: p.name)
def test_bot_files_are_classified_as_valid_bots(path):
    info = BotScriptScanner(downloads=path.parent / "nope", library=path.parent / "nope2", extra_dirs=[path.parent]).inspect(path, "EXTRA")
    assert info.kind == KIND_BOT and info.valid, info.error


def test_scripts_tab_sees_the_whole_library():
    dirs = app_dirs.library_script_dirs()
    assert {d.name for d in dirs} == {"scripts", "bot", "combat"}
    found = {i.name for i in BotScriptScanner(downloads=LIB / "x", library=LIB / "y", extra_dirs=dirs).scan()}
    assert {p.name for p in COMBAT + BOTS + SCRIPTS} <= found


@pytest.fixture
def fake_vm(monkeypatch):
    from src.shadowlang import vm
    monkeypatch.setattr(vm, "upgrade_clients", lambda c: c)


@pytest.mark.parametrize("path", BOTS + SCRIPTS, ids=lambda p: p.name)
def test_zero_hooked_clients_is_refused_cleanly(path):
    ev = []

    async def go():
        r = BotRunner(lambda: [], lambda k, p: ev.append((k, p)))
        assert not await r.start(read_text(path), path.name)
        assert r.status.state == BotState.ERROR and not r.active
    asyncio.run(go())
    assert any("no hooked clients" in p.get("msg", "") for k, p in ev if k == "log")


@pytest.mark.parametrize("path", BOTS + SCRIPTS, ids=lambda p: p.name)
def test_stop_is_clean_even_while_running(path, fake_vm):
    """Cancelling (Stop button) never raises or leaves a task behind, whatever the script is doing."""
    async def go():
        r = BotRunner(lambda: [SimpleNamespace(window_handle=1, title="p1")], lambda k, p: None)
        assert await r.start(read_text(path), path.name)
        await asyncio.sleep(0.25)
        await r.stop()
        assert not r.active
        assert r.status.state in (BotState.STOPPED, BotState.ERROR)
    asyncio.run(go())


def test_scripts_do_not_depend_on_english_ui_text():
    """Language independence: no script matches localized window text or dialogue text."""
    for path in BOTS + SCRIPTS:
        text = read_text(path).lower()
        assert "windowtext" not in text, path.name
