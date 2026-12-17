"""Live Speedhack slider: persists, pushes SetSpeed immediately (debounced while dragging), stays in sync."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import queue
import time

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import QApplication

from src import speed as sp
from src.gui.commands import GUICommandType as T
from src.ui import theme
from src.ui.controller import MockController, QueueController
from src.ui.pages.hotkeys import HotkeysPage
from src.ui.pages.settings import SettingsPage
from src.ui.widgets.speed_slider import DEBOUNCE_MS, SpeedSlider

_KEEP = []


def _app():
    app = QApplication.instance() or QApplication([])
    _KEEP[:] = [app]
    app.setStyleSheet(theme.build_qss())
    return app


class _Settings:
    def __init__(self, **kw): self.d = dict(kw)
    def get_setting(self, k): return self.d.get(k)
    def set_settings(self, c): self.d.update(c)


def _live(speed=None):
    _app()
    q = queue.Queue()
    ctl = QueueController(q, _Settings(**({"speed_multiplier": speed} if speed is not None else {})))
    return ctl, q


def _drain(q):
    out = []
    while not q.empty():
        out.append(q.get_nowait())
    return out


def _pump(ms):
    end = time.time() + ms / 1000
    while time.time() < end:
        QCoreApplication.processEvents(); time.sleep(0.005)


def test_helpers():
    assert sp.speed_to_raw(1.0) == 0 and sp.speed_to_raw(2.0) == 100 and sp.speed_to_raw(2.25) == 125 and sp.speed_to_raw(5) == 400
    assert sp.clamp_speed(0.2) == 1.0 and sp.clamp_speed(99) == 10.0 and sp.clamp_speed(2.6) == 2.5 and sp.clamp_speed("x") == 2.0
    assert sp.clamp_speed(3.3, 0.1, 50, snap=False) == 3.3


def test_saved_value_loaded_and_default():
    ctl, _ = _live(3.5); s = SpeedSlider(ctl)
    assert s.value() == 3.5 and s.readout.text() == "3.50x"
    ctl2, _ = _live(); assert SpeedSlider(ctl2).value() == 2.0
    ctl3, _ = _live(5.0); assert SpeedSlider(ctl3).value() == 5.0          # legacy saved default is honoured
    assert s.slider.minimum() == 4 and s.slider.maximum() == 40 and s.readout.width() == 52


def test_preset_persists_and_sends_setspeed_immediately():
    ctl, q = _live(2.0); s = SpeedSlider(ctl)
    s.presets[3].click()
    cmds = _drain(q)
    assert [(c.com_type, c.data) for c in cmds] == [(T.SetSpeed, 3.0)]
    assert ctl.setting("speed_multiplier") == 3.0 and s.readout.text() == "3.00x"


def test_drag_is_debounced_and_final_value_sent_once():
    ctl, q = _live(2.0); s = SpeedSlider(ctl)
    s.slider.setSliderDown(True)
    for raw in (9, 10, 11, 12):                                  # 2.25 .. 3.0
        s.slider.setValue(raw)
    assert q.empty() and s.readout.text() == "3.00x"             # label follows live, nothing sent yet
    _pump(DEBOUNCE_MS + 120)
    cmds = _drain(q)
    assert [(c.com_type, c.data) for c in cmds] == [(T.SetSpeed, 3.0)]
    assert ctl.setting("speed_multiplier") == 3.0
    s.slider.setSliderDown(False)


def test_keyboard_step_sends_immediately_and_quarter_steps():
    ctl, q = _live(2.0); s = SpeedSlider(ctl)
    s.slider.setValue(9)
    assert [(c.com_type, c.data) for c in _drain(q)] == [(T.SetSpeed, 2.25)] and s.readout.text() == "2.25x"


def test_controls_page_hosts_slider_settings_has_no_speed_duplicate():
    ctl = MockController(); _app()
    page = HotkeysPage(ctl, widget_tags={})
    assert isinstance(page.speed_slider, SpeedSlider)
    sets = SettingsPage(ctl)
    page.speed_slider.presets[5].click()
    assert ctl.setting("speed_multiplier") == 5.0 and "speed_multiplier" not in sets.w
    ctl.set_setting("speed_multiplier", 1.5)                      # change from elsewhere moves the slider
    assert page.speed_slider.value() == 1.5
    assert "toggle_speed" in page.static_ids and any(k.lower() == "speedhackstatus" for k in page.widget_tags)   # existing contract intact
