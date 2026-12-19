import asyncio
import types
import contextlib
import ctypes
import datetime
import os
import queue
import re
import statistics
import subprocess
import sys
import threading
import time
import traceback
import winreg
from typing import List

import pyperclip
import requests
from src import wizlaunch_compat as wizlaunch
from src import erebus_core
from loguru import logger

from src.erebus_core import XYZ, HotkeyListener, Keycode, ModifierKeys, Orient, utils
from src.erebus_core.client_handler import Client, ClientHandler
from src.erebus_core.mouse_handler import runner_paused
from src.erebus_core.scripting import teleport_to_friend_from_list
from src.erebus_core.sprinter.sprinty_combat import SprintyCombat
from src.erebus_core.sprinter.wiz_navigator import toZone, toZoneDisplayName
from src.erebus_core.memory.memory_objects.camera_controller import (
    DynamicCameraController,
    ElasticCameraController,
)
from src.erebus_core.memory.memory_objects.window import Window
from src.erebus_core.utils import get_all_wizard_handles, get_foreground_window

from src import app_dirs, bot_registry, wizpatch_runner
from src.paths import ensure_game_path
from src.backend_services import ShellServices
from src import gui as shadowgui
from src.auto_pet import nomnom
from src.client_resizing import ClientResizingManager
from src.client_registry import registry as client_registry, HOOK_MAX_ATTEMPTS
from src.command_parser import execute_flythrough, parse_command
from src.config_combat import (
    StrCombatConfigProvider,
    default_config,
    delegate_combat_configs,
)
from src.shadowlang import vm
from src.drop_logger import logging_loop
from src.entity_collision import get_world_display_name, get_zone_display_name
from src.gui import GUIKeys
from src.gui_inputs import param_input, trunc
from src.paths import advance_dialog_path, decline_quest_path, play_button_path
from src.questing import Quester
from src.settings_manager import SettingsManager
from src.sigil import Sigil
from src.sprinty_client import SprintyClient

# from src.combat_new import Fighter
from src.stat_viewer import total_stats
from src import stat_viewer as _stat_viewer
from src import hotkey_bindings
from src import follow as _follow
from src.freecam_ctl import FreecamController
from src import combat_orbit as _orbit
from src import freecam_speed as _fcs
from src.combat_supervisor import supervise_combat
from src import combat_optin as _combat_optin
from src.speed_state import SpeedState as _SpeedState, speed_targets as _speed_targets
from src import targets as _targets_mod
from src.erebus_core.errors import FreecamIncompatible
from src.erebus_core.memory.resolve import fmt_triple as _fmt_triple
from src.speed import clamp_speed as _clamp_speed, speed_to_raw as _speed_to_raw
from src.teleport_math import calc_Distance, collision_tp, navmap_tp, prewarm_zone
from src.tokenizer import tokenize
from src.utils import (  # , assign_pet_level
    auto_potions,
    auto_potions_force_buy,
    collect_wisps_with_limit,
    get_window_from_path,
    index_with_str,
    free_state,
    is_free,
    is_visible_by_path,
    override_wiz_install_using_handle,
    read_webpage,
    to_world,
    try_task_coro,
)
from src.world_to_screen import get_camera_state, project_point, world_to_screen

cMessageBox = ctypes.windll.user32.MessageBoxW

from src.version import APP_VERSION  # noqa: E402  (single source of truth)

tool_version: str = APP_VERSION
AUTO_HOOK_ATTEMPT_TIMEOUT = 60.0     # seconds per wait slice of an auto-hooked client sitting at character select
tool_name: str = "Erebus"
tool_author: str = "local"
repo_name: str = tool_name + "-Wizard101"
branch: str = "main"
repo_path_raw: str = (
    f"https://raw.githubusercontent.com/{tool_author}/{repo_name}/refs/heads/{branch}"
)

type_format_dict = {
    "char": "<c",
    "signed char": "<b",
    "unsigned char": "<B",
    "bool": "?",
    "short": "<h",
    "unsigned short": "<H",
    "int": "<i",
    "unsigned int": "<I",
    "long": "<l",
    "unsigned long": "<L",
    "long long": "<q",
    "unsigned long long": "<Q",
    "float": "<f",
    "double": "<d",
}


def remove_if_exists(file_name: str, sleep_after: float = 0.1):
    if os.path.exists(file_name):
        os.remove(file_name)
        time.sleep(sleep_after)


def download_file(
    url: str, file_name: str, delete_previous: bool = False, debug: str = True
):
    if delete_previous:
        remove_if_exists(file_name)
    if debug:
        print(f"Downloading {file_name}...")
    with requests.get(url, stream=True) as r:
        with open(file_name, "wb") as f:
            for chunk in r.iter_content(chunk_size=128000):
                f.write(chunk)


# Default settings — JSON in AppData is authoritative
speed_multiplier = 5.0
use_potions = True
drop_status = True
anti_afk_status = True
gui_on_top = True
gui_langcode = "en"
gui_font = "Segoe UI"
gui_font_size = 9
use_team_up = False
buy_potions = True
client_resizing = True
force_resize_border = False
freecam_scroll_speed = True        # mouse wheel changes the freecam speed (Settings)
_wheel_hook = None                 # WheelHook while freecam is on and the option is enabled
client_to_follow = None
client_to_boost = None
questing_friend_tp = False
gear_switching_in_solo_zones = False
hitter_client = None
kill_minions_first = False
automatic_team_based_combat = False
discard_duplicate_cards = True
ignore_pet_level_up = False
only_play_dance_game = False

settings = SettingsManager()
settings.migrate_theme_from_settings()

# Load theme from dedicated theme file
theme_dict = settings.get_theme()

# Override globals from settings.json (authoritative after migration)
_json_settings = settings.get_settings()
speed_multiplier = _json_settings.get("speed_multiplier", speed_multiplier)
use_potions = _json_settings.get("use_potions", use_potions)
drop_status = _json_settings.get("drop_logging", drop_status)
anti_afk_status = _json_settings.get("use_anti_afk", anti_afk_status)
buy_potions = _json_settings.get("buy_potions", buy_potions)
client_resizing = _json_settings.get("client_resizing", client_resizing)
force_resize_border = _json_settings.get("force_resize_border", force_resize_border)
freecam_scroll_speed = bool(_json_settings.get("freecam_scroll_speed", freecam_scroll_speed))
client_resizing_manager = ClientResizingManager()


async def _apply_account_window_config(client, handle, nick):
    """Apply a vault account's saved window/resolution/border config to its window.

    Only the window half (placement, resolution, borderless, resize border) — these
    need no in-game camera, so this runs at LAUNCH (before activate_hooks / player
    select). The camera frustum is corrected separately by the client-resizing tick
    loop once the client is hooked and the in-game camera exists."""
    try:
        cfg = wizlaunch.get_window_config(nick)
    except Exception:
        cfg = None
    if not cfg:
        return
    try:
        x, y, w, h, rw, rh, locked, borderless = cfg
        # Route through the manager so it reuses its single per-client forcer
        # (a second setMode hook would race the resize loop's forcer and fail).
        await client_resizing_manager.apply_account_window(
            client, handle, x, y, w, h, rw, rh, locked, borderless)
        logger.info(
            f"Applied window config to '{nick}': window {w}x{h}, res {rw}x{rh} @ ({x},{y})"
            f"{', borderless' if borderless else ''}.")
    except Exception as e:
        logger.opt(exception=e).warning(f"Window config apply failed for '{nick}'")
gui_on_top = _json_settings.get("on_top", gui_on_top)
gui_langcode = _json_settings.get("locale", "en") if _json_settings.get("locale") in ("en", "it") else "en"
gui_font = _json_settings.get("font", gui_font)
gui_font_size = _json_settings.get("font_size", gui_font_size)
use_team_up = _json_settings.get("use_team_up", use_team_up)
client_to_follow = _json_settings.get("client_to_follow", client_to_follow)
client_to_boost = _json_settings.get("client_to_boost", client_to_boost)
questing_friend_tp = _json_settings.get("friend_teleport", questing_friend_tp)
gear_switching_in_solo_zones = _json_settings.get(
    "gear_switching_in_solo_zones", gear_switching_in_solo_zones
)
hitter_client = _json_settings.get("hitter_client", hitter_client)
ignore_pet_level_up = _json_settings.get("ignore_pet_level_up", ignore_pet_level_up)
only_play_dance_game = _json_settings.get("only_play_dance_game", only_play_dance_game)
kill_minions_first = _json_settings.get("kill_minions_first", kill_minions_first)
automatic_team_based_combat = _json_settings.get(
    "automatic_team_based_combat", automatic_team_based_combat
)
discard_duplicate_cards = _json_settings.get(
    "discard_duplicate_cards", discard_duplicate_cards
)

while True:
    if hasattr(sys, "_MEIPASS"):
        folder_path = os.path.join(
            sys._MEIPASS, "erebus_data", "traversalData"
        )
        _td_files = ("displayZones.txt", "gates_list.txt", "interactiveTeleporters.txt",
                     "objectLocations.txt", "uniqueObjectLocations.txt", "zoneMap.txt")
        if all(os.path.isfile(os.path.join(folder_path, f)) for f in _td_files):
            break                                     # shipped with the build: read locally, never re-download
        if not os.path.exists(folder_path):
            os.makedirs(folder_path)
        download_file(
            "https://raw.githubusercontent.com/notfaj/wizsprinter/main/wizwalker/extensions/wizsprinter/traversalData/displayZones.txt",
            os.path.join(folder_path, "displayZones.txt"),
        )
        download_file(
            "https://raw.githubusercontent.com/notfaj/wizsprinter/main/wizwalker/extensions/wizsprinter/traversalData/gates_list.txt",
            os.path.join(folder_path, "gates_list.txt"),
        )
        download_file(
            "https://raw.githubusercontent.com/notfaj/wizsprinter/main/wizwalker/extensions/wizsprinter/traversalData/interactiveTeleporters.txt",
            os.path.join(folder_path, "interactiveTeleporters.txt"),
        )
        download_file(
            "https://raw.githubusercontent.com/notfaj/wizsprinter/main/wizwalker/extensions/wizsprinter/traversalData/objectLocations.txt",
            os.path.join(folder_path, "objectLocations.txt"),
        )
        download_file(
            "https://raw.githubusercontent.com/notfaj/wizsprinter/main/wizwalker/extensions/wizsprinter/traversalData/uniqueObjectLocations.txt",
            os.path.join(folder_path, "uniqueObjectLocations.txt"),
        )
        download_file(
            "https://raw.githubusercontent.com/notfaj/wizsprinter/main/wizwalker/extensions/wizsprinter/traversalData/zoneMap.txt",
            os.path.join(folder_path, "zoneMap.txt"),
        )
    break

speed_status = False
speed_state = _SpeedState({})          # per-client game speed + what the speedhack wrote
client_speeds = speed_state.originals
combat_status = False
dialogue_status = False
sigil_status = False
freecam_status = False
freecam_client = None            # the one client freecam currently runs on (follows the active window)
freecam_follow_task = None
hotkey_status = False
questing_status = False
auto_pet_status = False
auto_potion_status = False
drops_disabled_status = False
side_quest_status = False
tool_status = True
original_client_locations = dict()

hotkeys_blocked = False

sigil_leader_pid: int = None
questing_leader_pid: int = None

questing_task: asyncio.Task = None
auto_pet_task: asyncio.Task = None
sigil_task: asyncio.Task = None
dialogue_task: asyncio.Task = None
combat_task: asyncio.Task = None
tp_task: asyncio.Task = None
speed_task: asyncio.Task = None
pet_task: asyncio.Task = None

bot_task: asyncio.Task = None
flythrough_task: asyncio.Task = None
highlight_task: asyncio.Task = None
entity_stream_task: asyncio.Task = None


def file_len(filepath) -> List[str]:
    # return the number of lines in a file
    f = open(filepath, "r")
    return len(f.readlines())


def generate_timestamp() -> str:
    # generates a timestamp and makes the symbols filename-friendly
    time = str(datetime.datetime.now())
    time_list = time.split(".")
    time_stamp = str(time_list[0])
    time_stamp = time_stamp.replace("/", "-").replace(":", "-")
    return time_stamp


def build_account_list_payload() -> list[dict]:
    """Enrich the saved-account list with per-account validation state for the
    launcher GUI. Each entry: {'nick', 'error' (None if valid), 'steam'}."""
    payload = []
    for nick in wizlaunch.list_accounts():
        payload.append({
            "nick": nick,
            "error": wizlaunch.validate_account(nick),
            "steam": wizlaunch.get_account_steam(nick),
        })
    return payload


def _resolve_game_path_or_raise():
    """Game root for launching/WAD access; raises with the exact reason when not found."""
    status = ensure_game_path(settings.get_setting("game_path"))
    if not status.valid:
        raise RuntimeError(status.detail)
    settings.set_setting("game_path", str(status.path))
    return status.path


async def mass_key_press(
    foreground_client: Client,
    background_clients: list[Client],
    pressed_key_name: str,
    key,
    duration: float = 0.1,
    debug: bool = False,
):
    # sends a given keystroke to all clients, handles foreground client seperately
    if debug and foreground_client:
        key_name = str(key)
        key_name = key_name.replace("Keycode.", "")
        logger.debug(
            f"{pressed_key_name} key pressed, sending {key_name} key press to all clients."
        )
    await asyncio.gather(
        *[p.send_key(key=key, seconds=duration) for p in background_clients]
    )
    # only send foreground key press if there is a client in foreground
    if foreground_client:
        await foreground_client.send_key(key=key, seconds=duration)


async def sync_camera(client: Client, xyz: XYZ = None, yaw: float = None):
    # Teleports the freecam to a specified position, yaw, etc.
    if not xyz:
        xyz = await client.body.position()

    if not yaw:
        yaw = await client.body.yaw()

    xyz.z += 200

    camera = await client.game_client.free_camera_controller()
    await camera.write_position(xyz)
    await camera.write_yaw(yaw)


async def xyz_sync(
    foreground_client: Client,
    background_clients: list[Client],
    turn_after: bool = True,
    debug: bool = False,
):
    # syncs client XYZ up with the one in foreground, doesn't work across zones or realms
    if background_clients:
        if debug:
            logger.debug("XYZ Sync hotkey pressed, syncing client locations.")
        if foreground_client:
            xyz = await foreground_client.body.position()
            yaw = await foreground_client.body.yaw()
        else:
            first_background_client = background_clients[0]
            xyz = await first_background_client.body.position()
            yaw = await first_background_client.body.yaw()

        await asyncio.gather(*[p.teleport(xyz, yaw=yaw) for p in background_clients])
        if turn_after:
            await asyncio.gather(
                *[p.send_key(key=Keycode.A, seconds=0.1) for p in background_clients]
            )
            await asyncio.gather(
                *[p.send_key(key=Keycode.D, seconds=0.1) for p in background_clients]
            )
        await asyncio.sleep(0.3)


async def navmap_teleport(
    foreground_client: erebus_core.Client,
    background_clients: list[Client],
    mass_teleport: bool = False,
    debug: bool = False,
    xyz: XYZ = None,
):
    # Teleports the foreground client (or all clients) using ONLY the zone's collision
    # geometry — the walkable collision mesh + every collideable object — never the
    # (inaccurate) zone.nav navigation graph. collision_tp lands at the nearest
    # collision-valid point and walks any remaining gap to a walk-reachable target.
    async def client_navmap_teleport(client: Client, xyz: XYZ = None):
        if not xyz:
            xyz = await client.quest_position.position()
        await collision_tp(client, xyz)

    if debug:
        if mass_teleport:
            logger.debug("Mass TP hotkey pressed, teleporting all clients to quests.")
        else:
            logger.debug(
                f"Quest TP hotkey pressed, teleporting client {foreground_client.title} to quest."
            )
    clients_to_port = []
    if foreground_client:
        clients_to_port.append(foreground_client)
    if mass_teleport:
        for b in background_clients:
            clients_to_port.append(b)
        # decide which client's quest XYZ to obey. Chooses the most common Quest XYZ across all clients, if there is none and all clients are in the same zone then it obeys the foreground client. If the zone differs, each client obeys their own quest XYZ.
        list_modes = statistics.multimode(
            [await c.quest_position.position() for c in clients_to_port]
        )
        zone_names = [await p.zone_name() for p in clients_to_port]
        if len(list_modes) == 1:
            xyz = list_modes[0]
        else:
            if zone_names.count(zone_names[0]) == len(zone_names):
                if foreground_client:
                    xyz = await foreground_client.quest_position.position()

    # if mass teleport is off and no client is selected, this will default to p1
    if len(clients_to_port) == 0:
        if background_clients:
            clients_to_port.append(background_clients[0])

    # all clients teleport at the same time
    await asyncio.gather(*[client_navmap_teleport(p, xyz) for p in clients_to_port])


async def friend_teleport_sync(clients: list[erebus_core.Client], debug: bool):
    # uses the util for porting to friend via the friends list. Sends every client to p1. I really don't like this function, or this code, but it works and people want it so I have to have it in here sadly. Might rewrite it someday.
    if debug:
        logger.debug("Friend TP hotkey pressed, friend teleporting all clients to p1.")
    # v1.2.5: each client gets limited tries with backoff and a cooldown after a failure (src.tp_guard): pressing the
    # key again while the friend cannot be reached logs why instead of clicking the friend list again
    from src import tp_guard as _tp_guard
    child_clients = clients[1:]
    if not child_clients:
        logger.warning("Friend TP: only one client hooked, nobody to teleport")
        return
    # v1.3.0: p1 is looked up by its character name first (no hand-set friend icon needed), then by icon 1/50
    leader_name = ""
    try:
        from src.character_name import read_character_name
        leader_name = await asyncio.wait_for(read_character_name(clients[0]), 3.0)
    except asyncio.CancelledError:
        raise
    except Exception as e:
        logger.debug(f"Friend TP: p1 name not readable ({e}); using friend icon 1/50")
    for p in child_clients:
        try:
            how = await _tp_guard.friend_tp_to_leader(p, leader_name)
            logger.info(f"[tp] Friend TP {client_registry.label(p.window_handle)} -> p1 ok (found by {how})")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"Friend TP: {e}")


def _title_match(needle, client) -> bool:
    """Match a stored client reference against a client: real title substring OR the
    short label (P1/p1) - so settings saved with the old `p1` names keep working."""
    if not needle:
        return False
    n = str(needle)
    if n in client.title:
        return True
    return n.lower() == client_registry.label(client.window_handle).lower()


async def kill_tool(debug: bool):
    # raises KeyboardInterrupt, forcing the tool to exit.
    if debug:
        logger.debug(f"Kill tool hotkey pressed, killing {tool_name}.")
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    raise shadowgui.ToolClosedException


async def tool_finish():
    # Restore the in-process resolution/resize asm hooks BEFORE closing clients.
    # They patch the game's own code and aren't tracked by the client's hook_handler,
    # so client.close() won't undo them — they must be uninstalled while the clients
    # (and their hook handlers) are still alive, or the game is left running with
    # jumps into a freed codecave. Runs on every close path (graceful + pre-update).
    global _wheel_hook
    if _wheel_hook is not None:                      # never leave a low-level mouse hook behind
        _wheel_hook.stop()
        _wheel_hook = None
    try:
        await client_resizing_manager.shutdown()
    except Exception as e:
        logger.opt(exception=e).debug("client_resizing shutdown error")

    if not walker or len(walker.clients) == 0:
        return

    alive_clients = [p for p in walker.clients if p.is_running()]
    for p in alive_clients:
        try:
            await speed_state.restore_all([p])            # only reverts a value the speedhack wrote
            client_registry.restore(p.window_handle)
            # Uncomment when freecam is fixed
            from src.erebus_core.memory import resolve as _resolve
            if not (await _resolve.freecam_preflight(p))[0]:
                pass                                    # camera layout not validated on this build: touch nothing
            elif await p.game_client.is_freecam():
                await p.camera_elastic()
            else:
                camera: ElasticCameraController = (
                    await p.game_client.elastic_camera_controller()
                )
                client_object = await p.body.parent_client_object()
                await camera.write_attached_client_object(client_object)
                await camera.write_check_collisions(True)
                await camera.write_distance_target(300.0)
                await camera.write_distance(300.0)
                await camera.write_min_distance(150.0)
                await camera.write_max_distance(450.0)
                await camera.write_zoom_resolution(150.0)
            await p.body.write_scale(1.0)
        except Exception:
            pass
    await listener.clear()
    for p in walker.clients:
        try:
            await asyncio.wait_for(p.close(), timeout=10.0)
        except asyncio.TimeoutError:
            logger.warning(f"Timed out closing client '{p.title}', skipping (autobot_dirty.json keeps the backup).")
        except Exception as e:
            # one client failing must not stop the others; the dirty record stays for next-start recovery
            logger.opt(exception=e).error(f"Exception while unhooking client '{p.title}' on shutdown")
    # 3) titles restored only after every hook + the autobot region are gone
    try:
        client_registry.restore_all()
        logger.info("[shutdown] hooks removed, autobot restored, titles restored; clients left running")
    except Exception as e:
        logger.opt(exception=e).debug("restore_all error")
    # await walker.close()
    await asyncio.sleep(0)
    global tool_status
    tool_status = False


@logger.catch()
async def main():
    global tool_status
    global original_client_locations
    global listener
    logger.info(
        f"erebus v{tool_version}"
    )
    listener = HotkeyListener()

    async def _loop_lag_monitor():
        """Warn when the event loop is starved (hotkeys, GUI commands and shutdown all run on it)."""
        last_warn = 0.0
        while True:
            t0 = time.monotonic()
            await asyncio.sleep(0.25)
            lag = time.monotonic() - t0 - 0.25
            if lag > 1.0 and time.monotonic() - last_warn > 5.0:
                last_warn = time.monotonic()
                logger.warning(f"[loop] event loop stalled for {lag:.1f}s (something is blocking the backend thread)")
    asyncio.create_task(_loop_lag_monitor())
    foreground_client: Client = None
    background_clients = []
    await asyncio.sleep(0)
    listener.start()

    async def x_press_hotkey():
        await mass_key_press(
            foreground_client,
            background_clients,
            "X Press",
            Keycode.X,
            duration=0.1,
            debug=True,
        )

    async def xyz_sync_hotkey():
        await xyz_sync(
            foreground_client, background_clients, turn_after=True, debug=True
        )

    async def navmap_teleport_hotkey():
        if not freecam_status:
            await navmap_teleport(
                foreground_client, background_clients, mass_teleport=False, debug=True
            )

    async def mass_navmap_teleport_hotkey():
        if not freecam_status:
            await navmap_teleport(
                foreground_client, background_clients, mass_teleport=True, debug=True
            )

    async def toggle_speed_hotkey():
        global speed_task
        global gui_send_queue

        if not freecam_status:
            if speed_task is not None and not speed_task.cancelled():
                speed_task.cancel()
                speed_task = None
                logger.info("[speedhack] OFF (original speed restored)")
                gui_send_queue.put(
                    shadowgui.GUICommand(
                        shadowgui.GUICommandType.UpdateWindow,
                        ("SpeedhackStatus", "Disabled"),
                    )
                )
                await speed_state.restore_all(walker.clients, on_error=_speed_err)

            else:
                logger.info(f"[speedhack] ON ({speed_multiplier:g}x -> raw {_speed_to_raw(speed_multiplier)})")
                gui_send_queue.put(
                    shadowgui.GUICommand(
                        shadowgui.GUICommandType.UpdateWindow,
                        ("SpeedhackStatus", "Enabled"),
                    )
                )
                speed_task = asyncio.create_task(
                    try_task_coro(speed_switching, walker.clients)
                )

    async def friend_teleport_sync_hotkey():
        if not freecam_status:
            await friend_teleport_sync(walker.clients, debug=True)

    async def kill_tool_hotkey():
        # await tool_finish()
        # try:
        # 	await kill_tool(debug=True)
        # except shadowgui.ToolClosedException:
        # 	pass
        # finally:
        # 	gui_send_queue.put(shadowgui.GUICommand(shadowgui.GUICommandType.Close))
        # global tool_status
        # tool_status = False;
        logger.debug(f"Kill tool hotkey pressed, closing {tool_name}.")
        if walker.clients != 0:
            gui_send_queue.put(
                shadowgui.GUICommand(shadowgui.GUICommandType.CloseFromBackend)
            )
        # raise shadowgui.ToolClosedException

    def _release_mouseless(reason: str):
        # v1.2.2: a stopped runner never leaves MouselessCursorMoveHook active (the real mouse would stay frozen)
        for _c in list(walker.clients):
            _mh = getattr(_c, "mouse_handler", None)
            if _mh is not None and hasattr(_mh, "reset"):
                asyncio.create_task(_mh.reset(reason))

    def _combat_running() -> bool:
        return combat_task is not None and not combat_task.done()

    def _start_combat(source: str):
        """v1.2.5 fix: the ONLY way the Combat module starts (explicit source, logged; see src.combat_optin)."""
        global combat_task
        _combat_optin.COMBAT.enable(source)
        for client in walker.clients:
            client.combat_status = True
        gui_send_queue.put(shadowgui.GUICommand(shadowgui.GUICommandType.UpdateWindow, ("CombatStatus", "Enabled")))
        combat_task = asyncio.create_task(try_task_coro(combat_loop, walker.clients, True))

    def _stop_combat(source: str):
        global combat_task
        _combat_optin.COMBAT.disable(source)          # first: a click still in flight in the worker is refused
        for client in walker.clients:
            client.combat_status = False
        if combat_task is not None:
            combat_task.cancel()
            combat_task = None
        _release_mouseless("combat stopped")
        gui_send_queue.put(shadowgui.GUICommand(shadowgui.GUICommandType.UpdateWindow, ("CombatStatus", "Disabled")))

    async def toggle_combat_hotkey(debug: bool = True, source: str = "gui"):
        if freecam_status:
            logger.info("[combat] toggle ignored while freecam is on")
            return
        if _combat_running():
            if debug:
                logger.debug("Combat toggle: disabling auto combat.")
            _stop_combat(f"toggle ({source})")
        else:
            if debug:
                logger.debug("Combat toggle: enabling auto combat.")
            _start_combat(source)

    async def _maybe_auto_start_combat(client):
        """Battle entry: Combat starts only with Settings -> Combat -> Start automatically in battle (default OFF)."""
        if _combat_optin.should_auto_start(settings.get_setting, running=_combat_running(), frozen=freecam_status,
                                           entered=True):
            logger.info(f"[combat] {client.title}: battle entered, auto-start is ON in Settings -> Combat")
            _start_combat("auto_start")

    async def toggle_dialogue_hotkey():
        global dialogue_task
        global gui_send_queue
        global side_quest_status

        if not freecam_status:
            if dialogue_task is not None and not dialogue_task.cancelled():
                side_quest_status = False
                dialogue_task.cancel()
                _release_mouseless("dialogue stopped")
                dialogue_task = None
                logger.debug("Dialogue hotkey pressed, disabling auto dialogue.")
                gui_send_queue.put(
                    shadowgui.GUICommand(
                        shadowgui.GUICommandType.UpdateWindow,
                        ("DialogueStatus", "Disabled"),
                    )
                )

            else:
                # side_quest_log_str = ""
                # side_quest_status = side_quests
                # if side_quest_status:
                # 	side_quest_log_str += " and auto side quests functionality"
                logger.debug("Dialogue hotkey pressed, enabling auto dialogue.")
                gui_send_queue.put(
                    shadowgui.GUICommand(
                        shadowgui.GUICommandType.UpdateWindow,
                        ("DialogueStatus", "Enabled"),
                    )
                )
                dialogue_task = asyncio.create_task(
                    try_task_coro(dialogue_loop, walker.clients, True)
                )

    async def toggle_dialogue_side_quests_hotkey():
        global side_quest_status
        side_quest_status ^= True
        status_str = "Enabled" if side_quest_status else "Disabled"
        logger.debug(f"Side quests hotkey pressed, side quest acceptance {status_str}.")
        gui_send_queue.put(
            shadowgui.GUICommand(
                shadowgui.GUICommandType.UpdateWindow,
                ("SideQuestAcceptStatus", status_str),
            )
        )

    async def toggle_sigil_hotkey():
        global sigil_task
        global questing_status
        global questing_task
        global gui_send_queue

        if not freecam_status:
            for p in walker.clients:
                p.sigil_status ^= True
                if p.sigil_status:
                    p.questing_status = False
                    p.auto_pet_status = False

            if sigil_task is not None and not sigil_task.cancelled():
                sigil_task.cancel()
                _release_mouseless("sigil stopped")
                sigil_task = None
                logger.debug("Sigil hotkey pressed, disabling auto sigil.")
                gui_send_queue.put(
                    shadowgui.GUICommand(
                        shadowgui.GUICommandType.UpdateWindow,
                        ("SigilStatus", "Disabled"),
                    )
                )

            else:
                logger.debug("Sigil hotkey pressed, enabling auto sigil.")
                if questing_task is not None and not questing_task.cancelled():
                    logger.debug("Questing hotkey pressed, disabling auto questing.")
                    gui_send_queue.put(
                        shadowgui.GUICommand(
                            shadowgui.GUICommandType.UpdateWindow,
                            ("QuestingStatus", "Disabled"),
                        )
                    )
                    questing_task.cancel()
                    _release_mouseless("questing stopped")
                    for p in walker.clients:
                        p.questing_status = False
                    questing_status = False
                    questing_task = None

                gui_send_queue.put(
                    shadowgui.GUICommand(
                        shadowgui.GUICommandType.UpdateWindow,
                        ("SigilStatus", "Enabled"),
                    )
                )
                sigil_task = asyncio.create_task(
                    try_task_coro(sigil_loop, walker.clients, True)
                )

    def _freecam_status_to_gui(on: bool):
        gui_send_queue.put(
            shadowgui.GUICommand(
                shadowgui.GUICommandType.UpdateWindow,
                ("FreecamStatus", "Enabled" if on else "Disabled"),
            )
        )

    async def _freecam_enable(client) -> bool:
        """Switch `client` to freecam. Every memory operation is validated first (FreecamIncompatible) and wrapped:
        a failure refuses the switch instead of writing invalid memory. True on success."""
        try:
            await _camera_safe(client)                   # validate BEFORE the first camera write
            await sync_camera(client)
            await client.camera_freecam()
            if not await client.game_client.is_freecam():
                logger.warning(f"[freecam] is_freecam stayed 0 on {client.title} after the camera switch")
                await client.camera_elastic()
                return False
            return True
        except FreecamIncompatible as e:
            logger.warning(f"[freecam] skipped: incompatible IT camera offset/hook: {e.reason}")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning(f"[freecam] failed on {client.title}: {type(e).__name__}: {e}")
            try:                                         # leave the client in its normal camera / movement state
                await client.camera_elastic()
            except Exception:
                pass
        return False

    async def _camera_safe(client) -> bool:
        from src.erebus_core.memory import resolve as _resolve
        ok, reason = await _resolve.freecam_preflight(client)
        if not ok:
            raise FreecamIncompatible(reason)
        return True

    async def _freecam_disable(client):
        try:
            await client.camera_elastic()
            if await client.game_client.is_freecam():
                logger.warning(f"[freecam] is_freecam still 1 on {client.title} after restoring the camera")
        except FreecamIncompatible:
            pass                                         # never enabled on this build: nothing to restore
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning(f"[freecam] restoring camera on {getattr(client, 'title', '?')} failed: {e!r}")

    _bg_tasks: set = set()

    def _freecam_notify(on: bool):
        global freecam_status
        was = freecam_status
        freecam_status = bool(on)
        _freecam_status_to_gui(bool(on))                 # the GUI switch always mirrors the real state
        if freecam_status and not was:
            freecam_speed.reset()                        # freecam starts at the default speed
        _wheel_sync()

    def _focused_client():
        return next((c for c in walker.clients if c.is_foreground), None)

    # ---- mouse wheel -> freecam speed (hook exists only while freecam is on and the option is enabled) ----
    def _freecam_speed_changed(v: float):
        gui_send_queue.put(shadowgui.GUICommand(shadowgui.GUICommandType.FreecamSpeed, float(v)))
        c = freecam_ctl.client
        if c is not None:
            t = asyncio.ensure_future(_fcs.write_speed(c, v))
            _bg_tasks.add(t)
            t.add_done_callback(_bg_tasks.discard)

    freecam_speed = _fcs.FreecamSpeed(
        enabled=lambda: freecam_scroll_speed, freecam_on=lambda: freecam_status,
        wizard_foreground=lambda: _focused_client() is not None, on_change=_freecam_speed_changed)

    _delta_task = None

    def _wheel_sync():
        global _wheel_hook
        nonlocal _delta_task
        want = bool(freecam_scroll_speed and freecam_status)
        if want and _delta_task is None and _fcs.active_backend() == _fcs.BACKEND_DELTA:
            _delta_task = asyncio.ensure_future(_fcs.run_software_delta(
                lambda: freecam_ctl.client, lambda: freecam_speed.value, lambda: freecam_status))
        elif not want and _delta_task is not None:
            _delta_task.cancel()
            _delta_task = None
        if want and _fcs.active_backend() == _fcs.BACKEND_OFFSET:
            logger.info(f"[freecam] speed backend: {_fcs.BACKEND_OFFSET}")
        if want and _wheel_hook is None:
            loop = asyncio.get_running_loop()

            def post(kind, notches):                     # runs on the hook thread: hand over only
                try:
                    loop.call_soon_threadsafe(freecam_speed.handle, kind, notches)
                except RuntimeError:
                    pass
            h = _fcs.WheelHook(post)
            _wheel_hook = h if h.start() else None
        elif not want and _wheel_hook is not None:
            _wheel_hook.stop()
            _wheel_hook = None

    freecam_ctl = FreecamController(
        clients=lambda: walker.clients, focused=_focused_client, free_state=free_state,
        enable=_freecam_enable, disable=_freecam_disable, notify=_freecam_notify)

    async def toggle_freecam_hotkey(debug: bool = True, source: str = "hotkey"):
        await freecam_ctl.toggle(source)

    # ---- Combat Orbit Cam (arena view): rides on the freecam, restores the elastic camera on stop ----
    def _orbit_notify(on: bool):
        gui_send_queue.put(shadowgui.GUICommand(shadowgui.GUICommandType.OrbitStatus, bool(on)))
        gui_send_queue.put(shadowgui.GUICommand(shadowgui.GUICommandType.UpdateWindow, ("CombatOrbitStatus", "Enabled" if on else "Disabled")))

    async def _orbit_camera(client):
        return await client.game_client.free_camera_controller()

    # v1.2.5 Combat Cam: State Poller reads (duel phase / HP / pips / positions, read only) + throttled radar push
    from src import combat_cam as _ccam
    _duel_reader = _ccam.DuelReader()

    def _orbit_cam_push(info: dict):                      # motion thread, <= RADAR_HZ: queue.Queue is thread-safe
        gui_send_queue.put(shadowgui.GUICommand(shadowgui.GUICommandType.OrbitCam, dict(info or {})))

    combat_orbit = _orbit.CombatOrbit(
        freecam=freecam_ctl, get_camera=_orbit_camera, get_center=_orbit.read_circle_center,
        in_battle=lambda c: c.in_battle(), notify=_orbit_notify, read_state=_duel_reader.read,
        publish=_orbit_cam_push)
    combat_orbit.configure(_orbit.sanitize_prefs(settings.get_setting("orbit_prefs") or {}))   # v1.1.3 saved prefs
    combat_orbit.configure(_ccam.config_from_settings(settings.get_setting))                 # v1.2.5 style / shake / Hz

    # v1.1.3: in-combat freecam mode (Free | Spectator orbit) on the freecam target; stops + restores at duel end
    async def _zone_of(c):
        return await c.zone_name() or ""

    combat_cam = _orbit.CombatCamWatcher(
        orbit=combat_orbit, get_client=lambda: freecam_ctl.client or freecam_ctl.resolve_target(),
        in_battle=lambda c: c.in_battle(), zone_of=_zone_of,
        notify=lambda d: gui_send_queue.put(shadowgui.GUICommand(shadowgui.GUICommandType.CombatCamStatus, d)))

    async def toggle_orbit_hotkey(source: str = "gui"):
        await combat_orbit.toggle(source)

    async def tp_to_freecam_hotkey():
        target = freecam_ctl.client or freecam_ctl.resolve_target()
        if not target:
            logger.warning("[freecam] TP requested but no hooked client")
            return
        try:
            if not await target.game_client.is_freecam():
                logger.info(f"[freecam] TP ignored: freecam is not active on {target.title}")
                return
            camera = await target.game_client.free_camera_controller()
            camera_pos = await camera.position()
            await freecam_ctl.toggle("tp")
            await target.teleport(camera_pos, wait_on_inuse=True, purge_on_after_unuser_fixer=True)
            logger.info(f"[freecam] TP done on {target.title}")
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("[freecam] TP failed")

    async def toggle_questing_hotkey():
        global sigil_task
        global questing_task
        global questing_status
        global sigil_status
        global gui_send_queue

        if not freecam_status:
            questing_status ^= True
            for p in walker.clients:
                p.questing_status ^= True

            if questing_task is not None and not questing_task.cancelled():
                logger.debug("Questing hotkey pressed, disabling auto questing.")
                gui_send_queue.put(
                    shadowgui.GUICommand(
                        shadowgui.GUICommandType.UpdateWindow,
                        ("QuestingStatus", "Disabled"),
                    )
                )
                questing_task.cancel()
                _release_mouseless("questing stopped")
                questing_task = None

            else:
                for p in walker.clients:
                    p.sigil_status = False

                if sigil_task is not None and not sigil_task.cancelled():
                    logger.debug("Sigil hotkey pressed, disabling auto sigil.")
                    gui_send_queue.put(
                        shadowgui.GUICommand(
                            shadowgui.GUICommandType.UpdateWindow,
                            ("SigilStatus", "Disabled"),
                        )
                    )
                    sigil_task.cancel()
                    _release_mouseless("sigil stopped")
                    sigil_task = None
                    for p in walker.clients:
                        p.sigil_status = False
                    sigil_status = False

                logger.debug("Questing hotkey pressed, enabling auto questing.")
                gui_send_queue.put(
                    shadowgui.GUICommand(
                        shadowgui.GUICommandType.UpdateWindow,
                        ("QuestingStatus", "Enabled"),
                    )
                )
                questing_task = asyncio.create_task(
                    try_task_coro(questing_loop, walker.clients, True)
                )

    async def toggle_auto_pet_hotkey():
        global auto_pet_task
        global auto_pet_status

        if not freecam_status:
            auto_pet_status ^= True
            for p in walker.clients:
                p.auto_pet_status ^= True

            if auto_pet_task is not None and not auto_pet_task.cancelled():
                logger.debug(f"Disabling auto pet.")
                gui_send_queue.put(
                    shadowgui.GUICommand(
                        shadowgui.GUICommandType.UpdateWindow,
                        ("Auto PetStatus", "Disabled"),
                    )
                )
                auto_pet_task.cancel()
                auto_pet_task = None

            else:
                logger.debug(f"Enabling auto pet.")
                gui_send_queue.put(
                    shadowgui.GUICommand(
                        shadowgui.GUICommandType.UpdateWindow,
                        ("Auto PetStatus", "Enabled"),
                    )
                )
                auto_pet_task = asyncio.create_task(
                    try_task_coro(auto_pet_loop, walker.clients, True)
                )

    async def _reapply_drops_targets():
        """Target of `No Drops` changed while it is on: drops off for the targets, back on for the others."""
        if not drops_disabled_status:
            return
        targets = _targets("no_drops")
        for client in list(walker.clients):
            try:
                if client in targets:
                    await client.disable_drops()
                else:
                    await client.enable_drops()
            except Exception as e:
                logger.debug(f"[targets] drops re-apply failed for {client.title}: {e}")

    async def toggle_auto_potion_hotkey():
        global auto_potion_status

        if not freecam_status:
            auto_potion_status ^= True

            if auto_potion_status:
                logger.debug(f"Enabling auto potion.")
                gui_send_queue.put(
                    shadowgui.GUICommand(
                        shadowgui.GUICommandType.UpdateWindow,
                        ("Auto PotionStatus", "Enabled"),
                    )
                )
            else:
                logger.debug(f"Disabling auto potion.")
                gui_send_queue.put(
                    shadowgui.GUICommand(
                        shadowgui.GUICommandType.UpdateWindow,
                        ("Auto PotionStatus", "Disabled"),
                    )
                )

    async def toggle_drops_hotkey():
        global drops_disabled_status
        global gui_send_queue

        if not freecam_status:
            drops_disabled_status ^= True

            if drops_disabled_status:
                logger.debug("Drops hotkey pressed, disabling drops.")
                for client in _targets("no_drops"):
                    try:
                        await client.disable_drops()
                    except Exception as e:
                        logger.debug(f"Failed to disable drops: {e}")
                gui_send_queue.put(
                    shadowgui.GUICommand(
                        shadowgui.GUICommandType.UpdateWindow,
                        ("No DropsStatus", "Enabled"),
                    )
                )
            else:
                logger.debug("Drops hotkey pressed, enabling drops.")
                for client in list(walker.clients):
                    try:
                        await client.enable_drops()
                    except Exception as e:
                        logger.debug(f"Failed to enable drops: {e}")
                gui_send_queue.put(
                    shadowgui.GUICommand(
                        shadowgui.GUICommandType.UpdateWindow,
                        ("No DropsStatus", "Disabled"),
                    )
                )

    # Generic hotkey callback factory — sends InvokeAction to GUI thread,
    # which calls the button's click handler. Works for ANY registered action.
    def _make_hotkey_callback(action_id):
        if action_id == "kill_tool":
            return kill_tool_hotkey

        async def _callback():
            if action_id != "kill_tool" and settings.get_setting('hotkeys_enabled') is False:
                return                                    # Settings -> Keybinds -> Enable Hotkeys is off
            _b = _active_bindings.get(action_id) or {}
            _press_probe.fired(action_id)
            logger.info(f"[hotkey] triggered {'+'.join([*_b.get('modifiers', []), str(_b.get('key', '?'))])} -> {action_id}")
            gui_send_queue.put(
                shadowgui.GUICommand(shadowgui.GUICommandType.InvokeAction, action_id)
            )

        return _callback

    # Kill tool needs a direct async callback since it must work even with no GUI
    _kill_tool_callback = kill_tool_hotkey

    _active_bindings = {}  # action_id -> {"key": str, "modifiers": [str]}
    # Typing keys (letters/digits/space) are polled, never RegisterHotKey'd; gate = a Wizard101 window is foreground.
    _typing_poller = hotkey_bindings.TypingKeyPoller(lambda: any(c.is_foreground for c in walker.clients))

    _FREECAM_ACTIONS = {"toggle_freecam", "freecam_tp"}
    # v1.3.0: logs why a bound combo (e.g. Ctrl+9) was pressed but never `[hotkey] triggered` (read-only key states)
    _press_probe = hotkey_bindings.PressProbe(lambda: settings.get_hotkeys(),
                                              lambda aid: bool(hotkey_status) and aid in _active_bindings)

    async def enable_hotkeys(exclude_freecam: bool = False, debug: bool = False):
        global hotkey_status
        _press_probe.start()
        if not hotkey_status:
            if debug:
                logger.debug("Client selected, starting hotkey listener.")
            skip = set(_FREECAM_ACTIONS) if exclude_freecam else set()
            _active_bindings.update(await hotkey_bindings.register_all(
                listener, settings.get_hotkeys(), _make_hotkey_callback, skip=skip | set(_active_bindings),
                poller=_typing_poller))
            hotkey_status = True

    async def disable_hotkeys(
        exclude_freecam: bool = False, debug: bool = False, exclude_kill: bool = False
    ):
        global hotkey_status
        if hotkey_status:
            if debug:
                logger.debug("Client not selected, stopping hotkey listener.")
            skip = set(_FREECAM_ACTIONS) if exclude_freecam else set()   # kill key is gated like the others
            await hotkey_bindings.unregister_all(listener, _active_bindings, skip=skip, poller=_typing_poller)
            hotkey_status = False

    def get_foreground_client():
        if not walker.clients:
            return None
        return _follow.choose_target(
            walker.clients, lambda c: c.is_foreground, foreground_client
        )

    def _client_keys(c):
        e = client_registry.get(c.window_handle)
        keys = {client_registry.label(c.window_handle).lower(), (e.character if e else "").lower()}
        return keys - {""}

    def _targets(feature: str):
        """Clients `feature` runs on: All (default) or the single client picked on the Hotkeys page."""
        try:
            mapping = settings.get_setting(_targets_mod.SETTING_KEY) or {}
        except Exception:
            mapping = {}
        return _targets_mod.select_targets(walker.clients, mapping, feature, _client_keys)

    def get_background_clients():
        return [c for c in walker.clients if not c.is_foreground]

    _stats_holder = {"task": None, "last": None}

    async def _serve_stats(data):
        """Stats page request: runs in its own task (never blocks the GUI-command loop) with a timeout."""
        client = foreground_client
        try:
            in_duel = bool(client) and await asyncio.wait_for(client.in_battle(), 5)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning(f"[stats] in_battle check failed: {e!r}")
            in_duel = False
        if in_duel:
            com = types.SimpleNamespace(data=data)
            (
                ally_index,
                enemy_index,
                base_damage,
                school_id,
                crit_status,
                force_school_status,
                swapped,
                view_side,
            ) = com.data
            if not base_damage:
                base_damage = None
            else:
                base_damage = int(base_damage)
            view_target = view_side == "enemy"
            try:
                _local_ids = await _stat_viewer.local_owner_ids(list(walker.clients))
            except Exception:
                _local_ids = set()
            result = await total_stats(
                client,
                ally_index,
                enemy_index,
                base_damage,
                school_id,
                crit_status,
                force_school_status,
                swapped=swapped,
                view_target=view_target,
                local_ids=_local_ids,
            )
            _roster = _stat_viewer.pop_roster()
            if _roster is not None:
                gui_send_queue.put(shadowgui.GUICommand(shadowgui.GUICommandType.DuelRoster, _roster))
            if result is None:
                logger.warning(f"[stats] {client.title}: duel detected but no participants could be read")
                return
            (
                stat_lines,
                ally_names,
                enemy_names,
                ally_i,
                enemy_i,
                school_name,
                slot_info,
            ) = result
            gui_send_queue.put(
                shadowgui.GUICommand(
                    shadowgui.GUICommandType.UpdateWindow,
                    ("stat_viewer", stat_lines),
                )
            )
            gui_send_queue.put(
                shadowgui.GUICommand(
                    shadowgui.GUICommandType.UpdateWindowValues,
                    ("EnemyInput", enemy_names),
                )
            )
            gui_send_queue.put(
                shadowgui.GUICommand(
                    shadowgui.GUICommandType.UpdateWindowValues,
                    ("AllyInput", ally_names),
                )
            )
            if enemy_i < len(enemy_names):
                gui_send_queue.put(
                    shadowgui.GUICommand(
                        shadowgui.GUICommandType.UpdateWindow,
                        ("EnemyInput", enemy_names[enemy_i]),
                    )
                )
            if ally_i < len(ally_names):
                gui_send_queue.put(
                    shadowgui.GUICommand(
                        shadowgui.GUICommandType.UpdateWindow,
                        ("AllyInput", ally_names[ally_i]),
                    )
                )
            # school_name not sent to dropdown — but sent as calc_school for readout
            gui_send_queue.put(
                shadowgui.GUICommand(
                    shadowgui.GUICommandType.UpdateWindow,
                    ("calc_school", school_name),
                )
            )
            gui_send_queue.put(
                shadowgui.GUICommand(
                    shadowgui.GUICommandType.UpdateWindow,
                    ("slot_info", slot_info),
                )
            )
        else:
            gui_send_queue.put(shadowgui.GUICommand(shadowgui.GUICommandType.DuelRoster, {"allies": [], "enemies": []}))
            gui_send_queue.put(
                shadowgui.GUICommand(
                    shadowgui.GUICommandType.UpdateWindowValues,
                    ("EnemyInput", []),
                )
            )
            gui_send_queue.put(
                shadowgui.GUICommand(
                    shadowgui.GUICommandType.UpdateWindowValues,
                    ("AllyInput", []),
                )
            )

    async def _serve_stats_guarded(data):
        try:
            await asyncio.wait_for(_serve_stats(data), 20)
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError:
            logger.error("[stats] request timed out after 20s")
        except Exception:
            logger.exception("[stats] request failed")

    async def foreground_client_switching():
        await asyncio.sleep(2)
        # Enable hotkeys while a client is foreground, disable when none is. Debounced:
        # enable after the foreground has been stable ENABLE_AFTER s, disable only after
        # it has been absent DISABLE_AFTER s (focus briefly flickers on style changes /
        # alt-tab), and act only when the desired state differs from the real one.
        ENABLE_AFTER, DISABLE_AFTER = 0.2, 0.6
        desired_since = time.monotonic()
        last_desired = hotkey_status
        while True:
            await asyncio.sleep(0.1)
            desired = any(c.is_foreground for c in walker.clients)
            now = time.monotonic()
            if desired != last_desired:
                last_desired, desired_since = desired, now
            if desired == hotkey_status:
                continue
            if now - desired_since >= (ENABLE_AFTER if desired else DISABLE_AFTER):
                if desired:
                    await enable_hotkeys(debug=True)
                else:
                    await disable_hotkeys(debug=True)

    async def assign_foreground_clients():
        # assigns the foreground client and a list of background clients
        nonlocal foreground_client
        nonlocal background_clients
        while True:
            foreground_client = get_foreground_client()
            background_clients = get_background_clients()
            freecam_ctl.note_active()                    # remember the last Wizard101 window that had the focus
            await asyncio.sleep(0.1)

    def _speed_targets_now() -> list:
        """Clients the speedhack applies to right now: All (default) | Active | one client (Hotkeys pill)."""
        try:
            mapping = settings.get_setting(_targets_mod.SETTING_KEY) or {}
        except Exception:
            mapping = {}
        return _speed_targets(walker.clients, mapping.get("speedhack", "all"), foreground_client, _client_keys)

    _speed_err_seen: set = set()

    def _speed_err(c, e):
        k = (getattr(c, "process_id", id(c)), type(e).__name__)
        if k not in _speed_err_seen:                              # one warning per client/error, never every tick
            _speed_err_seen.add(k)
            logger.warning(f"[speedhack] write/read failed on {getattr(c, 'title', '?')}: {e!r}")

    async def _speed_ready(c) -> bool:
        e = client_registry.get(c.window_handle)
        if e is None or getattr(e, "hook_state", "ok") != "ok":      # still hooking / character select: skip quietly
            return False
        try:
            return not await c.is_loading()
        except Exception:
            return True

    async def _speed_tick():
        await speed_state.tick(list(walker.clients), _speed_targets_now(), _speed_to_raw(speed_multiplier),
                               ready=_speed_ready, on_error=_speed_err)

    async def _apply_live_speed(value):
        """Slider / preset / palette: store the multiplier; if the speedhack is on, write it to every targeted client now."""
        global speed_multiplier
        try:
            speed_multiplier = _clamp_speed(value, 0.1, 50.0, snap=False)
        except Exception:
            return
        if speed_task is None or speed_task.done() or freecam_status:
            return                                                 # off: the value waits for the next activation
        await _speed_tick()
        logger.info(f"[speedhack] applied {speed_multiplier:g}x (raw {_speed_to_raw(speed_multiplier)}) to "
                    f"{', '.join(c.title for c in _speed_targets_now())}")

    async def _client_status_loop():
        """Feeds the Controls client strip: zone + Combat / Freecam / Speed per hooked client (read-only, ~2 s)."""
        from src import client_status as _cs
        last, zones = None, {}
        while True:
            await asyncio.sleep(2.0)
            try:
                clients = list(walker.clients)
                for c in clients:
                    try:
                        zones[c.window_handle] = await asyncio.wait_for(c.zone_name(), 1.0) or ""
                    except Exception:
                        zones.setdefault(c.window_handle, "")
                snap = _cs.snapshot(clients, zone_of=lambda c: _cs.pretty_zone(zones.get(c.window_handle, "")),
                                    combat_of=lambda c: getattr(c, "combat_status", False),
                                    freecam_client=freecam_ctl.client if freecam_ctl.on else None,
                                    speed_on=speed_status, speed_targets=_speed_targets_now() if speed_status else [])
                if snap != last:
                    last = snap
                    gui_send_queue.put(shadowgui.GUICommand(shadowgui.GUICommandType.ClientStatus, snap))
            except Exception as e:                                # status must never take the backend down
                logger.debug(f"[client-status] {type(e).__name__}: {e}")

    asyncio.create_task(_client_status_loop())

    async def speed_switching():
        # Every tick: targets (All / Active / one client) get the multiplier, others get their own game speed back;
        # new clients are picked up as soon as they are ready and the value is re-applied after any game-side reset.
        last = None
        while True:
            await asyncio.sleep(0.15)
            if freecam_status:
                continue
            names = tuple(sorted(c.title for c in _speed_targets_now()))
            if names != last:
                last = names
                logger.info(f"[speedhack] targets -> {', '.join(names) or 'none'}")
            await _speed_tick()

    async def is_client_in_combat_loop():
        async def async_in_combat(client: Client):
            # battle = Fighter(client)
            # while True:
            # 	if await battle.is_fighting():
            # 		client.in_combat = True
            # 	else:
            # 		client.in_combat = False
            # 	await asyncio.sleep(0.1)
            while True:
                # print(await client.game_client.is_freecam())
                if not freecam_status:
                    try:
                        now_c = await client.in_battle()
                        was = getattr(client, "in_combat", False)
                        if now_c != was:
                            logger.info(f"[combat] {client.title}: in_battle {was} -> {now_c}")
                        client.in_combat = now_c
                        if now_c and not was:               # never starts Combat unless the user opted in
                            await _maybe_auto_start_combat(client)
                    except asyncio.CancelledError:
                        raise
                    except Exception as e:
                        # a read error must not kill the loop (Combat would stay "out of combat" forever)
                        client.in_combat = False
                        logger.debug(f"in_battle failed for {client.title}: {e!r}")
                await asyncio.sleep(0.1)

        await asyncio.gather(*[async_in_combat(p) for p in walker.clients])

    async def combat_loop():
        # One supervised worker per client. A failure never ends the loop silently: it is logged with its traceback
        # (throttled when it repeats) and the worker restarts after a short pause.
        def _battle(client):
            return SprintyCombat(client, StrCombatConfigProvider(client.combat_config), True)

        def async_combat(client: Client):
            return supervise_combat(client, lambda c: c in _targets("combat"), lambda: freecam_status, _battle)

        await asyncio.gather(*[async_combat(p) for p in walker.clients])

    async def dialogue_loop():
        # auto advances dialogue for every client, individually and concurrently
        async def async_dialogue(client: Client):
            while True:
                if not freecam_status and client in _targets("dialogue") and not await runner_paused(client):
                    if await is_visible_by_path(client, advance_dialog_path):
                        if (
                            await is_visible_by_path(client, decline_quest_path)
                            and not (side_quest_status and client in _targets("side_quests"))
                        ):
                            await client.send_key(key=Keycode.ESC)
                            await asyncio.sleep(0.1)
                            await client.send_key(key=Keycode.ESC)
                        else:
                            await client.send_key(key=Keycode.SPACEBAR)
                await asyncio.sleep(0.1)

        await asyncio.gather(*[async_dialogue(p) for p in walker.clients])

    # logger.catch()
    async def questing_loop():
        # Auto questing on a per client basis.
        async def async_questing(client: Client):
            client.character_level = await client.stats.reference_level()

            while True:
                await asyncio.sleep(1)

                if await runner_paused(client):              # v1.2.2: Crown Shop open: wait, never click in a loop
                    continue
                if client in _targets("questing") and questing_status:
                    if questing_leader_pid is not None and len(_targets("questing")) > 1:
                        if client.process_id == questing_leader_pid:
                            # if follow leader is off, quest on all clients, passing through only the leader
                            logger.debug(
                                f"Client {client.title} - Handling questing for all clients."
                            )
                            questing = Quester(
                                client, _targets("questing"), questing_leader_pid
                            )
                            await questing.auto_quest_leader(
                                questing_friend_tp,
                                gear_switching_in_solo_zones,
                                hitter_client,
                                ignore_pet_level_up,
                                only_play_dance_game,
                            )
                    else:
                        # if follow leader is off, quest on all clients, passing through only the leader
                        logger.debug(f"Client {client.title} - Handling questing.")
                        questing = Quester(client, _targets("questing"), None)
                        await questing.auto_quest(
                            ignore_pet_level_up, only_play_dance_game
                        )

        await asyncio.gather(*[async_questing(p) for p in walker.clients])

    async def anti_afk_questing_loop():
        async def async_afk_questing(client: Client):
            while True:
                global questing_task

                await asyncio.sleep(0.1)
                if not freecam_status:
                    client_xyz = await client.body.position()
                    await asyncio.sleep(120)
                    client_xyz_2 = await client.body.position()
                    distance_moved = calc_Distance(client_xyz, client_xyz_2)
                    if (
                        distance_moved < 5.0
                        and not await client.in_battle()
                        and not client.feeding_pet_status
                        and not client.entity_detect_combat_status
                    ):
                        # During questing, one or more clients may be waiting outside while the others are completing a solo zone quest - we do not want to restart in these cases
                        client_in_solo_zone = False
                        for p in walker.clients:
                            if p.in_solo_zone:
                                client_in_solo_zone = True

                        # restart questing
                        if (
                            questing_task is not None
                            and not questing_task.cancelled()
                            and not client_in_solo_zone
                        ):
                            logger.debug(
                                f"Questing appears to have halted - restarting."
                            )
                            questing_task.cancel()
                            _release_mouseless("questing stopped")
                            questing_task = None
                            await asyncio.sleep(1.0)

                            if questing_task is None:
                                questing_task = asyncio.create_task(
                                    try_task_coro(questing_loop, walker.clients, True)
                                )

        await asyncio.gather(*[async_afk_questing(p) for p in walker.clients])

    # logger.catch()
    async def auto_pet_loop():
        # Auto questing on a per client basis.
        async def async_auto_pet(client: Client):
            while True:
                await asyncio.sleep(1)

                if client in _targets("auto_pet") and auto_pet_status:
                    await nomnom(
                        client,
                        ignore_pet_level_up=ignore_pet_level_up,
                        only_play_dance_game=only_play_dance_game,
                    )

        await asyncio.gather(*[async_auto_pet(p) for p in walker.clients])

    async def nearest_duel_circle_distance_and_xyz(sprinter: SprintyClient):
        min_distance = None
        circle_xyz = None

        try:
            entities = await sprinter.get_base_entity_list()
        except ValueError:
            return None, None

        for entity in entities:
            try:
                entity_name = await entity.object_name()
            except erebus_core.MemoryReadError:
                entity_name = ""

            if entity_name == "Duel Circle":
                entity_pos = await entity.location()
                distance = calc_Distance(
                    entity_pos, await sprinter.client.body.position()
                )

                if min_distance is None:
                    min_distance = distance
                    circle_xyz = entity_pos
                elif distance < min_distance:
                    min_distance = distance
                    circle_xyz = entity_pos
                # print('distance to duel circle: ', distance)

        return min_distance, circle_xyz

    async def is_duel_circle_joinable(p: Client):
        sprinter = SprintyClient(p)
        await asyncio.sleep(7)

        distance, duel_circle_xyz = await nearest_duel_circle_distance_and_xyz(sprinter)
        # if after 7 seconds we are not in a battle position, we either teleported while invincible or teleported to a non-joinable fight
        if distance is not None:
            if not (590 < distance < 610):
                logger.debug(
                    "Bad teleport.  Returning " + p.title + " to safe location."
                )
                if p.original_location_before_combat is not None:
                    await p.teleport(p.original_location_before_combat)
                    p.original_location_before_combat = None
                else:
                    position = await p.body.position()
                    await p.teleport(XYZ(position.x, position.y, position.z - 350))

                p.entity_detect_combat_status = False

                return False

            return True
        else:
            return False

    async def entity_detect_combat_loop():
        async def detect_combat(p: Client):
            # Never dies: a read error on one client (or attrs not initialised yet) only restarts this client's loop.
            last_log = 0.0
            while True:
                try:
                    if not hasattr(p, "questing_status"):
                        await asyncio.sleep(0.5)      # _init_client_attrs has not run for this client yet
                        continue
                    await _detect_combat_inner(p)
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    if time.monotonic() - last_log > 30:
                        last_log = time.monotonic()
                        logger.warning(f"[entity_detect_combat] {getattr(p, 'title', '?')}: {type(e).__name__}: {e} (restarting)")
                    await asyncio.sleep(2)

        async def _detect_combat_inner(p: Client):
            global original_client_locations
            sprinter = SprintyClient(p)

            other_clients = []
            for c in walker.clients:
                if c != p:
                    other_clients.append(c)

            safe_distance = 620
            while True:
                await asyncio.sleep(0.5)

                if getattr(p, "questing_status", False):
                    if p.just_entered_combat is not None:
                        # 5 seconds have passed since the client entered combat
                        if time.time() >= (p.just_entered_combat + 7):
                            # we are actually in combat
                            if await p.in_battle():
                                p.just_entered_combat = None
                            # if we aren't in combat after 7 seconds, something went wrong - duel circle is likely not joinable
                            else:
                                # client_being_helped is None when you are the client that is being helped
                                if p.client_being_helped is not None:
                                    is_circle_joinable = await is_duel_circle_joinable(
                                        p
                                    )
                                    # check_duel_circle_joinable = [asyncio.create_task(is_duel_circle_joinable(helper)) for helper in p.helper_clients]
                                    # done, pending = await asyncio.wait(check_duel_circle_joinable)
                                    #
                                    # is_circle_joinable = True
                                    # for d in done:
                                    # 	is_circle_joinable = d.result()

                                    if not is_circle_joinable:
                                        p.client_being_helped.duel_circle_joinable = (
                                            False
                                        )
                                        logger.debug(
                                            "Client "
                                            + p.client_being_helped.title
                                            + " - "
                                            + "Duel circle not joinable - teleports halted."
                                        )
                                        p.client_being_helped = None

                    if p.just_entered_combat is None:
                        if True:
                            (
                                distance,
                                duel_circle_xyz,
                            ) = await nearest_duel_circle_distance_and_xyz(sprinter)

                            if distance is None:
                                if p.entity_detect_combat_status:
                                    p.just_left_combat = True
                                else:
                                    p.entity_detect_combat_status = False

                            # When fully in combat (once running animation occurs and selection phase begins) clients in any battle order are ~600 away from the center of the duel circle
                            # extra leeway on this allows clients to teleport more quickly to ensure that they arrive before the selection phase even starts
                            elif distance < safe_distance:
                                p.entity_detect_combat_status = True

                                # original_client_locations = dict()
                                all_fighting_clients = [p]

                                # don't teleport clients to duel circles that are closed off, and don't teleport clients if they are in separate instances
                                if p.duel_circle_joinable and not p.in_solo_zone:
                                    p.helper_clients = []
                                    none_in_solo_zone = True
                                    all_already_in_battle = False
                                    for c in other_clients:
                                        client_is_hitter_client = False
                                        if hitter_client is not None:
                                            if _title_match(hitter_client, c):
                                                client_is_hitter_client = True
                                                all_already_in_battle = True
                                                for cl in walker.clients:
                                                    if not _title_match(hitter_client, cl):
                                                        if not cl.entity_detect_combat_status:
                                                            all_already_in_battle = (
                                                                False
                                                            )

                                                        if cl.in_solo_zone:
                                                            none_in_solo_zone = False

                                        # if we are the hitter client, we've confirmed that we are the last to teleport, and no one is in a solo zone, or we are not the hitter client, then we can teleport
                                        if (
                                            client_is_hitter_client
                                            and all_already_in_battle
                                            and none_in_solo_zone
                                        ) or not client_is_hitter_client:
                                            if (
                                                await is_free(c)
                                                and not c.entity_detect_combat_status
                                                and not c.invincible_combat_timer
                                                and c.just_entered_combat is None
                                            ):
                                                # player_distance = calc_Distance(await c.body.position(), await p.body.position())
                                                # print('player distance between [', c.title, '] and [', p.title, '] is: ', player_distance)

                                                if hitter_client is not None:
                                                    if (
                                                        all_already_in_battle
                                                        and _title_match(hitter_client, c)
                                                    ):
                                                        # slight delay to ensure hitter makes it to the circle last
                                                        await asyncio.sleep(1.0)

                                                if (
                                                    await c.zone_name()
                                                    == await p.zone_name()
                                                ):
                                                    if not c.entity_detect_combat_status:
                                                        c.entity_detect_combat_status = True
                                                        c.just_entered_combat = (
                                                            time.time()
                                                        )
                                                        c.original_location_before_combat = await c.body.position()
                                                        original_client_locations.update(
                                                            {
                                                                c.process_id: await c.body.position()
                                                            }
                                                        )
                                                        c.client_being_helped = p
                                                        if c not in p.helper_clients:
                                                            p.helper_clients.append(c)
                                                            all_fighting_clients.append(
                                                                c
                                                            )

                                                        logger.debug(
                                                            "Combat detected from client "
                                                            + p.title
                                                            + " - teleporting client "
                                                            + c.title
                                                        )
                                                        try:
                                                            await c.teleport(
                                                                duel_circle_xyz
                                                            )
                                                            # just_entered_combat = True
                                                        except ValueError:
                                                            c.just_entered_combat = None
                                                            pass
                                helper_clients = []

                            else:
                                if p.entity_detect_combat_status:
                                    p.just_left_combat = True
                                else:
                                    p.entity_detect_combat_status = False

                            if p.just_left_combat and await is_free(p):
                                p.just_left_combat = False
                                # collect wisps, up to a certain number
                                await collect_wisps_with_limit(p, limit=2)
                                await asyncio.sleep(0.3)

                                # return helper clients to their previous safe location
                                if p.process_id in original_client_locations:
                                    logger.debug(
                                        "Client "
                                        + p.title
                                        + " - "
                                        + "Returning to safe location. "
                                    )

                                    try:
                                        await p.teleport(
                                            original_client_locations.get(p.process_id)
                                        )
                                        original_client_locations.pop(p.process_id)
                                    except ValueError:
                                        print(traceback.print_exc())
                                        p.original_location_before_combat = None

                                # just_left_combat = False

                                # Mark wizard as invincible, as clients can get stuck standing in the middle of another client's battle circle due to teleporting while invincibile
                                logger.debug(
                                    "Client "
                                    + p.title
                                    + " - "
                                    + "Battle teleports off while invulnerable"
                                )
                                p.invincible_combat_timer = True
                                p.entity_detect_combat_status = False
                                p.duel_circle_joinable = True
                                p.client_being_helped = None
                                # p.just_entered_combat = None

                                # Timer seems to be about 6.5 seconds to become draggable again
                                await asyncio.sleep(6.5)
                                logger.debug(
                                    "Client "
                                    + p.title
                                    + " - "
                                    + "Battle teleports re-enabled"
                                )
                                p.invincible_combat_timer = False

        await asyncio.gather(*[detect_combat(p) for p in walker.clients])

    async def sigil_loop():
        # Auto sigil on a per client basis.
        async def async_sigil(client: Client):
            while True:
                await asyncio.sleep(1)
                if (
                    client in _targets("sigil")
                    and client.sigil_status
                    and not freecam_status
                    and not await runner_paused(client)
                ):
                    sigil = Sigil(client, _targets("sigil"), sigil_leader_pid)
                    await sigil.wait_for_sigil()

        await asyncio.gather(*[async_sigil(p) for p in walker.clients])

    async def anti_afk_loop():
        # anti AFK implementation on a per client basis.
        if not anti_afk_status:
            return

        async def async_anti_afk(client: Client):
            # await client.root_window.debug_print_ui_tree()
            # print(await client.body.position())
            while True:
                global questing_task

                await asyncio.sleep(0.1)
                if not freecam_status:
                    client_xyz = await client.body.position()
                    await asyncio.sleep(350)
                    client_xyz_2 = await client.body.position()
                    distance_moved = calc_Distance(client_xyz, client_xyz_2)
                    if (
                        distance_moved < 5.0
                        and not await client.in_battle()
                        and not client.feeding_pet_status
                        and not client.entity_detect_combat_status
                        and not sigil_status
                    ):
                        logger.debug(
                            f"Client {client.title} - AFK client detected, moving slightly."
                        )
                        await client.send_key(key=Keycode.A)
                        await asyncio.sleep(0.1)
                        await client.send_key(key=Keycode.D)

        await asyncio.gather(*[async_anti_afk(p) for p in walker.clients])

    # Track which window handles were launched by us, mapped to account nickname
    launched_account_map: dict[int, str] = {}
    # Handles whose saved window/resolution/border config has been applied (at
    # launch, before hooks) — so we apply it exactly once even across hook retries.
    window_config_applied: set[int] = set()
    initial_setup_complete = False
    # Handles explicitly released via UnhookClient — skip in continuous detection
    released_handles: set[int] = set()
    # Handles currently mid-hook (activate_hooks in progress)
    _hooking_in_progress: set[int] = set()
    # Handle -> the in-flight task waiting for that client's hooks to come ready.
    # Each vault-launched client hooks in its OWN task so one still sitting at
    # character select (player_struct not written yet) can't block the detection
    # loop or the other clients' hooking. Cancelled if its window closes first.
    _hooking_tasks: dict[int, "asyncio.Task"] = {}
    # Nickname -> pre-spawn launch stage ("verifying"/"patching"/"launching") for the
    # client-manager placeholder rows shown before a window handle exists. Owned by the
    # main loop; auto-cleared once the account's client hooks (its walker.Client appears).
    launching_status: dict[str, str] = {}

    def _mask_uid(uid) -> str:
        s = str(uid)
        return "****" if len(s) <= 4 else "*" * (len(s) - 4) + s[-4:]

    def _kill_process_by_handle(handle):
        """Terminate the OS process behind a window handle."""
        try:
            pid = utils.get_pid_from_handle(handle)
            if pid:
                PROCESS_TERMINATE = 0x0001
                h_proc = ctypes.windll.kernel32.OpenProcess(
                    PROCESS_TERMINATE, False, pid
                )
                if h_proc:
                    ctypes.windll.kernel32.TerminateProcess(h_proc, 1)
                    ctypes.windll.kernel32.CloseHandle(h_proc)
        except Exception as e:
            logger.error(f"Failed to kill process for handle {handle}: {e}")

    def _build_hooked_clients_info():
        # Prune stale entries for handles whose windows no longer exist
        all_handles = set(get_all_wizard_handles())
        stale = [h for h in launched_account_map if h not in all_handles]
        for h in stale:
            nick = launched_account_map.pop(h)
            # A launched client whose window vanished before it hooked: clear its
            # pre-spawn placeholder so it doesn't spin forever.
            if nick:
                launching_status.pop(nick, None)
            _hooking_in_progress.discard(h)
            # Window closed before its wizard was selected: cancel the pending
            # hook-wait task so it doesn't spin reading a dead process forever.
            _pending_hook = _hooking_tasks.pop(h, None)
            if _pending_hook is not None and not _pending_hook.done():
                _pending_hook.cancel()
            window_config_applied.discard(h)
            client_resizing_manager.drop_keep_alive(h)

        hooked = []
        managed_accounts = set(launched_account_map.values())
        for c in walker.clients:
            nick = launched_account_map.get(c.window_handle)
            hooked.append(
                {"title": c.title, "handle": c.window_handle, "account_nick": nick,
                 "pid": c.process_id,
                 "label": client_registry.label(c.window_handle),
                 "character": (client_registry.get(c.window_handle).character
                               if client_registry.get(c.window_handle) else ""),
                 **_hook_info(c.window_handle)}
            )
            # Also detect accounts via player_gid for manually-hooked clients
            if not nick:
                gid = getattr(c, "player_gid", None)
                if gid:
                    vault_nick = wizlaunch.get_nickname_by_gid(gid)
                    if vault_nick:
                        managed_accounts.add(vault_nick)
        # Unmanaged = running wizard handles not currently managed
        managed = set(walker._managed_handles)
        unmanaged = sorted(all_handles - managed)
        # Drop launch placeholders whose account is now hooked (its window exists and
        # renders as a real/hooking row), so the pre-spawn row hands off seamlessly.
        hooked_nicks = {info["account_nick"] for info in hooked if info["account_nick"]}
        for n in list(launching_status):
            if n in hooked_nicks:
                launching_status.pop(n, None)
        return {
            "hooked": hooked,
            "unmanaged": unmanaged,
            "hook_failed": {
                e.hwnd: {"title": e.assigned_title, "pid": e.pid, "error": e.last_error}
                for e in client_registry.entries() if e.hook_state == "failed"
            },
            "managed_accounts": sorted(managed_accounts),
            "hooking": sorted(_hooking_in_progress),
            "launching": [{"nick": n, "status": s} for n, s in launching_status.items()],
        }

    def _hook_info(handle):
        e = client_registry.get(handle)
        return {"hook_state": e.hook_state if e else "unknown",
                "hook_error": e.last_error if e else ""}

    def _send_hooked_clients_update():
        gui_send_queue.put(
            shadowgui.GUICommand(
                shadowgui.GUICommandType.UpdateHookedClients,
                _build_hooked_clients_info(),
            )
        )

    async def _init_client_attrs(client):
        """Initialize all per-client attributes. Called once per client after hooking."""
        await speed_state.capture(client)
        client.combat_status = False
        client.questing_status = False
        client.sigil_status = False
        client.auto_pet_status = False
        client.feeding_pet_status = False
        client.use_team_up = use_team_up
        client.dance_hook_status = False
        client.entity_detect_combat_status = False
        client.invincible_combat_timer = False
        client.just_entered_combat = None
        client.just_left_combat = False
        client.helper_clients = []
        client.client_being_helped = None
        client.original_location_before_combat = None
        client.duel_circle_joinable = True
        client.in_solo_zone = False
        client.wizard_name = None
        client.character_level = await client.stats.reference_level()
        client.discard_duplicate_cards = discard_duplicate_cards
        client.kill_minions_first = kill_minions_first
        client.automatic_team_based_combat = automatic_team_based_combat
        client.latest_drops = ""
        client.combat_config = default_config
        client.use_potions = use_potions
        client.buy_potions = buy_potions
        client.client_to_follow = client_to_follow

        # Resolve vault nickname via account-level user_id
        try:
            uid = await client.game_client.user_id()
            logger.debug(
                f"[GID] _init_client_attrs '{client.title}': user_id={_mask_uid(uid)}"
            )
            if uid and uid != 0:
                client.player_gid = uid
                vault_nick = wizlaunch.get_nickname_by_gid(uid)
                if vault_nick and client.window_handle not in launched_account_map:
                    launched_account_map[client.window_handle] = vault_nick
                nick = launched_account_map.get(client.window_handle)
                if nick:
                    wizlaunch.update_player_gid(nick, uid)
                    logger.debug(
                        f"[GID] Saved user_id {_mask_uid(uid)} for vault account '{nick}'"
                    )
            else:
                client.player_gid = None
                logger.debug(
                    f"[GID] _init_client_attrs '{client.title}': user_id is 0, deferring"
                )
        except Exception as e:
            client.player_gid = None
            logger.debug(f"[GID] _init_client_attrs '{client.title}': exception {e}")

        # Set follower/leader statuses for auto questing/sigil
        if client_to_follow and _title_match(client_to_follow, client):
            global sigil_leader_pid
            sigil_leader_pid = client.process_id
        if client_to_boost and _title_match(client_to_boost, client):
            global questing_leader_pid
            questing_leader_pid = client.process_id

    async def _auto_hook_client(nc, handle):
        """Wait for a vault-launched client's hooks to come ready, then finish
        registering it. Runs as its own task (one per client) so a client still
        at character select — whose player_struct isn't written until a wizard is
        selected — doesn't block the detection loop or the other clients' hooking.
        It completes whenever THIS client's wizard is selected, however long that
        takes; only a closed window (task cancellation) or a real error aborts it."""
        try:
            try:
                await nc.activate_hooks(wait_for_ready=False)      # install only; never blocks the other clients
            except erebus_core.errors.HookAlreadyActivated:
                pass
            attempt = 0
            while True:                                            # bounded waits + clean retry (read only)
                attempt += 1
                try:
                    await nc.hook_handler.wait_hooks_ready(timeout=AUTO_HOOK_ATTEMPT_TIMEOUT)
                    break
                except TimeoutError as e:
                    logger.info(f"[hook] '{nc.title}' still not in game ({e}); retry {attempt} "
                                f"(client probably at character select)")
            await _init_client_attrs(nc)
            client_registry.hook_ok(handle)
            nick = launched_account_map.get(handle)
            logger.info(f"Auto-hooked vault-launched client '{nc.title}' ({nick}).")
            _restart_always_on_tasks()
            _restart_active_toggle_tasks()
        except asyncio.CancelledError:
            # Window closed before its wizard was selected — roll back registration
            # so the handle is clean (re-detected fresh if the window reappears).
            if handle in walker._managed_handles:
                walker._managed_handles.remove(handle)
            if nc in walker.clients:
                walker.clients.remove(nc)
            try:                                                   # leave no patched memory behind (no-op if the process is gone)
                await asyncio.shield(nc.close())
            except BaseException as e:
                logger.debug(f"[hook] cleanup of '{getattr(nc, 'title', '?')}' skipped: {e!r}")
            raise
        except Exception as e:
            will_retry = client_registry.hook_failed_attempt(handle, str(e))
            if will_retry:
                _ent = client_registry.get(handle)
                logger.warning(
                    f"Auto-hook failed for handle {handle} (attempt {_ent.attempts}/"
                    f"{HOOK_MAX_ATTEMPTS}), retrying with backoff: {e}"
                )
            # (the final failure is logged once by the registry)
            with contextlib.suppress(Exception):
                await nc.close()   # restore autobot/partial hooks so a retry can re-scan
            # Unmanage it; the detection loop retries only when the backoff allows.
            if handle in walker._managed_handles:
                walker._managed_handles.remove(handle)
            if nc in walker.clients:
                walker.clients.remove(nc)
        finally:
            _hooking_in_progress.discard(handle)
            _hooking_tasks.pop(handle, None)
            _send_hooked_clients_update()

    async def handle_gui():

        async def handle_coord_error(error: erebus_core.errors.MemoryReadError):
            if await is_visible_by_path(foreground_client, play_button_path):
                return
            if await foreground_client.is_loading():
                return
            if await foreground_client.zone_name() is None:
                return
            raise erebus_core.errors.MemoryReadError(
                f"{error} (Occurred in zone: {current_zone})"
            ) from error

        async def _highlight_entity_loop(client, entity_info):
            """Continuously update the highlight overlay at an entity's projected screen position."""
            ex, ey, ez, entity_height = entity_info
            half_w = entity_height * 0.3  # approximate half-width in world units
            try:
                while True:
                    try:
                        cam = await get_camera_state(client)
                        if cam is not None:
                            # Project feet and head to get screen-space bounding rect
                            feet = project_point(cam, ex, ey, ez)
                            head = project_point(cam, ex, ey, ez + entity_height)
                            if feet is not None and head is not None:
                                # Project a point offset to the right in world space for width
                                rx = cam["right_x"]
                                ry = cam["right_y"]
                                center_mid = project_point(
                                    cam, ex, ey, ez + entity_height * 0.5
                                )
                                side = project_point(
                                    cam,
                                    ex + rx * half_w,
                                    ey + ry * half_w,
                                    ez + entity_height * 0.5,
                                )
                                if center_mid is not None and side is not None:
                                    screen_hw = abs(side[0] - center_mid[0])
                                else:
                                    # Fallback: width proportional to height
                                    screen_hw = abs(head[1] - feet[1]) * 0.3
                                screen_hw = max(screen_hw, 10)  # minimum width
                                x1 = (
                                    int(center_mid[0] - screen_hw)
                                    if center_mid
                                    else int(feet[0] - screen_hw)
                                )
                                x2 = (
                                    int(center_mid[0] + screen_hw)
                                    if center_mid
                                    else int(feet[0] + screen_hw)
                                )
                                y1 = min(head[1], feet[1])
                                y2 = max(head[1], feet[1])
                                gui_send_queue.put(
                                    shadowgui.GUICommand(
                                        shadowgui.GUICommandType.UpdateHighlightBox,
                                        (client.window_handle, x1, y1, x2, y2),
                                    )
                                )
                            elif feet is not None:
                                # Head behind camera - just show small box at feet
                                gui_send_queue.put(
                                    shadowgui.GUICommand(
                                        shadowgui.GUICommandType.UpdateHighlightBox,
                                        (
                                            client.window_handle,
                                            feet[0] - 30,
                                            feet[1] - 60,
                                            feet[0] + 30,
                                            feet[1],
                                        ),
                                    )
                                )
                            else:
                                gui_send_queue.put(
                                    shadowgui.GUICommand(
                                        shadowgui.GUICommandType.UpdateHighlightBox,
                                        None,
                                    )
                                )
                        else:
                            gui_send_queue.put(
                                shadowgui.GUICommand(
                                    shadowgui.GUICommandType.UpdateHighlightBox, None
                                )
                            )
                    except erebus_core.errors.MemoryReadError:
                        pass
                    except Exception as e:
                        logger.debug(f"Highlight loop error: {e}")
                    await asyncio.sleep(0.033)
            except asyncio.CancelledError:
                gui_send_queue.put(
                    shadowgui.GUICommand(
                        shadowgui.GUICommandType.UpdateHighlightBox, None
                    )
                )
                return

        async def _highlight_ui_window_loop(client, name_path):
            """Continuously update the highlight overlay at a UI window's screen position."""
            try:
                while True:
                    try:
                        window = await get_window_from_path(
                            client.root_window, name_path
                        )
                        if window and window is not False:
                            rect = await window.scale_to_client()
                            gui_send_queue.put(
                                shadowgui.GUICommand(
                                    shadowgui.GUICommandType.UpdateHighlightBox,
                                    (
                                        client.window_handle,
                                        rect.x1,
                                        rect.y1,
                                        rect.x2,
                                        rect.y2,
                                    ),
                                )
                            )
                        else:
                            gui_send_queue.put(
                                shadowgui.GUICommand(
                                    shadowgui.GUICommandType.UpdateHighlightBox, None
                                )
                            )
                    except erebus_core.errors.MemoryReadError:
                        pass
                    except Exception as e:
                        logger.debug(f"UI highlight loop error: {e}")
                    await asyncio.sleep(0.033)
            except asyncio.CancelledError:
                gui_send_queue.put(
                    shadowgui.GUICommand(
                        shadowgui.GUICommandType.UpdateHighlightBox, None
                    )
                )
                return

        async def _entity_stream_loop(client):
            """Continuously fetch entity list and send to GUI, sorted by distance."""
            try:
                while True:
                    try:
                        sprinter = SprintyClient(client)
                        entities = await sprinter.get_base_entity_list()
                        player_pos = await client.body.position()
                        entity_data = []
                        for entity in entities:
                            entity_pos = await entity.location()
                            entity_name = await entity.object_name()
                            gid = await entity.global_id_full()
                            entity_height = 170.0
                            try:
                                body = await entity.actor_body()
                                if body is not None:
                                    h = await body.height()
                                    s = await body.scale()
                                    if h > 0:
                                        entity_height = h * s
                            except Exception:
                                pass
                            dx = entity_pos.x - player_pos.x
                            dy = entity_pos.y - player_pos.y
                            dz = entity_pos.z - player_pos.z
                            distance = (dx * dx + dy * dy + dz * dz) ** 0.5
                            display = f"{entity_name} (dist: {trunc(distance, 1)}) - XYZ({trunc(entity_pos.x, 3)}, {trunc(entity_pos.y, 3)}, {trunc(entity_pos.z, 3)})"
                            entity_data.append(
                                {
                                    "name": entity_name,
                                    "x": entity_pos.x,
                                    "y": entity_pos.y,
                                    "z": entity_pos.z,
                                    "height": entity_height,
                                    "gid": 0 if entity_name == "Player Object" else gid,
                                    "distance": distance,
                                    "display": display,
                                }
                            )
                        entity_data.sort(key=lambda e: e["distance"])
                        gui_send_queue.put(
                            shadowgui.GUICommand(
                                shadowgui.GUICommandType.UpdateEntityListData,
                                entity_data,
                            )
                        )
                    except erebus_core.errors.MemoryReadError:
                        pass
                    except Exception as e:
                        logger.debug(f"Entity stream error: {e}")
                    await asyncio.sleep(1.0)
            except asyncio.CancelledError:
                return

        # GUI is started on the main thread; queues are set up before main() runs
        global gui_send_queue
        global bot_task
        global flythrough_task
        global gui_thread
        global recv_queue
        global combat_task
        global dialogue_task
        global sigil_task
        global questing_task
        global speed_task
        global auto_pet_task
        global highlight_task
        global entity_stream_task
        global client_resizing, force_resize_border  # assigned in the settings-update handler below; read at line ~2299
        enemy_stats = []
        current_pos = None
        current_rotation = None

        # Pause/resume state for client disconnect resilience
        paused_task_names = None
        previous_client_count = None
        # Track total wizard handle count to detect when unmanaged clients appear/disappear
        last_known_handle_count = 0
        # Zone whose collision caches we've kicked off a background pre-warm for, so the
        # first teleport (after hooking or a zone change) isn't stuck building them.
        last_prewarm_zone = None

        while True:
            if walker.clients and foreground_client:
                try:
                    current_zone = await foreground_client.zone_name()
                    if current_zone and not await foreground_client.is_loading():
                        if current_zone != last_prewarm_zone:
                            # New zone (or first hook): build its collision/walkability caches
                            # in the background now, during the loading screen / idle time, so
                            # the first collision teleport there is instant. Fire-and-forget.
                            last_prewarm_zone = current_zone
                            asyncio.create_task(prewarm_zone(foreground_client, current_zone))
                        if await foreground_client.game_client.is_freecam():
                            camera = await foreground_client.game_client.free_camera_controller()
                            current_pos = await camera.position()
                            current_rotation: Orient = await camera.orientation()
                            current_pos.x = trunc(current_pos.x, 3)
                            current_pos.y = trunc(current_pos.y, 3)
                            current_pos.z = trunc(current_pos.z, 3)
                            current_rotation.yaw = trunc(current_rotation.yaw, 3)
                            current_rotation.pitch = trunc(current_rotation.pitch, 3)
                            current_rotation.roll = trunc(current_rotation.roll, 3)
                        else:
                            if parent := await foreground_client.client_object.parent():
                                if await parent.object_name() == "Player Object":
                                    children = await parent.children()
                                    for pet_object in children:
                                        current_pos = await pet_object.location()
                                        current_rotation = (
                                            await pet_object.orientation()
                                        )
                                else:
                                    current_pos: XYZ = (
                                        await foreground_client.body.position()
                                    )
                                    current_rotation: Orient = (
                                        await foreground_client.body.orientation()
                                    )
                                    current_pos.x = trunc(current_pos.x, 3)
                                    current_pos.y = trunc(current_pos.y, 3)
                                    current_pos.z = trunc(current_pos.z, 3)
                                    current_rotation.yaw = trunc(
                                        current_rotation.yaw, 3
                                    )
                                    current_rotation.pitch = trunc(
                                        current_rotation.pitch, 3
                                    )
                                    current_rotation.roll = trunc(
                                        current_rotation.roll, 3
                                    )
                    else:
                        current_pos: XYZ = XYZ(0, 0, 0)
                        current_rotation: Orient = Orient(0, 0, 0)

                    gui_send_queue.put(
                        shadowgui.GUICommand(
                            shadowgui.GUICommandType.UpdateWindow,
                            ("Title", f"Client: {foreground_client.title}"),
                        )
                    )
                    gui_send_queue.put(
                        shadowgui.GUICommand(
                            shadowgui.GUICommandType.UpdateWindow,
                            ("Zone", f"Zone: {current_zone}"),
                        )
                    )
                    gui_send_queue.put(
                        shadowgui.GUICommand(
                            shadowgui.GUICommandType.UpdateWindow,
                            (
                                "xyz",
                                f"Position (XYZ): {_fmt_triple((current_pos.x, current_pos.y, current_pos.z))}",
                            ),
                        )
                    )
                    gui_send_queue.put(
                        shadowgui.GUICommand(
                            shadowgui.GUICommandType.UpdateWindow,
                            (
                                "pry",
                                f"Orientation (PRY): {_fmt_triple((current_rotation.pitch, current_rotation.roll, current_rotation.yaw))}",
                            ),
                        )
                    )
                except Exception:
                    # Client process likely closed — remove dead clients, keep title gaps
                    count_before = len(walker.clients)
                    dead = walker.remove_dead_clients()
                    if dead:
                        # Clean up managed handles so get_new_clients() can detect relaunched clients
                        for c in dead:
                            if c.window_handle in walker._managed_handles:
                                walker._managed_handles.remove(c.window_handle)
                            launched_account_map.pop(c.window_handle, None)
                            _hooking_in_progress.discard(c.window_handle)
                            logger.info(f"Client '{c.title}' disconnected.")
                        _send_hooked_clients_update()

                        if services.runner.active:
                            logger.warning("Client disconnected: stopping the running bot (its client handles are stale).")
                            asyncio.create_task(services.runner.stop())

                        # Record which tasks were active, then cancel them all
                        active_tasks = set()
                        task_vars = {
                            "combat": combat_task,
                            "dialogue": dialogue_task,
                            "sigil": sigil_task,
                            "questing": questing_task,
                            "speed": speed_task,
                            "bot": bot_task,
                            "auto_pet": auto_pet_task,
                        }
                        for name, task in task_vars.items():
                            if task is not None and not task.cancelled():
                                active_tasks.add(name)
                                task.cancel()

                        if "combat" in active_tasks:
                            combat_task = None
                        if "dialogue" in active_tasks:
                            dialogue_task = None
                        if "sigil" in active_tasks:
                            sigil_task = None
                        if "questing" in active_tasks:
                            questing_task = None
                        if "speed" in active_tasks:
                            speed_task = None
                        if "bot" in active_tasks:
                            bot_task = None
                        if "auto_pet" in active_tasks:
                            auto_pet_task = None

                        # Reset per-client status flags on remaining alive clients
                        for c in walker.clients:
                            c.combat_status = False
                            c.sigil_status = False
                            c.questing_status = False
                            c.feeding_pet_status = False
                            c.entity_detect_combat_status = False

                        if active_tasks:
                            previous_client_count = count_before
                            paused_task_names = active_tasks
                            logger.info(
                                f"Client(s) disconnected. Bot tasks paused. Waiting for client count to be restored ({len(walker.clients)}/{previous_client_count})."
                            )
                            if "bot" in active_tasks:
                                logger.warning(
                                    "Bot script was interrupted and cannot be auto-resumed. Please restart it manually."
                                )

                        if not walker.clients:
                            gui_send_queue.put(
                                shadowgui.GUICommand(
                                    shadowgui.GUICommandType.UpdateWindow,
                                    ("Title", f"Client: None"),
                                )
                            )
                            gui_send_queue.put(
                                shadowgui.GUICommand(
                                    shadowgui.GUICommandType.UpdateWindow,
                                    ("Zone", f"Zone: "),
                                )
                            )
                            gui_send_queue.put(
                                shadowgui.GUICommand(
                                    shadowgui.GUICommandType.UpdateWindow,
                                    ("xyz", f"Position (XYZ): "),
                                )
                            )
                            gui_send_queue.put(
                                shadowgui.GUICommand(
                                    shadowgui.GUICommandType.UpdateWindow,
                                    ("pry", f"Orientation (PRY): "),
                                )
                            )
                    await asyncio.sleep(0.5)
            elif not walker.clients:
                await asyncio.sleep(0.1)

            # Retry user_id resolution for hooked clients that don't have one yet
            if initial_setup_complete and walker.clients:
                for c in walker.clients:
                    if getattr(c, "player_gid", None) is None:
                        try:
                            uid = await c.game_client.user_id()
                            if uid and uid != 0:
                                logger.debug(
                                    f"[GID] Retry resolved '{c.title}': user_id={_mask_uid(uid)}"
                                )
                                c.player_gid = uid
                                vault_nick = wizlaunch.get_nickname_by_gid(uid)
                                if (
                                    vault_nick
                                    and c.window_handle not in launched_account_map
                                ):
                                    launched_account_map[c.window_handle] = vault_nick
                                    _send_hooked_clients_update()
                                nick = launched_account_map.get(c.window_handle)
                                if nick:
                                    wizlaunch.update_player_gid(nick, uid)
                                    logger.debug(
                                        f"[GID] Retry saved user_id {_mask_uid(uid)} for '{nick}'"
                                    )
                                    _send_hooked_clients_update()
                            else:
                                logger.debug(
                                    f"[GID] Retry '{c.title}': user_id still 0"
                                )
                        except Exception as e:
                            logger.debug(f"[GID] Retry '{c.title}': exception {e}")

            # Continuous detection — only auto-hook vault-launched clients
            if initial_setup_complete and not paused_task_names:
                all_handles = set(get_all_wizard_handles())
                managed = set(walker._managed_handles)
                unmanaged = all_handles - managed - released_handles

                # Auto-hook any unmanaged handle that was launched via the vault (in
                # launch order). Register each synchronously (so titles/handles stay
                # consistent), then hand the blocking hook-wait to a per-client task —
                # a client still at character select no longer stalls the others or the
                # detection loop; each finishes whenever ITS wizard is selected.
                launch_order = [h for h in launched_account_map if h in unmanaged]
                if settings.get_setting("auto_attach"):
                    # Auto-reattach: any live, non-released client is picked up too
                    # (not only vault-launched ones), so a relaunched/reopened game
                    # re-hooks without touching the Launcher tab.
                    launch_order += sorted(unmanaged - set(launch_order))
                client_registry.assign_many(sorted(all_handles))
                for handle in launch_order:
                    if handle in _hooking_tasks:
                        continue  # already waiting on this handle's hooks
                    if not client_registry.may_try_hook(handle):
                        continue  # backing off, or gave up ("failed") until Retry/Hook
                    walker._managed_handles.append(handle)
                    nc = walker.client_cls(handle)
                    walker.clients.append(nc)
                    client_registry.assign(handle)
                    _hooking_in_progress.add(handle)
                    _send_hooked_clients_update()
                    # Apply the saved window/resolution/border config NOW (before
                    # activate_hooks / player select) — it needs no in-game camera.
                    # Gated on the client-resizing setting so the whole resolution/
                    # resize/window-hook subsystem is one optional switch. Once per
                    # handle; the camera frustum is corrected later by the tick loop
                    # when the camera exists. Off-thread so it never blocks detection.
                    _wc_nick = launched_account_map.get(handle)
                    if client_resizing and _wc_nick and handle not in window_config_applied:
                        window_config_applied.add(handle)
                        asyncio.create_task(
                            _apply_account_window_config(nc, handle, _wc_nick)
                        )
                    _hooking_tasks[handle] = asyncio.create_task(
                        _auto_hook_client(nc, handle)
                    )

                # Reflect external window open/close in the manager UI.
                current_handle_count = len(all_handles)
                if current_handle_count != last_known_handle_count:
                    last_known_handle_count = current_handle_count
                    _send_hooked_clients_update()

            # Poll for new clients when in paused state (waiting for reconnection)
            if paused_task_names and len(walker.clients) < previous_client_count:
                new_clients = walker.get_new_clients()
                if new_clients:
                    # Assign stable titles (registry keeps each window's index)
                    for nc in new_clients:
                        client_registry.assign(nc.window_handle)

                    # Hook new clients individually
                    for nc in new_clients:
                        _hooking_in_progress.add(nc.window_handle)
                        _send_hooked_clients_update()
                        try:
                            await nc.activate_hooks()
                            client_registry.hook_ok(nc.window_handle)
                        except erebus_core.errors.HookAlreadyActivated:
                            client_registry.hook_ok(nc.window_handle)
                            logger.debug(
                                f"Client '{nc.title}' already hooked, skipping."
                            )
                        except Exception as e:
                            client_registry.mark_failed(nc.window_handle, str(e))
                            logger.error(f"Failed to hook client '{nc.title}': {e}")
                        finally:
                            _hooking_in_progress.discard(nc.window_handle)
                        await _init_client_attrs(nc)
                        logger.info(f"New client '{nc.title}' hooked.")
                    _send_hooked_clients_update()

                    # Check if count restored
                    if len(walker.clients) >= previous_client_count:
                        # Re-enable tasks that were active before disconnect
                        resumable = paused_task_names - {"bot"}
                        for name in resumable:
                            if name == "combat":
                                if _combat_optin.COMBAT.enabled:     # only what the user had switched on resumes
                                    _start_combat("resume")
                            elif name == "dialogue":
                                dialogue_task = asyncio.create_task(
                                    try_task_coro(dialogue_loop, walker.clients, True)
                                )
                            elif name == "sigil":
                                for c in walker.clients:
                                    c.sigil_status = True
                                sigil_task = asyncio.create_task(
                                    try_task_coro(sigil_loop, walker.clients, True)
                                )
                            elif name == "questing":
                                for c in walker.clients:
                                    c.questing_status = True
                                questing_task = asyncio.create_task(
                                    try_task_coro(questing_loop, walker.clients, True)
                                )
                            elif name == "speed":
                                speed_task = asyncio.create_task(
                                    try_task_coro(speed_switching, walker.clients)
                                )
                            elif name == "auto_pet":
                                for c in walker.clients:
                                    c.feeding_pet_status = True
                                auto_pet_task = asyncio.create_task(
                                    try_task_coro(auto_pet_loop, walker.clients, True)
                                )

                        previous_client_count = None
                        paused_task_names = None
                        _restart_always_on_tasks()
                        logger.info("Client count restored. Resuming bot tasks.")

            # Stuff sent by the window
            try:
                # Eat as much as the queue gives us. We will be freed by exception
                while True:
                    com = recv_queue.get_nowait()
                    match com.com_type:
                        case shadowgui.GUICommandType.Close:
                            if len(walker.clients) != 0:
                                raise shadowgui.ToolClosedException
                            os._exit(
                                0
                            )  # "Fuck you, you're getting terminated homeboy" - Slack
                        case shadowgui.GUICommandType.AttemptedClose:
                            if not walker.clients:
                                os._exit(0)
                            raise shadowgui.ToolClosedException
                        case shadowgui.GUICommandType.ToggleOption:
                            if not walker.clients:
                                logger.info(
                                    "This GUI option requires hooks to be active, skipping."
                                )
                                continue
                            match com.data:
                                case GUIKeys.toggle_speedhack:
                                    await toggle_speed_hotkey()
                                case GUIKeys.toggle_combat:
                                    await toggle_combat_hotkey()
                                case GUIKeys.toggle_dialogue:
                                    await toggle_dialogue_hotkey()
                                case GUIKeys.toggle_sigil:
                                    await toggle_sigil_hotkey()
                                case GUIKeys.toggle_questing:
                                    await toggle_questing_hotkey()
                                case GUIKeys.toggle_auto_pet:
                                    await toggle_auto_pet_hotkey()
                                case GUIKeys.toggle_auto_potion:
                                    await toggle_auto_potion_hotkey()
                                case GUIKeys.toggle_drops:
                                    await toggle_drops_hotkey()
                                case GUIKeys.toggle_freecam:
                                    # own task: a slow freecam switch must not freeze the GUI-command loop (close, other toggles)
                                    _t = asyncio.create_task(toggle_freecam_hotkey(source="gui"))
                                    _bg_tasks.add(_t)
                                    _t.add_done_callback(_bg_tasks.discard)
                                # case 'Side Quests':
                                # 	await toggle_side_quests()
                                case GUIKeys.toggle_camera_collision:
                                    if foreground_client:
                                        camera: ElasticCameraController = await foreground_client.game_client.elastic_camera_controller()
                                        collision_status = (
                                            await camera.check_collisions()
                                        )
                                        collision_status ^= True
                                        logger.debug(
                                            f"Camera Collisions {bool_to_string(collision_status)}"
                                        )
                                        await camera.write_check_collisions(
                                            collision_status
                                        )
                                case GUIKeys.toggle_show_expanded_logs:
                                    gui_send_queue.put(
                                        shadowgui.GUICommand(
                                            shadowgui.GUICommandType.UpdateConsole
                                        )
                                    )
                                case _:
                                    logger.debug(f"Unknown window toggle: {com.data}")
                        case shadowgui.GUICommandType.Copy:
                            if not walker.clients and com.data != GUIKeys.copy_logs:
                                logger.info(
                                    "This GUI option requires hooks to be active, skipping."
                                )
                                continue
                            match com.data:
                                case GUIKeys.copy_zone:
                                    logger.debug("Copied Zone")
                                    pyperclip.copy(current_zone)
                                case GUIKeys.copy_position:
                                    logger.debug("Copied Position")
                                    pyperclip.copy(
                                        f"XYZ({current_pos.x}, {current_pos.y}, {current_pos.z})"
                                    )
                                case GUIKeys.copy_rotation:
                                    logger.debug("Copied Rotation")
                                    pyperclip.copy(
                                        f"Orient({current_rotation.pitch}, {current_rotation.roll}, {current_rotation.yaw})"
                                    )
                                case GUIKeys.copy_entity_list:
                                    if foreground_client:
                                        logger.debug("Opening Entity List")
                                        gui_send_queue.put(
                                            shadowgui.GUICommand(
                                                shadowgui.GUICommandType.ShowEntityListPopup
                                            )
                                        )
                                case GUIKeys.copy_camera_position:
                                    if foreground_client:
                                        camera = await foreground_client.game_client.selected_camera_controller()
                                        camera_pos = await camera.position()
                                        logger.debug("Copied Selected Camera Position")
                                        pyperclip.copy(
                                            f"XYZ({camera_pos.x}, {camera_pos.y}, {camera_pos.z})"
                                        )
                                case GUIKeys.copy_camera_rotation:
                                    if foreground_client:
                                        camera = await foreground_client.game_client.selected_camera_controller()
                                        (
                                            camera_pitch,
                                            camera_roll,
                                            camera_yaw,
                                        ) = await camera.orientation()
                                        logger.debug("Copied Camera Rotations")
                                        pyperclip.copy(
                                            f"Orient({camera_pitch}, {camera_roll}, {camera_pitch})"
                                        )
                                case GUIKeys.copy_ui_tree:
                                    if foreground_client:
                                        foreground: Client = foreground_client
                                        ui_tree = ""
                                        ui_tree_texts = {}
                                        ui_tree_windows = []

                                        async def collect_node(
                                            window: Window,
                                            depth: int = 0,
                                            depth_symbol: str = "-",
                                        ):
                                            (
                                                name,
                                                type_name,
                                                children,
                                            ) = await asyncio.gather(
                                                window.name(),
                                                window.maybe_read_type_name(),
                                                utils.wait_for_non_error(
                                                    window.children
                                                ),
                                            )
                                            line = f"{depth_symbol * depth} [{name}] {type_name}"
                                            child_results = await asyncio.gather(
                                                *(
                                                    collect_node(c, depth + 1)
                                                    for c in children
                                                )
                                            )
                                            return [(line, window)] + [
                                                entry
                                                for sub in child_results
                                                for entry in sub
                                            ]

                                        ui_tree_windows = await collect_node(
                                            foreground.root_window
                                        )
                                        ui_tree = (
                                            "\n".join(
                                                line for line, _ in ui_tree_windows
                                            )
                                            + "\n"
                                        )

                                        async def _safe_text(line, window):
                                            try:
                                                text = await window.maybe_text()
                                                if text:
                                                    ui_tree_texts[line] = text
                                            except Exception:
                                                pass

                                        await asyncio.gather(
                                            *(
                                                _safe_text(l, w)
                                                for l, w in ui_tree_windows
                                            )
                                        )
                                        logger.debug(
                                            f"Copied UI Tree for client {foreground.title}"
                                        )
                                        pyperclip.copy(ui_tree)
                                        # with open('ui_tree.txt', 'w') as f:
                                        # 	f.write(ui_tree)
                                        if ui_tree:
                                            logger.success("Available UI Paths:")
                                            gui_send_queue.put(
                                                shadowgui.GUICommand(
                                                    shadowgui.GUICommandType.ShowUITreePopup,
                                                    (ui_tree, ui_tree_texts),
                                                )
                                            )
                                        else:
                                            logger.error(
                                                "Failed to load UI tree. Please try again."
                                            )
                                case GUIKeys.copy_stats:
                                    if enemy_stats:
                                        logger.debug("Copied Stats")
                                        pyperclip.copy("\n".join(enemy_stats))
                                    else:
                                        logger.info(
                                            "No stats are loaded. Select an enemy index corresponding to its position on the duel circle, then click the copy button."
                                        )

                                case GUIKeys.copy_logs:
                                    gui_send_queue.put(
                                        shadowgui.GUICommand(
                                            shadowgui.GUICommandType.CopyConsole, None
                                        )
                                    )
                                case _:
                                    logger.debug(f"Unknown copy value: {com.data}")
                        case shadowgui.GUICommandType.Teleport:
                            if not walker.clients:
                                logger.info(
                                    "This GUI option requires hooks to be active, skipping."
                                )
                                continue
                            match com.data:
                                case GUIKeys.hotkey_quest_tp:
                                    await navmap_teleport_hotkey()
                                case GUIKeys.mass_hotkey_mass_tp:
                                    await mass_navmap_teleport_hotkey()
                                case GUIKeys.hotkey_freecam_tp:
                                    await tp_to_freecam_hotkey()
                                case _:
                                    logger.debug(f"Unknown teleport type: {com.data}")
                        case shadowgui.GUICommandType.CustomTeleport:
                            if not walker.clients:
                                logger.info(
                                    "This GUI option requires hooks to be active, skipping."
                                )
                                continue
                            if foreground_client:
                                x_input = param_input(com.data["X"], current_pos.x)
                                y_input = param_input(com.data["Y"], current_pos.y)
                                z_input = param_input(com.data["Z"], current_pos.z)
                                yaw_input = param_input(
                                    com.data["Yaw"], current_rotation.yaw
                                )
                                custom_xyz = XYZ(x=x_input, y=y_input, z=z_input)
                                logger.debug(
                                    f"Teleporting client {foreground_client.title} to {custom_xyz}, yaw= {yaw_input}"
                                )
                                await foreground_client.teleport(custom_xyz)
                                await foreground_client.body.write_yaw(yaw_input)
                        case shadowgui.GUICommandType.EntityTeleport:
                            if not walker.clients:
                                logger.info(
                                    "This GUI option requires hooks to be active, skipping."
                                )
                                continue
                            if foreground_client:
                                sprinter = SprintyClient(foreground_client)
                                gid_str = (
                                    com.data.get("gid", "")
                                    if isinstance(com.data, dict)
                                    else ""
                                )
                                name_str = (
                                    com.data.get("name", "")
                                    if isinstance(com.data, dict)
                                    else str(com.data)
                                )
                                target_entity = None
                                if gid_str:
                                    try:
                                        target_gid = int(gid_str)
                                        entities = await sprinter.get_base_entity_list()
                                        for entity in entities:
                                            if (
                                                await entity.global_id_full()
                                                == target_gid
                                            ):
                                                target_entity = entity
                                                break
                                    except (ValueError, TypeError):
                                        logger.error(f"Invalid GID: {gid_str}")
                                if target_entity is None and name_str:
                                    entities = await sprinter.get_base_entities_with_vague_name(
                                        name_str
                                    )
                                    if entities:
                                        target_entity = (
                                            await sprinter.find_closest_of_entities(
                                                entities
                                            )
                                        )
                                if target_entity:
                                    entity_pos = await target_entity.location()
                                    await foreground_client.teleport(entity_pos)
                        case shadowgui.GUICommandType.SelectEnemy:
                            if not walker.clients:
                                gui_send_queue.put(
                                    shadowgui.GUICommand(
                                        shadowgui.GUICommandType.UpdateWindowValues,
                                        ("EnemyInput", []),
                                    )
                                )
                                gui_send_queue.put(
                                    shadowgui.GUICommand(
                                        shadowgui.GUICommandType.UpdateWindowValues,
                                        ("AllyInput", []),
                                    )
                                )
                                continue
                            t = _stats_holder["task"]
                            if t is None or t.done():           # single flight: the page polls, never queue them up
                                _stats_holder["task"] = asyncio.create_task(_serve_stats_guarded(com.data))
                        case shadowgui.GUICommandType.XYZSync:
                            if not walker.clients:
                                logger.info(
                                    "This GUI option requires hooks to be active, skipping."
                                )
                                continue
                            await xyz_sync_hotkey()
                        case shadowgui.GUICommandType.XPress:
                            if not walker.clients:
                                logger.info(
                                    "This GUI option requires hooks to be active, skipping."
                                )
                                continue
                            await x_press_hotkey()
                        case shadowgui.GUICommandType.FriendTeleport:
                            if not walker.clients:
                                logger.info(
                                    "This GUI option requires hooks to be active, skipping."
                                )
                                continue
                            await friend_teleport_sync_hotkey()
                        case shadowgui.GUICommandType.ToggleDialogueSideQuests:
                            if not walker.clients:
                                logger.info(
                                    "This GUI option requires hooks to be active, skipping."
                                )
                                continue
                            await toggle_dialogue_side_quests_hotkey()
                        case shadowgui.GUICommandType.RebindHotkey:
                            action_id, new_key, new_mods = com.data
                            # Remove old binding from listener if active
                            old_binding = _active_bindings.get(action_id)
                            if old_binding:
                                old_mods = ModifierKeys.NOREPEAT
                                for m in old_binding.get("modifiers", []):
                                    old_mods |= ModifierKeys[m]
                                try:
                                    if action_id in _typing_poller:
                                        _typing_poller.remove(action_id)
                                    else:
                                        await listener.remove_hotkey(
                                            Keycode[old_binding["key"]], modifiers=old_mods
                                        )
                                except Exception:
                                    pass
                                del _active_bindings[action_id]
                            # Register new binding
                            if new_key:
                                callback = _make_hotkey_callback(action_id)
                                if hotkey_status:
                                    mods = ModifierKeys.NOREPEAT
                                    for m in new_mods:
                                        mods |= ModifierKeys[m]
                                    try:
                                        _nb = {"key": new_key, "modifiers": new_mods}
                                        if hotkey_bindings.is_typing_key(_nb):
                                            _typing_poller.add(action_id, _nb, callback)
                                            _typing_poller.start()
                                        else:
                                            await listener.add_hotkey(
                                                Keycode[new_key], callback, modifiers=mods
                                            )
                                        _active_bindings[action_id] = _nb
                                    except Exception as e:
                                        logger.debug(
                                            f"Failed to register rebound hotkey for {action_id}: {e}"
                                        )
                            else:
                                pass  # settings already cleared by GUI side
                            logger.debug(
                                f"Hotkey rebound: {action_id} -> {new_key} {new_mods}"
                            )
                        case shadowgui.GUICommandType.AnchorCam:
                            if not walker.clients:
                                logger.info(
                                    "This GUI option requires hooks to be active, skipping."
                                )
                                continue
                            if foreground_client:
                                if freecam_status:
                                    await toggle_freecam_hotkey()
                                camera = await foreground_client.game_client.elastic_camera_controller()
                                sprinter = SprintyClient(foreground_client)
                                gid_str = (
                                    com.data.get("gid", "")
                                    if isinstance(com.data, dict)
                                    else ""
                                )
                                name_str = (
                                    com.data.get("name", "")
                                    if isinstance(com.data, dict)
                                    else str(com.data)
                                )
                                target_entity = None
                                if gid_str:
                                    try:
                                        target_gid = int(gid_str)
                                        entities = await sprinter.get_base_entity_list()
                                        for entity in entities:
                                            if (
                                                await entity.global_id_full()
                                                == target_gid
                                            ):
                                                target_entity = entity
                                                break
                                    except (ValueError, TypeError):
                                        logger.error(f"Invalid GID: {gid_str}")
                                if target_entity is None and name_str:
                                    entities = await sprinter.get_base_entities_with_vague_name(
                                        name_str
                                    )
                                    if entities:
                                        target_entity = (
                                            await sprinter.find_closest_of_entities(
                                                entities
                                            )
                                        )
                                if target_entity:
                                    entity_name = await target_entity.object_name()
                                    logger.debug(
                                        f"Anchoring camera to entity {entity_name}"
                                    )
                                    await camera.write_attached_client_object(
                                        target_entity
                                    )
                        # case shadowgui.GUICommandType.SetPetWorld:
                        # 	if (com.data[1] is None):
                        # 		logger.debug('Invalid pet world selected!')
                        # 	else:
                        # 		logger.debug(f'Setting Auto Pet World to {com.data[1]}')
                        # 		assign_pet_level(com.data[1])
                        case shadowgui.GUICommandType.SetCamPosition:
                            if not walker.clients:
                                logger.info(
                                    "This GUI option requires hooks to be active, skipping."
                                )
                                continue
                            if foreground_client:
                                if not freecam_status:
                                    await toggle_freecam_hotkey()
                                camera: DynamicCameraController = await foreground_client.game_client.selected_camera_controller()
                                camera_pos: XYZ = await camera.position()
                                (
                                    camera_pitch,
                                    camera_roll,
                                    camera_yaw,
                                ) = await camera.orientation()
                                x_input = param_input(com.data["X"], camera_pos.x)
                                y_input = param_input(com.data["Y"], camera_pos.y)
                                z_input = param_input(com.data["Z"], camera_pos.z)
                                yaw_input = param_input(com.data["Yaw"], camera_yaw)
                                roll_input = param_input(com.data["Roll"], camera_roll)
                                pitch_input = param_input(
                                    com.data["Pitch"], camera_pitch
                                )
                                input_pos = XYZ(x_input, y_input, z_input)
                                logger.debug(
                                    f"Teleporting Camera to {input_pos}, yaw={yaw_input}, roll={roll_input}, pitch={pitch_input}"
                                )
                                await camera.write_position(input_pos)
                                await camera.update_orientation(
                                    Orient(pitch_input, roll_input, yaw_input)
                                )
                        case shadowgui.GUICommandType.SetCamDistance:
                            if not walker.clients:
                                logger.info(
                                    "This GUI option requires hooks to be active, skipping."
                                )
                                continue
                            if foreground_client:
                                camera = await foreground_client.game_client.elastic_camera_controller()
                                current_zoom = await camera.distance()
                                current_min = await camera.min_distance()
                                current_max = await camera.max_distance()
                                distance_input = param_input(
                                    com.data["Distance"], current_zoom
                                )
                                min_input = param_input(com.data["Min"], current_min)
                                max_input = param_input(com.data["Max"], current_max)
                                logger.debug(
                                    f"Setting camera distance to {distance_input}, min={min_input}, max={max_input}"
                                )
                                if com.data["Distance"]:
                                    await camera.write_distance_target(distance_input)
                                    await camera.write_distance(distance_input)
                                if com.data["Min"]:
                                    await camera.write_min_distance(min_input)
                                    await camera.write_zoom_resolution(min_input)
                                if com.data["Max"]:
                                    await camera.write_max_distance(max_input)
                        case shadowgui.GUICommandType.PopulateCamera:
                            if not walker.clients:
                                logger.info(
                                    "This GUI option requires hooks to be active, skipping."
                                )
                                continue
                            if foreground_client:
                                camera = await foreground_client.game_client.selected_camera_controller()
                                camera_pos = await camera.position()
                                (
                                    camera_pitch,
                                    camera_roll,
                                    camera_yaw,
                                ) = await camera.orientation()
                                elastic_camera = await foreground_client.game_client.elastic_camera_controller()
                                current_zoom = await elastic_camera.distance()
                                current_min = await elastic_camera.min_distance()
                                current_max = await elastic_camera.max_distance()
                                gui_send_queue.put(
                                    shadowgui.GUICommand(
                                        shadowgui.GUICommandType.UpdateWindow,
                                        ("CamXInput", f"{camera_pos.x:.2f}"),
                                    )
                                )
                                gui_send_queue.put(
                                    shadowgui.GUICommand(
                                        shadowgui.GUICommandType.UpdateWindow,
                                        ("CamYInput", f"{camera_pos.y:.2f}"),
                                    )
                                )
                                gui_send_queue.put(
                                    shadowgui.GUICommand(
                                        shadowgui.GUICommandType.UpdateWindow,
                                        ("CamZInput", f"{camera_pos.z:.2f}"),
                                    )
                                )
                                gui_send_queue.put(
                                    shadowgui.GUICommand(
                                        shadowgui.GUICommandType.UpdateWindow,
                                        ("CamYawInput", f"{camera_yaw:.2f}"),
                                    )
                                )
                                gui_send_queue.put(
                                    shadowgui.GUICommand(
                                        shadowgui.GUICommandType.UpdateWindow,
                                        ("CamRollInput", f"{camera_roll:.2f}"),
                                    )
                                )
                                gui_send_queue.put(
                                    shadowgui.GUICommand(
                                        shadowgui.GUICommandType.UpdateWindow,
                                        ("CamPitchInput", f"{camera_pitch:.2f}"),
                                    )
                                )
                                gui_send_queue.put(
                                    shadowgui.GUICommand(
                                        shadowgui.GUICommandType.UpdateWindow,
                                        ("CamEntityInput", "Player Object"),
                                    )
                                )
                                gui_send_queue.put(
                                    shadowgui.GUICommand(
                                        shadowgui.GUICommandType.UpdateWindow,
                                        ("CamDistanceInput", f"{current_zoom:.2f}"),
                                    )
                                )
                                gui_send_queue.put(
                                    shadowgui.GUICommand(
                                        shadowgui.GUICommandType.UpdateWindow,
                                        ("CamMinInput", f"{current_min:.2f}"),
                                    )
                                )
                                gui_send_queue.put(
                                    shadowgui.GUICommand(
                                        shadowgui.GUICommandType.UpdateWindow,
                                        ("CamMaxInput", f"{current_max:.2f}"),
                                    )
                                )
                                logger.debug(
                                    "Populated camera fields with current values."
                                )
                        case shadowgui.GUICommandType.PopulatePlayerGID:
                            if not walker.clients:
                                logger.info(
                                    "This GUI option requires hooks to be active, skipping."
                                )
                                continue
                            if foreground_client:
                                gid = await foreground_client.game_client.player_gid()
                                gui_send_queue.put(
                                    shadowgui.GUICommand(
                                        shadowgui.GUICommandType.UpdateWindow,
                                        ("CamEntityGIDInput", str(gid)),
                                    )
                                )
                        case shadowgui.GUICommandType.GoToZone:
                            if not walker.clients:
                                logger.info(
                                    "This GUI option requires hooks to be active, skipping."
                                )
                                continue
                            if foreground_client:
                                clients = [foreground_client]
                                if com.data[0]:
                                    for c in background_clients:
                                        clients.append(c)
                                zoneChanged = await toZoneDisplayName(
                                    clients, com.data[1]
                                )
                                if zoneChanged == 0:
                                    logger.debug(
                                        "Reached destination zone: "
                                        + await foreground_client.zone_name()
                                    )
                                else:
                                    logger.error(
                                        "Failed to go to zone.  It may be spelled incorrectly, or may not be supported."
                                    )
                        case shadowgui.GUICommandType.GoToWorld:
                            if not walker.clients:
                                logger.info(
                                    "This GUI option requires hooks to be active, skipping."
                                )
                                continue
                            if foreground_client:
                                clients = [foreground_client]
                                if com.data[0]:
                                    for c in background_clients:
                                        clients.append(c)
                                await to_world(clients, com.data[1])
                        case shadowgui.GUICommandType.GoToBazaar:
                            if not walker.clients:
                                logger.info(
                                    "This GUI option requires hooks to be active, skipping."
                                )
                                continue
                            if foreground_client:
                                clients = [foreground_client]
                                if com.data:
                                    for c in background_clients:
                                        clients.append(c)
                                zoneChanged = await toZone(
                                    clients,
                                    "WizardCity/WC_Streets/Interiors/WC_OldeTown_AuctionHouse",
                                )
                                if zoneChanged == 0:
                                    logger.debug(
                                        "Reached destination zone: "
                                        + await foreground_client.zone_name()
                                    )
                                else:
                                    logger.error(
                                        "Failed to go to zone.  It may be spelled incorrectly, or may not be supported."
                                    )
                        case shadowgui.GUICommandType.RefillPotions:
                            if not walker.clients:
                                logger.info(
                                    "This GUI option requires hooks to be active, skipping."
                                )
                                continue
                            if foreground_client:
                                clients = [foreground_client]
                                if com.data:
                                    for c in background_clients:
                                        clients.append(c)
                                await asyncio.gather(
                                    *[
                                        auto_potions_force_buy(client, True)
                                        for client in clients
                                    ]
                                )
                        case shadowgui.GUICommandType.ExecuteFlythrough:
                            if not walker.clients:
                                logger.info(
                                    "This GUI option requires hooks to be active, skipping."
                                )
                                continue

                            async def _flythrough():
                                try:
                                    await execute_flythrough(
                                        foreground_client, com.data
                                    )
                                    await foreground_client.camera_elastic()
                                finally:
                                    gui_send_queue.put(
                                        shadowgui.GUICommand(
                                            shadowgui.GUICommandType.UpdateWindow,
                                            ("FlythroughStatus", "Disabled"),
                                        )
                                    )

                            if foreground_client:
                                flythrough_task = asyncio.create_task(_flythrough())
                                gui_send_queue.put(
                                    shadowgui.GUICommand(
                                        shadowgui.GUICommandType.UpdateWindow,
                                        ("FlythroughStatus", "Enabled"),
                                    )
                                )
                        case shadowgui.GUICommandType.KillFlythrough:
                            if not walker.clients:
                                logger.info(
                                    "This GUI option requires hooks to be active, skipping."
                                )
                                continue
                            if (
                                flythrough_task is not None
                                and not flythrough_task.cancelled()
                            ):
                                flythrough_task.cancel()
                                flythrough_task = None
                                await asyncio.sleep(0)
                                await foreground_client.camera_elastic()
                            gui_send_queue.put(
                                shadowgui.GUICommand(
                                    shadowgui.GUICommandType.UpdateWindow,
                                    ("FlythroughStatus", "Disabled"),
                                )
                            )
                        case shadowgui.GUICommandType.HighlightEntity:
                            if highlight_task and not highlight_task.done():
                                highlight_task.cancel()
                            if foreground_client and com.data:
                                highlight_task = asyncio.create_task(
                                    _highlight_entity_loop(foreground_client, com.data)
                                )

                        case shadowgui.GUICommandType.HighlightUIWindow:
                            if highlight_task and not highlight_task.done():
                                highlight_task.cancel()
                            if foreground_client and com.data:
                                highlight_task = asyncio.create_task(
                                    _highlight_ui_window_loop(
                                        foreground_client, com.data
                                    )
                                )

                        case shadowgui.GUICommandType.ClearHighlight:
                            if highlight_task and not highlight_task.done():
                                highlight_task.cancel()
                                highlight_task = None
                            gui_send_queue.put(
                                shadowgui.GUICommand(
                                    shadowgui.GUICommandType.UpdateHighlightBox, None
                                )
                            )

                        case shadowgui.GUICommandType.StartEntityStream:
                            if entity_stream_task and not entity_stream_task.done():
                                entity_stream_task.cancel()
                            if foreground_client:
                                entity_stream_task = asyncio.create_task(
                                    _entity_stream_loop(foreground_client)
                                )

                        case shadowgui.GUICommandType.StopEntityStream:
                            if entity_stream_task and not entity_stream_task.done():
                                entity_stream_task.cancel()
                                entity_stream_task = None

                        case shadowgui.GUICommandType.ExecuteBot:
                            await services.run_text(str(com.data), "editor")
                        case shadowgui.GUICommandType.KillBot:
                            await services.runner.stop()
                        case shadowgui.GUICommandType.RunScript:
                            await services.run_script(str(com.data))
                        case shadowgui.GUICommandType.PauseBot:
                            services.runner.pause()
                        case shadowgui.GUICommandType.ResumeBot:
                            services.runner.resume()
                        case shadowgui.GUICommandType.ScanScripts:
                            asyncio.create_task(services.scan(com.data))
                        case shadowgui.GUICommandType.ImportScript:
                            asyncio.create_task(services.import_script(str(com.data)))
                        case shadowgui.GUICommandType.HookSelfTest:
                            asyncio.create_task(services.hook_selftest())
                        case shadowgui.GUICommandType.ApplyProfile:
                            asyncio.create_task(services.apply_profile(str(com.data)))
                        case shadowgui.GUICommandType.SaveWaypoint:
                            asyncio.create_task(services.save_waypoint(str(com.data)))
                        case shadowgui.GUICommandType.DeleteWaypoint:
                            services.delete_waypoint(str(com.data))
                        case shadowgui.GUICommandType.TeleportWaypoint:
                            asyncio.create_task(services.teleport_waypoint(str(com.data)))
                        case shadowgui.GUICommandType.TeleportTo:
                            asyncio.create_task(services.teleport_to(dict(com.data)))
                        case shadowgui.GUICommandType.OrbitToggle:
                            _t = asyncio.create_task(toggle_orbit_hotkey("gui"))
                            _bg_tasks.add(_t)
                            _t.add_done_callback(_bg_tasks.discard)
                        case shadowgui.GUICommandType.OrbitConfig:
                            combat_orbit.configure(dict(com.data or {}))
                        case shadowgui.GUICommandType.CombatCamMode:
                            _t = asyncio.create_task(combat_cam.set_mode(str(com.data or "free"), "gui"))
                            _bg_tasks.add(_t)
                            _t.add_done_callback(_bg_tasks.discard)
                        case shadowgui.GUICommandType.GetWorlds:
                            asyncio.create_task(services.worlds(dict(com.data or {})))
                        case shadowgui.GUICommandType.GetRadar:
                            asyncio.create_task(services.radar_snapshot(dict(com.data or {})))
                        case shadowgui.GUICommandType.RadarTeleport:
                            asyncio.create_task(services.radar_teleport(dict(com.data or {})))
                        case shadowgui.GUICommandType.RadarFreecam:
                            asyncio.create_task(services.radar_freecam(dict(com.data or {})))
                        case shadowgui.GUICommandType.GetEngineHealth:
                            asyncio.create_task(services.engine_health(dict(com.data or {})))
                        case shadowgui.GUICommandType.GetDeck:
                            _t = asyncio.create_task(services.deck_snapshot(dict(com.data or {})))
                            _bg_tasks.add(_t)
                            _t.add_done_callback(_bg_tasks.discard)
                        case shadowgui.GUICommandType.OrbitPreset:
                            _t = asyncio.create_task(combat_orbit.apply_preset(str(com.data or "arena"), "gui"))
                            _bg_tasks.add(_t)
                            _t.add_done_callback(_bg_tasks.discard)
                        case shadowgui.GUICommandType.OrbitAuto:
                            _t = asyncio.create_task(combat_orbit.set_auto_orbit(bool(com.data), "gui"))
                            _bg_tasks.add(_t)
                            _t.add_done_callback(_bg_tasks.discard)
                        case shadowgui.GUICommandType.SyncAction:
                            _sync_dispatch(dict(com.data or {}))
                        case shadowgui.GUICommandType.GetZonePOIs:
                            asyncio.create_task(services.zone_pois(dict(com.data or {})))
                        case shadowgui.GUICommandType.GetQuestProgress:
                            asyncio.create_task(services.quest_progress(dict(com.data or {})))
                        case shadowgui.GUICommandType.TravelToZone:
                            asyncio.create_task(services.travel_to_zone(dict(com.data)))
                        case shadowgui.GUICommandType.CancelTravel:
                            services.cancel_travel()
                        case shadowgui.GUICommandType.GetCurrentPos:
                            asyncio.create_task(services.current_pos(dict(com.data)))
                        case shadowgui.GUICommandType.TileClients:
                            preset, monitor = com.data
                            asyncio.create_task(services.tile(preset, int(monitor)))
                        case shadowgui.GUICommandType.SetTarget:
                            feature, key = com.data
                            logger.info(f"[targets] {feature} -> {key}")
                            if feature == "no_drops":
                                await _reapply_drops_targets()
                        case shadowgui.GUICommandType.SetSpeed:
                            await _apply_live_speed(com.data)
                        case shadowgui.GUICommandType.TeleportQuest:
                            asyncio.create_task(navmap_teleport_hotkey())
                        case shadowgui.GUICommandType.REQuery:
                            asyncio.create_task(re_service.handle(dict(com.data or {})))
                        case shadowgui.GUICommandType.DumpNameCandidates:
                            from src.character_name import dump_candidates
                            for c in list(walker.clients):
                                try:
                                    cands = await dump_candidates(c)
                                except Exception as e:
                                    logger.info(f"[name] {c.title}: dump failed: {e}")
                                    continue
                                logger.info(f"[name] {c.title} (pid {c.process_id}): " + "; ".join(
                                    f"{k}={v!r}{'' if ok else ' (rejected)'}" for k, (v, ok) in cands.items()))
                        case shadowgui.GUICommandType.Reattach:
                            released_handles.clear()
                            logger.info("Reattach: released handles cleared; auto-attach will re-hook live clients.")
                        case shadowgui.GUICommandType.SearchBots:
                            if not walker.clients or not foreground_client:
                                gui_send_queue.put(
                                    shadowgui.GUICommand(
                                        shadowgui.GUICommandType.BotSearchResults,
                                        {"error": "no_clients"},
                                    )
                                )
                                continue
                            search_client = foreground_client

                            async def _search_bots():
                                try:
                                    current_zone = await search_client.zone_name()
                                except Exception:
                                    current_zone = None
                                if not current_zone:
                                    gui_send_queue.put(
                                        shadowgui.GUICommand(
                                            shadowgui.GUICommandType.BotSearchResults,
                                            {"error": "no_zone"},
                                        )
                                    )
                                    return
                                client_count = len(walker.clients)
                                search_count = client_count
                                try:
                                    found_bots = await asyncio.to_thread(
                                        bot_registry.search_compatible_bots,
                                        current_zone,
                                        search_count,
                                    )
                                except Exception as e:
                                    logger.error(f"Bot registry search failed: {e}")
                                    gui_send_queue.put(
                                        shadowgui.GUICommand(
                                            shadowgui.GUICommandType.BotSearchResults,
                                            {"error": "network"},
                                        )
                                    )
                                    return
                                gui_send_queue.put(
                                    shadowgui.GUICommand(
                                        shadowgui.GUICommandType.BotSearchResults,
                                        {
                                            "zone": current_zone,
                                            "client_count": client_count,
                                            "bots": found_bots,
                                        },
                                    )
                                )

                            asyncio.create_task(_search_bots())
                        case shadowgui.GUICommandType.ImportSearchedBot:
                            bot_path, run_after_import = com.data

                            async def _import_searched_bot(path: str, run: bool):
                                try:
                                    bot_text = await asyncio.to_thread(
                                        bot_registry.fetch_bot_text, path
                                    )
                                except Exception as e:
                                    logger.error(f"Failed to download bot {path}: {e}")
                                    return
                                gui_send_queue.put(
                                    shadowgui.GUICommand(
                                        shadowgui.GUICommandType.UpdateWindow,
                                        ("bot_creator", bot_text),
                                    )
                                )
                                if run:
                                    # Reuse the existing bot runner by re-enqueueing as a normal ExecuteBot command
                                    recv_queue.put(
                                        shadowgui.GUICommand(
                                            shadowgui.GUICommandType.ExecuteBot,
                                            bot_text,
                                        )
                                    )

                            asyncio.create_task(
                                _import_searched_bot(bot_path, run_after_import)
                            )
                        case shadowgui.GUICommandType.PrepareBotPublish:
                            # Best-effort: supply the current zone and Discord username to
                            # prefill the publish form. Publishing must still work with no
                            # client hooked / Discord closed, so this never errors.
                            publish_zone = ""
                            if foreground_client:
                                try:
                                    publish_zone = (
                                        await foreground_client.zone_name() or ""
                                    )
                                except Exception:
                                    publish_zone = ""
                            gui_send_queue.put(
                                shadowgui.GUICommand(
                                    shadowgui.GUICommandType.BotPublishContext,
                                    {
                                        "zone": publish_zone,
                                    },
                                )
                            )
                        case shadowgui.GUICommandType.SetPlaystyles:
                            if not walker.clients:
                                logger.info(
                                    "This GUI option requires hooks to be active, skipping."
                                )
                                continue
                            combat_configs = delegate_combat_configs(
                                str(com.data), len(walker.clients)
                            )
                            for i, client in enumerate(walker.clients):
                                client.combat_config = combat_configs.get(
                                    i, default_config
                                )
                            # v1.2.5 fix: new playstyles restart a RUNNING Combat (to pick them up); they never switch
                            # it on (the old double toggle briefly started it and could flip it on when not idle)
                            if _combat_running() and not freecam_status:
                                _src = _combat_optin.COMBAT.source if _combat_optin.COMBAT.source in _combat_optin.EXPLICIT_SOURCES else "gui"
                                _stop_combat("playstyles changed")
                                _start_combat(_src)
                        case shadowgui.GUICommandType.SetScale:
                            if not walker.clients:
                                logger.info(
                                    "This GUI option requires hooks to be active, skipping."
                                )
                                continue
                            desired_scale = param_input(com.data, 1.0)
                            logger.debug(f"Set Scale to {desired_scale}")
                            await asyncio.gather(
                                *[
                                    client.body.write_scale(desired_scale)
                                    for client in walker.clients
                                ]
                            )

                        case shadowgui.GUICommandType.LoadAccounts:
                            gui_send_queue.put(
                                shadowgui.GUICommand(
                                    shadowgui.GUICommandType.UpdateAccountList,
                                    build_account_list_payload(),
                                )
                            )

                        case shadowgui.GUICommandType.SaveAccount:
                            nickname, steam = com.data
                            try:
                                await asyncio.to_thread(
                                    wizlaunch.prompt_save_account, nickname
                                )
                                # Persist the per-account Steam-mode choice so the
                                # entry is fully configured (and validates clean).
                                wizlaunch.set_account_steam(nickname, bool(steam))
                                logger.info(f"Account '{nickname}' saved.")
                            except RuntimeError as e:
                                logger.info(f"Account save cancelled or failed: {e}")
                            gui_send_queue.put(
                                shadowgui.GUICommand(
                                    shadowgui.GUICommandType.UpdateAccountList,
                                    build_account_list_payload(),
                                )
                            )

                        case shadowgui.GUICommandType.UpdateAccount:
                            nickname, steam = com.data
                            wizlaunch.set_account_steam(nickname, bool(steam))
                            logger.info(f"Account '{nickname}' updated.")
                            gui_send_queue.put(
                                shadowgui.GUICommand(
                                    shadowgui.GUICommandType.UpdateAccountList,
                                    build_account_list_payload(),
                                )
                            )

                        case shadowgui.GUICommandType.DeleteAccount:
                            wizlaunch.delete_account(com.data)
                            logger.info(f"Account '{com.data}' removed.")
                            gui_send_queue.put(
                                shadowgui.GUICommand(
                                    shadowgui.GUICommandType.UpdateAccountList,
                                    build_account_list_payload(),
                                )
                            )

                        case shadowgui.GUICommandType.LaunchInstance:
                            nicknames, game_path = com.data
                            if not game_path:
                                game_path = str(_resolve_game_path_or_raise())
                            else:
                                utils.override_wiz_install_location(game_path)
                            # Filter out accounts already managed (hooked) by launch map or player_gid
                            already_managed = set(launched_account_map.values())
                            for c in walker.clients:
                                gid = getattr(c, "player_gid", None)
                                if gid:
                                    vault_nick = wizlaunch.get_nickname_by_gid(gid)
                                    if vault_nick:
                                        already_managed.add(vault_nick)
                            nicknames = [
                                n for n in nicknames if n not in already_managed
                            ]
                            if not nicknames:
                                logger.info(
                                    "All selected accounts are already launched and hooked."
                                )
                            else:
                                logger.info(
                                    f"Launching {len(nicknames)} instance(s)..."
                                )
                            verify = bool(settings.get_setting("verify_patch_files"))
                            # Show a client-manager placeholder per launching account
                            # immediately, so the user sees a spinner the moment they click.
                            if nicknames:
                                for n in nicknames:
                                    launching_status[n] = "verifying" if verify else "launching"
                                _send_hooked_clients_update()
                            # Clear any released handles so newly launched clients get auto-hooked
                            released_handles.clear()
                            gui_send_queue.put(
                                shadowgui.GUICommand(
                                    shadowgui.GUICommandType.ClearLaunchCheckboxes
                                )
                            )
                            # Optionally verify/patch game files before spawning the client.
                            # Opt-in ("verify_patch_files"); a failure only warns — we still launch.
                            if nicknames and verify:
                                loop = asyncio.get_running_loop()
                                # The patcher runs on a worker thread and only flips this slot
                                # (atomic). The main loop polls it and pushes status updates from
                                # here, where touching walker/GUI state is safe.
                                phase = {"stage": "verifying"}
                                fut = loop.run_in_executor(
                                    None,
                                    lambda: wizpatch_runner.patch_game_files(
                                        game_path,
                                        status_cb=lambda s: phase.__setitem__("stage", s),
                                    ),
                                )
                                last_stage = "verifying"
                                while not fut.done():
                                    if phase["stage"] != last_stage:
                                        last_stage = phase["stage"]
                                        for n in nicknames:
                                            if n in launching_status:
                                                launching_status[n] = last_stage
                                        _send_hooked_clients_update()
                                    await asyncio.sleep(0.1)
                                if not await fut:
                                    logger.warning(
                                        "[wizpatch] game-file verification failed or unavailable; "
                                        "launching with existing files."
                                    )
                            # Spawn+login stage.
                            if nicknames:
                                for n in nicknames:
                                    if n in launching_status:
                                        launching_status[n] = "launching"
                                _send_hooked_clients_update()
                            results = {}
                            _t_launch = time.time()
                            logger.info(
                                f"launch_instances (wizlaunch v{getattr(wizlaunch, '__version__', '?')}): "
                                f"{len(nicknames)} client(s)..."
                            )
                            try:
                                results = await asyncio.to_thread(
                                    wizlaunch.launch_instances, nicknames, game_path
                                )
                                for nickname, handle in results.items():
                                    launched_account_map[handle] = nickname
                                    logger.info(f"Launched and logged in '{nickname}'.")
                                logger.info(
                                    f"launch_instances returned {len(results)}/{len(nicknames)} "
                                    f"in {time.time() - _t_launch:.1f}s"
                                )
                            except Exception as e:
                                logger.error(f"Error launching instances: {e}")
                            finally:
                                # Launched accounts keep their "launching" placeholder until
                                # their client hooks (auto-cleared in _build_hooked_clients_info).
                                # Drop placeholders for any that never got a handle so they don't
                                # linger as a stuck spinner.
                                launched = set(results)
                                for n in nicknames:
                                    if n not in launched:
                                        launching_status.pop(n, None)
                                if nicknames:
                                    _send_hooked_clients_update()

                        case shadowgui.GUICommandType.ReorderAccounts:
                            wizlaunch.reorder_accounts(com.data)

                        case shadowgui.GUICommandType.ReorderClients:
                            handles = com.data
                            client_map = {c.window_handle: c for c in walker.clients}
                            new_order = [
                                client_map[h] for h in handles if h in client_map
                            ]
                            remaining = [
                                c
                                for c in walker.clients
                                if c.window_handle not in set(handles)
                            ]
                            walker.clients[:] = new_order + remaining
                            _send_hooked_clients_update()

                        case shadowgui.GUICommandType.UnhookClient:
                            handle = com.data
                            for c in walker.clients[:]:
                                if c.window_handle == handle:
                                    # Stop managing the handle BEFORE tearing down so
                                    # the resizing tick loop can't re-arm hooks during
                                    # the teardown/close awaits.
                                    released_handles.add(handle)
                                    if c.window_handle in walker._managed_handles:
                                        walker._managed_handles.remove(c.window_handle)
                                    walker.clients.remove(c)
                                    # Restore the in-process resolution/resize asm
                                    # hooks while the client is still alive — close()
                                    # rewrites the hook codecave, so leaving these
                                    # jumps patched into the game = dangling jump =
                                    # crash. Must happen before c.close().
                                    try:
                                        await client_resizing_manager.teardown_client(handle)
                                    except Exception as e:
                                        logger.opt(exception=e).debug(
                                            f"resize teardown failed for {handle}"
                                        )
                                    try:
                                        client_registry.restore(handle)
                                        await c.close()
                                    except Exception:
                                        pass
                                    logger.info(f"Unhooked client (handle {handle}).")
                                    break
                            _send_hooked_clients_update()
                            if walker.clients:
                                _restart_always_on_tasks()
                                _restart_active_toggle_tasks()

                        case shadowgui.GUICommandType.HookClient:
                            handle = com.data
                            # Remove from released set so it can be managed
                            released_handles.discard(handle)
                            # Check handle is still valid and not already managed
                            if handle in walker._managed_handles:
                                logger.debug(
                                    f"Handle {handle} already managed, skipping."
                                )
                                _send_hooked_clients_update()
                                continue
                            all_handles = get_all_wizard_handles()
                            if handle not in all_handles:
                                logger.error(f"Handle {handle} no longer exists.")
                                _send_hooked_clients_update()
                                continue
                            # Create client, assign title, hook, init
                            client_registry.assign(handle)
                            client_registry.reset_hook(handle)
                            client_resizing_manager.reset_failures(handle)
                            walker._managed_handles.append(handle)
                            nc = walker.client_cls(handle)
                            walker.clients.append(nc)
                            _hooking_in_progress.add(handle)
                            _send_hooked_clients_update()
                            try:
                                await nc.activate_hooks()
                                await _init_client_attrs(nc)
                                client_registry.hook_ok(handle)
                                logger.info(
                                    f"Manually hooked client '{nc.title}' (handle {handle})."
                                )
                            except erebus_core.errors.HookAlreadyActivated:
                                client_registry.hook_ok(handle)
                                await _init_client_attrs(nc)
                                logger.info(
                                    f"Manually hooked client '{nc.title}' (handle {handle}, already hooked)."
                                )
                            except Exception as e:
                                logger.error(
                                    f"Failed to hook client (handle {handle}): {e}"
                                )
                                client_registry.mark_failed(handle, str(e))
                                with contextlib.suppress(Exception):
                                    await nc.close()
                                walker._managed_handles.remove(handle)
                                walker.clients.remove(nc)
                                _hooking_in_progress.discard(handle)
                                _send_hooked_clients_update()
                                continue
                            _hooking_in_progress.discard(handle)
                            _send_hooked_clients_update()
                            _restart_always_on_tasks()
                            _restart_active_toggle_tasks()

                        case shadowgui.GUICommandType.KillClient:
                            handle = com.data
                            # If handle belongs to a hooked client, unhook first
                            for c in walker.clients[:]:
                                if c.window_handle == handle:
                                    if c.window_handle in walker._managed_handles:
                                        walker._managed_handles.remove(c.window_handle)
                                    walker.clients.remove(c)
                                    # Restore resolution/resize asm hooks before
                                    # close() clears the codecave (dangling jump =
                                    # crash, even briefly before the process dies).
                                    try:
                                        await client_resizing_manager.teardown_client(handle)
                                    except Exception as e:
                                        logger.opt(exception=e).debug(
                                            f"resize teardown failed for {handle}"
                                        )
                                    try:
                                        client_registry.restore(handle)
                                        await c.close()
                                    except Exception:
                                        pass
                                    launched_account_map.pop(handle, None)
                                    break
                            # Terminate the OS process
                            _kill_process_by_handle(handle)
                            released_handles.discard(handle)
                            logger.info(f"Killed client (handle {handle}).")
                            _send_hooked_clients_update()
                            if walker.clients:
                                _restart_always_on_tasks()
                                _restart_active_toggle_tasks()

                        case shadowgui.GUICommandType.RelaunchClient:
                            handle, nickname = com.data
                            # Unhook the hooked client
                            for c in walker.clients[:]:
                                if c.window_handle == handle:
                                    if c.window_handle in walker._managed_handles:
                                        walker._managed_handles.remove(c.window_handle)
                                    walker.clients.remove(c)
                                    # Restore resolution/resize asm hooks before
                                    # close() clears the codecave (dangling jump =
                                    # crash, even briefly before the process dies).
                                    try:
                                        await client_resizing_manager.teardown_client(handle)
                                    except Exception as e:
                                        logger.opt(exception=e).debug(
                                            f"resize teardown failed for {handle}"
                                        )
                                    try:
                                        client_registry.restore(handle)
                                        await c.close()
                                    except Exception:
                                        pass
                                    launched_account_map.pop(handle, None)
                                    break
                            # Kill the process
                            _kill_process_by_handle(handle)
                            released_handles.discard(handle)
                            logger.info(
                                f"Killed client for relaunch (handle {handle}, account '{nickname}')."
                            )
                            _send_hooked_clients_update()
                            # Relaunch via wizlaunch (credentials stay in Rust)
                            try:
                                game_path = str(_resolve_game_path_or_raise())
                                await asyncio.sleep(1)
                                new_handle = await asyncio.to_thread(
                                    wizlaunch.launch_instance, nickname, game_path
                                )
                                launched_account_map[new_handle] = nickname
                                logger.info(f"Relaunched and logged in '{nickname}'.")
                                _send_hooked_clients_update()
                            except Exception as e:
                                logger.error(f"Error relaunching '{nickname}': {e}")
                            if walker.clients:
                                _restart_always_on_tasks()
                                _restart_active_toggle_tasks()

                        case shadowgui.GUICommandType.UpdateSettings:
                            global \
                                speed_multiplier, \
                                use_potions, \
                                drop_status, \
                                anti_afk_status
                            global \
                                buy_potions, \
                                use_team_up, \
                                client_to_follow, \
                                client_to_boost
                            global \
                                questing_friend_tp, \
                                gear_switching_in_solo_zones, \
                                hitter_client
                            global ignore_pet_level_up, only_play_dance_game
                            global \
                                kill_minions_first, \
                                automatic_team_based_combat, \
                                discard_duplicate_cards
                            global freecam_scroll_speed
                            settings_dict = com.data
                            for key, value in settings_dict.items():
                                match key:
                                    case "speed_multiplier":
                                        speed_multiplier = value
                                    case "use_potions":
                                        use_potions = value
                                    case "drop_logging":
                                        drop_status = value
                                    case "use_anti_afk":
                                        anti_afk_status = value
                                    case "buy_potions":
                                        buy_potions = value
                                    case "use_team_up":
                                        use_team_up = value
                                    case "client_to_follow":
                                        client_to_follow = value
                                    case "client_to_boost":
                                        client_to_boost = value
                                    case "friend_teleport":
                                        questing_friend_tp = value
                                    case "gear_switching_in_solo_zones":
                                        gear_switching_in_solo_zones = value
                                    case "hitter_client":
                                        hitter_client = value
                                    case "ignore_pet_level_up":
                                        ignore_pet_level_up = value
                                    case "only_play_dance_game":
                                        only_play_dance_game = value
                                    case "kill_minions_first":
                                        kill_minions_first = value
                                    case "automatic_team_based_combat":
                                        automatic_team_based_combat = value
                                    case "discard_duplicate_cards":
                                        discard_duplicate_cards = value
                                    case "client_resizing":
                                        client_resizing = value
                                    case "force_resize_border":
                                        force_resize_border = bool(value)
                                    case "freecam_scroll_speed":
                                        freecam_scroll_speed = bool(value)
                                        _wheel_sync()
                                    case "client_title_prefix":
                                        client_registry.set_prefix(value)
                                    case "client_title_mode":
                                        client_registry.set_title_mode(value)
                                        _send_hooked_clients_update()
                                    case "show_character_name_in_title":
                                        client_registry.set_title_mode(client_registry.mode, bool(value))
                                        _send_hooked_clients_update()
                            logger.debug(
                                f"Settings updated: {list(settings_dict.keys())}"
                            )

            except queue.Empty:
                pass

            if walker.clients:
                gui_send_queue.put(
                    shadowgui.GUICommand(
                        shadowgui.GUICommandType.UpdateWindow,
                        ("Auto PetStatus", bool_to_string(auto_pet_status)),
                    )
                )

            await asyncio.sleep(0.1)

        else:
            while True:
                await asyncio.sleep(1)

    async def potion_usage_loop():
        # Auto potion usage on a per client basis.
        async def async_potion(client: Client):
            if use_potions:
                while True:
                    await asyncio.sleep(1)
                    if (
                        auto_potion_status
                        and client in _targets("auto_potion")
                        and await is_free(client)
                        and not any(
                            [
                                freecam_status,
                                client.sigil_status,
                                client.questing_status,
                            ]
                        )
                    ):
                        await auto_potions(client, buy=False)

        await asyncio.gather(*[async_potion(p) for p in walker.clients])

    async def drop_logging_loop():
        # Auto potion usage on a per client basis.
        await asyncio.gather(*[logging_loop(p) for p in walker.clients])

    async def character_name_loop():
        # Keeps "character" title mode in sync with the active wizard. Polls every ~2.5 s,
        # ONLY clients whose hooks are really active, and only while that mode is on.
        # Unknown / loading / character-select reads fall back silently (no log spam);
        # the window is rewritten by the registry only when the name actually changes.
        from src.character_name import read_character_name
        while True:
            await asyncio.sleep(2.5)
            if client_registry.mode != "character":
                continue
            for c in list(walker.clients):
                hwnd = c.window_handle
                if not client_registry.hook_ready(hwnd):
                    continue
                try:
                    name = await read_character_name(c)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    name = ""
                if client_registry.set_character(hwnd, name):
                    _send_hooked_clients_update()

    async def client_resizing_loop():
        # Arms freeform window resizing (sizing border + crisp backbuffer forcing +
        # camera-aspect correction) on game clients when the "Client Resizing"
        # setting is on; tears everything down (incl. asm hooks) when off / on exit.
        try:
            while True:
                try:
                    await client_resizing_manager.tick(walker.clients, client_resizing, force_resize_border)
                except Exception as e:
                    logger.opt(exception=e).debug("client_resizing tick error")
                await asyncio.sleep(0.3)
        finally:
            try:
                await client_resizing_manager._teardown_all()
            except Exception:
                pass

    await asyncio.sleep(0)
    client_registry.set_prefix(_json_settings.get("client_title_prefix") or client_registry.prefix)
    client_registry.set_title_mode(
        _json_settings.get("client_title_mode") or "prefix",
        _json_settings.get("show_character_name_in_title", True),
    )
    client_registry.install_exit_hooks()
    global walker
    walker = ClientHandler()

    def _active_modules() -> list[str]:
        named = (("combat", combat_task), ("dialogue", dialogue_task), ("sigil", sigil_task),
                 ("questing", questing_task), ("speed", speed_task), ("pet", auto_pet_task))
        return [n for n, t in named if t is not None and not t.done()]

    services = ShellServices(
        settings=settings,
        get_clients=lambda: walker.clients,
        get_foreground=lambda: foreground_client,
        to_gui=lambda t, d: gui_send_queue.put(shadowgui.GUICommand(t, d)),
        to_backend=lambda c: recv_queue.put(c),
        get_modules=_active_modules,
        get_speed=lambda: speed_multiplier if (speed_task is not None and not speed_task.done()) else None,
        get_target=lambda: freecam_ctl.resolve_target(),      # focused -> last active -> first hooked client
    )
    services.freecam = freecam_ctl                     # Radar: "look at in freecam"
    from src.multi_sync import MultiSync
    from src.utils import use_potion as _use_potion

    async def _sync_teleport(c, xyz):
        await c.teleport(XYZ(*xyz))

    async def _sync_travel(c, zone):
        try:
            await toZone([c], zone)
        except Exception as e:
            logger.warning(f"[sync] travel {c.title} -> {zone}: {type(e).__name__}: {e}")

    async def _sync_press_x(clients):
        fg = foreground_client if foreground_client in clients else clients[0]
        await mass_key_press(fg, [c for c in clients if c is not fg], "X Press", Keycode.X, duration=0.1, debug=True)

    multi_sync = MultiSync(
        get_clients=lambda: walker.clients, get_leader=lambda: freecam_ctl.resolve_target(),
        notify=lambda d: gui_send_queue.put(shadowgui.GUICommand(shadowgui.GUICommandType.SyncStatus, d)),
        log=lambda lvl, msg: getattr(logger, {"warn": "warning"}.get(lvl, lvl))(msg),
        teleport=_sync_teleport, travel=_sync_travel, press_x=_sync_press_x, drink=_use_potion)

    # v1.1.3 Sync sigil exit: one client walks off the sigil countdown -> the others still counting follow it out
    from src.sigil_sync import SigilExitRunner
    from src import formations as _formations
    sigil_exit = SigilExitRunner(
        get_clients=lambda: walker.clients, teleport=_sync_teleport,
        notify=lambda d: gui_send_queue.put(shadowgui.GUICommand(shadowgui.GUICommandType.SyncStatus, d)),
        log=lambda lvl, msg: getattr(logger, {"warn": "warning"}.get(lvl, lvl))(msg))
    services.orbit = combat_orbit                      # Radar: Spectator orbit circle + camera overlay
    combat_cam.start()

    # v1.2.0: Post-Duel Report / DPS meter + live HP / zone of the selected client (glass theme chameleon, low-HP rim)
    from src import duel_report as _duel_report
    from src.duel_roster import read_round as _duel_round_raw
    duel_tracker = _duel_report.DuelTracker(
        get_client=lambda: freecam_ctl.client or freecam_ctl.resolve_target(),
        in_battle=lambda c: c.in_battle(), read_fighters=_duel_report.read_fighters, zone_of=_zone_of,
        round_of=_duel_round_raw,
        live=lambda d: gui_send_queue.put(shadowgui.GUICommand(shadowgui.GUICommandType.DuelLive, d)),
        report=lambda d: gui_send_queue.put(shadowgui.GUICommand(shadowgui.GUICommandType.DuelReport, d)))
    duel_tracker.start()
    if settings.get_setting("sync_sigil_exit") is True:
        sigil_exit.set_enabled(True)
    multi_sync.formation = _formations.resolve(settings.get_setting("sync_formation"))          # v1.2.0
    multi_sync.spacing = _formations.clamp_spacing(settings.get_setting("sync_formation_spacing"))

    def _sync_dispatch(d: dict):
        act = d.get("action")
        if act == "sigil_exit":
            sigil_exit.set_enabled(bool(d.get("on")))
            return
        if act == "formation":                         # v1.2.0: Sync Bar formation / distance
            multi_sync.set_formation(d.get("formation"), d.get("spacing"))
            return
        if act == "follow":
            multi_sync.toggle_follow()
        elif act == "teleport":
            _t = asyncio.create_task(multi_sync.sync_teleport()); _bg_tasks.add(_t); _t.add_done_callback(_bg_tasks.discard)
        elif act == "interact":
            _t = asyncio.create_task(multi_sync.mass_interact()); _bg_tasks.add(_t); _t.add_done_callback(_bg_tasks.discard)
        elif act == "potion":
            _t = asyncio.create_task(multi_sync.potion_check(bool(d.get("drink"))))
            _bg_tasks.add(_t); _t.add_done_callback(_bg_tasks.discard)
        elif act == "join":
            multi_sync.start_join(d.get("order") or None, float(d.get("delay") or 1.2))
        elif act == "stop":
            multi_sync.stop()
            gui_send_queue.put(shadowgui.GUICommand(shadowgui.GUICommandType.SyncStatus, {"action": "follow", "state": "off"}))

    from src.re_studio.service import REService
    re_service = REService(
        lambda: walker.clients,
        lambda d: gui_send_queue.put(shadowgui.GUICommand(shadowgui.GUICommandType.REResult, d)),
    )
    asyncio.create_task(services.status_loop())
    asyncio.create_task(services.scan())
    services._send_waypoints()
    # walker.clients = []
    global gui_task
    gui_task = asyncio.create_task(handle_gui())
    await asyncio.sleep(2)
    # logger.debug("1")

    async def hooking_logic():
        await asyncio.sleep(0.1)
        _gp0 = ensure_game_path(settings.get_setting("game_path"))
        logger.info(f"Game path (startup): {_gp0}")
        if _gp0.valid:
            settings.set_setting("game_path", str(_gp0.path))
        if not get_all_wizard_handles():
            logger.debug("Waiting for a Wizard101 client to be opened...")
            while not get_all_wizard_handles():
                await asyncio.sleep(1)
        override_wiz_install_using_handle()
        _gp = ensure_game_path(settings.get_setting("game_path"))
        logger.info(f"Game path: {_gp}")
        if _gp.valid:
            settings.set_setting("game_path", str(_gp.path))
        logger.debug(
            "Wizard101 client(s) detected. Hook clients from the Launcher tab."
        )

    await hooking_logic()
    logger.debug("Ready. Hook clients from the Launcher tab.")
    _send_hooked_clients_update()
    initial_setup_complete = True

    # Every action key (incl. kill_tool) is bound only while a Wizard101 window is foreground (foreground_client_switching).
    logger.debug("Hotkeys ready!")
    tool_status = True
    exc = None

    async def tool_active():
        while tool_status:
            await asyncio.sleep(0.1)

    all_tasks = {}

    # Names of always-on tasks that use walker.clients snapshots and must be
    # restarted when the client list changes.
    SNAPSHOT_TASK_NAMES = [
        "anti_afk_loop",
        "is_client_in_combat_loop",
        "entity_detect_combat_loop",
        "potion_usage_loop",
        "drop_logging_loop",
        "anti_afk_questing_loop",
    ]
    SNAPSHOT_TASK_FUNCS = {
        "anti_afk_loop": anti_afk_loop,
        "is_client_in_combat_loop": is_client_in_combat_loop,
        "entity_detect_combat_loop": entity_detect_combat_loop,
        "potion_usage_loop": potion_usage_loop,
        "drop_logging_loop": drop_logging_loop,
        "anti_afk_questing_loop": anti_afk_questing_loop,
    }

    def _restart_always_on_tasks():
        """Cancel and recreate snapshot-based always-on tasks so they pick up new clients."""
        for name in SNAPSHOT_TASK_NAMES:
            old = all_tasks.get(name)
            if old is not None and not old.cancelled():
                old.cancel()
            all_tasks[name] = asyncio.create_task(SNAPSHOT_TASK_FUNCS[name]())

    def _restart_active_toggle_tasks():
        """Cancel and recreate any currently-active toggle tasks so they pick up new clients."""
        global \
            combat_task, \
            dialogue_task, \
            sigil_task, \
            questing_task, \
            speed_task, \
            auto_pet_task

        if combat_task is not None and not combat_task.done() and _combat_optin.COMBAT.enabled:
            combat_task.cancel()
            for c in walker.clients:
                c.combat_status = True
            combat_task = asyncio.create_task(
                try_task_coro(combat_loop, walker.clients, True)
            )

        if dialogue_task is not None and not dialogue_task.cancelled():
            dialogue_task.cancel()
            dialogue_task = asyncio.create_task(
                try_task_coro(dialogue_loop, walker.clients, True)
            )

        if sigil_task is not None and not sigil_task.cancelled():
            sigil_task.cancel()
            for c in walker.clients:
                c.sigil_status = True
            sigil_task = asyncio.create_task(
                try_task_coro(sigil_loop, walker.clients, True)
            )

        if questing_task is not None and not questing_task.cancelled():
            questing_task.cancel()
            for c in walker.clients:
                c.questing_status = True
            questing_task = asyncio.create_task(
                try_task_coro(questing_loop, walker.clients, True)
            )

        if speed_task is not None and not speed_task.cancelled():
            speed_task.cancel()
            speed_task = asyncio.create_task(
                try_task_coro(speed_switching, walker.clients)
            )

        if auto_pet_task is not None and not auto_pet_task.cancelled():
            auto_pet_task.cancel()
            for c in walker.clients:
                c.feeding_pet_status = True
            auto_pet_task = asyncio.create_task(
                try_task_coro(auto_pet_loop, walker.clients, True)
            )

    try:
        all_tasks["foreground_client_switching"] = asyncio.create_task(
            foreground_client_switching()
        )
        all_tasks["assign_foreground_clients"] = asyncio.create_task(
            assign_foreground_clients()
        )
        all_tasks["anti_afk_loop"] = asyncio.create_task(anti_afk_loop())
        all_tasks["is_client_in_combat_loop"] = asyncio.create_task(
            is_client_in_combat_loop()
        )
        all_tasks["entity_detect_combat_loop"] = asyncio.create_task(
            entity_detect_combat_loop()
        )
        all_tasks["potion_usage_loop"] = asyncio.create_task(potion_usage_loop())
        all_tasks["drop_logging_loop"] = asyncio.create_task(drop_logging_loop())
        all_tasks["client_resizing_loop"] = asyncio.create_task(client_resizing_loop())
        all_tasks["character_name_loop"] = asyncio.create_task(character_name_loop())
        all_tasks["anti_afk_questing_loop"] = asyncio.create_task(
            anti_afk_questing_loop()
        )
        all_tasks["tool_active"] = asyncio.create_task(tool_active())
        all_tasks["gui"] = gui_task

        while True:
            pending = [t for t in all_tasks.values() if t is not None and not t.done()]
            if not pending:
                break
            done, _ = await asyncio.wait(pending, return_when=asyncio.FIRST_EXCEPTION)

            should_exit = False
            for t in done:
                exc = t.exception()
                if exc is None:
                    continue
                elif isinstance(exc, shadowgui.ToolClosedException):
                    logger.info("Tool close triggered by user.")
                    should_exit = True
                elif t == all_tasks.get("gui"):
                    # GUI task errors are always fatal
                    logger.opt(exception=exc).error("GUI task crashed")
                    should_exit = True
                else:
                    # Client-dependent task died (memory error, dead process, etc.)
                    # Non-fatal — the client is likely closed
                    task_name = next((k for k, v in all_tasks.items() if v is t), "?")
                    logger.opt(exception=exc).warning(f"Task '{task_name}' ended")
            if should_exit:
                break

    finally:
        for task in all_tasks.values():
            if task is not None and not task.cancelled():
                task.cancel()
        # Also cancel any active toggle tasks
        _combat_optin.COMBAT.disable("shutdown")
        for task in [
            combat_task,
            dialogue_task,
            sigil_task,
            questing_task,
            speed_task,
            auto_pet_task,
            bot_task,
        ]:
            if task is not None and not task.cancelled():
                task.cancel()

        try:
            await services.shutdown()
        except Exception as e:
            logger.opt(exception=e).debug('services shutdown error')
        await tool_finish()
        # Signal GUI thread that unhooking is done so it can exit cleanly
        try:
            gui_send_queue.put(shadowgui.GUICommand(shadowgui.GUICommandType.Close))
        except Exception:
            pass


def bool_to_string(input: bool):
    if input:
        return "Enabled"

    else:
        return "Disabled"


if __name__ == "__main__":
    from src.cli import NO_HOOK_ENV, parse_cli, start_stub_backend

    _no_hook, _smoke_seconds = parse_cli(sys.argv[1:])
    if _no_hook:
        os.environ[NO_HOOK_ENV] = "1"          # also blocks HookHandler in any code path
    current_log = logger.add(
        str(app_dirs.logs_dir() / f"{tool_name} - {generate_timestamp()}.log"),
        encoding="utf-8",
        enqueue=True,
        backtrace=True,
    )

    if _smoke_seconds is not None:             # bundle self-check: the precise collision stack must be importable
        try:
            from src.entity_collision import capability as _collision_capability
            logger.info(f"[smoke] entity_collision {_collision_capability()}")
        except Exception as _e:
            logger.warning(f"[smoke] entity_collision probe failed: {type(_e).__name__}: {_e}")

    # Set up GUI queues before starting anything
    gui_send_queue = queue.Queue()
    recv_queue = queue.Queue()

    # Run async backend in a background thread so the GUI can run on the main thread (required by Qt)
    if _no_hook:
        start_stub_backend(recv_queue, gui_send_queue, logger.warning)
    else:
        backend_thread = threading.Thread(target=lambda: asyncio.run(main()), daemon=True)
        backend_thread.start()

    # Run GUI on the main thread (swap queue order: sending from window = receiving from backend)
    _gui_result = shadowgui.manage_gui(
        recv_queue,
        gui_send_queue,
        theme_dict,
        tool_name,
        tool_version,
        gui_on_top,
        gui_langcode,
        gui_font,
        gui_font_size,
        tool_author,
        settings=settings,
        smoke_test=_smoke_seconds,
    )

    logger.remove(current_log)
    if _smoke_seconds is not None:
        sys.exit(int(_gui_result or 0))
    # GUI is gone: end the process for good (no lingering non-daemon threads / zombie exe).
    # os._exit skips atexit, so a forced close leaves autobot_dirty.json for the next-start recovery.
    try:
        sys.stdout.flush(); sys.stderr.flush()
    except Exception:
        pass
    os._exit(0)
