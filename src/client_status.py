"""Live per-client status shown in the Controls strip: wizard name, zone and Combat / Freecam / Speed badges."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ClientStatus:
    hwnd: int
    zone: str = ""
    combat: bool = False
    freecam: bool = False
    speed: bool = False

    @staticmethod
    def from_json(d) -> "ClientStatus | None":
        try:
            return ClientStatus(int(d["hwnd"]), str(d.get("zone") or ""), bool(d.get("combat")), bool(d.get("freecam")),
                                bool(d.get("speed")))
        except (KeyError, TypeError, ValueError, AttributeError):
            return None


def display_name(character: str, title: str, label: str = "") -> str:
    """Wizard name; falls back to the window title, then the slot label."""
    return (character or "").strip() or (title or "").strip() or (label or "").strip() or "?"


def pretty_zone(zone: str) -> str:
    """'WizardCity/WC_Ravenwood/Interiors/WC_Ravenwood_Bank' -> 'WC_Ravenwood_Bank' (last path part)."""
    z = (zone or "").replace("\\", "/").strip("/")
    return z.rsplit("/", 1)[-1] if z else ""


def snapshot(clients, *, zone_of, combat_of, freecam_client, speed_on: bool, speed_targets) -> list[dict]:
    """Backend side (pure): one dict per hooked client. `zone_of(c)` is pre-read text, `combat_of(c)` a bool."""
    targets = list(speed_targets or [])
    out = []
    for c in clients:
        out.append({"hwnd": int(c.window_handle), "zone": zone_of(c) or "", "combat": bool(combat_of(c)),
                    "freecam": freecam_client is not None and freecam_client is c,
                    "speed": bool(speed_on) and any(c is t for t in targets)})
    return out
