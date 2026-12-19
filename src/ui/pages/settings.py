"""Settings page (native): the legacy settings dialog as ordered cards + the GitHub updater card.

Values are applied with Save through `Controller.apply_settings` (one UpdateSettings command, like the legacy
dialog). The Cherax palette is fixed, so the legacy colour pickers are gone; font / locale need a restart.
The updater token is stored in `updater_token.local` (never in settings.json)."""
from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QLineEdit,
                             QScrollArea, QSlider, QSpinBox, QVBoxLayout, QWidget)

from src.ui import theme
from src.ui.controller import Controller
from src.ui.pages.base import Page
from src.ui.widgets.common import button, card, hairline
from src import i18n
from src.i18n import t

CLIENT_OPTIONS = ['None', 'p1', 'p2', 'p3', 'p4']
CLIENT_KEYS = ('client_to_follow', 'client_to_boost', 'hitter_client')
RESTART_EXTRA = {'font', 'font_size'}
COLUMN_W = 740        # settings column (left aligned)
LABEL_W = 230         # label column of a settings row
COMBO_W = 220
INPUT_W = 340


class _NoWheel:
    def wheelEvent(self, e): e.ignore()


class _Combo(_NoWheel, QComboBox): pass
class _Spin(_NoWheel, QSpinBox): pass
class _DSpin(_NoWheel, QDoubleSpinBox): pass
class _Slider(_NoWheel, QSlider): pass


THEME_KEYS = ("ui_theme", "glass_intensity", "glass_tint")
CHAMELEON_KEYS = ("glass_world_tint", "glass_low_hp")      # v1.2.0: mirrored only (ChameleonController applies them)


def _hud_max() -> float:
    from src.gui.shell import HUD_BG_MAX
    return HUD_BG_MAX


class SettingsPage(Page):
    def __init__(self, ctl: Controller, widget_tags: dict | None = None):
        super().__init__(t("page.settings.title"), t("page.settings.subtitle"))
        self.ctl = ctl
        self.tl = ctl.translate
        self.w: dict = {}
        tl = self.tl

        self.root.setContentsMargins(32, 28, 32, 16)
        body = QVBoxLayout(); body.setSpacing(0); body.setContentsMargins(0, 0, 0, 0)
        c, l = self._card(tl('settings_general'))
        self.locale_combo = _Combo(); self.w['locale'] = self.locale_combo
        for code, name in i18n.available():
            self.locale_combo.addItem(name, code)
        self.locale_combo.setFixedWidth(COMBO_W)
        self.locale_combo.setToolTip(t("settings.language_tip"))
        l.addLayout(self._labeled(t("settings.language"), self.locale_combo))
        for k in ('overlay_mode', 'hud_enabled', 'auto_attach', 'use_potions', 'buy_potions', 'drop_logging', 'use_anti_afk'):
            self._check(l, k, tl(f'setting_{k}'))
        body.addWidget(c)

        c, l = self._card(t("ui.keybinds"))
        self._check(l, 'hotkeys_enabled', t("settings.enable_hotkeys"), t("settings.enable_hotkeys_tip"))
        self._check(l, 'show_keybinds', t("settings.show_keybinds"), t("settings.show_keybinds_tip"))
        ov = QHBoxLayout(); ov.setSpacing(8)
        self.overlay_key_btn = button("", "key"); self.overlay_key_btn.setMinimumWidth(150)
        self.overlay_key_btn.setToolTip(t("settings.overlay_key_tip"))
        self.overlay_key_btn.clicked.connect(lambda _=False: self.capture_overlay_key())
        self.overlay_reset_btn = button(t("settings.overlay_key_reset"), "retry")
        self.overlay_reset_btn.clicked.connect(lambda _=False: self.reset_overlay_key())
        ov.addWidget(self.overlay_key_btn); ov.addWidget(self.overlay_reset_btn)
        l.addLayout(self._labeled(t("settings.overlay_key"), ov))
        self.overlay_status = QLabel(""); self.overlay_status.setObjectName("Hint"); self.overlay_status.setWordWrap(True)
        l.addWidget(self.overlay_status)
        kb = QHBoxLayout(); kb.setSpacing(8)
        self.keybinds_reset_btn = button(tl('reset_defaults'), "retry")
        self.keybinds_reset_btn.setToolTip(t("settings.reset_keybinds_tip"))
        self.keybinds_reset_btn.clicked.connect(lambda _=False: ctl.reset_hotkeys())
        kb.addWidget(self.keybinds_reset_btn)
        hint = QLabel(t("ui.rebind_a_key_with_the_pencil_next_to_each_ac")); hint.setObjectName("Hint")
        kb.addWidget(hint, 1)
        l.addLayout(kb)
        body.addWidget(c)

        body.addWidget(self._overlays_card())

        c, l = self._card(tl('settings_appearance'))
        self.font_edit = QLineEdit(); self.w['font'] = self.font_edit
        self.font_edit.setFixedWidth(COMBO_W)
        l.addLayout(self._labeled(tl('setting_font') + ' *', self.font_edit))
        self._spin(l, 'font_size', tl('setting_font_size') + ' *', 6, 24, 1, integer=True)
        self.accent_combo = _Combo(); self.w['ui_accent'] = self.accent_combo
        self.accent_combo.addItems([a["label"] for a in theme.ACCENT_PRESETS.values()])
        self.accent_combo.setFixedWidth(COMBO_W)
        l.addLayout(self._labeled(t("settings.accent"), self.accent_combo))
        self._theme_controls(l)
        body.addWidget(c)

        c, l = self._card(tl('settings_sigil'))
        self._check(l, 'use_team_up', tl('setting_use_team_up'))
        self._client(l, 'client_to_follow', tl('setting_client_to_follow'))
        # v1.1.3 mirror of the Sync Bar toggle: applied live (GUI-local setting + backend runner), not by Save
        self.sigil_exit = QCheckBox(t("sync.sigil_exit")); self.sigil_exit.setToolTip(t("sync.sigil_exit_tip"))
        self.sigil_exit.setChecked(bool(ctl.sigil_exit_sync()))
        self.sigil_exit.toggled.connect(lambda on: ctl.set_sigil_exit_sync(bool(on)))
        l.addWidget(self.sigil_exit)
        ctl.settings_changed.connect(self._sync_sigil_exit_box)
        body.addWidget(c)

        c, l = self._card(tl('settings_questing'))
        self._client(l, 'client_to_boost', tl('setting_client_to_boost'))
        self._check(l, 'friend_teleport', tl('setting_friend_teleport'))
        self._check(l, 'gear_switching_in_solo_zones', tl('setting_gear_switching'))
        self._client(l, 'hitter_client', tl('setting_hitter_client'))
        body.addWidget(c)

        c, l = self._card(tl('settings_auto_pet'))
        self._check(l, 'ignore_pet_level_up', tl('setting_ignore_pet_level_up'))
        self._check(l, 'only_play_dance_game', tl('setting_only_dance_game'))
        body.addWidget(c)

        c, l = self._card(tl('settings_combat'))
        self._check(l, 'kill_minions_first', tl('setting_kill_minions_first'))
        self._check(l, 'automatic_team_based_combat', tl('setting_auto_team_combat'))
        self._check(l, 'discard_duplicate_cards', tl('setting_discard_duplicates'))
        # v1.2.5 fix: strictly opt-in (default OFF): entering a battle never starts the Combat module otherwise
        self._check(l, 'combat_auto_start', t('settings.combat_auto_start'), t('settings.combat_auto_start_tip'))
        body.addWidget(c)

        c, l = self._card(tl('settings_client'))
        self._check(l, 'client_resizing', tl('setting_client_resizing'))
        self._check(l, 'force_resize_border', tl('setting_force_resize_border'))
        self._check(l, 'freecam_scroll_speed', tl('setting_freecam_scroll_speed'))
        mode = _Combo(); mode.addItems(['prefix', 'original', 'character']); self.w['client_title_mode'] = mode
        mode.setFixedWidth(COMBO_W)
        l.addLayout(self._labeled(tl('setting_client_title_mode'), mode))
        prefix = QLineEdit(); self.w['client_title_prefix'] = prefix
        prefix.setFixedWidth(COMBO_W)
        l.addLayout(self._labeled(tl('setting_client_title_prefix'), prefix))
        self._check(l, 'show_character_name_in_title', tl('setting_show_character_name'))
        body.addWidget(c)

        c, l = self._card(tl('settings_launcher'))
        self._check(l, 'remember_chosen_clients', tl('setting_remember_chosen_clients'))
        self._check(l, 'verify_patch_files', tl('setting_verify_patch_files'))
        self._fast_launch_rows(l)
        body.addWidget(c)

        body.addWidget(self._translation_card())

        body.addWidget(self._updates_card())

        body.addWidget(hairline())
        about = QHBoxLayout(); about.setContentsMargins(0, 12, 0, 8)
        self.about = QLabel(f"Erebus v{ctl.app_version()}"); self.about.setObjectName("Mono")
        about.addWidget(self.about); about.addStretch(1)
        body.addLayout(about)
        body.addStretch(1)

        col = QWidget(); col.setMaximumWidth(COLUMN_W); col.setObjectName("Bare")
        col.setLayout(body)
        holder = QWidget(); holder.setObjectName("Bare")
        hl = QHBoxLayout(holder); hl.setContentsMargins(0, 0, 12, 0); hl.setSpacing(0)
        hl.addWidget(col, 100); hl.addStretch(1)
        area = QScrollArea(); area.setWidgetResizable(True); area.setWidget(holder)
        area.setFrameShape(QFrame.Shape.NoFrame)
        self.root.addWidget(area, 1)

        self.root.addWidget(hairline())
        bar = QHBoxLayout(); bar.setSpacing(8); bar.setContentsMargins(0, 4, 0, 0)
        self.restart_note = QLabel("* " + tl('settings_restart_note')); self.restart_note.setObjectName("Muted")
        self.restart_note.setStyleSheet(f"color: {theme.WARN};"); self.restart_note.hide()
        self.save_btn = button(tl('settings_save'), "check", primary=True)
        self.reset_btn = button(tl('settings_cancel'), "reset")
        self.save_btn.clicked.connect(lambda _=False: self.save())
        self.reset_btn.clicked.connect(lambda _=False: self.load())
        bar.addWidget(self.restart_note); bar.addStretch(1); bar.addWidget(self.reset_btn); bar.addWidget(self.save_btn)
        self.root.addLayout(bar)

        self.load()
        self._refresh_overlay_key()
        ctl.settings_changed.connect(lambda ch: self._refresh_overlay_key() if "overlay_hotkey" in ch else None)
        ctl.update_checked.connect(self._on_checked)
        ctl.update_status.connect(self.update_status.setText)

    def _sync_sigil_exit_box(self, ch: dict):
        if "sync_sigil_exit" in ch and self.sigil_exit.isChecked() != bool(ch["sync_sigil_exit"]):
            self.sigil_exit.blockSignals(True)
            self.sigil_exit.setChecked(bool(ch["sync_sigil_exit"]))
            self.sigil_exit.blockSignals(False)

    # ---- builders ----
    def _card(self, title):
        c, l = card(title)
        return c, l

    def _labeled(self, text, widget_or_layout) -> QHBoxLayout:
        row = QHBoxLayout(); row.setSpacing(12); row.setContentsMargins(0, 2, 0, 2)
        lab = QLabel(text); lab.setObjectName("Muted"); lab.setFixedWidth(LABEL_W)
        row.addWidget(lab)
        if isinstance(widget_or_layout, QHBoxLayout):
            row.addLayout(widget_or_layout)
        else:
            row.addWidget(widget_or_layout)
        row.addStretch(1)
        return row

    def _check(self, layout, key, text, tip: str = ""):
        cb = QCheckBox(text); self.w[key] = cb
        if tip:
            cb.setToolTip(tip)
        layout.addWidget(cb)

    def _spin(self, layout, key, text, lo, hi, step, integer=False):
        sp = _Spin() if integer else _DSpin()
        sp.setRange(lo, hi); sp.setSingleStep(step)
        if not integer:
            sp.setDecimals(1)
        sp.setFixedWidth(110)
        self.w[key] = sp
        layout.addLayout(self._labeled(text, sp))

    def _client(self, layout, key, text):
        cb = _Combo(); cb.addItems(CLIENT_OPTIONS); self.w[key] = cb
        cb.setFixedWidth(COMBO_W)
        layout.addLayout(self._labeled(text, cb))

    def _overlays_card(self):
        """v1.1.1 overlays: HUD bar (quest counters, lock / drag, position reset) and the Mini-Map (same controls as
        the Radar page) + its global key. Everything here applies live (GUI-only settings, no Save needed)."""
        from src.ui.widgets.minimap_controls import MinimapControls
        ctl = self.ctl
        c, l = self._card(t("settings.overlays"))
        hud_title = QLabel(t("settings.hud_title")); hud_title.setObjectName("Muted")
        l.addWidget(hud_title)
        self.hud_quests = QCheckBox(t("settings.hud_show_quests")); self.hud_quests.setToolTip(t("settings.hud_show_quests_tip"))
        self.hud_lock = QCheckBox(t("settings.hud_locked")); self.hud_lock.setToolTip(t("settings.hud_locked_tip"))
        l.addWidget(self.hud_quests); l.addWidget(self.hud_lock)
        self.hud_bg = _Slider(Qt.Orientation.Horizontal); self.hud_bg.setRange(0, int(round(_hud_max() * 100)))
        self.hud_bg.setToolTip(t("settings.hud_bg_tip")); self.hud_bg.setMinimumWidth(120)
        self.hud_bg_lbl = QLabel(); self.hud_bg_lbl.setObjectName("Muted"); self.hud_bg_lbl.setMinimumWidth(LABEL_W)
        hb = QHBoxLayout(); hb.setSpacing(12); hb.setContentsMargins(0, 2, 0, 2)
        hb.addWidget(self.hud_bg_lbl); hb.addWidget(self.hud_bg, 1)
        l.addLayout(hb)
        # v1.2.1: exact HUD position (px from the game window's top-left corner), applied live
        from src import overlay_prefs as OP
        self.hud_x = _Spin(); self.hud_x.setRange(*OP.HUD_OFFSET_X_RANGE); self.hud_x.setSuffix(" px")
        self.hud_y = _Spin(); self.hud_y.setRange(*OP.HUD_OFFSET_Y_RANGE); self.hud_y.setSuffix(" px")
        for sb, tip in ((self.hud_x, "settings.hud_offset_x_tip"), (self.hud_y, "settings.hud_offset_y_tip")):
            sb.setFixedWidth(110); sb.setToolTip(t(tip)); sb.setKeyboardTracking(False)
        l.addLayout(self._labeled(t("settings.hud_offset_x"), self.hud_x))
        l.addLayout(self._labeled(t("settings.hud_offset_y"), self.hud_y))
        row = QHBoxLayout(); row.setSpacing(8)
        self.hud_reset_btn = button(t("settings.hud_reset"), "reset")
        self.hud_reset_btn.setToolTip(t("settings.hud_reset_tip"))
        row.addWidget(self.hud_reset_btn); row.addStretch(1)
        l.addLayout(row)
        l.addWidget(hairline())
        mm_title = QLabel(t("minimap.title")); mm_title.setObjectName("Muted")
        l.addWidget(mm_title)
        self.minimap_controls = MinimapControls(ctl)
        l.addWidget(self.minimap_controls)
        # v1.2.4: exact Mini-Map position (px from the game window's RIGHT / TOP edge), applied live; the v1.2.5
        # background opacity slider sits in MinimapControls above (Offset X, Offset Y, Background opacity: all live)
        self.mm_x = _Spin(); self.mm_x.setRange(*OP.MINIMAP_OFFSET_X_RANGE); self.mm_x.setSuffix(" px")
        self.mm_y = _Spin(); self.mm_y.setRange(*OP.MINIMAP_OFFSET_Y_RANGE); self.mm_y.setSuffix(" px")
        for sb, tip in ((self.mm_x, "settings.minimap_offset_x_tip"), (self.mm_y, "settings.minimap_offset_y_tip")):
            sb.setFixedWidth(110); sb.setToolTip(t(tip)); sb.setKeyboardTracking(False)
        l.addLayout(self._labeled(t("settings.minimap_offset_x"), self.mm_x))
        l.addLayout(self._labeled(t("settings.minimap_offset_y"), self.mm_y))
        mr = QHBoxLayout(); mr.setSpacing(8)
        self.mm_reset_btn = button(t("settings.minimap_reset"), "reset")
        self.mm_reset_btn.setToolTip(t("settings.minimap_reset_tip"))
        mr.addWidget(self.mm_reset_btn); mr.addStretch(1)
        l.addLayout(mr)
        mk = QHBoxLayout(); mk.setSpacing(8)
        self.minimap_key_btn = button("", "key"); self.minimap_key_btn.setMinimumWidth(150)
        self.minimap_key_btn.setToolTip(t("settings.minimap_key_tip"))
        self.minimap_key_reset_btn = button(t("settings.minimap_key_reset"), "retry")
        mk.addWidget(self.minimap_key_btn); mk.addWidget(self.minimap_key_reset_btn)
        l.addLayout(self._labeled(t("settings.minimap_key"), mk))
        self.minimap_key_status = QLabel(""); self.minimap_key_status.setObjectName("Hint")
        self.minimap_key_status.setWordWrap(True)
        l.addWidget(self.minimap_key_status)
        # v1.2.4: Boss Rules popup (AOT alert at the top centre of the game window)
        l.addWidget(hairline())
        br_title = QLabel(t("settings.boss_rules_title")); br_title.setObjectName("Muted")
        l.addWidget(br_title)
        self.boss_enabled = QCheckBox(t("settings.boss_rules_enabled"))
        self.boss_enabled.setToolTip(t("settings.boss_rules_enabled_tip"))
        l.addWidget(self.boss_enabled)
        from src import boss_rules as BR
        self.boss_timeout = _Spin(); self.boss_timeout.setRange(*BR.TIMEOUT_RANGE); self.boss_timeout.setSuffix(" s")
        self.boss_timeout.setFixedWidth(110); self.boss_timeout.setKeyboardTracking(False)
        self.boss_timeout.setToolTip(t("settings.boss_rules_timeout_tip"))
        l.addLayout(self._labeled(t("settings.boss_rules_timeout"), self.boss_timeout))
        pr = QHBoxLayout(); pr.setSpacing(8)
        self.boss_preview_btn = button(t("settings.boss_rules_preview"), "view")
        self.boss_preview_btn.setToolTip(t("settings.boss_rules_preview_tip"))
        pr.addWidget(self.boss_preview_btn); pr.addStretch(1)
        l.addLayout(pr)
        self.boss_enabled.toggled.connect(lambda on: ctl.save_local_setting("boss_rules_enabled", bool(on)))
        self.boss_timeout.valueChanged.connect(lambda v: ctl.save_local_setting("boss_rules_timeout_sec", int(v)))
        self.boss_preview_btn.clicked.connect(lambda _=False: self.preview_boss_popup())
        self.mm_x.valueChanged.connect(lambda v: ctl.save_local_setting("minimap_offset_x", int(v)))
        self.mm_y.valueChanged.connect(lambda v: ctl.save_local_setting("minimap_offset_y", int(v)))
        self.mm_reset_btn.clicked.connect(lambda _=False: self.reset_minimap_position())
        self.hud_quests.toggled.connect(lambda on: ctl.save_local_setting("hud_show_quests", bool(on)))
        self.hud_lock.toggled.connect(lambda on: ctl.save_local_setting("hud_locked", bool(on)))
        self.hud_bg.valueChanged.connect(lambda v: ctl.save_local_setting("hud_bg_opacity", round(v / 100, 2)))
        self.hud_x.valueChanged.connect(lambda v: ctl.save_local_setting("hud_offset_x", int(v)))
        self.hud_y.valueChanged.connect(lambda v: ctl.save_local_setting("hud_offset_y", int(v)))
        self.hud_reset_btn.clicked.connect(lambda _=False: self.reset_hud_position())
        self.minimap_key_btn.clicked.connect(lambda _=False: self.capture_minimap_key())
        self.minimap_key_reset_btn.clicked.connect(lambda _=False: self.reset_minimap_key())
        ctl.settings_changed.connect(lambda ch: self._load_overlays() if set(ch) & {
            "hud_show_quests", "hud_locked", "hud_bg_opacity", "minimap_hotkey", "overlay_hotkey",
            "hud_offset", "hud_offset_x", "hud_offset_y", "minimap_offset_x", "minimap_offset_y",
            "boss_rules_enabled", "boss_rules_timeout_sec"} else None)
        self._load_overlays()
        return c

    def _load_overlays(self, error: str = ""):
        from src import boss_rules as BR, overlay_prefs as OP
        from src.gui.shell import clamp_hud_bg
        boxes = (self.hud_quests, self.hud_lock, self.hud_bg, self.hud_x, self.hud_y, self.mm_x, self.mm_y,
                 self.boss_enabled, self.boss_timeout)
        for w in boxes:
            w.blockSignals(True)
        self.hud_quests.setChecked(self.ctl.setting("hud_show_quests", True) is not False)
        self.hud_lock.setChecked(self.ctl.setting("hud_locked", True) is not False)
        op = clamp_hud_bg(self.ctl.setting("hud_bg_opacity", 0.0))
        self.hud_bg.setValue(int(round(op * 100)))
        x, y = OP.hud_offset_from_settings(lambda k: self.ctl.setting(k, None))
        self.hud_x.setValue(x); self.hud_y.setValue(y)
        mx, my = OP.minimap_offset_from_settings(lambda k: self.ctl.setting(k, None))
        self.mm_x.setValue(mx); self.mm_y.setValue(my)
        self.boss_enabled.setChecked(self.ctl.setting("boss_rules_enabled", True) is not False)
        self.boss_timeout.setValue(BR.clamp_timeout(self.ctl.setting("boss_rules_timeout_sec", BR.DEFAULT_TIMEOUT_S)))
        for w in boxes:
            w.blockSignals(False)
        self.hud_bg_lbl.setText(t("settings.hud_bg", n=int(round(op * 100))))
        cur = self.ctl.minimap_hotkey()
        self.minimap_key_btn.setText(cur)
        self.minimap_key_status.setText(error or t("settings.minimap_key_active", shortcut=cur))
        self.minimap_key_status.setStyleSheet(f"color: {theme.WARN};" if error else "")

    # ---- Liquid Glass 3D (v1.1.2): theme + glass controls, applied live (GUI-only settings, no Save needed) ----
    def _theme_controls(self, l):
        ctl = self.ctl
        self.theme_combo = _Combo(); self.theme_combo.setFixedWidth(COMBO_W)
        for key in theme.THEMES:
            self.theme_combo.addItem(t(f"settings.theme.{key}"), key)
        self.theme_combo.setToolTip(t("settings.theme_tip"))
        l.addLayout(self._labeled(t("settings.theme"), self.theme_combo))
        self.glass_box = QWidget(); self.glass_box.setObjectName("Bare")
        gl = QVBoxLayout(self.glass_box); gl.setContentsMargins(0, 0, 0, 0); gl.setSpacing(6)
        self.glass_intensity = _Slider(Qt.Orientation.Horizontal)
        lo, hi = theme.GLASS_INTENSITY_RANGE
        self.glass_intensity.setRange(int(lo * 100), int(hi * 100)); self.glass_intensity.setMinimumWidth(120)
        self.glass_intensity.setToolTip(t("settings.glass_intensity_tip"))
        self.glass_lbl = QLabel(); self.glass_lbl.setObjectName("Muted"); self.glass_lbl.setFixedWidth(LABEL_W)
        row = QHBoxLayout(); row.setSpacing(12); row.setContentsMargins(0, 2, 0, 2)
        row.addWidget(self.glass_lbl); row.addWidget(self.glass_intensity, 1)
        gl.addLayout(row)
        self.glass_tint = _Combo(); self.glass_tint.setFixedWidth(COMBO_W)
        for key in theme.GLASS_TINTS:
            self.glass_tint.addItem(t(f"settings.glass_tint.{key}"), key)
        gl.addLayout(self._labeled(t("settings.glass_tint"), self.glass_tint))
        # v1.2.0: Dynamic Chameleon + low-HP rim (glass only, applied live, default off)
        self.world_tint = QCheckBox(t("settings.world_tint")); self.world_tint.setToolTip(t("settings.world_tint_tip"))
        self.low_hp = QCheckBox(t("settings.low_hp")); self.low_hp.setToolTip(t("settings.low_hp_tip"))
        gl.addWidget(self.world_tint); gl.addWidget(self.low_hp)
        self.world_tint.toggled.connect(lambda on: ctl.save_local_setting("glass_world_tint", bool(on)))
        self.low_hp.toggled.connect(lambda on: ctl.save_local_setting("glass_low_hp", bool(on)))
        rr = QHBoxLayout(); rr.setSpacing(8)
        self.glass_reset_btn = button(t("settings.glass_reset"), "reset")
        self.glass_reset_btn.setToolTip(t("settings.glass_reset_tip"))
        self.backdrop_lbl = QLabel(""); self.backdrop_lbl.setObjectName("Hint"); self.backdrop_lbl.setWordWrap(True)
        rr.addWidget(self.glass_reset_btn); rr.addWidget(self.backdrop_lbl, 1)
        gl.addLayout(rr)
        l.addWidget(self.glass_box)
        self.theme_combo.currentIndexChanged.connect(
            lambda _=0: ctl.save_local_setting("ui_theme", self.theme_combo.currentData() or theme.DEFAULT_THEME))
        self.glass_intensity.valueChanged.connect(lambda v: ctl.save_local_setting("glass_intensity", round(v / 100, 2)))
        self.glass_tint.currentIndexChanged.connect(
            lambda _=0: ctl.save_local_setting("glass_tint", self.glass_tint.currentData() or theme.DEFAULT_GLASS_TINT))
        self.glass_reset_btn.clicked.connect(lambda _=False: self.reset_glass())
        ctl.settings_changed.connect(lambda ch: self.apply_theme() if set(ch) & set(THEME_KEYS) else
                                     (self._load_theme_controls() if set(ch) & set(CHAMELEON_KEYS) else None))
        self._load_theme_controls()

    def _load_theme_controls(self):
        c = self.ctl
        name = theme.resolve_theme(c.setting("ui_theme", theme.DEFAULT_THEME))
        inten = theme.clamp_glass_intensity(c.setting("glass_intensity", theme.DEFAULT_GLASS_INTENSITY))
        tint = theme.resolve_tint(c.setting("glass_tint", theme.DEFAULT_GLASS_TINT))
        boxes = (self.theme_combo, self.glass_intensity, self.glass_tint, self.world_tint, self.low_hp)
        for w in boxes:
            w.blockSignals(True)
        self.theme_combo.setCurrentIndex(max(0, self.theme_combo.findData(name)))
        self.glass_intensity.setValue(int(round(inten * 100)))
        self.glass_tint.setCurrentIndex(max(0, self.glass_tint.findData(tint)))
        self.world_tint.setChecked(c.setting("glass_world_tint", False) is True)
        self.low_hp.setChecked(c.setting("glass_low_hp", False) is True)
        for w in boxes:
            w.blockSignals(False)
        self.glass_lbl.setText(t("settings.glass_intensity", n=int(round(inten * 100))))
        self.glass_box.setVisible(name == "liquid_glass")
        return name, inten, tint

    def apply_theme(self) -> str:
        """Live theme switch: theme tokens -> app stylesheet (shell segment only) -> native backdrop. Returns the
        backdrop mode really applied ('acrylic' | 'mica' | 'none' | 'unsupported')."""
        from PyQt6.QtWidgets import QApplication
        from src.ui import dwm
        name, inten, tint = self._load_theme_controls()
        theme.set_theme(name, inten, tint)
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(theme.restyle(app.styleSheet()))
        mode = dwm.apply_theme_window(self.window()) if self.window() is not None else "unsupported"
        self.backdrop_lbl.setText(t(f"settings.backdrop.{mode}") if name == "liquid_glass" else "")
        self.ctl.theme_changed.emit(name)
        return mode

    def reset_glass(self):
        self.ctl.save_local_setting("glass_intensity", theme.DEFAULT_GLASS_INTENSITY)
        self.ctl.save_local_setting("glass_tint", theme.DEFAULT_GLASS_TINT)

    def reset_hud_position(self):
        from src import overlay_prefs as OP
        self.ctl.save_local_setting("hud_offset_x", OP.HUD_DEFAULT_OFFSET[0])
        self.ctl.save_local_setting("hud_offset_y", OP.HUD_DEFAULT_OFFSET[1])

    def reset_minimap_position(self):
        from src import overlay_prefs as OP
        self.ctl.save_local_setting("minimap_offset_x", OP.MINIMAP_DEFAULT_OFFSET[0])
        self.ctl.save_local_setting("minimap_offset_y", OP.MINIMAP_DEFAULT_OFFSET[1])

    def preview_boss_popup(self):
        """v1.2.4: show the Boss Rules popup now (also outside the game) with a real boss of the database when one has
        rules, else a clearly labelled example."""
        from src.ui.widgets.boss_rules_popup import boss_rules_service
        boss_rules_service(self.ctl).preview()

    def _conflict_name(self, detail: str) -> str:
        return {"overlay": t("settings.overlay_key"), "minimap": t("settings.minimap_key")}.get(
            detail) or self.ctl.action_name(detail)

    def set_minimap_key(self, spec: str) -> bool:
        ok, code, detail = self.ctl.set_minimap_hotkey(spec)
        if ok:
            self._load_overlays()
        else:
            name = self._conflict_name(detail) if code == "conflict" else detail
            self._load_overlays(t(f"settings.overlay_err_{code}", name=name))
        return ok

    def capture_minimap_key(self):
        from src.gui.widgets import HotkeyCapture
        from src import overlay_hotkey as ov
        dlg = HotkeyCapture(t("settings.minimap_key"), {}, "__minimap__", tl=self.ctl.translate, parent=self.window())
        def done(key, mods):
            try:
                self.set_minimap_key(ov.from_capture(key, mods))
            except ov.HotkeyError as e:
                self._load_overlays(t(f"settings.overlay_err_{e.code}", name=e.detail))
        dlg.captured.connect(done)
        dlg.exec()

    def reset_minimap_key(self):
        from src import overlay_hotkey as ov
        self.set_minimap_key(ov.MINIMAP_DEFAULT)

    # ---- v1.3.0 Fast Launcher (applied live, GUI-only: no Save, no backend restart) ----
    def _fast_launch_rows(self, l):
        from src.fast_launch import DEFAULT_ARGS
        l.addWidget(hairline())
        head = QLabel(t("launch.settings_title")); head.setObjectName("Section")
        l.addWidget(head)
        self.fl_args = QLineEdit(); self.fl_args.setPlaceholderText(DEFAULT_ARGS)
        self.fl_args.setMinimumWidth(260); self.fl_args.setMaximumWidth(INPUT_W)
        self.fl_args.setToolTip(t("launch.args_tip"))
        self.fl_reset = button(t("launch.args_default"), "reset")
        ar = QHBoxLayout(); ar.setSpacing(8); ar.addWidget(self.fl_args, 100); ar.addWidget(self.fl_reset)
        l.addLayout(self._labeled(t("launch.args"), ar))
        self.fl_exe = QLineEdit(); self.fl_exe.setReadOnly(True); self.fl_exe.setPlaceholderText(t("launch.exe_auto"))
        self.fl_exe.setMinimumWidth(200); self.fl_exe.setMaximumWidth(INPUT_W)
        self.fl_browse = button(t("launch.pick_exe"), "folder")
        self.fl_clear = button(t("ui.clear"), "trash")
        er = QHBoxLayout(); er.setSpacing(8)
        er.addWidget(self.fl_exe, 100); er.addWidget(self.fl_browse); er.addWidget(self.fl_clear)
        l.addLayout(self._labeled(t("launch.exe"), er))
        self.fl_status = QLabel(""); self.fl_status.setObjectName("Hint"); self.fl_status.setWordWrap(True)
        l.addWidget(self.fl_status)
        self.fl_args.editingFinished.connect(self.save_fast_args)
        self.fl_reset.clicked.connect(lambda _=False: self.reset_fast_args())
        self.fl_browse.clicked.connect(lambda _=False: self.browse_fast_exe())
        self.fl_clear.clicked.connect(lambda _=False: self.set_fast_exe(""))
        self._load_fast_launch()

    def _load_fast_launch(self, msg: str = "", error: bool = False):
        from src.fast_launch import DEFAULT_ARGS
        self.fl_args.setText(str(self.ctl.setting("fast_launch_args", DEFAULT_ARGS) or DEFAULT_ARGS))
        exe = str(self.ctl.setting("fast_launch_exe", "") or "")
        self.fl_exe.setText(exe)
        if not msg:
            root = self.ctl.game_root()
            msg = str(t("launch.root_found", path=root)) if root else str(t("launch.root_missing"))
            error = root is None and not exe
        self.fl_status.setText(msg)
        self.fl_status.setStyleSheet(f"color: {theme.WARN};" if error else "")

    def save_fast_args(self, text: str | None = None) -> bool:
        from src.fast_launch import DEFAULT_ARGS, split_args
        v = (self.fl_args.text() if text is None else text).strip() or DEFAULT_ARGS
        try:
            split_args(v)
        except ValueError as e:
            self._load_fast_launch(str(t("launch.err_bad_args", detail=e)), True)
            return False
        if v != self.ctl.setting("fast_launch_args"):
            self.ctl.save_local_setting("fast_launch_args", v)
        self._load_fast_launch(str(t("launch.args_saved", args=v)))
        return True

    def reset_fast_args(self):
        from src.fast_launch import DEFAULT_ARGS
        self.save_fast_args(DEFAULT_ARGS)

    def browse_fast_exe(self):
        from PyQt6.QtWidgets import QFileDialog
        start = str(self.ctl.game_root() or "C:/ProgramData/KingsIsle Entertainment")
        path, _ = QFileDialog.getOpenFileName(self.window(), t("launch.pick_exe"), start,
                                              "WizardGraphicalClient.exe (WizardGraphicalClient.exe);;Exe (*.exe)")
        if path:
            self.set_fast_exe(path)

    def set_fast_exe(self, path: str) -> bool:
        import os
        path = os.path.normpath(path) if path else ""
        if path and (os.path.basename(path).lower() != "wizardgraphicalclient.exe" or not os.path.isfile(path)):
            self._load_fast_launch(str(t("launch.err_bad_exe", path=path)), True)
            return False
        self.ctl.save_local_setting("fast_launch_exe", path)
        self._load_fast_launch(str(t("launch.exe_saved", path=path)) if path else "")
        return True

    # ---- v1.3.0 Italian translation (.wad) ----
    def _translation_card(self):
        c, l = self._card(t("wad.title"))
        self.wad_state = QLabel(t("wad.checking")); self.wad_state.setObjectName("Mono"); self.wad_state.setWordWrap(True)
        l.addWidget(self.wad_state)
        self.wad_detail = QLabel(""); self.wad_detail.setObjectName("Hint"); self.wad_detail.setWordWrap(True)
        l.addWidget(self.wad_detail)
        from src.ui.widgets.common import FlowLayout
        box = QWidget(); box.setObjectName("Bare")
        row = FlowLayout(box, hspacing=8, vspacing=8); row.setContentsMargins(0, 0, 0, 0)
        self.wad_import_btn = button(t("wad.import"), "download")
        self.wad_import_btn.setToolTip(t("wad.import_tip"))
        self.wad_apply_btn = button(t("wad.apply"), "check", primary=True)
        self.wad_apply_btn.setToolTip(t("wad.apply_tip"))
        self.wad_restore_btn = button(t("wad.restore"), "reset")
        self.wad_restore_btn.setToolTip(t("wad.restore_tip"))
        self.wad_refresh_btn = button(t("wad.refresh"), "refresh")
        for b in (self.wad_import_btn, self.wad_apply_btn, self.wad_restore_btn, self.wad_refresh_btn):
            row.addWidget(b)
        l.addWidget(box)
        self.wad_msg = QLabel(""); self.wad_msg.setObjectName("Muted"); self.wad_msg.setWordWrap(True)
        l.addWidget(self.wad_msg)
        note = QLabel(t("wad.note")); note.setObjectName("Hint"); note.setWordWrap(True)
        l.addWidget(note)
        self.wad_import_btn.clicked.connect(lambda _=False: self.import_wad())
        self.wad_apply_btn.clicked.connect(lambda _=False: self._wad("apply"))
        self.wad_restore_btn.clicked.connect(lambda _=False: self._wad("restore"))
        self.wad_refresh_btn.clicked.connect(lambda _=False: self._wad("status"))
        self.ctl.wad_result.connect(self.on_wad_result)
        self._wad_status: dict = {}
        self._wad("status")
        return c

    def _wad(self, action: str, path: str | None = None):
        if action != "status":
            self.wad_msg.setText(str(t("wad.working")))
            self.wad_msg.setStyleSheet("")
        for b in (self.wad_import_btn, self.wad_apply_btn, self.wad_restore_btn):
            b.setEnabled(False)
        self.ctl.wad_action(action, path)

    def import_wad(self, path: str | None = None):
        if path is None:
            from PyQt6.QtWidgets import QFileDialog
            local = self.ctl.local_wads()
            start = str(local[0].parent) if local else ""
            path, _ = QFileDialog.getOpenFileName(self.window(), t("wad.import"), start, "Wizard101 WAD (*.wad)")
        if path:
            self._wad("import", path)

    def on_wad_result(self, r: dict):
        st = r.get("status") or {}
        self._wad_status = st
        state = st.get("state", "no_game")
        self.wad_state.setText(str(t(f"wad.state_{state}", name=st.get("target", ""))))
        self.wad_state.setStyleSheet(f"color: {theme.OK if state == 'translation' else (theme.WARN if state in ('no_game', 'missing') else theme.TEXT)};")
        detail = []
        if st.get("translation"):
            detail.append(str(t("wad.stored", name=st.get("translation_name") or st.get("target", ""))))
        else:
            detail.append(str(t("wad.none_stored")))
        detail.append(str(t("wad.backup_yes") if st.get("backup") else t("wad.backup_no")))
        self.wad_detail.setText("  ·  ".join(detail))
        if r.get("action") != "status" or not r.get("ok"):
            if r.get("ok"):
                self.wad_msg.setText(str(t(f"wad.done_{r.get('action')}")))
                self.wad_msg.setStyleSheet(f"color: {theme.OK};")
            else:
                code = r.get("code", "error")
                known = ("game_running", "game_check_failed", "no_game", "no_translation", "no_backup", "invalid_file",
                         "empty_file", "not_wad", "permission", "other_active")
                key = f"wad.err_{code}" if code in known else "wad.err_other"
                self.wad_msg.setText(str(t(key, detail=r.get("message", ""))))
                self.wad_msg.setStyleSheet(f"color: {theme.ERR};")
        has_game = state != "no_game"
        self.wad_import_btn.setEnabled(True)
        self.wad_apply_btn.setEnabled(has_game and bool(st.get("translation")) and state != "translation")
        self.wad_restore_btn.setEnabled(has_game and bool(st.get("backup")) and state == "translation")

    def _updates_card(self):
        ctl = self.ctl
        c, l = self._card(t("ui.updates_github"))
        self.version_lbl = QLabel(t("settings.current_version", version=ctl.app_version())); self.version_lbl.setObjectName("Mono")
        l.addWidget(self.version_lbl)
        self.repo_edit = QLineEdit(); self.repo_edit.setPlaceholderText("owner/repo"); self.w['update_repo'] = self.repo_edit
        self.repo_edit.setFixedWidth(INPUT_W)
        l.addLayout(self._labeled(t("settings.repository"), self.repo_edit))
        self.token_edit = QLineEdit(); self.token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.token_edit.setPlaceholderText(t("settings.token_ph"))
        self.token_edit.setMinimumWidth(240); self.token_edit.setMaximumWidth(380)
        self.token_save_btn = button(t("ui.save"), "key"); self.token_clear_btn = button(t("ui.clear"), "trash")
        row = QHBoxLayout(); row.setSpacing(8)               # compact group: input + Save + Clear, one stretch after
        row.addWidget(self.token_edit, 100)
        row.addWidget(self.token_save_btn); row.addWidget(self.token_clear_btn)
        row.addStretch(1)
        trow = QHBoxLayout(); trow.setSpacing(12); trow.setContentsMargins(0, 2, 0, 2)
        tlab = QLabel(t("ui.token")); tlab.setObjectName("Muted"); tlab.setFixedWidth(LABEL_W)
        trow.addWidget(tlab); trow.addLayout(row, 1)
        l.addLayout(trow)
        self.token_state = QLabel(""); self.token_state.setObjectName("Hint")
        l.addWidget(self.token_state)
        cb = QCheckBox(t("ui.check_for_updates_on_startup")); self.w['update_check_on_start'] = cb
        cb.setToolTip(t("settings.check_start_tip"))
        l.addWidget(cb)
        row2 = QHBoxLayout(); row2.setSpacing(8)
        self.check_btn = button(t("ui.check_now"), "refresh", primary=True)
        self.open_btn = button(t("ui.show_update"), "download"); self.open_btn.hide()
        self.update_status = QLabel(""); self.update_status.setObjectName("Muted"); self.update_status.setWordWrap(True)
        row2.addWidget(self.check_btn); row2.addWidget(self.open_btn); row2.addWidget(self.update_status, 1)
        l.addLayout(row2)
        self.token_save_btn.clicked.connect(self.save_token)
        self.token_clear_btn.clicked.connect(self.clear_token)
        self.check_btn.clicked.connect(self.check_now)
        self.open_btn.clicked.connect(lambda _=False: self.show_update())
        self._refresh_token_state()
        return c

    # ---- load / save ----
    def _value(self, key):
        v = self.ctl.setting(key, None)
        return self.ctl.default_setting(key) if v is None and key not in CLIENT_KEYS else v

    def load(self):
        for key, w in self.w.items():
            v = self._value(key)
            if isinstance(w, QCheckBox):
                w.setChecked(bool(v))
            elif isinstance(w, QSpinBox):
                w.setValue(int(v if v is not None else 9))
            elif isinstance(w, QDoubleSpinBox):
                w.setValue(float(v if v is not None else 5.0))
            elif key == 'ui_accent':
                w.setCurrentText(theme.ACCENT_PRESETS[theme.resolve_accent(v)]["label"])
            elif key == 'locale':
                w.setCurrentIndex(max(0, w.findData(i18n.normalize(v))))
            elif isinstance(w, QComboBox):
                w.setCurrentText(str(v) if v else ('None' if key in CLIENT_KEYS else ''))
            elif isinstance(w, QLineEdit):
                w.setText(str(v or ''))
        self.restart_note.hide()

    def collect(self) -> dict:
        out = {}
        for key, w in self.w.items():
            if isinstance(w, QCheckBox):
                out[key] = w.isChecked()
            elif isinstance(w, QSpinBox):
                out[key] = w.value()
            elif isinstance(w, QDoubleSpinBox):
                out[key] = w.value()
            elif key == 'ui_accent':
                out[key] = next((k for k, a in theme.ACCENT_PRESETS.items() if a["label"] == w.currentText()), theme.DEFAULT_ACCENT)
            elif key == 'locale':
                out[key] = w.currentData() or i18n.DEFAULT_LANGUAGE
            elif isinstance(w, QComboBox):
                txt = w.currentText()
                out[key] = (None if txt == 'None' else txt) if key in CLIENT_KEYS else txt
            elif isinstance(w, QLineEdit):
                out[key] = w.text().strip() if key == 'update_repo' else w.text()
        return out

    def save(self) -> dict:
        new = self.collect()
        old = {k: self._value(k) for k in new}
        changed = {k: v for k, v in new.items() if v != old.get(k)}
        restart = set(self.ctl.apply_settings(changed)) if changed else set()
        if changed.keys() & RESTART_EXTRA:
            restart |= changed.keys() & RESTART_EXTRA
        self.restart_note.setVisible(bool(restart))
        if 'ui_accent' in changed:
            self.apply_accent(changed['ui_accent'])
        if 'locale' in changed:
            i18n.set_language(changed['locale'])            # live: every bound widget re-translates, no state is lost
            self._refresh_dynamic()
        return changed

    def apply_accent(self, name: str):
        """Live accent switch: re-style the app and retint icons (no restart)."""
        from PyQt6.QtWidgets import QApplication
        theme.set_accent(name)
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(theme.restyle(app.styleSheet()))
        self.ctl.accent_changed.emit(theme.ACCENT_NAME)

    # ---- show / hide window key (applies live, independent of the Save button) ----
    def _refresh_overlay_key(self, error: str = ""):
        cur = self.ctl.overlay_hotkey()
        self.overlay_key_btn.setText(cur)
        self.overlay_status.setText(error or t("settings.overlay_key_active", shortcut=cur))
        self.overlay_status.setStyleSheet(f"color: {theme.WARN};" if error else "")

    def set_overlay_key(self, spec: str) -> bool:
        ok, code, detail = self.ctl.set_overlay_hotkey(spec)
        if ok:
            self._refresh_overlay_key()
        else:
            self._refresh_overlay_key(t(f"settings.overlay_err_{code}", name=self._conflict_name(detail) if code == "conflict" else detail))
        return ok

    def capture_overlay_key(self):
        from src.gui.widgets import HotkeyCapture
        from src import overlay_hotkey as ov
        dlg = HotkeyCapture(t("settings.overlay_key"), {}, "__overlay__", tl=self.ctl.translate, parent=self.window())
        def done(key, mods):
            try:
                self.set_overlay_key(ov.from_capture(key, mods))
            except ov.HotkeyError as e:
                self._refresh_overlay_key(t(f"settings.overlay_err_{e.code}", name=e.detail))
        dlg.captured.connect(done)
        dlg.exec()

    def reset_overlay_key(self):
        self.ctl.reset_overlay_hotkey()
        self._refresh_overlay_key()

    def _refresh_dynamic(self):
        self._refresh_overlay_key()
        self._refresh_token_state()
        self.restart_note.setText("* " + self.tl('settings_restart_note'))

    # ---- updater ----
    def _refresh_token_state(self):
        self.token_state.setText(t("settings.token_saved") if self.ctl.update_token_present() else t("settings.token_none"))

    def save_token(self):
        t = self.token_edit.text().strip()
        if t:
            self.ctl.save_update_token(t)
            self.token_edit.clear()
        self._refresh_token_state()

    def clear_token(self):
        self.ctl.clear_update_token()
        self.token_edit.clear()
        self._refresh_token_state()

    def check_now(self):
        repo = self.repo_edit.text().strip()
        if repo and repo != self.ctl.update_repo():
            self.ctl.apply_settings({'update_repo': repo})
        self.update_status.setText(t("settings.checking"))
        self.check_btn.setEnabled(False)
        self.ctl.check_updates(manual=True)

    def _on_checked(self, rel, error: str, manual: bool):
        self.check_btn.setEnabled(True)
        if error:
            self.update_status.setText(t("update.error", error=error))
        elif rel is not None:
            self.update_status.setText(t("settings.update_available", version=rel.version))
            self.open_btn.show()
        elif manual:
            self.update_status.setText(t("settings.up_to_date", version=self.ctl.app_version()))

    def show_update(self):
        rel = self.ctl.available_update()
        if rel is not None:
            from src.ui.update_dialog import UpdateDialog
            UpdateDialog(self.ctl, rel, self.window()).exec()

    def layout_keys(self) -> dict:
        return {"overlay_settings": self.minimap_controls, "hud_settings": self.hud_lock, "hud_bg": self.hud_bg,
                "theme": self.theme_combo, "hud_offset": self.hud_x, "minimap_offset": self.mm_x,
                "minimap_bg_opacity": self.minimap_controls.bg,
                "boss_rules": self.boss_preview_btn}

    def exports(self) -> dict:
        return {"save": self.save, "load": self.load}
