"""v1.3.0: the 4 multibox scripts really RUN on a mocked ShadowLang VM (setvar -> sleep / if / block / call / loop),
not only parse. Field bug 17:49: `sleep Pausa` -> ValueError: could not convert string to float: 'Pausa'.
Also: numeric arguments resolve setvar variables (bare `Name` or `$Name`) and an unknown name gives a readable
VMError instead of a Python ValueError. Fake clients only; never touches a real game window."""
import asyncio
import types
from pathlib import Path

import pytest

from src.erebus_core import XYZ

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ("multibox_dialoghi_quest.txt", "multibox_sync_combattimento.txt", "multibox_ingresso_dungeon.txt",
           "multibox_farm_boss_loop.txt")


class _Ctx:
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False


class FakeClient:
    """Just what the 4 scripts touch. Battle on the first poll, then over; the zone changes after a while."""

    def __init__(self, n, battle_polls=2, dialog_polls=2):
        self.title = f"Wizard-{n}"
        self.window_handle = n
        self.battle_left = battle_polls
        self.dialog_left = dialog_polls
        self.zone_calls = 0
        self.keys, self.potions, self.teleports, self.mobs = [], [], [], 0
        self.mouse_handler = _Ctx()
        self.root_window = None
        pos = XYZ(100.0 + n, 200.0, 300.0)

        async def position():
            return pos
        self.body = types.SimpleNamespace(position=position)

    async def in_battle(self):
        if self.battle_left > 0:
            self.battle_left -= 1
            return True
        return False

    async def is_in_dialog(self):
        if self.dialog_left > 0:
            self.dialog_left -= 1
            return True
        return False

    async def is_loading(self):
        return False

    ZONES = ("WizardCity/WC_Hub", "WizardCity/Interiors/WC_Dungeon")

    async def zone_name(self):
        """X (sigil) or HOME starts a zone change, seen from the 2nd read on (so `waitforzonechange` can see it)."""
        self.zone_calls += 1
        if self.travel_in is not None:
            self.travel_in -= 1
            if self.travel_in <= 0:
                self.zone_i, self.travel_in = 1 - self.zone_i, None
        return self.ZONES[self.zone_i]

    zone_i = 0
    travel_in = None

    async def send_key(self, key, seconds=0.1):
        assert isinstance(seconds, (int, float)), seconds
        self.keys.append((key, seconds))
        if str(getattr(key, "name", key)) in ("X", "HOME") and self.travel_in is None:
            self.travel_in = 2

    async def use_potion_if_needed(self, health, mana):
        assert isinstance(health, int) and isinstance(mana, int)
        self.potions.append((health, mana))

    async def teleport(self, pos):
        self.teleports.append(pos)

    async def tp_to_closest_mob(self):
        self.mobs += 1


@pytest.fixture
def vm_env(monkeypatch):
    from src.shadowlang import vm as V
    sleeps = []
    real_sleep = asyncio.sleep

    async def fast_sleep(t=0, *a, **k):
        if t:
            sleeps.append(t)
        await real_sleep(0)
    monkeypatch.setattr(V, "upgrade_clients", lambda c: c)
    # `mass waitfor...` calls the unbound Client methods (Client.in_battle(c)): route them to the fake
    monkeypatch.setattr(V.Client, "in_battle", FakeClient.in_battle)
    monkeypatch.setattr(V.Client, "is_in_dialog", FakeClient.is_in_dialog)
    monkeypatch.setattr(V.asyncio, "sleep", fast_sleep)
    clicks = []

    async def visible(client, path):
        return True

    async def click(client, path):
        clicks.append((client.title, tuple(path)))
    monkeypatch.setattr(V, "is_visible_by_path", visible)
    monkeypatch.setattr(V, "click_window_report", click)

    async def free(client):
        return True
    monkeypatch.setattr(V, "is_free", free)
    return types.SimpleNamespace(V=V, sleeps=sleeps, clicks=clicks)


def _run(env, text, clients, steps=400):
    from src.bot_runner import compile_script
    v = env.V.VM(clients)
    v.program = compile_script(text)
    v.running = True

    async def go():
        for _ in range(steps):
            if not v.running:
                break
            await v.step()
    asyncio.run(go())
    return v


@pytest.mark.parametrize("name", SCRIPTS)
@pytest.mark.parametrize("n_clients", [2, 4])
def test_multibox_script_runs_many_steps_without_type_errors(vm_env, name, n_clients):
    text = (ROOT / "library" / "scripts" / name).read_text(encoding="utf-8")
    cs = [FakeClient(i + 1) for i in range(n_clients)]
    v = _run(vm_env, text, cs)                      # any ValueError / NameError / TypeError / VMError fails the test
    assert not v.killed
    assert vm_env.sleeps and all(isinstance(s, float) for s in vm_env.sleeps)
    consts = v._constants
    for var in ("Pausa", "AttesaBottino", "AttesaAvviso", "AttesaArrivo", "Riposo"):
        if f"setvar {var}" in text:
            assert float(consts[var]) in vm_env.sleeps, (var, vm_env.sleeps)      # the variable's VALUE was slept


def test_dialog_script_presses_the_dialog_button_and_space_on_every_client(vm_env):
    text = (ROOT / "library" / "scripts" / "multibox_dialoghi_quest.txt").read_text(encoding="utf-8")
    cs = [FakeClient(i + 1) for i in range(3)]
    v = _run(vm_env, text, cs)
    assert v._constants["UsaSpazio"] is True and v._constants["Pausa"] == 0.4
    assert {c for c, _ in vm_env.clicks} == {c.title for c in cs}
    assert all(("SPACEBAR", 0.1) in [(str(getattr(k, "name", k)), s) for k, s in c.keys] for c in cs)


def test_sync_script_waits_then_brings_followers_to_p1(vm_env):
    text = (ROOT / "library" / "scripts" / "multibox_sync_combattimento.txt").read_text(encoding="utf-8")
    cs = [FakeClient(i + 1) for i in range(3)]
    for c in cs:                                    # same zone for everybody
        async def zone(): return "WizardCity/WC_Hub"
        c.zone_name = zone
    _run(vm_env, text, cs)
    assert 1.5 in vm_env.sleeps                     # AttesaBottino
    assert not cs[0].teleports and cs[1].teleports and cs[2].teleports
    t = cs[1].teleports[0]
    assert (t.x, t.y, t.z) == (101.0, 200.0, 300.0)                     # p1's position
    assert all(c.potions and c.potions[0] == (45, 25) for c in cs)


def test_farm_template_loops_more_than_once(vm_env):
    text = (ROOT / "library" / "scripts" / "multibox_farm_boss_loop.txt").read_text(encoding="utf-8")
    cs = [FakeClient(1, battle_polls=1), FakeClient(2, battle_polls=1)]
    _run(vm_env, text, cs, steps=800)
    assert vm_env.sleeps.count(3.0) >= 2            # `sleep Riposo` at the end of two laps
    assert all(c.mobs >= 2 for c in cs)


# ---------------------------------------------------------------- variable resolution in numeric arguments
@pytest.mark.parametrize("ref", ["Pausa", "$Pausa"])
def test_sleep_resolves_a_setvar_variable(vm_env, ref):
    _run(vm_env, f"###shadow_expertmode\nsetvar Pausa = 0.7\nsleep {ref}\nsleep 2\nsleep 0.25\n", [])
    assert vm_env.sleeps == [0.7, 2.0, 0.25]


def test_sleep_with_a_numeric_string_variable(vm_env):
    _run(vm_env, "###shadow_expertmode\nsetvar Pausa = '1.5'\nsleep Pausa\n", [])
    assert vm_env.sleeps == [1.5]


def test_unknown_variable_gives_a_readable_error(vm_env):
    with pytest.raises(Exception) as ei:
        _run(vm_env, "###shadow_expertmode\nsleep Pausa\n", [])
    msg = str(ei.value)
    assert "sleep" in msg and "Pausa" in msg and "setvar" in msg
    assert not isinstance(ei.value, ValueError)


def test_sendkey_and_usepotion_take_variables(vm_env):
    cs = [FakeClient(1), FakeClient(2)]
    _run(vm_env, "###shadow_expertmode\nsetvar Tasto = 0.3\nsetvar Vita = 50\nsetvar SogliaMana = 20\n"
                 "mass sendkey SPACEBAR, Tasto\nmass sendkey X, $Tasto\nmass usepotion Vita, $SogliaMana\n", cs)
    for c in cs:
        assert [s for _, s in c.keys] == [0.3, 0.3] and c.potions == [(50, 20)]
    cs = [FakeClient(1)]
    _run(vm_env, "###shadow_expertmode\nsetvar Vita = 40\nsetvar SogliaMana = 15\nmass usepotion $Vita, $SogliaMana\n", cs)
    assert cs[0].potions == [(40, 15)]                                    # the library README example


@pytest.mark.parametrize("value, expected", [("True", True), ("False", False)])
def test_boolean_setvar_in_an_if(vm_env, value, expected):
    v = _run(vm_env, f"###shadow_expertmode\nsetvar UsaSpazio = {value}\nif UsaSpazio = True {{\n"
                     "    sleep 0.5\n}\nsleep 0.1\n", [])
    assert v._constants["UsaSpazio"] is expected
    assert vm_env.sleeps == ([0.5, 0.1] if expected else [0.1])


def test_number_helper():
    from src.shadowlang.vm import VMError, as_number
    assert as_number(2, "sleep") == 2.0 and as_number("0.5", "sleep") == 0.5
    with pytest.raises(VMError, match=r"sleep: 'Pausa' is not a number"):
        as_number("Pausa", "sleep")
    with pytest.raises(VMError):
        as_number(True, "sleep")


def _bundled_shadowlang():
    """Bundled scripts whose commands the fake client covers (the others need quest / stats / entity readers)."""
    names = SCRIPTS + ("multiclient_sync_follow.txt", "template_dg_loop.txt")
    return [p for p in sorted((ROOT / "library" / "scripts").glob("*.txt")) + sorted((ROOT / "library" / "bot").glob("*.txt"))
            if p.name in names]


def test_the_bundled_list_is_complete():
    assert len(_bundled_shadowlang()) == 6


def test_no_bundled_script_sleeps_on_a_bare_name_or_waits_twice():
    for p in sorted((ROOT / "library").rglob("*.txt")):
        code = [ln.split("#")[0].strip() for ln in p.read_text(encoding="utf-8").splitlines()]
        assert not [ln for ln in code if ln.startswith("sleep ") and ln[6:7].isalpha()], p.name
        for a, b in zip(code, code[1:]):
            assert not (a.endswith(("waitforzonechange", "waitforbattle")) and b == a + " completion"), (p.name, a)


@pytest.mark.parametrize("path", _bundled_shadowlang(), ids=lambda p: p.name)
def test_every_bundled_shadowlang_script_runs(vm_env, path):
    cs = [FakeClient(i + 1) for i in range(3)]
    v = _run(vm_env, path.read_text(encoding="utf-8"), cs, steps=300)
    assert not v.killed or "kill" in path.read_text(encoding="utf-8")
