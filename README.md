# Terminal Tron 🏍️

Tron light-cycles in the terminal: a **single-player campaign** against five CPU
rivals, and **multiplayer** synced in real time with InstantDB — get a code, share
it, and try to outlast your friends. See [SPEC.md](./SPEC.md) and
[CAMPAIGN_SPEC.md](./CAMPAIGN_SPEC.md) for the designs.

## Play

```bash
uv sync           # install deps
uv run python tron.py
```

A menu offers **(s)ingle-player** — the campaign — or **(m)ultiplayer**.

### Single-player campaign

- Five rivals of climbing skill (Sparky → Vector → Circuit → Reaper → MCP), each
  with its own personality, portrait, and trash talk.
- **First to 3 points** takes a stage; lose a stage and the whole run resets.
- Beat all five for the victory tally (later stages weigh more).
- Fully local — no InstantDB, no `.env` needed. Jump straight in with
  `uv run python campaign.py`.

### Multiplayer (1v1)

- **Create** a game — it appears in the games list for others to find.
- A challenger picks **(j)oin** and chooses your game from the **list** (no codes).
- Host presses **Enter** to start once the challenger is in (matches are 2-player).
- Steer with **arrow keys** or **WASD**. Don't hit walls, trails, or yourself.
- Last rider alive wins the **round**; a **match is first to 3 round wins**. Rounds
  auto-advance (result → countdown → next round) and the running tally shows in the
  roster. A draw round scores nobody and replays.
- When the match is decided, the host presses **R** for a new match.
- Press **Q** any time to leave (the host leaving ends the game and clears it from the
  list).

Set `TRON_ASCII=1` if your terminal doesn't render block/unicode glyphs.
Needs a terminal at least **80×24** (cells render 2 chars wide so they look
square); arrows/WASD to steer.

## Run from a gist (single file)

`play.py` is a self-contained build of the whole game with credentials inlined
and [PEP 723](https://peps.python.org/pep-0723/) deps, so it runs from a URL with
zero setup — just like [instant-pong](https://github.com/stopachka/instant-pong):

```bash
uv run https://gist.githubusercontent.com/<you>/<id>/raw/play.py
```

⚠️ The admin token baked into `play.py` bypasses all permissions — anyone with the
file has full access to that Instant app. **Use a throwaway app** for anything
public, or override at runtime with `INSTANT_APP_ID` / `INSTANT_APP_ADMIN_TOKEN`.

The modular files below (`game.py`, `netdb.py`, `ui.py`, `ai.py`, `personas.py`,
`campaign.py`, `tron.py`) are the **canonical** source you develop and test
against; `play.py` is the shareable single-file bundle (both modes included),
re-synced from those modules whenever you ship a new gist.

## How it works

- `game.py` — pure simulation primitives (movement, collision, spawns). Unit-tested.
- `netdb.py` — InstantDB reads (a `subscribe_query` thread) + off-thread writers.
- `ui.py` — curses arena, lobby, countdown, and win screens.
- `tron.py` — the **symmetric** game loop: every player simulates and publishes only
  its *own* cycle, and renders its own cycle from that local sim (instant, stable)
  while drawing everyone else from what they published. The host is just one more
  player that also referees the lobby/countdown/winner. See [SPEC.md](./SPEC.md).
- `ai.py` / `personas.py` / `campaign.py` — the single-player campaign: the 5-bot
  AI ladder (flood-fill → Voronoi → minimax), the rivals' voices/portraits, and the
  stage/score state machine. Fully local.
- `play.py` — **generated** single-file bundle (don't hand-edit). `build_play.py`
  produces it from the modules above.

The Python SDK is admin-only, so all clients share the app credentials in `.env`
(trusted players). Each player owns its own cycle, so your steering is always
stable; you see other players a touch behind (one network hop), but never wrong.

## Develop

Edit the modular files (`game.py` / `netdb.py` / `ui.py` / `ai.py` / `personas.py` /
`campaign.py` / `tron.py`) — they are canonical. `play.py` is a build artifact;
regenerate it after changes.

```bash
uv run python tron.py             # play locally (dev)
uv run python test_game.py        # simulation unit tests
uv run python test_ai.py          # campaign-AI unit tests
uv run python build_play.py       # regenerate play.py from the modules
npx instant-cli push schema --yes # after editing instant.schema.ts
```

Tune the grid and player cap at the top of `game.py`. (`build_play.py` inlines the
`.env` credentials into `play.py` — re-run it before sharing a gist so the bundle
stays in sync with the modules.)
