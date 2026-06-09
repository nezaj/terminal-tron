"""Terminal Tron — light-cycles in the terminal.

    uv run python tron.py

Opens a mode menu: a single-player campaign (five CPU rivals, fully local) or
multiplayer over InstantDB (create a game to get a code, share it, friends join
with the code; every player simulates its own cycle, the host referees).
See SPEC.md and CAMPAIGN_SPEC.md for the designs.
"""

from __future__ import annotations

import curses
import locale
import math
import sys
import time

import campaign
import netdb
import ui
from game import (
    COUNTDOWN_MS,
    DEFAULT_SPEED,
    DIRS,
    HEIGHT,
    MATCH_WINS,
    MAX_PLAYERS,
    OPPOSITE,
    SPEEDS,
    WIDTH,
    Cycle,
    decode,
    encode,
    spawns,
    tally_round,
)

RENDER_DT = 0.008  # loop period (~125 Hz): responsive input, smooth own cycle


def _secs_left(starts_at: int | None) -> int | None:
    if not starts_at:
        return None
    return max(0, math.ceil((starts_at - netdb.now_ms()) / 1000))


def _joiner_phase(status: str, prev_status: str | None, now: float,
                  cd_target: float) -> tuple[str, float]:
    """Joiner's acted-on phase + its local countdown deadline.

    The joiner runs its OWN monotonic countdown (started the frame it first sees
    `status == "countdown"`) instead of comparing the host's wall-clock `startsAt`
    against its own clock — so it always sees a full 3-2-1 regardless of clock skew
    between machines or how slowly the countdown write propagates. It still flips to
    `playing` the moment the host's `status=playing` actually lands (the `else`),
    so a late local timer can never run past the real race start.

    Returns (phase, cd_target); `cd_target` is a time.monotonic() stamp.
    """
    if status == "countdown":
        if prev_status != "countdown":
            cd_target = now + COUNTDOWN_MS / 1000.0
        phase = "playing" if now >= cd_target else "countdown"
    else:
        phase = status
    return phase, cd_target


def _rc_from_players(players: list[dict]) -> list[ui.RCycle]:
    ordered = sorted(players, key=lambda p: p["joinedAt"])
    return [
        ui.RCycle(p["name"], p["colorIdx"], p.get("x", 0), p.get("y", 0), True, [])
        for p in ordered
    ]


def _spawn_cycles(players: list[dict]) -> list[ui.RCycle]:
    """Everyone drawn at their deterministic spawn (used during the countdown)."""
    ordered = sorted(players, key=lambda p: p["joinedAt"])
    slots = spawns(len(ordered), WIDTH, HEIGHT)
    out = []
    for i, p in enumerate(ordered):
        x, y, _ = slots[i] if i < len(slots) else slots[0]
        out.append(ui.RCycle(p["name"], p["colorIdx"], x, y, True, []))
    return out


def _seed_me(players: list[dict], pid: str) -> Cycle:
    """Build my own cycle at my assigned spawn (deterministic by join order)."""
    ordered = sorted(players, key=lambda p: p["joinedAt"])
    idx = next((i for i, p in enumerate(ordered) if p["id"] == pid), 0)
    slots = spawns(len(ordered), WIDTH, HEIGHT)
    x, y, d = slots[idx] if idx < len(slots) else slots[0]
    row = ordered[idx]
    return Cycle(pid, row["name"], row["colorIdx"], x, y, d, True, [])


def _step_me(me: Cycle, occ: set[int], my_dir: str | None, mortal: bool = True) -> None:
    """Advance MY own cycle one tick against a static obstacle set.

    My own cycle is the sole source of truth for my movement AND death — it is
    never overwritten by anyone else's (laggy) view, so my steering is rock stable
    and I can never be killed by stale input. When `mortal` is False (the round is
    already decided and I'm just letting my optimistic view catch up), a blocked
    move simply stops me instead of killing me.
    """
    ndir = my_dir if (my_dir in DIRS and my_dir != OPPOSITE[me.dir]) else me.dir
    dx, dy = DIRS[ndir]
    nx, ny = me.x + dx, me.y + dy
    if not (0 <= nx < WIDTH and 0 <= ny < HEIGHT) or encode(nx, ny, WIDTH) in occ:
        if mortal:
            me.trail.append(encode(me.x, me.y, WIDTH))
            me.alive = False
        return
    me.trail.append(encode(me.x, me.y, WIDTH))
    me.x, me.y, me.dir = nx, ny, ndir


SMOOTH_LAG = 2.5     # elastic jitter buffer: aim this many cells behind the newest
SMOOTH_GAIN = 0.12   # how firmly the glide rate corrects toward the buffer point
SMOOTH_MIN = 0.70    # rate envelope, × the shared tick rate: never slower than
SMOOTH_MAX = 1.25    # 0.70× while cells remain, never faster than 1.25×
REFEREE_GRACE = 0.4  # verdict hold so an in-flight simultaneous death can land
RESULT_HOLD = 2.5    # max secs a survivor waits for a crash to animate before the result
RESULT_SPLASH = 2.2  # secs the big VICTORY/DEREZZED marquee stays up before the
                     # board comes back into full view
ROUND_RESULT_HOLD = 2.6  # secs the round result shows before the host auto-advances
                         # into the next round (a match is first to MATCH_WINS)


def _smooth_other(p: dict, pos: dict, last_t: dict, length: dict, now: float, interval: float):
    """Glide another player's head along its OWN published trail at a smoothly
    regulated rate — a tiny control loop, not a per-update stepper.

    Both machines tick at the same shared rate, so the opponent's true head
    advances ~1 cell per tick; what varies is when we LEARN of new cells (network
    jitter + write coalescing delivers them in bursts of 1-3). Stepping only when
    updates land mirrors that jitter — stall, then 2× burst — which reads as
    jumpiness. Instead we advance a fractional index at the tick rate continuously
    and let a gentle proportional term (±25% max) steer it toward SMOOTH_LAG cells
    behind the newest known cell, so bursts are absorbed by the elastic buffer and
    the head moves at near-constant velocity. Still interpolation only: clamped to
    known cells (never extrapolated) and to ≤1 cell per render, so teleports stay
    structurally impossible.
    """
    pid = p["id"]
    path = (p.get("trail") or []) + [encode(p.get("x", 0), p.get("y", 0), WIDTH)]
    newest = len(path) - 1
    if len(path) < length.get(pid, 0):  # trail shrank → new round, restart the walk
        pos.pop(pid, None)
        last_t.pop(pid, None)
    length[pid] = len(path)
    alive = p.get("alive", True)
    aim = float(newest) if not alive else max(0.0, newest - SMOOTH_LAG)
    cur = pos.get(pid, aim)  # first sight: start at the buffer point
    dt = now - last_t.get(pid, now)
    rate = max(SMOOTH_MIN, min(SMOOTH_MAX, 1.0 + SMOOTH_GAIN * (aim - cur)))
    cur = min(cur + min(dt / interval * rate, 1.0), float(newest))
    pos[pid], last_t[pid] = cur, now
    hx, hy = decode(path[int(cur)], WIDTH)
    return ui.RCycle(p["name"], p["colorIdx"], hx, hy, alive, path[: int(cur)])


def _all_crashes_shown(players: list[dict], pid: str, pos: dict) -> bool:
    """True once every opponent is confirmed crashed AND its crash has animated.

    Called only when the round is finished, so an opponent that still *looks* alive
    just means its death update is in flight — keep waiting for it rather than
    flashing the result early (which otherwise races the status update → flicker).
    """
    for p in players:
        if p["id"] == pid:
            continue
        if p.get("alive", True):
            return False  # death in flight — hold until it (and its crash) arrives
        if pos.get(p["id"], 0) < len(p.get("trail") or []):  # glide index in path
            return False  # dead, but its crash hasn't animated to completion yet
    return True


def run(stdscr, db, sub, gid: str, pid: str, code: str, is_host: bool) -> None:
    """Play one session. Returns when the player presses Q (back to the menu).

    Symmetric model: every player simulates and publishes its OWN cycle. I render
    my own cycle from my local sim (stable, lag-free) and everyone else from what
    they published. The host additionally referees the game lifecycle + winner.
    """
    ui.init(stdscr)
    pwriter = netdb.player_writer(db, pid).start()  # I publish my own cycle
    gwriter = netdb.game_writer(db, gid).start() if is_host else None  # referee

    me: Cycle | None = None
    my_dir: str | None = None
    next_tick = 0.0
    prev_phase: str | None = None
    last_sig = None
    render_pos: dict = {}       # per-other fractional glide index along their trail
    render_t: dict = {}         # per-other last glide-advance timestamp
    render_len: dict = {}       # per-other last seen path length (new-round detect)
    render_last: dict = {}      # per-other last RCycle drawn (held during rematch race)
    prev_status: str | None = None  # joiner: previous frame's raw game status (edge detect)
    joiner_cd_target = 0.0          # joiner: monotonic deadline of its LOCAL countdown

    # Host referee state (owns the lifecycle locally; writes it to the game row).
    host_phase = "lobby"
    host_starts_at: int | None = None
    host_winner: str | None = None  # the host's own verdict ("" = draw); the host
    # must render from this, NOT from the snapshot's winnerName — its own write
    # takes a network roundtrip to echo back, and rendering the stale snapshot
    # flashes DRAW before the real verdict arrives.
    host_winner_id: str | None = None  # same verdict, by player id
    host_scores: dict = {}     # pid -> round wins this match (host-authoritative)
    host_match_over = False    # True once a rider reaches MATCH_WINS (match decided)
    play_started = 0.0
    finished_at = 0.0
    result_at = 0.0   # when the result first hit my screen (drives the splash)
    verdict_at = 0.0  # when the host first saw <=1 rider standing (grace timer)

    try:
        while True:
            inp = ui.read_input(stdscr)
            if inp.quit:
                break  # back to the menu (main() loops), not exit

            game = None
            snap = sub.latest()
            if snap and snap.get("games"):
                game = snap["games"][0]
            if game is None:
                ui.draw_message(stdscr, sub.error() or "Connecting to game…")
                time.sleep(0.05)
                continue

            players = game.get("players", [])
            status = game.get("status", "lobby")
            now = time.monotonic()
            # The phase I act on. The host drives it locally (host_phase). The joiner
            # follows the host's status but runs its OWN local countdown so it always
            # sees a full 3-2-1 (the old code compared the wall-clock `startsAt`
            # against the joiner's clock, so clock skew / slow propagation skipped the
            # countdown and the race "just started").
            if is_host:
                phase = host_phase
            else:
                phase, joiner_cd_target = _joiner_phase(
                    status, prev_status, now, joiner_cd_target)
            prev_status = status
            tick_ms = game.get("tickMs") or SPEEDS[DEFAULT_SPEED]
            interval = tick_ms / 1000

            # --- steering ---
            if inp.direction and phase in ("countdown", "playing"):
                my_dir = inp.direction

            # --- new round: seed + publish my own spawn ---
            if phase == "countdown" and prev_phase != "countdown":
                my_dir = None
                render_pos.clear()
                render_t.clear()
                render_len.clear()
                render_last.clear()
                # Clear the old verdict only now — on the edge, after `phase`
                # itself has left "finished". Clearing it inside the referee on
                # the R-press frame flashed a one-frame DRAW (the render section
                # still saw the stale phase=="finished" with no winner).
                host_winner = None
                host_winner_id = None
                verdict_at = 0.0
                me = _seed_me(players, pid)
                pwriter.submit(x=me.x, y=me.y, dir=me.dir, alive=True, trail=[])
            if phase == "playing" and prev_phase != "playing":
                next_tick = now
                play_started = now
                # Seed if countdown seeding was skipped: round 1 race (me is
                # None) or a rematch whose countdown snapshot arrived late and
                # jumped finished→playing — without this the stale dead round-1
                # cycle never republishes alive=True and the referee instantly
                # ends round 2.
                if me is None or prev_phase == "finished":
                    my_dir = None  # round-1's latched steering must not leak in
                    render_pos.clear()
                    render_t.clear()
                    render_len.clear()
                    render_last.clear()
                    host_winner = None
                    host_winner_id = None
                    verdict_at = 0.0
                    me = _seed_me(players, pid)
                    pwriter.submit(x=me.x, y=me.y, dir=me.dir, alive=True, trail=[])
            if phase == "finished" and prev_phase != "finished":
                finished_at = now
            prev_phase = phase

            # --- host referee: drive status + detect the winner ---
            if is_host:
                if host_phase == "lobby":
                    if inp.start and len(players) >= 2:
                        host_scores = {}  # fresh match
                        host_match_over = False
                        host_phase = "countdown"
                        host_starts_at = netdb.now_ms() + COUNTDOWN_MS
                        gwriter.submit(status="countdown", startsAt=host_starts_at,
                                       tickMs=SPEEDS[DEFAULT_SPEED],
                                       winnerName="", winnerId="",
                                       scores={}, matchOver=False)
                elif host_phase == "countdown":
                    if netdb.now_ms() >= (host_starts_at or 0):
                        host_phase = "playing"
                        gwriter.submit(status="playing")
                elif host_phase == "playing":
                    if len(players) >= 2 and now - play_started > 0.5:
                        alive_ct, last_name, last_id = 0, "", ""
                        for p in players:  # self from my local sim; others as published
                            alive = me.alive if (me and p["id"] == pid) else p.get("alive", True)
                            if alive:
                                alive_ct += 1
                                last_name = p["name"]
                                last_id = p["id"]
                        if alive_ct <= 1:
                            # Hold the verdict for a grace beat: in a head-on,
                            # both die the same tick but their alive=false
                            # writes land independently — finishing on the
                            # first one would crown a rider who is already
                            # dead. Re-evaluated fresh each frame, so a death
                            # landing during the grace turns this into a draw.
                            if verdict_at == 0.0:
                                verdict_at = now
                            if now - verdict_at >= REFEREE_GRACE:
                                host_phase = "finished"
                                host_winner = last_name if alive_ct == 1 else ""
                                host_winner_id = last_id if alive_ct == 1 else ""
                                # Score the round and publish the running tally;
                                # a draw (winnerId "") scores nobody and replays.
                                host_scores, host_match_over = tally_round(
                                    host_scores, host_winner_id)
                                gwriter.submit(status="finished", winnerName=host_winner,
                                               winnerId=host_winner_id,
                                               scores=dict(host_scores),
                                               matchOver=host_match_over)
                        else:
                            verdict_at = 0.0
                elif host_phase == "finished":
                    if host_match_over:
                        # Match decided — R starts a NEW match (resets the score).
                        if inp.restart:
                            host_scores = {}
                            host_match_over = False
                            host_phase = "countdown"
                            host_starts_at = netdb.now_ms() + COUNTDOWN_MS
                            gwriter.submit(status="countdown", startsAt=host_starts_at,
                                           tickMs=SPEEDS[DEFAULT_SPEED],
                                           winnerName="", winnerId="",
                                           scores={}, matchOver=False)
                    elif result_at and now - result_at >= ROUND_RESULT_HOLD:
                        # Round over, match continues → auto-advance into the next
                        # round once the result has been shown (keep the score).
                        host_phase = "countdown"
                        host_starts_at = netdb.now_ms() + COUNTDOWN_MS
                        gwriter.submit(status="countdown", startsAt=host_starts_at,
                                       tickMs=SPEEDS[DEFAULT_SPEED],
                                       winnerName="", winnerId="")

            # Optimistic local view: keep driving my own cycle even after the server
            # has ended the round, until my view has caught up to the opponent's
            # delayed death (or I quit). Winning should never freeze me mid-race.
            # I can only truly die during the live race (mortal below); once the round
            # is decided my optimistic movement just glides and can't kill me.
            # result_at == 0 keeps this one-way: once the verdict has been shown,
            # never glide back to "playing" (a rematch reset flipping an opponent
            # to alive=true would otherwise reopen the gate and flicker the board).
            optimistic = phase == "playing" or (
                phase == "finished" and me is not None and me.alive
                and result_at == 0.0
                and now - finished_at < RESULT_HOLD
                and not _all_crashes_shown(players, pid, render_pos)
            )

            # --- simulate MY own cycle locally, publish it each tick ---
            if optimistic and me is not None:
                if now - next_tick > 0.5:  # fell far behind (stall) → resync, no burst
                    next_tick = now
                # The host checks its LIVE referee state too: on the verdict
                # frame `phase` was captured before the referee flipped it, and
                # one more mortal tick could kill the just-crowned winner.
                mortal = phase == "playing" and (not is_host or host_phase == "playing")
                while me.alive and now >= next_tick:
                    occ = set(me.trail)
                    for p in players:
                        if p["id"] == pid:
                            continue
                        occ.update(p.get("trail") or [])
                        if p.get("alive", True):
                            occ.add(encode(p.get("x", 0), p.get("y", 0), WIDTH))
                    _step_me(me, occ, my_dir, mortal=mortal)
                    pwriter.submit(x=me.x, y=me.y, dir=me.dir, alive=me.alive,
                                   trail=list(me.trail))
                    next_tick += interval

            # --- render: dirty-checked so we only redraw on change ---
            if phase == "lobby":
                roster = tuple(
                    (p["name"], p["colorIdx"])
                    for p in sorted(players, key=lambda p: p["joinedAt"])
                )
                sig = ("lobby", roster, stdscr.getmaxyx())
                if sig != last_sig:
                    last_sig = sig
                    view = ui.View(WIDTH, HEIGHT, 0, "lobby", code,
                                   _rc_from_players(players))
                    ui.draw_lobby(stdscr, view, code, is_host)
            else:
                if phase == "countdown":
                    cyc = _spawn_cycles(players)
                else:
                    cyc = []
                    for p in players:
                        if p["id"] == pid:
                            continue
                        # Rematch race: the host's player-row reset (trail wiped,
                        # back at spawn) can outrun its status=countdown write.
                        # While we still show ROUND OVER, hold the final board
                        # instead of restarting the glide on the shrunken row.
                        shrunk = len(p.get("trail") or []) + 1 < render_len.get(p["id"], 0)
                        if phase == "finished" and shrunk and p["id"] in render_last:
                            cyc.append(render_last[p["id"]])
                            continue
                        rc = _smooth_other(p, render_pos, render_t, render_len, now, interval)
                        render_last[p["id"]] = rc
                        cyc.append(rc)
                    if me is not None:  # my own cycle: local, instant, never smoothed
                        cyc.append(ui.RCycle(me.name, me.color_idx, me.x, me.y,
                                             me.alive, me.trail))
                    cyc.sort(key=lambda c: c.color_idx)

                # Show the race (and keep me moving) as long as I'm optimistic; only
                # reveal the result once my view has caught up. A dead player isn't
                # optimistic, so it sees the result immediately (it saw its own crash).
                display = "playing" if optimistic else phase

                # The verdict marquee splashes for a couple of seconds the moment
                # the result hits my screen, then clears to show the final board.
                if display == "finished":
                    if not result_at:
                        result_at = now
                else:
                    result_at = 0.0
                splash = display == "finished" and now - result_at < RESULT_SPLASH

                if phase != "countdown":
                    cd = None
                elif is_host:
                    cd = _secs_left(host_starts_at)
                else:  # joiner: count its own local timer, not the wall clock
                    cd = max(0, math.ceil(joiner_cd_target - now))
                # Flash the big GO! marquee for the first beat of the race.
                if cd is None and display == "playing" and play_started and now - play_started < 0.8:
                    cd = 0
                # Verdict: the host renders its OWN referee verdict (its write
                # takes a roundtrip to echo back; the stale snapshot would flash
                # DRAW first). Joiners get status+winnerName+winnerId atomically
                # in one transact, so the snapshot is consistent for them.
                # Whether *I* won goes by the referee's winnerId — unambiguous
                # even with duplicate names — falling back to my local aliveness
                # for game rows that predate the winnerId field.
                win, won = None, False
                if display == "finished":
                    win = (host_winner if is_host else game.get("winnerName")) or None
                    wid = host_winner_id if is_host else game.get("winnerId")
                    won = (wid == pid) if wid else (me is not None and me.alive)
                # Running match tally: the host owns it locally; joiners read it off
                # the game row. Keyed by colorIdx (unique per game) so the roster —
                # which only has names/colors — can show each rider's wins.
                scores_map = host_scores if is_host else (game.get("scores") or {})
                wins_by_color = {
                    p["colorIdx"]: int(scores_map.get(p["id"], 0)) for p in players
                }
                match_over_view = (host_match_over if is_host
                                   else bool(game.get("matchOver")))
                tick = len(me.trail) if me else 0
                sig = (
                    display, cd, win, won, splash, stdscr.getmaxyx(),
                    tuple(sorted(wins_by_color.items())), match_over_view,
                    tuple((c.x, c.y, c.alive, len(c.trail)) for c in cyc),
                )
                if sig != last_sig:
                    last_sig = sig
                    view = ui.View(WIDTH, HEIGHT, tick, display, code, cyc,
                                   winner=win, countdown=cd, splash=splash,
                                   won=won, wins=wins_by_color,
                                   wins_needed=MATCH_WINS, match_over=match_over_view)
                    if display == "finished":
                        if match_over_view:
                            view.note = (
                                "Press R for a new match  ·  Q for the menu" if is_host
                                else "Match over  ·  waiting for the host…  ·  Q for the menu"
                            )
                        else:
                            view.note = "Next round starting…  ·  Q for the menu"
                    ui.draw_arena(stdscr, view)

            time.sleep(RENDER_DT)
    finally:
        pwriter.stop()
        if gwriter:
            gwriter.stop()


def _prompt(msg: str, default: str = "", interrupt: str | None = None) -> str:
    """Read a line; blank → `default`. Ctrl-C / EOF → `interrupt` if given.

    Menus pass interrupt="q" so a Ctrl-C (or a closed stdin) backs out instead
    of selecting the default action — otherwise a non-interactive run whose
    default path errors would loop forever re-selecting it.
    """
    try:
        val = input(msg).strip()
    except (EOFError, KeyboardInterrupt):
        return interrupt if interrupt is not None else default
    return val or default


def _join_flow(db, name: str):
    """Show a live list of open games and join the picked one. None = back to menu."""
    while True:
        try:
            games = netdb.open_games(db)
        except Exception as e:
            print(f"\n  Couldn't fetch the games list: {e}  Try again.\n")
            return None
        joinable = [g for g in games if len(g.get("players", [])) < MAX_PLAYERS]

        if not joinable:
            choice = _prompt(
                "\n  No open games right now. (r)efresh or (b)ack? [r/b]: ",
                "b", interrupt="b",
            ).lower()
            if choice.startswith("r"):
                continue
            return None

        print("\n  Open games waiting for a challenger:")
        for i, g in enumerate(joinable, 1):
            ps = sorted(g.get("players", []), key=lambda p: p["joinedAt"])
            host = ps[0]["name"] if ps else "?"
            print(f"    {i}. {host}'s game   ({len(ps)}/{MAX_PLAYERS})")
        choice = _prompt(
            "  Pick a number to join, (r)efresh, or (b)ack: ", "b", interrupt="b",
        ).lower()
        if choice.startswith("r"):
            continue
        if choice.startswith("b") or not choice:
            return None
        if not choice.isdigit() or not (1 <= int(choice) <= len(joinable)):
            print("\n  Please enter a number from the list.\n")
            continue

        g = joinable[int(choice) - 1]
        ps = sorted(g.get("players", []), key=lambda p: p["joinedAt"])
        host = ps[0]["name"] if ps else "the host"
        try:
            gid, pid = netdb.join_game(db, g["code"], name)
        except ValueError as e:
            print(f"\n  {e}  Pick another.\n")
            continue  # raced — re-list
        except Exception as e:
            print(f"\n  Couldn't reach the server: {e}  Try again.\n")
            continue
        print(f"\n  Joined {host}'s game. Entering the grid…")
        return gid, pid, g["code"], False


def _menu(db, name: str):
    """Create/join menu with retries. Returns (gid, pid, code, is_host); None = back."""
    while True:
        choice = _prompt("  (c)reate a game, (j)oin from the list, or (q) back? [c/j/q]: ",
                         "c", interrupt="q").lower()
        if choice.startswith("q"):
            return None
        if choice.startswith("j"):
            res = _join_flow(db, name)
            if res is not None:
                return res
            continue  # blank code -> back to this menu
        if choice and not choice.startswith("c"):
            print("\n  Please enter c, j, or q.\n")
            continue
        try:
            gid, pid, code = netdb.create_game(db, name)
        except Exception as e:
            print(f"\n  Couldn't create a game: {e}  Try again.\n")
            continue
        print("\n  ⚡ GRID ONLINE — your game is on the list for challengers to join.")
        print("  Opening lobby…")
        return gid, pid, code, True


def _banner() -> None:
    """Neon splash before curses takes over (ANSI color only on a real tty)."""
    cyan, dim, off = ("\033[96m", "\033[2m", "\033[0m") if sys.stdout.isatty() else ("", "", "")
    print()
    for line in ui.LOGO:
        print(f"  {cyan}{line}{off}")
    print(f"  {dim}{ui.TAGLINE} · synced by InstantDB{off}\n")


def _multiplayer(db, name: str) -> None:
    """The multiplayer flow: create/join games until the player backs out.

    Each game returns here (Q in-game goes back to the create/join menu).
    """
    while True:
        session = _menu(db, name)
        if session is None:
            return  # back to the mode menu
        gid, pid, code, is_host = session

        time.sleep(0.6)
        sub = netdb.Subscriber(netdb.query_for(code)).start()
        try:
            curses.wrapper(run, db, sub, gid, pid, code, is_host)
        finally:
            sub.stop()
            # The host owns the game row; when it leaves, the game is over for
            # everyone (no host migration), so delete it to keep the join list
            # clear of orphaned lobbies.
            if is_host:
                try:
                    netdb.delete_game(db, gid)
                except Exception:
                    pass
        print("\n  Left the game.\n")


def main() -> None:
    locale.setlocale(locale.LC_ALL, "")
    _banner()

    db = None
    name = ""
    while True:
        choice = _prompt(
            "  (s)ingle-player campaign, (m)ultiplayer, or (q)uit? [s/m/q]: ",
            "m", interrupt="q",
        ).lower()
        if choice.startswith("q"):
            print("\n  Bye!\n")
            return
        if choice.startswith("s"):
            try:
                campaign.play()
            except KeyboardInterrupt:
                pass
            print("\n  End of line.\n")
            continue
        if not choice.startswith("m"):
            print("\n  Please enter s, m, or q.\n")
            continue

        # Multiplayer: connect lazily (single player needs no DB, no .env) and
        # reuse the connection + rider name across visits to this menu.
        if db is None:
            try:
                db = netdb.make_db()
            except Exception as e:
                print(f"\n  Could not connect to InstantDB: {e}")
                print("  Check INSTANT_APP_ID / INSTANT_APP_ADMIN_TOKEN in .env.\n")
                continue
        if not name:
            name = _prompt("  Your rider name: ", "Rider")[:14]
        _multiplayer(db, name)


if __name__ == "__main__":
    main()
