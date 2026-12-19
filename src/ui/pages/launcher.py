"""Launcher page (pilot): status header + game start (v1.3.0 Fast / Normal launch) + client list + (accounts | window
title) band."""
from __future__ import annotations

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from src.ui import theme
from src.ui.controller import ClientInfo, Controller
from src.ui.icons import icon
from src.ui.pages.base import Page
from src.ui.widgets.client_card import ClientCard
from src.ui.widgets.common import FlowLayout, Segmented, button, hairline
from src.i18n import t

def _modes():
    return (("prefix", t("launcher.mode_prefix")), ("original", t("launcher.mode_original")), ("character", t("launcher.mode_character")))



MODE_HELP = {"prefix": "launcher.help_prefix", "original": "launcher.help_original", "character": "launcher.help_character"}
EMPTY_H = 120          # compact empty state; the list grows with the hooked clients up to MAX_LIST_H
MAX_LIST_H = 340
MIN_VISIBLE_CARDS = 2  # v1.3.0: the client list never shrinks below two whole cards (was cut to one row at ~1000x650)
ACC_LIST_EMPTY_H = 44  # Account Manager list height with no saved account (was: every spare pixel of the page)
ACC_LIST_MAX_H = 240
_HOOKED_STATES = ("ok", "pending", "failed")


def cards_height(heights: list[int], spacing: int, n: int) -> int:
    """Height of the first `n` cards of the list (whole cards, spacing between them)."""
    hs = heights[:n]
    return sum(hs) + spacing * max(0, len(hs) - 1)


def accounts_list_height(row_heights: list[int], frame: int = 2) -> int:
    """Account Manager list height: its rows (clamped), a small box when it is empty."""
    if not row_heights:
        return ACC_LIST_EMPTY_H
    return max(ACC_LIST_EMPTY_H, min(ACC_LIST_MAX_H, sum(row_heights) + 2 * frame + 6))


class _FitScroll(QScrollArea):
    """Scroll area that asks for exactly its content height (clamped), so the page below keeps the space; its minimum
    is MIN_VISIBLE_CARDS whole cards, so 2+ hooked clients stay readable at a compact window size (v1.3.0)."""

    def _card_heights(self) -> tuple[list[int], int]:
        w = self.widget()
        lay = w.layout() if w is not None else None
        if lay is None:
            return [], 0
        hs = [lay.itemAt(i).widget().sizeHint().height() for i in range(lay.count())
              if lay.itemAt(i).widget() is not None and not lay.itemAt(i).widget().isHidden()]
        return hs, lay.spacing()

    def sizeHint(self):
        w = self.widget()
        h = w.sizeHint().height() + 2 if w is not None else EMPTY_H
        return QSize(super().sizeHint().width(), max(EMPTY_H, min(h, MAX_LIST_H)))

    def minimumSizeHint(self):
        hs, sp = self._card_heights()
        need = cards_height(hs, sp, MIN_VISIBLE_CARDS) + 2 if hs else 0
        return QSize(super().minimumSizeHint().width(), min(max(need, 40), MAX_LIST_H))


def _section(text: str) -> QLabel:
    lab = QLabel(text); lab.setObjectName("Section")
    return lab


class LauncherPage(Page):
    def __init__(self, ctl: Controller, accounts_widget: QWidget | None = None):
        super().__init__(t("nav.launcher"), "", compact=True, scroll=True)   # v1.3.0: scrolls at a compact size
        self.ctl = ctl
        self._cards: dict = {}
        self.root.setContentsMargins(28, 22, 28, 20)
        self.root.setSpacing(12)

        # ---- top bar: title + status badge | actions ----
        top = QHBoxLayout(); top.setSpacing(10)
        top.addWidget(self.title_label)
        self.hooked_badge = QLabel(t("sidebar.hooked", n=0)); self.hooked_badge.setObjectName("StatusBadge")
        top.addWidget(self.hooked_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        self.refresh_btn = button(t("ui.refresh"), "retry")
        self.hook_all_btn = button(t("ui.hook_all"), "hook", primary=True)
        self.unhook_all_btn = button(t("ui.unhook_all"), "eject")
        # actions wrap (right-aligned) instead of forcing the page wider: 932 px in Italian at v1.1.0
        self.actions = QWidget(); self.actions.setObjectName("Bare")
        self.actions.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        flow = FlowLayout(self.actions, hspacing=10, vspacing=8, align_right=True); flow.setContentsMargins(0, 0, 0, 0)
        for b in (self.refresh_btn, self.hook_all_btn, self.unhook_all_btn):
            flow.addWidget(b)
        top.addWidget(self.actions, 1)
        self.refresh_btn.clicked.connect(lambda _=False: self.refresh())
        self.hook_all_btn.clicked.connect(lambda _=False: self.hook_all())
        self.unhook_all_btn.clicked.connect(lambda _=False: self.unhook_all())
        self.root.addLayout(top)
        self.root.addWidget(hairline())

        # ---- v1.3.0 game start: Fast launch (no patcher) | Normal launch (patcher) ----
        from src.ui.widgets.game_launch import GameLaunchBar
        self.root.addWidget(_section(t("launch.section")))
        self.launch_bar = GameLaunchBar(ctl)
        self.root.addWidget(self.launch_bar)

        # ---- clients ----
        self.root.addWidget(_section(t("ui.clients")))
        self.empty = QFrame(); self.empty.setObjectName("EmptyState"); self.empty.setMinimumHeight(EMPTY_H)
        el = QVBoxLayout(self.empty); el.setContentsMargins(16, 14, 16, 14); el.setSpacing(6)
        el.addStretch(1)
        ico = QLabel(); ico.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ico.setPixmap(icon("monitor", theme.TEXT_FAINT, 22).pixmap(QSize(22, 22)))
        msg = QLabel(t("ui.no_wizard101_windows_found")); msg.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub = QLabel(t("ui.start_the_game_or_launch_a_saved_account_bel")); sub.setObjectName("Hint"); sub.setWordWrap(True)
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scan_btn = button(t("ui.scan_again"), "retry")
        self.scan_btn.clicked.connect(lambda _=False: self.refresh())
        for w_ in (ico, msg, sub):
            el.addWidget(w_)
        el.addWidget(self.scan_btn, 0, Qt.AlignmentFlag.AlignCenter)
        el.addStretch(1)
        self.root.addWidget(self.empty)

        self.area = _FitScroll(); self.area.setWidgetResizable(True)
        self.area.setFrameShape(QFrame.Shape.NoFrame)
        self.area.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        body = QWidget(); body.setObjectName("Bare")
        self.list = QVBoxLayout(body); self.list.setContentsMargins(0, 0, 8, 0); self.list.setSpacing(8)
        self.list.addStretch(1)
        self.area.setWidget(body)
        self.root.addWidget(self.area)

        # ---- bottom band: accounts (60%) | window title (40%) ----
        band = QHBoxLayout(); band.setSpacing(24)
        self.accounts_widget = accounts_widget
        self.accounts_list = None
        if accounts_widget is not None:                      # saved accounts (legacy widget, hosted)
            left = QVBoxLayout(); left.setSpacing(8)
            left.addWidget(_section(t("ui.accounts"))); left.addWidget(accounts_widget)
            left.addStretch(1)
            band.addLayout(left, 3)
            self._setup_accounts_fit(accounts_widget)
        band.addLayout(self._title_column(), 2)
        if accounts_widget is None:
            band.addStretch(3)
        self.root.addLayout(band)
        self.root.addStretch(1)                              # spare height stays below, never inflates a box

        ctl.clients_changed.connect(self.set_clients)
        ctl.settings_changed.connect(self._sync_settings)
        self._sync_settings({})
        self.set_clients(ctl.clients())

    # ---- v1.3.0: Account Manager sized by its rows (small when empty) ----
    def _setup_accounts_fit(self, w: QWidget):
        from PyQt6.QtWidgets import QListWidget
        lists = [x for x in w.findChildren(QListWidget)]
        self.accounts_list = lists[0] if lists else None      # the saved-accounts list (built first by the legacy tab)
        w.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        if self.accounts_list is None:
            return
        m = self.accounts_list.model()
        for sig in (m.rowsInserted, m.rowsRemoved, m.modelReset, m.layoutChanged):
            sig.connect(self._accounts_changed)               # bound slot: disconnected when the page goes away
        self.fit_accounts()

    def _accounts_changed(self, *_):
        self.fit_accounts()

    def fit_accounts(self):
        lw = self.accounts_list
        if lw is None:
            return
        try:
            rows = [max(lw.sizeHintForRow(i), 1) for i in range(lw.count())]
            lw.setFixedHeight(accounts_list_height(rows, lw.frameWidth()))
            if self.accounts_widget is not None:
                self.accounts_widget.updateGeometry()
        except RuntimeError:                                   # list already deleted (shutdown): nothing to size
            self.accounts_list = None

    def layout_keys(self) -> dict:
        keys = {"launcher_clients": self.area if self.area.isVisibleTo(self) else self.empty}
        if self.accounts_list is not None:
            keys["launcher_accounts"] = self.accounts_list
        return keys

    def _title_column(self) -> QVBoxLayout:
        ctl = self.ctl
        col = QVBoxLayout(); col.setSpacing(8)
        col.addWidget(_section(t("ui.window_title")))
        row = QHBoxLayout(); row.setSpacing(12)
        self.mode = Segmented(_modes(), ctl.setting("client_title_mode", "prefix"))
        self.mode.changed.connect(lambda v: ctl.set_setting("client_title_mode", v))
        row.addWidget(self.mode); row.addStretch(1)
        col.addLayout(row)

        self.help = QLabel(); self.help.setObjectName("Hint"); self.help.setWordWrap(True)
        col.addWidget(self.help)

        prow = QHBoxLayout(); prow.setSpacing(10)
        self.prefix_lbl = QLabel(t("ui.prefix")); self.prefix_lbl.setObjectName("Muted"); self.prefix_lbl.setFixedWidth(110)
        self.prefix = QLineEdit(str(ctl.setting("client_title_prefix", theme.CLIENT_TITLE_PREFIX)))
        self.prefix.setFixedWidth(200)
        self.prefix.editingFinished.connect(self._prefix_done)
        prow.addWidget(self.prefix_lbl); prow.addWidget(self.prefix); prow.addStretch(1)
        col.addLayout(prow)

        frow = QHBoxLayout(); frow.setSpacing(10)
        self.name_fmt_lbl = QLabel(t("ui.character_format")); self.name_fmt_lbl.setObjectName("Muted"); self.name_fmt_lbl.setFixedWidth(110)
        self.name_fmt = Segmented((("1", t("launcher.fmt_prefix_name")), ("0", t("launcher.fmt_name_only"))),
                                  "1" if ctl.setting("show_character_name_in_title", True) else "0")
        self.name_fmt.changed.connect(lambda v: ctl.set_setting("show_character_name_in_title", v == "1"))
        frow.addWidget(self.name_fmt_lbl); frow.addWidget(self.name_fmt); frow.addStretch(1)
        col.addLayout(frow)

        drow = QHBoxLayout()
        self.diag = button(t("ui.diagnose_name"), None)
        self.diag.setToolTip(t("devutils.diag_hint"))
        self.diag.clicked.connect(ctl.diagnose_name)
        drow.addWidget(self.diag); drow.addStretch(1)
        col.addLayout(drow)
        col.addStretch(1)
        return col

    # ---- actions ----
    def refresh(self):
        self.set_clients(self.ctl.clients())

    def hook_all(self):
        for c in self.ctl.clients():
            if c.hwnd and c.hook_state == "unhooked":
                self.ctl.hook(c.hwnd)

    def unhook_all(self):
        for c in self.ctl.clients():
            if c.hwnd and c.hook_state in _HOOKED_STATES:
                self.ctl.unhook(c.hwnd)

    def _prefix_done(self):
        v = self.prefix.text().strip()
        if v and v != self.ctl.setting("client_title_prefix"):
            self.ctl.set_setting("client_title_prefix", v)

    def _sync_settings(self, _):
        m = self.ctl.setting("client_title_mode", "prefix")
        self.mode.set_value(m)
        self.help.setText(t(MODE_HELP[m]) if m in MODE_HELP else "")
        show_name = m == "character"
        self.name_fmt_lbl.setVisible(show_name); self.name_fmt.setVisible(show_name); self.diag.setVisible(show_name)
        self.prefix.setEnabled(m != "original"); self.prefix_lbl.setEnabled(m != "original")

    def set_clients(self, clients: list[ClientInfo]):
        self.empty.setVisible(not clients)
        self.area.setVisible(bool(clients))
        n_ok = sum(1 for c in clients if c.hook_state == "ok")
        self.hooked_badge.setText(t("sidebar.hooked", n=n_ok))
        self.hook_all_btn.setEnabled(any(c.hwnd and c.hook_state == "unhooked" for c in clients))
        self.unhook_all_btn.setEnabled(any(c.hwnd and c.hook_state in _HOOKED_STATES for c in clients))
        seen = set()
        for i, info in enumerate(clients):
            key = info.hwnd or ("launch", info.nick)
            seen.add(key)
            card = self._cards.get(key)
            if card is None:
                card = ClientCard(info)
                card.hook_requested.connect(self.ctl.hook)
                card.retry_requested.connect(self.ctl.retry)
                card.unhook_requested.connect(self.ctl.unhook)
                card.relaunch_requested.connect(self.ctl.relaunch)
                card.kill_requested.connect(self.ctl.kill)
                self._cards[key] = card
                self.list.insertWidget(self.list.count() - 1, card)
            else:
                card.update_info(info)
        for key in [k for k in self._cards if k not in seen]:
            self._cards.pop(key).deleteLater()
        self.area.updateGeometry()
