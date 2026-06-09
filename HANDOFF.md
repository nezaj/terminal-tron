# Terminal Tron — Handoff / Context Doc

A working multiplayer **Tron light-cycles** game played in the terminal, synced in
real time over **InstantDB**, written in **Python**. This doc is the context dump for
picking the project up cold. Companion docs: [`SPEC.md`](./SPEC.md) (design),
[`CAMPAIGN_SPEC.md`](./CAMPAIGN_SPEC.md) (single-player mode), [`README.md`](./README.md)
(player-facing), [`CLAUDE.md`](./CLAUDE.md) (InstantDB usage rules — read this if you
touch schema/queries/permissions).

---

## TL;DR

- **1v1**: two players each run a terminal client. One **creates** a game; the other
  picks it from the **games list** (no codes to type — codes still exist internally as
  the subscription handle, but the join flow lists open lobbies by host name). Steer
  with arrows/WASD, last cycle alive wins the round. `MAX_PLAYERS` is **2** — the lobby
  fills at two and the host starts.
- A **match is first to `MATCH_WINS` (3) round wins**: rounds auto-advance (brief
  result → countdown → next round), the running tally shows in the roster, and the
  host presses **R** only for a *new* match once one is decided. A draw round scores
  nobody and replays.
- The host **owns** the game row and **deletes it on exit** (no host migration — when
  the host leaves the game is over for everyone), so the join list stays free of
  orphaned lobbies.
- **Architecture is symmetric client-authoritative**: every player simulates and
  publishes only its *own* cycle; it renders its own cycle from a local sim (instant,
  stable) and everyone else from what they published. The "host" is just one player
  that *also referees* the lobby/countdown/winner. There is **no host-authoritative
  simulation** and **no client-side prediction of opponents** — both were tried and
  made the feel worse (see "Netcode journey").
- It feels good now (smooth for host and joiner, no false deaths, no jumps). The work
  was almost entirely **netcode/rendering feel**, not game logic.
- There is also a fully **local single-player campaign**: five CPU rivals of
  increasing skill, first-to-3 stages, taunts/whines, weighted scoring. No InstantDB
  involved. `tron.py` opens with a mode menu (single-player / multiplayer); the
  campaign is also directly runnable via `uv run python campaign.py`. See
  `CAMPAIGN_SPEC.md` + `ai.py`/`campaign.py`/`personas.py`. The InstantDB connection
  is made lazily, only when multiplayer is chosen.

---

## Run / develop / build / test

Package manager is **uv**. Credentials live in `.env` (`INSTANT_APP_ID`,
`INSTANT_APP_ADMIN_TOKEN`) — already populated for a throwaway Instant app.

```bash
uv sync                            # install deps
uv run python tron.py              # play (mode menu: single-player / multiplayer)
uv run python campaign.py          # jump straight into the campaign (local, no DB)
uv run python test_game.py         # 12 pure-sim unit tests
uv run python test_ai.py           # 14 campaign-AI unit tests
uv run python build_play.py        # regenerate play.py from the modules
npx instant-cli push schema --yes  # after editing instant.schema.ts
```

To play multiplayer locally, open **two terminals**, both `uv run python tron.py`,
choose multiplayer; one creates, one joins with the code.

### CRITICAL: `play.py` is a generated artifact

- The **canonical source** is the modular set: `game.py`, `netdb.py`, `ui.py`,
  `ai.py`, `personas.py`, `campaign.py`, `tron.py`.
- `play.py` is a **single-file bundle** (PEP 723 deps + inlined `.env` creds) so it
  can run from a gist with `uv run <raw-url>` — like
  [instant-pong](https://github.com/stopachka/instant-pong). It contains **both
  modes** (campaign + multiplayer) behind tron.py's mode menu.
- **Never hand-edit `play.py`.** Edit the modules, then `uv run python build_play.py`.
  The build is idempotent; CI-style check is `build → diff → expect no change`.
- `build_play.py` concatenates the modules, strips their cross-imports, drops every
  `if __name__ == "__main__"` guard except tron.py's (a mid-bundle guard would fire
  immediately), **flattens tron.py's `netdb.`/`ui.`/`campaign.` and campaign.py's
  `ui.` qualified names** into one namespace, inlines creds, and prepends the PEP 723
  header. Because of the flatten: **tron.py must keep `netdb.X`/`ui.X`/`campaign.X`
  qualified calls** (and campaign.py `ui.X`) — no `from netdb import ...` there — and
  the literal text `netdb.`/`ui.`/`campaign.` must not appear in those files' strings
  or comments. Top-level names should stay unique across bundled modules (the only
  deliberate shadow is tron.py's `main` over campaign.py's).

---

## File inventory (~2.4k LOC total)

| File | Role |
|---|---|
| `game.py` | **Pure sim primitives** — `Cycle` dataclass, `encode/decode` (cell ↔ int), `spawns`, `step` (multi-cycle, used by tests), `tally_round` (match scoring), `frame_of` (legacy, unused by the loop), constants. No I/O. Unit-tested. |
| `netdb.py` | InstantDB glue: `Instant` sync client, `create_game/join_game/find_game`, `open_games` (lobby list for the join menu), `delete_game` (host cleanup on exit), `Subscriber` (background `AsyncInstant.subscribe_query` thread → thread-safe snapshot), `CoalescingWriter` + `game_writer`/`player_writer` factories. |
| `ui.py` | curses rendering + input: `View`/`RCycle`/`Input` dataclasses, `read_input`, `draw_arena`/`draw_lobby`, palette, **double-width cell rendering**. Also the campaign screens (`draw_campaign_title`/`draw_stage_intro`/`draw_stage_result`/`draw_victory`) and two campaign-only `View` overrides (`hud`, `status_text`) that multiplayer never sets. |
| `tron.py` | **The entry point + multiplayer game loop**: mode menu (`main` — single-player launches `campaign.play()`, multiplayer connects to the DB lazily), create/join flow (`_multiplayer`, `_menu`, `_join_flow`), and the symmetric netcode (`run`, own-cycle sim `_step_me`, opponent smooth-walk `_smooth_other`, result gating). This is where 90% of the interesting logic lives. |
| `ai.py` | **Campaign AI** (pure, no I/O): board primitives (`safe_moves`, `flood_size`, `voronoi`, alpha-beta `minimax` with a per-tick time budget) + the 5-stage `Bot` ladder (`make_bot`). Unit-tested. |
| `campaign.py` | **The single-player campaign**: stage/score state machine, local round loop (countdown → race → taunt/whine line), first-to-3 stages, run-resets-on-loss, victory tally. Local only — no netdb. `play()` is the embedding entry (called from tron.py's menu); also runnable standalone. |
| `personas.py` | The five campaign rivals: names, palette colors, ASCII portraits, taunt/whine pools + `quip` (no-immediate-repeat picker). |
| `play.py` | **Generated** single-file bundle of the whole game (both modes). Do not edit. |
| `build_play.py` | The bundler. |
| `test_game.py` | 12 unit tests for the pure sim (collisions, reversal block, win/draw, spawns). |
| `test_ai.py` | 14 unit tests for the campaign AI: primitives, minimax (incl. a pocket-death regression test), the no-suicide invariant for all 5 stages, ladder-strength duels. |
| `test_tron.py` | 7 unit tests for `tron._joiner_phase` — the clock-skew-proof joiner countdown (incl. the "skips 3-2-1 under skew" regression). |
| `instant.schema.ts` | Instant schema (TS; pushed via `instant-cli`). |
| `instant.perms.ts` | Empty (we rely on the shared admin token; no perms needed). |
| `SPEC.md` / `CAMPAIGN_SPEC.md` | Design docs. |

---

## Architecture: symmetric client-authoritative

Why not host-authoritative? The Python SDK is admin-only with no writable presence, and
a cloud DB is not a low-latency game server. Host-authoritative + client prediction
produced false deaths and jumpiness. The model that works:

**Every player, every tick:**
1. Advances **only its own** cycle from its own input (`_step_me`), detecting its own
   death against walls + everyone else's published trails.
2. Publishes its own `players` row (x, y, dir, alive, trail) **off-thread** via a
   `CoalescingWriter` (latest-wins; decouples tick rate from network latency).
3. Renders: **own cycle from the local sim** (instant, never overwritten) and **others
   by walking their published trail** (`_smooth_other`).

**The host additionally referees** (it owns `games.status`):
- lobby → countdown (`startsAt`, `tickMs`) → playing → finished, + `winnerName`/`winnerId`.
- Winner detection: when ≤1 player reports `alive` (using its own local `alive` for
  itself), the host holds the verdict for `REFEREE_GRACE` (0.4 s, re-evaluated every
  frame) so a near-simultaneous death still in flight (head-on!) lands and makes it a
  true draw, then sets `status=finished` + `winnerName` + `winnerId` in one transact.
  The host keeps its referee role even after it dies.
- **Match scoring (first to `MATCH_WINS`).** On a round end the host applies the pure
  `game.tally_round(scores, winnerId)` to its own `host_scores` (pid → round wins),
  publishes the running tally as `games.scores` + a `games.matchOver` flag alongside
  the verdict, and then **auto-advances**: once the result has been shown for
  `ROUND_RESULT_HOLD` (gated on the host's own `result_at`, so it waits out the
  survivor's optimistic glide + splash), it writes a fresh `status=countdown` for the
  next round — the same path the old manual rematch used, so all the rematch-race
  handling is reused. `host_phase` stays in the original four states (lobby/countdown/
  playing/finished) so the joiner sync and render gating are untouched; "is the match
  over" is a separate `host_match_over` flag. When the match IS over the host waits for
  **R**, which resets `host_scores`/`matchOver` and starts a new match. Joiners read
  `scores`/`matchOver` straight off the snapshot; the roster shows each rider's wins
  keyed by `colorIdx` (unique per game, unlike names). `tally_round` is unit-tested and
  the new fields persist via the schemaless admin SDK (no schema push needed, but the
  schema file declares them for accuracy).
- **Verdict rendering rules (hard-won, don't regress):** the host renders its LOCAL
  verdict (`host_winner`/`host_winner_id`) — its own write takes a roundtrip to echo
  back and rendering the stale snapshot flashes DRAW first. Joiners read the snapshot,
  which is safe because status+winner fields arrive atomically. "Did I win" goes by
  `winnerId == my pid` (not name equality — names collide; not `me.alive` — it can
  contradict a referee that crowned someone whose death echo was late). Verdict state
  is cleared on the countdown EDGE (the frame after `phase` actually changes), never
  mid-frame inside the referee, because everything below the referee block in the same
  frame still sees the stale `phase` variable — mid-frame clears flash a 1-frame DRAW,
  and `mortal` likewise checks live `host_phase` so the host can't die post-verdict.

**Properties this buys:**
- No false deaths — only *you* decide your own cycle crashed, from *your* inputs.
- No jumpiness/no "extending" — nothing about opponents is predicted/extrapolated.
- Both host and joiner render their own cycle locally, so both feel equally smooth.

**Tradeoff (inherent):** you see *other* players slightly in the **past** (one network
hop), but smoothly and never wrongly. A head-on with another player can register a touch
late (you check their slightly-stale trail), but your own death is always immediate.

---

## Netcode journey — what was tried and REJECTED (don't redo these)

This project iterated hard on feel. The dead ends, so you don't repeat them:

1. **Host-authoritative streaming** (host sims everyone from `pendingDir`, writes a
   `frame` blob). → Joiner had ~150–300 ms input lag and **false deaths** (host ran your
   cycle into a wall using stale input after you'd dodged). Rejected.
2. **Client-side prediction of opponents** (extrapolate others forward along their
   heading; re-base on frames). → Jumpiness, rubber-banding, and dead cycles "coasting"
   past their crash ("the game extends"). **Extrapolating opponents is the cardinal sin
   here — do not reintroduce it.** Rejected.
3. **Continuous-clock prediction + own-cycle local sim, host still authoritative for
   death.** → Better, but still false deaths (host death verdict from stale input) and a
   head/​trail snap-back on rebase. Rejected in favor of full symmetry.
4. **Final: symmetric client-authoritative** (current). Each player owns its own cycle's
   movement *and* death; opponents are rendered by **interpolating along their known
   trail** (never extrapolating). This is the keeper.

If feel regresses, the fix is almost never "predict more" — it's usually "trust each
player's own published truth more, and interpolate (don't extrapolate) others."

---

## Rendering specifics (subtle — read before touching `ui.py`/render path)

- **Double-width cells.** Terminal cells are ~2× taller than wide, so a logical cell is
  rendered **2 characters wide** (`CELL_W=2`). This makes cells ~square so vertical and
  horizontal trails look equally thick. Cell `(x,y)` → screen `(oy+y, ox + x*CELL_W)`.
  `WIDTH=38` so `2*38+2 ≈ 80` columns. Needs an **80×24** terminal.
- **Font-independent solid cells (don't regress).** A cell is drawn as `CELL_W` **spaces
  in reverse-video** (`_BLOCK = curses.A_REVERSE`), so the cell *background* becomes the
  rider color. This renders solid on any terminal — including fonts that lack the `█`
  (U+2588) block glyph, which otherwise show a `?`/diamond `.notdef` (the original bug).
  The marquee (countdown/VICTORY/etc.) uses the same trick via `_draw_big` — its "on"
  pixels are reverse-spaces too. `TRON_ASCII=1` instead draws literal `##`/`@@`/`##`
  glyphs (used by the render tests and for clean text dumps). Never go back to emitting
  `█` for the fill — it's the thing that breaks on some TUIs.
- **Opponent glide (`_smooth_other`).** A player's **trail is the exact path it
  took**, so we render its head by **gliding a fractional index along that trail** at a
  smoothly regulated rate — a tiny control loop, not a per-update stepper. Both machines
  tick at the same shared rate, so the true head advances ~1 cell/tick; what varies is
  when we *learn* of new cells (coalesced updates land in bursts of 1–3, spaced by a
  network roundtrip). Stepping only when updates land mirrors that jitter (stall → 2×
  burst = jumpiness, the old design); instead the glide advances at the tick rate
  continuously with a gentle proportional correction (`SMOOTH_GAIN`, clamped to
  `SMOOTH_MIN`–`SMOOTH_MAX` ≈ ±25–30%) toward `SMOOTH_LAG` cells behind the newest known
  cell — an **elastic jitter buffer** that absorbs bursts. Hard-clamped to known cells
  and to ≤1 cell per render: **interpolation only, never extrapolation**, teleports
  structurally impossible. The buffer is purely visual — collision checks in `_step_me`
  use the *published* trails, so buffer depth never affects gameplay truth. Verified
  with a jitter-feed harness (serialized 90–160 ms updates + 300 ms spikes): gap-sd
  down ~35% vs the stepper, hard stalls only on true outages, entered gently.
- **Optimistic local view + result reveal.** When the server ends the round, a *survivor*
  doesn't freeze: it keeps driving its own cycle (`optimistic` flag) and keeps showing the
  race until its view has **caught up to the opponent's delayed crash**
  (`_all_crashes_shown` + `RESULT_HOLD` cap), then shows the result. Post-decision movement
  is **non-mortal** (`_step_me(mortal=False)`): a blocked move just stops you — you can't
  "die" after the round is decided. A player who *actually* died during the live race saw
  its own crash locally, so it gets the result immediately.
- **Anti-flicker.** `_all_crashes_shown` is only consulted while finished; an opponent that
  still *looks* alive means its death update is **in flight**, so we **hold** (don't flash
  the result early). This fixes a flicker caused by `status=finished` and `alive=false`
  arriving out of order (two separate writers).
- **Start sync (clock-skew-proof).** The joiner runs its OWN local countdown: the frame
  it first sees `status == "countdown"` it starts a monotonic `COUNTDOWN_MS` timer
  (`_joiner_phase`), counts 3-2-1 off that, and begins racing when the timer expires —
  OR sooner if the host's `status=playing` actually lands first (never overrun the real
  start). It does **not** compare the host's wall-clock `startsAt` against its own clock.
  The old code did, so if the joiner's machine clock was ahead (or the countdown write
  propagated slowly) `now_ms() >= startsAt` was already true on first sight and the joiner
  skipped the countdown entirely — "the race just started" for the joiner while the host
  saw 3-2-1. `startsAt` is still written but only the host reads it now. Covered by
  `test_tron.py`.
- **Dirty rendering.** The loop runs ~125 Hz (`RENDER_DT=0.008`) for responsive input but
  only redraws when a content signature changes (positions/trail-lengths/status/etc.), so
  the high loop rate stays cheap.

---

## Data model (`instant.schema.ts`)

```
games:   code (4-char, unique idx), status, width, height, tick, hostId,
         winnerName?, winnerId? (pid; "" = draw), scores? (json: pid→round wins),
         matchOver? (bool), startsAt?, tickMs?, createdAt,
         frame? (LEGACY/unused — was the old host-composed render blob)
players: name, colorIdx, x, y, dir, alive, trail? (json, self-published),
         joinedAt, pendingDir? (LEGACY/unused)
link:    gamePlayers — players.game (one) ↔ games.players (many)
```

- **Who writes what (no conflicts):** each player writes only its own `players` row; the
  host writes only the `games` row.
- `frame` and `pendingDir` are **legacy** fields kept to avoid a destructive schema push;
  nothing reads them. You can delete them from the schema + push if you want to clean up.
- `tickMs` is written by the host at countdown so every client ticks at the same rate.
  The speed is **fixed** at `SPEEDS[DEFAULT_SPEED]` (55 ms) — the in-game speed dial
  (1–7 / `[` `]` keys) was removed for simplicity, but the field stays so the joiner
  never has to hardcode the rate.

---

## Tunable constants

| Constant | File | Value | Meaning |
|---|---|---|---|
| `WIDTH`, `HEIGHT` | `game.py` | 38, 18 | Logical arena. WIDTH renders 2× wide → ~80 cols. |
| `SPEEDS` | `game.py` | `[130,100,75,55,42,33,25]` ms | Tick-rate table; only `SPEEDS[DEFAULT_SPEED]` is used now. |
| `DEFAULT_SPEED` | `game.py` | 3 (→55 ms, ~18/s) | The (fixed) game speed. |
| `MAX_PLAYERS` | `game.py` | 2 | Lobby cap — a match is strictly 1v1. |
| `COUNTDOWN_MS` | `game.py` | 3000 | Countdown length. |
| `MATCH_WINS` | `game.py` | 3 | Round wins needed to take a multiplayer match (first to 3). |
| `RENDER_DT` | `tron.py` | 0.008 | Loop period (~125 Hz). |
| `ROUND_RESULT_HOLD` | `tron.py` | 2.6 s | How long a round result shows before the host auto-advances to the next round. |
| `SMOOTH_LAG` | `tron.py` | 2.5 | Elastic jitter buffer: glide aims this many cells behind the newest known cell (visual only). |
| `SMOOTH_GAIN` | `tron.py` | 0.12 | Proportional correction strength toward the buffer point. |
| `SMOOTH_MIN`/`SMOOTH_MAX` | `tron.py` | 0.70 / 1.25 | Glide-rate envelope (× the tick rate). |
| `REFEREE_GRACE` | `tron.py` | 0.4 s | Verdict hold so an in-flight simultaneous death can land (head-on → true draw). |
| `RESULT_HOLD` | `tron.py` | 2.5 s | Max a survivor waits for a crash to animate. |
| `RESULT_SPLASH` | `tron.py` | 2.2 s | How long the big VICTORY/DEREZZED marquee covers the board before the final grid is revealed. |
| `CELL_W` | `ui.py` | 2 | Chars per logical cell (square cells). |

The speed dial and the HUD tick counter were removed — the speed is fixed at 4/7 (55 ms).

For the campaign tunables (`TARGET`, `WEIGHTS`, `MINIMAX_BUDGET`, the ladder cadence/ε
table), see the tops of `campaign.py` and `ai.py`.

---

## Invariants — please don't break these

1. **`play.py` is generated.** Edit modules → `build_play.py`. Keep tron.py's `netdb.`/`ui.`/`campaign.`
   qualified calls (and campaign.py's `ui.`) so the bundler's flatten works.
2. **Each player owns its own cycle (movement + death).** Never re-derive a player's
   position/death from another machine's view.
3. **Interpolate opponents along their trail; never extrapolate/predict them forward.**
4. **Own cycle renders from the local sim, never snapped to network state.**
5. Double-width: rendering maps `x → x*CELL_W`; don't assume 1 char/cell.

---

## Known tradeoffs & gotchas

- **Trusted clients.** Every client uses the shared admin token (Python SDK is admin-only),
  so there's no anti-cheat and the token is inlined into `play.py`. Fine for friends; **use
  a throwaway Instant app** for any public gist. Override creds via env vars.
- **Opponents are ~1 network hop in the past** (smooth but slightly behind). Head-on
  collisions with another player can register a touch late.
- **Host quitting** ends the game for others (no host migration); the host **deletes its
  game row on exit** (`_multiplayer` finally → `netdb.delete_game`), so orphan lobbies no
  longer accumulate in the join list. A joiner still in the lobby when the host leaves
  sees the game vanish (→ "Connecting…") and can press Q. (A SIGKILL'd host skips the
  finally and leaks one row — rare.)
- **Disk/memory:** the Python SDK has **no local store** (no SQLite/offline cache; its
  logger is a no-op) — `netdb` writes only to the InstantDB *cloud* over the network, not
  to disk. A ~12s play loop opens zero writable files and RSS plateaus (~40 MB). The one
  cost that grows *within* a round is network egress: each tick re-publishes the full
  trail (latest-wins coalesced), which resets every round.
- **Terminal must be ≥ 80×24.** Smaller shows a "too small" message.
- Curses interactivity can't be unit-tested headlessly; see "Testing".

---

## Testing approach (how it's been verified)

- `test_game.py` — pure-sim unit tests (run in CI sense via `uv run python test_game.py`).
- `test_ai.py` — campaign-AI unit tests (primitives, minimax, no-suicide, ladder duels).
- **Headless integration** against the live DB: create/join, drive cycles via the real
  helpers, assert published state + referee outcomes (used throughout development as
  one-off `uv run python - <<'PY' ...` scripts).
- **Pty render checks**: run a curses script under `pty.fork` with a forced 80×24 winsize
  and dump `stdscr.instr(...)` to verify layout/glyph placement (ASCII mode for clean dumps).
- Verified properties include: prediction-free smooth-walk advances ≤1 cell/render with 0
  teleports/backward over a live game; symmetric self-death + host-refereed winner; the
  result-hold gate holds through the death-in-flight window without flicker.

When you change netcode, add a headless integration check rather than relying on eyeballing.

---

## Outstanding / future work

- ~~Single-player AI campaign~~ — **built** per [`CAMPAIGN_SPEC.md`](./CAMPAIGN_SPEC.md):
  `ai.py` + `campaign.py` + `personas.py` + `test_ai.py`, additive campaign screens in
  `ui.py`. Multiplayer untouched. Bot-vs-bot duels confirm the ladder is monotonic (each
  stage beats the one below it). Stage 5's minimax keeps a ~35 ms/decision budget via
  iterative deepening (2→4→6 plies; depth 4 completes even on an open board) and its
  win/loss terminal score must dominate the territory eval (see `_WIN` comment in ai.py).
- **Bigger arena on wide terminals** — `WIDTH` is fixed at 38 to fit 80 cols at double-width;
  could auto-size to the host's terminal (store width/height in the game row, which already
  exists) so a 120-col terminal gets a wider arena. All clients must agree on the dimensions.
- **Schema cleanup** — remove legacy `games.frame` / `players.pendingDir` if desired.
- **Possible feel tweak** (noted but not done): during the winner's optimistic post-decision
  glide, the winner keeps publishing, so the loser watches it drive a bit past the decision
  point. Intentional (consistent shared view); could be changed to stop the winner visually
  while keeping it responsive.

---

## Quick orientation for your first change

1. Read `tron.py:run()` — it's the whole game loop (input → seed → host referee → own-cycle
   sim → render), ~200 lines and well-commented.
2. The two netcode hotspots are `_step_me` (own cycle, with `mortal`) and `_smooth_other`
   (opponent interpolation, per-cell clock).
3. Make changes in the modules, run `test_game.py`, then `build_play.py`, then play-test in
   two terminals.
