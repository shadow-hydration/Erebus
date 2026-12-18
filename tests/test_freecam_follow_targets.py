"""Freecam safety (RTTI / pointer / AOB validation), active-window follow, per-function client targets."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import asyncio
import queue
import types

import pytest
from PyQt6.QtWidgets import QApplication

from src import follow, targets as T
from src.gui.commands import GUICommandType as C
from src.ui import theme
from src.ui.controller import ClientInfo, MockController, QueueController
from src.ui.pages.hotkeys import HotkeysPage
from src.erebus_core.errors import FreecamIncompatible, PatternFailed
from src.erebus_core.memory import resolve as R

run = asyncio.run


# ---------------------------------------------------------------- freecam preflight
class _Ctrl:
    def __init__(self, addr): self.addr = addr
    async def read_base_address(self): return self.addr


def _fake_client(*, elastic=0x10_0000, free=0x20_0000, fallbacks=(), vt_ok=True, rtti=None, mv=0x7FF7_0000_1500, null=None):
    base = 0x40_0000
    rtti = rtti or {elastic: "ElasticCameraController", free: "FreeCameraController"}
    slots = {}
    for ctrl_addr in (elastic, free):
        vt = ctrl_addr + 0x1000
        slots[ctrl_addr] = vt
        slots[vt + R.CAMERA_REGISTER_VFN_OFFSET] = 0x7FF7_0000_1800 if vt_ok else 0x1_2345_0000
    gvt = base + 0x2000
    slots[base] = gvt
    slots[gvt + R.CAMERA_GAMECLIENT_VFN_OFFSET] = 0x7FF7_0000_1900 if vt_ok else 0x1_2345_0000
    gc = types.SimpleNamespace(_offset_fallbacks=set(fallbacks))

    async def rb(): return base
    async def isf(): return False
    async def el(): return None if null == "elastic" else _Ctrl(elastic)
    async def fr(): return None if null == "free" else _Ctrl(free)
    gc.read_base_address, gc.is_freecam, gc.elastic_camera_controller, gc.free_camera_controller = rb, isf, el, fr
    hh = types.SimpleNamespace(process=types.SimpleNamespace(process_id=7000 + id(gc) % 900),
                               _module_range=lambda: (0x7FF7_0000_0000, 0x7FF7_2000_0000))
    c = types.SimpleNamespace(game_client=gc, hook_handler=hh)

    async def mva(): return mv
    c._get_movement_update_address = mva
    return c, slots, rtti


@pytest.fixture
def patched(monkeypatch):
    def apply(slots, rtti):
        async def fake_rtti(hh, addr): return rtti.get(addr, "")
        async def fake_u64(hh, addr):
            if addr not in slots:
                raise ValueError("unreadable")
            return slots[addr]
        monkeypatch.setattr(R, "rtti_name", fake_rtti)
        monkeypatch.setattr(R, "_read_u64", fake_u64)
    R._freecam_cache.clear()
    return apply


def test_valid_build_is_allowed(patched):
    c, slots, rtti = _fake_client(); patched(slots, rtti)
    ok, reason, checks = run(R.freecam_diagnose(c))
    assert ok and reason == "" and all(x[1] for x in checks)


@pytest.mark.parametrize("kw,needle", [
    (dict(fallbacks=["free_camera_controller"]), "AOB"),
    (dict(rtti={0x10_0000: "Whatever", 0x20_0000: "FreeCameraController"}), "elastic controller RTTI"),
    (dict(rtti={0x10_0000: "ElasticCameraController", 0x20_0000: ""}), "free controller RTTI"),
    (dict(vt_ok=False), "outside game code"),
    (dict(null="free"), "null"),
    (dict(free=0x10), "free controller"),                   # pointer below 0x10000
    (dict(mv=0x9_0000_0000), "movement-update"),
])
def test_incompatible_layouts_are_refused_without_writes(patched, kw, needle):
    c, slots, rtti = _fake_client(**kw)
    if "rtti" in kw:
        rtti = kw["rtti"]
    patched(slots, rtti)
    ok, reason, _ = run(R.freecam_diagnose(c))
    assert not ok and needle in reason


def test_camera_freecam_raises_before_any_write_and_failure_is_cached_briefly(patched):
    from src.erebus_core.client import Client
    c, slots, rtti = _fake_client(fallbacks=["is_freecam"]); patched(slots, rtti)
    cl = Client.__new__(Client)
    cl.game_client, cl.hook_handler, cl._get_movement_update_address = c.game_client, c.hook_handler, c._get_movement_update_address
    wrote = []

    async def patch_mv(): wrote.append("movement patch")
    async def swit(*a): wrote.append("switch")
    cl._patch_movement_update, cl._switch_camera = patch_mv, swit
    with pytest.raises(FreecamIncompatible) as ei:
        run(cl.camera_freecam())
    assert "AOB" in ei.value.reason and wrote == []
    with pytest.raises(FreecamIncompatible):
        run(cl.camera_elastic())
    assert wrote == []                                           # restoring is guarded too


def test_pattern_failure_with_static_backup_is_recorded_as_fallback():
    from src.erebus_core.memory.memory_object import DynamicMemoryObject
    o = DynamicMemoryObject.__new__(DynamicMemoryObject)
    o._offset_lookup_cache, o._offset_fallbacks = {}, set()

    async def boom(*a, **k): raise PatternFailed(b"x")
    o.pattern_scan_offset = boom
    assert run(o.pattern_scan_offset_cached(b"p", 3, "is_freecam", 0x22310)) == 0x22310
    assert o._offset_fallbacks == {"is_freecam"}


# ---------------------------------------------------------------- active window follow
def test_choose_target_prefers_focus_then_last_then_first():
    a, b = object(), object()
    assert follow.choose_target([a, b], lambda c: c is b, a) is b
    assert follow.choose_target([a, b], lambda c: False, b) is b          # inside erebus: keep the last one
    assert follow.choose_target([a, b], lambda c: False, None) is a
    assert follow.choose_target([a], lambda c: False, object()) is a      # stale `last`
    assert follow.choose_target([], lambda c: False, None) is None


def test_speed_follows_focus_and_restores_previous_client():
    A = types.SimpleNamespace(process_id=1, name="A"); B = types.SimpleNamespace(process_id=2, name="B")
    originals = {1: 0, 2: 0}
    raw = 400                                                        # 5x
    mem = {1: 0, 2: 0}

    def tick(focused):
        target = follow.choose_target([A, B], lambda c: c is focused, tick.last)
        tick.last = target
        for c, want in follow.speed_plan([A, B], target, raw, originals):
            mem[c.process_id] = want
    tick.last = None
    tick(A); assert mem == {1: 400, 2: 0}
    tick(B); assert mem == {1: 0, 2: 400}                            # A back to 1.0x, B boosted at once
    tick(None); assert mem == {1: 0, 2: 400}                         # inside the tool: B stays boosted
    tick(A); assert mem == {1: 400, 2: 0}
    assert follow.speed_plan([A, B], A, raw, {1: 0}) == [(A, 400)]   # unknown original: left alone


# ---------------------------------------------------------------- targets
def _cl(label, char=""): return types.SimpleNamespace(label=label, char=char)


KEYS = lambda c: {c.label.lower(), c.char.lower()} - {""}


def test_targets_default_all_single_client_and_filter():
    a, b = _cl("P1", "Player1"), _cl("P2", "Player2")
    assert T.select_targets([a, b], {}, "questing", KEYS) == [a, b]                       # default All
    assert T.select_targets([a, b], {"questing": "all"}, "questing", KEYS) == [a, b]
    assert T.select_targets([a, b], {"questing": "Player1"}, "questing", KEYS) == [a]       # one client only
    assert T.select_targets([a, b], {"dialogue": "Player2"}, "dialogue", KEYS) == [b]       # case-insensitive
    assert T.select_targets([a, b], {"questing": "Player1"}, "dialogue", KEYS) == [a, b]    # per function
    assert T.select_targets([a, b], {"questing": "P2"}, "questing", KEYS) == [b]          # slot label works
    assert T.select_targets([a], {"questing": "Player2"}, "questing", KEYS) == [a]          # one hooked client
    assert T.select_targets([a, b], {"questing": "Gone"}, "questing", KEYS) == [a, b]     # vanished -> All
    assert T.option_key("Player1", "P1") == "Player1" and T.option_key("", "P1") == "P1"


_KEEP = []


def _app():
    app = QApplication.instance() or QApplication([]); _KEEP[:] = [app]
    app.setStyleSheet(theme.build_qss())


class _Settings:
    def __init__(self): self.d = {}
    def get_setting(self, k): return self.d.get(k)
    def set_settings(self, c): self.d.update(c)


def test_target_pill_persists_sends_backend_command_and_falls_back_to_all():
    _app()
    st, q = _Settings(), queue.Queue()
    ctl = QueueController(q, st)
    ctl._clients = [ClientInfo(1, 11, "t1", "P1", "Player1", "ok"), ClientInfo(2, 22, "t2", "P2", "Player2", "ok")]
    page = HotkeysPage(ctl, widget_tags={})
    pill = page.target_pills["questing"]
    assert [pill.itemText(i) for i in range(pill.count())] == ["All", "Player1", "Player2"] and pill.currentText() == "All"
    assert page._target_boxes["questing"].isVisibleTo(page)
    pill.setCurrentIndex(1); pill.activated.emit(1)
    cmds = [q.get_nowait() for _ in range(q.qsize())]
    assert [(c.com_type, c.data) for c in cmds if c.com_type is C.SetTarget] == [(C.SetTarget, ("questing", "Player1"))]
    assert st.d["automation_targets"] == {"questing": "Player1"}                 # persisted
    # Player1 gets unhooked: shown as All, the saved choice is kept for when it returns
    ctl._clients = [ClientInfo(2, 22, "t2", "P2", "Player2", "ok")]
    ctl.clients_changed.emit(ctl._clients)
    assert pill.currentText() == "All" and st.d["automation_targets"]["questing"] == "Player1"
    assert not page._target_boxes["questing"].isVisibleTo(page)                 # <2 clients: selector hidden


def test_all_target_functions_have_a_pill_and_follow_the_saved_choice_live():
    _app()
    ctl = MockController()
    ctl._raw[1].update(character="Player2", hook_state="ok", hook_error="")
    page = HotkeysPage(ctl, widget_tags={})
    assert set(page.target_pills) == set(T.FEATURES)
    ctl.set_target("dialogue", "Player2")
    assert page.target_pills["dialogue"].currentText() == "Player2" and page.target_pills["combat"].currentText() == "All"
    assert ctl.target_for("dialogue") == "Player2" and ctl.target_for("sigil") == "all"
