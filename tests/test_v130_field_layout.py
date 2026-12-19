"""v1.3.0 field fixes from the real screenshots: compact layout (Launcher / Scripts / telemetry strip), clear quest
counters + interior name in the top bar, Combat Cam following every cast (Fluid orbit included) with readable signal
diagnostics, and the 4 multibox scripts in Documents\\Script. Pure logic + offscreen Qt; never touches a real client."""
import asyncio
import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from src import combat_cam as CC
from src import combat_cast as CK
from src import quest_counts as QC

ROOT = Path(__file__).resolve().parents[1]
_KEEP = []


def _app():
    from PyQt6.QtWidgets import QApplication
    from src.ui import theme
    app = QApplication.instance() or QApplication([])
    if app not in _KEEP:
        _KEEP.append(app)
    app.setStyleSheet(theme.build_qss())
    return app


def _locales():
    en = json.loads((ROOT / "locales" / "en.json").read_text(encoding="utf-8"))
    it = json.loads((ROOT / "locales" / "it.json").read_text(encoding="utf-8"))
    return en, it


# ===================================================================== 1. Scripts page: texts, count, layout
def row(name, origin, valid=True):
    return {"path": f"C:/x/{name}", "name": name, "kind": "Bot Script (ShadowLang)", "origin": origin, "valid": valid,
            "status": "OK" if valid else "line 2", "error": None if valid else "boom", "error_line": None if valid else 2,
            "mtime": 1_700_000_000.0, "preview": ["###shadow_expertmode", "setvar A = True", "loop {", "    sleep 1",
                                                  "    log x", "}"]}


def test_banner_counts_the_rows_shown_by_origin():
    from src.ui.pages.scripts import banner_text, origin_label
    rows = [row("a.txt", "LIBRARY"), row("b.txt", "LIBRARY"), row("c.txt", "EXTRA")]
    txt = banner_text(rows)
    assert txt.startswith("Found 3 script(s):") and "2 in Documents\\Script" in txt and "1 in extra" in txt
    assert "Downloads" not in txt                                         # was: `Found 2 ... in Downloads`
    assert banner_text(rows + [row("d.txt", "DOWNLOADS", valid=False)]).startswith("Found 4")
    assert banner_text([]) == ""
    assert origin_label("LIBRARY") == "Script" and origin_label("DOWNLOADS") == "Downloads"
    assert origin_label("EXTRA") == "Extra" and origin_label("ODD") == "ODD"


def test_scripts_texts_name_documents_script_in_both_languages():
    en, it = _locales()
    assert "Documents\\Script" in en["page.scripts.subtitle"] and "Documenti\\Script" in it["page.scripts.subtitle"]
    assert "Downloads" not in en["scripts.banner"] and "Download" not in it["scripts.banner"]
    for k in ("scripts.where_library", "scripts.where_downloads", "scripts.where_extra", "scripts.origin_library",
              "scripts.origin_downloads", "scripts.origin_extra", "qp.tip_counts", "qp.tip_sub", "orbit.cam_follow",
              "orbit.cam_follow_tip"):
        assert k in en and k in it, k
    assert it["scripts.where_library"] == "{n} in Documenti\\Script"


def test_scripts_page_splitter_preview_lines_and_counted_banner():
    from PyQt6.QtWidgets import QSplitter
    from src.ui.controller import MockController
    from src.ui.pages.scripts import PREVIEW_MIN_LINES, ScriptsPage, lines_height
    _app()
    ctl = MockController()
    p = ScriptsPage(ctl)
    p.set_scripts([row("a.txt", "LIBRARY"), row("b.txt", "LIBRARY"), row("c.txt", "LIBRARY")])
    assert p.table.rowCount() == 3 and p.banner.text().startswith("Found 3") and "3 in Documents" in p.banner.text()
    assert p.table.item(0, 1).text() == "Script"
    assert isinstance(p.splitter, QSplitter) and p.splitter.count() == 3 and not p.splitter.childrenCollapsible()
    assert [p.splitter.widget(i) for i in range(2)] == [p.table, p.preview]
    assert p.preview.maximumHeight() > 1000                               # no 72 px cap any more
    assert p.preview.minimumHeight() >= lines_height(p.preview, PREVIEW_MIN_LINES) - 1
    assert p.scroll_area is not None                                      # the page scrolls instead of cutting panes
    p.resize(760, 420); p.show()
    _app().processEvents()
    assert p.preview.height() >= lines_height(p.preview, PREVIEW_MIN_LINES) - 1      # never squeezed to ~3 lines
    assert "sleep 1" in p.preview.toPlainText()
    p.hide()


def test_flow_layout_centres_a_short_item_on_the_row():
    from PyQt6.QtWidgets import QCheckBox, QPushButton, QWidget
    from src.ui.widgets.common import FlowLayout
    _app()
    box = QWidget()
    lay = FlowLayout(box, hspacing=8, vspacing=8, vcenter=True)
    b = QPushButton("Run"); b.setMinimumHeight(40)
    c = QCheckBox("Show unrecognized / invalid")
    lay.addWidget(b); lay.addWidget(c)
    box.resize(900, 60); box.show(); _app().processEvents()
    assert abs(b.geometry().center().y() - c.geometry().center().y()) <= 1
    box.resize(120, 200); _app().processEvents()                         # narrow: wraps to a new row
    assert c.geometry().top() > b.geometry().top()
    box.hide()


# ===================================================================== 2. Launcher: 2+ clients readable
def test_launcher_size_helpers():
    from src.ui.pages.launcher import ACC_LIST_EMPTY_H, ACC_LIST_MAX_H, accounts_list_height, cards_height
    assert cards_height([80, 84, 90], 8, 2) == 172 and cards_height([80], 8, 2) == 80 and cards_height([], 8, 2) == 0
    assert accounts_list_height([]) == ACC_LIST_EMPTY_H
    assert accounts_list_height([30, 30]) == 30 + 30 + 4 + 6
    assert accounts_list_height([30] * 40) == ACC_LIST_MAX_H


def test_launcher_keeps_two_client_cards_and_a_small_empty_account_box():
    from PyQt6.QtWidgets import QListWidget, QVBoxLayout, QWidget
    from src.ui.controller import ClientInfo, MockController
    from src.ui.pages.launcher import ACC_LIST_EMPTY_H, MIN_VISIBLE_CARDS, LauncherPage, accounts_list_height
    _app()
    acc = QWidget(); QVBoxLayout(acc).addWidget(QListWidget())
    ctl = MockController()
    lp = LauncherPage(ctl, accounts_widget=acc)
    lp.set_clients([ClientInfo(hwnd=100 + i, title=f"Erebus-{i}", label=f"P{i}", character=f"Wizard {i}", pid=10 + i,
                               hook_state="ok") for i in range(3)])
    assert lp.scroll_area is not None and lp.accounts_list is not None
    assert lp.accounts_list.height() == ACC_LIST_EMPTY_H                  # empty: a small box, not half the page
    cards = list(lp._cards.values())
    two = sum(c.sizeHint().height() for c in cards[:MIN_VISIBLE_CARDS]) + lp.list.spacing()
    assert lp.area.minimumSizeHint().height() >= two                    # never cut to one row
    lp.resize(780, 360); lp.show(); _app().processEvents()
    assert lp.area.height() >= two
    for i in range(6):
        lp.accounts_list.addItem(f"account {i}")
    lw = lp.accounts_list
    assert lw.height() == accounts_list_height([lw.sizeHintForRow(i) for i in range(6)], lw.frameWidth())
    assert lw.height() > ACC_LIST_EMPTY_H                                 # grows with its rows
    lp.hide()


# ===================================================================== 3. telemetry strip
def test_strip_mode_one_row_when_it_fits_or_the_window_is_low():
    from src.ui.widgets.telemetry_strip import LOW_HEIGHT, strip_mode
    assert strip_mode(800, 900, 900) == (4, False)
    assert strip_mode(1100, 800, LOW_HEIGHT - 1) == (4, True)            # low window: one slim row, texts elided
    assert strip_mode(1100, 800, LOW_HEIGHT + 100) == (2, False)
    assert strip_mode(1100, 800, 0) == (2, False)


def test_elide_label_keeps_the_full_text_in_the_tooltip():
    from src.ui.widgets.telemetry_strip import ELIDE_MIN_W, TelemetryStrip
    _app()
    s = TelemetryStrip()
    lb = s.make_label("Position (XYZ): 12345.67, -2345.12, 345.00")
    assert lb.toolTip() == lb.text() and lb.minimumSizeHint().width() > ELIDE_MIN_W
    lb.set_elide(True)
    assert lb.minimumSizeHint().width() == ELIDE_MIN_W and lb.eliding
    lb.resize(80, 20)
    assert lb.shown_text().endswith("…") and lb.toolTip().startswith("Position")
    lb.setText("Zone: Ahmarra/AH_Z10I05_SkallofWar")
    assert lb.toolTip() == "Zone: Ahmarra/AH_Z10I05_SkallofWar"


# ===================================================================== 4. quest counters / interior name
def test_quest_labels_are_no_longer_single_letters():
    en, it = _locales()
    assert (en["qp.zone_short"], en["qp.world_short"]) == ("Quests", "World")
    assert (it["qp.zone_short"], it["qp.world_short"]) == ("Missioni", "Mondo")
    c = {"world": "AH", "zone_done": 9, "zone_total": 12, "world_done": 84, "world_total": 109}
    assert QC.overlay_text(c, "Ahmarra", "Dark Water Trench (Skall of War)", True, ("Missioni", "Mondo")) == \
        "Ahmarra · Dark Water Trench (Skall of War)  ·  Missioni 9/12  ·  Mondo 84/109"


def test_interior_is_shown_with_its_counted_zone():
    path = "Ahmarra/Interiors/AH_Z10I05_SkallofWar"
    assert QC.readable_zone(path) == "Skall of War"
    assert QC.sub_zone(path, "AH_Z10_DarkWaterTrench") == "Skall of War"
    assert QC.sub_zone(path, "AH_Z10_DarkWaterTrench", "Teschio della Guerra") == "Teschio della Guerra"
    assert QC.sub_zone("Ahmarra/AH_Z10_DarkWaterTrench", "AH_Z10_DarkWaterTrench") == ""
    assert QC.sub_zone(path, "") == ""
    assert QC.zone_with_sub("Dark Water Trench", "Skall of War") == "Dark Water Trench (Skall of War)"
    assert QC.zone_with_sub("Dark Water Trench", "dark water trench") == "Dark Water Trench"
    assert QC.zone_with_sub("Dark Water Trench", "") == "Dark Water Trench"
    cat = QC.Catalog.load()
    c = QC.counts(cat, path)
    assert c["zone_key"] == "Z10" and c["zone_dir"] == "AH_Z10_DarkWaterTrench"     # its quests count with Z10


def test_badge_shows_the_interior_and_explains_the_counters(tmp_path):
    from src.ui.controller import MockController
    from src.ui.quest_book import QuestBook
    from src.ui.widgets.quest_badge import QuestProgressBadge
    _app()
    ctl = MockController()
    book = QuestBook(ctl, catalog=QC.Catalog.load(), poll_ms=0)
    b = QuestProgressBadge(ctl, book=book)
    b.resize(1400, 24); b.show()
    book.on_raw({"ok": True, "zone": "Ahmarra/Interiors/AH_Z10I05_SkallofWar", "tracked": None, "active": [],
                 "names": {"world": "Ahmarra", "zone": "Dark Water Trench"}})
    assert b.zone_name() == "Dark Water Trench (Skall of War)"
    assert "Dark Water Trench (Skall of War)  ·  Quests " in b.label.text() and "World " in b.label.text()
    tip = b.toolTip()
    assert "not the number of the zone" in tip and "Skall of War" in tip and "Dark Water Trench" in tip
    book.on_raw({"ok": True, "zone": "Ahmarra/Interiors/AH_Z10I05_SkallofWar", "tracked": None, "active": [],
                 "names": {"world": "Ahmarra", "zone": "Dark Water Trench", "sub": "Skall of War Hall"}})
    assert b.zone_name() == "Dark Water Trench (Skall of War Hall)"      # the game's own interior name wins
    b.hide()


# ===================================================================== 5. Combat Cam: Fluid orbit follows casts
ME, ALLY, FOE1, FOE2 = "1001", "1002", "2001", "2002"
POS = {ME: (0.0, -250.0, 0.0), ALLY: (120.0, -230.0, 0.0), FOE1: (0.0, 250.0, 0.0), FOE2: (-120.0, 230.0, 0.0)}


def duel(phase, hp=None, pips=None, effects=None):
    hp, pips, effects = hp or {}, pips or {}, effects or {}
    fs = []
    for k, team in ((ME, 1), (ALLY, 1), (FOE1, 2), (FOE2, 2)):
        f = CC.Fighter(k, team, hp.get(k, 3000), 3000, pips.get(k, 3), k == ME, POS[k])
        f.effects, f.seat = dict(effects.get(k, {})), None
        fs.append(f)
    return CC.DuelState(phase=phase, center=(0.0, 0.0, 0.0), fighters=fs)


def test_orbit_preset_follows_casts_by_default_and_glides_back():
    from src.settings_manager import DEFAULT_SETTINGS
    from src import combat_orbit as orb
    assert DEFAULT_SETTINGS["combat_cam_follow_casts"] is True and CC.DEFAULT_FOLLOW_CASTS is True
    rig = CC.CameraRig(orb.OrbitState(speed_deg=10), "orbit", 1.0, seed=1)
    d = rig.director
    assert d.events_on and rig.shake_gain() == 0.0                       # follows, never shakes
    t = 0.0
    rig.observe(duel("planning"), t)
    for i in range(30):
        rig.frame(t + i / 60, 1 / 60)
    t = 0.5; rig.observe(duel("execution"), t)
    t = 0.6; rig.observe(duel("execution", pips={FOE1: 1}), t)           # the NPC plays a card
    assert d.shot == d.CAST and d.subject == FOE1 and d.confirmed
    t = 3.0; rig.observe(duel("execution", hp={ME: 2400}, pips={FOE1: 1}), t)
    assert d.shot == d.IMPACT and d.caster == FOE1 and d.subject == ME
    poses = [rig.frame(t + i / 120, 1 / 120) for i in range(1, 900)]   # 7.5 s: impact -> next beats / orbit
    assert all(p is not None for p in poses)
    assert max(abs(a.x - b.x) + abs(a.y - b.y) for a, b in zip(poses, poses[1:])) < 40      # no cut, a glide
    assert d.variant in ("", *d.SOFT_VARIANTS)
    assert d.coverage == "orbit"                                          # the waiting shots stay an orbit


def test_follow_casts_off_is_the_pure_orbit_and_live_toggle():
    d = CC.CinematicCombatDirector("orbit", follow_casts=False)
    d.observe(duel("execution"), 0.0)
    d.observe(duel("execution", pips={ME: 0}), 0.1)
    assert not d.events_on and d.shot == d.PLANNING
    d.set_follow_casts(True)
    d.observe(duel("execution", pips={ME: 0, ALLY: 0}), 0.2)            # ALLY plays a card: followed at once
    assert d.shot == d.CAST and d.subject == ALLY and d.confirmed
    d.set_follow_casts(False)
    assert d.shot == d.PLANNING
    assert CC.sanitize_cam_cfg({"follow_casts": False}) == {"follow_casts": False}
    assert CC.sanitize_cam_cfg({"follow_casts": "yes"}) == {}
    assert CC.config_from_settings({"combat_cam_follow_casts": False}.get)["follow_casts"] is False


def test_early_impact_waits_for_the_caster_then_the_beat_lasts_the_animation():
    d = CC.CinematicCombatDirector("cinematic", seed=3)
    d.observe(duel("planning"), 0.0)
    d.observe(duel("execution"), 1.0)                                   # expected caster: ME
    d.observe(duel("execution", pips={ME: 1}), 1.1)                     # our card ...
    d.observe(duel("execution", pips={ME: 1}, hp={FOE1: 2000}), 1.2)    # ... and the HP moved at the reveal
    assert d.shot == d.CAST and d.subject == ME and d.pending_land is not None and d.target == FOE1
    d.update(1.0 + CC.CASTER_HOLD - 0.05)
    assert d.shot == d.CAST                                              # the caster keeps the screen
    d.update(1.0 + CC.CASTER_HOLD + 0.01)
    assert d.shot == d.IMPACT and d.caster == ME and d.subject == FOE1 and d.pending_land is None
    assert d._hang_time() == pytest.approx(max(1.5, CC.BEAT_MIN - CC.CASTER_HOLD - 0.01))
    d.update(1.0 + CC.BEAT_MIN - 0.05)
    assert d.shot == d.IMPACT                                            # caster -> target for the whole animation
    d.update(1.0 + CC.BEAT_MIN + 0.05)
    assert d.shot == d.CAST and d.subject == ALLY                        # next expected caster
    assert "pips" in d.beat_summary() and d.beat_log.get("pips") == 1


def test_duel_summary_says_when_only_the_turn_order_was_used(monkeypatch):
    msgs = []
    from loguru import logger
    monkeypatch.setattr(logger, "info", lambda m, *a, **k: msgs.append(str(m)))
    d = CC.CinematicCombatDirector("cinematic", seed=1)
    d.observe(duel("planning"), 0.0)
    d.observe(duel("execution"), 1.0)
    d.observe(duel("execution", hp={FOE1: 2000}), 3.0)                  # a hit, no pip / effect signal
    d.observe(duel("victory", hp={FOE1: 2000}), 5.0)
    assert d.shot == d.FINALE
    assert any("duel over" in m and "turn order" in m for m in msgs), msgs


# ===================================================================== 6. signal diagnostics (fake client)
def test_signal_health_classifies_and_tells_once():
    h = CK.SignalHealth()
    assert CK.classify(5) == CK.OK and CK.classify(0) == CK.ZERO and CK.classify(None) == CK.NONE
    assert CK.classify({}) == CK.ZERO and CK.classify(None, ValueError()) == CK.ERROR and CK.classify(object()) == CK.OK
    m = h.record("effects", 0)
    assert m and "+432 / +464" in m and "returned 0" in m and "fallback" in m
    assert h.record("effects", 0) is None                                 # once per duel
    assert h.record("pips", 0) is None                                    # 0 pips is normal
    e = h.record("first_team", None, RuntimeError("read 0x184"))
    assert "Duel +184" in e and "RuntimeError" in e
    h.record("hp", 2500)
    assert "effects" in h.never_ok() and "hp" not in h.never_ok()
    s = h.summary()
    assert "effects zero 2 (NEVER OK)" in s and "hp ok 1" in s
    h.reset()
    assert h.summary() == "no reads" and h.record("effects", 0)          # re-armed for the next duel


class _Phase:
    def __init__(self, name):
        self.name = name


class _Pips:
    async def generic_pips(self): return 2
    async def power_pips(self): return 1
    async def shadow_pips(self): return 0


class _Part:
    def __init__(self, oid, team, effects_ok):
        self.oid, self.team, self.ok = oid, team, effects_ok

    async def owner_id_full(self): return self.oid
    async def player_health(self): return 3000
    async def max_player_health(self): return 3000
    async def pip_count(self): return _Pips()
    async def team_id(self): return self.team
    async def stunned(self): return 0
    async def subcircle(self): raise RuntimeError("bad offset 0x15c")

    async def read_value_from_offset(self, off, _t):
        if off in (432, 464):
            if not self.ok:
                return 0                                                  # EU/IT: list head reads 0
            return 0x9000 + off
        return 0

    async def read_typed(self, _a, _t): return 0


class _Duel:
    def __init__(self, phase, parts):
        self.phase, self.parts = phase, parts

    async def duel_phase(self): return _Phase(self.phase)
    async def round_num(self): return 2
    async def position(self): return None
    async def first_team_to_act(self): return None
    async def participant_list(self): return self.parts
    async def combat_resolver(self): return None


def test_reader_logs_failing_offsets_and_still_gives_hp_and_pips(monkeypatch):
    from src.erebus_core.memory.memory_objects import duel as duel_mod
    msgs = []

    class Log:
        def info(self, m): msgs.append(m)

    state = {"duel": _Duel("execution", [_Part(1, 1, False), _Part(2, 2, False)])}
    monkeypatch.setattr(duel_mod, "DynamicDuel", lambda _h, _a: state["duel"])

    class Body:
        async def position(self): return None

    class CO:
        async def global_id_full(self): return 1

    class DuelAddr:
        async def read_base_address(self): return 0x1234

    class Cli:
        hook_handler = None
        body, client_object, duel = Body(), CO(), DuelAddr()

        async def get_base_entity_list(self): return []
    r = CC.DuelReader(log=Log())
    st = asyncio.run(r.read(Cli()))
    assert [f.hp for f in st.fighters] == [3000, 3000] and [f.pips for f in st.fighters] == [3, 3]   # fallback data
    assert st.fighters[0].me and st.fighters[0].effects == {}
    joined = "\n".join(msgs)
    assert "signal effects [CombatParticipant +432 / +464 effect lists] returned 0" in joined
    assert "signal seat" in joined and "RuntimeError: bad offset" in joined
    assert "signal first_team" in joined and "returned None" in joined
    n = len(msgs)
    asyncio.run(r.read(Cli()))
    assert len(msgs) == n                                                 # each problem told once per duel
    state["duel"] = _Duel("victory", state["duel"].parts)
    asyncio.run(r.read(Cli()))
    assert any(m.startswith("[combat-cam] duel signals (victory)") and "never usable: " in m and "effects" in m
               for m in msgs), msgs[-1]


# ===================================================================== 7. the 4 multibox scripts
SCRIPTS = ("multibox_dialoghi_quest.txt", "multibox_ingresso_dungeon.txt", "multibox_sync_combattimento.txt",
           "multibox_farm_boss_loop.txt")


@pytest.mark.parametrize("name", SCRIPTS)
def test_multibox_scripts_are_valid_shadowlang(name):
    from src.bot_runner import SHADOWLANG, detect_mode
    from src.script_scanner import KIND_BOT, classify_text, read_text
    p = ROOT / "library" / "scripts" / name
    text = read_text(p)
    mode, prog = detect_mode(text)
    assert mode == SHADOWLANG
    assert classify_text(text) == (KIND_BOT, True, None, None)
    comments = [ln for ln in text.splitlines() if ln.strip().startswith("#") and not ln.startswith("###")]
    assert len(comments) >= 8 and any(w in text for w in ("Come si usa", "IMPOSTAZIONI"))      # commented in Italian
    assert "mass " in text and ":" not in "".join(ln for ln in text.splitlines() if ln.strip().startswith("log "))


def test_farm_template_uses_loop_and_sync_waits_for_every_client():
    lib = ROOT / "library" / "scripts"
    farm = (lib / "multibox_farm_boss_loop.txt").read_text(encoding="utf-8")
    assert "\nloop {" in farm and "call entra" in farm and "call esci" in farm
    sync = (lib / "multibox_sync_combattimento.txt").read_text(encoding="utf-8")
    assert "while any incombat {" in sync and "except p1 teleport p1" in sync
    dg = (lib / "multibox_ingresso_dungeon.txt").read_text(encoding="utf-8")
    assert "mass waitforzonechange completion" in dg and "centerButton" in dg
    for text in (farm, sync, dg, (lib / "multibox_dialoghi_quest.txt").read_text(encoding="utf-8")):
        code = [ln.split("#")[0].strip() for ln in text.splitlines()]
        # `X completion` already waits for the start: `waitforzonechange` + `... completion` = two zone changes
        assert "mass waitforzonechange" not in code
        # `mass waitforbattle completion` first waits until EVERY client is in battle: never in these scripts
        assert "mass waitforbattle completion" not in code
        assert not [ln for ln in code if ln.startswith("sleep ") and ln[6:7].isalpha()]   # variables as $Name
    quest = (lib / "multibox_dialoghi_quest.txt").read_text(encoding="utf-8")
    assert "mass clickwindow ['WorldView', 'wndDialogMain', 'btnRight']" in quest


def test_multibox_scripts_are_seeded_without_touching_user_files(tmp_path):
    from src import script_dirs
    folder = tmp_path / "Script"
    folder.mkdir()
    mine = folder / "multibox_farm_boss_loop.txt"
    mine.write_text("###shadow_expertmode\nlog my own version\n", encoding="utf-8")
    rep = script_dirs.prepare(folder, library=ROOT / "library", old_dir=tmp_path / "none",
                              state_file=tmp_path / "seed.json")
    assert rep.ok
    for n in SCRIPTS:
        assert (folder / n).is_file()
    assert "multibox_farm_boss_loop.txt" in rep.kept and "my own version" in mine.read_text(encoding="utf-8")
    assert {"multibox_dialoghi_quest.txt", "multibox_ingresso_dungeon.txt",
            "multibox_sync_combattimento.txt"} <= set(rep.seeded)
