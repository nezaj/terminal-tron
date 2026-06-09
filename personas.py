"""The five campaign rivals — names, colors, ASCII portraits, and voice lines.

Pure data plus `quip`, a no-immediate-repeat random picker. Portraits are plain
ASCII so they render anywhere, including TRON_ASCII=1 mode. `color_idx` points
into the ui.py palette: 0 cyan (reserved for the player), 1 magenta, 2 yellow,
3 green, 4 blue, 5 red. Taunts fire when the bot scores on you (and when it
takes the stage); whines fire when you score on it (and when you clear it).
"""

from __future__ import annotations

import random
from dataclasses import dataclass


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
