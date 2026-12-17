from __future__ import annotations

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from src.ui import theme
from src.ui.controller import ClientInfo
from src.ui.icons import icon
from src.ui.widgets.common import button
from src.i18n import t


class _Dot(QWidget):
    def __init__(self, color: str):
        super().__init__()
        self._c = color
        self.setFixedSize(8, 8)

    def set_color(self, c: str):
        self._c = c
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self._c))
        p.drawEllipse(0, 0, 8, 8)


class ClientCard(QFrame):
    hook_requested = pyqtSignal(int)
    retry_requested = pyqtSignal(int)
    unhook_requested = pyqtSignal(int)
    relaunch_requested = pyqtSignal(int, str)
    kill_requested = pyqtSignal(int)

    def __init__(self, info: ClientInfo):
        super().__init__()
        self.setObjectName("Card")
        self.hwnd = info.hwnd
        self.nick = info.nick
        root = QHBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(12)

        ico = QLabel()
        ico.setPixmap(icon("monitor", theme.TEXT_MUTED, 22).pixmap(QSize(22, 22)))
        ico.setFixedWidth(26)
        root.addWidget(ico, 0, Qt.AlignmentFlag.AlignTop)

        col = QVBoxLayout()
        col.setSpacing(3)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.title = QLabel(); self.title.setObjectName("CardTitle")
        self.label = QLabel(); self.label.setObjectName("Badge")
        top.addWidget(self.title); top.addWidget(self.label); top.addStretch(1)
        col.addLayout(top)

        self.char = QLabel(); self.char.setObjectName("Muted")
        col.addWidget(self.char)

        meta = QHBoxLayout(); meta.setSpacing(8)
        self.dot = _Dot(theme.TEXT_FAINT)
        self.state = QLabel()
        self.pid = QLabel(); self.pid.setObjectName("Mono")
        meta.addWidget(self.dot); meta.addWidget(self.state); meta.addSpacing(10); meta.addWidget(self.pid); meta.addStretch(1)
        col.addLayout(meta)

        self.err = QLabel(); self.err.setObjectName("ErrorText"); self.err.setWordWrap(True)
        col.addWidget(self.err)
        root.addLayout(col, 1)

        self.btn_hook = button(t("ui.hook"), "hook", primary=True)
        self.btn_retry = button(t("ui.retry"), "retry")
        self.btn_hook.clicked.connect(lambda: self.hook_requested.emit(self.hwnd))
        self.btn_retry.clicked.connect(lambda: self.retry_requested.emit(self.hwnd))
        btns = QVBoxLayout(); btns.setSpacing(6)
        btns.addWidget(self.btn_hook); btns.addWidget(self.btn_retry); btns.addStretch(1)
        root.addLayout(btns)

        def tool(name, tip, sig):
            b = QPushButton(); b.setObjectName("IconBtn"); b.setToolTip(tip)
            b.setIcon(icon(name, theme.TEXT_MUTED, 16)); b.setIconSize(QSize(16, 16))
            b.setCursor(Qt.CursorShape.PointingHandCursor); b.clicked.connect(sig)
            return b
        self.tool_relaunch = tool("relaunch", t("card.relaunch"), lambda: self.relaunch_requested.emit(self.hwnd, self.nick))
        self.tool_unhook = tool("eject", t("card.unhook"), lambda: self.unhook_requested.emit(self.hwnd))
        self.tool_kill = tool("power", t("card.kill"), lambda: self.kill_requested.emit(self.hwnd))
        tools = QVBoxLayout(); tools.setSpacing(2)
        for b in (self.tool_relaunch, self.tool_unhook, self.tool_kill):
            tools.addWidget(b)
        tools.addStretch(1)
        root.addLayout(tools)
        self.update_info(info)

    def update_info(self, i: ClientInfo):
        self.hwnd, self.nick = i.hwnd, i.nick
        real = bool(i.hwnd)
        self.tool_relaunch.setVisible(real and bool(i.nick))
        self.tool_unhook.setVisible(real and i.hook_state in ("ok", "pending", "failed"))
        self.tool_kill.setVisible(real)
        self.title.setText(i.title)
        self.label.setText(i.label or "-")
        self.label.setVisible(bool(i.label))
        self.char.setText(i.character if i.character else t("card.no_character"))
        color = theme.HOOK_COLORS.get(i.hook_state, theme.TEXT_FAINT)
        self.dot.set_color(color)
        self.state.setText(t("hook." + i.hook_state) if i.hook_state in theme.HOOK_TEXT else i.hook_state)
        self.state.setStyleSheet(f"color: {color};")
        self.pid.setText(f"PID {i.pid}" if i.pid else "")
        self.err.setText(i.hook_error)
        self.err.setVisible(bool(i.hook_error) and i.hook_state == "failed")
        self.btn_hook.setVisible(i.hook_state == "unhooked" and real)
        self.btn_retry.setVisible(i.hook_state == "failed")
