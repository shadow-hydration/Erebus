"""Quick presets: named bundles of switch states (+ the speedhack target) applied through the same safe GUI handlers
(`ctl.trigger` / `ctl.set_target`) as a click or a hotkey. No raw writes: the switches always mirror the real state.

A preset only touches the switches it names (`All Off` names every managed one). A toggle already in the wanted state
is left alone, because the handlers flip the state."""
from __future__ import annotations

from dataclasses import dataclass, field

from loguru import logger

# every on/off action of the Controls page, in the order they are switched off by `All Off`
MANAGED = ("toggle_speed", "toggle_combat", "toggle_dialogue", "toggle_dialogue_side_quests", "toggle_sigil",
           "toggle_questing", "toggle_auto_pet", "toggle_auto_potion", "toggle_drops", "toggle_freecam")
SETTING_KEY = "presets_custom"          # {name: {"toggles": {action_id: True}, "targets": {feature: key}}}
CUSTOM_NAME = "Custom"
OFF_FIRST = ("toggle_freecam", "toggle_speed")     # switched off before the rest (camera / speed leave the client sane)


@dataclass(frozen=True)
class Preset:
    toggles: dict = field(default_factory=dict)      # action_id -> wanted state
    targets: dict = field(default_factory=dict)      # feature -> client key ("all" | "active" | character | label)

    def to_json(self) -> dict:
        return {"toggles": {k: bool(v) for k, v in self.toggles.items()}, "targets": dict(self.targets)}

    @staticmethod
    def from_json(d) -> "Preset | None":
        if not isinstance(d, dict):
            return None
        tg = {k: bool(v) for k, v in (d.get("toggles") or {}).items() if k in MANAGED}
        ts = {str(k): str(v) for k, v in (d.get("targets") or {}).items() if v}
        return Preset(tg, ts) if tg or ts else None


BUILTIN = {
    "duo_farming": Preset({"toggle_speed": True, "toggle_drops": True, "toggle_dialogue": True, "toggle_combat": True},
                          {"speedhack": "all"}),
    "solo_questing": Preset({"toggle_speed": True, "toggle_dialogue": True, "toggle_questing": True, "toggle_combat": True},
                            {"speedhack": "active"}),
    "all_off": Preset({aid: False for aid in MANAGED}),
}
LOG_NAME = {"duo_farming": "Duo Farming", "solo_questing": "Solo Questing", "all_off": "All Off"}


def plan(preset: Preset, state_of) -> list[str]:
    """Actions to trigger (each flips its switch): those whose current state differs from the wanted one."""
    todo = [aid for aid, want in preset.toggles.items() if bool(state_of(aid)) != bool(want)]
    turning_off = [a for a in todo if not preset.toggles[a]]
    turning_off.sort(key=lambda a: (OFF_FIRST.index(a) if a in OFF_FIRST else len(OFF_FIRST)))
    return turning_off + [a for a in todo if preset.toggles[a]]       # off first, then on


def apply(ctl, preset: Preset, state_of, name: str) -> list[str]:
    """Set the targets, then flip the needed switches via the normal handlers. Returns the triggered action ids."""
    for feature, key in preset.targets.items():
        if str(ctl.target_for(feature)).lower() != str(key).lower():
            ctl.set_target(feature, key)
    done = []
    for aid in plan(preset, state_of):
        try:
            ctl.trigger(aid)
            done.append(aid)
        except Exception as e:                                     # one broken action must not stop the rest
            logger.warning(f"[preset] {name}: {aid} failed: {type(e).__name__}: {e}")
    logger.info(f"[preset] applied {name}")
    return done


def capture(ctl, state_of) -> Preset:
    """Snapshot of the current switches (on ones only matter, off ones are recorded too) + the speedhack target."""
    return Preset({aid: bool(state_of(aid)) for aid in MANAGED}, {"speedhack": str(ctl.target_for("speedhack"))})


def load_custom(ctl) -> dict:
    raw = ctl.setting(SETTING_KEY, {}) or {}
    out = {}
    for name, d in (raw.items() if isinstance(raw, dict) else ()):
        p = Preset.from_json(d)
        if p is not None:
            out[str(name)] = p
    return out


def save_custom(ctl, name: str, preset: Preset) -> None:
    data = {n: p.to_json() for n, p in load_custom(ctl).items()}
    data[name] = preset.to_json()
    ctl.save_local_setting(SETTING_KEY, data)
    logger.info(f"[preset] saved {name}")
