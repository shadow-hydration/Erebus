"""Headless GUI smoke: builds the real window offscreen, feeds events, checks no exception/crash."""
import os, sys, threading, time, queue, tempfile
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["EREBUS_HOME"] = tempfile.mkdtemp(prefix="sh_smoke_")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src.settings_manager import SettingsManager, DEFAULT_THEME
from src.gui.commands import GUICommand, GUICommandType as T
from src import gui

settings = SettingsManager()
to_backend, to_gui = queue.Queue(), queue.Queue()
errors = []

def driver():
    try:
        time.sleep(2.0)
        to_gui.put(GUICommand(T.ScriptList, [{"path": "C:/x/a.txt", "name": "a.txt", "kind": "Bot Script (ShadowLang)", "origin": "DOWNLOADS",
            "valid": True, "status": "OK", "error": None, "error_line": None, "mtime": time.time(), "preview": ["setvar A = True", "sleep 1"]}]))
        to_gui.put(GUICommand(T.BotEvent, {"type": "state", "state": "running", "name": "a.txt", "line": 42}))
        to_gui.put(GUICommand(T.BotEvent, {"type": "log", "level": "error", "msg": "a.txt:42: VMError: boom", "ts": time.time()}))
        to_gui.put(GUICommand(T.SelfTestResult, [("p1.coordinates", True, "XYZ(1,2,3)"), ("p1.quest", False, "HookNotActive")]))
        to_gui.put(GUICommand(T.WaypointList, [{"name": "home", "zone": "WizardCity/Ravenwood", "x": 1.0, "y": 2.0, "z": 3.0}]))
        to_gui.put(GUICommand(T.StatusSnapshot, {"clients": 2, "bot": {"state": "running", "name": "a.txt", "line": 42}, "modules": ["combat"],
            "game_path": "OK", "game_path_valid": True, "speed": 2.5}))
        to_gui.put(GUICommand(T.UpdateHookedClients, {
            "hooked": [{"title": "Erebus-1", "handle": 101, "account_nick": "main", "pid": 11,
                        "label": "P1", "character": "Ana", "hook_state": "ok", "hook_error": ""}],
            "unmanaged": [202, 303], "hooking": [], "launching": [{"nick": "alt", "status": "launching"}],
            "managed_accounts": ["main"], "hook_failed": {303: {"title": "Wizard101", "pid": 33, "error": "restart the client"}}}))
        to_gui.put(GUICommand(T.ClientStatus, [{"hwnd": 101, "zone": "WizardCity/WC_Ravenwood", "combat": True, "freecam": False, "speed": True}]))
        from src.re_studio import mock as re_mock
        for op in ("modules", "entities", "behaviors", "memory", "ui_tree", "health"):     # RE Studio renders every reply
            to_gui.put(GUICommand(T.REResult, {"id": 0, "op": op, "pid": 11, "ok": True, "data": re_mock.reply(op, {"address": 4096})}))
        to_gui.put(GUICommand(T.REResult, {"id": 0, "op": "memory", "pid": 11, "ok": False, "error": "MemoryReadError: zone change"}))
        to_gui.put(GUICommand(T.UpdateWindow, ("CamXInput", "12.5")))
        to_gui.put(GUICommand(T.UpdateWindow, ("FlythroughStatus", "Enabled")))
        to_gui.put(GUICommand(T.UpdateWindow, ("bot_creator", "sleep 1")))
        to_gui.put(GUICommand(T.UpdateWindow, ("combat_config", "cfg")))
        to_gui.put(GUICommand(T.UpdateWindow, ("BotStatus", "Enabled")))
        to_gui.put(GUICommand(T.UpdateWindow, ("XInput", "1.5")))
        to_gui.put(GUICommand(T.UpdateWindow, ("WorldInput", "Krokotopia")))
        to_gui.put(GUICommand(T.CopyConsole))                       # Copia log must work with the new Console page
        to_gui.put(GUICommand(T.UpdateConsole))
        from loguru import logger
        logger.warning("smoke console line")
        to_gui.put(GUICommand(T.UpdateWindow, ("calc_school", "Fire")))
        to_gui.put(GUICommand(T.UpdateWindowValues, ("EnemyInput", ["a", "b"])))
        to_gui.put(GUICommand(T.UpdateWindow, ("stat_viewer", [{"key": "est_dmg", "label": "Est", "value": "9 vs Boss"},
                                                                 {"key": "name", "label": "Name", "value": "Ana - L1"}])))
        time.sleep(1.0)
        # expect the GUI to have asked for a scan at startup
        got = []
        while not to_backend.empty():
            got.append(to_backend.get().com_type)
        assert T.ScanScripts in got, got
        to_gui.put(GUICommand(T.Close))
    except Exception as e:
        errors.append(e)
        to_gui.put(GUICommand(T.Close))

threading.Thread(target=driver, daemon=True).start()
gui.manage_gui(to_backend, to_gui, dict(DEFAULT_THEME), "Erebus", "1.0.0", True, os.environ.get("SMOKE_LANG", "en"), "Segoe UI", 9, "local", settings=settings)
if errors:
    raise errors[0]
print("GUI SMOKE OK")
