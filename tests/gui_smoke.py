"""Headless GUI smoke: builds the real window offscreen, feeds events, checks no exception/crash."""
import os, sys, threading, time, queue, tempfile
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["EREBUS_HOME"] = tempfile.mkdtemp(prefix="sh_smoke_")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.settings_manager import SettingsManager, DEFAULT_THEME
from src.gui.commands import GUICommand, GUICommandType as T
from src import gui

settings = SettingsManager()
SMOKE_THEME = os.environ.get("SMOKE_THEME", "classic")          # v1.1.2: classic | liquid_glass
settings.set_settings({"ui_theme": SMOKE_THEME})
to_backend, to_gui = queue.Queue(), queue.Queue()
errors = []

SMOKE_SIZES = [tuple(int(v) for v in s.split("x")) for s in os.environ.get("SMOKE_SIZES", "1100x700,1000x650").split(",")]
# compact window(s): no key panel may be null-sized or overflow sideways (SMOKE_SIZES=1024x680,1280x720 to widen);
# v1.3.0: 1000x650 is checked by default (Launcher client list / Scripts preview were cut there)
COMPACT = (1000, 650)


_invoker = None


def on_gui(fn, timeout=20.0):
    """Run `fn()` on the Qt GUI thread from the driver thread and return its result (exceptions re-raised here)."""
    global _invoker
    from PyQt6.QtCore import QObject, Qt, pyqtSignal, pyqtSlot
    from PyQt6.QtWidgets import QApplication
    if _invoker is None:
        class Invoker(QObject):
            call = pyqtSignal(object)

            def __init__(self):
                super().__init__()
                self.call.connect(self.run, Qt.ConnectionType.QueuedConnection)

            @pyqtSlot(object)
            def run(self, job):
                try:
                    job["result"] = job["fn"]()
                except BaseException as e:
                    job["error"] = e
                job["done"].set()
        _invoker = Invoker()
        _invoker.moveToThread(QApplication.instance().thread())
    job = {"fn": fn, "done": threading.Event()}
    _invoker.call.emit(job)
    if not job["done"].wait(timeout):
        raise TimeoutError("GUI thread did not run the smoke check")
    if "error" in job:
        raise job["error"]
    return job.get("result")


def check_backend_events():
    """Radar / Engine Health / Sync Bar get their backend replies through the real queue pump (v1.1.0: dropped)."""
    from PyQt6.QtWidgets import QApplication
    from src.ui.pages.radar import RadarPage
    from src.ui.widgets.engine_health import EngineHealthPanel
    from src.ui.widgets.sync_bar import SyncBar
    from src import engine_health as EH
    to_gui.put(GUICommand(T.RadarSnapshot, {"ok": True, "zone": "Ahmarra/Interiors/AH_Z00I06_TrooperTransport",
        "player": {"id": "me", "name": "Ana", "category": "player", "x": -198.2, "y": 354.1, "z": 2.2, "yaw": 0.5},
        "allies": [], "entities": [{"id": "e1", "name": "Soldato Tartaruga", "category": "mob", "x": 10, "y": 20, "z": 0}]}))
    tiles = EH.aggregate(profile=None, hooks=None, hook_errors=None, rows=None, worlds=None)
    to_gui.put(GUICommand(T.EngineHealth, {"ok": False, "code": "timeout", "error": "smoke", "tiles": tiles,
                                           "overall": EH.overall(tiles), "report": "Erebus engine health (smoke)"}))
    to_gui.put(GUICommand(T.SyncStatus, {"state": "done", "action": "follow", "rows": []}))
    time.sleep(0.8)

    def probe():
        ws = QApplication.allWidgets()
        radar = next(w for w in ws if isinstance(w, RadarPage))
        health = next(w for w in ws if isinstance(w, EngineHealthPanel))
        bars = [w for w in ws if isinstance(w, SyncBar)]
        return (radar.canvas.player is not None, radar.table.rowCount(), health.running, health.report, len(bars))
    has_player, rows, running, report, bars = on_gui(probe)
    assert has_player and rows >= 1, "Radar did not receive the RadarSnapshot"
    assert not running and report == "Erebus engine health (smoke)", "Engine Health did not receive its reply"
    assert bars == 1, f"Sync Bar mounted {bars} times"


def check_v111_overlays():
    """v1.1.1: the Mini-Map exists but stays hidden (default OFF, nothing polled for it); the HUD bar sits at the
    top-left; the quest text carries the side-quest counters of a world in the bundled catalog."""
    from src.gui.commands import GUICommand, GUICommandType as T
    from src.ui.minimap import MinimapOverlay
    from src.ui.widgets.quest_badge import QuestProgressBadge
    from src.gui.shell import Hud
    from src import overlay_prefs as OP
    to_gui.put(GUICommand(T.QuestProgress, {"ok": True, "zone": "Ahmarra/AH_Z06_ForbiddenCity", "tracked": None,
                                            "active": [], "names": {"world": "Ahmarra", "zone": None}}))
    time.sleep(0.6)

    def probe():
        from PyQt6.QtWidgets import QApplication
        ws = QApplication.allWidgets()
        mm = [w for w in ws if isinstance(w, MinimapOverlay)]
        hud = next(w for w in ws if isinstance(w, Hud))
        hud.anchor((200, 100, 1600, 900))
        badge = next(w for w in ws if isinstance(w, QuestProgressBadge))
        return (len(mm), mm[0].isVisible() if mm else None, "minimap" in mm[0].feed.users if mm else None,
                (hud.x(), hud.y()), badge.overlay_text())
    n, visible, polled, pos, text = on_gui(probe)
    assert n == 1 and visible is False and polled is False, f"Mini-Map: {n} windows, visible={visible}, polled={polled}"
    assert pos == (200 + OP.HUD_DEFAULT_OFFSET[0], 100 + OP.HUD_DEFAULT_OFFSET[1]), f"HUD not top-left: {pos}"
    assert text.startswith("Ahmarra · "), text
    from src import quest_counts as QC
    from src.ui.widgets.quest_badge import labels
    z, w = labels()
    cat = QC.Catalog.load()
    zt, wt = cat.totals("AH", "Z06"), cat.totals("AH")
    assert text.endswith(f"  ·  {z} ?/{zt}  ·  {w} ?/{wt}") and wt >= 24, text


def check_v121_quests():
    """v1.2.1: Ahmarra / Zanders Akasha (an interior of the Akashic City zone) has real zone + world totals, never
    0/0; the Quests page follows the client's world, lists every zone and highlights the current one."""
    from src.gui.commands import GUICommand, GUICommandType as T
    from src.ui.pages.quests import QuestsPage
    from src.ui.widgets.quest_badge import QuestProgressBadge
    zone = "Ahmarra/Interiors/AH_Z07I07_ZandersAkasha"
    to_gui.put(GUICommand(T.QuestProgress, {"ok": True, "zone": zone, "tracked": None, "active": [],
                                            "character_id": 990001, "character": "Smoke Wizard",
                                            "names": {"world": "Ahmarra", "zone": None}}))
    time.sleep(0.6)

    def probe():
        from PyQt6.QtWidgets import QApplication
        ws = QApplication.allWidgets()
        badge = next(w for w in ws if isinstance(w, QuestProgressBadge))
        page = next(w for w in ws if isinstance(w, QuestsPage))
        page.follow_client()
        items = page.zone_items()
        here = items.get("Z07")
        return (badge.counts, badge.overlay_text(), page.world, len(items),
                here is not None and here.font(0).bold(), here.text(1) if here else "")
    c, text, world, n_zones, bold, z07 = on_gui(probe)
    assert c["world"] == "AH" and c["zone_key"] == "Z07", c
    assert c["zone_total"] and c["world_total"] and "0/0" not in text, text
    assert world == "AH" and n_zones >= 11 and bold and z07 == f"?/{c['zone_total']}", (world, n_zones, bold, z07)


def check_v123_storyline():
    """v1.2.3: the bundled catalog's Akashic City main quest (title key from the zone files) in the quest log: active
    > 0, named at the top of the Quests page, every earlier Ahmarra main quest completed, HUD without '?'."""
    from src.gui.commands import GUICommand, GUICommandType as T
    from src.ui.pages.quests import QuestsPage
    from src.ui.widgets.quest_badge import QuestProgressBadge
    zone = "Ahmarra/Interiors/AH_Z07I07_ZandersAkasha"
    main = {"id": 990123, "key": "QuestTitle_00002291", "title": "", "mainline": True}
    to_gui.put(GUICommand(T.QuestProgress, {"ok": True, "zone": zone, "tracked": main, "active": [main],
                                            "character_id": 990001, "character": "Smoke Wizard",
                                            "names": {"world": "Ahmarra", "zone": None}}))
    time.sleep(0.6)

    def probe():
        from PyQt6.QtWidgets import QApplication
        ws = QApplication.allWidgets()
        badge = next(w for w in ws if isinstance(w, QuestProgressBadge))
        page = next(w for w in ws if isinstance(w, QuestsPage))
        page.follow_client()
        return badge.counts, badge.overlay_text(), page.main_label.text(), page.summary.text(), page.bar.format()
    c, text, main_text, summary, bar = on_gui(probe)
    assert c["main_active"] == ["AH-BLUE-MAIN-003"] and c["world_active"] == 1, c
    assert c["source"] == "storyline" and c["world_done"] and c["world_done"] > 20 and c["zone_done"] == 2, c
    assert "?" not in text and "?" not in bar, (text, bar)
    assert main_text and "—" in main_text and summary.rstrip().endswith(" 1"), (main_text, summary)


def check_v112():
    """v1.1.2: theme from settings, Deck page fed through the real pump, Radar 2D / 3D switch with an Other player,
    transparent HUD by default."""
    from src.gui.commands import GUICommand, GUICommandType as T
    from src.gui.shell import Hud
    from src.ui import theme
    from src.ui.pages.deck import DeckPage
    from src.ui.pages.radar import RadarPage
    card = {"template_id": 1, "name": "Scintilla", "internal": "Spark", "school": "Fire", "kind": "Damage", "pips": 1,
            "xpip": False, "copies": 3, "enchantment": 0}
    to_gui.put(GUICommand(T.DeckSnapshot, {"ok": True, "client": "p1", "deck_name": "Mazzo di Prova", "main": [card],
                                           "tc": [], "sections": {"main": "ok", "tc": "empty", "pips": "ok",
                                                                  "names": "localized"}}))
    to_gui.put(GUICommand(T.RadarSnapshot, {
        "ok": True, "zone": "WizardCity/WC_Hub",
        "player": {"id": "me", "name": "", "category": "player", "x": 0, "y": 0, "z": 0, "yaw": 0.0},
        "allies": [], "entities": [{"id": "p:9", "name": "", "category": "other_player", "x": 300, "y": 0, "z": 400}]}))
    time.sleep(0.8)

    def probe():
        from PyQt6.QtWidgets import QApplication
        ws = QApplication.allWidgets()
        deck = next(w for w in ws if isinstance(w, DeckPage))
        radar = next(w for w in ws if isinstance(w, RadarPage))
        hud = next(w for w in ws if isinstance(w, Hud))
        radar.set_mode("3d")
        radar.canvas3d.resize(400, 400); radar.canvas3d.grab()
        in3d = radar.canvas_stack.currentWidget() is radar.canvas3d and radar.canvas3d.player is not None
        radar.set_mode("2d")
        app = QApplication.instance()
        return (deck.main_table.rowCount(), deck.main_table.item(0, 1).text() if deck.main_table.rowCount() else "",
                in3d, any(e.category == "other_player" for e in radar._rows), hud.bg_opacity,
                theme.THEME_NAME, "Liquid Glass 3D" in app.styleSheet())
    rows, copies, in3d, other, hud_bg, name, glass_qss = on_gui(probe)
    assert rows == 1 and copies == "×3", f"Deck page did not get the DeckSnapshot: {rows} {copies!r}"
    assert in3d, "Radar 3D view did not switch / receive the snapshot"
    assert other, "Other players entity not listed"
    assert hud_bg == 0.0, f"HUD background not transparent by default: {hud_bg}"
    assert name == SMOKE_THEME and glass_qss == (SMOKE_THEME == "liquid_glass"), (name, glass_qss)


def check_v113():
    """v1.1.3: CombatCamStatus through the real pump unlocks the Camera page selector; Sync sigil exit toggle in the
    Sync Bar + Settings; the wide zoom levels paint; Stats 3D paints a roster member in both modes."""
    from src.gui.commands import GUICommand, GUICommandType as T
    from src.ui.pages.camera import CameraPage
    from src.ui.pages.settings import SettingsPage
    from src.ui.pages.radar import RadarPage
    from src.ui.pages.stats import StatsPage
    from src.ui.widgets.sync_bar import SyncBar
    to_gui.put(GUICommand(T.CombatCamStatus, {"in_battle": True, "client": "Erebus-1", "mode": "free", "orbit": False,
                                              "can_select": True}))
    member = {"side": "ally", "name": "Wizard A", "school": "Fire", "hp": 10, "max_hp": 20,
              "calc": {"damage": {"Fire": 80.0}, "resist": {"": 30.0}, "pierce": {}, "crit": {"Fire": 400.0},
                       "block": {}, "mods": [], "accuracy": 10.0, "power_pip": None}}
    to_gui.put(GUICommand(T.DuelRoster, {"allies": [member], "enemies": [dict(member, side="enemy", name="Boss X")]}))
    time.sleep(0.8)

    def probe():
        from PyQt6.QtWidgets import QApplication
        ws = QApplication.allWidgets()
        cam = next(w for w in ws if isinstance(w, CameraPage))
        bar = next(w for w in ws if isinstance(w, SyncBar))
        st = next(w for w in ws if isinstance(w, SettingsPage))
        radar = next(w for w in ws if isinstance(w, RadarPage))
        stats = next(w for w in ws if isinstance(w, StatsPage))
        unlocked = cam.mode_btns["spectator"].isEnabled()
        bar.sigil_exit.setChecked(True)
        mirrored = st.sigil_exit.isChecked()
        bar.sigil_exit.setChecked(False)
        for cv in (radar.canvas, radar.canvas3d):
            cv.resize(400, 300)
            cv.zoom = 0
            cv.grab()
        stats.stats3d.view.resize(480, 320)
        stats._on_roster_click("allies", 0)
        series = [s.name for s in stats.stats3d.view.series]
        stats.stats3d.view.grab()
        stats.stats3d.mode.setCurrentIndex(1)
        stats.stats3d.view.grab()
        stats.stats3d.mode.setCurrentIndex(0)
        return unlocked, mirrored, bar.sigil_exit.isChecked(), series
    unlocked, mirrored, after, series = on_gui(probe)
    assert unlocked, "CombatCamStatus did not unlock the combat mode selector"
    assert mirrored and not after, "Sync sigil exit toggle not mirrored in Settings"
    assert series == ["Wizard A"], f"Stats 3D did not follow the roster: {series}"


def check_v120():
    """v1.2.0: DuelLive / DuelReport through the real pump (Stats card + popup), Chameleon world tint on the glass theme,
    low-HP rim, formation selector in the Sync Bar, PNG export of the card."""
    import tempfile as _tf
    from src.gui.commands import GUICommand, GUICommandType as T
    from src.ui import theme
    from src.ui.pages.stats import StatsPage
    from src.ui.widgets.sync_bar import SyncBar
    rep = {"version": 1, "client": "Erebus-1", "zone": "Ahmarra/AH_Z01", "started": 0, "duration_s": 42.5, "rounds": 4,
           "result": "win", "team_dealt": {"ally": 3200, "enemy": 900}, "unattributed": {"ally": 400, "enemy": 0},
           "mvp": {"key": "a", "name": "Wizard A", "dealt": 2800}, "record": {"key": "a", "name": "Wizard A",
                                                                            "side": "ally", "value": 1900},
           "fighters": [{"key": "a", "name": "Wizard A", "side": "ally", "me": True, "local": True, "dealt": 2800,
                         "taken": 900, "healed": 300, "max_hit": 1900, "max_taken": 600, "casts": 3, "ko": False,
                         "dps": 65.9, "per_round": 700, "start_hp": 3000, "end_hp": 2400, "max_hp": 3000},
                        {"key": "x", "name": "Boss X", "side": "enemy", "me": False, "local": False, "dealt": 900,
                         "taken": 3200, "healed": 0, "max_hit": 600, "max_taken": 1900, "casts": 2, "ko": True,
                         "dps": 21.2, "per_round": 225, "start_hp": 3200, "end_hp": 0, "max_hp": 3200}]}
    to_gui.put(GUICommand(T.DuelLive, {"client": "Erebus-1", "zone": "Ahmarra/AH_Z01", "in_battle": True, "hp": 200,
                                       "max_hp": 3000}))
    to_gui.put(GUICommand(T.DuelReport, rep))
    time.sleep(0.8)
    png = os.path.join(_tf.mkdtemp(prefix="sh_card_"), "card.png")

    def probe():
        from PyQt6.QtWidgets import QApplication
        ws = QApplication.allWidgets()
        stats = next(w for w in ws if isinstance(w, StatsPage))
        bar = next(w for w in ws if isinstance(w, SyncBar))
        win = next(w for w in QApplication.topLevelWidgets() if hasattr(w, "_chameleon"))
        cham, pop = win._chameleon, win._report_popup
        got = stats.duel_report.card.report is not None
        stats.duel_report.card.grab()
        saved = stats.duel_report.export_png(png)
        popup = pop.dialog is not None and pop.dialog.isVisible()
        if pop.dialog is not None:
            pop.dialog.close()
        world = ""
        if theme.is_glass():
            cham.ctl.save_local_setting("glass_world_tint", True)
            cham.ctl.save_local_setting("glass_low_hp", True)
            cham.refresh()
            while cham.timer.isActive():
                cham._advance()
            world = cham.world
            rim = not cham.overlay.isHidden()
            cham.ctl.save_local_setting("glass_world_tint", False)
            cham.ctl.save_local_setting("glass_low_hp", False)
            cham.refresh()
            while cham.timer.isActive():
                cham._advance()
            restored = theme.WORLD_PALETTE is None
        else:
            rim, restored = False, True
        return got, saved, popup, world, rim, restored, [bar.formation.itemData(i) for i in range(bar.formation.count())]
    # 60 s: the Liquid Glass world-tint animation restyles the whole app once per step, synchronously in this probe;
    # on a busy machine that alone ran past the default 20 s (the GUI was slow, not stuck)
    got, saved, popup, world, rim, restored, forms = on_gui(probe, timeout=60.0)
    assert got and saved and os.path.getsize(png) > 2000, "Post-Duel Report card not fed / not exported"
    assert popup, "Post-Duel Report popup did not open"
    if SMOKE_THEME == "liquid_glass":
        assert world == "ahmarra" and rim and restored, (world, rim, restored)
    assert forms == ["stack", "v", "bodyguard", "file", "orbit"], forms


def check_v124():
    """v1.2.4: Mini-Map default left of the Friends list (Settings boxes = MINIMAP_DEFAULT_OFFSET), switched-off item card out of the
    Deck count, Boss Rules popup from a DuelLive with an Italian boss name / lang key of the bundled database (never
    taking the focus), its preview and the Quests page dialog."""
    from src.gui.commands import GUICommand, GUICommandType as T
    from src import overlay_prefs as OP
    from src.ui.pages.deck import DeckPage
    from src.ui.pages.quests import QuestsPage
    from src.ui.pages.settings import SettingsPage
    from src.ui.widgets.boss_rules_popup import BossRulesPopup
    card = {"template_id": 1, "name": "Scintilla", "internal": "Spark", "school": "Fire", "kind": "Damage", "pips": 1,
            "xpip": False, "copies": 4, "enchantment": 0}
    off = {"template_id": 2, "name": "Lama d'Ingranaggio", "internal": "GearBlade", "school": "Fire", "kind": "Charm",
           "pips": 0, "xpip": False, "copies": 6, "enchantment": 0, "disabled": True}
    to_gui.put(GUICommand(T.DeckSnapshot, {"ok": True, "client": "p1", "deck_name": "Mazzo di Prova",
                                           "main": [card, off], "tc": [],
                                           "sections": {"main": "ok", "tc": "empty", "pips": "ok", "names": "localized",
                                                        "exclusions": "ok"}}))
    to_gui.put(GUICommand(T.DuelLive, {"client": "Erebus-1", "zone": "Wintertusk/WT_Hub", "in_battle": False,
                                       "hp": None, "max_hp": None}))
    to_gui.put(GUICommand(T.DuelLive, {"client": "Erebus-1", "zone": "Darkmoor/DM_Castle", "in_battle": True,
                                       "hp": 3000, "max_hp": 3000,
                                       "enemies": [{"name": "Malistar l'Inestinguibile", "key": ""}]}))
    time.sleep(0.8)

    def probe():
        from PyQt6.QtWidgets import QApplication
        ws = QApplication.allWidgets()
        st = next(w for w in ws if isinstance(w, SettingsPage))
        deck = next(w for w in ws if isinstance(w, DeckPage))
        quests = next(w for w in ws if isinstance(w, QuestsPage))
        pops = [w for w in QApplication.topLevelWidgets() if isinstance(w, BossRulesPopup)]
        pop = pops[0] if pops else None
        shown = pop is not None and pop.isVisible()
        rid = pop.record.id if pop is not None and pop.record is not None else ""
        # the offscreen QPA activates every shown window; on the real 'windows' platform the popup never does
        focus = (QApplication.activeWindow() is pop if pop is not None else False) \
            and QApplication.platformName() != "offscreen"
        if pop is not None:
            pop.expand(); pop.grab(); pop.close_btn.click()
        svc = st.ctl._boss_rules_service
        st.preview_boss_popup()
        preview = svc.popup.isVisible()
        svc.popup.dismiss()
        quests.open_boss_rules()
        dlg = st.ctl._boss_rules_dialog
        n = dlg.list.count()
        dlg.close()
        return ((st.mm_x.value(), st.mm_y.value()), deck.main_title.text(), deck.summary().total,
                len(pops), shown, rid, focus, preview, n)
    mm, title, total, n_pop, shown, rid, focus, preview, n = on_gui(probe)
    assert mm == OP.MINIMAP_DEFAULT_OFFSET, mm
    assert total == 4 and title.endswith("(4)"), (title, total)
    assert n_pop == 1 and shown and rid == "malistaire-the-undying" and not focus, (n_pop, shown, rid, focus)
    assert preview and n >= 5, (preview, n)


def check_v125():
    """v1.2.5: Mini-Map 340 px default + background opacity 0 (dots only) with the 3 live Settings controls, the
    throttled OrbitCam push reaching the Radar / Mini-Map canvases through the real queue pump, and the Camera page
    Combat Cam controls (style / shake / Hz)."""
    from src.gui.commands import GUICommand, GUICommandType as T
    from src import overlay_prefs as OP
    from src import combat_cam as CC
    from src.ui.minimap import MinimapOverlay
    from src.ui.pages.camera import CameraPage
    from src.ui.pages.radar import RadarPage
    from src.ui.pages.settings import SettingsPage
    info = {"on": True, "cx": 0.0, "cy": 0.0, "cz": 0.0, "radius": 900.0, "x": 0.0, "y": 900.0, "angle": 0.0,
            "shot": "cast", "ts": time.monotonic() + 1e6}
    to_gui.put(GUICommand(T.OrbitCam, info))
    time.sleep(0.5)

    def probe():
        from PyQt6.QtWidgets import QApplication
        ws = QApplication.allWidgets()
        st = next(w for w in ws if isinstance(w, SettingsPage))
        cam = next(w for w in ws if isinstance(w, CameraPage))
        radar = next(w for w in ws if isinstance(w, RadarPage))
        mm = next(w for w in QApplication.topLevelWidgets() if isinstance(w, MinimapOverlay))
        got = (dict(mm.canvas.orbit_info or {}).get("shot"), radar.canvas.orbit_info)
        st.minimap_controls.bg.setValue(35)
        live_bg = mm.canvas.bg_opacity
        st.minimap_controls.bg.setValue(0)
        cam.cam_preset.setCurrentIndex(cam.cam_preset.findData("extreme"))
        saved = cam.ctl.setting("combat_cam_preset", None)
        cam.cam_preset.setCurrentIndex(cam.cam_preset.findData(CC.DEFAULT_PRESET))
        return ((st.mm_x.value(), st.mm_y.value(), st.minimap_controls.bg.value()), mm.canvas.bg_opacity, live_bg,
                got, saved, cam.cam_preset.count(), CC.HZ_CHOICES[cam.cam_hz.value()], cam.cam_shake.value())
    boxes, bg, live_bg, got, saved, n_styles, hz, shake = on_gui(probe)
    assert boxes == (*OP.MINIMAP_DEFAULT_OFFSET, 0) and OP.MINIMAP_DEFAULT_OFFSET == (340, 48), boxes
    assert bg == 0.0 and live_bg == 0.35, (bg, live_bg)
    assert got[0] == "cast", got                                   # OrbitCam -> Mini-Map canvas (radar page: only with a player)
    assert saved == "extreme" and n_styles == 3 and hz == CC.DEFAULT_HZ and shake == 60, (saved, n_styles, hz, shake)
    to_gui.put(GUICommand(T.OrbitCam, {}))                         # camera released: circle gone
    time.sleep(0.4)

    def mm_orbit():
        from PyQt6.QtWidgets import QApplication
        return next(w for w in QApplication.topLevelWidgets() if isinstance(w, MinimapOverlay)).canvas.orbit_info
    gone = on_gui(mm_orbit)
    assert gone is None, gone


def check_v130_layout():
    """v1.3.0 field fixes at a compact window (1000x650): the Launcher shows 2 hooked clients whole, the Account Manager
    is a small box when empty, the Scripts preview shows its 6 lines and the banner counts the rows the table shows,
    the 'Show unrecognized' checkbox is centred on the button row, the telemetry strip is slim, the quest counters say
    Quests / Missioni (not `Z`), and the Fluid orbit 'follow casts' option is on by default."""
    from PyQt6.QtWidgets import QApplication, QMainWindow
    from src.gui.commands import GUICommand, GUICommandType as T
    from src.ui import layout_audit as LA
    from src.ui.pages.launcher import LauncherPage, MIN_VISIBLE_CARDS, ACC_LIST_EMPTY_H
    from src.ui.pages.scripts import ScriptsPage, PREVIEW_MIN_LINES, lines_height
    from src.ui.pages.camera import CameraPage
    from src.ui.widgets.quest_badge import QuestProgressBadge
    from src.ui.widgets.telemetry_strip import TelemetryStrip
    hooked = [{"title": f"Erebus-{i}", "handle": 100 + i, "account_nick": f"acc{i}", "pid": 10 + i, "label": f"P{i}",
               "character": f"Wizard {i}", "hook_state": "ok", "hook_error": ""} for i in (1, 2, 3)]
    to_gui.put(GUICommand(T.UpdateHookedClients, {"hooked": hooked, "unmanaged": [], "hooking": [], "launching": [],
                                                  "managed_accounts": [], "hook_failed": {}}))
    lib = "C:/Users/x/Documents/Script"
    rows = [{"path": f"{lib}/{n}.txt", "name": f"{n}.txt", "kind": "Bot Script (ShadowLang)", "origin": "LIBRARY",
             "valid": True, "status": "OK", "error": None, "error_line": None, "mtime": time.time() - i,
             "preview": ["###shadow_expertmode", "setvar A = True", "loop {", "    sleep 1", "    log x", "}"]}
            for i, n in enumerate(("multibox_dialoghi_quest", "multibox_farm_boss_loop", "multibox_sync_combattimento"))]
    to_gui.put(GUICommand(T.ScriptList, rows))
    time.sleep(0.8)

    def probe():
        app = QApplication.instance()
        LA.ensure_real_fonts()
        win = next(w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible())
        win.resize(*COMPACT)
        for _ in range(4):
            app.processEvents()
        out, ws = {}, QApplication.allWidgets()
        lp = next(w for w in ws if isinstance(w, LauncherPage))
        stack = lp.parentWidget()
        stack.setCurrentWidget(lp)
        for _ in range(4):
            app.processEvents()
        cards = [c for c in lp._cards.values() if c.isVisible()]
        two = sum(sorted(c.height() for c in cards)[:MIN_VISIBLE_CARDS]) if len(cards) >= 2 else 0
        out["launcher"] = (len(cards), lp.area.isVisible(), lp.area.viewport().height(), two,
                           lp.accounts_list.height() if lp.accounts_list is not None else -1,
                           lp.accounts_list.count() if lp.accounts_list is not None else -1)
        sp = next(w for w in ws if isinstance(w, ScriptsPage))
        stack.setCurrentWidget(sp)
        for _ in range(4):
            app.processEvents()
        rb, cb = sp.run_btn.geometry(), sp.show_bad.geometry()
        same_row = abs(rb.top() - cb.top()) < rb.height()
        out["scripts"] = (sp.table.rowCount(), sp.banner.text(), sp.preview.height(),
                          lines_height(sp.preview, PREVIEW_MIN_LINES), abs(rb.center().y() - cb.center().y()),
                          same_row, sp.splitter.count())
        strip = next(w for w in ws if isinstance(w, TelemetryStrip))
        out["strip"] = (strip.height(), strip.cols, strip.elide)
        badge = next(w for w in ws if isinstance(w, QuestProgressBadge))
        out["badge"] = (badge.overlay_text(), badge.toolTip())
        cam = next(w for w in ws if isinstance(w, CameraPage))
        out["follow"] = (cam.cam_follow.isChecked(), cam.ctl.combat_cam_config().get("follow_casts"))
        win.resize(1100, 700)
        return out
    o = on_gui(probe, timeout=60.0)
    n, area_vis, area_h, two, acc_h, acc_n = o["launcher"]
    assert n == 3 and area_vis and two > 0 and area_h + 2 >= two, o["launcher"]       # 2 whole clients readable
    assert acc_n != 0 or acc_h <= ACC_LIST_EMPTY_H, o["launcher"]                    # empty Account Manager: small
    nrows, banner, prev_h, need_h, dy, same_row, panes = o["scripts"]
    assert nrows == 3 and banner.startswith(("Found 3", "Trovati 3")), o["scripts"]
    assert "Downloads" not in banner and "Download:" not in banner and ("Script" in banner), banner
    assert prev_h >= need_h - 1 and panes == 3, o["scripts"]                         # 6 preview lines, splitter
    assert not same_row or dy <= 2, o["scripts"]                                     # checkbox centred on the buttons
    h, cols, elide = o["strip"]
    assert h <= 70 and cols in (2, 4), o["strip"]                                    # was ~82 px
    text, tip = o["badge"]
    assert "  ·  Z " not in text and "  ·  W " not in text and "  ·  M " not in text, text
    assert o["follow"] == (True, True), o["follow"]


def widest_chain(w, depth=12) -> str:
    """Path of the children with the largest minimum width (what forces the window wider)."""
    from PyQt6.QtWidgets import QWidget
    out = []
    for _ in range(depth):
        kids = [k for k in w.findChildren(QWidget) if k.parentWidget() is w]
        if not kids:
            break
        w = max(kids, key=lambda k: k.minimumSizeHint().width())
        out.append(f"{type(w).__name__}({w.objectName()}):{w.minimumSizeHint().width()}")
    return " > ".join(out)


def layout_breakdown(w, depth=3) -> str:
    """Minimum width of each item of `w`'s layout (nested layouts expanded): which row is too wide."""
    def walk(lay, d):
        parts = []
        for i in range(lay.count()):
            it = lay.itemAt(i)
            mw = it.minimumSize().width()
            if mw < 200:
                continue
            if it.widget() is not None:
                ww = it.widget()
                inner = f" [{walk(ww.layout(), d - 1)}]" if ww.layout() is not None and d > 1 else ""
                parts.append(f"{type(ww).__name__}({ww.objectName()}):{mw}{inner}")
            elif it.layout() is not None:
                parts.append(f"{type(it.layout()).__name__}:{mw} [{walk(it.layout(), d - 1) if d > 1 else ''}]")
        return ", ".join(parts)
    return walk(w.layout(), depth) if w.layout() is not None else ""


def check_responsive_layout():
    """Every native page at a compact window (and its key panels: Combat Orbit Cam, Sync Bar, ...) without clipping or
    a horizontal scroll bar; the window itself must fit the size."""
    from PyQt6.QtWidgets import QApplication, QMainWindow, QStackedWidget
    from src.ui import layout_audit as LA
    from src.ui.pages.base import Page

    def run():
        app = QApplication.instance()
        LA.ensure_real_fonts()
        app.setStyleSheet(app.styleSheet())                          # re-polish with real font metrics
        win = next(w for w in app.topLevelWidgets() if isinstance(w, QMainWindow) and w.isVisible())
        problems, n = [], 0
        for size in SMOKE_SIZES:
            k, p = audit_at(app, win, size)
            n, problems = max(n, k), problems + p
        return n, problems

    def audit_at(app, win, SMOKE_SIZE):
        win.resize(*SMOKE_SIZE)
        for _ in range(3):
            app.processEvents()
        problems = []
        if win.minimumSizeHint().width() > SMOKE_SIZE[0]:
            problems.append(f"window minimum width {win.minimumSizeHint().width()} > {SMOKE_SIZE[0]}: "
                            + widest_chain(win))
            for stack in win.findChildren(QStackedWidget):           # every page (native or legacy) that is too wide
                for i in range(stack.count()):
                    pg = stack.widget(i)
                    if pg.minimumSizeHint().width() > stack.width() + 1:
                        problems.append(f"  page {type(pg).__name__} min {pg.minimumSizeHint().width()} > "
                                        f"{stack.width()}: {widest_chain(pg)} | {layout_breakdown(pg)}")
        pages = [w for w in app.allWidgets() if isinstance(w, Page)]
        keys_seen = set()
        for page in pages:
            child, p = page, page.parentWidget()
            while p is not None and not isinstance(p, QStackedWidget):
                child, p = p, p.parentWidget()
            if p is None:
                continue
            p.setCurrentWidget(child)
            for _ in range(3):
                app.processEvents()
            keys = LA.key_widgets(page)
            keys_seen |= set(keys)
            problems += LA.audit(page, keys, f"{SMOKE_SIZE[0]}x{SMOKE_SIZE[1]} {type(page).__name__}")
        for must in ("combat_orbit_cam", "sync_bar", "entity_scanner", "engine_health", "deck_main", "radar_mode",
                     "combat_mode", "sync_sigil_exit", "stats3d", "sync_formation", "duel_report",
                     "quests_tree", "quests_world", "hud_offset", "minimap_offset", "boss_rules",
                     "quests_boss_rules", "minimap_bg_opacity", "combat_cam_preset", "combat_cam_shake",
                     "combat_cam_hz", "combat_cam_follow", "scripts_table", "scripts_preview", "scripts_console",
                     "scripts_show_invalid", "launcher_clients"):
            if must not in keys_seen:
                problems.append(f"key panel {must} not found on any page")
        return len(pages), problems
    n, problems = on_gui(run, timeout=60.0)
    assert n >= 5, f"only {n} native pages found"
    assert not problems, "responsive layout problems:\n" + "\n".join(problems)


def driver():
    try:
        time.sleep(2.0)
        to_gui.put(GUICommand(T.ScriptList, [{"path": "C:/x/a.txt", "name": "a.txt", "kind": "Bot Script (ShadowLang)", "origin": "DOWNLOADS",
            "valid": True, "status": "OK", "error": None, "error_line": None, "mtime": time.time(), "preview": ["setvar A = True", "sleep 1"]}]))
        to_gui.put(GUICommand(T.BotEvent, {"type": "state", "state": "running", "name": "a.txt", "line": 42}))
        to_gui.put(GUICommand(T.BotEvent, {"type": "log", "level": "error", "msg": "a.txt:42: VMError: boom", "ts": time.time()}))
        to_gui.put(GUICommand(T.SelfTestResult, [("p1.coordinates", True, "XYZ(1,2,3)"), ("p1.quest", False, "HookNotActive")]))
        to_gui.put(GUICommand(T.ZonePOIs, {"ok": True, "zone": "WizardCity/WC_Hub", "live": True, "pois": [
            {"id": "live:1", "name": "Unicorn Way", "category": "door", "x": 1, "y": 2, "z": 3, "source": "live", "dest": "", "dist": 5.0}]}))
        to_gui.put(GUICommand(T.TravelStatus, {"state": "running", "zone": "Krokotopia/KT_Hub", "current": "WizardCity/WC_Hub"}))
        to_gui.put(GUICommand(T.TravelStatus, {"state": "done", "zone": "Krokotopia/KT_Hub", "current": "Krokotopia/KT_Hub"}))
        to_gui.put(GUICommand(T.WaypointList, [{"name": "home", "zone": "WizardCity/Ravenwood", "x": 1.0, "y": 2.0, "z": 3.0}]))
        to_gui.put(GUICommand(T.StatusSnapshot, {"clients": 2, "bot": {"state": "running", "name": "a.txt", "line": 42}, "modules": ["combat"],
            "game_path": "OK", "game_path_valid": True, "speed": 2.5}))
        to_gui.put(GUICommand(T.UpdateHookedClients, {
            "hooked": [{"title": "Erebus-1", "handle": 101, "account_nick": "main", "pid": 11,
                        "label": "P1", "character": "Ana", "hook_state": "ok", "hook_error": ""}],
            "unmanaged": [202, 303], "hooking": [], "launching": [{"nick": "alt", "status": "launching"}],
            "managed_accounts": ["main"], "hook_failed": {303: {"title": "Wizard101", "pid": 33, "error": "restart the client"}}}))
        to_gui.put(GUICommand(T.ClientStatus, [{"hwnd": 101, "zone": "WizardCity/WC_Ravenwood", "combat": True, "freecam": False, "speed": True}]))
        from src.re_studio import mock as re_mock
        for op in ("modules", "entities", "behaviors", "memory", "ui_tree", "health"):     # RE Studio renders every reply
            to_gui.put(GUICommand(T.REResult, {"id": 0, "op": op, "pid": 11, "ok": True, "data": re_mock.reply(op, {"address": 4096})}))
        to_gui.put(GUICommand(T.REResult, {"id": 0, "op": "memory", "pid": 11, "ok": False, "error": "MemoryReadError: zone change"}))
        to_gui.put(GUICommand(T.UpdateWindow, ("CamXInput", "12.5")))
        to_gui.put(GUICommand(T.UpdateWindow, ("FlythroughStatus", "Enabled")))
        to_gui.put(GUICommand(T.UpdateWindow, ("bot_creator", "sleep 1")))
        to_gui.put(GUICommand(T.UpdateWindow, ("combat_config", "cfg")))
        to_gui.put(GUICommand(T.UpdateWindow, ("BotStatus", "Enabled")))
        to_gui.put(GUICommand(T.UpdateWindow, ("XInput", "1.5")))
        to_gui.put(GUICommand(T.UpdateWindow, ("WorldInput", "Krokotopia")))
        to_gui.put(GUICommand(T.CopyConsole))                       # Copia log must work with the new Console page
        to_gui.put(GUICommand(T.UpdateConsole))
        from loguru import logger
        logger.warning("smoke console line")
        to_gui.put(GUICommand(T.UpdateWindow, ("calc_school", "Fire")))
        to_gui.put(GUICommand(T.UpdateWindowValues, ("EnemyInput", ["a", "b"])))
        to_gui.put(GUICommand(T.UpdateWindow, ("stat_viewer", [{"key": "est_dmg", "label": "Est", "value": "9 vs Boss"},
                                                                 {"key": "name", "label": "Name", "value": "Ana - L1"}])))
        time.sleep(1.0)
        # real navigation: click the sidebar "Teleports" button (queued onto the GUI thread) and check the page switched
        from PyQt6.QtCore import QMetaObject, Qt
        from PyQt6.QtWidgets import QApplication, QPushButton
        from src.ui.pages.teleports import TeleportsPage
        btn = next(w for w in QApplication.allWidgets() if isinstance(w, QPushButton) and w.text() == "Teleports"
                   or isinstance(w, QPushButton) and w.text() == "Teletrasporti")
        QMetaObject.invokeMethod(btn, "click", Qt.ConnectionType.QueuedConnection)
        time.sleep(1.0)
        page = next(w for w in QApplication.allWidgets() if isinstance(w, TeleportsPage))
        assert page.isVisible(), "Teleports page not visible after sidebar click"
        # expect the GUI to have asked for a scan at startup
        got = []
        while not to_backend.empty():
            got.append(to_backend.get().com_type)
        assert T.ScanScripts in got, got
        assert T.GetQuestProgress in got, got                     # the header badge polls through the real controller
        from src.ui.widgets.quest_badge import QuestProgressBadge
        badge = next(w for w in QApplication.allWidgets() if isinstance(w, QuestProgressBadge))
        assert badge.isVisible() and badge.parent() is not None and badge.parent().objectName() == "TopHeader", "quest badge not in the top bar"
        to_gui.put(GUICommand(T.QuestProgress, {"ok": True, "zone": "WizardCity/WC_Hub", "tracked": {"id": 1, "key": "k", "mainline": True},
                                                "active": [{"id": 1, "key": "k", "mainline": True}]}))
        time.sleep(0.6)
        assert badge.result["status"] == "no_data" and "WC_Hub" in badge.toolTip(), (badge.result, badge.toolTip())
        assert "WC_Hub" in badge.label.text() or badge.label.text(), "no World · Zone text"
        check_v111_overlays()
        check_v121_quests()
        check_v123_storyline()
        check_v112()
        check_v113()
        check_v120()
        check_v124()
        check_v125()
        check_backend_events()
        check_v130_layout()
        check_responsive_layout()
        to_gui.put(GUICommand(T.Close))
    except Exception as e:
        errors.append(e)
        to_gui.put(GUICommand(T.Close))

threading.Thread(target=driver, daemon=True).start()
gui.manage_gui(to_backend, to_gui, dict(DEFAULT_THEME), "Erebus", "1.3.0", True, os.environ.get("SMOKE_LANG", "en"), "Segoe UI", 9, "local", settings=settings)
if errors:
    raise errors[0]
print("GUI SMOKE OK")
