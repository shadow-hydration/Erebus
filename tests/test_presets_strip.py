"""Phase 3: Quick Presets (apply / save / load / All Off) and the live Client Status strip (0, 1, 2 clients)."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import queue

from loguru import logger
from PyQt6.QtWidgets import QApplication

from src import client_status as cs
from src import i18n, presets
from src.gui.commands import GUICommand, GUICommandType as T
from src.ui import theme
from src.ui.controller import MockController, QueueController
from src.ui.pages.hotkeys import HotkeysPage
from src.win_focus import focus_window

_KEEP = []


def _app():
    app = QApplication.instance() or QApplication([])
    _KEEP[:] = [app]
    app.setStyleSheet(theme.build_qss())
    return app


class _States:
    """Switch states the way the Controls page mirrors them: a trigger flips, like the real handlers."""
    def __init__(self, on=()): self.on = set(on)
    def __call__(self, aid): return aid in self.on
    def flip(self, aid): self.on ^= {aid}


class _Ctl(MockController):
    def __init__(self, states):
        super().__init__(); self.states = states

    def trigger(self, aid):
        super().trigger(aid); self.states.flip(aid)


def _triggers(ctl): return [e[1] for e in ctl.log if e[0] == "trigger"]


def test_duo_farming_and_solo_questing_apply_through_safe_handlers():
    st = _States(); ctl = _Ctl(st)
    done = presets.apply(ctl, presets.BUILTIN["duo_farming"], st, "Duo Farming")
    assert set(done) == {"toggle_speed", "toggle_drops", "toggle_dialogue", "toggle_combat"} == st.on
    assert ctl.target_for("speedhack") == "all"
    done = presets.apply(ctl, presets.BUILTIN["solo_questing"], st, "Solo Questing")
    assert done == ["toggle_questing"]                                  # speed / dialogue / combat already on: untouched
    assert ctl.target_for("speedhack") == "active" and "toggle_questing" in st.on and "toggle_drops" in st.on
    before = _triggers(ctl)
    assert presets.apply(ctl, presets.BUILTIN["solo_questing"], st, "Solo Questing") == [] and _triggers(ctl) == before


def test_all_off_turns_off_only_active_switches_and_speed_first():
    st = _States({"toggle_combat", "toggle_speed", "toggle_freecam", "toggle_sigil"}); ctl = _Ctl(st)
    done = presets.apply(ctl, presets.BUILTIN["all_off"], st, "All Off")
    assert set(done) == {"toggle_combat", "toggle_speed", "toggle_freecam", "toggle_sigil"} and not st.on
    assert done[:2] == ["toggle_freecam", "toggle_speed"]               # camera / speed leave the clients sane first
    assert presets.apply(ctl, presets.BUILTIN["all_off"], st, "All Off") == []


def test_apply_logs_and_survives_a_failing_action():
    lines = []
    sink = logger.add(lambda m: lines.append(str(m)), level="INFO")
    try:
        st = _States(); ctl = _Ctl(st)
        orig = ctl.trigger
        ctl.trigger = lambda aid: (_ for _ in ()).throw(RuntimeError("boom")) if aid == "toggle_drops" else orig(aid)
        done = presets.apply(ctl, presets.BUILTIN["duo_farming"], st, "Duo Farming")
    finally:
        logger.remove(sink)
    assert "toggle_drops" not in done and "toggle_combat" in done
    assert any("[preset] applied Duo Farming" in l for l in lines)


def test_custom_preset_save_and_load_roundtrip():
    st = _States({"toggle_questing", "toggle_combat"}); ctl = _Ctl(st)
    ctl.set_target("speedhack", "active")
    presets.save_custom(ctl, "Custom", presets.capture(ctl, st))
    loaded = presets.load_custom(ctl)["Custom"]
    assert loaded.toggles["toggle_questing"] and not loaded.toggles["toggle_speed"] and loaded.targets == {"speedhack": "active"}
    st2 = _States({"toggle_speed"}); ctl2 = _Ctl(st2); ctl2._s = ctl._s                      # same config, other session
    presets.apply(ctl2, presets.load_custom(ctl2)["Custom"], st2, "Custom")
    assert st2.on == {"toggle_questing", "toggle_combat"} and ctl2.target_for("speedhack") == "active"
    ctl._s["presets_custom"] = {"Custom": "garbage", "X": {"toggles": {"not_an_action": True}}}
    assert presets.load_custom(ctl) == {}                                                    # corrupt config never crashes


def test_presets_card_on_controls_page_mirrors_switches_and_localizes():
    _app(); i18n.set_language("en")
    ctl = MockController(); ctl.real_i18n = True
    page = HotkeysPage(ctl, widget_tags={})
    card = page.presets
    card.duo_btn.click()
    assert set(_triggers(ctl)) == {"toggle_speed", "toggle_drops", "toggle_dialogue", "toggle_combat"}
    assert card.status.text() == "Applied: Duo Farming"
    for aid in ("toggle_speed", "toggle_drops", "toggle_dialogue", "toggle_combat"):
        page.switches[aid].set_on(True)                                                       # backend confirms
    n = len(_triggers(ctl)); card.duo_btn.click()
    assert len(_triggers(ctl)) == n                                                           # already there: nothing flipped
    card.off_btn.click()
    assert len(_triggers(ctl)) == n + 4
    assert not card.custom_btn.isEnabled()
    card.save_btn.click()
    assert card.custom_btn.isEnabled() and "Custom" in presets.load_custom(ctl)
    i18n.set_language("it")
    assert card.duo_btn.text() == "Farming in coppia" and card.off_btn.text() == "Tutto spento" and card.save_btn.text() == "Salva attuale"
    i18n.set_language("en")


def test_client_strip_with_zero_one_and_two_clients():
    _app(); ctl = MockController(); ctl._raw[:] = []
    page = HotkeysPage(ctl, widget_tags={}); strip = page.client_strip
    ctl.clients_changed.emit(ctl.clients())
    assert not strip.empty.isHidden() and strip.rows == {}                                   # 0 clients: clean empty state
    ctl._raw.append(dict(hwnd=0x10, pid=1, index=1, character="Ana", hook_state="ok", hook_error=""))
    ctl.clients_changed.emit(ctl.clients())
    assert strip.empty.isHidden() and list(strip.rows) == [0x10] and strip.rows[0x10].name.text() == "Ana"
    assert strip.rows[0x10].zone.text() == "-"
    ctl._raw.append(dict(hwnd=0x20, pid=2, index=2, character="", hook_state="ok", hook_error=""))
    ctl._raw.append(dict(hwnd=0x30, pid=3, index=3, character="X", hook_state="failed", hook_error="e"))
    ctl.clients_changed.emit(ctl.clients())
    assert sorted(strip.rows) == [0x10, 0x20]                                                # failed clients are not shown
    assert strip.rows[0x20].name.text().startswith("Erebus")                      # no wizard yet: window title
    ctl.push_client_status([{"hwnd": 0x10, "zone": "WizardCity/WC_Ravenwood/WC_Bank", "combat": True, "freecam": False, "speed": True},
                            {"hwnd": 0x99, "zone": "ignored"}, {"nope": 1}])
    r = strip.rows[0x10]
    assert r.zone.text() == "WC_Bank" and r.badges["combat"].property("on") and r.badges["speed"].property("on")
    assert not r.badges["freecam"].property("on") and not strip.rows[0x20].badges["combat"].property("on")
    r.focus_btn.click(); assert ("focus", 0x10) in ctl.log
    ctl._raw[:] = [x for x in ctl._raw if x["hwnd"] != 0x20]
    ctl.clients_changed.emit(ctl.clients())
    assert list(strip.rows) == [0x10]


def test_queue_controller_routes_backend_client_status():
    _app()
    ctl = QueueController(queue.Queue(), type("S", (), {"get_setting": lambda s, k: None, "set_settings": lambda s, d: None})())
    seen = []
    ctl.client_status_changed.connect(lambda: seen.append(1))
    ctl.on_backend(GUICommand(T.ClientStatus, [{"hwnd": 5, "zone": "A/B", "combat": 1}]))
    assert seen == [1] and ctl.client_status(5).combat is True and ctl.client_status(6) is None


def test_client_status_helpers_and_backend_snapshot():
    assert cs.display_name("", "Erebus-1", "P1") == "Erebus-1" and cs.display_name("Ana", "t") == "Ana"
    assert cs.pretty_zone("WizardCity/WC_Ravenwood/Interiors/WC_Bank") == "WC_Bank" and cs.pretty_zone("") == ""

    class C:
        def __init__(self, h, combat=False): self.window_handle, self.combat_status = h, combat
    a, b = C(1, True), C(2)
    snap = cs.snapshot([a, b], zone_of=lambda c: {1: "Z1"}.get(c.window_handle), combat_of=lambda c: c.combat_status,
                       freecam_client=b, speed_on=True, speed_targets=[a])
    assert snap == [{"hwnd": 1, "zone": "Z1", "combat": True, "freecam": False, "speed": True},
                    {"hwnd": 2, "zone": "", "combat": False, "freecam": True, "speed": False}]
    assert cs.snapshot([a], zone_of=lambda c: "", combat_of=lambda c: False, freecam_client=None, speed_on=False,
                       speed_targets=[a])[0]["speed"] is False


def test_focus_window_helper_is_safe():
    calls = []

    class U:
        def __init__(self, alive=True, iconic=False, fg_ok=True): self.alive, self.iconic, self.fg_ok = alive, iconic, fg_ok
        def IsWindow(self, h): return self.alive
        def IsIconic(self, h): return self.iconic
        def ShowWindow(self, h, c): calls.append(("show", c))
        def SetForegroundWindow(self, h): calls.append(("fg", h)); return self.fg_ok
        def GetForegroundWindow(self): return 7
        def GetWindowThreadProcessId(self, h, p): return 1 if h == 7 else 2
        def AttachThreadInput(self, a, b, on): calls.append(("attach", on))
        def BringWindowToTop(self, h): calls.append(("top", h))
    assert focus_window(0, U()) is False and focus_window(5, U(alive=False)) is False
    assert focus_window(5, U(iconic=True)) is True and ("show", 9) in calls
    calls.clear(); assert focus_window(5, U(fg_ok=False)) is False and ("attach", True) in calls and ("attach", False) in calls
    class Boom(U):
        def IsWindow(self, h): raise OSError("x")
    assert focus_window(5, Boom()) is False
