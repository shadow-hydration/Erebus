"""Shell widgets: status bar, click-through HUD, global hotkeys/overlay toggle, command palette."""
from __future__ import annotations

import ctypes
import re
import sys
from ctypes import wintypes
from typing import Callable

from PyQt6.QtCore import QAbstractNativeEventFilter, QEvent, QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (
    QApplication, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QVBoxLayout, QWidget,
)

from src import design
from src.gui import palette
from src.gui.commands import GUICommand

# ---------------------------------------------------------------------------- status bar


class StatusBar(QWidget):
    """Fixed bottom row: Clients | Bot | Modules | Game path."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(20)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 0, 6, 0)
        lay.setSpacing(0)
        self.setStyleSheet(f"QWidget {{ background: {design.BG}; border-top: 1px solid {design.BORDER}; }}"
                           f"QLabel {{ border: none; font-family: {design.MONO_FONT}; font-size: 8pt; }}")
        self.clients = QLabel("clients 0")
        self.bot = QLabel("bot idle")
        self.modules = QLabel("modules -")
        self.path = QLabel("game path ?")
        for i, w in enumerate((self.clients, self.bot, self.modules)):
            lay.addWidget(w)
            sep = QLabel("  |  ")
            sep.setStyleSheet(f"QLabel {{ color: {design.BORDER}; }}")
            lay.addWidget(sep)
        lay.addWidget(self.path, 1)
        self._color(self.clients, design.TEXT_MUTED)

    @staticmethod
    def _color(label: QLabel, color: str):
        label.setStyleSheet(f"QLabel {{ color: {color}; border: none; font-family: {design.MONO_FONT}; font-size: 8pt; }}")

    def update_snapshot(self, s: dict):
        n = s.get("clients", 0)
        self.clients.setText(f"clients {n}")
        self._color(self.clients, design.OK if n else design.TEXT_MUTED)
        b = s.get("bot", {})
        st = b.get("state", "idle")
        line = f":{b['line']}" if b.get("line") else ""
        self.bot.setText(f"bot {st}" + (f" {b.get('name', '')}{line}" if st in ("running", "paused", "error") else ""))
        self._color(self.bot, {"running": design.ACCENT, "paused": design.WARN, "error": design.ERR}.get(st, design.TEXT_MUTED))
        mods = s.get("modules") or []
        self.modules.setText("modules " + (",".join(mods) if mods else "-"))
        self._color(self.modules, design.TEXT if mods else design.TEXT_MUTED)
        ok = s.get("game_path_valid")
        self.path.setText("game path " + ("OK" if ok else "NOT FOUND"))
        self.path.setToolTip(s.get("game_path", ""))
        self._color(self.path, design.OK if ok else design.ERR)


# ---------------------------------------------------------------------------- HUD

_GWL_EXSTYLE = -20
_WS_EX_LAYERED, _WS_EX_TRANSPARENT, _WS_EX_TOOLWINDOW, _WS_EX_NOACTIVATE = 0x80000, 0x20, 0x80, 0x08000000


def make_click_through(widget: QWidget):
    """Add WS_EX_LAYERED | TRANSPARENT | TOOLWINDOW | NOACTIVATE so clicks fall through to the game."""
    set_click_through(widget, True)


def click_through_exstyle(ex: int, on: bool) -> int:
    """Extended style for a click-through (on) or grabbable (off) overlay. TOOLWINDOW | NOACTIVATE stay in both modes:
    an unlocked overlay can be dragged without stealing the game's focus or showing up in the taskbar."""
    keep = ex | _WS_EX_LAYERED | _WS_EX_TOOLWINDOW | _WS_EX_NOACTIVATE
    return keep | _WS_EX_TRANSPARENT if on else keep & ~_WS_EX_TRANSPARENT


def set_click_through(widget: QWidget, on: bool):
    """Toggle mouse transparency of a top-level overlay (Qt flag + the Win32 extended style)."""
    widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, on)
    if sys.platform != "win32" or QApplication.platformName() != "windows":    # offscreen (tests): no real HWND
        return
    hwnd = int(widget.winId())
    u32 = ctypes.windll.user32
    get = getattr(u32, "GetWindowLongPtrW", u32.GetWindowLongW)
    setw = getattr(u32, "SetWindowLongPtrW", u32.SetWindowLongW)
    get.restype = ctypes.c_ssize_t
    setw.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    setw.restype = ctypes.c_ssize_t
    ex = get(wintypes.HWND(hwnd), _GWL_EXSTYLE)
    setw(wintypes.HWND(hwnd), _GWL_EXSTYLE, click_through_exstyle(ex, on))


def status_text(s: dict) -> str:
    """`CLI n  BOT idle  SPD off` - shared by the HUD and the persistent top bar of the main window."""
    b = s.get("bot", {})
    st = b.get("state", "idle")
    bot = "idle" if st in ("idle", "stopped") else f"{st} {b.get('name', '')}" + (f":{b['line']}" if b.get("line") else "")
    spd = s.get("speed")
    return f"CLI {s.get('clients', 0)}  BOT {bot}  SPD " + (f"x{spd:g}" if spd else "off")


HUD_BG_MAX = 0.8                 # slider ceiling of `hud_bg_opacity` (Settings -> Overlays)
HUD_TEXT = "#F2F4F8"


def clamp_hud_bg(v) -> float:
    """Stored `hud_bg_opacity` -> 0..HUD_BG_MAX (anything malformed -> 0, the transparent default)."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 0.0
    if f != f:
        return 0.0
    return round(min(HUD_BG_MAX, max(0.0, f)), 2)


class HudLabel(QLabel):
    """HUD text drawn with a dark outline, so it stays readable over bright game scenes even with a fully
    transparent background (v1.1.2). The optional background is a rounded plate whose alpha follows
    `hud_bg_opacity`; at 0 nothing but the outlined text is painted."""

    PAD_X, PAD_Y = 10, 4

    def __init__(self, text: str = ""):
        super().__init__(text)
        self.bg_opacity = 0.0

    def set_bg_opacity(self, v: float):
        self.bg_opacity = clamp_hud_bg(v)
        self.update()

    def sizeHint(self):
        s = super().sizeHint()
        s.setWidth(s.width() + 2 * self.PAD_X + 2)
        s.setHeight(s.height() + 2 * self.PAD_Y + 2)
        return s

    def minimumSizeHint(self):
        return self.sizeHint()

    def bg_color(self) -> QColor:
        return QColor(8, 10, 14, int(round(255 * self.bg_opacity)))

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)     # v1.3.0: never paint over the
        p.fillRect(self.rect(), Qt.GlobalColor.transparent)                      # previous text (no ghost labels)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if self.bg_opacity > 0:
            p.setPen(QPen(QColor(255, 255, 255, int(48 * min(1.0, self.bg_opacity / 0.5))), 1))
            p.setBrush(self.bg_color())
            p.drawRoundedRect(r, 6, 6)
        fm = self.fontMetrics()
        path = QPainterPath()
        y = (self.height() + fm.ascent() - fm.descent()) / 2
        path.addText(QPointF(self.PAD_X + 1, y), self.font(), self.text())
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(0, 0, 0, 220), 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                      Qt.PenJoinStyle.RoundJoin))
        p.drawPath(path)                                          # outline first ...
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(HUD_TEXT))
        p.drawPath(path)                                          # ... then the fill on top
        p.end()


class Hud(QWidget):
    """Bar shown over the game while the Erebus window is hidden: `CLI n  BOT x  SPD y  |  <World d/t · Zone d/t>`.

    v1.1.1: anchored at the TOP-LEFT of the game window - the old top-right anchor sat on the caption buttons (_ □ ×)
    of the game / any maximised window and cut the zone name. v1.2.1: default offset (124, 8) so the bar no longer
    covers Wizard101's Crown Shop button in that corner; `hud_offset_x` / `hud_offset_y` (Settings -> Overlays,
    applied live) move it anywhere. Text elided only when it would run past the game window's right edge.
    Click-through while locked (`hud_locked`, default); unlocked it can be dragged and `moved` reports the new
    offset (Settings has a reset)."""
    moved = pyqtSignal(object)                 # (dx, dy) from the anchor's top-left, after a drag

    def __init__(self):
        flags = (Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                 | Qt.WindowType.WindowDoesNotAcceptFocus)
        super().__init__(None, flags)
        self.setObjectName("ErebusHud")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.label = HudLabel("")
        self.label.setObjectName("HudText")
        lay.addWidget(self.label)
        # v1.1.2: transparent by default (`hud_bg_opacity` 0); the text outline keeps it readable on any scene
        self.setStyleSheet(
            "#ErebusHud { background: transparent; }"
            f"#HudText {{ color: {HUD_TEXT}; font-family: {design.MONO_FONT}; font-size: 9pt; font-weight: 600;"
            " background: transparent; border: none; padding: 0; }")
        from src import overlay_prefs as OP
        self.offset = OP.HUD_DEFAULT_OFFSET
        self.locked = True
        self._anchor_rect: tuple[int, int, int, int] | None = None
        self._drag = None
        self._status = ""
        self._extra = ""
        self.update_snapshot({})

    @property
    def bg_opacity(self) -> float:
        return self.label.bg_opacity

    def configure(self, offset=None, locked: bool | None = None, bg_opacity=None):
        from src import overlay_prefs as OP
        if bg_opacity is not None:
            self.label.set_bg_opacity(bg_opacity)
        if offset is not None:
            self.offset = OP.hud_offset(offset)
        if locked is not None and bool(locked) != self.locked:
            self.locked = bool(locked)
            if self.isVisible():
                set_click_through(self, self.locked)
            self.setCursor(Qt.CursorShape.ArrowCursor if self.locked else Qt.CursorShape.SizeAllCursor)
        if self.isVisible():
            self.anchor(self._anchor_rect)

    def update_snapshot(self, s: dict):
        self._status = status_text(s)
        self._render()

    def set_extra(self, text: str):
        """Quest counters / world · zone text shown after CLI / BOT / SPD (same text as the main window's top bar)."""
        self._extra = (text or "").strip()
        self._render()

    def text(self) -> str:
        return self._status + (f"   |   {self._extra}" if self._extra else "")

    def _render(self):
        from src import overlay_prefs as OP
        full = self.text()
        if self._anchor_rect is not None:
            limit = OP.hud_max_text_width(self._anchor_rect, self.offset)
            fm = self.label.fontMetrics()
            if fm.horizontalAdvance(full) > limit:          # only elide when it really cannot fit
                full = fm.elidedText(full, Qt.TextElideMode.ElideMiddle, limit)
        self.label.setText(full)
        self.label.setToolTip(self.text())
        self.adjustSize()

    def showEvent(self, e):  # apply native flags once the HWND exists (and again after a re-show)
        super().showEvent(e)
        set_click_through(self, self.locked)

    def anchor(self, rect: tuple[int, int, int, int] | None):
        """`offset` px from the TOP-LEFT of the given (x, y, w, h) rect (the game window), or of the primary screen."""
        from src import overlay_prefs as OP
        if rect is None:
            g = QApplication.primaryScreen().availableGeometry()
            rect = (g.x(), g.y(), g.width(), g.height())
        self._anchor_rect = tuple(rect)
        self._render()
        self.move(*OP.hud_position(self._anchor_rect, (self.width(), self.height()), self.offset))

    # ---- drag (unlocked only) ----
    def mousePressEvent(self, e):
        if not self.locked and e.button() == Qt.MouseButton.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag is not None and not self.locked:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, _e):
        if self._drag is not None and self._anchor_rect is not None:
            from src import overlay_prefs as OP
            self.offset = OP.hud_offset_from_pos(self._anchor_rect, (self.x(), self.y()))
            self.moved.emit(self.offset)
        self._drag = None


# ---------------------------------------------------------------------------- global hotkeys

_VK = {"insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23, "pause": 0x13, "scrolllock": 0x91,
       "pageup": 0x21, "pagedown": 0x22, "space": 0x20, "tab": 0x09}
_MODS = {"alt": 0x1, "ctrl": 0x2, "control": 0x2, "shift": 0x4, "win": 0x8}
WM_HOTKEY, MOD_NOREPEAT = 0x0312, 0x4000


def parse_hotkey(spec: str) -> tuple[int, int]:
    """'Ctrl+Alt+Insert' -> (modifiers, vk). Raises ValueError on unknown keys."""
    mods, vk = 0, None
    for part in [p.strip().lower() for p in spec.split("+") if p.strip()]:
        if part in _MODS:
            mods |= _MODS[part]
        elif part in _VK:
            vk = _VK[part]
        elif re.fullmatch(r"f([1-9]|1[0-9]|2[0-4])", part):
            vk = 0x70 + int(part[1:]) - 1
        elif len(part) == 1 and part.isalnum():
            vk = ord(part.upper())
        else:
            raise ValueError(f"unknown key {part!r} in hotkey {spec!r}")
    if vk is None:
        raise ValueError(f"no key in hotkey {spec!r}")
    return mods, vk


def _user32():
    return ctypes.windll.user32


class GlobalHotkeys(QAbstractNativeEventFilter):
    def __init__(self):
        super().__init__()
        self._cbs: dict[int, Callable[[], None]] = {}
        self._slots: dict[str, tuple[int, str, Callable[[], None]]] = {}   # slot -> (id, spec, cb)
        self._next = 1

    def _register(self, spec: str, cb: Callable[[], None]) -> int | None:
        mods, vk = parse_hotkey(spec)
        hid = self._next
        if not _user32().RegisterHotKey(None, hid, mods | MOD_NOREPEAT, vk):
            return None  # already taken by another app
        self._next += 1
        self._cbs[hid] = cb
        return hid

    def register(self, spec: str, cb: Callable[[], None], slot: str | None = None) -> bool:
        """With `slot`, the slot's previous hotkey is released first (never two callbacks per slot);
        if the new one cannot be taken, the previous one is restored and False is returned."""
        if sys.platform != "win32":
            return False
        if slot is None:
            return self._register(spec, cb) is not None
        parse_hotkey(spec)                                   # ValueError before touching the old hotkey
        old = self._slots.get(slot)
        if old is not None:
            self._release(slot)
        hid = self._register(spec, cb)
        if hid is None:
            if old is not None:
                back = self._register(old[1], old[2])
                if back is not None:
                    self._slots[slot] = (back, old[1], old[2])
            return False
        self._slots[slot] = (hid, spec, cb)
        return True

    def _release(self, slot: str):
        entry = self._slots.pop(slot, None)
        if entry is not None:
            _user32().UnregisterHotKey(None, entry[0])
            self._cbs.pop(entry[0], None)

    def unregister(self, slot: str):
        self._release(slot)

    def spec_of(self, slot: str) -> str | None:
        e = self._slots.get(slot)
        return e[1] if e else None

    def unregister_all(self):
        for hid in list(self._cbs):
            _user32().UnregisterHotKey(None, hid)
        self._cbs.clear()
        self._slots.clear()

    def nativeEventFilter(self, eventType, message):
        if eventType in (b"windows_generic_MSG", "windows_generic_MSG"):
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam in self._cbs:
                self._cbs[msg.wParam]()
                return True, 0
        return False, 0


def game_window_rect() -> tuple[int, int, int, int] | None:
    """(x, y, w, h) of the first Wizard101 window, or None."""
    try:
        from src.erebus_core.utils import get_all_wizard_handles
        handles = get_all_wizard_handles()
        if not handles:
            return None
        r = wintypes.RECT()
        if ctypes.windll.user32.GetWindowRect(wintypes.HWND(handles[0]), ctypes.byref(r)):
            return r.left, r.top, r.right - r.left, r.bottom - r.top
    except Exception:
        pass
    return None


# ---------------------------------------------------------------------------- command palette


class PaletteDialog(QDialog):
    def __init__(self, parent, get_scripts, get_waypoints, execute):
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self._get_scripts, self._get_waypoints, self._execute = get_scripts, get_waypoints, execute
        self.setStyleSheet(f"QDialog {{ background: {design.SURFACE}; border: 1px solid {design.BORDER}; }}")
        self.setFixedWidth(460)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(4)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("run <script> | stop bot | scan downloads | speed 2.5 | tp quest | tile 2 | profile farming | hud")
        self.edit.setStyleSheet(f"QLineEdit {{ font-family: {design.MONO_FONT}; border: 1px solid {design.ACCENT}; }}")
        self.list = QListWidget()
        self.list.setStyleSheet(f"QListWidget {{ font-family: {design.MONO_FONT}; }}")
        self.list.setFixedHeight(220)
        lay.addWidget(self.edit)
        lay.addWidget(self.list)
        self.edit.textChanged.connect(self._refresh)
        self.edit.installEventFilter(self)
        self.list.itemActivated.connect(lambda _: self._run())

    def open_palette(self):
        self.edit.clear()
        self._refresh()
        p = self.parent()
        if p is not None:
            g = p.geometry()
            self.move(g.x() + (g.width() - self.width()) // 2, g.y() + 40)
        self.show()
        self.raise_()
        self.activateWindow()
        self.edit.setFocus()

    def _refresh(self):
        self._actions = palette.query(self.edit.text(), self._get_scripts(), self._get_waypoints())
        self.list.clear()
        for a in self._actions:
            self.list.addItem(a.key)
        if self._actions:
            self.list.setCurrentRow(0)

    def _run(self):
        r = self.list.currentRow()
        if 0 <= r < len(self._actions):
            a = self._actions[r]
            self.close()
            self._execute(a)

    def eventFilter(self, obj, ev):
        if obj is self.edit and ev.type() == QEvent.Type.KeyPress:
            k = ev.key()
            if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._run()
                return True
            if k == Qt.Key.Key_Escape:
                self.close()
                return True
            if k in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                d = 1 if k == Qt.Key.Key_Down else -1
                self.list.setCurrentRow(max(0, min(self.list.count() - 1, self.list.currentRow() + d)))
                return True
        return super().eventFilter(obj, ev)
