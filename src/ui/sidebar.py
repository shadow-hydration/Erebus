"""Fixed left sidebar: replaceable logo slot, grouped vertical nav, client status badge."""
from __future__ import annotations

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget)

from src.ui import theme
from src.ui.controller import ClientInfo
from src.ui.icons import icon, render_svg
from src import i18n
from src.i18n import t

# (title, ((key, label, icon), ...)). A group with an empty title is pinned to the bottom (Settings).
NAV_GROUPS = (
    ("CORE", (("launcher", "Launcher", "launcher"), ("scripts", "Scripts", "scripts"),
              ("workspace", "Workspace", "workspace"), ("hotkeys", "Hotkeys", "hotkeys"),
              ("teleports", "Teleports", "teleport"), ("radar", "Radar", "radar"), ("quests", "Quests", "goal"))),
    ("AUTOMATION", (("combat", "Combat", "combat"), ("bot", "Bot", "bot"), ("stats", "Stats", "stats"),
                    ("deck", "Deck", "deck"),
                    ("flythrough", "Flythrough", "flythrough"), ("camera", "Camera", "camera"))),
    ("DEVELOPER", (("restudio", "RE Studio", "restudio"), ("devutils", "Dev Utils", "devutils"),
                   ("console", "Console", "console"))),
    ("", (("settings", "Settings", "settings"),)),
)


def logo_pixmap(size: int):
    """First existing assets/logo.svg|png, else None (caller draws the text-only brand)."""
    for path in theme.LOGO_CANDIDATES:
        if path.exists():
            if path.suffix.lower() == ".svg":
                return render_svg(path.read_bytes(), size)
            from PyQt6.QtGui import QPixmap
            pm = QPixmap(str(path))
            if not pm.isNull():
                return pm.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return None


class _Dot(QWidget):
    def __init__(self):
        super().__init__()
        self._c = theme.TEXT_FAINT
        self.setFixedSize(9, 9)

    def set_color(self, c):
        self._c = c
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self._c))
        p.drawEllipse(0, 0, 9, 9)


class NavButton(QPushButton):
    def __init__(self, key, label, icon_name):
        super().__init__(t("nav." + key))
        self.key, self._icon = key, icon_name
        self.setObjectName("Nav")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setIconSize(QSize(theme.ICON, theme.ICON))
        self.toggled.connect(self._tint)
        self._tint(False)

    def _tint(self, on: bool):
        self.setIcon(icon(self._icon, theme.ACCENT if on else theme.TEXT_MUTED, theme.ICON))


class Sidebar(QFrame):
    page_selected = pyqtSignal(str)
    update_clicked = pyqtSignal()
    pin_clicked = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setObjectName("Sidebar")
        self.setFixedWidth(theme.SIDEBAR_W)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # header: discreet logo (no backing square), name, mono version tag
        head = QWidget()
        head.setFixedHeight(56)
        h = QHBoxLayout(head)
        h.setContentsMargins(16, 4, 12, 0)
        h.setSpacing(8)
        self.logo = QLabel()
        self.logo.setFixedSize(20, 20)
        pm = logo_pixmap(20)
        if pm is not None:
            self.logo.setPixmap(pm)
        brand = QLabel(theme.APP_NAME); brand.setObjectName("Brand")
        from src.version import APP_VERSION
        self.version = QLabel(f"v{APP_VERSION}"); self.version.setObjectName("VersionTag")
        names = QVBoxLayout(); names.setSpacing(0); names.setContentsMargins(0, 0, 0, 0)
        names.addWidget(brand); names.addWidget(self.version)
        h.addWidget(self.logo, 0, Qt.AlignmentFlag.AlignVCenter); h.addLayout(names, 1)
        lay.addWidget(head)

        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: dict[str, NavButton] = {}
        pinned = []
        first = True
        for title, items in NAV_GROUPS:
            if not title:
                pinned = items
                continue
            if not first:
                d = QFrame(); d.setObjectName("NavDivider"); d.setFixedHeight(7)
                lay.addWidget(d)
            first = False
            g = QLabel(t("nav.group." + title.lower())); g.setObjectName("NavGroup")
            lay.addWidget(g)
            for key, label, ico in items:
                lay.addWidget(self._nav(key, label, ico))
        lay.addStretch(1)

        # footer: Settings pinned + compact client status row
        st = QFrame(); st.setObjectName("SidebarStatus")
        s = QVBoxLayout(st); s.setContentsMargins(0, 6, 0, 8); s.setSpacing(4)
        for key, label, ico in pinned:
            s.addWidget(self._nav(key, label, ico))
        row = QHBoxLayout(); row.setContentsMargins(16, 4, 10, 0); row.setSpacing(8)
        self.dot = _Dot()
        self._clients: list = []
        self.count = QLabel(t("sidebar.no_clients")); self.count.setObjectName("Muted")
        self.pin_btn = QPushButton(); self.pin_btn.setObjectName("IconBtn")
        self.pin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pin_btn.clicked.connect(lambda _=False: self.pin_clicked.emit())
        self._pinned = False
        self.set_pinned(False)
        row.addWidget(self.dot); row.addWidget(self.count); row.addStretch(1); row.addWidget(self.pin_btn)
        s.addLayout(row)
        # kept for callers/tests: tooltip carries the detail instead of a big box
        self.names = QLabel(""); self.names.hide()
        self.hook = QLabel(""); self.hook.hide()
        self.update_btn = QPushButton(); self.update_btn.setObjectName("UpdateBadge")
        self.update_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update_btn.setIcon(icon("download", theme.ACCENT_HOVER, 14)); self.update_btn.setIconSize(QSize(14, 14))
        self.update_btn.hide()
        self.update_btn.clicked.connect(lambda _=False: self.update_clicked.emit())
        ub = QHBoxLayout(); ub.setContentsMargins(12, 0, 12, 0); ub.addWidget(self.update_btn)
        s.addLayout(ub)
        lay.addWidget(st)
        i18n.on_change(self._relang)

    def _relang(self, _code=None):
        self.set_clients(self._clients)
        self.set_pinned(self._pinned)

    def _nav(self, key, label, ico) -> "NavButton":
        b = NavButton(key, label, ico)
        self._group.addButton(b)
        self._buttons[key] = b
        b.clicked.connect(lambda _=False, k=key: self.page_selected.emit(k))
        return b

    def set_pinned(self, on: bool):
        self._pinned = bool(on)
        self.pin_btn.setIcon(icon("pin", theme.ACCENT if on else theme.TEXT_FAINT, 14))
        self.pin_btn.setIconSize(QSize(14, 14))
        self.pin_btn.setToolTip(t("window.on_top_on") if on else t("window.on_top_off"))

    def retint(self):
        """Re-apply accent-dependent icon colours after a live accent change."""
        for b in self._buttons.values():
            b._tint(b.isChecked())
        self.update_btn.setIcon(icon("download", theme.ACCENT_HOVER, 14))
        self.set_pinned(self._pinned)

    def set_update(self, version: str | None):
        """Show / hide the discreet 'update available' badge."""
        self.update_btn.setVisible(bool(version))
        if version:
            self.update_btn.setText(t("sidebar.update_available", version=version))

    def select(self, key: str):
        b = self._buttons.get(key)
        if b:
            b.setChecked(True)

    def set_clients(self, clients: list[ClientInfo]):
        self._clients = list(clients)
        hooked = sum(1 for c in clients if c.hook_state == "ok")
        states = {c.hook_state for c in clients}
        if not clients:
            color, text, detail = theme.TEXT_FAINT, t("sidebar.no_clients"), t("sidebar.no_windows")
        elif "failed" in states:
            color, text, detail = theme.ERR, t("sidebar.hooked", n=hooked), t("sidebar.hook_failed")
        elif states <= {"ok"}:
            color, text, detail = theme.OK, t("sidebar.hooked", n=hooked), t("sidebar.hook_active")
        elif "pending" in states:
            color, text, detail = theme.WARN, t("sidebar.hooking"), t("sidebar.hooking")
        else:
            color, text, detail = theme.TEXT_FAINT, t("sidebar.hooked", n=hooked), t("sidebar.not_hooked")
        self.dot.set_color(color)
        self.count.setText(text)
        self.hook.setText(detail)
        self.names.setText("\n".join(c.title for c in clients))
        self.count.setToolTip(detail + ("\n" + "\n".join(c.title for c in clients) if clients else ""))
