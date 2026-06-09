"""Unit tests for the campaign AI ladder (ai.py).

Run directly (`uv run python test_ai.py`) or via pytest if installed.
Covers: board primitives (safe_moves / flood_size / voronoi), minimax picking
the open side and honoring its deadline, the no-suicide invariant for all five
stages over randomized boards, and a quick ladder-strength sanity duel.
"""

import random
import time

from ai import (
    MINIMAX_BUDGET,
    flood_size,
    make_bot,
    minimax,
    occupied,
    safe_moves,
    voronoi,
)
from game import DIRS, OPPOSITE, Cycle, decode, encode, is_over, spawns, step

W, H = 10, 10


def c(id, x, y, d, **kw):
    return Cycle(id=id, name=id.upper(), color_idx=0, x=x, y=y, dir=d, **kw)


def test_occupied_trails_and_heads():
    a = c("a", 2, 2, "right", trail=[encode(1, 2, W)])
    b = c("b", 7, 7, "left", alive=False, trail=[encode(7, 7, W)])
    occ = occupied([a, b], W)
    assert encode(1, 2, W) in occ          # trail
    assert encode(2, 2, W) in occ          # living head
    assert encode(7, 7, W) in occ          # wreck cell stays solid
    assert len(occ) == 3                   # dead head not double-added


def test_safe_moves_excludes_reverse_and_solid():
    occ = {encode(5, 4, W)}  # cell above is solid
    moves = dict(safe_moves(5, 5, "right", occ, W, H))
    assert "left" not in moves             # 180° reversal
    assert "up" not in moves               # solid
    assert moves == {"right": (6, 5), "down": (5, 6)}


def test_safe_moves_walls():
    moves = dict(safe_moves(0, 0, "up", set(), W, H))
    assert moves == {"right": (1, 0)}      # up/left off-board, down is reverse


def test_flood_size_open_board():
    assert flood_size((0, 0), set(), 4, 4) == 16
    assert flood_size((0, 0), {encode(0, 0, 4)}, 4, 4) == 0  # solid start


def test_flood_size_walled_region():
    # Vertical wall at x=2 splits a 5x5 board: left region is 2x5 = 10 cells.
    occ = {encode(2, y, 5) for y in range(5)}
    assert flood_size((0, 0), occ, 5, 5) == 10
    assert flood_size((4, 4), occ, 5, 5) == 10


def test_voronoi_symmetric_split():
    mine, theirs = voronoi((1, 2), (5, 2), {encode(1, 2, 7), encode(5, 2, 7)}, 7, 5)
    assert mine == theirs > 0


def test_voronoi_closer_head_claims_more():
    mine, theirs = voronoi((4, 4), (8, 8), {encode(4, 4, 10), encode(8, 8, 10)}, 10, 10)
    assert mine > theirs


def _corridor():
    """1-row corridor: me at x=2 facing up (so left AND right are legal).

    Left pocket = 2 cells, right side (up to the opponent at x=9) = 6 cells.
    """
    w, h = 10, 1
    me = (2, 0, "up")
    opp = (9, 0, "left")
    occ = {encode(2, 0, w), encode(9, 0, w)}
    return me, opp, occ, w, h


def test_minimax_picks_open_side():
    me, opp, occ, w, h = _corridor()
    for depth in (2, 4, 6):
        _, d = minimax(me, opp, occ, w, h, depth)
        assert d == "right", f"depth {depth} chose {d}"


def test_minimax_prefers_survival_over_pocket_death():
    """Regression: a survivable-but-losing region must beat a dead-end pocket.

    With _WIN too small, a forced death inside the horizon outranked a large
    territory deficit and stage 5 drove itself into pockets when cut off.
    """
    w, h = 38, 18
    occ = {encode(10, y, w) for y in range(h)}  # full-height wall splits the board
    occ |= {encode(x, y, w) for x, y in
            [(6, 7), (6, 9), (7, 7), (7, 9), (8, 8)]}  # 2-cell dead-end pocket
    me, opp = (5, 8, "right"), (20, 8, "left")
    occ |= {encode(5, 8, w), encode(20, 8, w)}
    for depth in (2, 4, 6):
        _, d = minimax(me, opp, occ, w, h, depth)
        assert d != "right", f"depth {depth} drove into the dead-end pocket"


def test_minimax_deadline_raises():
    me, opp, occ, w, h = _corridor()
    try:
        minimax(me, opp, set(), w, 20, 8, deadline=time.monotonic() - 1)
        raised = False
    except TimeoutError:
        raised = True
    assert raised


def test_stage5_choose_is_time_bounded():
    you = c("you", 3, 9, "right")
    cpu = c("cpu", 34, 9, "left")
    bot = make_bot(4, random.Random(7))
    t0 = time.monotonic()
    d = bot.choose(cpu, you, 38, 18)
    elapsed = time.monotonic() - t0
    assert d in DIRS
    assert elapsed < MINIMAX_BUDGET * 4  # deadline granularity is one eval


def test_bots_never_suicide_when_escape_exists():
    """All five stages, randomized boards: the chosen move is never fatal."""
    for seed in range(40):
        rng = random.Random(seed)
        solid = {encode(rng.randrange(W), rng.randrange(H), W) for _ in range(25)}
        free = [cell for cell in range(W * H) if cell not in solid]
        rng.shuffle(free)
        mx, my = decode(free[0], W)
        ox, oy = decode(free[1], W)
        me = c("me", mx, my, rng.choice(list(DIRS)), trail=[])
        opp = c("opp", ox, oy, "left", trail=[cell for cell in solid])
        occ = occupied([me, opp], W)
        legal = dict(safe_moves(me.x, me.y, me.dir, occ, W, H))
        if not legal:
            continue
        for stage in range(5):
            bot = make_bot(stage, random.Random(seed * 5 + stage))
            d = bot.choose(me, opp, W, H)
            assert d in legal, f"stage {stage} seed {seed}: fatal move {d}"


def _duel(stage_a, stage_b, w, h, seed, max_ticks=600):
    """Bot-vs-bot game on a fresh board; returns 'a', 'b', or 'draw'."""
    (ax, ay, ad), (bx, by, bd) = spawns(2, w, h)
    a = Cycle("a", "A", 0, ax, ay, ad)
    b = Cycle("b", "B", 1, bx, by, bd)
    bot_a = make_bot(stage_a, random.Random(seed))
    bot_b = make_bot(stage_b, random.Random(seed + 9999))
    for _ in range(max_ticks):
        if is_over([a, b]):
            break
        step([a, b], {"a": bot_a.choose(a, b, w, h),
                      "b": bot_b.choose(b, a, w, h)}, w, h)
    assert is_over([a, b]), "duel did not terminate"
    if a.alive:
        return "a"
    return "b" if b.alive else "draw"


def test_duels_terminate_and_higher_stage_wins():
    """Flood-fill (stage 3) should dominate the stage-1 random cruiser."""
    wins = {"a": 0, "b": 0, "draw": 0}
    for seed in range(9):
        wins[_duel(2, 0, 14, 10, seed)] += 1
    assert wins["a"] > wins["b"], f"ladder inverted: {wins}"


def test_minimax_stage_survives_a_full_duel():
    """Stage 5 plays a whole game without error and beats the greedy bot."""
    wins = {"a": 0, "b": 0, "draw": 0}
    for seed in range(5):
        wins[_duel(4, 1, 14, 10, seed)] += 1
    assert wins["a"] >= wins["b"], f"minimax lost the ladder: {wins}"


def _run_all():
    fns = [v for k, v in globals().items() if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"\n{len(fns)} passed")


if __name__ == "__main__":
    _run_all()
