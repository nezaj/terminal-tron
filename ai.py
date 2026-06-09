"""Campaign AI — board primitives + the five-stage bot ladder.

Pure logic over the same encoded-cell board as game.py (cell = y*width + x):
no curses, no network, deterministic given an injected RNG, so everything here
is unit-testable (see test_ai.py). The campaign loop owns the clock; it calls
`bot.choose(me, opp, w, h)` once per tick and feeds the answer to game.step().

The ladder (see CAMPAIGN_SPEC.md):
  1 Sparky  — keep going, swerve when forced   (replans every 3 ticks, ε=0.25)
  2 Vector  — greedy 1-ply: most free neighbors (replans every 2 ticks, ε=0.10)
  3 Circuit — flood-fill space maximizer (won't trap itself)
  4 Reaper  — Voronoi territory control (leans toward cutting you off)
  5 MCP     — iterative-deepening alpha-beta minimax (4–6 plies) on a time budget
"""

from __future__ import annotations

import random
import time
from collections import deque

from game import DIRS, OPPOSITE, encode

# --- Board primitives -----------------------------------------------------------


def occupied(cycles, width: int) -> set[int]:
    """Every solid cell: all trails plus the heads of living cycles."""
    occ: set[int] = set()
    for c in cycles:
        occ.update(c.trail)
        if c.alive:
            occ.add(encode(c.x, c.y, width))
    return occ


def safe_moves(x: int, y: int, direction: str, occ: set[int], w: int, h: int):
    """Immediately survivable moves from a head: list of (dir, (nx, ny)).

    Excludes the 180° reversal (game.step refuses it anyway) and any target
    cell that is out of bounds or solid.
    """
    out = []
    for d, (dx, dy) in DIRS.items():
        if d == OPPOSITE[direction]:
            continue
        nx, ny = x + dx, y + dy
        if 0 <= nx < w and 0 <= ny < h and encode(nx, ny, w) not in occ:
            out.append((d, (nx, ny)))
    return out


def flood_size(start: tuple[int, int], occ: set[int], w: int, h: int) -> int:
    """Size of the connected empty region containing `start` (BFS); 0 if solid."""
    sx, sy = start
    if not (0 <= sx < w and 0 <= sy < h) or encode(sx, sy, w) in occ:
        return 0
    seen = {encode(sx, sy, w)}
    q = deque([(sx, sy)])
    while q:
        x, y = q.popleft()
        for dx, dy in DIRS.values():
            nx, ny = x + dx, y + dy
            if 0 <= nx < w and 0 <= ny < h:
                cell = encode(nx, ny, w)
                if cell not in seen and cell not in occ:
                    seen.add(cell)
                    q.append((nx, ny))
    return len(seen)


_NBRS: dict[tuple[int, int], list[list[int]]] = {}


def _neighbors(w: int, h: int) -> list[list[int]]:
    """Per-cell in-bounds neighbor cells, cached per board size.

    Minimax runs thousands of BFS evals per decision; flat int indexing here is
    what keeps a 4–6 ply search inside the per-tick time budget.
    """
    nbrs = _NBRS.get((w, h))
    if nbrs is None:
        nbrs = []
        for c in range(w * h):
            x, y = c % w, c // w
            cell = []
            if y > 0:
                cell.append(c - w)
            if y < h - 1:
                cell.append(c + w)
            if x > 0:
                cell.append(c - 1)
            if x < w - 1:
                cell.append(c + 1)
            nbrs.append(cell)
        _NBRS[(w, h)] = nbrs
    return nbrs


def _dists(head_cell: int, solid: bytearray, nbrs: list[list[int]]) -> list[int]:
    """Tick-distance from a (solid) head cell to every empty cell; -1 = unreachable."""
    dist = [-1] * len(nbrs)
    q = deque()
    for c in nbrs[head_cell]:
        if not solid[c]:
            dist[c] = 1
            q.append(c)
    while q:
        c = q.popleft()
        d1 = dist[c] + 1
        for c2 in nbrs[c]:
            if not solid[c2] and dist[c2] < 0:
                dist[c2] = d1
                q.append(c2)
    return dist


def _territory(me, opp, occ, w, h):
    """Dual-BFS split: (mine, theirs, my_reach, their_reach).

    mine/theirs = cells each head reaches strictly first (ties count for
    neither); reach = total cells each head can reach at all.
    """
    nbrs = _neighbors(w, h)
    solid = bytearray(w * h)
    for cell in occ:
        if 0 <= cell < w * h:
            solid[cell] = 1
    dm = _dists(encode(me[0], me[1], w), solid, nbrs)
    do = _dists(encode(opp[0], opp[1], w), solid, nbrs)
    mine = theirs = my_reach = their_reach = 0
    for d, o in zip(dm, do):
        if d >= 0:
            my_reach += 1
            if o < 0 or d < o:
                mine += 1
        if o >= 0:
            their_reach += 1
            if d < 0 or o < d:
                theirs += 1
    return mine, theirs, my_reach, their_reach


def voronoi(me: tuple[int, int], opp: tuple[int, int], occ: set[int], w: int, h: int):
    """Territory counts (mine, theirs): cells each head reaches strictly first."""
    mine, theirs, _, _ = _territory(me, opp, occ, w, h)
    return mine, theirs


def _free_neighbors(xy: tuple[int, int], occ: set[int], w: int, h: int) -> int:
    x, y = xy
    n = 0
    for dx, dy in DIRS.values():
        nx, ny = x + dx, y + dy
        if 0 <= nx < w and 0 <= ny < h and encode(nx, ny, w) not in occ:
            n += 1
    return n


# --- Minimax (stage 5) ----------------------------------------------------------

# A win/loss terminal must dominate any heuristic leaf: |_eval| is bounded by
# 4·w·h (≈2700 on the 38x18 board), so anything far above that works. With a
# too-small _WIN the bot prefers certain death over a bad-but-alive position.
_WIN = 100_000.0
MINIMAX_BUDGET = 0.035  # secs per decision — comfortably inside one 55 ms tick


def _eval(me, opp, occ, w, h) -> float:
    """Positive = good for `me`. Antisymmetric in the heads, so negamax works.

    Territory (cells I reach first) dominates; total reachable space breaks
    ties — claim ground AND don't box yourself in.
    """
    mine, theirs, my_reach, their_reach = _territory(me, opp, occ, w, h)
    return 3.0 * (mine - theirs) + (my_reach - their_reach)


def minimax(me, opp, occ, w, h, depth: int,
            alpha: float = -float("inf"), beta: float = float("inf"),
            deadline: float | None = None):
    """Alpha-beta negamax with `me` to move. Returns (score, best_dir).

    me/opp are (x, y, dir) triples; `occ` must already contain both heads.
    `depth` counts plies (me and opp alternate moves). Raises TimeoutError when
    `deadline` (a time.monotonic() stamp) passes mid-search.
    """
    x, y, d0 = me
    moves = safe_moves(x, y, d0, occ, w, h)
    if not moves:
        return -(_WIN + depth), None  # dead now — worse than dying deeper in
    moves.sort(key=lambda m: _free_neighbors(m[1], occ, w, h), reverse=True)
    best_score, best_dir = -float("inf"), moves[0][0]
    for d, (nx, ny) in moves:
        val = -_negamax(opp, (nx, ny, d), occ | {encode(nx, ny, w)}, w, h,
                        depth - 1, -beta, -alpha, deadline)
        if val > best_score:
            best_score, best_dir = val, d
        alpha = max(alpha, val)
        if alpha >= beta:
            break
    return best_score, best_dir


def _negamax(me, opp, occ, w, h, depth, alpha, beta, deadline) -> float:
    if deadline is not None and time.monotonic() > deadline:
        raise TimeoutError("minimax budget exhausted")
    x, y, d0 = me
    moves = safe_moves(x, y, d0, occ, w, h)
    if not moves:
        return -(_WIN + depth)
    if depth <= 0:
        return _eval((x, y), (opp[0], opp[1]), occ, w, h)
    moves.sort(key=lambda m: _free_neighbors(m[1], occ, w, h), reverse=True)
    best = -float("inf")
    for d, (nx, ny) in moves:
        val = -_negamax(opp, (nx, ny, d), occ | {encode(nx, ny, w)}, w, h,
                        depth - 1, -beta, -alpha, deadline)
        if val > best:
            best = val
        alpha = max(alpha, val)
        if alpha >= beta:
            break
    return best


# --- The ladder strategies ------------------------------------------------------
# Each takes (me, opp, occ, safe, w, h, rng) — me/opp are game.Cycle objects,
# `safe` is the non-empty safe_moves list — and returns a direction.


def _s_cruise(me, opp, occ, safe, w, h, rng) -> str:
    """Stage 1 — keep going; only swerve (randomly) when straight ahead is death."""
    dirs = [d for d, _ in safe]
    if me.dir in dirs:
        return me.dir
    return rng.choice(dirs)


def _s_greedy(me, opp, occ, safe, w, h, rng) -> str:
    """Stage 2 — 1-ply greedy: take the move with the most free neighbors."""
    return max(safe, key=lambda m: (_free_neighbors(m[1], occ, w, h),
                                    m[0] == me.dir))[0]


def _s_flood(me, opp, occ, safe, w, h, rng) -> str:
    """Stage 3 — space keeper: maximize reachable empty cells (never traps itself)."""
    return max(safe, key=lambda m: (flood_size(m[1], occ, w, h),
                                    _free_neighbors(m[1], occ, w, h),
                                    m[0] == me.dir))[0]


def _s_voronoi(me, opp, occ, safe, w, h, rng) -> str:
    """Stage 4 — territory: maximize (cells I reach first − cells they do)."""
    opp_head = (opp.x, opp.y)

    def gain(m):
        d, (nx, ny) = m
        mine, theirs = voronoi((nx, ny), opp_head, occ | {encode(nx, ny, w)}, w, h)
        return (mine - theirs, flood_size((nx, ny), occ, w, h), d == me.dir)

    return max(safe, key=gain)[0]


def _s_minimax(me, opp, occ, safe, w, h, rng) -> str:
    """Stage 5 — iterative-deepening alpha-beta: deepest finished answer wins.

    Depth 2 completes in a few ms even on an open board and deeper passes
    refine it until the budget runs out; as trails shrink the search space,
    the full 6 plies complete.
    """
    deadline = time.monotonic() + MINIMAX_BUDGET
    me_t, opp_t = (me.x, me.y, me.dir), (opp.x, opp.y, opp.dir)
    best = safe[0][0]
    for depth in (2, 4, 6):
        try:
            _, d = minimax(me_t, opp_t, occ, w, h, depth, deadline=deadline)
        except TimeoutError:
            break
        if d is not None:
            best = d
    return best


# --- Bot: a strategy wrapped in its stage handicaps -------------------------------


class Bot:
    """One rung of the ladder: a strategy plus the stage's handicaps.

    `replan_every` — between replans the bot commits to its last heading (low
    stages feel locked-in), but it still swerves if that heading turned fatal,
    so no stage ever suicides while an escape exists.
    `mistake` — on a replan, the chance of grabbing a random safe move instead
    of asking the strategy.
    """

    def __init__(self, strategy, replan_every: int = 1, mistake: float = 0.0,
                 rng: random.Random | None = None):
        self.strategy = strategy
        self.replan_every = replan_every
        self.mistake = mistake
        self.rng = rng or random.Random()
        self.reset()

    def reset(self) -> None:
        """Forget cadence state between rounds."""
        self._tick = -1
        self._dir: str | None = None

    def choose(self, me, opp, w: int, h: int) -> str:
        """Direction for `me` (a game.Cycle) this tick.

        Never returns an immediately fatal move while a safe one exists.
        """
        self._tick += 1
        occ = occupied([me, opp], w)
        safe = safe_moves(me.x, me.y, me.dir, occ, w, h)
        if not safe:
            return me.dir  # boxed in — ride it out
        dirs = [d for d, _ in safe]
        if self._dir in dirs and self._tick % self.replan_every:
            return self._dir  # committed heading, still survivable
        if self.mistake and self.rng.random() < self.mistake:
            self._dir = self.rng.choice(dirs)
        else:
            self._dir = self.strategy(me, opp, occ, safe, w, h, self.rng)
        return self._dir


_LADDER = [
    (_s_cruise, 3, 0.25),
    (_s_greedy, 2, 0.10),
    (_s_flood, 1, 0.0),
    (_s_voronoi, 1, 0.0),
    (_s_minimax, 1, 0.0),
]


def make_bot(stage: int, rng: random.Random | None = None) -> Bot:
    """Bot for campaign stage index 0–4 (Sparky → MCP)."""
    strategy, every, eps = _LADDER[stage]
    return Bot(strategy, every, eps, rng)
