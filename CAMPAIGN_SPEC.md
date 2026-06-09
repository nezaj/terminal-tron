# Terminal Tron — Single-Player Campaign (spec, build later)

A solo "arcade ladder": fight 5 CPU light-cycles of increasing skill, each with
its own personality and voice. Beat all five in a row to win. This is **fully
local** — it reuses `game.py` (movement/collisions/winner) and the curses arena
from `ui.py`, and needs **no InstantDB** (no network, can run a faster tick).

## Player experience

- 5 **stages**, each a 1v1 against one CPU rider. **First to 3 points wins the
  stage.** You score a point by making the CPU crash; the CPU scores when you crash.
- **At the end of every round** a one-line message appears (no audio, just text):
  if you won the round the CPU **whines**; if you lost it **taunts** you. Lines are
  drawn from that bot's personality pool.
- **Win a stage** → a bigger "stage cleared" banner + a whine line, then advance.
- **Lose a stage** (CPU reaches 3 first) → a taunt banner, and you **restart from
  stage 1** (progress and score reset).
- Beat all 5 → **victory screen** with your final score.

## The AI ladder

Tron bots are a solved space: flood-fill + Voronoi is the backbone. Difficulty
climbs by both *smarter strategy* and *removing handicaps*.

| # | Bot strategy | Handicaps (lower = dumber) |
|---|---|---|
| 1 | **Random wall-avoider** — keep going; if next cell dies, pick any safe neighbor | replans every 3 ticks, 25% random turn, sometimes picks a worse move |
| 2 | **Greedy 1-ply** — among safe moves, prefer the one with more free neighbors | replans every 2 ticks, 10% mistake |
| 3 | **Flood-fill maximizer** — for each safe move, flood-fill reachable empty cells; take the move that preserves the most space (won't trap itself) | none |
| 4 | **Voronoi territory** — BFS from both heads; pick the move maximizing (my cells − opponent's cells); leans toward cutting you off | none |
| 5 | **Minimax** — alpha-beta 4–6 plies with the Voronoi+space evaluation; aggressive | none, reacts every tick |

### Shared AI primitives (new `ai.py`, pure functions over a board)

```
occupied(cycles)                  -> set[int]            # all trails + heads
safe_moves(head, dir, occ, w, h)  -> list[(dir, cell)]   # legal, non-suicidal
flood_size(start, occ, w, h)      -> int                 # reachable empty cells (BFS)
voronoi(meHead, oppHead, occ,w,h) -> (mine, theirs)      # cells each reaches first
minimax(state, depth, alpha,beta) -> (score, dir)        # uses eval = α·space + β·voronoi
```

Each bot is `choose_dir(self_cycle, opp_cycle, w, h) -> dir`. The campaign loop
calls it for the CPU each tick (respecting that bot's replan cadence) and reads
the human's keys for the player; both feed the existing `step()`.

### Difficulty knobs (so stages feel distinct but fair)

- **Replan cadence**: low stages only re-decide every N ticks (commit to a heading).
- **Mistake rate (ε)**: chance of ignoring the best move.
- **Search depth**: 0 → 1-ply → flood → voronoi → minimax.
- (Optional) **speed**: later stages could tick slightly faster.

## Scoring

Per stage `s` has weight `w[s]` (later stages worth more), e.g. `w = [1,2,3,5,8]`.

```
final_score = Σ_s  w[s] · (your_points_in_s)  −  Σ_s  w[s] · (your_deaths_in_s)
```

- Winning a stage means `your_points_in_s == 3`; `your_deaths_in_s` = points the
  CPU scored on you that stage (0–2). So a clean 3–0 sweep maximizes score.
- Because a loss restarts the whole run, the final score reflects one clean
  start-to-finish run — reward for dominating every stage, not just surviving.
- **Draw round** (both crash same tick) → no point to either; replay the round.

Show a running `score`, `stage X/5`, and the current `you N – M cpu` each round.

## Personalities (text only)

Each stage's bot has: `name`, `color`, a small **ASCII portrait**, and two pools
of **text** lines — `taunts` (shown when it scores a round / wins the stage) and
`whines` (shown when you score a round / clear the stage). No audio; lines are
just drawn on screen. Pick a random line from the relevant pool each round so it
doesn't repeat.

| # | Name | Vibe | Sample taunt (you lost) / whine (you won) |
|---|---|---|---|
| 1 | Sparky | goofy rookie | "Beginner's luck!" / "Aw, no fair!" |
| 2 | Vector | cocky | "Too easy." / "You— how?!" |
| 3 | Circuit | clinical | "Calculated." / "Anomalous result." |
| 4 | Reaper | menacing | "You're boxed in." / "Impossible…" |
| 5 | MCP | cold overlord (Tron homage) | "End of line." / "This is… not possible." |

Each bot needs ~4–6 lines per pool so they feel varied. Render the line next to
the ASCII portrait on the round-result line (and bigger on the stage-result
screen). Trivial to implement — just data + a `random.choice`.

## Screens & flow

```
title → stage intro (portrait + "Stage 1: Sparky") → countdown
      → rounds (first to 3, reset board each round, alternate spawn side;
                after each round show a taunt/whine text line)
      → stage result:  win  → whine text  + "Stage cleared!"  → next stage
                       loss → taunt text  + "Back to Stage 1"  → reset run
      → after stage 5 win → victory + final score breakdown
```

Reuse `ui.draw_arena` for rounds. Add: `draw_stage_intro`, `draw_portrait`,
`draw_stage_result`, `draw_victory`. Controls: arrows/WASD to steer, Enter to
advance screens, Q to quit.

## Module layout (additive — multiplayer untouched)

```
ai.py         # board primitives + 5 choose_dir bots (pure, unit-testable)
campaign.py   # entry point: stage/score state machine + screens
personas.py   # name/color/portrait/taunt+whine text data for the 5 bots
ui.py         # +stage intro / portrait / result / victory draw helpers
test_ai.py    # bots never suicide when a safe move exists; flood/voronoi sanity
```

`uv run python campaign.py` to play solo. Can also be folded into the standalone
single-file build the same way `tron_standalone.py` is.

## Effort

- `ai.py` ladder (flood-fill, Voronoi, minimax): the bulk, ~half a day for a
  polished version; a flood-fill bot alone is an hour.
- `campaign.py` + scoring + screens: ~1–2 hours.
- `personas.py` text lines + ASCII portraits + result screens: ~1 hour.
- Vertical slice (one tunable bot + scoring + text taunt): ~2–3 hours.

## Open questions for build time

- Do later stages also tick faster, or only play smarter? (Recommend smarter only;
  speed bumps can feel unfair.) (Answer: smarter only)
- Spawn fairness: alternate who starts on which side each round. (Answer spawn
  on same side)
- Should final scores post to InstantDB for a leaderboard? (Easy add later; the
  campaign itself stays local.) (Answer no need to post to leaderboard)
