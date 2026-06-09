"""Pure Tron simulation — no DB, no curses, fully unit-testable.

A cell is encoded as a single int `y * width + x` (compact for the synced frame).
The host advances the simulation with `step()`; everyone renders the `frame_of()`
snapshot.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# --- Tunable constants --------------------------------------------------------

WIDTH = 38  # each cell renders 2 chars wide (square cells) → ~80 columns
HEIGHT = 18
MAX_PLAYERS = 2  # a match is strictly 1v1 (the lobby fills at 2 and starts)
COUNTDOWN_MS = 3000
MATCH_WINS = 3  # round wins needed to take a multiplayer match (first to 3)

# Speed dial: 7 tick intervals (ms), slow → fast. The host picks one with the 1–7
# keys (or [ / ]) and publishes it (games.tickMs) so every player ticks in step.
# Each player publishes off-thread (CoalescingWriter), so these are fully reachable.
SPEEDS = [130, 100, 75, 55, 42, 33, 25]  # ms/tick → ~8, 10, 13, 18, 24, 30, 40 per sec
DEFAULT_SPEED = 3  # index → 55 ms (~18 ticks/sec)

DIRS = {
    "up": (0, -1),
    "down": (0, 1),
    "left": (-1, 0),
    "right": (1, 0),
}
OPPOSITE = {"up": "down", "down": "up", "left": "right", "right": "left"}


# --- Cell encoding ------------------------------------------------------------


def encode(x: int, y: int, width: int) -> int:
    return y * width + x


def decode(cell: int, width: int) -> tuple[int, int]:
    return cell % width, cell // width


# --- Cycle (one player's light-cycle) -----------------------------------------


@dataclass
class Cycle:
    id: str
    name: str
    color_idx: int
    x: int
    y: int
    dir: str
    alive: bool = True
    trail: list[int] = field(default_factory=list)  # encoded cells behind the head


# --- Spawns -------------------------------------------------------------------


def spawns(n: int, width: int, height: int) -> list[tuple[int, int, str]]:
    """Up to 6 well-separated spawn slots around the arena, each facing inward."""
    m = 3
    cx, cy = width // 2, height // 2
    slots = [
        (m, cy, "right"),  # left wall
        (width - 1 - m, cy, "left"),  # right wall
        (cx, m, "down"),  # top wall
        (cx, height - 1 - m, "up"),  # bottom wall
        (m, m, "right"),  # top-left
        (width - 1 - m, height - 1 - m, "left"),  # bottom-right
    ]
    return slots[:n]


def reset_for_round(cycles: list[Cycle], width: int, height: int) -> None:
    """Place every cycle at a fresh spawn, clear trails, revive — for a rematch."""
    slots = spawns(len(cycles), width, height)
    for c, (x, y, d) in zip(cycles, slots):
        c.x, c.y, c.dir = x, y, d
        c.alive = True
        c.trail = []


# --- Simulation step ----------------------------------------------------------


def step(
    cycles: list[Cycle], inputs: dict[str, str], width: int, height: int
) -> None:
    """Advance the world one tick, in place.

    `inputs` maps cycle id -> desired direction. A 180° reversal is ignored.
    Death this tick = next cell is out of bounds, on any existing trail/wreck,
    on another cycle's current head, or targeted by two cycles at once.
    """
    alive = [c for c in cycles if c.alive]

    # Solid cells: every trail (alive or wrecked) plus current heads of the living.
    occupied: set[int] = set()
    for c in cycles:
        occupied.update(c.trail)
        if c.alive:
            occupied.add(encode(c.x, c.y, width))

    # Resolve each living cycle's direction and target cell.
    nexts: dict[str, tuple[int, int, str]] = {}
    for c in alive:
        want = inputs.get(c.id)
        ndir = want if (want in DIRS and want != OPPOSITE[c.dir]) else c.dir
        dx, dy = DIRS[ndir]
        nexts[c.id] = (c.x + dx, c.y + dy, ndir)

    # Count in-bounds target cells to catch two cycles diving at the same square.
    target_count: dict[tuple[int, int], int] = {}
    for nx, ny, _ in nexts.values():
        if 0 <= nx < width and 0 <= ny < height:
            target_count[(nx, ny)] = target_count.get((nx, ny), 0) + 1

    dead_now: set[str] = set()
    for c in alive:
        nx, ny, _ = nexts[c.id]
        if not (0 <= nx < width and 0 <= ny < height):
            dead_now.add(c.id)  # wall
        elif encode(nx, ny, width) in occupied:
            dead_now.add(c.id)  # trail / wreck / another head (head-on swap)
        elif target_count.get((nx, ny), 0) > 1:
            dead_now.add(c.id)  # same-cell collision

    for c in alive:
        if c.id in dead_now:
            c.alive = False
            c.trail.append(encode(c.x, c.y, width))  # wreck stays solid + drawn
            continue
        nx, ny, ndir = nexts[c.id]
        c.trail.append(encode(c.x, c.y, width))
        c.x, c.y, c.dir = nx, ny, ndir


# --- Round state queries ------------------------------------------------------


def living(cycles: list[Cycle]) -> list[Cycle]:
    return [c for c in cycles if c.alive]


def is_over(cycles: list[Cycle]) -> bool:
    return len(living(cycles)) <= 1


def winner_name(cycles: list[Cycle]) -> str | None:
    """Name of the sole survivor, or None for a draw. Call only when is_over()."""
    alive = living(cycles)
    return alive[0].name if len(alive) == 1 else None


# --- Multiplayer match scoring ------------------------------------------------


def tally_round(scores: dict, winner_id: str, wins_needed: int = MATCH_WINS):
    """Apply one round's result to the running match scores (pure).

    `winner_id` is the round winner's player id, or "" for a draw (no point to
    anyone — the round is replayed). Returns (new_scores, match_over). The host
    calls this when it crowns a round, then publishes the new scores on the game
    row so every client can show the running tally.
    """
    scores = dict(scores)
    if winner_id:
        scores[winner_id] = scores.get(winner_id, 0) + 1
        return scores, scores[winner_id] >= wins_needed
    return scores, False


# --- Frame (the synced render snapshot) ---------------------------------------


def frame_of(cycles: list[Cycle], tick: int, tick_ms: int | None = None) -> dict:
    frame = {
        "tick": tick,
        "cycles": [
            {
                "id": c.id,
                "name": c.name,
                "colorIdx": c.color_idx,
                "x": c.x,
                "y": c.y,
                "dir": c.dir,  # joiner needs this to extrapolate between frames
                "alive": c.alive,
                "trail": c.trail,
            }
            for c in cycles
        ],
    }
    if tick_ms is not None:
        frame["tickMs"] = tick_ms  # so the joiner can time its prediction
    return frame
