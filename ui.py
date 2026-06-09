"""Curses rendering + input for Terminal Tron.

A `View` is a normalized render model the game loop builds either from the host's
in-memory cycles or from the synced frame. Everything here is presentation only.
"""

from __future__ import annotations

import curses
import os
from dataclasses import dataclass, field

from game import MAX_PLAYERS, decode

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
