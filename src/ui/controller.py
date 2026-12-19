"""UI <-> backend bridge. Pages only ever talk to a Controller; they never import backend code.

* Controller      - interface + Qt signals the UI binds to
* MockController  - self-contained fake backend (python -m src.ui.pilot)
* QueueController - adapter for the existing GUI queues (used when pages replace the old tabs)
"""
from __future__ import annotations

import threading
from dataclasses import dataclass

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from src import updater
from src.client_registry import TITLE_SEP
from src.version import APP_VERSION


@dataclass
class ClientInfo:
    hwnd: int
    pid: int
    title: str                 # real window title (erebus-1 ...)
    label: str                 # short label for UI/logs (P1)
    character: str = ""
    hook_state: str = "pending"   # ok | pending | failed | unhooked
    hook_error: str = ""
    nick: str = ""             # saved-account nickname, if launched from the vault


@dataclass
class HotkeyAction:
    id: str
    name: str
    icon: str                      # key in src.ui.icons
    is_toggle: bool = False        # shows live on/off state
    tag: str = ""                  # widget_tags key base ("<tag>Status") the backend updates


def hotkey_catalog(tl) -> list:
    """[(category, [HotkeyAction])] - same actions/ids as the legacy Hotkeys tab."""
    A = HotkeyAction
    return [
        (tl('cat_toggles'), [
            A("toggle_speed", tl('speedhack'), "gauge", True, tl('speedhack')),
            A("toggle_combat", tl('combat_toggle'), "combat", True, tl('combat_toggle')),
            A("toggle_dialogue", tl('dialogue'), "speech", True, tl('dialogue')),
            A("toggle_dialogue_side_quests", tl('dialogue_side_quests'), "speech", True, 'SideQuestAccept'),
            A("toggle_sigil", tl('sigil'), "bot", True, tl('sigil')),
            A("toggle_questing", tl('questing'), "brain", True, tl('questing')),
            A("toggle_auto_pet", tl('auto_pet'), "paw", True, tl('auto_pet')),
            A("toggle_auto_potion", tl('auto_potion'), "flask", True, tl('auto_potion')),
            A("toggle_drops", tl('no_drops'), "scrolltext", True, 'No Drops'),
            A("toggle_freecam", tl('freecam'), "cctv", True, tl('freecam')),
            A("toggle_combat_orbit", tl('combat_orbit'), "view", True, 'CombatOrbit'),
        ]),
        (tl('cat_teleports'), [
            A("quest_tp", tl('quest_tp'), "goal"),
            A("freecam_tp", tl('freecam_tp'), "view"),
            A("friend_tp", tl('friend_tp'), "contact"),
        ]),
        (tl('cat_multi_client'), [
            A("mass_tp", tl('mass_tp'), "users"),
            A("xyz_sync", tl('xyz_sync'), "locate"),
            A("x_press", tl('x_press'), "keyboard"),
        ]),
        (tl('cat_system'), [A("kill_tool", tl('kill_tool'), "exit")]),
    ]


class Controller(QObject):
    clients_changed = pyqtSignal(list)      # list[ClientInfo]
    settings_changed = pyqtSignal(dict)
    scripts_changed = pyqtSignal(list)      # list[dict] (script_scanner entries)
    bot_event = pyqtSignal(dict)            # {"type": "log"|"state", ...}
    selftest_done = pyqtSignal(list)        # [(name, ok, detail)]
    hotkeys_changed = pyqtSignal()          # bindings reset / rebound wholesale
    waypoints_changed = pyqtSignal(list)    # list[dict(name, zone, x, y, z)]
    update_checked = pyqtSignal(object, str, bool)   # (ReleaseInfo | None, error, manual)
    update_progress = pyqtSignal(int, int)           # bytes done, total
    update_staged = pyqtSignal(str, str)             # (payload dir, error)
    update_status = pyqtSignal(str)                  # human readable progress / result line
    close_requested = pyqtSignal()                   # ask the shell to close through the normal 2-phase unhook
    re_result = pyqtSignal(dict)                     # RE Studio reply: {id, op, pid, ok, data | error}
    accent_changed = pyqtSignal(str)                 # accent preset applied live (Settings -> Appearance)
    navigate = pyqtSignal(str)                       # ask the shell to show a page key (e.g. "restudio")
    freecam_speed_changed = pyqtSignal(float)        # freecam speed changed with the mouse wheel
    teleports_changed = pyqtSignal()                 # waypoint book (user points) changed
    teleport_result = pyqtSignal(dict)               # outcome of a TP / position read: {code, name, expected, current}
    quest_progress_changed = pyqtSignal(dict)         # raw tracked / active quests: {ok, code, zone, tracked, active}
    zone_pois_changed = pyqtSignal(dict)             # live POIs of the current zone: {ok, code, zone, pois, live}
    travel_status = pyqtSignal(dict)                 # cross-zone travel: {state, zone, current}
    client_status_changed = pyqtSignal()             # live per-client zone / Combat / Freecam / Speed (Controls strip)
    worlds_changed = pyqtSignal(list)                # live OrderedWorlds of the client (newest first)
    orbit_changed = pyqtSignal(bool)                 # Combat Orbit Cam running
    roster_changed = pyqtSignal(dict)                # duel roster: {allies: [member], enemies: [member]}
    radar_changed = pyqtSignal(dict)                 # radar snapshot: {ok, code, zone, player, allies, quest, entities}
    radar_action = pyqtSignal(dict)                  # radar teleport / freecam outcome: {action, code, name}
    sync_status = pyqtSignal(dict)                   # multi-client sync bar: {action, state, ...}
    engine_health_changed = pyqtSignal(dict)         # engine health dashboard: {tiles, overall, report}
    deck_changed = pyqtSignal(dict)                  # Deck Viewer snapshot: {ok, code, client, deck_name, main, tc, sections}
    theme_changed = pyqtSignal(str)                  # UI theme applied live (Settings -> Appearance): classic | liquid_glass
    combat_cam_changed = pyqtSignal(dict)            # v1.1.3 in-combat freecam mode: {in_battle, client, mode, orbit, can_select}
    duel_live = pyqtSignal(dict)                     # v1.2.0 tracked client: {client, zone, in_battle, hp, max_hp}
    duel_report = pyqtSignal(dict)                   # v1.2.0 Post-Duel Report (src.duel_report)
    orbit_cam_changed = pyqtSignal(dict)             # v1.2.5 Combat Cam circle + camera (<= 20 Hz push; {} = released)
    wad_result = pyqtSignal(dict)                    # v1.3.0 translation .wad: {action, ok, code, message, status}

    def __init__(self):
        super().__init__()
        self._scripts: list = []            # live list (palette holds a reference)
        self._waypoints: list = []          # live list (command palette holds a reference)
        self._show_bad = False
        self.bot_state = "idle"
        self._update = None                 # ReleaseInfo of a pending update
        self._staged = None                 # (payload dir) once downloaded + verified

    # ---- live client status (Controls strip) ----
    def push_client_status(self, rows: list):
        from src.client_status import ClientStatus
        self._status = {s.hwnd: s for s in (ClientStatus.from_json(r) for r in rows) if s is not None}
        self.client_status_changed.emit()

    def client_status(self, hwnd: int):
        return getattr(self, "_status", {}).get(hwnd)

    def focus_client(self, hwnd: int) -> bool:
        """Bring that game window to the foreground (restores it if minimised)."""
        from loguru import logger
        from src.win_focus import focus_window
        ok = focus_window(hwnd)
        logger.info(f"[focus] client {hwnd:#x} {'focused' if ok else 'could not be focused'}")
        return ok

    def save_local_setting(self, key: str, value):
        """Persist a GUI-only setting without telling the backend (UpdateSettings would restart the running toggles)."""
        if getattr(self, "_settings", None):
            self._settings.set_settings({key: value})
        self.settings_changed.emit({key: value})

    # ---- scripts ----
    def scripts(self) -> list: return self._scripts

    def set_scripts(self, items: list):
        self._scripts[:] = items
        self.scripts_changed.emit(self._scripts)

    def push_bot_event(self, ev: dict):
        if ev.get("type") == "state":
            self.bot_state = ev.get("state", "idle")
        self.bot_event.emit(ev)

    def push_selftest(self, results: list): self.selftest_done.emit(list(results))
    def show_invalid(self) -> bool: return self._show_bad
    def rescan(self, show_bad=None): ...
    def run_script(self, path: str): ...
    def toggle_pause(self): ...
    def stop_bot(self): ...
    def import_script(self, path: str): ...
    def hook_test(self): ...

    # ---- v1.3.0: Documents\Script ----
    def scripts_folder(self):
        from src import app_dirs
        return app_dirs.scripts_dir()

    def open_scripts_folder(self) -> tuple[bool, str]:
        from src import script_dirs
        return script_dirs.open_in_explorer(self.scripts_folder())

    # ---- v1.3.0: Fast Launcher (runs here, on the GUI side: no game hook needed) ----
    def game_root(self):
        """The detected Wizard101 folder (running client > saved > registry > standard > shortcuts) or None."""
        from src.paths import ensure_game_path
        st = ensure_game_path(self.setting("game_path") or None)
        return st.path if st.valid else None

    def launch_game(self, fast: bool = True):
        """-> fast_launch.LaunchResult (never raises)."""
        from loguru import logger
        from src import fast_launch as FL
        try:
            manual = str(self.setting("fast_launch_exe", "") or "").strip() or None
            root = self.game_root()
            if fast:
                res = FL.fast_launch(manual_exe=manual, game_root=root, args=self.setting("fast_launch_args", None))
            else:
                res = FL.normal_launch(manual_exe=manual, game_root=root)
        except Exception as e:                                 # a launch button never crashes the UI
            res = FL.LaunchResult(False, FL.ERROR, f"{type(e).__name__}: {e}")
        logger.info(f"[launcher] {'fast' if fast else 'normal'} launch: {res.code} - {res.message}"
                    + (f" ({' '.join(res.command)})" if res.ok and res.command else ""))
        return res

    # ---- v1.3.0: Italian translation (.wad) ----
    def wad_manager(self):
        from src import app_dirs
        from src.wad_manager import WadManager
        return WadManager(self.game_root(), app_dirs.app_data_dir() / "translations")

    def wad_action(self, action: str, path: str | None = None):
        """status | import | apply | restore, in a worker thread (big archives); the outcome arrives on wad_result as
        {action, ok, code, message, status}."""
        def work():
            from src.wad_manager import WadError
            out = {"action": action, "ok": True, "code": "ok", "message": "", "status": None}
            try:
                m = self.wad_manager()
                if action == "import":
                    st = m.import_wad(path)
                elif action == "apply":
                    st = m.apply()
                elif action == "restore":
                    st = m.restore()
                else:
                    st = m.status()
                out["status"] = st.as_dict()
            except WadError as e:
                out.update(ok=False, code=e.code, message=str(e))
            except Exception as e:
                out.update(ok=False, code="error", message=f"{type(e).__name__}: {e}")
            if out["status"] is None:
                try:
                    out["status"] = self.wad_manager().status().as_dict()
                except Exception:
                    pass
            self.wad_result.emit(out)
        threading.Thread(target=work, name=f"wad-{action}", daemon=True).start()

    def local_wads(self) -> list:
        """.wad files in `patches\\` / `translations\\` next to Erebus (offered before the file dialog)."""
        from src.wad_manager import find_local_wads, local_wad_dirs
        return find_local_wads(local_wad_dirs())

    # ---- hotkeys ----
    def hotkey_catalog(self) -> list: return []
    def hotkey_bindings(self) -> dict: return {}
    def binding_text(self, action_id: str) -> str: return ""
    def rebind(self, action_id: str, key, mods): ...
    def reset_hotkeys(self): ...

    # ---- show / hide window key (Settings -> Keybinds); persisted as `overlay_hotkey`, default Insert ----
    def overlay_hotkey(self) -> str:
        from src import overlay_hotkey as ov
        try:
            return ov.normalize(self.setting("overlay_hotkey", ov.DEFAULT) or ov.DEFAULT)
        except ValueError:
            return ov.DEFAULT

    def set_overlay_hotkey(self, spec: str) -> tuple[bool, str, str]:
        """Validate + persist; the window listener re-registers live on `settings_changed`.
        Returns (ok, error_code, detail); error_code in empty / invalid / needs_modifier / conflict."""
        from src import overlay_hotkey as ov
        try:
            canon = ov.validate(spec, self.hotkey_bindings(), {self.minimap_hotkey(): "minimap"})
        except ov.HotkeyError as e:
            return False, e.code, e.detail
        if canon != self.overlay_hotkey():
            self.set_setting("overlay_hotkey", canon)
        return True, "", canon

    def reset_overlay_hotkey(self) -> str:
        from src import overlay_hotkey as ov
        if self.overlay_hotkey() != ov.DEFAULT or self.setting("overlay_hotkey") != ov.DEFAULT:
            self.set_setting("overlay_hotkey", ov.DEFAULT)
        return ov.DEFAULT

    def overlay_conflict(self, key, mods) -> bool:
        """True if binding an action to (key, mods) would collide with the window key or the Mini-Map key."""
        from src import overlay_hotkey as ov
        return (ov.conflicts_with_action_binding(self.overlay_hotkey(), key, mods)
                or ov.conflicts_with_action_binding(self.minimap_hotkey(), key, mods))

    # ---- Mini-Map overlay key (v1.1.1): GUI-only setting `minimap_hotkey`, default Alt+M ----
    def minimap_hotkey(self) -> str:
        from src import overlay_hotkey as ov
        try:
            return ov.normalize(self.setting("minimap_hotkey", ov.MINIMAP_DEFAULT) or ov.MINIMAP_DEFAULT)
        except ValueError:
            return ov.MINIMAP_DEFAULT

    def set_minimap_hotkey(self, spec: str) -> tuple[bool, str, str]:
        from src import overlay_hotkey as ov
        try:
            canon = ov.validate(spec, self.hotkey_bindings(), {self.overlay_hotkey(): "overlay"})
        except ov.HotkeyError as e:
            return False, e.code, e.detail
        if canon != self.minimap_hotkey() or self.setting("minimap_hotkey") != canon:
            self.save_local_setting("minimap_hotkey", canon)
        return True, "", canon

    def reset_minimap_hotkey(self) -> str:
        from src import overlay_hotkey as ov
        return self.set_minimap_hotkey(ov.MINIMAP_DEFAULT)[2] or ov.MINIMAP_DEFAULT

    def trigger(self, action_id: str): ...
    def action_name(self, action_id: str) -> str: return action_id
    def translate(self, key: str) -> str: return key

    def clients(self) -> list[ClientInfo]: return []
    def setting(self, key, default=None): return default
    def hook(self, hwnd: int): ...
    def retry(self, hwnd: int): ...
    def set_setting(self, key: str, value): ...
    def set_speed_live(self, value: float): self.set_setting('speed_multiplier', value)

    # ---- per-function client target ("all" or a character / slot label) ----
    def target_for(self, feature: str) -> str:
        m = self.setting("automation_targets", {}) or {}
        return str(m.get(feature, "all") or "all")

    def set_target(self, feature: str, key: str):
        m = dict(self.setting("automation_targets", {}) or {}); m[feature] = key
        self.set_setting("automation_targets", m)
    def kill(self, hwnd: int): ...
    def relaunch(self, hwnd: int, nick: str): ...
    def unhook(self, hwnd: int): ...
    def diagnose_name(self): ...

    # ---- RE Studio (read-only) ----
    def re_request(self, op: str, pid: int = 0, **args) -> int: return 0      # -> request id; reply on re_result
    def push_re_result(self, reply: dict): self.re_result.emit(reply)

    # ---- workspace ----
    def profile_names(self) -> tuple: return PROFILE_NAMES
    def profile(self, name: str) -> dict: return {}
    def active_profile(self) -> str: return PROFILE_NAMES[0]
    def save_profile(self, name: str, bot: str, combat: str, speed: float): ...
    def apply_profile(self, name: str): ...
    def waypoints(self) -> list: return self._waypoints

    def set_waypoints(self, items: list):
        self._waypoints[:] = items
        self.waypoints_changed.emit(self._waypoints)

    # ---- teleports (World -> Zone -> Waypoint) ----
    def teleport_book(self):
        if getattr(self, "_book", None) is None:
            from src.teleports import TeleportBook
            self._book = TeleportBook()
        return self._book

    def current_zone(self) -> str:
        """Zone of the first hooked client that reports one (Controls-strip feed); '' if none."""
        for s in getattr(self, "_status", {}).values():
            if s.zone:
                return s.zone
        return ""

    def has_clients(self) -> bool: return bool(getattr(self, "_status", {}))
    def teleport_to(self, point: dict): ...                           # point: name, zone, x, y, z, yaw?
    def save_current_pos(self, world: str, zone: str, name: str): ...
    def request_quest_progress(self): ...                              # -> quest_progress_changed
    def request_zone_pois(self): ...                                   # -> zone_pois_changed
    def request_radar(self, full: bool = True): ...                    # -> radar_changed

    def radar_feed(self):
        """The shared radar poller (Radar page + Mini-Map overlay): created on first use, one per controller."""
        if getattr(self, "_radar_feed", None) is None:
            from src.ui.radar_feed import RadarFeed
            self._radar_feed = RadarFeed(self)
        return self._radar_feed

    def quest_book(self):
        """v1.2.1 shared quest book (header badge, HUD, Quests page): polls the quest log and keeps the local
        completed-quest tracker up to date. Created on first use, one per controller."""
        if getattr(self, "_quest_book", None) is None:
            from src.ui.quest_book import QuestBook
            self._quest_book = QuestBook(self)
        return self._quest_book

    def radar_teleport(self, entity: dict): ...                        # -> radar_action
    def radar_freecam(self, entity: dict): ...                         # -> radar_action
    def sync_action(self, action: str, **opts): ...                    # -> sync_status
    def request_engine_health(self): ...                               # -> engine_health_changed
    def request_deck(self): ...                                        # -> deck_changed
    def set_orbit_preset(self, name: str): ...                         # arena | topdown | lowhero | free
    def set_auto_orbit(self, on: bool): ...                            # off restores the elastic camera
    def request_worlds(self): ...                                      # -> worlds_changed
    def toggle_orbit(self): ...                                        # Combat Orbit Cam on / off
    def set_orbit_config(self, cfg: dict): ...                         # radius / height / angle / speed / auto_rotate / auto_off
    #                                                                    v1.2.5: + preset / shake / hz (Combat Cam)
    def travel_to_zone(self, zone: str, mass: bool = False): ...       # -> travel_status
    def cancel_travel(self): ...
    def set_combat_cam_mode(self, mode: str): ...                      # free | spectator -> combat_cam_changed

    # ---- v1.1.3: Sync sigil exit (Sync Bar + Settings mirror) and orbit preferences (GUI-only settings) ----
    def sigil_exit_sync(self) -> bool:
        return self.setting("sync_sigil_exit", False) is True

    def set_sigil_exit_sync(self, on: bool):
        """Persist locally (both checkboxes follow `settings_changed`) and switch the backend runner live."""
        on = bool(on)
        if self.setting("sync_sigil_exit", False) is not on:
            self.save_local_setting("sync_sigil_exit", on)
        self.sync_action("sigil_exit", on=on)

    # ---- v1.2.0: tracked client live state + Post-Duel Report ----
    def push_duel_live(self, d: dict):
        self._duel_live = dict(d or {})
        self.duel_live.emit(dict(self._duel_live))

    def last_duel_live(self) -> dict:
        return dict(getattr(self, "_duel_live", {}) or {})

    def push_duel_report(self, rep: dict):
        if rep and rep.get("fighters"):
            self._duel_report = dict(rep)
            self.duel_report.emit(dict(rep))

    def last_duel_report(self) -> dict | None:
        r = getattr(self, "_duel_report", None)
        return dict(r) if r else None

    def set_formation(self, kind: str | None = None, spacing: float | None = None):
        """Sync Bar formation / distance: saved locally and sent live to the backend runner."""
        from src import formations as F
        if kind is not None:
            kind = F.resolve(kind)
            if self.setting("sync_formation", "stack") != kind:
                self.save_local_setting("sync_formation", kind)
        if spacing is not None:
            spacing = int(F.clamp_spacing(spacing))
            if self.setting("sync_formation_spacing", 90) != spacing:
                self.save_local_setting("sync_formation_spacing", spacing)
        self.sync_action("formation", formation=F.resolve(self.setting("sync_formation", "stack")),
                         spacing=F.clamp_spacing(self.setting("sync_formation_spacing", 90)))

    def orbit_prefs(self) -> dict:
        from src.combat_orbit import sanitize_prefs
        return sanitize_prefs(self.setting("orbit_prefs", {}) or {})

    def save_orbit_prefs(self, prefs: dict):
        from src.combat_orbit import sanitize_prefs
        merged = {**self.orbit_prefs(), **sanitize_prefs(prefs)}
        if merged != self.orbit_prefs():
            self.save_local_setting("orbit_prefs", merged)

    # ---- v1.2.5: Combat Cam style / shake / motion rate (GUI-only settings, sent live as OrbitConfig) ----
    def combat_cam_config(self) -> dict:
        from src import combat_cam as CC
        return CC.config_from_settings(lambda k: self.setting(k, None))

    def set_combat_cam(self, **cfg):
        """`preset` (orbit | cinematic | extreme), `shake` (0..1), `hz` (60 | 90 | 120), `follow_casts` (bool, v1.3.0):
        saved, then sent live."""
        from src import combat_cam as CC
        clean = CC.sanitize_cam_cfg(cfg)
        keys = {"preset": "combat_cam_preset", "shake": "combat_cam_shake", "hz": "combat_cam_hz",
                "follow_casts": "combat_cam_follow_casts"}
        for k, v in clean.items():
            if self.setting(keys[k], None) != v:
                self.save_local_setting(keys[k], v)
        if clean:
            self.set_orbit_config(clean)
        return clean

    def book_add_from_reply(self, d: dict):
        """CurrentPosReply -> user waypoint; failures surface through `teleport_result`."""
        ctx = d.get("ctx") or {}
        if not d.get("ok"):
            self.teleport_result.emit({"code": d.get("code") or "error", "name": ctx.get("name", "")})
            return
        zone = (ctx.get("zone") or d.get("zone") or "").strip()
        world = (ctx.get("world") or "").strip()
        try:
            self.teleport_book().add(world, zone, ctx.get("name", ""), d["x"], d["y"], d["z"], d.get("yaw"))
        except ValueError:
            self.teleport_result.emit({"code": "error", "name": ctx.get("name", "")})
            return
        self.teleports_changed.emit()
        self.teleport_result.emit({"code": "saved", "name": ctx.get("name", "")})

    def save_waypoint(self, name: str): ...
    def teleport_waypoint(self, name: str): ...
    def delete_waypoint(self, name: str): ...
    def tile_clients(self, preset: str, monitor: int): ...

    # ---- camera ----
    def set_camera(self, v: dict): ...          # keys: x y z yaw pitch roll entity gid distance min max
    def populate_camera(self): ...
    def fetch_player_gid(self): ...
    def copy_camera_position(self): ...
    def toggle_camera_collision(self): ...

    # ---- stats ----
    def request_stats(self, ally_idx: int, enemy_idx: int, base_damage: str, school: str, crit: bool,
                      swapped: bool, view_side): ...

    # ---- flythrough ----
    def execute_flythrough(self, text: str): ...
    def kill_flythrough(self): ...
    def recent(self, category: str) -> list: return []
    def add_recent(self, category: str, path: str): ...

    # ---- bot / combat editors ----
    def execute_bot(self, text: str): ...
    def search_bots(self): ...
    def publish_bot(self, text: str): ...
    def set_playstyles(self, text: str): ...

    # ---- dev utils ----
    def custom_teleport(self, v: dict): ...          # keys: x y z yaw entity gid
    def go_to_zone(self, mass: bool, zone: str): ...
    def go_to_world(self, mass: bool, world: str): ...
    def go_to_bazaar(self, mass: bool): ...
    def refill_potions(self, mass: bool): ...
    def set_scale(self, text: str): ...
    def set_pet_world(self, world: str): ...

    # ---- settings ----
    def default_setting(self, key, default=None): return default
    def all_settings(self) -> dict: return {}
    def apply_settings(self, changed: dict) -> set: return set()     # returns keys needing a restart
    def locales(self) -> list: return ["en"]
    def import_locale(self, path: str) -> str: return ""

    # ---- clipboard ----
    def copy_text(self, text: str):
        import pyperclip
        pyperclip.copy(text)

    # ---- updates (GitHub Releases) ----
    def app_version(self) -> str: return APP_VERSION
    def update_repo(self) -> str: return (self.setting("update_repo", updater.DEFAULT_REPO) or updater.DEFAULT_REPO).strip()
    def update_token_present(self) -> bool: return bool(updater.load_token())
    def save_update_token(self, token: str): updater.save_token(token)
    def clear_update_token(self): updater.clear_token()
    def available_update(self): return self._update
    def auto_swap_supported(self) -> bool: return updater.is_frozen()

    def check_updates(self, manual: bool = False):
        """Non-blocking: result arrives on `update_checked`."""
        threading.Thread(target=self._do_check, args=(manual,), daemon=True, name="update-check").start()

    def _do_check(self, manual: bool = False):
        try:
            rel = updater.check_for_update(self.update_repo(), updater.load_token(), APP_VERSION)
            err = ""
        except updater.UpdateError as e:
            rel, err = None, str(e)
        except Exception as e:                       # never let the checker thread die noisily
            rel, err = None, f"update check failed: {e}"
        if rel is not None:
            self._update = rel
        self.update_checked.emit(rel, err, manual)

    def download_update(self):
        """Non-blocking: progress on `update_progress`, outcome on `update_staged`."""
        threading.Thread(target=self._do_download, daemon=True, name="update-download").start()

    def _do_download(self):
        rel = self._update
        if rel is None:
            self.update_staged.emit("", "no update available")
            return
        try:
            payload = updater.stage_update(rel, updater.load_token(),
                                           progress=lambda d, t: self.update_progress.emit(d, t))
            self._staged = payload
            self.update_staged.emit(str(payload), "")
        except updater.UpdateError as e:
            self.update_staged.emit("", str(e))
        except Exception as e:
            self.update_staged.emit("", f"update failed: {e}")

    def install_update(self) -> bool:
        """Start the swap script and ask the shell to close (clean 2-phase unhook). False if not possible."""
        if not self.auto_swap_supported():
            self.update_status.emit("Auto-swap is only active in the .exe build; download the release manually.")
            return False
        if self._staged is None:
            self.update_status.emit("Download the update first.")
            return False
        from pathlib import Path
        payload = Path(self._staged)
        updater.launch_apply(updater.app_root() / updater.STAGING_DIR, payload_dir=payload)
        self.update_status.emit("Closing to apply the update...")
        self.close_requested.emit()
        return True

    # ---- shared ----
    def bind(self, widget, label: str, callback, action_id: str | None = None): ...   # hotkey-bindable widget
    def wiki_url(self, page: str) -> str: return ""
    def open_url(self, url: str): ...


PROFILE_NAMES = ("Questing", "Farming", "Pet")


def compose_title(prefix: str, index: int, mode: str, character: str, show_prefix: bool, original: str) -> str:
    """Pure mirror of ClientRegistry._compose, for previews/mocks."""
    base = f"{prefix}-{index}"
    if mode == "original":
        return original
    if mode == "character" and character:
        return f"{base}{TITLE_SEP}{character}" if show_prefix else character
    return base


class MockController(Controller):
    def __init__(self):
        super().__init__()
        self.log: list = []
        self._binds: dict = {"toggle_speed": ("F5", [])}
        self._profiles: dict = {"Questing": {"bot": "q.txt", "combat": "", "speed": 5.0}}
        self._active, self._recent = "Questing", {}
        self._s = {"client_title_mode": "prefix", "client_title_prefix": "Erebus",
                   "show_character_name_in_title": True}
        self._raw = [
            dict(hwnd=0x1A2B, pid=11204, index=1, character="Wizard", hook_state="ok", hook_error=""),
            dict(hwnd=0x3C4D, pid=15872, index=2, character="", hook_state="failed",
                 hook_error="autobot pattern not found; restart the client"),
        ]

    def _build(self) -> list[ClientInfo]:
        m, p, sp = self._s["client_title_mode"], self._s["client_title_prefix"], self._s["show_character_name_in_title"]
        return [ClientInfo(r["hwnd"], r["pid"], compose_title(p, r["index"], m, r["character"], sp, "Wizard101(IT)"),
                           f"P{r['index']}", r["character"], r["hook_state"], r["hook_error"]) for r in self._raw]

    def clients(self): return self._build()
    def setting(self, key, default=None): return self._s.get(key, default)

    def save_local_setting(self, key, value):
        self._s[key] = value
        self.settings_changed.emit({key: value})

    def focus_client(self, hwnd):
        self.log.append(("focus", hwnd))
        return True

    def set_setting(self, key, value):
        self._s[key] = value
        self.settings_changed.emit({key: value})
        self.clients_changed.emit(self._build())

    def _set(self, hwnd, **kw):
        for r in self._raw:
            if r["hwnd"] == hwnd:
                r.update(kw)
        self.clients_changed.emit(self._build())

    def hook(self, hwnd): self.retry(hwnd)
    def kill(self, hwnd): self._raw[:] = [r for r in self._raw if r["hwnd"] != hwnd]; self.clients_changed.emit(self._build())
    def unhook(self, hwnd): self._set(hwnd, hook_state="unhooked", hook_error="")
    def diagnose_name(self): pass
    def relaunch(self, hwnd, nick): self.retry(hwnd)

    def re_request(self, op, pid=0, **args):
        from src.re_studio import mock
        self._re_id = getattr(self, "_re_id", 0) + 1
        self.log.append(("re", op, dict(args)))
        try:
            reply = {"id": self._re_id, "op": op, "pid": pid, "ok": True, "data": mock.reply(op, args)}
        except Exception as e:
            reply = {"id": self._re_id, "op": op, "pid": pid, "ok": False, "error": str(e)}
        self.push_re_result(reply)
        return self._re_id

    # scripts (mock)
    def rescan(self, show_bad=None):
        if show_bad is not None:
            self._show_bad = bool(show_bad)
        self.log.append(("rescan", self._show_bad))
        self.set_scripts([
            dict(name="farm_loop.txt", origin="DOWNLOADS", kind="Bot Script (ShadowLang)", status="valid", valid=True,
                 path="C:/dl/farm_loop.txt", mtime=1.7e9, preview=["loop", "  attack"], error="", error_line=0),
            dict(name="broken.txt", origin="LIBRARY", kind="Bot Script (legacy)", status="invalid", valid=False,
                 path="C:/lib/broken.txt", mtime=1.7e9, preview=[], error="unexpected token", error_line=3),
        ])

    def run_script(self, path): self.log.append(("run", path)); self.push_bot_event({"type": "state", "state": "running", "name": path})
    def toggle_pause(self):
        paused = self.bot_state == "paused"
        self.log.append(("resume" if paused else "pause",))
        self.push_bot_event({"type": "state", "state": "running" if paused else "paused"})
    def stop_bot(self): self.log.append(("stop",)); self.push_bot_event({"type": "state", "state": "stopped"})
    def import_script(self, path): self.log.append(("import", path))
    def hook_test(self): self.log.append(("hook_test",)); self.push_selftest([("player hook", True, "ok")])

    # v1.3.0 (mock: never starts the game, opens Explorer or writes a .wad)
    def open_scripts_folder(self): self.log.append(("open_scripts",)); return True, ""
    def game_root(self): return None

    def launch_game(self, fast=True):
        from src import fast_launch as FL
        self.log.append(("launch", "fast" if fast else "normal"))
        return FL.LaunchResult(True, FL.OK, "mock", ["WizardGraphicalClient.exe", *FL.split_args(
            self.setting("fast_launch_args", None))] if fast else ["Wizard101.exe"])

    def wad_action(self, action, path=None):
        self.log.append(("wad", action, path))
        self.wad_result.emit({"action": action, "ok": True, "code": "ok", "message": "",
                              "status": {"state": "original", "target": "Locale_it-Root.wad", "target_path": "",
                                         "translation": False, "translation_name": "", "backup": False}})

    def local_wads(self): return []

    # hotkeys (mock)
    real_i18n = False          # tests opt in to the real JSON tables; default keeps the readable `key -> text` stub

    def translate(self, key):
        from src import i18n
        if self.real_i18n and i18n.has_key("lang." + key):
            return i18n.tl(key)
        return key.replace("_", " ")
    def hotkey_catalog(self): return hotkey_catalog(self.translate)
    def hotkey_bindings(self): return {a: {"key": k, "modifiers": m} for a, (k, m) in self._binds.items()}
    def binding_text(self, aid):
        b = self._binds.get(aid)
        return "+".join([*b[1], b[0]]) if b else "unbound"
    def rebind(self, aid, key, mods):
        if self.overlay_conflict(key, mods): self.log.append(("rebind_refused", aid, key)); self.hotkeys_changed.emit(); return
        if key: self._binds[aid] = (key, list(mods or []))
        else: self._binds.pop(aid, None)
        self.log.append(("rebind", aid, key)); self.hotkeys_changed.emit()
    def reset_hotkeys(self): self._binds = {"toggle_speed": ("F5", [])}; self.log.append(("reset",)); self.hotkeys_changed.emit()
    def trigger(self, aid): self.log.append(("trigger", aid))

    # workspace / camera / stats / flythrough (mock)
    def profile(self, name): return dict(self._profiles.get(name, {}))
    def active_profile(self): return self._active
    def save_profile(self, name, bot, combat, speed):
        self._profiles[name] = {"bot": bot, "combat": combat, "speed": speed}; self.log.append(("save_profile", name))
    def apply_profile(self, name): self._active = name; self.log.append(("apply_profile", name))
    def save_waypoint(self, name):
        self.set_waypoints([*self._waypoints, dict(name=name, zone="Ravenwood", x=1.0, y=2.0, z=3.0)])
        self.log.append(("save_waypoint", name))
    def teleport_waypoint(self, name): self.log.append(("tp_waypoint", name))
    def teleport_to(self, point): self.log.append(("teleport_to", point["name"]))
    def save_current_pos(self, world, zone, name):
        self.log.append(("save_current_pos", world, zone, name))
        self.book_add_from_reply({"ok": True, "ctx": {"world": world, "zone": zone, "name": name},
                                  "zone": zone, "x": 1.0, "y": 2.0, "z": 3.0, "yaw": 0.0})
    def request_quest_progress(self):
        self.log.append(("quest_progress",))
        self.quest_progress_changed.emit(dict(getattr(self, "mock_quests", {"ok": False, "code": "no_client"})))

    def request_worlds(self): self.log.append(("worlds",))
    def toggle_orbit(self): self.log.append(("orbit",))
    def set_orbit_config(self, cfg): self.log.append(("orbit_cfg", dict(cfg)))
    def request_zone_pois(self):
        self.log.append(("zone_pois",))
        z = self.current_zone()
        self.zone_pois_changed.emit({"ok": bool(z), "code": "" if z else "no_client", "zone": z, "live": True,
                                     "pois": list(getattr(self, "mock_pois", [])) if z else []})
    def request_radar(self, full=True):
        self.log.append(("radar", bool(full)))
        snap = getattr(self, "mock_radar", None)
        self.radar_changed.emit(dict(snap) if snap else {"ok": False, "code": "no_client"})
    def radar_teleport(self, entity):
        self.log.append(("radar_tp", entity.get("name")))
        self.radar_action.emit({"action": "teleport", "code": "ok", "name": entity.get("name", "")})
    def radar_freecam(self, entity):
        self.log.append(("radar_cam", entity.get("name")))
        self.radar_action.emit({"action": "freecam", "code": "ok", "name": entity.get("name", "")})
    def sync_action(self, action, **opts):
        self.log.append(("sync", action, dict(opts)))
        state = {"follow": "off" if getattr(self, "_following", False) else "on",
                 "sigil_exit": "on" if opts.get("on") else "off"}.get(action, "done")
        self._following = state == "on" if action == "follow" else getattr(self, "_following", False)
        self.sync_status.emit({"action": action, "state": state, **dict(getattr(self, "mock_sync", {}).get(action, {}))})
    def request_engine_health(self):
        self.log.append(("engine_health",))
        from src import engine_health as EH
        d = getattr(self, "mock_health", None)
        if d is None:
            tiles = EH.aggregate(profile=None, hooks=None, hook_errors=None, rows=None, worlds=None)
            d = {"ok": False, "code": "no_client", "tiles": tiles, "overall": EH.overall(tiles),
                 "report": EH.report_text(tiles, None)}
        self.engine_health_changed.emit(dict(d))
    def request_deck(self):
        self.log.append(("deck",))
        self.deck_changed.emit(dict(getattr(self, "mock_deck", None) or {"ok": False, "code": "no_client"}))
    def set_orbit_preset(self, name): self.log.append(("orbit_preset", name))
    def set_auto_orbit(self, on): self.log.append(("auto_orbit", bool(on)))

    def set_combat_cam_mode(self, mode):
        self.log.append(("combat_cam", mode))
        st = dict(getattr(self, "mock_combat", {"in_battle": False, "client": "", "orbit": False}))
        fight = bool(st.get("in_battle"))
        st.update({"mode": mode if fight and mode in ("free", "spectator") else "free", "can_select": fight})
        st["orbit"] = st["mode"] == "spectator"
        self.combat_cam_changed.emit(st)
    def travel_to_zone(self, zone, mass=False): self.log.append(("travel", zone, mass))
    def cancel_travel(self): self.log.append(("cancel_travel",))
    def delete_waypoint(self, name):
        self.set_waypoints([w for w in self._waypoints if w["name"] != name]); self.log.append(("del_waypoint", name))
    def tile_clients(self, preset, monitor): self.log.append(("tile", preset, monitor))
    def set_camera(self, v): self.log.append(("set_camera", dict(v)))
    def populate_camera(self): self.log.append(("populate_camera",))
    def fetch_player_gid(self): self.log.append(("fetch_gid",))
    def copy_camera_position(self): self.log.append(("copy_camera",))
    def toggle_camera_collision(self): self.log.append(("camera_collision",))
    def request_stats(self, ally_idx, enemy_idx, base_damage, school, crit, swapped, view_side):
        self.log.append(("stats", ally_idx, enemy_idx, base_damage, school, crit, swapped, view_side))
    def execute_flythrough(self, text): self.log.append(("fly_run", text))
    def kill_flythrough(self): self.log.append(("fly_kill",))
    def recent(self, category): return list(self._recent.get(category, []))
    def add_recent(self, category, path): self._recent.setdefault(category, []).insert(0, path)
    def bind(self, widget, label, callback, action_id=None): self.log.append(("bind", action_id or label))
    def execute_bot(self, text): self.log.append(("execute_bot", text))
    def search_bots(self): self.log.append(("search_bots",))
    def publish_bot(self, text): self.log.append(("publish_bot", text))
    def set_playstyles(self, text): self.log.append(("set_playstyles", text))
    def custom_teleport(self, v): self.log.append(("custom_tp", dict(v)))
    def go_to_zone(self, mass, zone): self.log.append(("zone", mass, zone))
    def go_to_world(self, mass, world): self.log.append(("world", mass, world))
    def go_to_bazaar(self, mass): self.log.append(("bazaar", mass))
    def refill_potions(self, mass): self.log.append(("potions", mass))
    def set_scale(self, text): self.log.append(("scale", text))
    def set_pet_world(self, world): self.log.append(("pet_world", world))
    def default_setting(self, key, default=None):
        from src.settings_manager import DEFAULT_SETTINGS
        return DEFAULT_SETTINGS.get(key, default)
    def all_settings(self): return dict(self._s)
    def apply_settings(self, changed):
        self._s.update(changed); self.log.append(("apply_settings", dict(changed)))
        self.settings_changed.emit(dict(changed)); self.clients_changed.emit(self._build())
        return set(changed) & {"overlay_mode"}
    def copy_text(self, text): self.log.append(("copy_text", text))
    def check_updates(self, manual=False): self.log.append(("check_updates", manual))
    def save_update_token(self, token): self.log.append(("save_token", bool(token))); self._tok = bool(token)
    def clear_update_token(self): self.log.append(("clear_token",)); self._tok = False
    def update_token_present(self): return getattr(self, "_tok", False)
    def wiki_url(self, page): return f"https://wiki.invalid/{page}"
    def open_url(self, url): self.log.append(("open_url", url))

    def retry(self, hwnd):
        self._set(hwnd, hook_state="pending", hook_error="")
        QTimer.singleShot(1200, lambda: self._set(hwnd, hook_state="ok", character="Merlin"))


UI_EVENTS = ("UpdateHookedClients", "REResult", "ClientStatus", "CurrentPosReply", "TeleportResult", "QuestProgress",
             "RadarSnapshot", "RadarAction", "EngineHealth", "SyncStatus", "ZonePOIs", "TravelStatus", "Worlds",
             "OrbitStatus", "DuelRoster", "FreecamSpeed", "DeckSnapshot", "CombatCamStatus", "DuelLive", "DuelReport",
             "OrbitCam")
"""Backend -> UI command types `QueueController.on_backend` turns into signals. The GUI queue pump (src.gui.main)
forwards exactly this list: a type handled here but missing from the pump is silently dropped (v1.1.0: Radar stuck on
"Waiting for a hooked client...", Engine Health stuck on "Checking...", Sync Bar status never updated)."""


class QueueController(Controller):
    """Adapter over the existing queues. Backend -> UI: feed `on_backend(command)`."""

    def __init__(self, send_queue, settings, registry=None, tl=None, wiki_base: str = ""):
        super().__init__()
        self._q, self._settings, self._clients = send_queue, settings, []
        self._registry, self._tl, self._wiki = registry, tl or (lambda k: k), wiki_base

    def re_request(self, op, pid=0, **args):
        from src.gui.commands import GUICommandType
        self._re_id = getattr(self, "_re_id", 0) + 1
        self._send(GUICommandType.REQuery, {"id": self._re_id, "op": op, "pid": pid, **args})
        return self._re_id

    def on_backend(self, com):
        from src.gui.commands import GUICommandType
        if com.com_type is GUICommandType.REResult:
            self.push_re_result(com.data or {})
            return
        if com.com_type is GUICommandType.ClientStatus:
            self.push_client_status(com.data or [])
            return
        if com.com_type is GUICommandType.CurrentPosReply:
            self.book_add_from_reply(com.data or {})
            return
        if com.com_type is GUICommandType.TeleportResult:
            self.teleport_result.emit(dict(com.data or {}))
            return
        if com.com_type is GUICommandType.QuestProgress:
            self.quest_progress_changed.emit(dict(com.data or {}))
            return
        if com.com_type is GUICommandType.RadarSnapshot:
            self.radar_changed.emit(dict(com.data or {}))
            return
        if com.com_type is GUICommandType.EngineHealth:
            self.engine_health_changed.emit(dict(com.data or {}))
            return
        if com.com_type is GUICommandType.SyncStatus:
            self.sync_status.emit(dict(com.data or {}))
            return
        if com.com_type is GUICommandType.RadarAction:
            self.radar_action.emit(dict(com.data or {}))
            return
        if com.com_type is GUICommandType.ZonePOIs:
            self.zone_pois_changed.emit(dict(com.data or {}))
            return
        if com.com_type is GUICommandType.TravelStatus:
            self.travel_status.emit(dict(com.data or {}))
            return
        if com.com_type is GUICommandType.Worlds:
            from src import worlds as _w
            _w.set_live(com.data or [])
            self.worlds_changed.emit(list(com.data or []))
            return
        if com.com_type is GUICommandType.OrbitStatus:
            self.orbit_changed.emit(bool(com.data))
            return
        if com.com_type is GUICommandType.DuelRoster:
            self.roster_changed.emit(dict(com.data or {}))
            return
        if com.com_type is GUICommandType.FreecamSpeed:
            self.freecam_speed_changed.emit(float(com.data or 0.0))
            return
        if com.com_type is GUICommandType.DeckSnapshot:
            self.deck_changed.emit(dict(com.data or {}))
            return
        if com.com_type is GUICommandType.CombatCamStatus:
            self.combat_cam_changed.emit(dict(com.data or {}))
            return
        if com.com_type is GUICommandType.DuelLive:
            self.push_duel_live(dict(com.data or {}))
            return
        if com.com_type is GUICommandType.DuelReport:
            self.push_duel_report(dict(com.data or {}))
            return
        if com.com_type is GUICommandType.OrbitCam:
            self.orbit_cam_changed.emit(dict(com.data or {}))
            return
        if com.com_type is not GUICommandType.UpdateHookedClients:
            return
        d = com.data or {}
        hooking = set(d.get("hooking", []))
        out = []
        for h in d.get("hooked", []):
            state = "pending" if h["handle"] in hooking else h.get("hook_state", "ok")
            out.append(ClientInfo(h["handle"], h.get("pid", 0), h["title"], h.get("label", ""),
                                  h.get("character", ""), state, h.get("hook_error", ""),
                                  h.get("account_nick") or ""))
        seen = {c.hwnd for c in out}
        failed = d.get("hook_failed", {})
        for h in d.get("unmanaged", []):
            if h in seen:
                continue
            f = failed.get(h)
            out.append(ClientInfo(h, f["pid"] if f else 0, f["title"] if f else "Wizard101", "", "",
                                  "failed" if f else ("pending" if h in hooking else "unhooked"),
                                  f["error"] if f else ""))
        for e in d.get("launching", []):
            out.append(ClientInfo(0, 0, e.get("nick") or "Launching", "", "", "launching", "", e.get("nick") or ""))
        self._clients = out
        self.clients_changed.emit(out)
        ok = frozenset(c.hwnd for c in out if c.hook_state == "ok")
        if ok and ok != getattr(self, "_worlds_for", frozenset()):
            self._worlds_for = ok
            self.request_worlds()                       # a newly hooked client: read its live OrderedWorlds once

    def clients(self): return list(self._clients)
    def setting(self, key, default=None):
        v = self._settings.get_setting(key)
        return default if v is None else v

    def _send(self, type_, data):
        from src.gui.commands import GUICommand
        self._q.put(GUICommand(type_, data))

    def hook(self, hwnd):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.HookClient, hwnd)

    retry = hook

    def kill(self, hwnd):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.KillClient, hwnd)

    def relaunch(self, hwnd, nick):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.RelaunchClient, (hwnd, nick))

    def unhook(self, hwnd):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.UnhookClient, hwnd)

    def diagnose_name(self):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.DumpNameCandidates, None)

    def set_setting(self, key, value):
        from src.gui.commands import GUICommandType
        self._settings.set_settings({key: value})
        self._send(GUICommandType.UpdateSettings, {key: value})
        self.settings_changed.emit({key: value})

    def set_target(self, feature, key):
        """Persist and tell the backend; the loops read the setting live, so no task restart is needed."""
        from src.gui.commands import GUICommandType
        m = dict(self.setting("automation_targets", {}) or {}); m[feature] = key
        if self._settings is not None:
            self._settings.set_settings({"automation_targets": m})
        self._send(GUICommandType.SetTarget, (feature, key))
        self.settings_changed.emit({"automation_targets": m})

    def set_speed_live(self, value):
        """Slider/preset: persist, then SetSpeed (applied at once if the speedhack is on; otherwise stored for F5).
        Deliberately not UpdateSettings: that path restarts every active toggle task."""
        from src.gui.commands import GUICommandType
        from src.speed import clamp_speed
        v = clamp_speed(value)
        self._settings.set_settings({"speed_multiplier": v})
        self._send(GUICommandType.SetSpeed, v)
        self.settings_changed.emit({"speed_multiplier": v})

    # ---- scripts ----
    def rescan(self, show_bad=None):
        from src.gui.commands import GUICommandType
        if show_bad is not None:
            self._show_bad = bool(show_bad)
        self._send(GUICommandType.ScanScripts, self._show_bad)

    def run_script(self, path):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.RunScript, path)

    def toggle_pause(self):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.ResumeBot if self.bot_state == "paused" else GUICommandType.PauseBot, None)

    def stop_bot(self):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.KillBot, None)

    def import_script(self, path):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.ImportScript, path)

    def hook_test(self):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.HookSelfTest, None)

    # ---- hotkeys ----
    def translate(self, key):
        from src import i18n
        return i18n.tl(key) if i18n.has_key("lang." + key) else self._tl(key)

    def _callback(self, aid):
        from src.gui.commands import GUICommand, GUICommandType, GUIKeys
        q = self._q
        toggles = {"toggle_speed": GUIKeys.toggle_speedhack, "toggle_combat": GUIKeys.toggle_combat,
                   "toggle_dialogue": GUIKeys.toggle_dialogue, "toggle_sigil": GUIKeys.toggle_sigil,
                   "toggle_questing": GUIKeys.toggle_questing, "toggle_auto_pet": GUIKeys.toggle_auto_pet,
                   "toggle_auto_potion": GUIKeys.toggle_auto_potion, "toggle_drops": GUIKeys.toggle_drops,
                   "toggle_freecam": GUIKeys.toggle_freecam}
        tps = {"quest_tp": GUIKeys.hotkey_quest_tp, "freecam_tp": GUIKeys.hotkey_freecam_tp,
               "mass_tp": GUIKeys.mass_hotkey_mass_tp}
        plain = {"xyz_sync": GUICommandType.XYZSync, "x_press": GUICommandType.XPress,
                 "friend_tp": GUICommandType.FriendTeleport,
                 "toggle_dialogue_side_quests": GUICommandType.ToggleDialogueSideQuests,
                 "toggle_combat_orbit": GUICommandType.OrbitToggle}
        if aid in toggles:
            return lambda: q.put(GUICommand(GUICommandType.ToggleOption, toggles[aid]))
        if aid in tps:
            return lambda: q.put(GUICommand(GUICommandType.Teleport, tps[aid]))
        if aid in plain:
            return lambda: q.put(GUICommand(plain[aid]))
        return None

    def hotkey_catalog(self):
        cat = hotkey_catalog(self._tl)
        if self._registry is not None:
            for cname, acts in cat:
                for a in acts:
                    self._registry.register(a.id, a.name, cname, self._callback(a.id))
        return cat

    def hotkey_bindings(self): return self._settings.get_hotkeys() if self._settings else {}
    def binding_text(self, aid): return self._registry.get_binding_display(aid) if self._registry else ""
    def action_name(self, aid): return (self._registry.meta.get(aid, {}).get("name", aid)) if self._registry else aid

    def trigger(self, aid):
        cb = self._registry.callbacks.get(aid) if self._registry else None
        if cb:
            cb()

    def rebind(self, aid, key, mods):
        if self.overlay_conflict(key, mods):             # never silently steal the show/hide key
            self.hotkeys_changed.emit()
            return
        if self._registry:
            self._registry.do_rebind(aid, key or None, mods)
        self.hotkeys_changed.emit()

    def reset_hotkeys(self):
        from src.gui.commands import GUICommandType
        if not self._settings:
            return
        self._settings.reset_hotkeys()
        hotkeys = self._settings.get_hotkeys()
        if self._registry:
            for aid in list(self._registry.meta):
                if aid not in hotkeys:
                    self._send(GUICommandType.RebindHotkey, (aid, None, None))
        for aid, b in hotkeys.items():
            if b:
                self._send(GUICommandType.RebindHotkey, (aid, b["key"], b.get("modifiers", [])))
            else:
                self._send(GUICommandType.RebindHotkey, (aid, None, None))
        self.hotkeys_changed.emit()

    # ---- workspace ----
    def _profiles(self) -> dict:
        return dict(self._settings.get_setting("profiles") or {}) if self._settings else {}

    def profile(self, name): return dict(self._profiles().get(name, {}))

    def active_profile(self):
        return (self._settings.get_setting("active_profile") if self._settings else None) or PROFILE_NAMES[0]

    def save_profile(self, name, bot, combat, speed):
        if not self._settings:
            return
        profs = self._profiles()
        profs[name] = {"bot": bot, "combat": combat, "speed": speed}
        self._settings.set_setting("profiles", profs)

    def apply_profile(self, name):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.ApplyProfile, name)

    def save_waypoint(self, name):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.SaveWaypoint, name)

    def teleport_waypoint(self, name):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.TeleportWaypoint, name)

    def teleport_to(self, point):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.TeleportTo, dict(point))

    def request_quest_progress(self):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.GetQuestProgress, {})

    def request_zone_pois(self):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.GetZonePOIs, {})

    def request_worlds(self):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.GetWorlds, {})

    def request_radar(self, full=True):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.GetRadar, {"full": bool(full)})

    def radar_teleport(self, entity):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.RadarTeleport, dict(entity))

    def radar_freecam(self, entity):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.RadarFreecam, dict(entity))

    def sync_action(self, action, **opts):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.SyncAction, {"action": action, **opts})

    def request_engine_health(self):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.GetEngineHealth, {})

    def request_deck(self):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.GetDeck, {})

    def set_orbit_preset(self, name):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.OrbitPreset, str(name))

    def set_auto_orbit(self, on):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.OrbitAuto, bool(on))

    def toggle_orbit(self):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.OrbitToggle, None)

    def set_orbit_config(self, cfg):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.OrbitConfig, dict(cfg))

    def set_combat_cam_mode(self, mode):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.CombatCamMode, str(mode))

    def travel_to_zone(self, zone, mass=False):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.TravelToZone, {"zone": zone, "mass": bool(mass)})

    def cancel_travel(self):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.CancelTravel, None)

    def save_current_pos(self, world, zone, name):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.GetCurrentPos, {"world": world, "zone": zone, "name": name})

    def delete_waypoint(self, name):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.DeleteWaypoint, name)

    def tile_clients(self, preset, monitor):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.TileClients, (preset, monitor))

    # ---- camera ----
    def set_camera(self, v):
        from src.gui.commands import GUICommandType
        pos = [v.get(k, "") for k in ("x", "y", "z", "yaw", "roll", "pitch")]
        if any(pos):
            self._send(GUICommandType.SetCamPosition, dict(zip(("X", "Y", "Z", "Yaw", "Roll", "Pitch"), pos)))
        if v.get("entity") or v.get("gid"):
            self._send(GUICommandType.AnchorCam, {"name": v.get("entity", ""), "gid": v.get("gid", "")})
        dist = [v.get("distance", ""), v.get("min", ""), v.get("max", "")]
        if any(dist):
            self._send(GUICommandType.SetCamDistance, dict(zip(("Distance", "Min", "Max"), dist)))

    def populate_camera(self):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.PopulateCamera, None)

    def fetch_player_gid(self):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.PopulatePlayerGID, None)

    def copy_camera_position(self):
        from src.gui.commands import GUICommandType, GUIKeys
        self._send(GUICommandType.Copy, GUIKeys.copy_camera_position)

    def toggle_camera_collision(self):
        from src.gui.commands import GUICommandType, GUIKeys
        self._send(GUICommandType.ToggleOption, GUIKeys.toggle_camera_collision)

    # ---- stats ----
    def request_stats(self, ally_idx, enemy_idx, base_damage, school, crit, swapped, view_side):
        from src.combat_objects import school_id_to_names
        from src.gui.commands import GUICommandType
        if school == "Caster":
            school_id, force = None, False
        elif school == "Target":
            school_id, force = "target", True
        else:
            school_id, force = school_id_to_names[school], True
        self._send(GUICommandType.SelectEnemy,
                   (ally_idx, enemy_idx, base_damage, school_id, crit, force, swapped, view_side))

    # ---- flythrough ----
    def execute_flythrough(self, text):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.ExecuteFlythrough, text)

    def kill_flythrough(self):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.KillFlythrough, None)

    def recent(self, category):
        from src.gui.helpers import _recent_imports
        return list(_recent_imports.get(category, []))

    def add_recent(self, category, path):
        from src.gui.helpers import add_recent
        add_recent(category, path)

    # ---- bot / combat editors ----
    def attach_ctx(self, ctx):
        """Legacy GUI context, needed only by the bot search / publish popups."""
        self._ctx = ctx

    def execute_bot(self, text):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.ExecuteBot, text)

    def search_bots(self):
        from src.gui.commands import GUICommandType
        from src.gui.popups import show_bot_search_popup
        ctx = getattr(self, "_ctx", None)
        if ctx is None:
            return
        old = getattr(ctx, "bot_search_dialog", None)
        if old is not None:
            try:
                old.close()
            except RuntimeError:
                pass
        ctx.bot_search_dialog = show_bot_search_popup(ctx, ctx.window)
        self._send(GUICommandType.SearchBots, None)

    def publish_bot(self, text):
        from src.gui.commands import GUICommandType
        from src.gui.popups import show_bot_publish_popup
        ctx = getattr(self, "_ctx", None)
        if ctx is None or not text.strip():
            return
        old = getattr(ctx, "bot_publish_dialog", None)
        if old is not None:
            try:
                old.close()
            except RuntimeError:
                pass
        ctx.bot_publish_dialog = show_bot_publish_popup(ctx, text)
        self._send(GUICommandType.PrepareBotPublish, None)

    def set_playstyles(self, text):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.SetPlaystyles, text)

    # ---- dev utils ----
    def custom_teleport(self, v):
        from src.gui.commands import GUICommandType
        gid, name = v.get("gid", ""), v.get("entity", "")
        vals = {"X": v.get("x", ""), "Y": v.get("y", ""), "Z": v.get("z", ""), "Yaw": v.get("yaw", "")}
        if gid:
            self._send(GUICommandType.EntityTeleport, {"name": "", "gid": gid})
        elif name:
            self._send(GUICommandType.EntityTeleport, {"name": name, "gid": ""})
        elif any(vals.values()):
            self._send(GUICommandType.CustomTeleport, vals)

    def go_to_zone(self, mass, zone):
        from src.gui.commands import GUICommandType
        if zone:
            self._send(GUICommandType.GoToZone, (bool(mass), str(zone)))

    def go_to_world(self, mass, world):
        from src.gui.commands import GUICommandType
        if world:
            self._send(GUICommandType.GoToWorld, (bool(mass), world))

    def go_to_bazaar(self, mass):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.GoToBazaar, bool(mass))

    def refill_potions(self, mass):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.RefillPotions, bool(mass))

    def set_scale(self, text):
        from src.gui.commands import GUICommandType
        self._send(GUICommandType.SetScale, text)

    def set_pet_world(self, world):
        from src.paths import wizard_city_dance_game_path
        from src.utils import assign_pet_level
        if world != wizard_city_dance_game_path[-1]:
            assign_pet_level(world)

    # ---- settings ----
    def default_setting(self, key, default=None):
        from src.settings_manager import DEFAULT_SETTINGS
        return DEFAULT_SETTINGS.get(key, default)

    def all_settings(self): return self._settings.get_settings() if self._settings else {}

    def apply_settings(self, changed):
        from src.gui.commands import GUICommandType
        from src.settings_manager import RESTART_REQUIRED_KEYS
        if not changed or not self._settings:
            return set()
        self._settings.set_settings(changed)
        self._send(GUICommandType.UpdateSettings, dict(changed))
        self.settings_changed.emit(dict(changed))
        return set(changed) & RESTART_REQUIRED_KEYS

    def locales(self):
        from src.gui.settings_dialog import _scan_locales
        return _scan_locales()

    def import_locale(self, path):
        import os
        import shutil
        locale_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), 'locale')
        dest = os.path.join(locale_dir, os.path.basename(path))
        if not os.path.abspath(dest).startswith(os.path.abspath(locale_dir)):
            return ""
        shutil.copy2(path, dest)
        return os.path.splitext(os.path.basename(path))[0]

    # ---- shared ----
    def bind(self, widget, label, callback, action_id=None):
        if self._registry is not None:
            self._registry.bind_widget(widget, label, callback, action_id)

    def wiki_url(self, page): return f"{self._wiki}/{page}" if self._wiki else ""

    def open_url(self, url):
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QDesktopServices
        if url:
            QDesktopServices.openUrl(QUrl(url))
