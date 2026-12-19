"""Boss Rules popup (v1.2.4): always-on-top alert at the top centre of the game window.

Never steals the keyboard focus from Wizard101 (Tool window, WindowDoesNotAcceptFocus, WA_ShowWithoutActivating).
Three states:
  1. compact   - warning icon, boss name, one-line summary and a thin countdown bar; it hides by itself after
                 `boss_rules_timeout_sec` (default 12 s). The mouse over it pauses the countdown at once.
  2. expanded  - 'Read rules' (or a click on the banner) shows every rule with a coloured badge (Forbidden /
                 Interrupt / Round / Phase / Tip) in a scroll area; the countdown restarts from full.
  3. controls  - 📌 Pin: no auto-hide, stays above the game and can be dragged anywhere during the duel;
                 🌐 Wiki: the boss page on Wizard101 Central (complete text + credit);
                 ✕ Close / I read it: gone for this duel / zone / quest (BossWatch anti-spam).
v1.3.0: one banner at a time (a new one replaces the old, fully opaque again), the countdown's last 0.4 s fade it
out, and a duel banner is cleared at once when its duel ends or another duel starts (pinned too).
Placement (src.overlay_prefs.boss_popup_position): centred, below the HUD bar, never on a visible Mini-Map.
Classic and Liquid Glass 3D plates (same look as the Post-Duel Report card); window opacity follows the HUD opacity.

`BossRulesService` (one per controller) feeds `BossWatch` with the live quest / duel signals and owns the popup."""
from __future__ import annotations

import time

from PyQt6.QtCore import QObject, QPoint, QRectF, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QDesktopServices, QFont, QLinearGradient, QPainter, QPen
from PyQt6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QScrollArea,
                             QToolButton, QVBoxLayout, QWidget)

from src import boss_rules as BR
from src import overlay_prefs as OP
from src.i18n import t
from src.ui import theme

TAG_COLORS = {"forbidden": "#F25F5C", "interrupt": "#F59E0B", "round": "#60A5FA", "phase": "#B07CF2",
              "tip": "#3DD68C"}
TICK_MS = 100
FADE_MS = 400                     # v1.3.0: the countdown's last FADE_MS fade the popup out instead of a hard cut
POPUP_W = 420
RULES_MAX_H = 300
DRAG_SLOP = 4


def _tl(key: str, **kw) -> str:
    return str(t(key, **kw))


def _lang() -> str:
    try:
        from src import i18n
        return i18n.get_language() or "en"
    except Exception:
        return "en"


class BossRulesPopup(QWidget):
    dismissed = pyqtSignal(str)                 # boss id: ✕ / 'I read it'
    expired = pyqtSignal(str)                   # boss id: auto-hidden after the countdown

    def __init__(self, anchor_fn=None, avoid_fn=None, opacity_fn=None):
        flags = (Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                 | Qt.WindowType.WindowDoesNotAcceptFocus)
        super().__init__(None, flags)
        self.setObjectName("BossRulesPopup")
        self.setWindowTitle("Erebus Boss Rules")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.anchor_fn = anchor_fn or (lambda: None)
        self.avoid_fn = avoid_fn or (lambda: (None, None))
        self.opacity_fn = opacity_fn or (lambda: 1.0)
        self.open_url = lambda url: QDesktopServices.openUrl(QUrl(url))
        self.clock = time.monotonic
        self.record: BR.BossRecord | None = None
        self.source = ""
        self.context: tuple | None = None
        self.state = "hidden"                   # hidden | compact | expanded
        self.pinned = False
        self.paused = False
        self.timeout_ms = BR.DEFAULT_TIMEOUT_S * 1000
        self._deadline = 0.0
        self._remaining = 0
        self._press: QPoint | None = None
        self._drag: QPoint | None = None
        self._user_pos: QPoint | None = None
        self.setFixedWidth(POPUP_W)

        lay = QVBoxLayout(self); lay.setContentsMargins(16, 10, 10, 10); lay.setSpacing(4)
        head = QHBoxLayout(); head.setSpacing(6)
        self.icon = QLabel("⚠"); self.icon.setObjectName("BossIcon")
        self.name = QLabel(""); self.name.setObjectName("BossName")
        f = QFont(self.name.font()); f.setBold(True); f.setPointSizeF(max(9.0, f.pointSizeF() + 1.5))
        self.name.setFont(f)
        self.pin_btn = self._tool("📌", _tl("bossrules.pin_tip")); self.pin_btn.setCheckable(True)
        self.wiki_btn = self._tool("🌐", _tl("bossrules.wiki_tip"))
        self.close_btn = self._tool("✕", _tl("bossrules.close_tip"))
        head.addWidget(self.icon); head.addWidget(self.name, 1)
        for b in (self.pin_btn, self.wiki_btn, self.close_btn):
            head.addWidget(b)
        lay.addLayout(head)
        self.summary = QLabel(""); self.summary.setObjectName("BossSummary")
        lay.addWidget(self.summary)
        self.read_btn = QPushButton(_tl("bossrules.read_rules")); self.read_btn.setObjectName("BossRead")
        self.read_btn.setCursor(Qt.CursorShape.PointingHandCursor); self.read_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        rr = QHBoxLayout(); rr.setContentsMargins(0, 0, 0, 0); rr.addWidget(self.read_btn); rr.addStretch(1)
        lay.addLayout(rr)
        self.rules_box = QWidget(); self.rules_box.setObjectName("BossRules")
        self.rules_lay = QVBoxLayout(self.rules_box); self.rules_lay.setContentsMargins(0, 0, 6, 0)
        self.rules_lay.setSpacing(6)
        self.area = QScrollArea(); self.area.setWidgetResizable(True); self.area.setWidget(self.rules_box)
        self.area.setFrameShape(QFrame.Shape.NoFrame); self.area.setObjectName("BossArea")
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.area.hide()
        lay.addWidget(self.area)
        self.credit = QLabel(""); self.credit.setObjectName("BossCredit"); self.credit.setWordWrap(True)
        self.credit.hide()
        lay.addWidget(self.credit)
        self.bar = QProgressBar(); self.bar.setObjectName("BossBar"); self.bar.setTextVisible(False)
        self.bar.setFixedHeight(3); self.bar.setRange(0, 1000)
        lay.addWidget(self.bar)

        self.pin_btn.toggled.connect(lambda on: self.set_pinned(bool(on)))
        self.wiki_btn.clicked.connect(lambda _=False: self.open_wiki())
        self.close_btn.clicked.connect(lambda _=False: self.dismiss())
        self.read_btn.clicked.connect(lambda _=False: self.toggle_expanded())
        self._timer = QTimer(self); self._timer.setInterval(TICK_MS); self._timer.timeout.connect(self.tick)
        self.restyle()

    def _tool(self, text: str, tip: str) -> QToolButton:
        b = QToolButton(); b.setText(text); b.setToolTip(tip); b.setAutoRaise(True)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus); b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setFixedSize(26, 24)
        return b

    # ---- look ----
    def restyle(self):
        text, muted = theme.TEXT, theme.TEXT_MUTED
        acc = theme.ACCENT or "#7C9CFF"
        self.setStyleSheet(
            f"#BossName {{ color: {text}; }} #BossSummary {{ color: {text}; }}"
            f"#BossIcon {{ color: {TAG_COLORS['interrupt']}; font-size: 15pt; }}"
            f"#BossCredit {{ color: {muted}; font-size: 8pt; }}"
            f"#BossRead {{ color: {acc}; background: transparent; border: none; padding: 0; text-align: left;"
            " font-weight: 600; }"
            f"QToolButton {{ color: {text}; background: transparent; border: none; border-radius: 6px; }}"
            "QToolButton:hover, QToolButton:checked { background: rgba(255,255,255,40); }"
            "#BossArea, #BossRules { background: transparent; }"
            f"#BossBar {{ background: rgba(255,255,255,26); border: none; border-radius: 1px; }}"
            f"#BossBar::chunk {{ background: {acc}; border-radius: 1px; }}"
            f"QLabel#BossRuleText {{ color: {text}; }}")
        self._apply_opacity()

    def base_opacity(self) -> float:
        try:
            return float(self.opacity_fn())
        except Exception:
            return 1.0

    def fade(self) -> float:
        """v1.3.0: 1 while the popup is fully shown, down to 0 over the countdown's last FADE_MS (never while pinned,
        paused or hidden)."""
        if self.state == "hidden":
            return 0.0
        if self.pinned or self.paused:
            return 1.0
        return max(0.0, min(1.0, self.remaining_ms() / FADE_MS))

    def _apply_opacity(self):
        self.setWindowOpacity(max(0.0, min(1.0, self.base_opacity() * (self.fade() if self.state != "hidden" else 1.0))))

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if theme.is_glass():
            base = QColor(theme.mix("#0E1322", theme.glass_tint(), 0.12)); base.setAlpha(235)
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(base); p.drawRoundedRect(r, 12, 12)
            g = QLinearGradient(r.topLeft(), r.bottomLeft())
            top, bottom = QColor("#FFFFFF"), QColor("#FFFFFF"); top.setAlpha(34); bottom.setAlpha(8)
            g.setColorAt(0, top); g.setColorAt(1, bottom)
            rim = QColor("#FFFFFF"); rim.setAlpha(90)
            p.setBrush(QBrush(g)); p.setPen(QPen(rim, 1)); p.drawRoundedRect(r, 12, 12)
        else:
            bg = QColor(theme.CARD); bg.setAlpha(245)
            p.setPen(QPen(QColor(theme.CARD_BORDER), 1)); p.setBrush(bg); p.drawRoundedRect(r, 10, 10)
        stripe = QColor(TAG_COLORS["forbidden"] if self.record and self.record.rules else TAG_COLORS["interrupt"])
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(stripe)
        p.drawRoundedRect(QRectF(r.left() + 1, r.top() + 12, 3, 28), 1.5, 1.5)
        p.end()

    # ---- content ----
    def _render(self):
        rec = self.record
        if rec is None:
            return
        name = rec.display_name(_lang())
        self.name.setText(name)
        self.name.setToolTip(" / ".join(rec.names()) + (f" · {rec.world}" if rec.world else ""))
        summary = rec.summary or (_tl("bossrules.no_rules") if not rec.rules else BR.make_summary(rec.rules))
        fm = self.summary.fontMetrics()
        self.summary.setText(fm.elidedText(summary, Qt.TextElideMode.ElideRight, POPUP_W - 40))
        self.summary.setToolTip(summary)
        self.read_btn.setText(_tl("bossrules.read_rules_n", n=len(rec.rules)) if rec.rules else _tl("bossrules.open_details"))
        self.wiki_btn.setEnabled(bool(rec.url()))
        while self.rules_lay.count():
            it = self.rules_lay.takeAt(0)
            if it.widget() is not None:
                it.widget().deleteLater()
        if not rec.rules:
            empty = QLabel(_tl("bossrules.no_rules_long")); empty.setObjectName("BossRuleText"); empty.setWordWrap(True)
            self.rules_lay.addWidget(empty)
        for rule in rec.rules:
            row = QHBoxLayout(); row.setSpacing(8); row.setContentsMargins(0, 0, 0, 0)
            tag = rule.get("tag") if rule.get("tag") in BR.TAGS else "tip"
            badge = QLabel(_tl(f"bossrules.tag.{tag}")); badge.setObjectName("BossBadge")
            col = TAG_COLORS[tag]
            badge.setStyleSheet(f"color: {col}; border: 1px solid {col}; border-radius: 8px; padding: 0 6px;"
                                f" background: rgba(0,0,0,40); font-size: 8pt; font-weight: 600;")
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            badge.setFixedWidth(76)
            text = QLabel(str(rule.get("text") or "")); text.setObjectName("BossRuleText"); text.setWordWrap(True)
            text.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
            row.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop); row.addWidget(text, 1)
            holder = QWidget(); holder.setLayout(row); holder.setObjectName("BossRules")
            self.rules_lay.addWidget(holder)
        self.rules_lay.addStretch(1)
        credit = _tl("bossrules.credit") if rec.source.startswith(("wiki", "curated")) else _tl("bossrules.credit_custom")
        self.credit.setText(credit)

    def rule_count(self) -> int:
        return len(self.record.rules) if self.record else 0

    # ---- states ----
    def show_record(self, rec: BR.BossRecord, source: str = "manual", context: tuple | None = None,
                    timeout_s: int | float = BR.DEFAULT_TIMEOUT_S):
        self.record, self.source, self.context = rec, source, context
        self.timeout_ms = BR.clamp_timeout(timeout_s) * 1000
        self.restyle()
        self._render()
        self._set_state("compact")
        self.paused = False
        self._restart()
        self._sync_bar()
        self._apply_opacity()                               # replaces the previous banner, fully opaque again
        self.place()
        self.show()
        self.raise_()

    def _set_state(self, state: str):
        self.state = state
        expanded = state == "expanded"
        self.area.setVisible(expanded)
        self.credit.setVisible(expanded)
        self.summary.setVisible(not expanded)
        if self.record is not None:
            self.read_btn.setText(_tl("bossrules.hide_rules") if expanded else (
                _tl("bossrules.read_rules_n", n=len(self.record.rules)) if self.record.rules else _tl("bossrules.open_details")))
        if expanded:
            n = max(1, self.rules_lay.count())
            self.area.setFixedHeight(min(RULES_MAX_H, 18 + 34 * n))
        self.adjustSize()

    def expand(self):
        if self.record is None:
            return
        self._set_state("expanded")
        if not self.pinned:
            self._restart()                                 # time to read: the countdown starts again
        self.place()

    def collapse(self):
        if self.state == "expanded":
            self._set_state("compact")
            self.place()

    def toggle_expanded(self):
        self.collapse() if self.state == "expanded" else self.expand()

    def set_pinned(self, on: bool):
        on = bool(on)
        if on == self.pinned:
            return
        self.pinned = on
        if self.pin_btn.isChecked() != on:
            self.pin_btn.blockSignals(True); self.pin_btn.setChecked(on); self.pin_btn.blockSignals(False)
        self.bar.setVisible(not on)
        self.setCursor(Qt.CursorShape.SizeAllCursor if on else Qt.CursorShape.ArrowCursor)
        if on:
            self._timer.stop()
        else:
            self._user_pos = None
            self._restart()
            self.place()

    def set_paused(self, on: bool):
        on = bool(on)
        if on == self.paused or self.state == "hidden":
            self.paused = on if self.state != "hidden" else False
            return
        if on:
            self._remaining = self.remaining_ms()
            self.paused = True
        else:
            self.paused = False
            self._deadline = self.clock() + self._remaining / 1000.0
        self._sync_bar()

    def _restart(self):
        """Full countdown again (kept frozen at full while the mouse is over the popup)."""
        self._deadline = self.clock() + self.timeout_ms / 1000.0
        self._remaining = self.timeout_ms
        if not self.pinned:
            self._timer.start()

    def remaining_ms(self) -> int:
        if self.state == "hidden":
            return 0
        if self.pinned:
            return self.timeout_ms
        if self.paused:
            return int(self._remaining)
        return max(0, int(round((self._deadline - self.clock()) * 1000)))

    def _sync_bar(self):
        self.bar.setValue(int(1000 * self.remaining_ms() / max(1, self.timeout_ms)))

    def tick(self):
        if self.state == "hidden":
            self._timer.stop()
            return
        self._sync_bar()
        self._apply_opacity()                               # fade-out over the last FADE_MS
        if not self.pinned and not self.paused and self.remaining_ms() <= 0:
            rid = self.record.id if self.record else ""
            self._hide()
            self.expired.emit(rid)

    def _hide(self):
        self._timer.stop()
        self.state = "hidden"
        self.paused = False
        self.hide()
        self._apply_opacity()                               # the next banner starts fully opaque

    def clear(self):
        """v1.3.0: gone at once, pinned or not (duel over, another duel): no banner outlives its duel."""
        if self.pinned:
            self.set_pinned(False)
        self._hide()

    def dismiss(self):
        rid = self.record.id if self.record else ""
        self._hide()
        self.dismissed.emit(rid)

    def open_wiki(self) -> str:
        url = self.record.url() if self.record else ""
        if url:
            self.open_url(url)
        return url

    # ---- placement ----
    def place(self):
        if self.pinned and self._user_pos is not None:
            self.move(self._user_pos)
            return
        anchor = self.anchor_fn()
        if anchor is None:
            scr = QApplication.primaryScreen()
            g = scr.availableGeometry() if scr is not None else None
            anchor = (g.x(), g.y(), g.width(), g.height()) if g is not None else (0, 0, 1280, 720)
        try:
            hud, minimap = self.avoid_fn()
        except Exception:
            hud = minimap = None
        self.adjustSize()
        x, y = OP.boss_popup_position(tuple(anchor), (self.width(), self.sizeHint().height()), hud, minimap)
        self.move(x, y)

    # ---- mouse ----
    def enterEvent(self, e):
        self.set_paused(True)
        if e is not None:
            super().enterEvent(e)

    def leaveEvent(self, e):
        self.set_paused(False)
        if e is not None:
            super().leaveEvent(e)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._press = e.globalPosition().toPoint()
            self._drag = self._press - self.frameGeometry().topLeft() if self.pinned else None

    def mouseMoveEvent(self, e):
        if self._drag is not None and self.pinned:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e):
        moved = self._press is not None and (e.globalPosition().toPoint() - self._press).manhattanLength() > DRAG_SLOP
        if self.pinned and moved:
            self._user_pos = self.pos()
        elif not moved and self.state == "compact":
            self.expand()                                   # a click on the banner opens the rules
        self._press = self._drag = None


# ====================================================================== service
class BossRulesService(QObject):
    shown = pyqtSignal(object)                  # BR.Hit

    def __init__(self, ctl, db: BR.BossDB | None = None, anchor_fn=None, avoid_fn=None):
        super().__init__()
        self.ctl = ctl
        if db is None:
            try:
                db = BR.BossDB()
            except Exception:
                db = BR.BossDB.from_data({})
        self.db = db
        self.watch = BR.BossWatch(self.db)
        if anchor_fn is None:
            def anchor_fn():
                try:
                    from src.gui.shell import game_window_rect
                    return game_window_rect()
                except Exception:
                    return None
        self.anchor_fn = anchor_fn
        self.avoid_fn = avoid_fn or (lambda: (None, None))
        self._popup: BossRulesPopup | None = None
        ctl.quest_progress_changed.connect(self.on_quest)
        ctl.duel_live.connect(self.on_duel)
        ctl.settings_changed.connect(self._on_settings)
        ctl.theme_changed.connect(lambda _n: self._popup.restyle() if self._popup is not None else None)

    @property
    def popup(self) -> BossRulesPopup:
        if self._popup is None:
            self._popup = BossRulesPopup(lambda: self.anchor_fn(), lambda: self.avoid_fn(), self._opacity)
            self._popup.dismissed.connect(self._on_dismissed)
        return self._popup

    def _opacity(self) -> float:
        return OP.boss_popup_opacity(self.ctl.setting("hud_bg_opacity", 0.0))

    def enabled(self) -> bool:
        return self.ctl.setting("boss_rules_enabled", True) is not False

    def timeout_s(self) -> int:
        return BR.clamp_timeout(self.ctl.setting("boss_rules_timeout_sec", BR.DEFAULT_TIMEOUT_S))

    def _on_settings(self, ch: dict):
        if "boss_rules_enabled" in ch and not self.enabled() and self._popup is not None \
                and not self._popup.pinned and self._popup.isVisible():
            self._popup._hide()
        if "hud_bg_opacity" in ch and self._popup is not None:
            self._popup.restyle()

    # ---- live signals ----
    def on_quest(self, payload: dict):
        hit = self.watch.on_quest(dict(payload or {}))
        if hit is not None and self.enabled():
            self.show_hit(hit)

    def on_duel(self, payload: dict):
        payload = dict(payload or {})
        hit = self.watch.on_duel(payload)                   # always fed: duel contexts stay right while off
        self._clear_stale_duel_banner(payload)
        if hit is not None and self.enabled():
            self.show_hit(hit)

    def _clear_stale_duel_banner(self, payload: dict):
        """v1.3.0: a duel banner never outlives its duel: cleared when the duel ends (`in_battle` False) or when a
        different duel starts, also if pinned. Quest / manual / preview banners are left alone."""
        p = self._popup
        if p is None or p.state == "hidden" or p.source != "duel":
            return
        if payload.get("in_battle") is False:
            p.clear()
            return
        ctx = p.context
        if payload.get("in_battle") is True and isinstance(ctx, tuple) and len(ctx) >= 4                 and ctx[3] != getattr(self.watch, "_duel_n", ctx[3]):
            p.clear()

    def show_hit(self, hit: BR.Hit):
        self.popup.show_record(hit.record, hit.source, hit.context, self.timeout_s())
        self.shown.emit(hit)

    def _on_dismissed(self, rid: str):
        if self._popup is not None and self._popup.context is not None:
            self.watch.dismiss(rid, self._popup.context)

    # ---- manual ----
    def show_record(self, rec: BR.BossRecord):
        """Quests page 'Show in AOT': always shown, whatever the anti-spam state."""
        self.popup.show_record(rec, "manual", None, self.timeout_s())

    def preview(self) -> BR.BossRecord:
        rec = BR.preview_record(_lang(), self.db, lambda k, **kw: _tl(k, **kw))
        self.popup.show_record(rec, "preview", None, self.timeout_s())
        return rec

    def reload(self):
        self.db.reload()


def boss_rules_service(ctl, **kw) -> BossRulesService:
    """The controller's single service (created on first use)."""
    svc = getattr(ctl, "_boss_rules_service", None)
    if svc is None:
        svc = BossRulesService(ctl, **kw)
        ctl._boss_rules_service = svc
    return svc
