"""v1.2.2: fleeing / re-entering a dungeon must never click the Crown Shop or leave the mouseless hook active.
Guards on rectangles / visibility / loading, try-finally release, refcount reset, watchdog, Crown Shop pause."""
from __future__ import annotations

import asyncio
import ctypes
import types

import pytest

from src.erebus_core import Rectangle
from src.erebus_core import mouse_handler as MHm
from src.erebus_core.memory.hooks import MouselessCursorMoveHook as M
from src.erebus_core.mouse_handler import CrownShopOpen, MouseHandler, UnsafeClick

run = asyncio.run


class Win:
    """Fake UI node: name, visible flag, parent link, client-scaled rectangle."""

    def __init__(self, name, rect=(100, 200, 180, 240), visible=True, parent=None, kids=(), raw=None):
        self._n, self.vis, self._p, self.rect, self.kids = name, visible, parent, rect, list(kids)
        self.raw = raw or rect
        for k in self.kids:
            k._p = self

    async def name(self): return self._n
    async def is_visible(self): return self.vis
    async def parent(self): return self._p
    async def children(self): return self.kids
    async def scale_to_client(self): return Rectangle(*self.rect)
    async def window_rectangle(self): return Rectangle(*self.raw)

    async def get_windows_with_name(self, n):
        out = []
        for k in self.kids:
            if k._n == n:
                out.append(k)
            out += await k.get_windows_with_name(n)
        return out


class HH:
    def __init__(self, fail_write_at=None):
        self.active, self.calls, self.writes, self.fail_write_at = set(), [], [], fail_write_at

    def _check_if_hook_active(self, c): return c in self.active
    async def activate_mouseless_cursor_hook(self): self.calls.append("on"); self.active.add(M)
    async def deactivate_mouseless_cursor_hook(self): self.calls.append("off"); self.active.discard(M)

    async def write_mouse_position(self, x, y):
        self.writes.append((x, y))
        if self.fail_write_at is not None and len(self.writes) == self.fail_write_at:
            raise RuntimeError("memory write failed mid-click")


class Client:
    def __init__(self, root=None, hh=None):
        self.title = "Test-1"
        self.window_handle = 0
        self.hook_handler = hh or HH()
        self.root_window = root or Win("Root", (0, 0, 800, 600))
        self.loading = False
        self.zone = "Dungeon/DG_Room1"
        self.render_context = types.SimpleNamespace(ui_scale=self._scale)

    async def _scale(self): return 1.0
    async def is_loading(self): return self.loading
    async def zone_name(self): return self.zone


@pytest.fixture
def mk(monkeypatch):
    monkeypatch.setattr(ctypes.windll.shcore, "SetProcessDpiAwareness", lambda *_: 0, raising=False)
    monkeypatch.setattr(MHm.MouseHandler, "_to_screen", lambda self, x, y: (x, y))
    monkeypatch.setattr(MHm, "CROWN_CHECK_TTL_S", 0.0)

    def make(root=None, hh=None):
        c = Client(root, hh)
        mh = MouseHandler(c)
        mh.click_predelay = 0
        mh.sent = []
        mh._send = lambda method, msg, w, l: mh.sent.append(msg)
        c.mouse_handler = mh
        return c, mh
    return make


# ------------------------------------------------------------------ pure guards
def test_rect_and_point_guards():
    assert MHm.rect_problem(Rectangle(0, 0, 0, 0)).startswith("degenerate")
    assert MHm.rect_problem(Rectangle(10, 10, 13, 60)).startswith("degenerate")         # 3 px wide
    assert MHm.rect_problem(Rectangle(20, 20, 60, 50)).endswith("Crown Shop button")    # centre (40, 35)
    assert MHm.rect_problem(Rectangle(20, 20, 60, 50), allow_crown=True) is None
    assert MHm.rect_problem(Rectangle(300, 400, 380, 440)) is None
    assert MHm.rect_problem(Rectangle(-50, -40, -10, -10)).startswith("point (-30")
    assert MHm.point_problem(0, 0, allow_crown=True).startswith("point (0, 0)")         # never, even explicit
    assert MHm.point_problem(130, 50) is None and MHm.point_problem(50, 130) is None
    assert MHm.crown_box(2.0) == (0, 0, 230, 200) and MHm.crown_box("x") == MHm.CROWN_SHOP_BOX
    assert issubclass(UnsafeClick, ValueError) and issubclass(CrownShopOpen, UnsafeClick)


# ------------------------------------------------------------------ click_window guards
def test_degenerate_rect_after_flee_is_never_clicked(mk):
    pas = Win("Pass", rect=(0, 0, 0, 0))                     # hidden combat node left in the tree, rect collapsed
    c, mh = mk(Win("Root", (0, 0, 800, 600), kids=[pas]))
    with pytest.raises(UnsafeClick, match="degenerate"):
        run(mh.click_window(pas))
    assert mh.sent == [] and c.hook_handler.writes == [] and not mh.hook_active()


def test_hidden_ancestor_and_loading_refuse_the_click(mk):
    btn = Win("Flee", rect=(300, 400, 380, 440))
    planning = Win("PlanningPhase", visible=False, kids=[btn])
    c, mh = mk(Win("Root", (0, 0, 800, 600), kids=[planning]))
    with pytest.raises(UnsafeClick, match="hidden"):
        run(mh.click_window(btn))
    planning.vis = True
    c.loading = True
    with pytest.raises(UnsafeClick, match="loading"):
        run(mh.click_window(btn))
    assert mh.sent == []
    c.loading = False
    run(mh.click_window(btn))
    assert mh.sent == [0x200, 0x201, 0x202, 0x200]           # move, down, up, move away
    assert c.hook_handler.writes == [(340, 420), (-100, -100)]


def test_crown_corner_refused_unless_the_target_is_the_crown_shop(mk):
    card = Win("Card1", rect=(10, 10, 70, 60))                # centre (40, 35): on the Crown Shop button
    shop_btn = Win("btnCrownShop", rect=(10, 10, 70, 60))
    c, mh = mk(Win("Root", (0, 0, 800, 600), kids=[card, shop_btn]))
    with pytest.raises(UnsafeClick, match="Crown Shop button"):
        run(mh.click_window(card))
    run(mh.click_window(shop_btn))                            # explicitly the Crown Shop node: allowed
    assert c.hook_handler.writes[0] == (40, 35)
    with pytest.raises(UnsafeClick):
        run(mh.click(30, 30))                                 # raw coordinates on the corner
    with pytest.raises(UnsafeClick):
        run(mh.click(0, 0, allow_crown_shop=True))


def test_click_window_with_name_prefers_the_only_visible_node(mk):
    old = Win("Focus", rect=(0, 0, 0, 0), visible=False)
    new = Win("Focus", rect=(300, 400, 380, 440))
    c, mh = mk(Win("Root", (0, 0, 800, 600), kids=[old, new]))
    run(mh.click_window_with_name("Focus"))
    assert c.hook_handler.writes[0] == (340, 420)
    new.vis = False
    with pytest.raises(UnsafeClick, match="none visible"):
        run(mh.click_window_with_name("Focus"))
    with pytest.raises(ValueError, match="not found"):
        run(mh.click_window_with_name("Nope"))


def test_hover_on_a_collapsed_window_is_skipped(mk):
    card = Win("Card2", rect=(0, 0, 0, 0))
    c, mh = mk(Win("Root", (0, 0, 800, 600), kids=[card]))
    assert run(mh.set_mouse_position_to_window(card)) is None
    assert c.hook_handler.writes == []


# ------------------------------------------------------------------ release on exception
def test_exception_mid_click_releases_mouseless_and_the_button(mk):
    btn = Win("Draw", rect=(300, 400, 380, 440))
    c, mh = mk(Win("Root", (0, 0, 800, 600), kids=[btn]), HH())

    async def go():
        async with mh:
            orig = mh._send

            def boom(method, msg, w, l):
                orig(method, msg, w, l)
                if msg == 0x201:
                    raise OSError("SendMessage failed after button down")
            mh._send = boom
            with pytest.raises(OSError):
                await mh.click_window(btn)
            assert not mh.hook_active() and mh._ref_count == 0 and mh._busy == 0
        return mh._ref_count
    assert run(go()) == 0                                     # the outer __aexit__ never goes below 0
    assert 0x202 in mh.sent                                   # button-up sent although the click failed
    assert c.hook_handler.calls == ["on", "off"]


def test_exception_in_memory_write_releases_mouseless(mk):
    btn = Win("Draw", rect=(300, 400, 380, 440))
    c, mh = mk(Win("Root", (0, 0, 800, 600), kids=[btn]), HH(fail_write_at=1))
    with pytest.raises(RuntimeError, match="mid-click"):
        run(mh.click_window(btn))
    assert not mh.hook_active() and mh._busy == 0 and 0x201 not in mh.sent


def test_cancelled_click_releases_mouseless(mk):
    btn = Win("Draw", rect=(300, 400, 380, 440))
    c, mh = mk(Win("Root", (0, 0, 800, 600), kids=[btn]))

    async def go():
        t = asyncio.create_task(mh.click_window(btn, sleep_duration=5))
        await asyncio.sleep(0.05)
        assert mh.hook_active() and mh._busy == 1
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
    run(go())
    assert not mh.hook_active() and mh._busy == 0 and mh.sent.count(0x202) == 1


# ------------------------------------------------------------------ refcount reset
def test_reset_on_zone_change_and_loading(mk):
    btn = Win("Flee", rect=(300, 400, 380, 440))
    c, mh = mk(Win("Root", (0, 0, 800, 600), kids=[btn]))

    async def go():
        await mh.__aenter__()
        await mh.__aenter__()
        assert mh._ref_count == 2 and mh.hook_active() and mh._zone == "Dungeon/DG_Room1"
        c.zone = "Dungeon/DG_Room2"                           # fled and re-entered: new zone
        assert await mh.watchdog_tick() == "zone change"
        assert mh._ref_count == 0 and not mh.hook_active() and mh._zone == "Dungeon/DG_Room2"
        await mh.__aexit__(None, None, None)
        await mh.__aexit__(None, None, None)
        assert mh._ref_count == 0                             # never negative
        await mh.__aenter__()
        c.loading = True
        assert await mh.watchdog_tick() == "loading"
        assert mh._ref_count == 0 and not mh.hook_active()
        await mh.__aexit__(None, None, None)
    run(go())


def test_zone_change_between_clicks_resets_then_clicks(mk):
    btn = Win("Pass", rect=(300, 400, 380, 440))
    c, mh = mk(Win("Root", (0, 0, 800, 600), kids=[btn]))

    async def go():
        async with mh:
            c.zone = "Dungeon/DG_Room2"
            await mh.click_window(btn)
            assert mh._ref_count == 0 and mh.hook_active()   # count reset, the click re-activated the hook
        return c.hook_handler.calls
    assert run(go()) == ["on", "off", "on", "off"]


def test_watchdog_releases_an_idle_hook_and_the_next_click_reactivates(mk, monkeypatch):
    monkeypatch.setattr(MHm, "IDLE_RELEASE_S", 0.1)
    monkeypatch.setattr(MHm, "WATCHDOG_TICK_S", 0.02)
    btn = Win("Pass", rect=(300, 400, 380, 440))
    c, mh = mk(Win("Root", (0, 0, 800, 600), kids=[btn]))

    async def go():
        await mh.activate_mouseless()                         # unmanaged and never deactivated (old navigator path)
        await asyncio.sleep(0.3)
        assert not mh.hook_active()                           # watchdog: idle -> released
        async with mh:
            await asyncio.sleep(0.3)                          # a long managed block with no click
            assert not mh.hook_active()
            await mh.click_window(btn)                        # still works: the click activates the hook again
            assert c.hook_handler.writes[-2] == (340, 420)
        assert not mh.hook_active()
    run(go())


def test_unmanaged_and_managed_mix_no_longer_raises(mk):
    c, mh = mk()

    async def go():
        async with mh:
            await mh.activate_mouseless()                     # no RuntimeError, no HookAlreadyActivated
            await mh.deactivate_mouseless()                   # kept: the managed user still needs it
            assert mh.hook_active()
        assert not mh.hook_active()
    run(go())


# ------------------------------------------------------------------ Crown Shop open
def test_crown_shop_open_releases_and_pauses_runners(mk):
    btn = Win("Pass", rect=(300, 400, 380, 440))
    shop = Win("CrownShopWindow", rect=(50, 50, 750, 550), raw=(50, 50, 750, 550), visible=False)
    hud_btn = Win("btnCrownShop", rect=(10, 10, 70, 60), raw=(10, 10, 70, 60))      # small: the HUD button
    c, mh = mk(Win("Root", (0, 0, 800, 600), kids=[btn, Win("HUD", kids=[hud_btn]), shop]))

    async def go():
        assert await MHm.runner_paused(c) is False           # HUD button visible but small: not the shop
        await mh.__aenter__()
        shop.vis = True
        assert await MHm.runner_paused(c) is True
        assert not mh.hook_active() and mh._ref_count == 0
        with pytest.raises(CrownShopOpen):
            await mh.click_window(btn)
        assert mh.sent == [] and not mh.hook_active()
        shop.vis = False
        assert await MHm.runner_paused(c) is False
        await mh.click_window(btn)
        assert mh.sent
    run(go())
    assert asyncio.run(MHm.runner_paused(types.SimpleNamespace())) is False   # no mouse handler: never paused


def test_combat_supervisor_waits_while_the_crown_shop_is_open(monkeypatch):
    from src import combat_supervisor as CS
    battles, ticks = [], []

    class C:
        title = "Test-1"
        mouse_handler = object()
        async def in_battle(self): return True

    async def paused(_c): return True
    monkeypatch.setattr(MHm, "runner_paused", paused)
    run(CS.supervise_combat(C(), lambda c: True, lambda: False, lambda c: battles.append(c), poll=0,
                            stop_after=lambda: ticks.append(1) or len(ticks) > 3))
    assert battles == []
