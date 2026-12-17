"""Per-function client targets: `All` (default) or one client, chosen by character name / slot label."""
from __future__ import annotations

ALL = "all"
FEATURES = ("questing", "dialogue", "side_quests", "sigil", "combat", "auto_pet", "auto_potion", "no_drops", "speedhack")
# hotkey action id -> feature
ACTION_FEATURE = {"toggle_questing": "questing", "toggle_dialogue": "dialogue", "toggle_dialogue_side_quests": "side_quests",
                  "toggle_sigil": "sigil", "toggle_combat": "combat", "toggle_auto_pet": "auto_pet",
                  "toggle_auto_potion": "auto_potion", "toggle_drops": "no_drops", "toggle_speed": "speedhack"}
SETTING_KEY = "automation_targets"


def option_key(character: str, label: str) -> str:
    """Value stored for a client: its character name when known, else its slot label ('P1')."""
    return (character or "").strip() or (label or "").strip()


def select_targets(clients, mapping: dict, feature: str, keys_of) -> list:
    """Clients a function runs on. `All`, a single hooked client, an unknown / vanished key -> every client."""
    clients = list(clients)
    key = str((mapping or {}).get(feature, ALL) or ALL).strip().lower()
    if len(clients) <= 1 or key == ALL:
        return clients
    matched = [c for c in clients if key in keys_of(c)]
    return matched or clients
