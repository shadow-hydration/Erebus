"""Engine Health dashboard: five traffic lights (OK / WARN / FAIL) over the native engine of the selected client.

    build_profile  IT/US build profile of the running exe (hash, layout, discovered fields / classes / hook sites)
    hooks          native hooks Erebus needs, installed on the client
    camera         Camera / Freecam rows of the offset health check (+ set_camera vtable slot)
    duel           Duel / Stats rows (DuelManager, ClientDuel, participants)
    worlds         OrderedWorlds read live from the client

Pure aggregation (`aggregate`) over plain data the backend collects (`ShellServices.engine_health`), plus the text of
the full diagnostic report copied to the clipboard."""
from __future__ import annotations

OK, WARN, FAIL, INFO = "OK", "WARN", "FAIL", "INFO"
TILES = ("build_profile", "hooks", "camera", "duel", "worlds")
REQUIRED_HOOKS = ("Player", "PlayerStat", "Quest", "Client", "RootWindow")
_RANK = {INFO: 0, OK: 1, WARN: 2, FAIL: 3}

CAMERA_ROWS = ("Camera / Freecam", "camera:", "build match GameClient set_camera vtable slot", "GameClient RTTI scan")
DUEL_ROWS = ("Duel", "Duel state", "client.duel", "CombatParticipant list", "build match DuelManager", "participants",
             "duel_phase", "in_battle")


def worst(levels) -> str:
    levels = [lv for lv in levels if lv in _RANK]
    return max(levels, key=_RANK.get) if levels else INFO


def _frac(text: str) -> tuple[int, int]:
    try:
        a, b = str(text).split("/")
        return int(a), int(b)
    except (ValueError, AttributeError):
        return 0, 0


def profile_tile(summary: dict | None) -> dict:
    """summary = BuildProfile.summary() (or None while discovery runs / no client)."""
    if not summary:
        return {"key": "build_profile", "level": WARN, "detail": "pending", "data": {}}
    f_ok, f_all = _frac(summary.get("fields", "0/0"))
    h_ok, h_all = _frac(summary.get("hooks", "0/0"))
    level = OK
    if not f_all or f_ok < f_all - 2:
        level = FAIL if f_ok < f_all / 2 else WARN
    elif f_ok < f_all or (h_all and h_ok < h_all - 1):        # one runtime-only hook site is expected
        level = WARN
    locale = summary.get("locale") or "?"
    detail = f"{locale} · {summary.get('layout', '?')} · {summary.get('key', '')} · fields {summary.get('fields')} " \
             f"· hooks {summary.get('hooks')}"
    return {"key": "build_profile", "level": level, "detail": detail, "data": dict(summary)}


def hooks_tile(status: dict[str, bool] | None, errors: dict[str, str] | None = None,
               required=REQUIRED_HOOKS) -> dict:
    if status is None:
        return {"key": "hooks", "level": WARN, "detail": "no_client", "data": {}}
    missing = [h for h in required if not status.get(h)]
    errors = errors or {}
    active = sum(1 for v in status.values() if v)
    level = FAIL if errors or len(missing) == len(required) else (WARN if missing else OK)
    detail = f"{active}/{len(status)} active"
    if missing:
        detail += " · missing " + ", ".join(missing)
    if errors:
        detail += " · errors " + ", ".join(sorted(errors))
    return {"key": "hooks", "level": level, "detail": detail, "data": {"status": dict(status), "errors": dict(errors)}}


def rows_tile(key: str, rows: list[dict] | None, prefixes) -> dict:
    """Worst status of the health-check rows whose name starts with one of `prefixes` (INFO rows are neutral)."""
    if rows is None:
        return {"key": key, "level": WARN, "detail": "no_client", "data": {}}
    picked = [r for r in rows if any(str(r.get("name", "")).strip().startswith(p) for p in prefixes)]
    if not picked:
        return {"key": key, "level": WARN, "detail": "not_checked", "data": {"rows": []}}
    level = worst(r.get("status") for r in picked)
    bad = [r["name"].strip() for r in picked if r.get("status") in (WARN, FAIL)]
    counts = {lv: sum(1 for r in picked if r.get("status") == lv) for lv in (OK, WARN, FAIL)}
    detail = f"{counts[OK]} OK · {counts[WARN]} WARN · {counts[FAIL]} FAIL"
    if bad:
        detail += " · " + ", ".join(bad[:3])
    return {"key": key, "level": level if level != INFO else OK, "detail": detail, "data": {"rows": picked}}


def worlds_tile(count: int | None, error: str = "") -> dict:
    if error:
        return {"key": "worlds", "level": FAIL, "detail": error, "data": {}}
    if count is None:
        return {"key": "worlds", "level": WARN, "detail": "no_client", "data": {}}
    if count <= 0:
        return {"key": "worlds", "level": WARN, "detail": "0 worlds", "data": {"count": 0}}
    return {"key": "worlds", "level": OK, "detail": f"{count} worlds", "data": {"count": count}}


def aggregate(*, profile: dict | None, hooks: dict[str, bool] | None, hook_errors: dict | None,
              rows: list[dict] | None, worlds: int | None, worlds_error: str = "") -> list[dict]:
    return [profile_tile(profile), hooks_tile(hooks, hook_errors), rows_tile("camera", rows, CAMERA_ROWS),
            rows_tile("duel", rows, DUEL_ROWS), worlds_tile(worlds, worlds_error)]


def overall(tiles: list[dict]) -> str:
    return worst(t["level"] for t in tiles)


def report_text(tiles: list[dict], rows: list[dict] | None, header: str = "") -> str:
    """Full diagnostic report: dashboard summary + every offset / AOB row."""
    lines = [f"Erebus engine health {header}".strip(), f"overall: {overall(tiles)}", ""]
    for t in tiles:
        lines.append(f"[{t['level']:<4}] {t['key']:<14} {t['detail']}")
    if rows:
        from src.re_studio.readers import report_text as rows_report
        lines += ["", rows_report(rows)]
    return "\n".join(lines)
