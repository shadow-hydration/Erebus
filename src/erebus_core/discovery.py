"""Auto-discovery of the critical offsets of a WizardGraphicalClient.exe build (IT / US / after a patch).

Everything here runs OFFLINE on the executable file (read-only, no process access), so it can be verified
without a running client and its result is cached in the build profile (see build_profile.py):

  * GameClient fields (elastic / free / selected camera, is_freecam, root client object, set_camera vtable
    slot): the proven US signature first, then the IT one; the disp32 inside the matched instruction is the
    field offset. Which family matched decides the build layout ('us' / 'it').
  * Class vtables (ElasticCamController, FreeCamController, FlyThroughCamController, ClientDuel,
    ClientCombatParticipant, RootWindow, OrderedWorlds, WorldHubZoneMapper, Hand, ...): KingsIsle reflection
    (GetClassName body), MSVC RTTI as fallback.
  * Globals reached through RIP-relative code (ClientDuelManager).
  * Hook jump sites (Player, PlayerStat, Quest, Client = GameClient, RootWindow, RenderContext,
    MovementTeleport, DropsToggle): unique / missing / multiple on this build.
  * Struct layouts that are not encoded in code (CombatParticipant, CoreObject position/orientation) come from
    the layout tables below and are confirmed at runtime by the participant probe.
"""
from __future__ import annotations

import threading
import time
from typing import Callable, Optional

from loguru import logger

from .build_profile import BuildProfile, load_or_create, fingerprint, profile_key
from .errors import PatternFailed, PatternMultipleResults
from .rtti import RTTIImage, ReflectionImage
from .scanner import PEImage

CLASS_NAMES = ("ElasticCamController", "FreeCamController", "FlyThroughCamController", "CameraController",
               "ClientDuel", "ClientCombatParticipant", "ClientObject", "WizClientObject", "RootWindow",
               "OrderedWorlds", "WorldHubZoneMapper", "Hand", "WizGameStats")
FIELD_NAMES = ("elastic_camera_controller", "free_camera_controller", "selected_camera_controller", "is_freecam",
               "root_client_object", "set_camera_vfn")
GLOBALS = {
    # mov rcx,[rip+disp] ... ClientDuelManager singleton (identical on US and IT)
    "DuelManager": (rb".......\xE8....\x90.......\x48\x85\xC9\x74.\x0F\x28\x45", 3, 7),
}
# struct layouts (bytes). 'legacy' = US build; IT overrides only what moved (runtime probe confirms)
PARTICIPANT_LEGACY = {"owner_id_full": 112, "team_id": 144, "pip_count": 152, "player_health": 244,
                      "max_player_health": 248, "hand": 264, "game_stats": 320, "is_minion": 408}
CORE_OBJECT = {"location": 168, "orientation": 180, "speed_multiplier": 192}


def _participant_layout(layout: str) -> dict:
    from .memory.resolve import IT_PARTICIPANT
    table = dict(PARTICIPANT_LEGACY)
    if layout == "it":
        table.update({k: v for k, v in IT_PARTICIPANT.items() if k in table or k in ("boss_mob", "minion_level")})
    return table


def discover_fields(img: PEImage) -> tuple[dict, str]:
    from .memory.memory_objects.game_client import IT_CAMERA_PATTERNS, US_CAMERA_PATTERNS, US_SET_CAMERA_VFN
    fields, votes = {}, {"us": 0, "it": 0}
    for name in FIELD_NAMES:
        variants = [("us", US_CAMERA_PATTERNS.get(name)), ("it", IT_CAMERA_PATTERNS.get(name))]
        hit = None
        for fam, var in variants:
            if not var:
                continue
            pattern, disp_off = var
            try:
                rva = img.scan_unique(pattern)
            except (PatternFailed, PatternMultipleResults):
                continue
            hit = {"value": img.u32(rva + disp_off), "source": f"{fam.upper()} AOB", "site_rva": rva}
            votes[fam] += 1
            break
        if hit is None and name == "set_camera_vfn":
            hit = {"value": US_SET_CAMERA_VFN, "source": "US default"}
        fields[name] = hit or {"value": None, "source": "missing"}
    layout = "it" if votes["it"] > votes["us"] else "us"
    return fields, layout


def discover_globals(img: PEImage) -> dict:
    out = {}
    for name, (pattern, disp_off, ilen) in GLOBALS.items():
        try:
            rva = img.scan_unique(pattern)
            out[name] = {"rva": rva + ilen + img.i32(rva + disp_off), "source": "AOB", "site_rva": rva}
        except (PatternFailed, PatternMultipleResults) as e:
            out[name] = {"rva": None, "source": type(e).__name__}
    return out


def discover_classes(img: PEImage, names=CLASS_NAMES, budget_s: float = 120.0) -> dict:
    refl, msvc, out, t0 = ReflectionImage(img), RTTIImage(img), {}, time.monotonic()
    for name in names:
        if time.monotonic() - t0 > budget_s:
            out[name] = {"vtable_rva": None, "source": "budget"}
            continue
        vt = refl.find_vtable(name)
        src = "reflection"
        if vt is None:
            vt, src = msvc.find_vtable(name), "msvc-rtti"
        out[name] = {"vtable_rva": vt, "source": src if vt is not None else "missing"}
    return out


def discover(profile: BuildProfile, exe_path, *, classes: bool = True, image: Optional[PEImage] = None) -> BuildProfile:
    from .hooks import static_hook_sites
    img = image or PEImage.from_file(exe_path)
    profile.fields, profile.layout = discover_fields(img)
    profile.globals = discover_globals(img)
    profile.hooks = static_hook_sites(img)
    if classes:
        profile.classes = discover_classes(img)
    part = _participant_layout("it" if (profile.layout == "it" or profile.locale == "IT") else "us")
    for k, v in part.items():
        profile.fields[f"participant.{k}"] = {"value": v, "source": "layout table"}
    for k, v in CORE_OBJECT.items():
        profile.fields[f"core_object.{k}"] = {"value": v, "source": "layout table"}
    profile.notes = [f"discovered {time.strftime('%Y-%m-%d %H:%M:%S')} pe_timestamp={img.timestamp:#x}"]
    return profile


# ------------------------------------------------------------------ runtime registry (one profile per exe)
_PROFILES: dict[str, BuildProfile] = {}
_PENDING: set[str] = set()
_REG_LOCK = threading.Lock()


def profile_for_exe(exe_path, *, block: bool = False, erebus_version: str = "",
                    on_ready: Optional[Callable[[BuildProfile], None]] = None) -> Optional[BuildProfile]:
    """The cached profile of `exe_path`. Missing -> discovery runs (in a daemon thread unless `block`),
    and None is returned meanwhile: callers keep using live scans until the profile exists."""
    if not exe_path:
        return None
    try:
        fp = fingerprint(exe_path)
    except OSError:
        return None
    key = profile_key(fp)
    with _REG_LOCK:
        if key in _PROFILES:
            return _PROFILES[key]
    prof = BuildProfile.load(key)
    if prof is not None:
        with _REG_LOCK:
            _PROFILES[key] = prof
        return prof

    def _run():
        try:
            p = load_or_create(exe_path, discover, erebus_version)
            with _REG_LOCK:
                _PROFILES[key] = p
            logger.info(f"[build-profile] {p.locale}/{p.layout} {p.short_hash()} saved to {p.path}")
            if on_ready:
                on_ready(p)
        except Exception as e:
            logger.warning(f"[build-profile] discovery failed for {exe_path}: {e!r}")
        finally:
            with _REG_LOCK:
                _PENDING.discard(key)

    if block:
        _run()
        return _PROFILES.get(key)
    with _REG_LOCK:
        if key in _PENDING:
            return None
        _PENDING.add(key)
    threading.Thread(target=_run, name="erebus-discovery", daemon=True).start()
    return None


def profile_for_process(process, **kw) -> Optional[BuildProfile]:
    path = getattr(process, "image_path", lambda: "")() if process is not None else ""
    return profile_for_exe(path, **kw) if path else None


def cached_field(process, name: str) -> Optional[int]:
    """Field offset from the build profile of `process` (None when unknown / not discovered yet)."""
    try:
        prof = profile_for_process(process)
    except Exception:
        return None
    return prof.field_value(name) if prof else None


def clear_registry() -> None:
    with _REG_LOCK:
        _PROFILES.clear()
        _PENDING.clear()
