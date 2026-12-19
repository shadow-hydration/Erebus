"""Typing keys (x, 9, 8 ...) are never registered with RegisterHotKey; they are polled only while Wizard101 is foreground."""
import asyncio
from pathlib import Path

from src import hotkey_bindings as hb
from src.settings_manager import DEFAULT_HOTKEYS

ROOT = Path(__file__).resolve().parent.parent


class FakeListener:
    def __init__(self):
        self.added = {}

    async def add_hotkey(self, key, cb, *, modifiers=0):
        self.added[(key.name, int(modifiers))] = cb

    async def remove_hotkey(self, key, *, modifiers=0):
        self.added.pop((key.name, int(modifiers)), None)


def test_is_typing_key():
    for b in ({"key": "X", "modifiers": []}, {"key": "NINE", "modifiers": []}, {"key": "EIGHT", "modifiers": ["SHIFT"]},
              {"key": "SPACEBAR", "modifiers": []}):
        assert hb.is_typing_key(b), b
    for b in ({"key": "F1", "modifiers": []}, {"key": "X", "modifiers": ["CTRL"]}, {"key": "F4", "modifiers": ["SHIFT"]},
              {"key": "INS", "modifiers": []}, None):
        assert not hb.is_typing_key(b), b


def test_register_all_never_registers_typing_keys_globally():
    lst, fired = FakeListener(), []
    poller = hb.TypingKeyPoller(lambda: True, key_state=lambda vk: False)
    active = asyncio.run(_reg(lst, poller, fired))
    names = {k[0] for k in lst.added}
    typed = {k for k in lst.added if k[0] in {"X", "NINE", "EIGHT"} and k[1] == int(hb.modifier_flags({}))}
    assert not typed                                             # nothing typable went through RegisterHotKey
    assert {"F1", "F5", "F9"} <= names                            # F-keys (incl. kill_tool) still do
    assert {"x_press", "toggle_combat", "friend_tp"} <= set(active) and "x_press" in poller
    assert ("NINE", int(hb.modifier_flags({"modifiers": ["CTRL"]}))) in lst.added and "toggle_combat" not in poller  # v1.2.5: Ctrl+9
    asyncio.run(hb.unregister_all(lst, active, poller=poller))
    assert "x_press" not in poller and not active


async def _reg(lst, poller, fired):
    out = await hb.register_all(lst, DEFAULT_HOTKEYS, lambda aid: (lambda: fired.append(aid)), poller=poller)
    poller.stop()
    return out


def test_typing_key_without_poller_is_skipped_not_registered():
    lst = FakeListener()
    active = asyncio.run(hb.register_all(lst, {"x_press": {"key": "X", "modifiers": []}}, lambda a: (lambda: None)))
    assert not lst.added and "x_press" not in active


def test_poller_edge_gate_and_modifiers():
    keys, gate, fired = set(), {"on": False}, []
    p = hb.TypingKeyPoller(lambda: gate["on"], key_state=lambda vk: vk in keys)
    p.add("x_press", {"key": "X", "modifiers": []}, lambda: fired.append("x"))
    vk_x = 0x58
    keys.add(vk_x)
    assert p.tick() == []                                        # gate closed (GUI / other app focused): never fires
    gate["on"] = True
    assert p.tick() == []                                        # held while the gate was closed: no surprise firing
    keys.clear(); p.tick()
    keys.add(vk_x)
    assert p.tick() == ["x_press"] and fired == ["x"]
    assert p.tick() == []                                        # held: no repeat
    keys.clear(); p.tick(); keys.add(vk_x)
    assert p.tick() == ["x_press"]
    keys.add(0x11)                                               # Ctrl+X is the user's own shortcut, not ours
    keys.clear(); p.tick(); keys.update({vk_x, 0x11})
    assert p.tick() == []
    keys.clear(); p.tick(); keys.update({vk_x, 0x10})            # Shift+X != X
    assert p.tick() == []


def test_poller_runs_coroutine_callbacks():
    out = []

    async def cb():
        out.append(1)

    async def run():
        keys = set()
        p = hb.TypingKeyPoller(lambda: True, key_state=lambda vk: vk in keys)
        p.add("a", {"key": "NINE", "modifiers": []}, cb)
        p.tick(); keys.add(57); p.tick()
        await asyncio.sleep(0)
    asyncio.run(run())
    assert out == [1]


def test_backend_registers_no_always_on_keys():
    src = (ROOT / "erebus.py").read_text(encoding="utf-8")
    assert "always bound" not in src and "(always active)" not in src
    assert "poller=_typing_poller" in src
    sh = (ROOT / "src" / "gui" / "shell.py").read_text(encoding="utf-8")
    assert sh.count("RegisterHotKey(") == 1                      # only the overlay hotkey is global


def test_overlay_hotkey_stays_global_and_rejects_bare_letters():
    import pytest
    from src import overlay_hotkey as ov
    assert ov.normalize("Insert") == "Insert"
    with pytest.raises(ov.HotkeyError):
        ov.normalize("x")
    with pytest.raises(ov.HotkeyError):
        ov.normalize("9")


def test_hotkeys_tab_label_en_it():
    import json
    for lc in ("en", "it"):
        assert json.loads((ROOT / "locales" / f"{lc}.json").read_text(encoding="utf-8"))["nav.hotkeys"] == "Hotkeys"
