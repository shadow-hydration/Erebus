"""Radar 2D: entity classification, world -> screen transform, list filter / sort, teleport safety guard.

Pure logic (no Qt, no game access): the backend (`ShellServices.radar_snapshot`) fills `RadarEntity` rows from the
client's entity list, the page (`src.ui.pages.radar`) draws them.

Wizard101 world axes: x / y horizontal, z up. Body yaw faces (-sin yaw, -cos yaw) (same convention as
`teleport_math.calculate_yaw`)."""
from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable

# ---------------------------------------------------------------- categories
PLAYER, ALLY, MOB, BOSS, NPC, REAGENT, CHEST, PORTAL, INTERACT, QUEST = (
    "player", "ally", "mob", "boss", "npc", "reagent", "chest", "portal", "interact", "quest")
OTHER_PLAYER = "other_player"          # v1.1.2: wizards of other people in the zone (not one of our hooked clients)
CATEGORIES = (PLAYER, ALLY, OTHER_PLAYER, MOB, BOSS, NPC, REAGENT, CHEST, PORTAL, INTERACT, QUEST)
SOCIAL = (ALLY, OTHER_PLAYER)          # shown / hidden by their own toggles, independent of the list filter

# list filter -> categories it shows ("" = all)
FILTERS: dict[str, tuple[str, ...]] = {
    "": CATEGORIES,
    "reagent": (REAGENT,),
    "chest": (CHEST,),
    "mob": (MOB, BOSS),
    "npc": (NPC,),
    "portal": (PORTAL,),
}

# default name rules; extended (never replaced) by data/radar_rules.json. Matched on name tokens, see `name_keys`.
DEFAULT_RULES: dict[str, list[str]] = {
    REAGENT: ["reagent", "harvest", "ash", "mistwood", "frostflower", "stoneblock", "ore", "scrapiron", "blacklotus",
              "redmandrake", "sunstone", "cattail", "lavalily", "deepmushroom", "agaveleaves", "spring", "pearl",
              "sandstone", "parchment", "shell", "bolt", "fossil", "mandrake", "lotus"],
    CHEST: ["chest", "treasurechest", "lockbox", "coffer", "strongbox"],
    PORTAL: ["door", "zonedoor", "gate", "portal", "teleport", "teleporter", "sigil", "spiral", "streamportal",
             "nanavator"],
    INTERACT: ["wisp", "healthwisp", "manawisp", "goldwisp", "lever", "switch", "button", "collect", "pickup",
               "fishingspot", "fishing"],
    NPC: ["npc", "vendor", "shop", "merchant", "trainer", "instructor", "banker", "stylist", "tailor", "professor",
          "librarian", "crafter", "bazaar", "auction", "headmaster", "quest"],
}
_IGNORE = ("player", "playerobject", "camera", "trigger", "spawner", "light", "sound", "fx", "effect", "decal")


def name_keys(name: str) -> set[str]:
    """Lower-case tokens of an object/template name (CamelCase, '_', '-', digits split) plus every contiguous join,
    so 'MistWood_01' gives {'mist', 'wood', 'mistwood', ...} and 'Forest' never matches 'ore'."""
    parts = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name or "")
    toks = [t for t in re.split(r"[^A-Za-z]+", parts.lower()) if t]
    out: set[str] = set()
    for i in range(len(toks)):
        acc = ""
        for j in range(i, min(len(toks), i + 4)):
            acc += toks[j]
            out.add(acc)
    return out


@dataclass
class RadarRules:
    words: dict[str, set[str]] = field(default_factory=lambda: {k: set(v) for k, v in DEFAULT_RULES.items()})

    @classmethod
    def load(cls, path: Path | None) -> "RadarRules":
        """Defaults + user words from `path` ({category: [word, ...]}); a broken file keeps the defaults."""
        r = cls()
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8")) if path else {}
        except (OSError, ValueError):
            data = {}
        for cat, words in (data.items() if isinstance(data, dict) else ()):
            if cat in r.words and isinstance(words, list):
                r.words[cat] |= {re.sub(r"[^a-z]", "", str(w).lower()) for w in words if str(w).strip()}
        return r

    def match(self, keys: set[str]) -> str | None:
        for cat in (CHEST, PORTAL, REAGENT, INTERACT, NPC):            # most specific first
            if keys & self.words[cat]:
                return cat
        return None


def classify_entity(object_name: str, *, behaviors: Iterable[str] = (), boss: bool = False, health: int = 0,
                    rules: RadarRules | None = None) -> str | None:
    """Radar category of a zone entity, None to skip it.

    Combat NPCs carry an `NPCBehavior` with starting health: mob, or boss when the template says so. Everything
    else goes by name rules (chest / reagent / portal / interactable / npc)."""
    rules = rules or RadarRules()
    keys = name_keys(object_name)
    if not keys or keys & set(_IGNORE) and not (keys & rules.words[NPC]):
        return None
    bset = {str(b) for b in behaviors}
    if "NPCBehavior" in bset and (health > 0 or boss):
        return BOSS if boss else MOB
    cat = rules.match(keys)
    if cat:
        return cat
    if bset & {"NPCBehavior", "QuestGiverBehavior", "ShopBehavior", "TrainerBehavior"}:
        return NPC
    return None


# ---------------------------------------------------------------- other players (v1.1.2)
PLAYER_TEMPLATE = "Player Object"      # object template of every wizard body in the zone list (ours and others')
SELF_RADIUS = 5.0                      # a wizard this close to one of our hooked clients IS that client


def is_other_player(object_name: str, gid: int, pos: tuple[float, float, float], own_gids: Iterable[int],
                    own_positions: Iterable[tuple[float, float, float]]) -> bool:
    """A zone entity is another person's wizard when its template is the player template, its global id is none of our
    hooked clients' and it does not stand on one of them (mount / pet re-parenting can give our own body another id).
    Anything doubtful is NOT reported: a missed wizard is better than one of our own clients shown twice."""
    if object_name != PLAYER_TEMPLATE:
        return False
    try:
        if not gid or int(gid) in {int(g) for g in own_gids if g}:
            return False
        if not all(math.isfinite(float(v)) for v in pos):
            return False
    except (TypeError, ValueError):
        return False
    return all(math.dist(pos, o) > SELF_RADIUS for o in own_positions)


def visible_categories(list_filter: str = "", *, show_clients: bool = True, show_players: bool = True) -> set[str]:
    """Categories the map draws: the list filter's (never the social ones), the player, the quest goal, then
    Other clients / Other players by their own toggles."""
    cats = set(FILTERS.get(list_filter, FILTERS[""])) - set(SOCIAL)
    cats |= {PLAYER, QUEST}
    if show_clients:
        cats.add(ALLY)
    if show_players:
        cats.add(OTHER_PLAYER)
    return cats


# ---------------------------------------------------------------- entities
@dataclass
class RadarEntity:
    id: str
    name: str
    category: str
    x: float
    y: float
    z: float
    yaw: float | None = None
    zone: str = ""
    dist: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict) -> "RadarEntity":
        yaw = d.get("yaw")
        return RadarEntity(str(d["id"]), str(d.get("name", "")), str(d.get("category", "")), float(d["x"]),
                           float(d["y"]), float(d["z"]), None if yaw is None else float(yaw), str(d.get("zone", "")),
                           d.get("dist"))


def distance(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return math.dist(a, b)


def merge_orbit_info(current, snap_orbit):
    """v1.2.5: orbit circle to draw when a RadarSnapshot (4 Hz) arrives while the Combat Cam also pushes its own
    throttled updates (<= 20 Hz): the newer of the two by backend `ts`. A snapshot without orbit = orbit off."""
    if not isinstance(snap_orbit, dict):
        return None
    try:
        if isinstance(current, dict) and float(current.get("ts", 0)) > float(snap_orbit.get("ts", 0)):
            return current
    except (TypeError, ValueError):
        pass
    return snap_orbit


def filter_entities(ents: Iterable[RadarEntity], *, category: str = "", query: str = "",
                    origin: tuple[float, float, float] | None = None,
                    visible: set[str] | None = None) -> list[RadarEntity]:
    """Entities of the filter's categories whose name contains every word of `query` (case-insensitive),
    nearest first (distance filled in from `origin`); the player itself is never listed. `visible` (the map's
    categories) also drops Other clients / Other players whose toggle is off."""
    allowed = FILTERS.get(category, FILTERS[""])
    if visible is not None:
        allowed = tuple(c for c in allowed if c in visible)
    words = [w for w in (query or "").lower().split() if w]
    out = []
    for e in ents:
        if e.category == PLAYER or e.category not in allowed:
            continue
        low = e.name.lower()
        if any(w not in low for w in words):
            continue
        if origin is not None:
            e.dist = distance(origin, (e.x, e.y, e.z))
        out.append(e)
    out.sort(key=lambda e: (e.dist is None, e.dist if e.dist is not None else 0.0, e.name.lower()))
    return out


# ---------------------------------------------------------------- transforms
def heading(yaw: float) -> tuple[float, float]:
    """World (x, y) unit vector the body faces."""
    return -math.sin(yaw), -math.cos(yaw)


@dataclass(frozen=True)
class RadarView:
    """World -> widget pixels. `scale` = pixels per world unit; `rotate` turns the map so the player's facing
    direction points up; otherwise world +y is up (north-up) and +x to the right."""
    cx: float
    cy: float
    scale: float
    origin: tuple[float, float]
    yaw: float = 0.0
    rotate: bool = False

    def _angle(self) -> float:
        # angle of the facing vector measured from +y; rotating the map by it puts the facing direction up
        hx, hy = heading(self.yaw)
        return math.atan2(hx, hy) if self.rotate else 0.0

    def to_screen(self, x: float, y: float) -> tuple[float, float]:
        dx, dy = x - self.origin[0], y - self.origin[1]
        a = self._angle()
        if a:
            c, s = math.cos(a), math.sin(a)
            dx, dy = dx * c - dy * s, dx * s + dy * c
        return self.cx + dx * self.scale, self.cy - dy * self.scale

    def to_world(self, sx: float, sy: float) -> tuple[float, float]:
        dx, dy = (sx - self.cx) / self.scale, (self.cy - sy) / self.scale
        a = self._angle()
        if a:
            c, s = math.cos(-a), math.sin(-a)
            dx, dy = dx * c - dy * s, dx * s + dy * c
        return self.origin[0] + dx, self.origin[1] + dy

    def screen_heading(self, yaw: float) -> float:
        """Screen angle (radians, 0 = up, clockwise) of an arrow for a body with this yaw."""
        hx, hy = heading(yaw)
        sx, sy = self.to_screen(self.origin[0] + hx, self.origin[1] + hy)
        return math.atan2(sx - self.cx, -(sy - self.cy))


# v1.1.3: six much wider levels in front of the v1.1.2 table (whole zone at a glance: 0.0015 px/unit shows ~270 000
# world units across a 400 px map). The old levels keep their scale; every old index moves up by WIDE_ZOOM_COUNT.
WIDE_ZOOM_LEVELS = (0.0015, 0.0025, 0.004, 0.006, 0.009, 0.013)
LEGACY_ZOOM_LEVELS = (0.02, 0.03, 0.045, 0.065, 0.1, 0.15, 0.22, 0.33, 0.5)
ZOOM_LEVELS = WIDE_ZOOM_LEVELS + LEGACY_ZOOM_LEVELS                       # px per world unit
WIDE_ZOOM_COUNT = len(WIDE_ZOOM_LEVELS)
DEFAULT_ZOOM = WIDE_ZOOM_COUNT + 4                                        # 0.1 px/unit: same start view as before
MINIMAP_DEFAULT_ZOOM = WIDE_ZOOM_COUNT + 3                                # 0.065 px/unit: same as before


def clamp_zoom_index(v, default: int = DEFAULT_ZOOM) -> int:
    """Any stored / typed zoom index -> a valid index (bad values give `default`)."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(f):
        return default
    return int(max(0, min(len(ZOOM_LEVELS) - 1, int(f))))


def saved_zoom_index(current, legacy=None, default: int = MINIMAP_DEFAULT_ZOOM) -> int:
    """Mini-Map zoom from the settings: `minimap_zoom_index` (v1.1.3, index into ZOOM_LEVELS) when present, else the
    v1.1.1/1.1.2 `minimap_zoom` index shifted onto the extended table (same scale), else `default`; always clamped."""
    if current is not None and not isinstance(current, bool):
        return clamp_zoom_index(current, default)
    if legacy is not None and not isinstance(legacy, bool):
        try:
            return clamp_zoom_index(int(float(legacy)) + WIDE_ZOOM_COUNT, default)
        except (TypeError, ValueError, OverflowError):
            return default
    return default


def zoom_step(index: int, wheel_delta: int) -> int:
    """Next zoom index for a mouse-wheel delta (positive = zoom in), clamped."""
    if wheel_delta == 0:
        return clamp_zoom_index(index)
    return max(0, min(len(ZOOM_LEVELS) - 1, int(index) + (1 if wheel_delta > 0 else -1)))


RING_STEPS = (100, 200, 250, 500, 1000, 2000, 2500, 5000, 10000, 20000, 25000, 50000, 100000, 200000)
RING_MIN_PX = 60.0                       # rings closer than this on screen would turn into a solid smear


def ring_step(scale: float, min_px: float = RING_MIN_PX) -> float:
    """Distance (world units) between two rings / grid lines: the first 'round' step at least `min_px` apart."""
    for s in RING_STEPS:
        if s * scale >= min_px:
            return float(s)
    return float(RING_STEPS[-1])


def ring_label(dist: float) -> str:
    """Compact ring label: 250, 2500, 25k, 1.5k, 200k (never overlapping long numbers at wide zoom)."""
    d = abs(float(dist))
    if d < 10000:
        return f"{d:.0f}"
    k = d / 1000.0
    return f"{k:.0f}k" if abs(k - round(k)) < 0.05 else f"{k:.1f}k"


# ---------------------------------------------------------------- free pan (v1.1.1)
DRAG_THRESHOLD_PX = 4.0                  # a press that moves less than this is a click (select), not a pan


@dataclass
class PanState:
    """Where the map is centred. `follow` = centred on the player (the default); a drag detaches the view and keeps
    it on a fixed world point (`center`) until `recenter()`."""
    follow: bool = True
    center: tuple[float, float] = (0.0, 0.0)

    def origin(self, player_xy: tuple[float, float]) -> tuple[float, float]:
        return player_xy if self.follow else self.center

    def recenter(self):
        self.follow = True


def drag_center(view: RadarView, dx_px: float, dy_px: float) -> tuple[float, float]:
    """New world centre after dragging the map by (dx, dy) widget pixels: the world point that was under the cursor
    stays under it (so dragging right shows what lies to the left), in north-up and rotating views alike."""
    return view.to_world(view.cx - dx_px, view.cy - dy_px)


def zoom_center(view: RadarView, new_scale: float, sx: float, sy: float) -> tuple[float, float]:
    """World centre for `new_scale` that keeps the world point under widget pixel (sx, sy) where it is."""
    wx, wy = view.to_world(sx, sy)
    at_new = RadarView(view.cx, view.cy, new_scale, (0.0, 0.0), view.yaw, view.rotate)
    ox, oy = at_new.to_world(sx, sy)                  # offset of that pixel from the centre at the new scale
    return wx - ox, wy - oy


def pan_view(cx: float, cy: float, zoom_index: int, pan: PanState, player: tuple[float, float, float] | None,
             rotate: bool) -> RadarView:
    """The view the canvas draws: centred on the player while following, on `pan.center` after a drag."""
    px, py, yaw = player if player is not None else (0.0, 0.0, 0.0)
    return RadarView(cx, cy, ZOOM_LEVELS[zoom_index], pan.origin((px, py)), yaw, rotate)


def pick(ents: Iterable[RadarEntity], view: RadarView, sx: float, sy: float, radius_px: float = 9.0):
    """Entity drawn closest to the widget point (within `radius_px`), else None."""
    best, best_d = None, radius_px
    for e in ents:
        if e.category == PLAYER:
            continue
        px, py = view.to_screen(e.x, e.y)
        d = math.hypot(px - sx, py - sy)
        if d <= best_d:
            best, best_d = e, d
    return best


# ---------------------------------------------------------------- teleport guard
MAX_TP_DISTANCE = 25000.0                 # world units; farther targets are almost always stale / another area
TP_Z_LIFT = 15.0                          # land slightly above the entity origin


def teleport_guard(target: dict | RadarEntity | None, *, current_zone: str, in_combat: bool,
                   player_pos: tuple[float, float, float] | None, loading: bool = False,
                   max_distance: float = MAX_TP_DISTANCE) -> str:
    """'ok' or the reason a radar teleport must not run:
    no_target | bad_coords | no_client | loading | in_combat | zone_changed | too_far."""
    if target is None:
        return "no_target"
    e = target if isinstance(target, RadarEntity) else None
    try:
        e = e or RadarEntity.from_dict(target)
    except (KeyError, TypeError, ValueError):
        return "bad_coords"
    coords = (e.x, e.y, e.z)
    if not all(math.isfinite(v) for v in coords) or max(abs(v) for v in coords) > 1e6:
        return "bad_coords"
    if player_pos is None:
        return "no_client"
    if loading:
        return "loading"
    if in_combat:
        return "in_combat"
    if e.zone and current_zone and e.zone != current_zone:
        return "zone_changed"
    if distance(player_pos, coords) > max_distance:
        return "too_far"
    return "ok"


def landing_point(e: RadarEntity) -> tuple[float, float, float]:
    return e.x, e.y, e.z + TP_Z_LIFT


def freecam_pose(e: RadarEntity, *, back: float = 450.0, up: float = 300.0) -> tuple[tuple[float, float, float], float, float]:
    """Freecam eye position (south-west of and above the target) + (yaw, pitch) looking at it."""
    eye = (e.x + back * 0.7071, e.y + back * 0.7071, e.z + up)
    dx, dy, dz = eye[0] - e.x, eye[1] - e.y, e.z - eye[2]
    yaw = math.atan2(dx, dy)                                   # calculate_yaw(eye, target)
    pitch = -math.atan2(dz, math.hypot(dx, dy))                # calculate_pitch(eye, target)
    return eye, yaw, pitch
