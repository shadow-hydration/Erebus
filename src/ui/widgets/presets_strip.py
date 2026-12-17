"""Controls page: 1-click Presets card + live Client Status strip (wizard, zone, Combat / Freecam / Speed, Focus)."""
from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from src import presets
from src.client_status import display_name, pretty_zone
from src.i18n import t
from src.ui import theme
from src.ui.controller import Controller
from src.ui.widgets.common import button, card

BADGES = (("combat", "strip.combat"), ("freecam", "strip.freecam"), ("speed", "strip.speed"))


def _badge_style(on: bool) -> str:
    c = theme.OK if on else theme.TEXT_FAINT
    return (f"QLabel#Badge {{ color: {c}; border: 1px solid {c if on else theme.CARD_BORDER}; padding: 1px 7px;"
            f" font-weight: {600 if on else 400}; }}")


class PresetsCard(QWidget):
    """Duo Farming / Solo Questing / All Off + one saved custom preset. Everything goes through `presets.apply`."""

    def __init__(self, ctl: Controller, state_of):
        super().__init__()
        self.setObjectName("Bare")
        self.ctl, self.state_of = ctl, state_of
        self.last_applied = ""
        self.frame, lay = card(t("presets.title"))
        row = QHBoxLayout(); row.setSpacing(8)
        self.duo_btn = button(t("presets.duo"), "users")
        self.solo_btn = button(t("presets.solo"), "brain")
        self.off_btn = button(t("presets.off"), "power")
        self.custom_btn = button(t("presets.custom"), "pin")
        self.save_btn = button(t("presets.save"), "check")
        self.duo_btn.setToolTip(t("presets.duo_tip")); self.solo_btn.setToolTip(t("presets.solo_tip"))
        self.off_btn.setToolTip(t("presets.off_tip")); self.save_btn.setToolTip(t("presets.save_tip"))
        for b in (self.duo_btn, self.solo_btn, self.off_btn):
            row.addWidget(b)
        row.addSpacing(14)
        row.addWidget(self.custom_btn); row.addWidget(self.save_btn); row.addStretch(1)
        lay.addLayout(row)
        self.status = QLabel(""); self.status.setObjectName("Hint")
        lay.addWidget(self.status)
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0); outer.addWidget(self.frame)
        self.duo_btn.clicked.connect(lambda _=False: self.apply_builtin("duo_farming"))
        self.solo_btn.clicked.connect(lambda _=False: self.apply_builtin("solo_questing"))
        self.off_btn.clicked.connect(lambda _=False: self.apply_builtin("all_off"))
        self.custom_btn.clicked.connect(lambda _=False: self.apply_custom())
        self.save_btn.clicked.connect(lambda _=False: self.save_current())
        ctl.settings_changed.connect(lambda ch: self.refresh() if presets.SETTING_KEY in ch else None)
        self.refresh()

    # ---- actions ----
    def apply_builtin(self, key: str) -> list:
        done = presets.apply(self.ctl, presets.BUILTIN[key], self.state_of, presets.LOG_NAME[key])
        self.last_applied = key
        self.status.setText(t("presets.applied", name=t("presets." + {"duo_farming": "duo", "solo_questing": "solo", "all_off": "off"}[key])))
        return done

    def apply_custom(self, name: str = presets.CUSTOM_NAME) -> list:
        p = presets.load_custom(self.ctl).get(name)
        if p is None:
            self.status.setText(t("presets.none_saved"))
            return []
        done = presets.apply(self.ctl, p, self.state_of, name)
        self.last_applied = name
        self.status.setText(t("presets.applied", name=name))
        return done

    def save_current(self, name: str = presets.CUSTOM_NAME):
        presets.save_custom(self.ctl, name, presets.capture(self.ctl, self.state_of))
        self.status.setText(t("presets.saved", name=name))
        self.refresh()

    def refresh(self):
        have = presets.CUSTOM_NAME in presets.load_custom(self.ctl)
        self.custom_btn.setEnabled(have)
        self.custom_btn.setToolTip(t("presets.custom_tip") if have else t("presets.none_saved"))


class _Row(QWidget):
    def __init__(self, ctl: Controller, hwnd: int):
        super().__init__()
        self.setObjectName("Bare")
        self.hwnd = hwnd
        h = QHBoxLayout(self); h.setContentsMargins(0, 3, 0, 3); h.setSpacing(10)
        self.name = QLabel(); self.name.setMinimumWidth(130)
        self.zone = QLabel(); self.zone.setObjectName("Muted")
        h.addWidget(self.name); h.addWidget(self.zone, 1)
        self.badges: dict[str, QLabel] = {}
        for key, tkey in BADGES:
            b = QLabel(t(tkey)); b.setObjectName("Badge"); b.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.badges[key] = b
            h.addWidget(b)
        self.focus_btn = QPushButton(t("strip.focus")); self.focus_btn.setObjectName("SmallBtn")
        self.focus_btn.setCursor(Qt.CursorShape.PointingHandCursor); self.focus_btn.setToolTip(t("strip.focus_tip"))
        self.focus_btn.clicked.connect(lambda _=False: ctl.focus_client(self.hwnd))
        h.addWidget(self.focus_btn)

    def update_from(self, info, status):
        self.name.setText(display_name(info.character, info.title, info.label))
        z = pretty_zone(status.zone) if status else ""
        self.zone.setText(z if z else "-")
        for key, lbl in self.badges.items():
            on = bool(status and getattr(status, key))
            lbl.setStyleSheet(_badge_style(on)); lbl.setProperty("on", on)


class ClientStrip(QWidget):
    """One compact row per hooked client; clean localized empty state when none is hooked."""

    def __init__(self, ctl: Controller):
        super().__init__()
        self.setObjectName("Bare")
        self.ctl = ctl
        self.frame, self.lay = card(t("strip.title"))
        self.empty = QLabel(t("strip.empty")); self.empty.setObjectName("Hint")
        self.lay.addWidget(self.empty)
        self.rows: dict[int, _Row] = {}
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0); outer.addWidget(self.frame)
        ctl.clients_changed.connect(lambda _c=None: self.refresh())
        ctl.client_status_changed.connect(self.refresh)
        self.refresh()

    def refresh(self):
        hooked = [c for c in self.ctl.clients() if c.hook_state == "ok" and c.hwnd]
        seen = set()
        for c in hooked:
            seen.add(c.hwnd)
            row = self.rows.get(c.hwnd)
            if row is None:
                row = self.rows[c.hwnd] = _Row(self.ctl, c.hwnd)
                self.lay.addWidget(row)
            row.update_from(c, self.ctl.client_status(c.hwnd))
        for hwnd in [h for h in self.rows if h not in seen]:
            self.rows.pop(hwnd).deleteLater()
        self.empty.setVisible(not hooked)
