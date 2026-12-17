"""Two-phase window close with a watchdog.

1st close request  -> ignore the event, show "Closing...", ask the backend to unhook, arm a watchdog.
backend answers    -> accept, quit.
watchdog fires / 2nd close request (X, Alt+F4, taskbar) -> force: accept immediately, quit.
A forced close never touches autobot_dirty.json, so a half-finished unhook is recovered at next start."""
from __future__ import annotations

from PyQt6.QtCore import QTimer

CLOSE_TIMEOUT_MS = 5000     # unhook (hooks, grace, autobot restore, verify) needs a few seconds
CLOSING_SUFFIX = " - Closing..."


class CloseCoordinator:
    def __init__(self, window, request_backend_close, quit_app, stop_all=None,
                 timeout_ms: int = CLOSE_TIMEOUT_MS, log=None):
        self.window = window
        self._ask_backend = request_backend_close
        self._quit = quit_app
        self._stop_all = stop_all or (lambda: None)
        self._log = log or (lambda msg: None)
        self.accepted = False      # True once the window may really close
        self.closing = False       # backend handshake in flight
        self.forced = False        # closed by watchdog / second click, not by the backend
        self._title = ""
        self._watchdog = QTimer(window)
        self._watchdog.setSingleShot(True)
        self._watchdog.setInterval(int(timeout_ms))
        self._watchdog.timeout.connect(self._on_timeout)

    # QMainWindow.closeEvent replacement
    def handle_close_event(self, event):
        if self.accepted:
            event.accept()
            return
        if self.closing:                         # second click while shutting down -> force
            self._finish(forced=True)
            event.accept()
            return
        event.ignore()
        self.closing = True
        self._title = self.window.windowTitle()
        self.window.setWindowTitle(self._title + CLOSING_SUFFIX)
        self._watchdog.start()
        try:
            self._ask_backend()
        except Exception as e:                   # backend queue broken: nothing to wait for
            self._log(f"close: backend request failed: {e!r}")
            self._finish(forced=True)
            event.accept()

    def backend_done(self):
        """Backend finished unhooking (GUICommandType.Close)."""
        self._finish(forced=False)
        self.window.close()

    def force(self):
        self._finish(forced=True)
        self.window.close()

    def _on_timeout(self):
        if not self.accepted:
            self._log("close: backend did not answer in time, forcing close")
            self.force()

    def _finish(self, forced: bool):
        if self.accepted:
            return
        self.accepted = True
        self.forced = forced
        self._watchdog.stop()
        try:
            self._stop_all()
        except Exception as e:
            self._log(f"close: stop_all error: {e!r}")
        self._quit()
