import asyncio
import time
from typing import Dict, List, Tuple
from loguru import logger
from src.erebus_core import Client
from src.erebus_core.errors import MemoryInvalidated
from src.erebus_core.combat import CombatHandler
from src.combat_objects import school_to_str
from src.combat_utils import get_str_masteries, enemy_type_str, add_universal_stat, to_seperated_str_stats, to_percent
from src.combat_math import base_damage_calculation_from_id

# UNFINISHED - slack

# STATS FORMAT
# NAME: example - SCHOOL: example
# POWER PIPS: X - PIPS: X
# SHADOW PIPS: X
# Boosts: Ice - 35%, Myth - 40%
# Resists: Fire - 70%, Storm - 80%
# Damages: Fire - 80%, Storm - 65%
# Criticals: Fire - 121, Storm - 272
# Blocks: Ice - 60, Myth - 50
# Masteries: Fire, Storm
# Max Possible Damage: 14000 (this won't come for a while)

damage_per_pip = {
	2343174: 100,
	72777: 83,
	83375795: 125,
	78318724: 85,
	2330892: 83,
	2448141: 90,
	1027491821: 85
}

shadow_damage_per_pip = {
	2343174: 120,
	72777: 100,
	83375795: 130,
	78318724: 105,
	2330892: 100,
	2448141: 115,
	1027491821: 105
}

# Track combat members across calls to preserve dead member positions
_tracked_allies: list[tuple[int, str]] = []   # [(owner_id, name), ...] in position order
_tracked_enemies: list[tuple[int, str]] = []  # [(owner_id, name), ...] in position order


def _update_tracking(tracked, alive_map, alive_order):
	"""Update tracked list with alive members, placing replacements in dead slots.

	tracked: list of (owner_id, name) in duel circle position order
	alive_map: {owner_id: (member, name)} for currently alive members
	alive_order: [owner_id, ...] in duel circle order from get_members()
	"""
	tracked_ids = {oid for oid, _ in tracked}
	alive_ids = set(alive_order)

	if not tracked_ids or not (alive_ids & tracked_ids):
		# New combat — no overlap with previous tracking
		_reset_logs()
		try:
			from src import duel_roster as _dr
			_dr.HISTORY.reset()
			_dr.ROUNDS.reset()                       # new duel: the round counter starts again
		except Exception:
			pass
		tracked.clear()
		for oid in alive_order:
			tracked.append((oid, alive_map[oid][1]))
		return

	new_ids = alive_ids - tracked_ids
	if not new_ids:
		return

	# Map known alive members to their tracked indices
	tracked_id_to_idx = {oid: i for i, (oid, _) in enumerate(tracked)}
	# Dead positions available for replacement
	dead_positions = sorted(i for i, (oid, _) in enumerate(tracked) if oid not in alive_ids)

	for ai, oid in enumerate(alive_order):
		if oid not in new_ids:
			continue
		name = alive_map[oid][1]

		# Find the tracked indices of the nearest known neighbours
		# in the alive order to bracket where this new member belongs
		prev_ti = -1
		next_ti = len(tracked)
		for j, other_oid in enumerate(alive_order):
			if other_oid in tracked_id_to_idx:
				ti = tracked_id_to_idx[other_oid]
				if j < ai:
					prev_ti = max(prev_ti, ti)
				elif j > ai:
					next_ti = min(next_ti, ti)

		# Replace the dead slot between the brackets
		candidates = [dp for dp in dead_positions if prev_ti < dp < next_ti]
		if candidates:
			tracked[candidates[0]] = (oid, name)
			dead_positions.remove(candidates[0])
		else:
			tracked.append((oid, name))


def _find_alive_index(tracked, alive_map, preferred_idx):
	"""Get alive member at preferred tracked index (0-based), or nearest alive."""
	if preferred_idx < len(tracked):
		oid = tracked[preferred_idx][0]
		if oid in alive_map:
			return alive_map[oid][0], preferred_idx
	# Fall back to first alive member in tracked order
	for i, (oid, _) in enumerate(tracked):
		if oid in alive_map:
			return alive_map[oid][0], i
	return None, preferred_idx


PTR_MIN, PTR_MAX = 0x10000, 0x7FFFFFFFFFFF
_logged: set = set()


def valid_ptr(p) -> bool:
	"""Plausible user-space address (null, 0x1 and 0x200000000-style junk are rejected)."""
	return isinstance(p, int) and PTR_MIN <= p <= PTR_MAX


def _log_once(key, level: str, msg: str):
	"""Log `msg` once per duel / state change (cleared by `_reset_logs`): the 3 s refresh must not spam the console."""
	if key in _logged:
		return
	if len(_logged) > 256:
		_logged.clear()
	_logged.add(key)
	getattr(logger, level)(msg)


def _reset_logs():
	_logged.clear()


async def _safe(coro, default=None, what: str = ""):
	"""Await `coro`; a failing secondary read (IT layout differences) yields `default` instead of failing the whole page."""
	try:
		return await coro
	except asyncio.CancelledError:
		raise
	except Exception as e:
		if what:
			_log_once(("unreadable", what, type(e).__name__), "debug", f"[stats] {what} unreadable: {type(e).__name__}: {e}")
		return default


async def _call(fn, default=None, what: str = ""):
	"""Like `_safe`, but also survives the method itself being missing / raising before it returns a coroutine."""
	try:
		return await _safe(fn(), default, what)
	except asyncio.CancelledError:
		raise
	except Exception:
		return default


async def _team_of(participant) -> int:
	t = await _safe(participant.original_team(), None, "original_team")
	if t is None:
		t = await _safe(participant.team_id(), 0, "team_id")
	return t


def _mask(v) -> str:
	"""Ids are masked like in the rest of the logs (last 4 digits only)."""
	s = str(v)
	return "****" if len(s) <= 4 else "*" * (len(s) - 4) + s[-4:]


async def _client_ids(client) -> set:
	"""Every id the local player may carry as a participant owner id (object global id, perm id, account player gid)."""
	ids = set()
	co = getattr(client, "client_object", None)
	for getter in (lambda: co.global_id_full(), lambda: co.perm_id()):
		v = await _call(getter, None, "client id")
		if isinstance(v, int) and v:
			ids.add(v)
	gid = getattr(client, "player_gid", None)
	if isinstance(gid, int) and gid:
		ids.add(gid)
	return ids


async def _find_client_member(client, members):
	"""The local player's member. Evidence, strongest first: owner id == client global id; owner id == any other id of
	the local player; the only player member; else the first player member (logged once, ids masked)."""
	for m in members:
		if await _safe(m.is_client(), False, "is_client"):
			return m
	players = []
	for m in members:
		p = await _safe(m.get_participant(), None)
		if p is not None and await _safe(p.is_player(), False):
			players.append((m, p))
	ids = await _client_ids(client)
	owners = {}
	for m, p in players:
		owners[id(m)] = await _call(lambda: p.owner_id_full(), None, "owner_id")
	if ids:
		for m, p in players:
			if owners.get(id(m)) in ids:
				return m
	if len(players) == 1:
		return players[0][0]
	if players:
		_log_once("unmatched", "warning", "[stats] client member not matched by owner id; using the first player member")
		_log_once("unmatched-ids", "debug", f"[stats] ids: client={sorted(_mask(i) for i in ids)} players={[_mask(o) for o in owners.values()]}")
		return players[0][0]
	return members[0] if members else None


def _clean_name(raw) -> str | None:
	"""A member name read from the combat UI, or None when it is not credible text (wrong layout reads decode to junk)."""
	if not isinstance(raw, str):
		return None
	s = raw.strip()
	if not s or len(s) > 64 or not s.isprintable() or "�" in s:
		return None
	if any(ord(ch) > 0x24F and not (0x2000 <= ord(ch) <= 0x206F) for ch in s):       # outside Latin: not a Wizard101 name
		return None
	return s


_entity_names: dict = {}          # owner id -> object name (fallback when the UI name window is unreadable)
_entity_scan_at = 0.0
ENTITY_SCAN_EVERY = 5.0


async def _entity_name(client, owner_id) -> str | None:
	"""Fallback name from the entity list (same offsets the rest of the tool already reads on IT). Throttled."""
	global _entity_scan_at
	if owner_id in _entity_names:
		return _entity_names[owner_id]
	now = time.monotonic()
	if now - _entity_scan_at < ENTITY_SCAN_EVERY:
		return None
	_entity_scan_at = now
	ents = await _call(lambda: client.get_base_entity_list(), [], "entity list")
	if len(_entity_names) > 512:
		_entity_names.clear()
	for e in ents or []:
		gid = await _call(lambda: e.global_id_full(), None)
		nm = _clean_name(await _call(lambda: e.object_name(), None))
		if gid and nm:
			_entity_names[gid] = nm
	return _entity_names.get(owner_id)


async def total_stats(client: Client, ally_index: int, enemy_index: int, base_damage: int = None, school_id: int = None, force_crit: bool = None, force_school: bool = False, swapped: bool = False, view_target: bool = False, local_ids: set = None):
	# Bounded retries (a combat member can be invalidated between reads); never recurse forever.
	for attempt in range(3):
		try:
			res = await _total_stats(client, ally_index, enemy_index, base_damage, school_id, force_crit, force_school, swapped, view_target, local_ids)
			if res is not None:
				_logged.discard("members-unreadable")
			return res
		except (MemoryInvalidated, ValueError) as e:
			_log_once(("attempt", type(e).__name__), "debug", f"[stats] attempt {attempt + 1} failed: {type(e).__name__}: {e}")
			await asyncio.sleep(0.3)
	_log_once("members-unreadable", "warning", "[stats] duel members unreadable after 3 attempts")
	return None


def _school(sid) -> str:
	return school_to_str.get(sid, f"School {sid}")


async def _total_stats(client: Client, ally_index: int, enemy_index: int, base_damage, school_id, force_crit, force_school, swapped, view_target, local_ids=None):
	global _tracked_allies, _tracked_enemies
	# Gets the readable relevant stats, splitting members by team
	combat = CombatHandler(client)
	members = []
	parts = {}
	for m in await combat.get_members():
		p = await _safe(m.get_participant(), None, "participant")
		if p is not None:
			members.append(m)
			parts[id(m)] = p
	if not members:
		return None

	client_member = await _find_client_member(client, members)
	client_participant = parts[id(client_member)]
	client_original_team = await _team_of(client_participant)
	client_current_team = await _safe(client_participant.team_id(), client_original_team, "team_id")

	allies = []
	enemies = []
	for m in members:
		if await _team_of(parts[id(m)]) == client_original_team:
			allies.append(m)
		else:
			enemies.append(m)

	# Build owner_id -> (member, name) maps for alive members (preserving order)
	async def _map(group, prefix):
		amap, order = {}, []
		for i, m in enumerate(group):
			oid = await _safe(m.owner_id(), None, "owner_id")
			name = _clean_name(await _safe(m.name(), None, "name"))
			if name is None and oid is not None:
				name = await _entity_name(client, oid)
			if oid is None:
				oid = -(i + 1) - (0 if prefix == 'a' else 1000)
			name = name or f"{'Ally' if prefix == 'a' else 'Enemy'} {i + 1}"
			amap[oid] = (m, name)
			order.append(oid)
		return amap, order

	alive_ally_map, alive_ally_order = await _map(allies, 'a')
	alive_enemy_map, alive_enemy_order = await _map(enemies, 'e')

	# Update tracking (preserves dead member positions, replaces dead slots)
	_update_tracking(_tracked_allies, alive_ally_map, alive_ally_order)
	_update_tracking(_tracked_enemies, alive_enemy_map, alive_enemy_order)

	ally_names = [name for _, name in _tracked_allies]
	enemy_names = [name for _, name in _tracked_enemies]

	# Clamp indices (1-based from GUI) to tracked range
	if len(_tracked_allies) < ally_index:
		ally_index = len(_tracked_allies)
	if len(_tracked_enemies) < enemy_index:
		enemy_index = len(_tracked_enemies)
	ally_index = max(ally_index - 1, 0)  # 0-based
	enemy_index = max(enemy_index - 1, 0)  # 0-based

	# Resolve alive members for the selected indices (fall back if dead)
	if not swapped:
		member, ally_index = _find_alive_index(_tracked_allies, alive_ally_map, ally_index)
		target, enemy_index = _find_alive_index(_tracked_enemies, alive_enemy_map, enemy_index)
	else:
		member, enemy_index = _find_alive_index(_tracked_enemies, alive_enemy_map, enemy_index)
		target, ally_index = _find_alive_index(_tracked_allies, alive_ally_map, ally_index)

	if ally_names:
		ally_index = min(ally_index, len(ally_names) - 1)
	if enemy_names:
		enemy_index = min(enemy_index, len(enemy_names) - 1)

	global_effect = None
	combat_resolver = await _safe(client.duel.combat_resolver(), None, "combat_resolver")
	if combat_resolver:
		global_effect = await _safe(combat_resolver.global_effect(), None, "global_effect")

	user_base_damage, user_school_id = base_damage, school_id
	stat_lines = []
	school_name = ''
	member_id = target_id = None
	if member and target:
		if view_target:
			member, target = target, member
		member_id = await _safe(member.owner_id(), None, "owner_id")
		target_id = await _safe(target.owner_id(), None, "owner_id")
		stat_lines, school_name, school_id = await _stat_lines(client, members, member, target, member_id, target_id, base_damage, school_id, force_crit, force_school, global_effect)

	# Per-slot damage estimates using tracked positions (preserves dead members)
	slot_info = {}
	ally_target_id = target_id if not swapped else member_id
	enemy_target_id = member_id if not swapped else target_id

	for side, tracked, alive_map, tid in [
		('ally', _tracked_allies, alive_ally_map, ally_target_id),
		('enemy', _tracked_enemies, alive_enemy_map, enemy_target_id)
	]:
		for i, (oid, tracked_name) in enumerate(tracked):
			entry = alive_map.get(oid)
			if entry is None:
				# Dead member — preserve position
				slot_info[(side, i + 1)] = {'name': tracked_name, 'max_dmg': 0, 'sim_dmg': 0, 'is_friendly': (side == 'ally'), 'is_dead': True, 'is_stunned': False}
				continue
			m = entry[0]
			p = parts.get(id(m))
			slot = {'name': tracked_name, 'max_dmg': 0, 'sim_dmg': 0, 'is_friendly': (side == 'ally'), 'is_dead': False, 'is_stunned': False}
			slot_info[(side, i + 1)] = slot
			if p is not None:
				cur = await _safe(p.team_id(), None, "team_id")
				if cur is not None:
					slot['is_friendly'] = (cur == client_current_team)
			slot['is_stunned'] = bool(await _safe(m.is_stunned(), False, "stunned"))
			if tid is None:
				continue
			try:
				sid = await p.primary_magic_school_id()
				pp = await m.power_pips()
				np = await m.normal_pips()
				sp = await m.shadow_pips()
				base = shadow_damage_per_pip.get(sid, 100) * ((pp * 2) + (sp * 3.6) + np)
				mid = oid if oid >= 0 else await m.owner_id()
				max_dmg = await base_damage_calculation_from_id(client, members, mid, tid, base, sid, global_effect, force_crit=True)
				if user_base_damage and user_school_id:
					sim_dmg = await base_damage_calculation_from_id(client, members, mid, tid, user_base_damage, user_school_id, global_effect, force_crit=force_crit)
				else:
					sim_dmg = max_dmg
				slot['max_dmg'], slot['sim_dmg'] = int(max_dmg), int(sim_dmg)
			except asyncio.CancelledError:
				raise
			except Exception as e:
				_log_once(("slot", side, i, type(e).__name__), "debug", f"[stats] damage estimate for slot {side}{i + 1} failed: {type(e).__name__}: {e}")

	await _publish_roster(client, members, parts, alive_ally_map, alive_enemy_map, member, target, view_target, local_ids)

	if not slot_info:
		return None
	return (stat_lines, ally_names, enemy_names, ally_index, enemy_index, school_name, slot_info)


_last_roster: dict | None = None


def pop_roster() -> dict | None:
	"""Roster of the last `total_stats` call (consumed once by the backend, which forwards it to the Stats page)."""
	global _last_roster
	r, _last_roster = _last_roster, None
	return r


async def local_owner_ids(clients) -> set:
	"""Owner ids of every locally hooked client (their hands are readable from local memory)."""
	ids = set()
	for c in clients or []:
		ids |= await _client_ids(c)
	return ids


async def _publish_roster(client, members, parts, ally_map, enemy_map, member, target, view_target, local_ids):
	global _last_roster
	try:
		from src import duel_roster as DR
		picked = {id(x) for x in (member, target) if x is not None}
		entries = []
		for side, tracked, amap in (("ally", _tracked_allies, ally_map), ("enemy", _tracked_enemies, enemy_map)):
			for oid, name in tracked:
				ent = amap.get(oid)
				m = ent[0] if ent else None
				p = parts.get(id(m)) if m is not None else None
				entries.append(await DR.build_member(client, side, name, m, p, oid, local=oid in (local_ids or ()), dead=ent is None,
													  selected=m is not None and id(m) in picked))
		_last_roster = DR.group_sides(entries)
		_last_roster["round"] = await DR.duel_round(client)
	except asyncio.CancelledError:
		raise
	except Exception as e:
		_log_once(("roster", type(e).__name__), "debug", f"[stats] roster unavailable: {type(e).__name__}: {e}")


async def _stat_lines(client, members, member, target, member_id, target_id, base_damage, school_id, force_crit, force_school, global_effect):
	"""(stat_lines, school_name, effective_school_id). Every field is read independently with a default."""
	participant = await _safe(member.get_participant(), None, "participant")
	stats = await _safe(member.get_stats(), None, "game_stats")

	member_name = _clean_name(await _safe(member.name(), None, "name")) or (await _entity_name(client, member_id) if member_id is not None else None) or '?'
	member_type = await _safe(enemy_type_str(member), '?', "enemy_type")
	template_id = await _safe(participant.template_id_full(), 0, "template_id") if participant else 0
	npc_template = await _safe(participant.fetch_npc_behavior_template(), None, "npc_template") if participant else None
	template_name = (await _safe(npc_template.behavior_name(), 'N/A', "behavior_name")) if npc_template else 'N/A'

	real_school_id = await _safe(participant.primary_magic_school_id(), 0, "school") if participant else 0
	if school_id == 'target':
		tp = await _safe(target.get_participant(), None)
		school_id = await _safe(tp.primary_magic_school_id(), real_school_id, "school") if tp else real_school_id
	elif not school_id or not force_school:
		school_id = real_school_id
	school_name = _school(real_school_id)
	temp_school_name = _school(school_id)

	power_pips = await _safe(member.power_pips(), 0, "power_pips")
	pips = await _safe(member.normal_pips(), 0, "pips")
	shadow_pips = await _safe(member.shadow_pips(), 0, "shadow_pips")
	health = await _safe(member.health(), 0, "health")
	max_health = await _safe(member.max_health(), 0, "max_health")
	if not max_health and participant:
		max_health = await _safe(participant.max_player_health(), 0, "max_player_health")
	pct = int(health / max_health * 100) if max_health else 0

	async def _pair(by_school, universal):
		raw = await _safe(by_school(), {}, "stat") if stats else {}
		uni = await _safe(universal(), 0, "stat") if stats else 0
		try:
			return add_universal_stat(raw, uni)
		except Exception:
			return {}

	real_resistances = to_percent(await _pair(stats.dmg_reduce_percent, stats.dmg_reduce_percent_all)) if stats else {}
	real_damages = to_percent(await _pair(stats.dmg_bonus_percent, stats.dmg_bonus_percent_all)) if stats else {}
	real_pierces = to_percent(await _pair(stats.ap_bonus_percent, stats.ap_bonus_percent_all)) if stats else {}
	real_crits = await _pair(stats.critical_hit_rating_by_school, stats.critical_hit_rating_all) if stats else {}
	real_blocks = await _pair(stats.block_rating_by_school, stats.block_rating_all) if stats else {}

	masteries = await _safe(get_str_masteries(member), [], "masteries")
	masteries_str = ', '.join(masteries)

	total_pips = (power_pips * 2) + (shadow_pips * 3.6) + pips
	dpp = shadow_damage_per_pip.get(school_id, 100)
	if not base_damage:
		base_damage = dpp * total_pips

	estimated_damage = await _safe(base_damage_calculation_from_id(client, members, member_id, target_id, base_damage, school_id, global_effect, force_crit=force_crit), 0, "damage estimate")
	target_name = _clean_name(await _safe(target.name(), None, "name")) or (await _entity_name(client, target_id) if target_id is not None else None) or '?'

	resistances, raw_boosts = to_seperated_str_stats(real_resistances)
	damages, _ = to_seperated_str_stats(real_damages)
	pierces, _ = to_seperated_str_stats(real_pierces)
	crits, _ = to_seperated_str_stats(real_crits)
	blocks, _ = to_seperated_str_stats(real_blocks)

	stat_lines = [
		{'key': 'est_dmg',     'label': 'Est. Max Dmg',  'value': f'{int(estimated_damage)} vs {target_name}'},
		{'key': 'name',        'label': 'Name',          'value': f'{member_name} - {member_type} - {school_name}'},
		{'key': 'template_id', 'label': 'Template ID',   'value': str(template_id)},
		{'key': 'template_name','label': 'Template Name', 'value': template_name},
		{'key': 'power_pips',  'label': 'Power Pips',    'value': str(power_pips)},
		{'key': 'pips',        'label': 'Pips',          'value': str(pips)},
		{'key': 'shadow_pips', 'label': 'Shadow Pips',   'value': str(shadow_pips)},
		{'key': 'health',      'label': 'Health',        'value': f'{health}/{max_health} ({pct}%)'},
		{'key': 'boosts',      'label': 'Boosts',        'value': dict_to_str(raw_boosts, take_abs=True)},
		{'key': 'resists',     'label': 'Resists',       'value': dict_to_str(resistances)},
		{'key': 'damages',     'label': 'Damages',       'value': dict_to_str(damages)},
		{'key': 'pierces',     'label': 'Pierces',       'value': dict_to_str(pierces)},
		{'key': 'crits',       'label': 'Crits',         'value': dict_to_str(crits)},
		{'key': 'blocks',      'label': 'Blocks',        'value': dict_to_str(blocks)},
		{'key': 'masteries',   'label': 'Masteries',     'value': masteries_str},
	]
	return stat_lines, temp_school_name, school_id


def dict_to_str(input_dict: Dict[str, float], seperator_1: str = ': ', seperator_2: str = ', ', take_abs: bool = False, key_blacklist: List[str] = ['WhirlyBurly', 'Gardening', 'CastleMagic', 'Cantrips', 'Fishing']) -> str:
    # Converts a str stats dict to a GUI readable list of stats
    output_str = ''
    for key in list(input_dict.keys()):
        if key not in key_blacklist:
            if not take_abs:
                output_str += f'{key}{seperator_1}{int(input_dict[key])}{seperator_2}'

            else:
                output_str += f'{key}{seperator_1}{abs(int(input_dict[key]))}{seperator_2}'

    return output_str


def to_gui_str(stats, seperator: str = '\n') -> str:
    # Converts the total stats into GUI readable strings
    str_stats_list = []
    for stat in stats:
        if type(stat) == Dict[str, float]:
            str_stats_list.append(dict_to_str(stat))

        else:
            str_stats_list.append(str(stat))

    str_stats = seperator.join(str_stats_list)

    return str_stats