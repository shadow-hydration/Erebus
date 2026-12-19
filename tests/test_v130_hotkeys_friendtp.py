"""v1.3.0 field log 17:48-17:52: Ctrl+8 Friend TP said "No friends online" at the first try on P2 and the next presses
fell into the 15 s cooldown; Ctrl+9 (toggle_combat) was bound but never `[hotkey] triggered`.
Fake windows / fake key states only: no real client, no real keyboard."""
import asyncio
import types

import pytest

from src import tp_guard as TG
from src import utils as U
from src.hotkey_bindings import VK_CONTROL, VK_MENU, VK_NUMPAD0, PressProbe

ENTRY = ("<Y;0><X;0><indent;0><Color;ffffffff><left><icon;FriendsList/Friend_Icon_List_0{lst}.dds;0;0;{icon}></left>"
         "<Y;0><X;20><indent;0><Color;ffffffff><left><COLOR;ffffffff>{name}")


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------- the online list is read once it is filled
class LateList:
    """listFriends that the client fills only after a few reads (just opened / page switched)."""

    def __init__(self, text, empty_reads=3):
        self.text, self.left, self.reads = text, empty_reads, 0

    async def maybe_text(self):
        self.reads += 1
        if self.left > 0:
            self.left -= 1
            return ""
        return self.text


def test_friend_list_is_read_after_the_client_fills_it():
    lst = LateList(ENTRY.format(lst=1, icon=50, name="Fictional Leader"))
    text = run(U.wait_friend_list_text(lst, timeout=2.0, poll=0.001))
    assert "Fictional Leader" in text and lst.reads == 4            # before v1.3.0: first read "" -> No friends online


def test_a_really_empty_list_still_says_no_friends_online_after_the_wait():
    lst = LateList("", empty_reads=10_000)
    text = run(U.wait_friend_list_text(lst, timeout=0.05, poll=0.001))
    assert text == "" and lst.reads >= 2


def test_teleport_waits_for_the_list_and_explains_an_empty_one(monkeypatch):
    calls = []

    class Win:
        def __init__(self, name, text=""):
            self.name, self._text = name, text

        async def maybe_text(self):
            return self._text

        async def is_visible(self):
            return True

    friends = Win("NewFriendsListWindow")
    empty = LateList("", empty_reads=10_000)

    async def named(parent, name, retries=4):
        return {"NewFriendsListWindow": friends, "listFriends": empty}.get(name, Win(name))

    async def cycle(client, w):
        calls.append("online page")
    monkeypatch.setattr(U, "_maybe_get_named_window", named)
    monkeypatch.setattr(U, "_cycle_to_online_friends", cycle)
    real_wait = U.wait_friend_list_text
    monkeypatch.setattr(U, "wait_friend_list_text", lambda w: real_wait(w, timeout=0.05, poll=0.001))
    client = types.SimpleNamespace(root_window=object())
    with pytest.raises(ValueError, match=r"No friends online \(the online friends list stayed empty"):
        run(U.teleport_to_friend_from_list(client, icon_list=1, icon_index=50))
    assert calls == ["online page"] and empty.reads >= 2             # it waited (several reads), then explained


def test_a_list_in_an_unknown_format_is_not_called_empty(monkeypatch):
    class Win:
        def __init__(self, text=""):
            self._text = text

        async def maybe_text(self):
            return self._text

        async def is_visible(self):
            return True
    odd = Win("<center>Amico Fittizio</center>")

    async def named(parent, name, retries=4):
        return odd if name == "listFriends" else Win()

    async def cycle(client, w):
        return None
    real_wait = U.wait_friend_list_text
    monkeypatch.setattr(U, "_maybe_get_named_window", named)
    monkeypatch.setattr(U, "_cycle_to_online_friends", cycle)
    monkeypatch.setattr(U, "wait_friend_list_text", lambda w: real_wait(w, timeout=0.01, poll=0.001))
    with pytest.raises(ValueError, match="no entry in the expected format"):
        run(U.teleport_to_friend_from_list(types.SimpleNamespace(root_window=object()), icon_list=1, icon_index=50))


# ---------------------------------------------------------------- the hotkey looks for p1 by name, then icon 1/50
def _client(label="P2"):
    class MH:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
    return types.SimpleNamespace(window_handle=hash(label) & 0xFFFF, title=f"Wizard101 {label}", mouse_handler=MH())


def _guard():
    async def no_sleep(_): return None
    return TG.FriendTpGuard(attempts=2, backoff=(0.0,), cooldown=(3.0,), sleep=no_sleep)


def test_hotkey_finds_p1_by_name_first():
    seen = []

    async def tp(c, name=None, icon_list=None, icon_index=None):
        seen.append((name, icon_list, icon_index))
    assert run(TG.friend_tp_to_leader(_client(), "Fictional Leader", guard=_guard(), teleport=tp)) == "name"
    assert seen == [("Fictional Leader", None, None)]


def test_hotkey_falls_back_to_icon_1_50():
    seen = []

    async def tp(c, name=None, icon_list=None, icon_index=None):
        seen.append((name, icon_list, icon_index))
        if name:
            raise ValueError(f"Could not find friend with icon None icon list None and/or name {name}")
    assert run(TG.friend_tp_to_leader(_client(), "Fictional Leader", guard=_guard(), teleport=tp)) == "icon"
    assert seen == [("Fictional Leader", None, None), (None, 1, 50)]
    seen.clear()
    assert run(TG.friend_tp_to_leader(_client("P3"), "", guard=_guard(), teleport=tp)) == "icon"
    assert seen == [(None, 1, 50)]                                    # p1 name unreadable: icon only


def test_empty_list_is_one_clear_error_and_no_icon_retry():
    seen = []

    async def tp(c, name=None, icon_list=None, icon_index=None):
        seen.append((name, icon_list))
        raise ValueError("No friends online (the online friends list stayed empty for 3s)")
    with pytest.raises(TG.TeleportFailed) as ei:
        run(TG.friend_tp_to_leader(_client(), "Fictional Leader", guard=_guard(), teleport=tp))
    msg = str(ei.value)
    assert "online friends list is empty" in msg and "p1 must be" in msg and len(seen) == 1


def test_nothing_found_names_both_ways():
    async def tp(c, name=None, icon_list=None, icon_index=None):
        raise ValueError("Could not find friend with icon 50 icon list 1 and/or name x")
    with pytest.raises(TG.TeleportFailed, match=r"p1 \(Fictional Leader\) is not in its online friends list and no "
                                                r"friend has icon 1/50"):
        run(TG.friend_tp_to_leader(_client(), "Fictional Leader", guard=_guard(), teleport=tp))


def test_hotkey_guard_cooldown_is_short():
    assert TG.HOTKEY_GUARD.cooldown == (3.0,) and TG.HOTKEY_GUARD.cooldown[0] < TG.COOLDOWN_S[0]


# ---------------------------------------------------------------- Ctrl+9 press probe
CTRL9 = {"key": "NINE", "modifiers": ["CTRL"]}


class Keys:
    def __init__(self):
        self.down = set()

    def __call__(self, vk):
        return vk in self.down


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def _probe(live=True, bindings=None):
    keys, clock, lines = Keys(), Clock(), []
    p = PressProbe(lambda: bindings or {"toggle_combat": CTRL9}, lambda aid: live, key_state=keys, clock=clock,
                   log=lines.append)
    return p, keys, clock, lines


def _press(p, keys, clock, vks, hold=0.1):
    keys.down |= set(vks); p.tick()
    clock.t += hold; p.tick()
    keys.down -= set(vks); p.tick()


def test_probe_is_quiet_when_the_hotkey_fires():
    p, keys, clock, lines = _probe()
    _press(p, keys, clock, {VK_CONTROL, 0x39})
    p.fired("toggle_combat")
    clock.t += 1.0
    assert p.tick() == [] and lines == []


def test_probe_reports_a_press_windows_never_delivered():
    p, keys, clock, lines = _probe()
    _press(p, keys, clock, {VK_CONTROL, 0x39})
    clock.t += 1.0
    assert p.tick() == [("toggle_combat", "lost")]
    assert "CTRL+NINE (toggle_combat) pressed and registered" in lines[0] and "another program" in lines[0]


def test_probe_reports_a_press_while_hotkeys_were_off():
    p, keys, clock, lines = _probe(live=False)
    _press(p, keys, clock, {VK_CONTROL, 0x39})
    clock.t += 1.0
    assert p.tick() == [("toggle_combat", "off")] and "no Wizard101 window was in front" in lines[0]


def test_probe_reports_the_numeric_keypad_digit():
    p, keys, clock, lines = _probe()
    keys.down |= {VK_CONTROL, VK_NUMPAD0 + 9}
    assert p.tick() == [("toggle_combat", "numpad")]
    assert "numeric keypad NINE" in lines[0] and "number row" in lines[0]


def test_probe_ignores_other_modifiers_typing_keys_and_rate_limits():
    p, keys, clock, lines = _probe(bindings={"toggle_combat": CTRL9, "x_press": {"key": "X", "modifiers": []}})
    _press(p, keys, clock, {VK_CONTROL, VK_MENU, 0x39})            # Ctrl+Alt+9 is not Ctrl+9
    _press(p, keys, clock, {0x58})                                   # plain X: polled typing key, not probed
    clock.t += 1.0
    assert p.tick() == [] and lines == []
    for _ in range(3):                                               # three lost presses in 3 s: one line
        _press(p, keys, clock, {VK_CONTROL, 0x39})
        clock.t += 1.0
        p.tick()
    assert len(lines) == 1


def test_backend_wires_the_probe():
    from pathlib import Path
    eb = (Path(__file__).resolve().parents[1] / "erebus.py").read_text(encoding="utf-8")
    assert "_press_probe.fired(action_id)" in eb and "_press_probe.start()" in eb
