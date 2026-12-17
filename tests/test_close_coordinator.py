"""Native close (X / Alt+F4 / taskbar) -> 2-phase close with watchdog; never deadlocks."""
import queue

import pytest
from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import QApplication, QMainWindow, QWidget

from src.gui.closing import CloseCoordinator, CLOSING_SUFFIX


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _setup(app, timeout_ms=150):
    win = QMainWindow(); win.setWindowTitle("T"); win.show()
    side = QWidget(); side.show()                      # secondary window (HUD/overlay stand-in)
    sent, quits, stopped = queue.Queue(), [], []
    c = CloseCoordinator(win, lambda: sent.put("AttemptedClose"), lambda: quits.append(1),
                         lambda: (stopped.append(1), side.close()), timeout_ms=timeout_ms)
    win.closeEvent = c.handle_close_event
    return win, side, c, sent, quits, stopped


def _pump(app, ms):
    import time
    end = time.time() + ms / 1000
    while time.time() < end:
        QCoreApplication.processEvents()
        time.sleep(0.005)


def test_close_with_normal_backend(app):
    win, side, c, sent, quits, stopped = _setup(app)
    win.close()
    assert win.isVisible() and sent.get_nowait() == "AttemptedClose"      # phase 1: still open, feedback shown
    assert win.windowTitle() == "T" + CLOSING_SUFFIX
    c.backend_done()                                                      # backend unhooked in time
    assert not win.isVisible() and not side.isVisible()
    assert quits == [1] and stopped == [1] and c.accepted and not c.forced
    _pump(app, 300)
    assert quits == [1]                                                   # watchdog was cancelled


def test_close_with_silent_backend_watchdog(app):
    win, side, c, sent, quits, stopped = _setup(app, timeout_ms=100)
    win.close()
    assert win.isVisible()
    _pump(app, 500)                                                       # backend never answers
    assert not win.isVisible() and not side.isVisible()
    assert c.forced and quits == [1] and stopped == [1]


def test_second_close_forces_immediately(app):
    win, side, c, sent, quits, stopped = _setup(app, timeout_ms=60000)
    win.close(); assert win.isVisible()
    win.close()                                                           # 2nd click on X
    assert not win.isVisible() and c.forced and quits == [1]


def test_backend_queue_failure_does_not_hang(app):
    win = QMainWindow(); win.show(); quits = []
    def boom(): raise RuntimeError("queue dead")
    c = CloseCoordinator(win, boom, lambda: quits.append(1))
    win.closeEvent = c.handle_close_event
    win.close()
    assert not win.isVisible() and c.forced and quits == [1]


def test_backend_gets_shutdown_command_immediately_and_default_wait_is_5s(app):
    from src.gui import closing
    assert closing.CLOSE_TIMEOUT_MS == 5000
    win, side, c, sent, quits, stopped = _setup(app, timeout_ms=closing.CLOSE_TIMEOUT_MS)
    win.close()
    assert sent.get_nowait() == "AttemptedClose" and not quits       # command sent on first click, no forced quit yet
    c.backend_done()
