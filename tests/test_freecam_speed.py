"""Freecam speed via mouse wheel: math, activation filter, hook lifecycle, setting + i18n parity."""
import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from src import freecam_speed as fs
from src.settings_manager import DEFAULT_SETTINGS

LOC = Path(__file__).resolve().parent.parent / "locales"


def test_scale_up_down_and_clamp():
    assert fs.scale_speed(1.0, 1) == fs.FACTOR
    assert abs(fs.scale_speed(1.2, -1) - 1.0) < 1e-9
    assert fs.scale_speed(19.0, 5) == fs.SPEED_MAX
    assert fs.scale_speed(0.06, -9) == fs.SPEED_MIN > 0
    assert fs.scale_speed(float("nan"), 1) == fs.SPEED_DEFAULT * fs.FACTOR
    assert fs.scale_speed(-3, 0) == fs.SPEED_DEFAULT


def test_wheel_notches_signed():
    assert fs.wheel_notches(120 << 16) == 1.0
    assert fs.wheel_notches((-120 & 0xFFFF) << 16) == -1.0


def _speed(enabled=True, on=True, fg=True):
    seen = []
    s = fs.FreecamSpeed(enabled=lambda: enabled, freecam_on=lambda: on, wizard_foreground=lambda: fg, on_change=seen.append)
    return s, seen


def test_handle_scroll_and_reset():
    s, seen = _speed()
    assert s.handle(fs.WHEEL, 1) == fs.FACTOR
    assert s.handle(fs.WHEEL, -2) < 1.0
    assert s.handle(fs.MIDDLE) == fs.SPEED_DEFAULT and s.value == fs.SPEED_DEFAULT
    assert len(seen) == 3


def test_filter_ignores():
    for kw in ({"enabled": False}, {"on": False}, {"fg": False}):
        s, seen = _speed(**kw)
        assert s.handle(fs.WHEEL, 1) is None and s.handle(fs.MIDDLE) is None
        assert s.value == fs.SPEED_DEFAULT and not seen


class _Backend:
    inst = []

    def __init__(self):
        import threading
        self.ev, self.installed, self.removed = threading.Event(), 0, 0
        _Backend.inst.append(self)

    def install(self, cb):
        self.installed += 1
        self.cb = cb
        return True

    def pump(self):
        self.ev.wait(5)

    def quit(self):
        self.ev.set()

    def uninstall(self):
        self.removed += 1


def test_hook_lifecycle_no_duplicates():
    _Backend.inst.clear()
    got = []
    h = fs.WheelHook(lambda k, n: got.append((k, n)), _Backend)
    assert h.start() and h.start() and h.running
    assert len(_Backend.inst) == 1 and _Backend.inst[0].installed == 1
    _Backend.inst[0].cb(fs.WHEEL, 1.0)
    assert got == [(fs.WHEEL, 1.0)]
    h.stop(); h.stop()
    assert not h.running and _Backend.inst[0].removed == 1
    assert h.start() and len(_Backend.inst) == 2          # restart works
    h.stop()
    assert _Backend.inst[1].removed == 1


def test_hook_install_failure():
    class Bad(_Backend):
        def install(self, cb):
            return False
    h = fs.WheelHook(lambda *_: None, Bad)
    assert not h.start() and not h.running


def test_write_speed_noop_without_offset():
    import asyncio
    assert fs.SPEED_OFFSET is None
    assert asyncio.run(fs.write_speed(object(), 2.0)) is False


def test_setting_default_and_i18n_parity():
    assert DEFAULT_SETTINGS[fs.SETTING_KEY] is True
    en, it = (json.loads((LOC / f"{c}.json").read_text(encoding="utf-8")) for c in ("en", "it"))
    assert set(en) == set(it)
    for k in ("lang.setting_freecam_scroll_speed", "controls.freecam_speed", "controls.freecam_speed_tip"):
        assert k in en and k in it and it[k] != en[k]


# ---------------------------------------------------------------- software-delta backend
def test_backend_selection_default_is_software_delta():
    assert fs.SPEED_OFFSET is None and fs.active_backend() == fs.BACKEND_DELTA


def test_delta_acceleration_slowdown_and_reset():
    sc = fs.DeltaScaler()
    assert sc.step((0, 0, 0), 2.0) is None                       # first sample only primes prev
    new = sc.step((10, 0, 0), 2.0)                               # game moved +10 -> we add +10 (x2)
    assert new == (20.0, 0.0, 0.0) and sc.prev == new
    # next tick the game moves another +10 from the written position
    assert sc.step((30, 0, 0), 2.0) == (40.0, 0.0, 0.0)
    sc.reset()
    sc.step((0, 0, 0), 0.5)
    assert sc.step((10, 0, 0), 0.5) == (5.0, 0.0, 0.0)           # slow-down: 10 + 10*(0.5-1)
    sc.step((0, 0, 0), 1.0)
    assert sc.step((10, 0, 0), 1.0) is None                      # 1.0x: never writes


def test_delta_ignores_idle_and_teleport_spikes():
    sc = fs.DeltaScaler(threshold=100)
    sc.step((0, 0, 0), 3.0)
    assert sc.step((0, 0, 0), 3.0) is None                       # no movement
    assert sc.step((5000, 0, 0), 3.0) is None                    # teleport / first frame: resync only
    assert sc.prev == (5000.0, 0.0, 0.0)
    assert sc.step((5010, 0, 0), 3.0) == (5030.0, 0.0, 0.0)      # normal movement resumes from the new spot


def test_delta_loop_writes_only_when_on_and_not_1x():
    import asyncio
    from types import SimpleNamespace as NS

    class Cam:
        def __init__(self):
            self.p, self.writes = NS(x=0.0, y=0.0, z=0.0), []

        async def position(self):
            self.p = NS(x=self.p.x + 10.0, y=self.p.y, z=self.p.z)           # the game moves +10 / tick
            return self.p

        async def write_position(self, xyz):
            self.writes.append((xyz.x, xyz.y, xyz.z))
            self.p = NS(x=xyz.x, y=xyz.y, z=xyz.z)

    cam = Cam()
    client = NS(game_client=NS(free_camera_controller=lambda: _coro(cam)))

    async def _coro(v):
        return v

    state = {"on": False, "mult": 2.0, "ticks": 0}

    async def fake_sleep(_):
        state["ticks"] += 1
        if state["ticks"] == 3:
            state["on"] = True
        if state["ticks"] == 8:
            state["mult"] = 1.0
        if state["ticks"] >= 12:
            raise asyncio.CancelledError
        await asyncio.sleep(0)

    async def run():
        try:
            await fs.run_software_delta(lambda: client, lambda: state["mult"], lambda: state["on"], sleep=fake_sleep)
        except asyncio.CancelledError:
            pass

    asyncio.run(run())
    assert cam.writes, "software-delta never wrote"
    assert all(w[0] > 0 for w in cam.writes) and len(cam.writes) <= 5       # nothing before ON, nothing at 1.0x


def test_delta_loop_survives_errors_and_cancels_cleanly():
    import asyncio

    class Boom:
        game_client = None                                       # -> AttributeError inside the tick

    n = {"i": 0}

    async def fake_sleep(_):
        n["i"] += 1
        if n["i"] > 5:
            raise asyncio.CancelledError
        await asyncio.sleep(0)

    async def run():
        try:
            await fs.run_software_delta(lambda: Boom(), lambda: 2.0, lambda: True, sleep=fake_sleep)
        except asyncio.CancelledError:
            pass

    asyncio.run(run())
    assert n["i"] > 5                                            # kept ticking after errors


def test_change_is_logged_as_multiplier_arrow(capsys):
    from loguru import logger
    msgs = []
    sid = logger.add(lambda m: msgs.append(str(m)), level="INFO")
    try:
        s, _ = _speed()
        s.handle(fs.WHEEL, 2)
    finally:
        logger.remove(sid)
    assert any("1.00x -> 1.44x" in m for m in msgs)


def test_wiring_in_backend_source():
    src = (Path(__file__).resolve().parent.parent / "erebus.py").read_text(encoding="utf-8")
    assert "_fcs.run_software_delta(" in src and "_wheel_sync()" in src and "_wheel_hook.stop()" in src
