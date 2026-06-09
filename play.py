# /// script
# requires-python = ">=3.10"
# dependencies = ["instantdb>=1.0.44"]
# ///
"""Terminal Tron — light-cycles, single-file edition (multiplayer + campaign).

GENERATED FILE — do not edit by hand. Built from game.py / netdb.py / ui.py /
ai.py / personas.py / campaign.py / tron.py by build_play.py. Run
`uv run python build_play.py` to regenerate.

Run it straight from a gist with zero setup:

    uv run https://gist.githubusercontent.com/<you>/<id>/raw/play.py

⚠️  The InstantDB admin token below bypasses ALL permissions — anyone who has
    this file can read/write/delete the whole app. Use a THROWAWAY app for the
    gist. Override at runtime with INSTANT_APP_ID / INSTANT_APP_ADMIN_TOKEN.
"""

from __future__ import annotations

import asyncio
import curses
import locale
import math
import os
import random
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field

from instantdb import AsyncInstant, Instant, id

# --- Credentials (inlined from .env; env vars win if set) ---------------------
APP_ID = os.environ.get("INSTANT_APP_ID", "cc7bb562-50be-4757-8b29-6f5e8c93da9f")
ADMIN_TOKEN = os.environ.get("INSTANT_APP_ADMIN_TOKEN", "170c1217-b8f1-4739-a2fb-a88ec3b10683")



# ============================== from game.py ==============================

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


# ============================== from netdb.py ==============================

# Unambiguous code alphabet (no O/0/I/1).
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def now_ms() -> int:
    return int(time.time() * 1000)


def make_db() -> Instant:
    return Instant(app_id=APP_ID, admin_token=ADMIN_TOKEN)  # reads INSTANT_APP_ID / INSTANT_APP_ADMIN_TOKEN from env


def gen_code() -> str:
    return "".join(random.choice(_ALPHABET) for _ in range(4))


def query_for(code: str) -> dict:
    return {"games": {"$": {"where": {"code": code}}, "players": {}}}


def _new_player_fields(name: str, color: int) -> dict:
    return {
        "name": name,
        "colorIdx": color,
        "x": 0,
        "y": 0,
        "dir": "right",
        "alive": True,
        "joinedAt": now_ms(),
    }


def create_game(db: Instant, name: str) -> tuple[str, str, str]:
    """Create a lobby + host player. Returns (game_id, player_id, code)."""
    gid, pid = id(), id()
    code = gen_code()
    db.transact(
        [
            db.tx.games[gid].update(
                {
                    "code": code,
                    "status": "lobby",
                    "width": WIDTH,
                    "height": HEIGHT,
                    "tick": 0,
                    "hostId": pid,
                    "createdAt": now_ms(),
                }
            ),
            db.tx.players[pid].update(_new_player_fields(name, 0)).link({"game": gid}),
        ]
    )
    return gid, pid, code


def find_game(db: Instant, code: str) -> dict | None:
    res = db.query(query_for(code))
    games = res.get("games", [])
    return games[0] if games else None


def open_games(db: Instant, limit: int = 20) -> list[dict]:
    """Joinable games for the lobby list: status 'lobby', newest first, with players.

    The caller filters out full ones (len(players) >= MAX_PLAYERS); we over-fetch a
    little so a few full/stale rows don't crowd out joinable ones.
    """
    res = db.query(
        {
            "games": {
                "$": {
                    "where": {"status": "lobby"},
                    "order": {"createdAt": "desc"},
                    "limit": limit,
                },
                "players": {},
            }
        }
    )
    return res.get("games", [])


def delete_game(db: Instant, gid: str) -> None:
    """Remove a game row (host cleans up its game on exit so the list stays fresh)."""
    db.transact(db.tx.games[gid].delete())


def join_game(db: Instant, code: str, name: str) -> tuple[str, str]:
    """Join an existing lobby. Returns (game_id, player_id). Raises ValueError."""
    game = find_game(db, code.upper())
    if not game:
        raise ValueError(f"No game with code {code.upper()!r}.")
    if game["status"] != "lobby":
        raise ValueError("That game has already started.")
    players = game.get("players", [])
    if len(players) >= MAX_PLAYERS:
        raise ValueError("That game is full.")
    used = {p["colorIdx"] for p in players}
    color = next(i for i in range(MAX_PLAYERS) if i not in used)
    pid = id()
    db.transact(
        db.tx.players[pid].update(_new_player_fields(name, color)).link(
            {"game": game["id"]}
        )
    )
    return game["id"], pid


def set_pending_dir(db: Instant, pid: str, direction: str) -> None:
    db.transact(db.tx.players[pid].update({"pendingDir": direction}))


def write_game(db: Instant, gid: str, **fields) -> None:
    """Patch fields on the game row (status, tick, frame, startsAt, winnerName)."""
    db.transact(db.tx.games[gid].update(fields))


class CoalescingWriter:
    """Background writer for one entity's updates (a player row or the game row).

    The game loop calls `submit(...)` and never blocks on the network. Updates that
    pile up faster than they can be sent are *coalesced*: pending fields are merged
    (latest value wins), so peers always get the newest state even if intermediate
    ticks are dropped. This decouples a player's tick rate from cloud latency.
    """

    def __init__(self, send_fn):
        self._send_fn = send_fn  # send_fn(fields) -> performs the transact
        self._lock = threading.Lock()
        self._pending: dict | None = None
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> "CoalescingWriter":
        self._thread.start()
        return self

    def submit(self, **fields) -> None:
        with self._lock:
            if self._pending is None:
                self._pending = {}
            self._pending.update(fields)  # merge → coalesce to the latest
        self._wake.set()

    def _take(self) -> dict | None:
        with self._lock:
            fields, self._pending = self._pending, None
        return fields

    def _run(self) -> None:
        while not self._stop.is_set():
            self._wake.wait()
            self._wake.clear()
            fields = self._take()
            while fields:  # drain fully (even after stop) so the final update lands
                try:
                    self._send_fn(fields)
                except Exception:
                    pass
                fields = self._take()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        self._thread.join(timeout=1.0)


def game_writer(db: Instant, gid: str) -> CoalescingWriter:
    return CoalescingWriter(lambda f: db.transact(db.tx.games[gid].update(f)))


def player_writer(db: Instant, pid: str) -> CoalescingWriter:
    return CoalescingWriter(lambda f: db.transact(db.tx.players[pid].update(f)))


class Subscriber:
    """Background live subscription. Poll `.latest()` for the newest game dict."""

    def __init__(self, query: dict):
        self._query = query
        self._lock = threading.Lock()
        self._data: dict | None = None
        self._err: str | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> "Subscriber":
        self._thread.start()
        return self

    def latest(self) -> dict | None:
        with self._lock:
            return self._data

    def error(self) -> str | None:
        with self._lock:
            return self._err

    def stop(self) -> None:
        self._stop.set()

    def _set(self, *, data: dict | None = None, err: str | None = None) -> None:
        with self._lock:
            if data is not None:
                self._data = data
                self._err = None
            if err is not None:
                self._err = err

    def _run(self) -> None:
        try:
            asyncio.run(self._loop())
        except Exception as e:  # pragma: no cover - thread crash guard
            self._set(err=str(e))

    async def _loop(self) -> None:
        db = AsyncInstant(app_id=APP_ID, admin_token=ADMIN_TOKEN)
        try:
            while not self._stop.is_set():
                try:
                    async with db.subscribe_query(self._query) as sub:
                        while not self._stop.is_set():
                            try:
                                payload = await asyncio.wait_for(
                                    sub.__anext__(), timeout=0.5
                                )
                            except asyncio.TimeoutError:
                                continue
                            except StopAsyncIteration:
                                break
                            if payload.get("type") == "error":
                                self._set(err=str(payload.get("error")))
                            else:
                                self._set(data=payload.get("data"))
                except Exception as e:
                    self._set(err=str(e))
                    await asyncio.sleep(0.5)  # reconnect backoff
        finally:
            await db.aclose()


# ============================== from ui.py ==============================

# 6-color palette, paired by index. curses color, name.
_PALETTE = [
    (curses.COLOR_CYAN, "cyan"),
    (curses.COLOR_MAGENTA, "magenta"),
    (curses.COLOR_YELLOW, "yellow"),
    (curses.COLOR_GREEN, "green"),
    (curses.COLOR_BLUE, "blue"),
    (curses.COLOR_RED, "red"),
]

_ASCII = os.environ.get("TRON_ASCII") == "1"
DOT = "*" if _ASCII else "●"

# ── Retro splash logo (ANSI-shadow style; plain # fallback for TRON_ASCII) ──
LOGO = (
    [
        " #######  ######    ####    ##   ## ",
        "    ##    ##   ##  ##  ##   ###  ## ",
        "    ##    ######   ##  ##   ## # ## ",
        "    ##    ##  ##   ##  ##   ##  ### ",
        "    ##    ##   ##   ####    ##   ## ",
    ]
    if _ASCII
    else [
        "████████╗██████╗  ██████╗ ███╗   ██╗",
        "╚══██╔══╝██╔══██╗██╔═══██╗████╗  ██║",
        "   ██║   ██████╔╝██║   ██║██╔██╗ ██║",
        "   ██║   ██╔══██╗██║   ██║██║╚██╗██║",
        "   ██║   ██║  ██║╚██████╔╝██║ ╚████║",
        "   ╚═╝   ╚═╝  ╚═╝ ╚═════╝ ╚═╝  ╚═══╝",
    ]
)
TAGLINE = "light-cycles on the grid"

# ── Big marquee font: 5 rows tall, 'X' = pixel; pixels render 2 chars wide so
# letters come out ~square. Only the glyphs the game needs (countdown + results).
_GLYPHS = {
    "1": ["  X  ", " XX  ", "  X  ", "  X  ", "XXXXX"],
    "2": ["XXXXX", "    X", "XXXXX", "X    ", "XXXXX"],
    "3": ["XXXXX", "    X", " XXXX", "    X", "XXXXX"],
    "4": ["X   X", "X   X", "XXXXX", "    X", "    X"],
    "5": ["XXXXX", "X    ", "XXXX ", "    X", "XXXX "],
    "G": ["XXXXX", "X    ", "X XXX", "X   X", "XXXXX"],
    "O": ["XXXXX", "X   X", "X   X", "X   X", "XXXXX"],
    "!": ["XX", "XX", "XX", "  ", "XX"],
    "A": [" X ", "X X", "XXX", "X X", "X X"],
    "C": ["XXX", "X  ", "X  ", "X  ", "XXX"],
    "D": ["XX ", "X X", "X X", "X X", "XX "],
    "E": ["XXX", "X  ", "XXX", "X  ", "XXX"],
    "I": ["XXX", " X ", " X ", " X ", "XXX"],
    "L": ["X  ", "X  ", "X  ", "X  ", "XXX"],
    "R": ["XX ", "X X", "XX ", "X X", "X X"],
    "T": ["XXX", " X ", " X ", " X ", " X "],
    "V": ["X X", "X X", "X X", "X X", " X "],
    "W": ["X   X", "X   X", "X X X", "XX XX", "X   X"],
    "Y": ["X X", "X X", " X ", " X ", " X "],
    "Z": ["XXX", "  X", " X ", "X  ", "XXX"],
}


def _big_lines(text: str) -> list[str]:
    """Render text in the marquee font: 5 rows, each pixel doubled to ~square."""
    px = "##" if _ASCII else "██"
    rows = ["", "", "", "", ""]
    for ch in text.upper():
        glyph = _GLYPHS.get(ch)
        if glyph is None:
            continue
        for r in range(5):
            rows[r] += glyph[r] + " "
    return ["".join(px if c == "X" else "  " for c in row).rstrip() for row in rows]

# Each logical cell renders CELL_W chars wide so cells are ~square on screen
# (terminal cells are ~twice as tall as wide). Trail = solid block, head = bright.
#
# Non-ASCII terminals fill a cell with CELL_W spaces drawn in REVERSE video, so the
# cell's *background* becomes the rider color. This is font-independent: it renders
# solid on any terminal, including ones whose font lacks the █ block glyph (which
# otherwise shows as a ? / diamond .notdef on some TUIs). TRON_ASCII=1 instead uses
# literal glyphs (handy for clean text dumps and the render tests).
CELL_W = 2
TRAIL_CELL = "##" if _ASCII else " " * CELL_W
HEAD_CELL = "@@" if _ASCII else " " * CELL_W
_BLOCK = 0 if _ASCII else curses.A_REVERSE  # OR into a cell's attr for a solid fill


@dataclass
class RCycle:
    name: str
    color_idx: int
    x: int
    y: int
    alive: bool
    trail: list[int]


@dataclass
class View:
    width: int
    height: int
    tick: int
    status: str
    code: str
    cycles: list[RCycle] = field(default_factory=list)
    winner: str | None = None
    countdown: int | None = None  # seconds left, when status == "countdown"
    note: str | None = None
    won: bool = False  # did *I* win? (my own local truth: last cycle standing)
    splash: bool = False  # show the big result marquee (first beats of finish)
    hud: str | None = None  # campaign: replaces the default header bar
    status_text: str | None = None  # campaign: replaces the default status line
    wins: dict | None = None  # multiplayer match: colorIdx -> round wins (roster scoreboard)
    wins_needed: int = 0  # multiplayer match: first to N round wins (0 = not a match)
    match_over: bool = False  # multiplayer match: the match (not just a round) is decided


@dataclass
class Input:
    direction: str | None = None
    start: bool = False
    restart: bool = False
    quit: bool = False


_KEY_DIR = {
    curses.KEY_UP: "up",
    curses.KEY_DOWN: "down",
    curses.KEY_LEFT: "left",
    curses.KEY_RIGHT: "right",
}
for _c, _d in (("w", "up"), ("s", "down"), ("a", "left"), ("d", "right")):
    _KEY_DIR[ord(_c)] = _d
    _KEY_DIR[ord(_c.upper())] = _d


def init(stdscr) -> None:
    curses.curs_set(0)
    stdscr.nodelay(True)
    stdscr.keypad(True)
    try:
        curses.start_color()
        curses.use_default_colors()
        for i, (color, _) in enumerate(_PALETTE):
            curses.init_pair(i + 1, color, -1)
    except curses.error:
        pass


def color(i: int, bold: bool = False) -> int:
    attr = curses.color_pair((i % len(_PALETTE)) + 1)
    return attr | (curses.A_BOLD if bold else 0)


def _safe(win, y: int, x: int, text: str, attr: int = 0) -> None:
    try:
        win.addstr(y, x, text, attr)
    except curses.error:
        pass  # writing the last cell or off-screen raises; ignore


def read_input(stdscr) -> Input:
    """Drain buffered keys; latest direction wins, control keys latch."""
    inp = Input()
    while True:
        ch = stdscr.getch()
        if ch == -1:
            break
        if ch in _KEY_DIR:
            inp.direction = _KEY_DIR[ch]
        elif ch in (ord("q"), ord("Q")):
            inp.quit = True
        elif ch in (curses.KEY_ENTER, ord("\n"), ord("\r"), ord(" ")):
            inp.start = True
        elif ch in (ord("r"), ord("R")):
            inp.restart = True
    return inp


def too_small(stdscr, view: View) -> bool:
    h, w = stdscr.getmaxyx()
    need_h, need_w = view.height + 5, view.width * CELL_W + 2
    if h < need_h or w < need_w:
        stdscr.erase()
        _safe(stdscr, 0, 0, "Terminal too small for Tron.")
        _safe(stdscr, 1, 0, f"Need at least {need_w} cols x {need_h} rows.")
        _safe(stdscr, 2, 0, f"Have {w} x {h}. Resize and it'll redraw.")
        stdscr.refresh()
        return True
    return False


def _header(stdscr, view: View) -> None:
    if view.hud:
        _safe(stdscr, 0, 0, f" {view.hud} ", color(0) | curses.A_BOLD | curses.A_REVERSE)
        return
    label = {
        "lobby": "LOBBY",
        "countdown": "GET READY",
        "playing": "RACE",
        "finished": "ROUND OVER",
    }.get(view.status, view.status.upper())
    bar = f" TRON  ·  code {view.code}  ·  {label} "
    _safe(stdscr, 0, 0, bar, color(0) | curses.A_BOLD | curses.A_REVERSE)


def _roster(stdscr, row: int, view: View) -> None:
    # In a multiplayer match the label doubles as the scoreboard legend, and each
    # rider tag carries its running round-win count.
    label = f"Match (first to {view.wins_needed}):" if view.wins_needed else "Riders:"
    _safe(stdscr, row, 0, label, curses.A_DIM)
    col = len(label) + 2
    for c in view.cycles:
        score = f" {view.wins.get(c.color_idx, 0)}" if view.wins is not None else ""
        tag = f"{DOT} {c.name}{score}"
        attr = color(c.color_idx, bold=c.alive)
        if not c.alive:
            attr = color(c.color_idx) | curses.A_DIM
            tag = tag + (" ✗" if not _ASCII else " (out)")
        _safe(stdscr, row, col, tag, attr)
        col += len(tag) + 3


def _draw_border(stdscr, top: int, left: int, height: int, width: int) -> None:
    tl, tr, bl, br, hz, vt = (
        ("+", "+", "+", "+", "-", "|")
        if _ASCII
        else ("┌", "┐", "└", "┘", "─", "│")
    )
    attr = color(0) | curses.A_DIM  # the Grid glows faintly cyan
    _safe(stdscr, top, left, tl + hz * width + tr, attr)
    for r in range(height):
        _safe(stdscr, top + 1 + r, left, vt, attr)
        _safe(stdscr, top + 1 + r, left + 1 + width, vt, attr)
    _safe(stdscr, top + 1 + height, left, bl + hz * width + br, attr)


def _status_line(view: View) -> str:
    if view.status_text is not None:
        return view.status_text
    if view.status == "countdown" and view.countdown is not None:
        n = "GO!" if view.countdown <= 0 else str(view.countdown)
        return f"Starting in {n}   ·   steer with arrows / WASD"
    if view.status == "playing":
        return "Arrows / WASD to steer   ·   Q for menu"
    if view.status == "finished":
        if not view.winner:
            head = "Draw — no point. Replaying…"
        elif view.match_over:
            head = "You win the match!" if view.won else f"{view.winner} wins the match!"
        elif view.won:
            head = "You take the round!"
        else:
            head = f"{view.winner} takes the round!"
        if view.winner and not _ASCII:
            head = f"🏆 {head}"
        return f"{head}   ·   {view.note or 'Q for menu'}"
    return ""


def _draw_big(stdscr, y0: int, x0: int, lines: list[str], attr: int) -> None:
    """Draw marquee `lines` (from _big_lines) with font-independent 'on' pixels.

    Only the letter strokes are drawn (gaps left so the grid shows through). Each
    stroke run is a reverse-video space (background = the color) in normal mode, or
    the literal glyph under TRON_ASCII — same trick as the arena cells, so the
    marquee never depends on the █ block glyph either.
    """
    for i, ln in enumerate(lines):
        j = 0
        while j < len(ln):
            if ln[j] == " ":
                j += 1
                continue
            k = j
            while k < len(ln) and ln[k] != " ":
                k += 1
            run = ln[j:k]
            _safe(stdscr, y0 + i, x0 + j, run if _ASCII else " " * len(run), attr | _BLOCK)
            j = k


def _overlay_big(stdscr, view: View, top: int, left: int, text: str,
                 attr: int, sub: str | None = None) -> None:
    """Center marquee text (and an optional one-line subtitle) over the arena."""
    lines = _big_lines(text)
    w = max(len(ln) for ln in lines)
    arena_w = view.width * CELL_W
    y0 = top + 1 + max(0, (view.height - 5) // 2 - 1)
    x0 = left + 1 + max(0, (arena_w - w) // 2)
    _draw_big(stdscr, y0, x0, lines, attr)
    if sub:
        sx = left + 1 + max(0, (arena_w - len(sub)) // 2)
        _safe(stdscr, y0 + 6, sx, sub, curses.A_BOLD)


def _result_overlay(stdscr, view: View, top: int, left: int) -> None:
    if view.winner and view.won:
        cidx = next(
            (c.color_idx for c in view.cycles if c.name == view.winner), 0
        )
        sub = "YOU WIN THE MATCH" if view.match_over else "YOU TAKE THE ROUND"
        _overlay_big(stdscr, view, top, left, "VICTORY", color(cidx, bold=True), sub)
    elif view.winner:
        sub = (f"{view.winner.upper()} WINS THE MATCH" if view.match_over
               else f"{view.winner.upper()} TAKES THE ROUND")
        _overlay_big(stdscr, view, top, left, "DEREZZED", color(5, bold=True), sub)
    else:
        _overlay_big(stdscr, view, top, left, "DRAW",
                     color(2, bold=True), "NO POINT — REPLAY")


def draw_arena(stdscr, view: View) -> None:
    if too_small(stdscr, view):
        return
    stdscr.erase()
    _header(stdscr, view)

    top, left = 1, 0
    _draw_border(stdscr, top, left, view.height, view.width * CELL_W)
    oy, ox = top + 1, left + 1
    # While the verdict marquee is up the grid powers down (dim) so it pops;
    # once the splash ends the board comes back at full brightness to study.
    fade = curses.A_DIM if (view.status == "finished" and view.splash) else 0
    for c in view.cycles:
        attr = color(c.color_idx) | fade | _BLOCK
        for cell in c.trail:
            x, y = decode(cell, view.width)
            _safe(stdscr, oy + y, ox + x * CELL_W, TRAIL_CELL, attr)
    for c in view.cycles:
        if c.alive:
            _safe(stdscr, oy + c.y, ox + c.x * CELL_W, HEAD_CELL,
                  color(c.color_idx, bold=True) | _BLOCK)

    # Marquee overlays: giant 3·2·1 / GO! during launch, the verdict on finish.
    if view.countdown is not None:
        if view.countdown <= 0:
            _overlay_big(stdscr, view, top, left, "GO!", color(3, bold=True))
        else:
            _overlay_big(stdscr, view, top, left, str(min(view.countdown, 3)),
                         color(0, bold=True))
    elif view.status == "finished" and view.splash:
        _result_overlay(stdscr, view, top, left)

    base = view.height + 3
    _roster(stdscr, base, view)
    _safe(stdscr, base + 1, 0, _status_line(view), curses.A_BOLD)

    stdscr.noutrefresh()
    curses.doupdate()


def draw_lobby(stdscr, view: View, code: str, is_host: bool) -> None:
    stdscr.erase()
    for i, line in enumerate(LOGO):
        _safe(stdscr, i, 2, line, color(0, bold=True))
    row = len(LOGO)
    _safe(stdscr, row, 2, TAGLINE, color(0) | curses.A_DIM)
    row += 2

    # Codes are gone — challengers find this game in the join list. Just tell the
    # host their game is live and let them watch the lobby fill.
    if is_host:
        _safe(stdscr, row, 2, "YOUR GAME IS LIVE ON THE GRID", color(0, bold=True))
        _safe(stdscr, row + 1, 2, "A challenger can join it from the games list.",
              curses.A_DIM)
    else:
        _safe(stdscr, row, 2, "YOU'RE IN THE LOBBY", color(0, bold=True))
        _safe(stdscr, row + 1, 2, "Waiting for the host to start the match.",
              curses.A_DIM)
    row += 3

    _safe(stdscr, row, 2, f"RIDERS ON THE GRID ({len(view.cycles)}/{MAX_PLAYERS})",
          curses.A_BOLD)
    for i, c in enumerate(view.cycles):
        host_tag = "  (host)" if i == 0 else ""
        _safe(stdscr, row + 1 + i, 4, f"{DOT} {c.name}{host_tag}",
              color(c.color_idx, True))

    row += 2 + len(view.cycles)
    if is_host:
        ready = len(view.cycles) >= 2
        msg = (
            "▶ Press ENTER to start the match."
            if ready
            else "Waiting for a challenger to join…"
        )
        if _ASCII:
            msg = msg.replace("▶", ">")
        _safe(stdscr, row, 2, msg, curses.A_BOLD if ready else curses.A_DIM)
    else:
        _safe(stdscr, row, 2, "Waiting for the host to start…", curses.A_DIM)
    _safe(stdscr, row + 1, 2, "Q for the menu.", curses.A_DIM)

    if view.note:
        _safe(stdscr, row + 3, 2, view.note, curses.A_DIM)
    stdscr.refresh()


def draw_message(stdscr, text: str) -> None:
    stdscr.erase()
    _safe(stdscr, 0, 0, text)
    stdscr.refresh()


# ── Campaign screens (single-player; see campaign.py / CAMPAIGN_SPEC.md) ────────
# These take plain values (name / color_idx / portrait lines) rather than a
# Persona so ui.py keeps zero campaign imports and stays bundleable as-is.


def draw_portrait(stdscr, top: int, left: int, portrait, attr: int) -> None:
    for i, line in enumerate(portrait):
        _safe(stdscr, top + i, left, line, attr)


def _centered(stdscr, row: int, text: str, attr: int = 0) -> None:
    cols = stdscr.getmaxyx()[1]
    _safe(stdscr, row, max(0, (cols - len(text)) // 2), text, attr)


def _big_centered(stdscr, row: int, text: str, attr: int) -> int:
    """Marquee `text` centered on `row`; returns the first row below it."""
    lines = _big_lines(text)
    width = max((len(ln) for ln in lines), default=0)
    cols = stdscr.getmaxyx()[1]
    x0 = max(0, (cols - width) // 2)
    _draw_big(stdscr, row, x0, lines, attr)
    return row + len(lines)


def draw_campaign_title(stdscr, rivals) -> None:
    """Campaign title card. `rivals`: ordered [(name, color_idx)] gauntlet."""
    stdscr.erase()
    for i, line in enumerate(LOGO):
        _safe(stdscr, i, 2, line, color(0, bold=True))
    row = len(LOGO)
    _safe(stdscr, row, 2, "CAMPAIGN  ·  five rivals hold the grid", color(0) | curses.A_DIM)
    row += 2
    for i, (name, cidx) in enumerate(rivals):
        _safe(stdscr, row + i, 4, f"STAGE {i + 1}  {DOT} {name}", color(cidx, bold=True))
    row += len(rivals) + 1
    _safe(stdscr, row, 2, "First to 3 points takes a stage.")
    _safe(stdscr, row + 1, 2, "Lose a stage and the whole run resets.")
    _safe(stdscr, row + 3, 2, "ENTER to enter the grid  ·  Q to quit", curses.A_BOLD)
    stdscr.refresh()


def draw_stage_intro(stdscr, stage_no: int, total: int, name: str, color_idx: int,
                     portrait, vibe: str, score: int) -> None:
    stdscr.erase()
    bar = f" CAMPAIGN  ·  STAGE {stage_no} OF {total} "
    _safe(stdscr, 0, 0, bar, color(0) | curses.A_BOLD | curses.A_REVERSE)
    attr = color(color_idx, bold=True)
    draw_portrait(stdscr, 3, 6, portrait, attr)
    tx = 6 + max(len(ln) for ln in portrait) + 5
    _safe(stdscr, 3, tx, name.upper(), attr)
    _safe(stdscr, 4, tx, vibe, curses.A_DIM)
    _safe(stdscr, 6, tx, "First to 3 points wins the stage.")
    _safe(stdscr, 7, tx, f"Run score: {score}")
    _safe(stdscr, 3 + len(portrait) + 2, 6,
          "ENTER to race  ·  Q to quit", curses.A_BOLD)
    stdscr.refresh()


def draw_stage_result(stdscr, cleared: bool, stage_no: int, total: int, name: str,
                      color_idx: int, portrait, line: str, you_pts: int,
                      cpu_pts: int, score: int) -> None:
    """Stage banner: big CLEARED (stage is yours) or DEREZZED (the run resets)."""
    stdscr.erase()
    if cleared:
        below = _big_centered(stdscr, 1, "CLEARED", color(3, bold=True))
        head = f"Stage {stage_no} of {total} cleared {you_pts}–{cpu_pts}  ·  run score {score}"
        nxt = ("ENTER for the final tally" if stage_no == total
               else "ENTER for the next stage")
    else:
        below = _big_centered(stdscr, 1, "DEREZZED", color(5, bold=True))
        head = f"{name} takes the stage {cpu_pts}–{you_pts}.  The run resets."
        nxt = "ENTER to start over at stage 1"
    _centered(stdscr, below + 1, head, curses.A_BOLD)
    quote = f'{name}: "{line}"'
    pw = max(len(ln) for ln in portrait)
    cols = stdscr.getmaxyx()[1]
    x0 = max(0, (cols - (pw + 3 + len(quote))) // 2)
    prow = below + 3
    draw_portrait(stdscr, prow, x0, portrait, color(color_idx, bold=True))
    _safe(stdscr, prow + len(portrait) // 2, x0 + pw + 3, quote, color(color_idx))
    _centered(stdscr, prow + len(portrait) + 1, f"{nxt}  ·  Q to quit", curses.A_BOLD)
    stdscr.refresh()


def draw_victory(stdscr, rows, score: int) -> None:
    """Final tally. `rows`: per-stage (name, color_idx, you_pts, cpu_pts, weight)."""
    stdscr.erase()
    below = _big_centered(stdscr, 1, "VICTORY", color(2, bold=True))
    _centered(stdscr, below + 1, "ALL FIVE RIVALS DEREZZED — THE GRID IS YOURS",
              curses.A_BOLD)
    r = below + 3
    for i, (name, cidx, yp, cp, wt) in enumerate(rows):
        text = f"Stage {i + 1}  {name:<8} {yp}–{cp}   x{wt}   {wt * (yp - cp):+3d}"
        _centered(stdscr, r + i, text, color(cidx, bold=True))
    _centered(stdscr, r + len(rows) + 1, f" FINAL SCORE  {score} ",
              curses.A_BOLD | curses.A_REVERSE)
    _centered(stdscr, r + len(rows) + 3, "ENTER or Q to exit", curses.A_DIM)
    stdscr.refresh()


# ============================== from ai.py ==============================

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


# ============================== from personas.py ==============================

@dataclass(frozen=True)
class Persona:
    name: str
    vibe: str
    color_idx: int
    portrait: tuple[str, ...]
    taunts: tuple[str, ...]
    whines: tuple[str, ...]


PERSONAS = [
    Persona(
        name="Sparky",
        vibe="goofy rookie of the grid",
        color_idx=2,  # yellow
        portrait=(
            r"    \ /    ",
            r"   .-V-.   ",
            r"  ( o o )  ",
            r"  |  u  |  ",
            r"   \___/   ",
            r"  _|###|_  ",
        ),
        taunts=(
            "Beginner's luck!",
            "Zzzap! Did I do that?!",
            "Whoa — I meant to do that!",
            "Hehe! You went boom!",
            "Sparky scores! Sparky scores!",
        ),
        whines=(
            "Aw, no fair!",
            "My wheel slipped! Rematch!",
            "Ow ow ow ow ow.",
            "I blinked! That one's free.",
            "Coach says that didn't count.",
        ),
    ),
    Persona(
        name="Vector",
        vibe="cocky speedster",
        color_idx=1,  # magenta
        portrait=(
            r"   .---.   ",
            r"  /_____\  ",
            r"  |>===<|  ",
            r"  |  _/ |  ",
            r"   \___/   ",
            r"  _/| |\_  ",
        ),
        taunts=(
            "Too easy.",
            "Try keeping up next time.",
            "That all you've got?",
            "I don't even need mirrors.",
            "Textbook. I wrote it.",
        ),
        whines=(
            "You— how?!",
            "Lucky line. Won't happen twice.",
            "I wasn't even trying.",
            "Lag. Obviously lag.",
            "Whatever. Warm-up round.",
        ),
    ),
    Persona(
        name="Circuit",
        vibe="clinical strategist",
        color_idx=3,  # green
        portrait=(
            r"  o--+--o  ",
            r"  |.---.|  ",
            r"  ||o o||  ",
            r"  ||---||  ",
            r"  |'---'|  ",
            r"  o--+--o  ",
        ),
        taunts=(
            "Calculated.",
            "Outcome: as projected.",
            "Your path was suboptimal.",
            "Win probability: rising.",
            "Efficiency: 100%.",
        ),
        whines=(
            "Anomalous result.",
            "Recalibrating.",
            "Sensor error. Surely.",
            "That branch was unmodeled.",
            "Statistical noise. Continue.",
        ),
    ),
    Persona(
        name="Reaper",
        vibe="menacing wall-weaver",
        color_idx=4,  # blue
        portrait=(
            r"   _____   ",
            r"  /     \  ",
            r" | _   _ | ",
            r" |(x) (x)| ",
            r"  \ ___ /  ",
            r"   |vvv|   ",
        ),
        taunts=(
            "You're boxed in.",
            "The walls answer to me.",
            "Another wreck for the pile.",
            "I collect light-cycles.",
            "Keep running. I like the chase.",
        ),
        whines=(
            "Impossible.",
            "You slipped the net. Once.",
            "The grid betrayed me.",
            "A scratch. Nothing more.",
            "That breath? Borrowed.",
        ),
    ),
    Persona(
        name="MCP",
        vibe="the cold overlord of the Grid",
        color_idx=5,  # red
        portrait=(
            r"   _____   ",
            r"  [=====]  ",
            r"  [ o_o ]  ",
            r"  [ === ]  ",
            r"  [=====]  ",
            r"   `---'   ",
        ),
        taunts=(
            "End of line.",
            "You are an inefficient program.",
            "The Grid is mine. So are you.",
            "De-resolution suits you.",
            "All functions serve me.",
        ),
        whines=(
            "This is... not possible.",
            "A flaw. It will be patched.",
            "You delay the inevitable.",
            "ERROR. ERROR. ERROR.",
            "My math... disagrees.",
        ),
    ),
]


_last: dict[tuple[str, ...], str] = {}


def quip(pool: tuple[str, ...], rng: random.Random | None = None) -> str:
    """Random line from a pool, never repeating the pool's previous pick."""
    pick = (rng or random).choice
    options = [line for line in pool if line != _last.get(pool)]
    line = pick(options or list(pool))
    _last[pool] = line
    return line


# ============================== from campaign.py ==============================

_RENDER_DT = 0.008       # loop period (~125 Hz), kept equal to the one in tron
TARGET = 3               # first to 3 points takes the stage
WEIGHTS = [1, 2, 3, 5, 8]  # per-stage score weights (later rivals worth more)
GO_FLASH = 0.8           # secs the big GO! marquee covers the launch
CRASH_PAUSE = 0.6        # secs before the round-result screen accepts ENTER


def _score(tallies) -> int:
    """final score = Σ w[s]·(your points − your deaths), over the current run."""
    return sum(WEIGHTS[s] * (won - lost) for s, (won, lost) in enumerate(tallies))


def _round_view(cycles, hud: str, status_text: str, cd: int | None,
                status: str) -> View:
    rcs = [RCycle(c.name, c.color_idx, c.x, c.y, c.alive, c.trail)
           for c in cycles]
    return View(WIDTH, HEIGHT, len(cycles[0].trail), status, "", rcs,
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
        inp = read_input(stdscr)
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
            draw_arena(stdscr, _round_view(cycles, hud(0, 0), text, cd, "playing"))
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
        inp = read_input(stdscr)
        if inp.quit:
            return "quit"
        if inp.start and time.monotonic() >= ready_at:
            return result
        sig = ("result", text, stdscr.getmaxyx())
        if sig != last_sig:
            last_sig = sig
            draw_arena(stdscr, _round_view(cycles, hud(dy, dc), text, None, "finished"))
        time.sleep(_RENDER_DT)


def _wait_enter(stdscr, redraw=None) -> bool:
    """Idle on the current screen until ENTER (True) or Q (False).

    `redraw` repaints the screen after a terminal resize (the static screens
    are drawn once, so without it a shrink would leave them clipped).
    """
    size = stdscr.getmaxyx()
    while True:
        inp = read_input(stdscr)
        if inp.quit:
            return False
        if inp.start:
            return True
        if redraw is not None and stdscr.getmaxyx() != size:
            size = stdscr.getmaxyx()
            redraw()
        time.sleep(0.02)


def _campaign(stdscr) -> None:
    init(stdscr)
    rng = random.Random()
    total = len(PERSONAS)

    def title():
        draw_campaign_title(stdscr, [(p.name, p.color_idx) for p in PERSONAS])

    title()
    if not _wait_enter(stdscr, title):
        return

    while True:  # one full run per pass; a stage loss restarts it from scratch
        tallies = [[0, 0] for _ in PERSONAS]  # per-stage [points won, deaths]
        run_reset = False
        for stage, p in enumerate(PERSONAS):
            bot = make_bot(stage, rng)

            def intro(p=p, stage=stage):
                draw_stage_intro(stdscr, stage + 1, total, p.name, p.color_idx,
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
                draw_stage_result(stdscr, cleared, stage + 1, total, p.name,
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
            draw_victory(stdscr, rows, _score(tallies))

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


# ============================== from tron.py ==============================

RENDER_DT = 0.008  # loop period (~125 Hz): responsive input, smooth own cycle


def _secs_left(starts_at: int | None) -> int | None:
    if not starts_at:
        return None
    return max(0, math.ceil((starts_at - now_ms()) / 1000))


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


def _rc_from_players(players: list[dict]) -> list[RCycle]:
    ordered = sorted(players, key=lambda p: p["joinedAt"])
    return [
        RCycle(p["name"], p["colorIdx"], p.get("x", 0), p.get("y", 0), True, [])
        for p in ordered
    ]


def _spawn_cycles(players: list[dict]) -> list[RCycle]:
    """Everyone drawn at their deterministic spawn (used during the countdown)."""
    ordered = sorted(players, key=lambda p: p["joinedAt"])
    slots = spawns(len(ordered), WIDTH, HEIGHT)
    out = []
    for i, p in enumerate(ordered):
        x, y, _ = slots[i] if i < len(slots) else slots[0]
        out.append(RCycle(p["name"], p["colorIdx"], x, y, True, []))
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
    return RCycle(p["name"], p["colorIdx"], hx, hy, alive, path[: int(cur)])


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
    init(stdscr)
    pwriter = player_writer(db, pid).start()  # I publish my own cycle
    gwriter = game_writer(db, gid).start() if is_host else None  # referee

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
            inp = read_input(stdscr)
            if inp.quit:
                break  # back to the menu (main() loops), not exit

            game = None
            snap = sub.latest()
            if snap and snap.get("games"):
                game = snap["games"][0]
            if game is None:
                draw_message(stdscr, sub.error() or "Connecting to game…")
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
                        host_starts_at = now_ms() + COUNTDOWN_MS
                        gwriter.submit(status="countdown", startsAt=host_starts_at,
                                       tickMs=SPEEDS[DEFAULT_SPEED],
                                       winnerName="", winnerId="",
                                       scores={}, matchOver=False)
                elif host_phase == "countdown":
                    if now_ms() >= (host_starts_at or 0):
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
                            host_starts_at = now_ms() + COUNTDOWN_MS
                            gwriter.submit(status="countdown", startsAt=host_starts_at,
                                           tickMs=SPEEDS[DEFAULT_SPEED],
                                           winnerName="", winnerId="",
                                           scores={}, matchOver=False)
                    elif result_at and now - result_at >= ROUND_RESULT_HOLD:
                        # Round over, match continues → auto-advance into the next
                        # round once the result has been shown (keep the score).
                        host_phase = "countdown"
                        host_starts_at = now_ms() + COUNTDOWN_MS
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
                    view = View(WIDTH, HEIGHT, 0, "lobby", code,
                                   _rc_from_players(players))
                    draw_lobby(stdscr, view, code, is_host)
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
                        cyc.append(RCycle(me.name, me.color_idx, me.x, me.y,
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
                    view = View(WIDTH, HEIGHT, tick, display, code, cyc,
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
                    draw_arena(stdscr, view)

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
            games = open_games(db)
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
            gid, pid = join_game(db, g["code"], name)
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
            gid, pid, code = create_game(db, name)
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
    for line in LOGO:
        print(f"  {cyan}{line}{off}")
    print(f"  {dim}{TAGLINE} · synced by InstantDB{off}\n")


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
        sub = Subscriber(query_for(code)).start()
        try:
            curses.wrapper(run, db, sub, gid, pid, code, is_host)
        finally:
            sub.stop()
            # The host owns the game row; when it leaves, the game is over for
            # everyone (no host migration), so delete it to keep the join list
            # clear of orphaned lobbies.
            if is_host:
                try:
                    delete_game(db, gid)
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
                play()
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
                db = make_db()
            except Exception as e:
                print(f"\n  Could not connect to InstantDB: {e}")
                print("  Check INSTANT_APP_ID / INSTANT_APP_ADMIN_TOKEN in .env.\n")
                continue
        if not name:
            name = _prompt("  Your rider name: ", "Rider")[:14]
        _multiplayer(db, name)


if __name__ == "__main__":
    main()
