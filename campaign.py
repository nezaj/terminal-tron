"""Terminal Tron — single-player campaign: five rivals, first to 3, one-run ladder.

    uv run python campaign.py

Fully local — no InstantDB, no network. Reuses the pure sim (game.py) and the
curses arena (ui.py); the bot ladder lives in ai.py and the rival voices in
personas.py. Lose a stage and the whole run (progress + score) resets; beat all
five for the victory tally. See CAMPAIGN_SPEC.md for the design.
"""

from __future__ import annotations

import curses
import locale
import math
import random
import time

import ui
from ai import make_bot
from game import (
    COUNTDOWN_MS,
    DEFAULT_SPEED,
    HEIGHT,
    SPEEDS,
    WIDTH,
    Cycle,
    is_over,
    spawns,
    step,
)
from personas import PERSONAS, quip

_RENDER_DT = 0.008       # loop period (~125 Hz), kept equal to the one in tron
TARGET = 3               # first to 3 points takes the stage
WEIGHTS = [1, 2, 3, 5, 8]  # per-stage score weights (later rivals worth more)
GO_FLASH = 0.8           # secs the big GO! marquee covers the launch
CRASH_PAUSE = 0.6        # secs before the round-result screen accepts ENTER


def _score(tallies) -> int:
    """final score = Σ w[s]·(your points − your deaths), over the current run."""
    return sum(WEIGHTS[s] * (won - lost) for s, (won, lost) in enumerate(tallies))


def _round_view(cycles, hud: str, status_text: str, cd: int | None,
                status: str) -> ui.View:
    rcs = [ui.RCycle(c.name, c.color_idx, c.x, c.y, c.alive, c.trail)
           for c in cycles]
    return ui.View(WIDTH, HEIGHT, len(cycles[0].trail), status, "", rcs,
                   countdown=cd, hud=hud, status_text=status_text)


def _play_round(stdscr, persona, bot, hud, rng) -> str:
    """One round on a fresh board: countdown → race → result line.

    Returns "you" | "cpu" | "draw" | "quit". `hud(dy, dc)` builds the header
    bar; the would-be point is passed in so the result screen shows the new
    tally the moment the round is decided.
    """
    (px, py, pd), (cx, cy, cdir) = spawns(2, WIDTH, HEIGHT)
    you = Cycle("you", "You", 0, px, py, pd)
    cpu = Cycle("cpu", persona.name, persona.color_idx, cx, cy, cdir)
    cycles = [you, cpu]
    bot.reset()

    interval = SPEEDS[DEFAULT_SPEED] / 1000
    my_dir: str | None = None
    start = time.monotonic() + COUNTDOWN_MS / 1000
    next_tick = start
    last_sig = None

    while True:
        inp = ui.read_input(stdscr)
        if inp.quit:
            return "quit"
        if inp.direction:
            my_dir = inp.direction
        now = time.monotonic()

        if now - next_tick > 0.5:  # render stalled → resync, don't burst-tick
            next_tick = now
        while now >= next_tick and not is_over(cycles):
            inputs = {"cpu": bot.choose(cpu, you, WIDTH, HEIGHT)}
            if my_dir:
                inputs["you"] = my_dir
            step(cycles, inputs, WIDTH, HEIGHT)
            next_tick += interval

        if is_over(cycles):
            break

        if now < start:
            cd = math.ceil(start - now)
            text = "Steer with arrows / WASD  ·  first to 3 points  ·  Q quits"
        else:
            cd = 0 if now - start < GO_FLASH else None
            text = "Arrows / WASD to steer  ·  Q to quit"
        sig = (cd, text, stdscr.getmaxyx(),
               tuple((c.x, c.y, c.alive, len(c.trail)) for c in cycles))
        if sig != last_sig:
            last_sig = sig
            ui.draw_arena(stdscr, _round_view(cycles, hud(0, 0), text, cd, "playing"))
        time.sleep(_RENDER_DT)

    # --- the point + the rival's one-liner -------------------------------------
    result = "you" if you.alive else ("cpu" if cpu.alive else "draw")
    if result == "you":
        line, dy, dc = f'POINT TO YOU — {persona.name}: "{quip(persona.whines, rng)}"', 1, 0
    elif result == "cpu":
        line, dy, dc = f'POINT TO {persona.name.upper()} — "{quip(persona.taunts, rng)}"', 0, 1
    else:
        line, dy, dc = "DOUBLE DEREZZ — no point, run it back", 0, 0
    text = f"{line}   ·   ENTER to continue"
    ready_at = time.monotonic() + CRASH_PAUSE

    while True:
        inp = ui.read_input(stdscr)
        if inp.quit:
            return "quit"
        if inp.start and time.monotonic() >= ready_at:
            return result
        sig = ("result", text, stdscr.getmaxyx())
        if sig != last_sig:
            last_sig = sig
            ui.draw_arena(stdscr, _round_view(cycles, hud(dy, dc), text, None, "finished"))
        time.sleep(_RENDER_DT)


def _wait_enter(stdscr, redraw=None) -> bool:
    """Idle on the current screen until ENTER (True) or Q (False).

    `redraw` repaints the screen after a terminal resize (the static screens
    are drawn once, so without it a shrink would leave them clipped).
    """
    size = stdscr.getmaxyx()
    while True:
        inp = ui.read_input(stdscr)
        if inp.quit:
            return False
        if inp.start:
            return True
        if redraw is not None and stdscr.getmaxyx() != size:
            size = stdscr.getmaxyx()
            redraw()
        time.sleep(0.02)


def _campaign(stdscr) -> None:
    ui.init(stdscr)
    rng = random.Random()
    total = len(PERSONAS)

    def title():
        ui.draw_campaign_title(stdscr, [(p.name, p.color_idx) for p in PERSONAS])

    title()
    if not _wait_enter(stdscr, title):
        return

    while True:  # one full run per pass; a stage loss restarts it from scratch
        tallies = [[0, 0] for _ in PERSONAS]  # per-stage [points won, deaths]
        run_reset = False
        for stage, p in enumerate(PERSONAS):
            bot = make_bot(stage, rng)

            def intro(p=p, stage=stage):
                ui.draw_stage_intro(stdscr, stage + 1, total, p.name, p.color_idx,
                                    p.portrait, p.vibe, _score(tallies))

            intro()
            if not _wait_enter(stdscr, intro):
                return

            you_pts = cpu_pts = 0
            while you_pts < TARGET and cpu_pts < TARGET:
                def hud(dy=0, dc=0, _yp=you_pts, _cp=cpu_pts):
                    return (f"CAMPAIGN  ·  STAGE {stage + 1}/{total}"
                            f" vs {p.name.upper()}  ·  YOU {_yp + dy} – {_cp + dc}"
                            f"  ·  SCORE {_score(tallies) + WEIGHTS[stage] * (dy - dc)}")

                res = _play_round(stdscr, p, bot, hud, rng)
                if res == "quit":
                    return
                if res == "you":
                    you_pts += 1
                    tallies[stage][0] += 1
                elif res == "cpu":
                    cpu_pts += 1
                    tallies[stage][1] += 1

            cleared = you_pts >= TARGET
            line = quip(p.whines if cleared else p.taunts, rng)

            def result(p=p, stage=stage, cleared=cleared, line=line,
                       you_pts=you_pts, cpu_pts=cpu_pts):
                ui.draw_stage_result(stdscr, cleared, stage + 1, total, p.name,
                                     p.color_idx, p.portrait, line, you_pts,
                                     cpu_pts, _score(tallies))

            result()
            if not _wait_enter(stdscr, result):
                return
            if not cleared:
                run_reset = True
                break
        if run_reset:
            continue

        rows = [(p.name, p.color_idx, t[0], t[1], WEIGHTS[i])
                for i, (p, t) in enumerate(zip(PERSONAS, tallies))]

        def victory():
            ui.draw_victory(stdscr, rows, _score(tallies))

        victory()
        _wait_enter(stdscr, victory)
        return


def play() -> None:
    """Run the campaign under curses; returns when the player quits or wins.

    This is the embedding entry point — tron.py's mode menu calls it directly.
    """
    curses.wrapper(_campaign)


def main() -> None:
    locale.setlocale(locale.LC_ALL, "")
    try:
        play()
    except KeyboardInterrupt:
        pass
    print("\n  End of line.\n")


if __name__ == "__main__":
    main()
