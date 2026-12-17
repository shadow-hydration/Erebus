"""Speedhack on several clients: All (default) / Active / single target, late-hooked clients, game-side resets,
original (mount) speed preserved and never replaced by 0 or by the speedhacked value."""
import asyncio
import types

from src import targets as tgt
from src.speed_state import SpeedState, speed_targets

run = asyncio.run


class Obj:
    def __init__(self, v): self.v, self.fail = v, False
    async def speed_multiplier(self):
        if self.fail: raise RuntimeError("MemoryReadError")
        return self.v
    async def write_speed_multiplier(self, x): self.v = x


class C:
    def __init__(self, pid, v, name=""):
        self.process_id, self.client_object, self.title = pid, Obj(v), name or f"c{pid}"


def keys(c): return {c.title.lower()}


def test_default_is_all_and_includes_late_client():
    a, b = C(1, 0), C(2, 40)
    st, clients = SpeedState(), [a]
    run(st.tick(clients, speed_targets(clients, None, a, keys), 600))
    clients.append(b)                                      # hooked after activation
    run(st.tick(clients, speed_targets(clients, "all", a, keys), 600))
    assert a.client_object.v == 600 and b.client_object.v == 600
    assert st.originals == {1: 0, 2: 40}


def test_reapply_after_game_reset_and_mount_kept_as_original():
    a = C(1, 0)
    st = SpeedState()
    run(st.tick([a], [a], 600)); assert a.client_object.v == 600
    a.client_object.v = 40                                 # zone change / mount: game rewrote its own speed
    run(st.tick([a], [a], 600))
    assert a.client_object.v == 600 and st.originals[1] == 40
    run(st.restore_all([a]))
    assert a.client_object.v == 40                         # mount bonus kept, never 0 or 600


def test_off_never_writes_zero_or_hack_when_original_unknown():
    a = C(1, 0)
    st = SpeedState()
    st.written[1] = {600}; a.client_object.v = 600         # original never captured validly
    run(st.restore_all([a]))
    assert a.client_object.v == 600                        # nothing safe to write: left alone, not 0
    b = C(2, 40); st2 = SpeedState()
    run(st2.restore_all([b]))
    assert b.client_object.v == 40                         # value not ours: untouched


def test_failed_read_never_becomes_original():
    a = C(1, 40); st = SpeedState()
    run(st.capture(a)); assert st.originals == {1: 40}
    a.client_object.fail = True
    run(st.capture(a)); errs = []
    run(st.tick([a], [a], 600, on_error=lambda c, e: errs.append(e)))
    assert st.originals == {1: 40} and errs
    st.observe(1, None); st.observe(1, 100000)
    assert st.originals == {1: 40}


def test_hot_switch_between_all_active_single():
    a, b = C(1, 0, "alpha"), C(2, 40, "beta")
    clients, st = [a, b], SpeedState()
    run(st.tick(clients, speed_targets(clients, "all", a, keys), 600))
    assert (a.client_object.v, b.client_object.v) == (600, 600)
    run(st.tick(clients, speed_targets(clients, "active", b, keys), 600))     # focus on b
    assert (a.client_object.v, b.client_object.v) == (0, 600)
    run(st.tick(clients, speed_targets(clients, "active", a, keys), 600))     # focus moves to a
    assert (a.client_object.v, b.client_object.v) == (600, 40)                # b gets its mount speed back
    run(st.tick(clients, speed_targets(clients, "beta", a, keys), 600))       # single client
    assert (a.client_object.v, b.client_object.v) == (0, 600)
    run(st.tick(clients, speed_targets(clients, "gone", a, keys), 600))       # vanished key -> all
    assert (a.client_object.v, b.client_object.v) == (600, 600)


def test_unready_client_is_skipped():
    a, b = C(1, 0), C(2, 0)
    async def ready(c): return c is a
    run(SpeedState().tick([a, b], [a, b], 600, ready=ready))
    assert (a.client_object.v, b.client_object.v) == (600, 0)


def test_speedhack_has_target_pill_and_default_all():
    assert "speedhack" in tgt.FEATURES and tgt.ACTION_FEATURE["toggle_speed"] == "speedhack"
    assert tgt.select_targets([1, 2], {}, "speedhack", lambda c: set()) == [1, 2]


def test_foreground_matching_uses_window_handle_for_every_client():
    from src import follow
    a = types.SimpleNamespace(window_handle=10); b = types.SimpleNamespace(window_handle=20)
    for fg, want in ((10, a), (20, b)):
        assert follow.choose_target([a, b], lambda c: c.window_handle == fg, a) is want
