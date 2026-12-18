"""Intent-driven settlement search, independent of MCP and the game process."""

from dataclasses import dataclass
from math import cos, radians, sin, sqrt
from typing import Literal, get_args

Direction = Literal["ALL", "E", "NE", "N", "NW", "W", "SW", "S", "SE"]
Goal = Literal["resources", "food", "production", "defense", "near", "explore"]
Water = Literal["any", "fresh", "coast"]
GOALS = get_args(Goal)
HEADINGS = get_args(Direction)[1:]


@dataclass(frozen=True)
class Tile:
    x: int
    y: int
    terrain: str
    feature: str
    kind: str  # land, blocked, wonder
    water: str
    river: bool
    resource: str  # '*' strategic, '+' luxury
    state: str  # fog, free, city, own_city, taken
    food: int | None
    production: int | None

    @property
    def pos(self):
        return self.x, self.y

    @property
    def hill(self):
        return self.terrain.endswith("_HILLS")


def parse_scan(lines):
    tiles = []
    turn = width = count = None
    for line in lines:
        key, *v = line.split("|")
        if key == "SITE_ERROR":
            raise ValueError(v[0])
        if key == "SITE_TURN":
            turn, width = map(int, v)
        elif key == "SITE_COUNT":
            count = int(v[0])
        elif key == "SITE":
            x, y, terrain, feature, kind, wet, river, resource, state, f, p = v
            tiles.append(
                Tile(
                    int(x),
                    int(y),
                    terrain.removeprefix("TERRAIN_"),
                    feature.removeprefix("FEATURE_"),
                    kind,
                    wet,
                    river == "1",
                    "" if resource == "-" else resource,
                    state,
                    None if f == "-" else int(f),
                    None if p == "-" else int(p),
                )
            )
    if not width or turn is None or not tiles or count != len(tiles):
        raise ValueError("Missing or incomplete live settlement scan")
    return turn, width, tiles


def offset(a, b, width):
    # Odd rows are half a hex to the right; positive Y is up on this board.
    dx = b[0] - a[0] + ((b[1] & 1) - (a[1] & 1)) / 2
    if width:
        dx -= round(dx / width) * width
    return dx, b[1] - a[1]


def distance(a, b, width):
    dx, dy = offset(a, b, width)
    return int(max(abs(dy), abs(dx) + abs(dy) / 2))


def in_sector(origin, target, width, direction):
    if direction == "ALL":
        return True
    angle = radians(45 * HEADINGS.index(direction))
    dx, dy = offset(origin, target, width)
    dy *= sqrt(3) / 2
    return (
        dx * cos(angle) + dy * sin(angle)
        >= abs(dx * sin(angle) - dy * cos(angle)) - 1e-8
    )


@dataclass(frozen=True)
class Site:
    tile: Tile
    steps: int
    resources: tuple[str, ...]
    food: int | None
    production: int | None
    measured: int
    missing: int
    nearby_wonders: int

    def key(self, goal):
        # No overall utility score. Each column gets its own ordering.
        t = self.tile
        keys = {
            "food": (self.food if self.food is not None else -1,),
            "production": (self.production if self.production is not None else -1,),
            "resources": (
                sum(s.endswith(("+", "*")) for s in self.resources),
                len(self.resources),
                self.nearby_wonders,
            ),
            "defense": (int(t.hill) + int(t.river), t.hill),
            "near": (-self.steps,),
            "explore": (self.missing,),
        }
        return keys[goal] + (
            t.water == "fresh",
            t.state == "free",
            self.measured,
            -self.steps,
            -t.y,
            -t.x,
        )


def validate(radius, priorities, limit):
    if not 1 <= radius <= 12 or not 1 <= limit <= 8:
        raise ValueError("radius must be 1..12; limit must be 1..8")
    if (
        not priorities
        or len(set(priorities)) != len(priorities)
        or len(priorities) > limit
    ):
        raise ValueError("Choose distinct priorities, at least one and at most limit")
    if not set(priorities) <= set(GOALS):
        raise ValueError("Unknown settlement priority")


def _best_two(measured, attr):
    values = sorted((getattr(p, attr) for p in measured), reverse=True)
    return sum(values[:2]) if len(values) >= 2 else None


def inventory(tiles, origin, width, radius, direction, water, include_fog):
    if not any(p.pos == origin for p in tiles):
        raise ValueError("Origin is not revealed")
    towns = [p.pos for p in tiles if p.state in ("city", "own_city")]
    result = []
    for t in tiles:
        if t.kind != "land" or t.state not in ("free", "fog"):
            continue
        if (not include_fog and t.state == "fog") or (
            water != "any" and t.water != water
        ):
            continue
        d = distance(origin, t.pos, width)
        if not 0 < d <= radius or not in_sector(origin, t.pos, width, direction):
            continue
        if any(distance(c, t.pos, width) <= 3 for c in towns):
            continue
        near = [(p, distance(t.pos, p.pos, width)) for p in tiles]
        ring = [p for p, k in near if k <= 2]
        measured = [
            p
            for p, k in near
            if k == 1
            and p.state == "free"
            and p.food is not None
            and p.production is not None
            and p.kind == "land"
        ]

        resources = {
            p.resource for p in ring if p.resource and p.state in ("free", "fog")
        }
        result.append(
            Site(
                t,
                d,
                tuple(sorted(resources)),
                _best_two(measured, "food"),
                _best_two(measured, "production"),
                len(measured),
                19 - len(ring),
                sum(p.kind == "wonder" for p in ring),
            )
        )
    return result


def shortlist(sites, goals, limit):
    # Rotate objectives; number from top to bottom rather than by score.
    queues = {
        g: sorted(
            (p for p in sites if getattr(p, g, 0) is not None),
            key=lambda p: p.key(g),
            reverse=True,
        )
        for g in goals
    }
    picked = {}
    while len(picked) < min(limit, len(sites)):
        before = len(picked)
        for goal, queue in queues.items():
            item = next((s for s in queue if s.tile.pos not in picked), None)
            if item:
                picked[item.tile.pos] = (item, goal)
            if len(picked) == limit:
                break
        if before == len(picked):
            break
    return sorted(picked.values(), key=lambda pair: (-pair[0].tile.y, pair[0].tile.x))


def describe(turn, origin, direction, count, selected):
    rows = [
        (
            f"T{turn} | origin {origin}, {direction}, +Y up | {count} provisional sites; "
            f"{len(selected)} shown in geographic order, NOT a ranking."
        ),
        (
            "d=hex distance, not ETA. F/P=separate best-two sums from known free first-ring "
            "land (n samples). ?=insufficient. R=distinct nearby resources within 2 "
            "(*strategic, +luxury), not guaranteed claimable. gaps=missing cells of 19."
        ),
        (
            "SCOUT: out of sight, ownership unknown. Check current occupancy, spacing, "
            "loyalty, routes and threats before sending a settler. No founding guarantee."
        ),
    ]
    for i, (s, goal) in enumerate(selected, 1):
        t = s.tile
        status = "SCOUT" if t.state == "fog" else "VISIBLE"
        fp = "?" if s.food is None else f"{s.food}/{s.production}"
        rows.append(
            f"#{i} ({t.x},{t.y}) {goal} | {status} d={s.steps} {t.water}"
            f"{' river' if t.river else ''}{' hill' if t.hill else ''} "
            f"F/P={fp} n={s.measured} R={','.join(s.resources) or '-'} "
            f"wonders={s.nearby_wonders} gaps={s.missing}"
        )
    if not selected:
        rows.append("No matches with enough evidence. Scout or change the filters.")
    return "\n".join(rows)
