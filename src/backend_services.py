"""Backend (asyncio worker) services for the erebus shell.

The GUI thread never touches wizwalker/VM objects: it posts GUICommands; this module
runs them on the worker loop and replies with plain-data events/snapshots.
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any, Callable

from loguru import logger

from src import app_dirs, paths, tiling
from src.bot_runner import BotRunner, BotState
from src.gui.commands import GUICommand, GUICommandType
from src.script_scanner import BotScriptScanner, ScriptInfo, read_text
from src.waypoints import WaypointStore

DEFAULT_PROFILES = {
    "Questing": {"bot": "", "combat": "", "speed": 5.0},
    "Farming": {"bot": "", "combat": "", "speed": 5.0},
    "Pet": {"bot": "", "combat": "", "speed": 1.0},
}


def script_to_dict(i: ScriptInfo) -> dict[str, Any]:
    return {"path": str(i.path), "name": i.name, "kind": i.kind, "origin": i.origin, "valid": i.valid,
            "status": i.status, "error": i.error, "error_line": i.error_line, "mtime": i.mtime,
            "preview": i.preview}


class ShellServices:
    def __init__(self, *, settings, get_clients: Callable[[], list], get_foreground: Callable[[], Any],
                 to_gui: Callable[[GUICommandType, Any], None], to_backend: Callable[[GUICommand], None],
                 get_modules: Callable[[], list[str]], get_speed: Callable[[], float | None],
                 get_target: Callable[[], Any] | None = None):
        self.settings = settings
        self._get_clients = get_clients
        self._get_foreground = get_foreground
        self._get_target = get_target or get_foreground       # client the Teleports page acts on
        self._to_gui = to_gui
        self._to_backend = to_backend
        self._get_modules = get_modules
        self._get_speed = get_speed
        self.scanner = BotScriptScanner(extra_dirs=[Path(p) for p in (settings.get_setting("extra_script_dirs") or [])]
                                        + app_dirs.library_script_dirs())
        self.waypoints = WaypointStore()
        self.runner = BotRunner(get_clients, self._on_bot_event)
        self.game_path = paths.ensure_game_path(settings.get_setting("game_path"))
        self._include_unrecognized = False

    # -- events to GUI ---------------------------------------------------------
    def _on_bot_event(self, kind: str, payload: dict):
        self._to_gui(GUICommandType.BotEvent, {"type": kind, **payload})
        if kind == "state":  # keep the legacy Bot tab's status label in sync
            running = payload.get("state") in (BotState.RUNNING.value, BotState.PAUSED.value)
            self._to_gui(GUICommandType.UpdateWindow, ("BotStatus", "Enabled" if running else "Disabled"))

    def _log(self, level: str, msg: str):
        self._on_bot_event("log", {"level": level, "msg": msg, "ts": time.time()})

    # -- scripts ---------------------------------------------------------------
    async def scan(self, include_unrecognized: bool | None = None):
        if include_unrecognized is not None:
            self._include_unrecognized = bool(include_unrecognized)
        items = await asyncio.to_thread(self.scanner.scan, self._include_unrecognized)
        self._to_gui(GUICommandType.ScriptList, [script_to_dict(i) for i in items])
        return items

    async def run_script(self, path: str):
        p = Path(path)
        try:
            text = await asyncio.to_thread(read_text, p)
        except OSError as e:
            self._log("error", f"{p.name}: cannot read file: {e}")
            return
        await self.runner.start(text, p.name)

    async def run_text(self, text: str, name: str = "editor"):
        await self.runner.start(text, name)

    async def import_script(self, path: str):
        try:
            dest = await asyncio.to_thread(self.scanner.import_to_library, Path(path))
            self._log("info", f"imported {Path(path).name} -> {dest}")
        except OSError as e:
            self._log("error", f"import failed: {e}")
        await self.scan()

    # -- hook self-test --------------------------------------------------------
    async def hook_selftest(self):
        clients = list(self._get_clients() or [])
        results: list[tuple[str, bool, str]] = []
        if not clients:
            results.append(("clients", False, "no hooked clients"))
        probes = [
            ("coordinates", lambda c: c.body.position()),
            ("zone", lambda c: c.zone_name()),
            ("combat", lambda c: c.in_battle()),
            ("quest", lambda c: c.quest_position.position()),
            ("stats", lambda c: c.stats.reference_level()),
            ("speed", lambda c: c.client_object.speed_multiplier()),
        ]
        for c in clients:
            title = getattr(c, "title", "?")
            for name, probe in probes:
                try:
                    value = await asyncio.wait_for(probe(c), timeout=3)
                    results.append((f"{title}.{name}", True, str(value)[:60]))
                except Exception as e:
                    results.append((f"{title}.{name}", False, f"{type(e).__name__}: {e}"[:120]))
        self._to_gui(GUICommandType.SelfTestResult, results)

    # -- status ----------------------------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        return {
            "clients": len(self._get_clients() or []),
            "bot": self.runner.status.as_dict(),
            "modules": self._get_modules(),
            "game_path": self.game_path.detail,
            "game_path_valid": self.game_path.valid,
            "speed": self._get_speed(),
            "ts": time.time(),
        }

    async def status_loop(self):
        tick = 0
        while True:
            try:
                if tick % 15 == 0:  # re-resolve occasionally (client opened, path fixed)
                    self.game_path = await asyncio.to_thread(paths.ensure_game_path, self.settings.get_setting("game_path"))
                tick += 1
                self._to_gui(GUICommandType.StatusSnapshot, self.snapshot())
            except Exception as e:  # status must never take the worker down
                logger.debug(f"status_loop: {e!r}")
            await asyncio.sleep(1)

    # -- waypoints -------------------------------------------------------------
    def _send_waypoints(self):
        self._to_gui(GUICommandType.WaypointList, [w.__dict__ for w in self.waypoints.all()])

    async def save_waypoint(self, name: str):
        c = self._get_foreground()
        if c is None:
            self._log("error", "waypoint: no foreground client")
            return
        try:
            pos = await c.body.position()
            zone = await c.zone_name() or ""
            w = self.waypoints.save(name, zone, pos.x, pos.y, pos.z)
            self._log("info", f"waypoint saved: {w.name} @ {w.zone} ({w.x:.0f}, {w.y:.0f}, {w.z:.0f})")
        except Exception as e:
            self._log("error", f"waypoint save failed: {type(e).__name__}: {e}")
        self._send_waypoints()

    def delete_waypoint(self, name: str):
        if not self.waypoints.delete(name):
            self._log("warn", f"waypoint not found: {name}")
        self._send_waypoints()

    async def teleport_waypoint(self, name: str):
        from wizwalker import XYZ
        w = self.waypoints.get(name)
        c = self._get_foreground()
        if w is None:
            self._log("error", f"waypoint not found: {name}")
        elif c is None:
            self._log("error", "teleport: no foreground client")
        else:
            try:
                zone = await c.zone_name() or ""
                if w.zone and zone and zone != w.zone:
                    self._log("warn", f"waypoint '{w.name}' is in {w.zone}, you are in {zone}; teleport skipped")
                else:
                    await c.teleport(XYZ(w.x, w.y, w.z))
                    self._log("info", f"teleported to {w.name}")
            except Exception as e:
                self._log("error", f"teleport failed: {type(e).__name__}: {e}")

    # -- teleports page (World -> Zone -> Waypoint) ---------------------------------
    async def teleport_to(self, d: dict):
        from wizwalker import XYZ
        from src.teleports import check_zone
        name, expected = str(d.get("name", "")), str(d.get("zone", ""))
        res = {"name": name, "expected": expected, "current": ""}
        c = self._get_target()
        if c is None:
            self._to_gui(GUICommandType.TeleportResult, {**res, "code": "no_client"})
            return
        try:
            current = await c.zone_name() or ""
            res["current"] = current
            if check_zone(current, expected) == "mismatch" and not d.get("force"):
                self._log("warn", f"teleport '{name}': waypoint zone {expected}, current zone {current}; skipped")
                self._to_gui(GUICommandType.TeleportResult, {**res, "code": "zone_mismatch"})
                return
            yaw = d.get("yaw")
            await c.teleport(XYZ(float(d["x"]), float(d["y"]), float(d["z"])), yaw=None if yaw is None else float(yaw))
            self._log("info", f"teleported to {name}")
            self._to_gui(GUICommandType.TeleportResult, {**res, "code": "ok"})
        except Exception as e:
            self._log("error", f"teleport failed: {type(e).__name__}: {e}")
            self._to_gui(GUICommandType.TeleportResult, {**res, "code": "error", "error": str(e)})

    async def current_pos(self, ctx: dict):
        c = self._get_target()
        if c is None:
            self._to_gui(GUICommandType.CurrentPosReply, {"ok": False, "code": "no_client", "ctx": ctx})
            return
        try:
            pos = await c.body.position()
            yaw = await c.body.yaw()
            zone = await c.zone_name() or ""
            self._to_gui(GUICommandType.CurrentPosReply, {"ok": True, "ctx": ctx, "zone": zone, "x": pos.x, "y": pos.y,
                                                          "z": pos.z, "yaw": yaw})
        except Exception as e:
            self._log("error", f"read position failed: {type(e).__name__}: {e}")
            self._to_gui(GUICommandType.CurrentPosReply, {"ok": False, "code": "error", "ctx": ctx, "error": str(e)})

    # -- profiles --------------------------------------------------------------
    def profiles(self) -> dict[str, dict]:
        stored = self.settings.get_setting("profiles") or {}
        merged = {k: dict(v) for k, v in DEFAULT_PROFILES.items()}
        for k, v in stored.items():
            merged.setdefault(k, {}).update(v)
        return merged

    async def apply_profile(self, name: str):
        prof = self.profiles().get(name)
        if prof is None:
            self._log("error", f"unknown profile: {name}")
            return
        self.settings.set_setting("active_profile", name)
        self._to_backend(GUICommand(GUICommandType.UpdateSettings, {"speed_multiplier": float(prof.get("speed", 5.0))}))
        combat = prof.get("combat")
        if combat and Path(combat).is_file():
            self._to_backend(GUICommand(GUICommandType.SetPlaystyles, await asyncio.to_thread(read_text, Path(combat))))
        self._log("info", f"profile '{name}' applied (speed x{prof.get('speed')}, combat={'set' if combat else 'default'})")
        if prof.get("bot") and Path(prof["bot"]).is_file():
            await self.run_script(prof["bot"])

    # -- tiling ----------------------------------------------------------------
    async def tile(self, preset: str, monitor: int = 0):
        from src.client_resizing import set_window_placement
        clients = list(self._get_clients() or [])
        monitors = await asyncio.to_thread(tiling.monitor_work_areas)
        if not clients or not monitors:
            self._log("warn", "tile: no hooked clients or no monitor info")
            return
        work = monitors[monitor] if 0 <= monitor < len(monitors) else monitors[0]
        try:
            rects = tiling.compute_tiles(preset, work, len(clients))
        except ValueError as e:
            self._log("error", str(e))
            return
        for c, r in zip(clients, rects):
            try:
                set_window_placement(c.window_handle, r.x, r.y, r.w, r.h, True)
            except Exception as e:
                self._log("error", f"tile {getattr(c, 'title', '?')}: {type(e).__name__}: {e}")
        self._log("info", f"tiled {len(clients)} client(s): {preset} on monitor {monitor + 1}")

    # -- shutdown --------------------------------------------------------------
    async def shutdown(self):
        await self.runner.stop()
