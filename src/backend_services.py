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


HOOK_WAIT_ERRORS = ("HookNotActive", "HookNotReady")
READY_ATTEMPTS, READY_DELAY_S = 5, 0.8          # ~4 s: covers the 1.5 s gap seen before _auto_hook_client finishes


def hook_not_ready(e: BaseException) -> bool:
    """A read raced the hook installation (client still hooking): wait / retry, not an error to log."""
    return type(e).__name__ in HOOK_WAIT_ERRORS


async def when_hooked(read, attempts: int = READY_ATTEMPTS, delay: float = READY_DELAY_S):
    """Run `read()` once the client's hooks are installed: HookNotActive / HookNotReady -> short sleep and retry.
    Re-raises the last hook error when the hooks never came up (the caller answers `not_ready`, silently)."""
    for i in range(attempts):
        try:
            return await read()
        except Exception as e:
            if not hook_not_ready(e) or i == attempts - 1:
                raise
            await asyncio.sleep(delay)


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
        # v1.3.0: Documents\Script is the script library (created + seeded + old bots copied on start). The bundled
        # scripts / bot templates are seeded there, so only the bundled combat configs are scanned in place; if the
        # folder cannot be created, the old layout (%APPDATA%\erebus\bots + every bundled folder) is used.
        from src import script_dirs
        prep = script_dirs.prepare()
        self.scripts_dir = prep.folder if prep.ok else None
        bundled = app_dirs.library_script_dirs()
        if self.scripts_dir is not None:
            bundled = [d for d in bundled if d.name not in script_dirs.SEED_SUBDIRS]
        self.scanner = BotScriptScanner(library=self.scripts_dir,
                                        extra_dirs=[Path(p) for p in (settings.get_setting("extra_script_dirs") or [])]
                                        + bundled)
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

    def _orbit_info(self):
        """v1.1.3: Spectator orbit circle + camera for the Radar overlay (`self.orbit` = the CombatOrbit, set by erebus)."""
        orbit = getattr(self, "orbit", None)
        try:
            return orbit.radar_info() if orbit is not None else None
        except Exception:
            return None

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
        from src.erebus_core import XYZ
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
        from src.erebus_core import XYZ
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
            await self._do_teleport(c, XYZ(float(d["x"]), float(d["y"]), float(d["z"])),
                                    None if yaw is None else float(yaw), bool(d.get("safe")))
            self._log("info", f"teleported to {name}")
            self._to_gui(GUICommandType.TeleportResult, {**res, "code": "ok"})
        except Exception as e:
            self._log("error", f"teleport failed: {type(e).__name__}: {e}")
            self._to_gui(GUICommandType.TeleportResult, {**res, "code": "error", "error": str(e)})

    async def _do_teleport(self, c, xyz, yaw, safe: bool):
        if safe:                                     # direct -> navmesh -> spiral: avoids ending up inside walls
            from src.teleport_math import navmap_tp
            await navmap_tp(c, xyz)
            if yaw is not None:
                await c.body.write_yaw(yaw)
        else:
            await c.teleport(xyz, yaw=yaw)

    # -- live world list (OrderedWorlds) ----------------------------------------------
    async def worlds(self, ctx: dict | None = None):
        from src import worlds as W
        c = self._get_target()
        if c is None:
            return
        try:
            names = await asyncio.wait_for(W.read_live_worlds(c), timeout=8)
        except Exception as e:
            self._log("warn", f"world list read failed: {type(e).__name__}: {e}")
            return
        if names:
            W.set_live(names)
            self._to_gui(GUICommandType.Worlds, names)

    # -- live points of the current zone ---------------------------------------------
    async def zone_pois(self, ctx: dict | None = None):
        from src.zone_poi import MapData, build_pois, read_live_pois
        c = self._get_target()
        if c is None:
            self._to_gui(GUICommandType.ZonePOIs, {"ok": False, "code": "no_client", "zone": "", "pois": []})
            return
        try:
            zone = await when_hooked(c.zone_name) or ""
            pos = None
            try:
                p = await c.body.position()
                pos = (p.x, p.y, p.z)
            except Exception:
                pass
            live, live_ok = [], True
            try:
                live = await asyncio.wait_for(read_live_pois(c), timeout=10)
            except Exception as e:                   # the map data still gives exits / spiral doors
                live_ok = False
                self._log("warn", f"zone scan failed: {type(e).__name__}: {e}")
            if not hasattr(self, "_map"):
                self._map = await asyncio.to_thread(MapData)
            pois = build_pois(zone, pos, live, self._map.pois(zone))
            self._to_gui(GUICommandType.ZonePOIs, {"ok": True, "zone": zone, "live": live_ok, "pos": pos,
                                                   "pois": [p.to_dict() for p in pois]})
        except Exception as e:
            if hook_not_ready(e):                    # still hooking: the page retries on the next zone / status tick
                logger.debug(f"zone POIs deferred: {type(e).__name__}: {e}")
                self._to_gui(GUICommandType.ZonePOIs, {"ok": False, "code": "not_ready", "zone": "", "pois": []})
                return
            self._log("error", f"zone POI read failed: {type(e).__name__}: {e}")
            self._to_gui(GUICommandType.ZonePOIs, {"ok": False, "code": "error", "zone": "", "pois": []})

    # -- radar: player / other clients / zone entities / quest goal ---------------------------
    RADAR_SCAN_LIMIT = 400

    async def _radar_classify(self, e, name: str, rules) -> str | None:
        """Category of an entity; behaviours + NPC template are read once per template name (cached)."""
        from src import radar as R
        cache = self.__dict__.setdefault("_radar_cls", {})
        if name in cache:
            return cache[name]
        cat = R.classify_entity(name, rules=rules)
        if cat is None or cat == R.NPC:                       # names alone are inconclusive: look at the behaviours
            behaviors, boss, health = (), False, 0
            try:
                behaviors = await asyncio.wait_for(e.list_behavior_names(), 1.5)
                if "NPCBehavior" in behaviors:
                    tmpl = await e.fetch_npc_behavior_template()
                    if tmpl is not None:
                        health = int(await tmpl.starting_health() or 0)
                        boss = bool(await tmpl.boss_mob())
            except Exception:
                pass
            cat = R.classify_entity(name, behaviors=behaviors, boss=boss, health=health, rules=rules)
        if len(cache) > 4000:
            cache.clear()
        cache[name] = cat
        return cat

    async def _radar_own(self) -> tuple[set, list]:
        """Global ids + positions of every hooked client: never reported as 'Other players'."""
        gids, pos = set(), []
        for cl in list(self._get_clients() or []):
            try:
                gids.add(int(await cl.client_object.global_id_full()))
            except Exception:
                pass
            try:
                p = await cl.body.position()
                pos.append((float(p.x), float(p.y), float(p.z)))
            except Exception:
                pass
        return gids, pos

    async def _radar_scan(self, c, zone: str) -> list:
        from src import radar as R
        rules = self.__dict__.get("_radar_rules")
        if rules is None:
            rules = self._radar_rules = R.RadarRules.load(app_dirs.app_data_dir() / "radar_rules.json")
        out = []
        own_gids, own_pos = await self._radar_own()
        for e in list(await c.get_base_entity_list() or [])[: self.RADAR_SCAN_LIMIT]:
            try:
                name = await e.object_name() or ""
                if name == R.PLAYER_TEMPLATE:            # v1.1.2: wizards of other people (same reads as any entity)
                    loc = await e.location()
                    gid = int(await e.global_id_full() or 0)
                    xyz = (float(loc.x), float(loc.y), float(loc.z))
                    if R.is_other_player(name, gid, xyz, own_gids, own_pos):
                        out.append(R.RadarEntity(f"p:{gid}", "", R.OTHER_PLAYER, *xyz, zone=zone))
                    continue
                cat = await self._radar_classify(e, name, rules)
                if cat is None:
                    continue
                disp = ""
                try:
                    disp = await e.display_name() or ""
                except Exception:
                    pass
                from src.zone_poi import clean_name
                loc = await e.location()
                gid = await e.global_id_full()
                out.append(R.RadarEntity(f"e:{gid}", clean_name(name, disp), cat, float(loc.x), float(loc.y),
                                         float(loc.z), zone=zone))
            except Exception:
                continue
        return out

    @staticmethod
    async def _body_yaw(c) -> float:
        """Heading of a client's body. `orientation()` resolves the IT layout (fields shifted after the position, the
        same read the status bar uses); the fixed-offset `yaw()` is only a fallback. Non-finite values become 0."""
        import math
        yaw = None
        try:
            yaw = float((await c.body.orientation()).yaw)
        except Exception:
            try:
                yaw = float(await c.body.yaw())
            except Exception:
                yaw = None
        return yaw if yaw is not None and math.isfinite(yaw) else 0.0

    async def radar_snapshot(self, ctx: dict | None = None):
        from src import radar as R
        ctx = ctx or {}
        try:
            c = self._get_target()
        except Exception:
            c = None
        if c is None:
            self._to_gui(GUICommandType.RadarSnapshot, {"ok": False, "code": "no_client"})
            return
        try:
            zone = await c.zone_name() or ""
            p = await c.body.position()
            yaw = await self._body_yaw(c)
            title = str(getattr(c, "title", "") or "")
            player = R.RadarEntity("player", title or "player", R.PLAYER, float(p.x), float(p.y), float(p.z), yaw, zone)
            allies = []
            for other in list(self._get_clients() or []):
                if other is c:
                    continue
                try:
                    if (await other.zone_name() or "") != zone:
                        continue
                    op = await other.body.position()
                    allies.append(R.RadarEntity(f"client:{getattr(other, 'process_id', id(other))}",
                                                str(getattr(other, "title", "") or "client"), R.ALLY, float(op.x),
                                                float(op.y), float(op.z), await self._body_yaw(other), zone))
                except Exception:
                    continue
            quest = None
            try:
                q = await asyncio.wait_for(c.quest_position.position(), 1.0)
                if q is not None and any((q.x, q.y, q.z)):
                    quest = R.RadarEntity("quest", "quest", R.QUEST, float(q.x), float(q.y), float(q.z), zone=zone)
            except Exception:
                pass
            cached = self.__dict__.get("_radar_ents")
            rescan = ctx.get("full", True) or cached is None or cached[0] != (id(c), zone)
            if rescan and not self.__dict__.get("_radar_busy"):
                self._radar_busy = True
                try:
                    ents = await asyncio.wait_for(self._radar_scan(c, zone), 8)
                    cached = self._radar_ents = ((id(c), zone), ents)
                except Exception as e:
                    self._log("warn", f"radar scan failed: {type(e).__name__}: {e}")
                finally:
                    self._radar_busy = False
            ents = cached[1] if cached and cached[0] == (id(c), zone) else []
            self._to_gui(GUICommandType.RadarSnapshot, {
                "ok": True, "zone": zone, "player": player.to_dict(), "allies": [a.to_dict() for a in allies],
                "quest": quest.to_dict() if quest else None, "entities": [e.to_dict() for e in ents], "ts": time.time(),
                "orbit": self._orbit_info()})
        except Exception as e:
            self._to_gui(GUICommandType.RadarSnapshot, {"ok": False, "code": "error", "error": f"{type(e).__name__}: {e}"})

    async def _radar_state(self, c):
        """(zone, in_combat, loading, position) for the guard; unreadable parts are conservative."""
        zone = await c.zone_name() or ""
        try:
            combat = bool(await c.in_battle())
        except Exception:
            combat = True
        try:
            loading = bool(await c.is_loading())
        except Exception:
            loading = False
        p = await c.body.position()
        return zone, combat, loading, (float(p.x), float(p.y), float(p.z))

    async def radar_teleport(self, d: dict):
        from src import radar as R
        from src.erebus_core import XYZ
        name = str(d.get("name", ""))
        reply = lambda code: self._to_gui(GUICommandType.RadarAction, {"action": "teleport", "code": code, "name": name})
        c = self._get_target()
        if c is None:
            reply("no_client")
            return
        try:
            zone, combat, loading, pos = await self._radar_state(c)
            code = R.teleport_guard(d, current_zone=zone, in_combat=combat, player_pos=pos, loading=loading)
            if code != "ok":
                self._log("warn", f"radar teleport to '{name}' refused: {code}")
                reply(code)
                return
            await self._do_teleport(c, XYZ(*R.landing_point(R.RadarEntity.from_dict(d))), None, True)
            self._log("info", f"radar: teleported to {name}")
            reply("ok")
        except Exception as e:
            self._log("error", f"radar teleport failed: {type(e).__name__}: {e}")
            reply("error")

    async def radar_freecam(self, d: dict):
        from src import radar as R
        from src.erebus_core import XYZ
        name = str(d.get("name", ""))
        reply = lambda code: self._to_gui(GUICommandType.RadarAction, {"action": "freecam", "code": code, "name": name})
        c = self._get_target()
        fc = getattr(self, "freecam", None)
        if c is None or fc is None:
            reply("no_client")
            return
        try:
            zone, _combat, loading, pos = await self._radar_state(c)
            code = R.teleport_guard(d, current_zone=zone, in_combat=False, player_pos=pos, loading=loading,
                                    max_distance=float("inf"))              # the camera may look anywhere in the zone
            if code != "ok":
                reply(code)
                return
            if not fc.on and not await fc.toggle("radar"):
                reply("freecam_failed")
                return
            target = fc.client or c
            cam = await target.game_client.free_camera_controller()
            eye, yaw, pitch = R.freecam_pose(R.RadarEntity.from_dict(d))
            await cam.write_position(XYZ(*eye))
            await cam.write_yaw(yaw)
            await cam.write_pitch(pitch)
            reply("ok")
        except Exception as e:
            self._log("error", f"radar freecam failed: {type(e).__name__}: {e}")
            reply("error")

    # -- Deck Viewer (v1.1.2): equipped deck + Treasure Card book, read only ---------------------------
    DECK_BUDGET_S = 20.0

    def _deck_catalog(self):
        from src.deck_view import SpellCatalog
        root = getattr(self.game_path, "path", None)
        cat = self.__dict__.get("_deck_cat")
        if cat is None or cat.install != (None if root is None else Path(root)):
            cat = self._deck_cat = SpellCatalog(root)
        return cat

    async def deck_snapshot(self, ctx: dict | None = None):
        """Always answers exactly once with a DeckSnapshot: ok | no_client | not_ready (hooks still coming up:
        silent, the page retries) | timeout | error."""
        from src import deck_view as DV, i18n
        try:
            c = self._get_target()
        except Exception:
            c = None
        if c is None:
            self._to_gui(GUICommandType.DeckSnapshot, {"ok": False, "code": "no_client"})
            return
        title = str(getattr(c, "title", "") or "")
        try:
            snap = await asyncio.wait_for(
                when_hooked(lambda: DV.read_deck(c, self._deck_catalog(), DV.wad_locale(i18n.get_language()))),
                self.DECK_BUDGET_S)
            snap["client"] = title
            self._to_gui(GUICommandType.DeckSnapshot, snap)
        except Exception as e:
            if hook_not_ready(e):
                logger.debug(f"deck deferred: {type(e).__name__}: {e}")
                self._to_gui(GUICommandType.DeckSnapshot, {"ok": False, "code": "not_ready", "client": title})
                return
            code = "timeout" if isinstance(e, TimeoutError) else "error"
            self._log("warn", f"deck read {code}: {type(e).__name__}: {e}")
            self._to_gui(GUICommandType.DeckSnapshot, {"ok": False, "code": code, "client": title,
                                                       "error": f"{type(e).__name__}: {e}"[:200]})

    # -- engine health dashboard -----------------------------------------------------------------
    HEALTH_BUDGET_S = 20.0          # whole Engine Health check; the dashboard watchdog (UI) gives up a bit later
    HEALTH_ROWS_S = 15.0            # offset / AOB rows
    HEALTH_WORLDS_S = 6.0           # OrderedWorlds read

    async def engine_health(self, ctx: dict | None = None):
        """Always answers exactly once: a result, or a timeout / error reply carrying the partial rows, so the
        dashboard can never stay on "Checking..." (v1.1.0 bug) and the diagnostic report is always copyable."""
        from src import engine_health as EH
        try:
            c = self._get_target()
        except Exception:
            c = None
        if c is None:
            tiles = EH.aggregate(profile=None, hooks=None, hook_errors=None, rows=None, worlds=None)
            self._to_gui(GUICommandType.EngineHealth, {"ok": False, "code": "no_client", "tiles": tiles,
                                                       "overall": EH.overall(tiles), "report": EH.report_text(tiles, None)})
            return
        label = f"({getattr(c, 'title', '')} pid {getattr(c, 'process_id', '?')})"
        partial: list = []
        try:
            reply = await asyncio.wait_for(self._engine_health(c, partial, label), self.HEALTH_BUDGET_S)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            code = "timeout" if isinstance(e, TimeoutError) else "error"
            err = f"{type(e).__name__}: {e}"[:200] if code == "error" else f"no result within {self.HEALTH_BUDGET_S:g} s"
            self._log("warn", f"engine health {code}: {err}")
            rows = list(partial) or None
            tiles = EH.aggregate(profile=None, hooks=None, hook_errors=None, rows=rows, worlds=None)
            reply = {"ok": False, "code": code, "error": err, "tiles": tiles, "overall": EH.overall(tiles),
                     "report": EH.report_text(tiles, rows, label) + f"\n\n{code}: {err}"}
        self._to_gui(GUICommandType.EngineHealth, reply)

    async def _engine_health(self, c, partial: list, label: str) -> dict:
        from src import engine_health as EH
        profile = hooks = errors = None
        try:                                     # exe hash + profile file: blocking I/O, off the event loop
            from src.erebus_core import discovery
            prof = await asyncio.to_thread(discovery.profile_for_process, getattr(c.hook_handler, "process", None))
            profile = prof.summary() if prof is not None else None
        except Exception as e:
            self._log("warn", f"engine health: build profile: {type(e).__name__}: {e}")
        try:
            from src.erebus_core.hooks import HookManager
            hm = HookManager(c.hook_handler)
            hooks, errors = hm.status(), dict(getattr(c.hook_handler, "hook_errors", {}) or {})
        except Exception as e:
            errors = {"HookManager": f"{type(e).__name__}"}

        async def _rows():
            from src.re_studio import readers
            try:
                return await asyncio.wait_for(readers.health_check(c, False, on_rows=lambda r: partial.__setitem__(
                    slice(None), list(r))), self.HEALTH_ROWS_S)
            except Exception as e:
                self._log("warn", f"engine health: offset check: {type(e).__name__}: {e}")
                return list(partial)

        async def _worlds():
            from src import worlds as W
            try:
                return len(await asyncio.wait_for(W.read_live_worlds(c), self.HEALTH_WORLDS_S) or []), ""
            except Exception as e:
                return None, f"{type(e).__name__}: {e}"[:120]

        rows, (worlds, worlds_err) = await asyncio.gather(_rows(), _worlds())   # concurrent: worst case = slowest one
        tiles = EH.aggregate(profile=profile, hooks=hooks, hook_errors=errors, rows=rows, worlds=worlds,
                             worlds_error=worlds_err)
        return {"ok": True, "tiles": tiles, "overall": EH.overall(tiles), "report": EH.report_text(tiles, rows, label)}

    # -- storyline progress: raw quest identifiers only; counting happens in the GUI (src.quest_progress) ------
    QP_CACHE_S = 30.0               # re-read the active quest list at most every 30 s while zone / tracked quest hold
    QP_NAMES_S = 5.0                # budget for resolving the game's display names (zone wad + lang file, cached)

    async def _qp_names(self, zone: str) -> dict:
        """Game display names (UI language) for the HUD counters: the world and the zone the side-quest count refers
        to (an interior counts with its parent zone). {'world': str|None, 'zone': str|None}; cached per zone."""
        from src import i18n, quest_counts as QC
        lang = i18n.get_language() or "en"
        locale = "en-US" if lang.startswith("en") else lang
        cache = self.__dict__.setdefault("_qp_names_cache", {})
        ck = (zone, locale)
        if ck in cache:
            return cache[ck]
        cat = self.__dict__.get("_qp_catalog")
        if cat is None:
            cat = self._qp_catalog = QC.Catalog.load()
        c = QC.counts(cat, zone)
        world_seg = QC.world_dir(zone)
        zone_path = f"{world_seg}/{c['zone_dir']}" if c.get("zone_dir") else zone

        has_sub = bool(QC.sub_zone(zone, c.get("zone_dir") or ""))

        def _resolve():
            from src import entity_collision as EC
            out = {"world": EC.get_world_display_name(world_seg, locale) if world_seg else None,
                   "zone": EC.get_zone_display_name(zone_path, locale) if zone_path else None}
            if has_sub:                       # v1.3.0: the interior's own name, shown as `Zone (Interior)`
                try:
                    sub = EC.get_zone_display_name(zone, locale)
                except Exception:
                    sub = None
                if sub:                       # else the GUI uses the cleaned folder name ('Skall of War')
                    out["sub"] = sub
            return out
        try:
            names = await asyncio.wait_for(asyncio.to_thread(_resolve), self.QP_NAMES_S)
        except Exception as e:
            logger.debug(f"quest progress: display names unavailable: {type(e).__name__}: {e}")
            return {"world": None, "zone": None}                  # not cached: retried with the next poll
        cache[ck] = names
        return names

    async def _qp_character(self, c) -> tuple[int | None, str]:
        """v1.2.1: (character id, wizard name) of the client: the local completed-quest tracker is per character.
        Both are best effort (None / '' when unreadable); nothing is logged with the name."""
        cid = None
        try:
            from src import character_name as CN
            cid = await CN._character_id(c)
        except Exception:
            cid = None
        name = ""
        try:
            from src.client_registry import registry
            e = registry.get(getattr(c, "window_handle", 0))
            name = (e.character if e else "") or ""
        except Exception:
            name = ""
        return (cid if isinstance(cid, int) and cid > 0 else None), name

    async def _qp_titles(self, keys: list[str]) -> dict:
        """Quest titles (UI language) of the active quests for the Quests page; {} when the lang files are not
        readable. Runs in a thread with the display-name budget."""
        from src import i18n, entity_collision as EC
        lang = i18n.get_language() or "en"
        locale = "en-US" if lang.startswith("en") else lang

        def _resolve():
            if not EC._resolver._initialize():
                return {}
            with EC._resolver._lock:
                return {k: v for k in keys if k and (v := EC._resolver._resolve_lang(k, locale))}
        try:
            return await asyncio.wait_for(asyncio.to_thread(_resolve), self.QP_NAMES_S)
        except Exception:
            return {}

    QP_GOALS_MAX = 6
    QP_ARGS_MAX = 6

    async def _qp_goals(self, q) -> list[dict]:
        """v1.2.4 (Boss Rules popup): the tracked quest's goals - lang key, text in the UI language, madlib arguments
        (raw and resolved; a target creature is often a lang key there) and the raw status flag. Read only, best
        effort: a goal that cannot be read is skipped, never invented."""
        from src import boss_rules as BR
        out: list[dict] = []
        try:
            goals = await asyncio.wait_for(q.goal_data(), 2.0)
        except Exception:
            return out
        for gid, g in list((goals or {}).items())[:self.QP_GOALS_MAX]:
            item = {"id": int(gid), "key": "", "status": None, "args": []}
            try:
                k = await g.name_lang_key()
                item["key"] = k if isinstance(k, str) and k.isprintable() else ""
            except Exception:
                pass
            try:
                item["status"] = bool(await g.goal_status())
            except Exception:
                pass
            try:
                for a in (await (await g.madlib_block()).entries())[:self.QP_ARGS_MAX]:
                    v = await a.maybe_data_str()
                    if isinstance(v, str) and v.strip() and v.isprintable() and len(v) <= 120:
                        item["args"].append(v.strip())
            except Exception:
                pass
            out.append(item)
        keys = [g["key"] for g in out if g["key"]] + [a for g in out for a in g["args"] if BR.is_lang_key(a)]
        texts = await self._qp_titles(keys) if keys else {}
        for g in out:
            if texts.get(g["key"]):
                g["text"] = texts[g["key"]]
            g["arg_text"] = [texts.get(a, a) for a in g["args"]]
        return out

    async def quest_progress(self, ctx: dict | None = None):
        c = self._get_target()
        if c is None:
            self._to_gui(GUICommandType.QuestProgress, {"ok": False, "code": "no_client", "zone": "", "tracked": None, "active": []})
            return
        try:
            zone = await when_hooked(c.zone_name) or ""
            qid = await when_hooked(c.quest_id)
            cid, cname = await self._qp_character(c)
            try:
                goal = await asyncio.wait_for(c.goal_id(), 2.0)      # v1.2.4: a new goal re-reads the goal text
            except Exception:
                goal = None
            key = (id(c), zone, qid, cid, goal)
            fresh = time.monotonic() - getattr(self, "_qp_at", 0.0) < self.QP_CACHE_S
            if getattr(self, "_qp_last", None) == key and getattr(self, "_qp_cache", None) and fresh:
                self._to_gui(GUICommandType.QuestProgress, self._qp_cache)
                return
            active, tracked, tracked_q = [], None, None
            for k, q in (await (await c.quest_manager()).quest_data()).items():
                item = {"id": int(k), "key": await q.name_lang_key(), "mainline": bool(await q.mainline())}
                active.append(item)
                if int(k) == qid:
                    tracked, tracked_q = item, q
            titles = await self._qp_titles([a["key"] for a in active])
            for a in active:
                if titles.get(a["key"]):
                    a["title"] = titles[a["key"]]
            if tracked_q is not None:
                tracked["goals"] = await self._qp_goals(tracked_q)
            names = await self._qp_names(zone)
            self._qp_last, self._qp_at = key, time.monotonic()
            self._qp_cache = {"ok": True, "zone": zone, "tracked": tracked, "active": active, "names": names,
                              "character_id": cid, "character": cname}
            self._to_gui(GUICommandType.QuestProgress, self._qp_cache)
        except Exception as e:
            if hook_not_ready(e):                    # still hooking: the badge polls again in 5 s
                logger.debug(f"quest progress deferred: {type(e).__name__}: {e}")
                self._to_gui(GUICommandType.QuestProgress, {"ok": False, "code": "not_ready", "zone": "", "tracked": None, "active": []})
                return
            self._log("error", f"quest progress read failed: {type(e).__name__}: {e}")
            self._to_gui(GUICommandType.QuestProgress, {"ok": False, "code": "error", "zone": "", "tracked": None, "active": []})

    # -- cross-zone / cross-world travel (wiz_navigator) --------------------------------
    async def travel_to_zone(self, d: dict):
        from src.teleports import check_zone
        zone = str(d.get("zone", ""))
        c = self._get_target()
        if c is None:
            self._to_gui(GUICommandType.TravelStatus, {"state": "no_client", "zone": zone, "current": ""})
            return
        if getattr(self, "_travel", None) is not None and not self._travel.done():
            return
        clients = [c]
        if d.get("mass"):
            clients += [x for x in (self._get_clients() or []) if x is not c]

        async def _run():
            from src.erebus_core.sprinter.wiz_navigator import toZone
            current = await c.zone_name() or ""
            if check_zone(current, zone) == "ok":
                self._to_gui(GUICommandType.TravelStatus, {"state": "done", "zone": zone, "current": current})
                return
            self._to_gui(GUICommandType.TravelStatus, {"state": "running", "zone": zone, "current": current})
            try:
                code = await toZone(clients, zone)
                state = "done" if code == 0 else "failed"
            except asyncio.CancelledError:
                self._to_gui(GUICommandType.TravelStatus, {"state": "cancelled", "zone": zone, "current": ""})
                raise
            except Exception as e:
                self._log("error", f"travel failed: {type(e).__name__}: {e}")
                state = "failed"
            self._to_gui(GUICommandType.TravelStatus, {"state": state, "zone": zone, "current": await c.zone_name() or ""})

        self._travel = asyncio.create_task(_run())

    def cancel_travel(self):
        t = getattr(self, "_travel", None)
        if t is not None and not t.done():
            t.cancel()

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
