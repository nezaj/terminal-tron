"""Unit tests for tron.py's pure helpers — the joiner countdown-sync logic.

Run directly (`uv run python test_tron.py`) or via pytest. Importing tron pulls in
curses/netdb/ui but needs no terminal or network at import time.
"""

import math

import tron
from game import COUNTDOWN_MS

CD = COUNTDOWN_MS / 1000.0


def test_joiner_countdown_starts_local_timer():
    # First frame the joiner sees 'countdown' → starts a local CD-second timer.
    phase, target = tron._joiner_phase("countdown", "lobby", 100.0, 0.0)
    assert phase == "countdown"
    assert target == 100.0 + CD


def test_joiner_countdown_stays_until_local_deadline():
    phase, target = tron._joiner_phase("countdown", "countdown", 101.5, 103.0)
    assert phase == "countdown" and target == 103.0  # target unchanged mid-count


def test_joiner_countdown_expires_locally():
    phase, _ = tron._joiner_phase("countdown", "countdown", 103.1, 103.0)
    assert phase == "playing"


def test_joiner_ignores_clock_skew():
    # THE REGRESSION: the joiner never consults the wall-clock startsAt, so even if
    # the host's deadline is already "in the past" from the joiner's perspective
    # (clock ahead / slow write), first sight of 'countdown' still yields a full
    # local CD-second countdown instead of skipping straight to the race.
    phase, target = tron._joiner_phase("countdown", "finished", 5000.0, 0.0)
    assert phase == "countdown"
    assert target == 5000.0 + CD


def test_joiner_syncs_to_real_playing_start():
    # When the host's status=playing actually lands, jump to playing even if the
    # local timer hasn't expired — never overrun the real race start.
    phase, _ = tron._joiner_phase("playing", "countdown", 101.0, 103.0)
    assert phase == "playing"


def test_joiner_lobby_and_finished_passthrough():
    assert tron._joiner_phase("lobby", None, 1.0, 0.0)[0] == "lobby"
    assert tron._joiner_phase("finished", "playing", 1.0, 0.0)[0] == "finished"


def test_joiner_countdown_digit_counts_3_2_1_go():
    # The shown digit = ceil(target - now): 3 → 2 → 1 → 0 (GO) over CD seconds.
    now0, target = 100.0, 100.0 + CD
    assert math.ceil(target - now0) == 3
    assert math.ceil(target - (now0 + 1.0)) == 2
    assert math.ceil(target - (now0 + 2.0)) == 1
    assert max(0, math.ceil(target - (now0 + CD))) == 0


def _run_all():
    fns = [v for k, v in globals().items() if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"\n{len(fns)} passed")


if __name__ == "__main__":
    _run_all()
