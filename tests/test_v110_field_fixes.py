"""Regressions from the v1.1.0 live test on two Wizard101 IT clients (Erebus-1 / Erebus-2):

1. Radar stuck on "Waiting for a hooked client..."        -> backend events dropped by the GUI pump
2. Engine Health stuck on "Checking..."                    -> no reply / no timeout path
3. Kill Calculator `Pips: 0`, Damage vs Kill calculator    -> deprecated rank() read, two different models; round counter
4. Clipped Camera column, Sync Bar not findable            -> responsive layout audit
5. entity_collision fallback in the exe                    -> kinif never built, katsuba submodules invisible to PyInstaller
6. HookNotActive log spam + event-loop stalls at hook time -> reads before hooks, regex scans holding the GIL
7. Contradictory [WARN] build match rows                   -> build-profile offsets not counted as AOB"""
import asyncio
import math
import os
import queue
import struct
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

ROOT = Path(__file__).resolve().parent.parent
_KEEP = []


def _app():
    from PyQt6.QtWidgets import QApplication
    from src.ui import theme
    app = QApplication.instance() or QApplication([])
    _KEEP[:] = [app]
    app.setStyleSheet(theme.build_qss())
    return app


def _settings():
    return type("S", (), {"get_setting": lambda s, k: None, "set_settings": lambda s, d: None})()


# ===================================================================== 1. radar / GUI pump
def test_every_ui_event_reaches_the_controller_through_the_pump():
    from src.gui.commands import GUICommandType
    from src.ui.controller import UI_EVENTS
    for name in UI_EVENTS:
        assert name in GUICommandType.__members__, name
    src = (ROOT / "src" / "gui" / "main.py").read_text(encoding="utf-8")
    assert "UI_EVENTS" in src and "case ev if ev in _ui_events" in src       # one list, no hand-kept duplicate


@pytest.mark.parametrize("kind,signal", [("RadarSnapshot", "radar_changed"), ("EngineHealth", "engine_health_changed"),
                                         ("SyncStatus", "sync_status"), ("RadarAction", "radar_action"),
                                         ("ZonePOIs", "zone_pois_changed"), ("QuestProgress", "quest_progress_changed"),
                                         ("DuelRoster", "roster_changed"), ("TravelStatus", "travel_status")])
def test_queue_controller_emits_each_ui_event(kind, signal):
    from src.gui.commands import GUICommand, GUICommandType
    from src.ui.controller import UI_EVENTS, QueueController
    _app()
    assert kind in UI_EVENTS
    ctl = QueueController(queue.Queue(), _settings())
    got = []
    getattr(ctl, signal).connect(got.append)
    ctl.on_backend(GUICommand(GUICommandType[kind], {"ok": True, "code": "x"}))
    assert got and got[0]["code"] == "x"


def _snap():
    return {"ok": True, "zone": "Ahmarra/Interiors/AH_Z00I06_TrooperTransport",
            "player": {"id": "me", "name": "Ana Testwizard", "category": "player", "x": -198.186, "y": 354.114,
                       "z": 2.199, "yaw": 1.2},
            "allies": [{"id": "a1", "name": "Leo Sampleshield", "category": "ally", "x": -150, "y": 300, "z": 0}],
            "entities": [{"id": "e1", "name": "Soldato Tartaruga", "category": "mob", "x": 10, "y": 20, "z": 0},
                         {"id": "e2", "name": "Trooper", "category": "npc", "x": 40, "y": -20, "z": 0}]}


def test_radar_page_leaves_waiting_when_a_snapshot_arrives_through_the_queue():
    from src.gui.commands import GUICommand, GUICommandType
    from src.ui.controller import QueueController
    from src.ui.pages.radar import RadarPage
    _app()
    ctl = QueueController(queue.Queue(), _settings())
    page = RadarPage(ctl)
    assert page.canvas.player is None                                  # "Waiting for a hooked client..."
    ctl.on_backend(GUICommand(GUICommandType.RadarSnapshot, _snap()))
    assert page.canvas.player is not None and page.canvas.player.name == "Ana Testwizard"
    assert page.table.rowCount() >= 2                                  # ENTITY SCANNER filled


def test_radar_yaw_uses_the_it_resolved_orientation():
    from src.backend_services import ShellServices

    class Ori:
        yaw = 1.25

    class Body:
        def __init__(self, ori=None, yaw=0.5, fail=False): self._ori, self._yaw, self._fail = ori, yaw, fail
        async def orientation(self):
            if self._fail:
                raise RuntimeError("unreadable")
            return self._ori
        async def yaw(self): return self._yaw

    class C:
        def __init__(self, body): self.body = body

    run = lambda c: asyncio.run(ShellServices._body_yaw(c))
    assert run(C(Body(Ori()))) == pytest.approx(1.25)
    assert run(C(Body(fail=True, yaw=0.5))) == pytest.approx(0.5)      # fixed-offset fallback
    bad = Ori(); bad.yaw = float("nan")
    assert run(C(Body(bad, yaw=float("inf")))) == 0.0                  # never NaN on the canvas


# ===================================================================== 2. engine health
def test_engine_health_panel_watchdog_never_stays_on_checking():
    from src.ui.controller import MockController
    from src.ui.widgets.engine_health import EngineHealthPanel
    from src.i18n import t
    _app()

    class Silent(MockController):
        def request_engine_health(self): self.log.append(("engine_health",))     # backend never answers

    ctl = Silent()
    p = EngineHealthPanel(ctl, watchdog_ms=50)
    assert p.copy_btn.isEnabled() and p.report                         # copyable before the first check
    p.run()
    assert p.running and p.overall.text() == str(t("health.running")) and not p.check_btn.isEnabled()
    p._on_watchdog()
    assert not p.running and p.check_btn.isEnabled() and p.copy_btn.isEnabled()
    assert p.overall.text() != str(t("health.running")) and p.report.startswith("Erebus engine health")

    class Broken(MockController):
        def request_engine_health(self): raise RuntimeError("queue closed")
    p2 = EngineHealthPanel(Broken())
    p2.run()
    assert not p2.running and p2.check_btn.isEnabled() and "queue closed" in p2.overall.text()


def test_backend_engine_health_times_out_with_partial_rows():
    from src.backend_services import ShellServices
    from src.gui.commands import GUICommandType as T
    out = []
    s = ShellServices.__new__(ShellServices)
    s._get_target = lambda: type("C", (), {"title": "Erebus-1", "process_id": 14512})()
    s._to_gui = lambda t, d: out.append((t, d))
    s._on_bot_event = lambda *a: None
    s.HEALTH_BUDGET_S = 0.05

    async def hang(c, partial, label):
        partial.append({"name": "build match DuelManager global", "status": "OK", "address": 0, "rva": 0,
                        "value": "", "detail": ""})
        await asyncio.sleep(10)
    s._engine_health = hang
    t0 = time.monotonic()
    asyncio.run(s.engine_health())
    assert time.monotonic() - t0 < 5
    assert len(out) == 1                                              # exactly one reply
    kind, d = out[0]
    assert kind is T.EngineHealth and d["ok"] is False and d["code"] == "timeout"
    assert len(d["tiles"]) == 5 and "DuelManager" in d["report"]


# ===================================================================== 3. pips / calculators / round
class _Rank:
    def __init__(self, regular, ice=0, xpip=False): self.r, self.ice, self.x = regular, ice, xpip
    async def spell_rank(self): return self.r
    async def ice_pips(self): return self.ice
    async def is_xpip_spell(self): return self.x


def test_hand_card_pips_read_from_pip_cost_not_the_deprecated_rank():
    from src import duel_roster as DR
    from src.erebus_core.memory.memory_objects.spell import RankStruct

    class FrostGiant:                         # what the real Spell exposes on the IT client
        async def pip_cost(self): return _Rank(5)
        async def rank(self): return RankStruct(0, 0)                 # v1.1.0 read this -> `Pips: 0`

    class FromTemplate:
        async def pip_cost(self): return None
        async def rank(self): return RankStruct(0, 0)

    class Tpl:
        async def spell_rank(self): return _Rank(3, ice=1)

    class LegacyOnly:
        async def rank(self): return RankStruct(4, 0)

    class XPip:
        async def pip_cost(self): return _Rank(0, xpip=True)

    class Garbage:
        async def pip_cost(self): return _Rank(200)

    run = asyncio.run
    assert run(DR.spell_pips(FrostGiant())) == (5, False)
    assert run(DR.spell_pips(FromTemplate(), Tpl())) == (4, False)    # regular + school pips
    assert run(DR.spell_pips(LegacyOnly())) == (4, False)
    assert run(DR.spell_pips(XPip())) == (0, True)
    assert run(DR.spell_pips(Garbage())) == (0, False)                # implausible -> not shown as a cost
    assert run(DR.spell_pips(object())) == (0, False)


def _duel_roster():
    caster = {"name": "Leo", "local": True, "dead": False, "school": "Ice", "pips": 7, "power": 0, "hp": 4000,
             "calc": {"damage": {"Ice": 147}, "pierce": {"Ice": 21}, "crit": {"Ice": 606}, "resist": {}, "block": {},
                      "mods": []},
             "spells": [{"name": "Frost Giant", "pips": 7, "effects": [{"school": "Ice", "min": 865, "max": None}]},
                        {"name": "Ice Beetle", "pips": 1, "effects": [{"school": "Ice", "min": 75, "max": None}]}]}
    turtle = {"name": "Soldato Tartaruga", "hp": 6725, "dead": False, "school": "Storm",
              "calc": {"resist": {"Ice": 0}, "block": {"Ice": 0}, "mods": []}}
    return {"round": 3, "allies": [caster], "enemies": [turtle]}


def test_damage_calculator_matches_the_kill_calculator_row():
    from src import combat_calc as CC
    roster = _duel_roster()
    row = CC.kill_table(roster, "enemies", 0)["rows"][0]
    est = CC.calculator_estimate(roster, "allies", 0, "enemies", 0)
    assert est["source"] == "hand" and est["spell"] == row["spell"] == "Frost Giant"
    for k in ("min_damage", "max_damage", "crit_min", "crit_max", "pips"):
        assert est[k] == row[k], k
    assert est["pips"] == 7
    base = CC.calculator_estimate(roster, "allies", 0, "enemies", 0, base=865)
    assert base["source"] == "base" and base["min_damage"] == row["min_damage"]   # same base -> same number
    assert CC.calculator_estimate(roster, "allies", 3, "enemies", 0) is None
    assert CC.calculator_estimate({"allies": [{"name": "remote"}], "enemies": roster["enemies"]},
                                  "allies", 0, "enemies", 0) is None             # no calc data: backend readout


def test_stats_page_readout_uses_the_roster_model():
    from src import combat_calc as CC
    from src.ui.controller import MockController
    from src.ui.pages.stats import StatsPage
    _app()
    page = StatsPage(MockController(), widget_tags={})
    roster = _duel_roster()
    page._on_roster(roster)
    row = CC.kill_table(roster, "enemies", 0)["rows"][0]
    est = page.calc_estimate()
    assert est is not None and est["min_damage"] == row["min_damage"]
    assert f"{row['min_damage']:,}" in page.readout.text()
    page.crit.setChecked(True)
    page.update_damage_readout()
    assert f"{row['crit_min']:,}" in page.readout.text()


def test_round_counter_monotonic_and_shift_aware():
    from src import duel_roster as DR
    tr = DR.RoundTracker()
    assert [tr.update(v) for v in (1, 2, 0, 3, 2, 99999, 4)] == [1, 2, 2, 3, 3, 3, 4]
    assert tr.update(1) == 1                                          # a new duel starts again at 1
    tr.reset()
    assert tr.value == 0

    class Duel:
        def __init__(self, v): self.v = v
        async def round_num(self): return self.v

    class C:
        def __init__(self, v): self.duel = Duel(v)

    DR.ROUNDS.reset()
    assert asyncio.run(DR.duel_round(C(5))) == 5
    assert asyncio.run(DR.duel_round(C(0))) == 5                      # unreadable poll keeps the last good value
    assert asyncio.run(DR.duel_round(C(6))) == 6
    assert asyncio.run(DR.duel_round(object())) == 0
    DR.ROUNDS.reset()


def test_round_read_at_the_it_shift(monkeypatch):
    from src import duel_roster as DR
    from src.erebus_core.memory import resolve

    async def shifted(duel, default=80):
        return 96                                                     # IT: participant vector 16 bytes later

    monkeypatch.setattr(resolve, "participant_offset", shifted)

    class Duel:
        async def round_num(self): return 0x7FFF0000                  # the US offset reads garbage on IT
        async def read_value_from_offset(self, off, prim):
            return 3 if off == DR.ROUND_OFFSET + 16 else 0

    class C:
        duel = Duel()
    assert asyncio.run(DR.read_round(C())) == 3


# ===================================================================== 4. responsive layout + sync bar
def test_responsive_columns_count():
    from src.ui.widgets.common import ResponsiveColumns
    from PyQt6.QtWidgets import QLabel
    _app()
    rc = ResponsiveColumns([QLabel("a"), QLabel("b"), QLabel("c")], min_col=280, spacing=14)
    assert rc.columns_for(1200) == 3 and rc.columns_for(600) == 2 and rc.columns_for(300) == 1
    rc2 = ResponsiveColumns([QLabel("a"), QLabel("b"), QLabel("c")], min_col=280, max_cols=2)
    assert rc2.columns_for(2000) == 2


def test_sync_bar_locked_with_one_client_unlocked_with_two():
    from src.ui.controller import MockController
    from src.ui.widgets.sync_bar import SyncBar
    from src.i18n import t
    _app()
    ctl = MockController()                    # one "ok" client + one "failed"
    bar = SyncBar(ctl)
    assert bar.objectName() == "SyncBar"
    assert not bar.follow_btn.isEnabled() and bar.stop_btn.isEnabled()
    assert bar.status.text() == str(t("sync.need_two", n=1))
    ctl._set(0x3C4D, hook_state="ok")
    assert bar.follow_btn.isEnabled() and bar.teleport_btn.isEnabled()
    assert bar.status.text() == str(t("sync.ready", n=2))


def test_workspace_mounts_the_sync_bar_first():
    from src.ui.controller import MockController
    from src.ui.pages.workspace import WorkspacePage
    from src.ui.widgets.sync_bar import SyncBar
    _app()
    page = WorkspacePage(MockController())
    from PyQt6.QtWidgets import QLabel
    items = [page.root.itemAt(i) for i in range(page.root.count())]
    widgets = [it.widget() for it in items if it.widget() is not None]
    first = next(w for w in widgets if not isinstance(w, QLabel))        # right under the page title / subtitle
    assert isinstance(first, SyncBar) and page.layout_keys()["sync_bar"] is first


@pytest.mark.parametrize("lang", ["en", "it"])
@pytest.mark.parametrize("size", [(1024, 680), (1100, 700), (1280, 720)])
def test_native_pages_have_no_clipping_at_compact_sizes(lang, size):
    from src import i18n
    from src.ui import layout_audit as LA
    from src.ui.controller import MockController
    from src.ui.window import MainWindow
    app = _app()
    if not LA.ensure_real_fonts():
        pytest.skip("no fonts available for the offscreen platform")
    i18n.set_language(lang)
    try:
        w = MainWindow(MockController())
        w.show()
        w.resize(*size)
        problems = []
        for key, page in w._pages.items():
            w.show_page(key)
            for _ in range(3):
                app.processEvents()
            problems += LA.audit(page, LA.key_widgets(page), f"{lang} {size[0]}x{size[1]} {key}")
        cam = w._pages.get("camera")
        if cam is not None:
            w.show_page("camera")
            app.processEvents()
            assert cam.orbit_card.width() > 0 and "combat_orbit_cam" in LA.key_widgets(cam)
        assert problems == []
    finally:
        i18n.set_language("en")


def test_layout_audit_flags_a_clipped_card():
    from PyQt6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QWidget
    from src.ui import layout_audit as LA
    app = _app()
    outer = QWidget()                                                 # a child page: not clamped like a window
    outer.resize(800, 300)
    root = QWidget(outer)
    lay = QHBoxLayout(root)
    card = QFrame(); card.setObjectName("Group"); card.setFixedWidth(900)
    lay.addWidget(card)
    btn = QPushButton("Arena overview", card)
    root.setGeometry(0, 0, 400, 200)
    outer.show()
    app.processEvents()
    assert any("Group" in p or "minimum width" in p for p in LA.audit(root, {"orbit": card}))
    assert any("missing" in p for p in LA.audit(root, {"gone": None}))
    outer.close()


# ===================================================================== 5. precise collision stack
def _nif(blocks: list[tuple[bytes, bytes]]) -> bytes:
    """Minimal Gamebryo 20.x file: header line, block types / sizes, empty string + group tables, blocks."""
    types = []
    for name, _b in blocks:
        if name not in types:
            types.append(name)
    out = b"Gamebryo File Format, Version 20.6.0.0\n" + struct.pack("<IBII", 0x14060000, 1, 0, len(blocks))
    out += struct.pack("<H", len(types)) + b"".join(struct.pack("<I", len(n)) + n for n in types)
    out += b"".join(struct.pack("<H", types.index(n)) for n, _b in blocks)
    out += b"".join(struct.pack("<I", len(b)) for _n, b in blocks)
    out += struct.pack("<II", 0, 0) + struct.pack("<I", 0)
    return out + b"".join(b for _n, b in blocks)


def test_python_nif_reader_matches_the_kinif_layout():
    from src.erebus_core.file_readers.nif import NifError, geometry_vertices
    verts = [(1.0, 2.0, 3.0), (-50.0, 10.5, 0.0), (300.0, -2.0, 7.25)]
    tri = struct.pack("<iHBBB", 0, len(verts), 0, 0, 1) + b"".join(struct.pack("<3f", *v) for v in verts)
    positions = [(100.0, 0.0, 0.0), (0.0, 200.0, 0.0)]
    normals = [(1.0, 0.0, 0.0), (0.0, 1.0, 0.0)]

    def stream(vs, half=False):
        fmt = (3 << 16) | ((2 if half else 4) << 8)
        data = b"".join(struct.pack("<3e" if half else "<3f", *v) for v in vs)
        return struct.pack("<IIII", len(data), 0, 0, 1) + struct.pack("<I", fmt) + data

    nif = _nif([(b"NiNode", b"\x00" * 12), (b"NiTriShapeData", tri),
                (b"NiDataStream\x011\x012", stream(positions)), (b"NiDataStream\x011\x012", stream(normals)),
                (b"NiDataStream\x012\x012", stream(positions)),                     # usage 2: not vertex data
                (b"NiDataStream\x011\x012", stream([(64.0, 32.0, 0.5)], half=True))])
    got = geometry_vertices(nif)
    assert got == verts + positions + [(64.0, 32.0, 0.5)]                           # normals (unit) skipped
    with pytest.raises(NifError):
        geometry_vertices(b"no header")
    with pytest.raises(NifError):
        geometry_vertices(nif[:-30])
    assert issubclass(NifError, ValueError)


def test_entity_collision_precise_stack_importable_without_kinif():
    from src import entity_collision as EC
    cap = EC.capability()
    assert cap["nif"] in ("kinif", "python")
    import importlib.util
    if importlib.util.find_spec("katsuba") and importlib.util.find_spec("wiztype"):
        assert cap["precise"], cap["error"]                           # v1.1.0: always False (kinif missing)


def test_spec_bundles_the_precise_collision_packages():
    spec = (ROOT / "erebus.spec").read_text(encoding="utf-8")
    for needle in ("'katsuba'", "'katsuba.katsuba'", "collect_submodules('wiztype')", "collect_submodules('memobj')",
                   "PRECISE_COLLISION_PKGS"):
        assert needle in spec, needle
    erebus = (ROOT / "erebus.py").read_text(encoding="utf-8")
    assert "[smoke] entity_collision" in erebus                       # the exe smoke test logs the capability


# ===================================================================== 6. hook race + loop stalls
def test_zone_and_quest_reads_wait_for_hooks_without_error_logs(monkeypatch):
    from src import backend_services as BS
    from src.erebus_core.errors import HookNotActive
    from src.gui.commands import GUICommandType as T
    monkeypatch.setattr(BS, "READY_DELAY_S", 0.0)

    class Hooking:                                                    # client whose hooks never come up in time
        title = "Erebus-2"
        async def zone_name(self): raise HookNotActive("Client")
        async def quest_id(self): raise HookNotActive("Quest")

    out, logs = [], []
    s = BS.ShellServices.__new__(BS.ShellServices)
    s._get_target = lambda: Hooking()
    s._to_gui = lambda t, d: out.append((t, d))
    s._on_bot_event = lambda kind, payload: logs.append(payload)
    asyncio.run(s.zone_pois())
    asyncio.run(s.quest_progress())
    assert [(k, d["code"]) for k, d in out] == [(T.ZonePOIs, "not_ready"), (T.QuestProgress, "not_ready")]
    assert not [p for p in logs if p.get("level") == "error"]         # no "read failed: HookNotActive" spam


def test_when_hooked_retries_until_ready_and_passes_real_errors():
    from src import backend_services as BS
    from src.erebus_core.errors import HookNotActive
    calls = []

    async def read():
        calls.append(1)
        if len(calls) < 3:
            raise HookNotActive("Client")
        return "Ahmarra"
    assert asyncio.run(BS.when_hooked(read, attempts=5, delay=0)) == "Ahmarra" and len(calls) == 3

    async def boom():
        raise ValueError("real error")
    with pytest.raises(ValueError):
        asyncio.run(BS.when_hooked(boom, attempts=5, delay=0))


def test_chunked_scan_same_hits_as_single_pass():
    import random
    import re
    from src.erebus_core.scanner import compile_pattern, find_all, iter_match_starts
    rnd = random.Random(7)
    sig = b"\x48\x8b\x05\x11\x22\x33\x44\x48\x85\xc0"
    data = bytearray(rnd.randbytes(3 << 20))
    for pos in (0, 20, (1 << 20) - 4, 1 << 20, (2 << 20) - 9, len(data) - len(sig)):    # across chunk borders
        data[pos:pos + len(sig)] = sig
    data = bytes(data)
    for pat in (rb"\x48\x8b\x05....\x48\x85\xc0", "48 8B 05 ?? ?? ?? ?? 48 85 C0", rb"\x48\x8b."):
        rx = compile_pattern(pat)
        assert list(iter_match_starts(rx, data)) == [m.start() for m in rx.finditer(data)]
    assert find_all(data, rb"\x48\x8b\x05....\x48\x85\xc0", base=0x1000)[0] == 0x1000
    small = list(iter_match_starts(re.compile(rb"ab"), b"abab" * 10, chunk=3, overlap=2))
    assert small == list(range(0, 40, 2))


def test_scan_in_executor_does_not_freeze_the_event_loop():
    """A 64 MiB scan in an executor used to hold the GIL for the whole finditer (event loop frozen ~0.4-0.7 s per
    scan, 2-3 s with two clients hooking). In windows the loop keeps ticking."""
    from src.erebus_core.scanner import compile_pattern, iter_match_starts
    buf = bytes(range(256)) * (1 << 18)                                # 64 MiB, no hit
    rx = compile_pattern(rb".\x8b..\x48\x85\xc0\x74.\x48\x8b..\xff\x90....")

    async def run():
        stamps = []
        done = asyncio.Event()

        async def ticker():
            while not done.is_set():
                stamps.append(time.perf_counter())
                await asyncio.sleep(0.005)
        tk = asyncio.create_task(ticker())
        await asyncio.sleep(0.03)
        t0 = time.perf_counter()
        await asyncio.get_running_loop().run_in_executor(None, lambda: list(iter_match_starts(rx, buf)))
        t1 = time.perf_counter()
        done.set()
        await tk
        s = [t0] + [x for x in stamps if t0 <= x <= t1] + [t1]
        return t1 - t0, max(b - a for a, b in zip(s, s[1:]))
    dur, gap = asyncio.run(run())
    if dur < 0.1:
        pytest.skip("scan too fast on this machine to measure")
    assert gap < max(0.15, dur / 3)


# ===================================================================== 7. build match report
def test_build_match_and_camera_rows_agree_on_profile_offsets():
    from src.re_studio.readers import classify_offset
    for name in ("elastic_camera_controller", "free_camera_controller", "selected_camera_controller",
                 "root_client_object"):
        level, how, note = classify_offset(name, 0x222D0, "profile", (), {})
        assert level == "OK" and "AOB" in how and not note                 # v1.1.0: WARN "static US fallback"
    assert classify_offset("is_freecam", 0x22318, "IT AOB", ())[0:2] == ("OK", "IT AOB")
    assert classify_offset("is_freecam", 0x22318, "fallback", {"is_freecam"}, {"is_freecam": 0x22318})[:2] == \
        ("OK", "RTTI scan")
    level, how, note = classify_offset("free_camera_controller", 0x222E0, "fallback", {"free_camera_controller"}, {})
    assert level == "WARN" and "fallback" in how and note
    assert classify_offset("x", None, None)[0] == "WARN"


def test_build_match_rows_with_fake_it_client(monkeypatch):
    from src.re_studio import readers

    class GC:
        _offset_lookup_cache = {"elastic_camera_controller": 0x222D0, "free_camera_controller": 0x222E0,
                                "selected_camera_controller": 0x22300, "is_freecam": 0x22318,
                                "root_client_object": 0x21300}
        _offset_sources = {k: "profile" for k in _offset_lookup_cache}
        _offset_fallbacks = set()

        def __getattr__(self, name):
            async def f(): return GC._offset_lookup_cache.get(name, 0)
            return f
        async def set_camera_vfn_offset(self): return 0x498

    class Duel:
        async def _manager_address(self): return 0

    class C:
        game_client = GC()
        duel = Duel()
        hook_handler = None

    rows = asyncio.run(readers.build_match_rows(C()))
    cam = [r for r in rows if r["name"].startswith("build match") and "Duel" not in r["name"]]
    assert cam and all(r["status"] == "OK" for r in cam), [(r["name"], r["status"]) for r in cam]
    assert not any("static US fallback" in str(r.get("detail", "")) for r in rows)


def test_katsuba_07_values_and_serializer_state():
    from src import entity_collision as EC
    v = EC._vec3({"x": 1.5, "y": -2.0, "z": 3.25})                     # katsuba >= 0.7 Vector3D
    assert (v.x, v.y, v.z) == (1.5, -2.0, 3.25)
    old = type("V", (), {"x": 4.0, "y": 5.0, "z": 6.0})()               # katsuba <= 0.6 attribute object
    assert tuple(EC._vec3(old)) == (4.0, 5.0, 6.0)

    class Ser:
        flags = 0

    class Arc:                                                         # 0.7 Archive: a BINd file leaves STATEFUL on
        def deserialize(self, path, ser):
            ser.flags |= 1
            if path == "bad":
                raise RuntimeError("corrupt")
            return {"ok": path}
    s = Ser()
    assert EC._deserialize(Arc(), "TemplateManifest.xml", s) == {"ok": "TemplateManifest.xml"} and s.flags == 0
    with pytest.raises(RuntimeError):
        EC._deserialize(Arc(), "bad", s)
    assert s.flags == 0
    if EC._PRECISE_AVAILABLE:
        assert isinstance([], EC.LazyList) or EC.LazyList.__name__ == "LazyList"
