import json
import os
import shutil
import tempfile
from pathlib import Path

from src import app_dirs
from src import design


DEFAULT_THEME = dict(design.DEFAULT_THEME)

DEFAULT_SETTINGS = {
    # [settings]
    "speed_multiplier": 5.0,
    "use_potions": True,
    "drop_logging": True,
    "use_anti_afk": True,
    "buy_potions": True,
    "freecam_scroll_speed": True,    # mouse wheel changes the freecam speed (middle click = default)
    # [gui]
    "on_top": True,
    "locale": "en",
    "font": "Segoe UI",
    "font_size": 9,
    "ui_accent": "steel",
    # [sigil]
    "use_team_up": False,
    "client_to_follow": None,
    # [questing]
    "client_to_boost": None,
    "friend_teleport": False,
    "gear_switching_in_solo_zones": False,
    "hitter_client": None,
    # [auto pet]
    "ignore_pet_level_up": False,
    "only_play_dance_game": False,
    # [combat]
    "kill_minions_first": False,
    "automatic_team_based_combat": False,
    "discard_duplicate_cards": True,
    # v1.2.5 fix: start the Combat module by itself when a client enters a battle. Strictly opt-in (only a real True
    # counts); entering a battle never starts Combat otherwise (src.combat_optin)
    "combat_auto_start": False,
    "combat_optin_migrated": False,
    "friend_tp_hotkey_migrated": False,      # untouched plain-8 Friend TP moved once (1.2.5: to Ctrl+B, 1.3.0: Ctrl+8)
    "friend_tp_hotkey_migrated_v130": False,  # v1.3.0: untouched 1.2.5 default Ctrl+B moved to Ctrl+8 once
    # v1.3.0 Fast Launcher / Italian translation (.wad); applied live from Settings, never sent to the backend
    "fast_launch_args": "-L login-it.eu.wizard101.com 12000 -A it",
    "fast_launch_exe": "",                   # manual WizardGraphicalClient.exe when the game folder is not detected
    # [client]
    # Arms freeform window resizing on game clients: a draggable resize border plus
    # automatic camera-aspect correction so the 3D view fills any window size
    # undistorted. Disable to leave game windows untouched.
    "client_resizing": True,
    # Force the window resize border / aspect correction on clients. Off by default:
    # borderless clients are left completely untouched (no style/size changes).
    "force_resize_border": False,
    # Real window title prefix: clients become "<prefix>-1", "<prefix>-2", ...
    "client_title_prefix": "Erebus",
    # Window title mode (live): "prefix" -> <prefix>-N, "original" -> leave the game's
    # own title, "character" -> show the active wizard name.
    "client_title_mode": "prefix",
    # character mode: True -> "<prefix>-N — <Wizard>", False -> just "<Wizard>".
    "show_character_name_in_title": True,
    # [launcher]
    "remember_chosen_clients": False,
    "auto_attach": True,
    # [shell]
    "overlay_mode": True,            # borderless always-on-top overlay; False = standard window (restart to apply)
    "overlay_hotkey": "Insert",
    # Keybinds: master switch for the global action hotkeys (Kill Tool is exempt) and badge visibility in Controls.
    "hotkeys_enabled": True,
    "show_keybinds": True,
    "presets_custom": {},            # Controls -> Presets: user presets {name: {"toggles": {...}, "targets": {...}}}
    "hud_enabled": True,
    # v1.1.1 overlays (GUI-only: saved with save_local_setting, never sent to the backend)
    "hud_show_quests": True,         # `<World> d/t · <Zone> d/t` side-quest counters in the HUD / top bar
    "hud_locked": True,              # click-through; unlocked = draggable
    "hud_offset": [12, 8],           # v1.1.1-1.2.0 drag offset, read only to migrate a dragged bar (overlay_prefs)
    # v1.2.1: px from the game window's TOP-LEFT corner (Settings -> Overlays, live). None = default (124, 8): clear of
    # the Crown Shop button in the game's top-left corner
    "hud_offset_x": None,
    "hud_offset_y": None,
    "minimap_enabled": False,        # Mini-Map 2D overlay: off on first start
    "minimap_locked": True,          # locked = click-through (clicks reach Wizard101)
    "minimap_opacity": 0.85,
    "minimap_zoom": 3,               # v1.1.1/1.1.2 index (old 9-level table); migrated by radar.saved_zoom_index
    "minimap_zoom_index": None,      # v1.1.3: index into the extended radar.ZOOM_LEVELS (None = migrate minimap_zoom)
    "sync_sigil_exit": False,        # v1.1.3 Sync Bar: the others leave the sigil countdown when one client walks off
    "orbit_prefs": {},               # v1.1.3 Combat orbit: {radius, height, speed, reverse} (GUI-only, sent as OrbitConfig)
    # v1.2.0 (GUI-only, applied live)
    "sync_formation": "stack",       # Sync Bar formation: stack | v | bodyguard | file | orbit (src.formations)
    "sync_formation_spacing": 90,    # distance between followers (world units, 40..400)
    "glass_world_tint": False,       # Liquid Glass 3D: Dynamic Chameleon (accent + glass tint follow the client's world)
    "glass_low_hp": False,           # Liquid Glass 3D: soft red pulsing glass rim under 25 % HP in combat
    "duel_report_popup": True,       # show the Post-Duel Report card when a duel ends (Stats keeps the last one anyway)
    "minimap_geometry": None,        # [x, y, w, h] once moved / resized (v1.2.4: only w / h used with the offsets)
    # v1.2.4: px from the game window's RIGHT edge / TOP edge (Settings -> Overlays, live). None = default (v1.2.5:
    # 340, 48): clear of Wizard101's Friends button and of the open Friends list, with a gap
    "minimap_offset_x": None,
    "minimap_offset_y": None,
    "minimap_offset_migrated": False,  # v1.2.5: a stored v1.2.4 default x (270) was moved to the new default once
    "minimap_bg_opacity": 0.0,       # v1.2.5: Mini-Map background square / border / rings, 0 = dots only (0..1)
    # v1.2.5 Combat Cam (GUI-only, sent to the backend as OrbitConfig, applied live)
    "combat_cam_preset": "cinematic",  # orbit (Fluid orbit) | cinematic (Cinematic direction) | extreme (Extreme action)
    "combat_cam_shake": 0.6,         # impact camera shake 0..1 (0 = never shakes)
    "combat_cam_hz": 90,             # camera motion loop rate: 60 | 90 | 120 Hz
    "combat_cam_follow_casts": True,  # v1.3.0: Fluid orbit follows every cast (caster -> target), then glides back
    "minimap_hotkey": "Alt+M",
    # v1.2.4 Boss Rules popup (always on top, top centre of the game window; GUI-only, applied live)
    "boss_rules_enabled": True,
    "boss_rules_timeout_sec": 12,    # compact alert auto-hide, 5..30 s (hover pauses it, Pin disables it)
    # v1.1.2 (GUI-only as well)
    "hud_bg_opacity": 0.0,           # HUD bar background: 0 = transparent (text outline keeps it readable), max 0.6
    "radar_mode": "2d",              # Radar page view: 2d | 3d (the Mini-Map is always 2D)
    "radar_show_clients": True,      # Radar / Mini-Map: Other clients (our hooked clients)
    "radar_show_players": True,      # Radar / Mini-Map: Other players (other people's wizards in the zone)
    "radar3d_outlines": True,        # Radar 3D: static zone outlines when already cached
    "ui_theme": "classic",           # classic | liquid_glass
    "glass_intensity": 0.6,          # Liquid Glass 3D: glass strength 0.2..1.0
    "glass_tint": "accent",          # Liquid Glass 3D: accent | neutral | cool | warm
    "active_profile": "Questing",
    "extra_script_dirs": [],
    # Verify/patch game files (via the bundled wizpatch binary) before launching.
    # Opt-in: adds a CRC check + downloads over the network to each launch.
    "verify_patch_files": False,
    # [updates] GitHub Releases auto-update (token lives in updater_token.local, never here)
    "update_repo": "",
    "update_check_on_start": True,
}

RESTART_REQUIRED_KEYS = {"overlay_mode"}

# Maps ini section+key -> DEFAULT_SETTINGS key with type coercion
_INI_SETTINGS_MAP = {
    ("settings", "speed_multiplier"): ("speed_multiplier", float),
    ("settings", "use_potions"): ("use_potions", bool),
    ("settings", "drop_logging"): ("drop_logging", bool),
    ("settings", "use_anti_afk"): ("use_anti_afk", bool),
    ("settings", "buy_potions"): ("buy_potions", bool),
    ("gui", "on_top"): ("on_top", bool),
    ("gui", "theme"): ("theme", str),
    ("gui", "text_color"): ("text_color", str),
    ("gui", "button_color"): ("button_color", str),
    ("gui", "locale"): ("locale", str),
    ("gui", "font"): ("font", str),
    ("gui", "font_size"): ("font_size", int),
    ("sigil", "use_team_up"): ("use_team_up", bool),
    ("sigil", "client_to_follow"): ("client_to_follow", str),
    ("questing", "client_to_boost"): ("client_to_boost", str),
    ("questing", "friend_teleport"): ("friend_teleport", bool),
    ("questing", "gear_switching_in_solo_zones"): ("gear_switching_in_solo_zones", bool),
    ("questing", "hitter_client"): ("hitter_client", str),
    ("auto pet", "ignore_pet_level_up"): ("ignore_pet_level_up", bool),
    ("auto pet", "only_play_dance_game"): ("only_play_dance_game", bool),
    ("combat", "kill_minions_first"): ("kill_minions_first", bool),
    ("combat", "automatic_team_based_combat"): ("automatic_team_based_combat", bool),
    ("combat", "discard_duplicate_cards"): ("discard_duplicate_cards", bool),
}


DEFAULT_HOTKEYS = {
    "toggle_speed": {"key": "F5", "modifiers": []},
    "toggle_combat": {"key": "NINE", "modifiers": ["CTRL"]},   # v1.2.5 fix: was plain 9 (typed by mistake in game)
    "toggle_dialogue": {"key": "F4", "modifiers": []},
    "toggle_dialogue_side_quests": {"key": "F4", "modifiers": ["SHIFT"]},
    "toggle_sigil": {"key": "F2", "modifiers": []},
    "toggle_questing": {"key": "F3", "modifiers": []},
    "toggle_freecam": {"key": "F1", "modifiers": []},
    "freecam_tp": {"key": "F1", "modifiers": ["SHIFT"]},
    "toggle_combat_orbit": {"key": "F11", "modifiers": []},
    "quest_tp": {"key": "F7", "modifiers": []},
    "mass_tp": {"key": "F6", "modifiers": []},
    "xyz_sync": {"key": "F8", "modifiers": []},
    "x_press": {"key": "X", "modifiers": []},
    "friend_tp": {"key": "EIGHT", "modifiers": ["CTRL"]},      # v1.3.0: Ctrl+8 (1.2.5: Ctrl+B; before: plain 8, typed by mistake)
    "kill_tool": {"key": "F9", "modifiers": []},
    "toggle_auto_pet": None,
    "toggle_auto_potion": None,
    "toggle_drops": None,
}

# (action, old default, new default, settings flag): moved once by SettingsManager._migrate_hotkey_defaults
FRIEND_TP_KEY = {"key": "EIGHT", "modifiers": ["CTRL"]}
HOTKEY_MIGRATIONS = (
    # untouched plain 8 (<= 1.2.4) and untouched Ctrl+B (1.2.5 default) both go to Ctrl+8, once each
    ("friend_tp", {"key": "EIGHT", "modifiers": []}, FRIEND_TP_KEY, "friend_tp_hotkey_migrated"),
    ("friend_tp", {"key": "B", "modifiers": ["CTRL"]}, FRIEND_TP_KEY, "friend_tp_hotkey_migrated_v130"),
)

# Maps ini key names -> action_id
_INI_KEY_MAP = {
    "toggle_speed_multiplier": "toggle_speed",
    "toggle_auto_combat": "toggle_combat",
    "toggle_auto_dialogue": "toggle_dialogue",
    "toggle_auto_sigil": "toggle_sigil",
    "toggle_auto_questing": "toggle_questing",
    "toggle_freecam": "toggle_freecam",
    "quest_teleport": "quest_tp",
    "mass_quest_teleport": "mass_tp",
    "sync_client_locations": "xyz_sync",
    "x_press": "x_press",
    "friend_teleport": "friend_tp",
    "kill_tool": "kill_tool",
}


def _theme_path() -> Path:
    return app_dirs.theme_file()


def atomic_write_text(path: Path, text: str, backup: bool = True) -> None:
    """Write via temp file + os.replace; keep the previous good file as <name>.bak."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        if backup and path.exists():
            shutil.copy2(path, path.with_name(path.name + ".bak"))
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class SettingsManager:
    def __init__(self, settings_path: str | None = None):
        if settings_path is None:
            self._path = app_dirs.settings_file()
        else:
            self._path = Path(settings_path)
        self.recovered_from: str | None = None  # 'backup' | 'defaults' when the main file was unreadable

        self._data: dict = {}
        self._load()

    def _read_json(self, path: Path):
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("settings root must be an object")
        return data

    def _load(self):
        if self._path.exists():
            try:
                self._data = self._read_json(self._path)
            except (ValueError, OSError):
                bak = self._path.with_name(self._path.name + ".bak")
                try:
                    self._data = self._read_json(bak)
                    self.recovered_from = "backup"
                except (ValueError, OSError):
                    self._data = {}
                    self.recovered_from = "defaults"
                try:  # keep the corrupt file for inspection
                    shutil.copy2(self._path, self._path.with_name(self._path.name + ".corrupt"))
                except OSError:
                    pass
                self._save()
        if "hotkeys" not in self._data:
            self._data["hotkeys"] = dict(DEFAULT_HOTKEYS)
            self._save()
        self._migrate_combat_optin()
        self._migrate_hotkey_defaults()

    def _migrate_hotkey_defaults(self):
        """v1.2.5, once per entry of HOTKEY_MIGRATIONS: an untouched old default moves to the new one, unless another
        action already uses the new keys; a key the user chose is kept."""
        from src.combat_optin import _same_binding
        hks = self._data.setdefault("hotkeys", {})
        s = self._data.setdefault("settings", {})
        changed = False
        for action, old, new, flag in HOTKEY_MIGRATIONS:
            if self.get_setting(flag) is True:
                continue
            s[flag] = True
            changed = True
            taken = any(_same_binding(b, new) for a, b in hks.items() if a != action)
            if _same_binding(hks.get(action), old) and not taken:
                hks[action] = dict(new, modifiers=list(new["modifiers"]))
        if changed:
            try:
                self._save()
            except OSError:
                pass

    def _migrate_combat_optin(self):
        """v1.2.5 fix, once: Combat auto-start back to OFF (legacy keys cleared) and the untouched old plain-9 Combat
        hotkey moved to Ctrl+9 (a stray 9 in game switched the Combat bot on)."""
        from src import combat_optin
        st, hk = combat_optin.settings_migration(self.get_setting, self._data.get("hotkeys") or {})
        if not st and not hk:
            return
        s = self._data.setdefault("settings", {})
        for k, v in st.items():
            if v is None:
                s.pop(k, None)
            else:
                s[k] = v
        if hk:
            self._data.setdefault("hotkeys", {}).update(hk)
        try:
            self._save()
        except OSError:
            pass

    def _save(self):
        atomic_write_text(self._path, json.dumps(self._data, indent=2))

    def get_hotkeys(self) -> dict:
        return dict(self._data.get("hotkeys", DEFAULT_HOTKEYS))

    def set_hotkey(self, action_id: str, key: str, modifiers: list[str]):
        self._data.setdefault("hotkeys", {})[action_id] = {
            "key": key,
            "modifiers": modifiers,
        }
        self._save()

    def clear_hotkey(self, action_id: str):
        self._data.setdefault("hotkeys", {})[action_id] = None
        self._save()

    def reset_hotkeys(self):
        self._data["hotkeys"] = dict(DEFAULT_HOTKEYS)
        self._save()

    def get_settings(self) -> dict:
        defaults = dict(DEFAULT_SETTINGS)
        defaults.update(self._data.get("settings", {}))
        return defaults

    def get_setting(self, key):
        return self._data.get("settings", {}).get(key, DEFAULT_SETTINGS.get(key))

    def set_setting(self, key, value):
        self._data.setdefault("settings", {})[key] = value
        self._save()

    def set_settings(self, settings_dict: dict):
        s = self._data.setdefault("settings", {})
        s.update(settings_dict)
        self._save()

    def get_recent_imports(self, category: str) -> list:
        return list(self._data.get("recent_imports", {}).get(category, []))

    def add_recent_import(self, category: str, filepath: str, max_recent: int = 10):
        ri = self._data.setdefault("recent_imports", {})
        recent = ri.setdefault(category, [])
        if filepath in recent:
            recent.remove(filepath)
        recent.insert(0, filepath)
        del recent[max_recent:]
        self._save()

    def get_theme(self) -> dict:
        tp = _theme_path()
        theme = dict(DEFAULT_THEME)
        if tp.exists():
            try:
                data = json.loads(tp.read_text(encoding="utf-8"))
                theme.update(data)
            except (json.JSONDecodeError, OSError):
                pass
        else:
            atomic_write_text(tp, json.dumps(theme, indent=2), backup=False)
        return theme

    def set_theme(self, theme_dict: dict):
        tp = _theme_path()
        atomic_write_text(tp, json.dumps(theme_dict, indent=2))

    def export_theme(self, filepath: str):
        shutil.copy2(str(_theme_path()), filepath)

    def import_theme(self, filepath: str) -> dict:
        theme = dict(DEFAULT_THEME)
        try:
            data = json.loads(Path(filepath).read_text(encoding="utf-8"))
            theme.update(data)
        except (json.JSONDecodeError, OSError):
            pass
        self.set_theme(theme)
        return theme

    def migrate_theme_from_settings(self):
        """One-time migration: derive theme file from old settings keys."""
        tp = _theme_path()
        if tp.exists():
            return
        s = self._data.get("settings", {})
        old_theme = s.get("theme")
        old_text = s.get("text_color")
        old_btn = s.get("button_color")
        if old_theme is None and old_text is None and old_btn is None:
            return
        t = old_theme.lower() if isinstance(old_theme, str) else "black"
        if t in ("black", "dark"):
            bg = "#1e1e1e"
            alt = "#2d2d2d"
        else:
            bg = "#f0f0f0"
            alt = "#ffffff"
        tc = old_text if isinstance(old_text, str) else "#ffffff"
        bc = old_btn if isinstance(old_btn, str) else "#4a019e"
        sc = tc if tc else ("#e0e0e0" if t in ("black", "dark") else "#333333")
        theme = {
            "bg_color": bg,
            "alt_bg": alt,
            "text_color": tc,
            "button_color": bc,
            "stroke_color": sc,
            "titlebar_bg": bg,
        }
        self.set_theme(theme)
        for k in ("theme", "text_color", "button_color"):
            s.pop(k, None)
        self._save()

    def migrate_settings_from_ini(self, parser):
        """One-time migration of all ini sections into settings.json."""
        if self._data.get("_settings_migrated"):
            return

        migrated = dict(DEFAULT_SETTINGS)
        for (section, ini_key), (settings_key, typ) in _INI_SETTINGS_MAP.items():
            raw = parser.get(section, ini_key, fallback=None)
            if raw is None:
                continue
            if typ is bool:
                migrated[settings_key] = raw.lower() in ("true", "yes", "1", "on")
            elif typ is float:
                try:
                    migrated[settings_key] = float(raw)
                except ValueError:
                    pass
            elif typ is int:
                try:
                    migrated[settings_key] = int(raw)
                except ValueError:
                    pass
            else:
                val = raw.strip()
                migrated[settings_key] = val if val else None

        # Normalize empty strings to None for client fields
        for k in ("client_to_follow", "client_to_boost", "hitter_client"):
            if migrated.get(k) is not None and not migrated[k].strip():
                migrated[k] = None

        self._data["settings"] = migrated
        self._data["_settings_migrated"] = True
        self._save()

    def migrate_from_ini(self, parser):
        """One-time migration from ini [hotkeys] section if settings.json didn't already exist."""
        if self._path.exists() and self._data.get("_migrated"):
            return

        if not parser.has_section("hotkeys"):
            self._data["_migrated"] = True
            self._save()
            return

        hotkeys = dict(DEFAULT_HOTKEYS)
        for ini_key, action_id in _INI_KEY_MAP.items():
            value = parser.get("hotkeys", ini_key, fallback=None)
            if value is not None:
                # The ini stores just the key name (no modifier info)
                # Special case: dialogue also has shift variant
                if action_id == "toggle_dialogue":
                    hotkeys["toggle_dialogue"] = {"key": value, "modifiers": []}
                    hotkeys["toggle_dialogue_side_quests"] = {"key": value, "modifiers": ["SHIFT"]}
                elif action_id == "toggle_freecam":
                    hotkeys["toggle_freecam"] = {"key": value, "modifiers": []}
                    hotkeys["freecam_tp"] = {"key": value, "modifiers": ["SHIFT"]}
                else:
                    hotkeys[action_id] = {"key": value, "modifiers": []}

        self._data["hotkeys"] = hotkeys
        self._data["_migrated"] = True
        self._save()


