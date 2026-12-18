"""Duel / CombatParticipant view with automatic IT-vs-US layout detection.

The CombatParticipant layout differs between builds (a block of fields sits 8 bytes later on the IT client).
The layout is decided by a probe - the GameStats pointer must be a valid object carrying the WizGameStats
name at exactly one of the two candidate offsets - and the conclusive answer is stored in the build profile,
so later sessions start with the right table straight away.
"""
from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, field
from typing import Optional

from .discovery import PARTICIPANT_LEGACY, _participant_layout

GAME_STATS_OFFSETS = {"it": 328, "legacy": 320}


def decide_layout(it_ok: bool, legacy_ok: bool) -> Optional[str]:
    """'it' / 'legacy' when exactly one probe holds, None when inconclusive (both or neither)."""
    if it_ok == legacy_ok:
        return None
    return "it" if it_ok else "legacy"


def field_table(layout: str) -> dict:
    return _participant_layout("it" if layout == "it" else "us")


@dataclass
class ParticipantInfo:
    address: int
    owner_id: int = 0
    team_id: int = -1
    is_player: bool = False
    health: int = 0
    max_health: int = 0
    pips: int = 0
    power_pips: int = 0
    shadow_pips: int = 0
    hand_size: int = 0
    school_id: int = 0
    stunned: int = 0
    name: str = ""
    stats: dict = field(default_factory=dict)

    @property
    def alive(self) -> bool:
        return self.health > 0

    def to_dict(self) -> dict:
        return asdict(self)


async def _safe(coro, default=None):
    try:
        return await coro
    except Exception:
        return default


class DuelView:
    """Read-only duel snapshot for one client (ErebusClient.duel)."""

    def __init__(self, client):
        self.client = client
        self.layout: Optional[str] = None

    def _profile(self):
        from .discovery import profile_for_process
        try:
            return profile_for_process(self.client.hook_handler.process)
        except Exception:
            return None

    async def detect_layout(self, participant) -> str:
        if self.layout:
            return self.layout
        prof = self._profile()
        if prof and prof.participant_layout in ("it", "legacy"):
            self.layout = prof.participant_layout
            return self.layout
        from .memory import resolve as R
        from .memory.memory_object import Primitive
        ok = {}
        for name, off in GAME_STATS_OFFSETS.items():
            ptr = await _safe(participant.read_value_from_offset(off, Primitive.int64), 0)
            ok[name] = bool(R.valid_ptr(ptr)) and "GameStats" in (await _safe(R.rtti_name(participant.hook_handler, ptr), "") or "")
        decided = decide_layout(ok["it"], ok["legacy"])
        if decided:
            self.layout = decided
            if prof is not None:
                prof.participant_layout = decided
                try:
                    prof.save()
                except OSError:
                    pass
        return decided or "legacy"

    async def in_combat(self) -> bool:
        return bool(await _safe(self.client.in_battle(), False))

    async def round_number(self) -> int:
        return int(await _safe(self.client.duel.round_num(), 0) or 0)

    async def participants(self, timeout: float = 3.0) -> list[ParticipantInfo]:
        try:
            parts = await asyncio.wait_for(self.client.duel.participant_list(), timeout)
        except Exception:
            return []
        out = []
        for p in parts:
            await self.detect_layout(p)
            info = ParticipantInfo(address=await _safe(p.read_base_address(), 0) or 0)
            info.owner_id = await _safe(p.owner_id_full(), 0) or 0
            info.team_id = await _safe(p.team_id(), -1)
            info.is_player = bool(await _safe(p.is_player(), False))
            info.health = await _safe(p.player_health(), 0) or 0
            info.max_health = await _safe(p.max_player_health(), 0) or 0
            info.pips = await _safe(p.num_pips(), 0) or 0
            info.power_pips = await _safe(p.num_power_pips(), 0) or 0
            info.shadow_pips = await _safe(p.num_shadow_pips(), 0) or 0
            info.school_id = await _safe(p.primary_magic_school_id(), 0) or 0
            info.stunned = await _safe(p.stunned(), 0) or 0
            hand = await _safe(p.hand())
            if hand is not None:
                spells = await _safe(hand.spell_list(), []) or []
                info.hand_size = len(spells)
            out.append(info)
        return out
