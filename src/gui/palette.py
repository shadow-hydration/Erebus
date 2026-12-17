"""Command palette model (pure, no Qt): query -> ranked actions."""
from __future__ import annotations

import re
from typing import NamedTuple

from src.gui.commands import GUICommandType as T


class Action(NamedTuple):
    key: str          # text shown / matched, e.g. "run All_Zeke-Eloise_quests.txt"
    kind: object      # GUICommandType, or "local:<name>" handled by the GUI itself
    data: object = None


_STATIC = [
    Action("stop bot", T.KillBot),
    Action("pause bot", T.PauseBot),
    Action("resume bot", T.ResumeBot),
    Action("scan downloads", T.ScanScripts, False),
    Action("scan downloads (include invalid)", T.ScanScripts, True),
    Action("tp quest", T.TeleportQuest),
    Action("tile 1", T.TileClients, ("focus", 0)),
    Action("tile 2", T.TileClients, ("split", 0)),
    Action("tile 4", T.TileClients, ("grid", 0)),
    Action("reattach", T.Reattach),
    Action("test hooks", T.HookSelfTest),
    Action("hud", "local:hud"),
    Action("overlay", "local:overlay"),
]
PROFILES = ("questing", "farming", "pet")


def build_actions(scripts: list[dict], waypoints: list[dict]) -> list[Action]:
    out = list(_STATIC)
    out += [Action(f"profile {p}", T.ApplyProfile, p.capitalize()) for p in PROFILES]
    out += [Action(f"run {s['name']}", T.RunScript, s["path"]) for s in scripts if s.get("valid")]
    out += [Action(f"tp {w['name']}", T.TeleportWaypoint, w["name"]) for w in waypoints]
    out += [Action(f"wp delete {w['name']}", T.DeleteWaypoint, w["name"]) for w in waypoints]
    return out


def query(text: str, scripts: list[dict], waypoints: list[dict], limit: int = 12) -> list[Action]:
    q = text.strip().lower()
    results: list[Action] = []
    m = re.fullmatch(r"speed\s+(\d+(?:[.,]\d+)?)", q)
    if m:
        results.append(Action(f"speed {m.group(1).replace(',', '.')}", T.SetSpeed, float(m.group(1).replace(",", "."))))
    m = re.fullmatch(r"wp (?:save|add)\s+(.+)", text.strip(), re.IGNORECASE)
    if m:
        results.append(Action(f"wp save {m.group(1).strip()}", T.SaveWaypoint, m.group(1).strip()))
    actions = build_actions(scripts, waypoints)
    if not q:
        return (results + actions)[:limit]
    tokens = q.split()
    scored = []
    for a in actions:
        k = a.key.lower()
        if all(t in k for t in tokens):
            scored.append((0 if k == q else 1 if k.startswith(q) else 2, len(k), a))
    scored.sort(key=lambda t: t[:2])
    results += [a for _, _, a in scored]
    return results[:limit]
