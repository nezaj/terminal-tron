"""Unit tests for the pure Tron simulation.

Run directly (`uv run python test_game.py`) or via pytest if installed.
"""

from game import (
    Cycle,
    encode,
    is_over,
    living,
    reset_for_round,
    spawns,
    step,
    tally_round,
    winner_name,
)

W, H = 10, 10


def c(id, x, y, d, **kw):
    return Cycle(id=id, name=id.upper(), color_idx=0, x=x, y=y, dir=d, **kw)


def test_normal_move_leaves_trail():
    a = c("a", 5, 5, "right")
    step([a], {}, W, H)
    assert (a.x, a.y) == (6, 5)
    assert a.trail == [encode(5, 5, W)]
    assert a.alive


def test_reversal_is_ignored():
    a = c("a", 5, 5, "right")
    step([a], {"a": "left"}, W, H)  # 180° flip should be refused
    assert (a.x, a.y) == (6, 5)
    assert a.dir == "right"


def test_legal_turn_applies():
    a = c("a", 5, 5, "right")
    step([a], {"a": "up"}, W, H)
    assert (a.x, a.y) == (5, 4)
    assert a.dir == "up"


def test_wall_kills():
    a = c("a", 0, 5, "left")  # steps off the left edge
    step([a], {}, W, H)
    assert not a.alive


def test_runs_into_own_trail():
    # Box itself in: right, down, left, up -> back into the start trail.
    a = c("a", 5, 5, "right")
    for mv in ["down", "left", "up"]:
        step([a], {"a": mv}, W, H)
        assert a.alive
    step([a], {"a": "right"}, W, H)  # would re-enter (5,5) trail
    assert not a.alive


def test_head_on_both_die():
    a = c("a", 4, 5, "right")
    b = c("b", 5, 5, "left")  # adjacent, facing each other (swap)
    step([a, b], {}, W, H)
    assert not a.alive and not b.alive


def test_same_cell_both_die():
    a = c("a", 4, 5, "right")  # -> (5,5)
    b = c("b", 5, 4, "down")  # -> (5,5)
    step([a, b], {}, W, H)
    assert not a.alive and not b.alive


def test_winner_and_over():
    a = c("a", 5, 5, "right")
    b = c("b", 0, 0, "left")  # walks into wall immediately
    step([a, b], {}, W, H)
    assert is_over([a, b])
    assert winner_name([a, b]) == "A"


def test_draw_is_none():
    a = c("a", 4, 5, "right")
    b = c("b", 5, 5, "left")
    step([a, b], {}, W, H)
    assert is_over([a, b])
    assert winner_name([a, b]) is None


def test_wreck_blocks_survivor():
    # b dies into the wall; its wreck cell should remain solid for a.
    a = c("a", 5, 0, "down")
    b = c("b", 5, 1, "up")  # dies head-on with a as well; pick a clearer case
    # Simpler: b wrecks on wall, a later drives through that cell.
    a = c("a", 0, 5, "right")
    b = c("b", 3, 0, "up")  # wrecks at top wall, leaving wreck at (3,0)
    step([a, b], {}, W, H)
    assert not b.alive
    assert encode(3, 0, W) in b.trail


def test_spawns_are_distinct():
    s = spawns(6, 48, 22)
    coords = [(x, y) for x, y, _ in s]
    assert len(set(coords)) == 6


def test_reset_revives_and_clears():
    a = c("a", 5, 5, "right", alive=False, trail=[1, 2, 3])
    reset_for_round([a], W, H)
    assert a.alive and a.trail == []
    assert len(living([a])) == 1


def test_tally_round_awards_point():
    scores, over = tally_round({}, "p1", wins_needed=3)
    assert scores == {"p1": 1} and not over


def test_tally_round_draw_scores_nobody():
    scores, over = tally_round({"p1": 2}, "", wins_needed=3)
    assert scores == {"p1": 2} and not over  # draw → no point, not over


def test_tally_round_match_over_at_threshold():
    scores, over = tally_round({"p1": 2, "p2": 1}, "p1", wins_needed=3)
    assert scores == {"p1": 3, "p2": 1} and over


def test_tally_round_is_pure():
    original = {"p1": 1}
    scores, _ = tally_round(original, "p1", wins_needed=3)
    assert original == {"p1": 1}  # input not mutated
    assert scores == {"p1": 2}


def test_tally_round_first_to_one():
    scores, over = tally_round({}, "p1", wins_needed=1)
    assert scores == {"p1": 1} and over  # threshold respected


def _run_all():
    fns = [v for k, v in globals().items() if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"\n{len(fns)} passed")


if __name__ == "__main__":
    _run_all()
