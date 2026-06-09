# Terminal Tron — Design Spec

> ⚠️ **Reconstruction note.** The original `SPEC.md` was lost when the project
> directory was deleted, and (unlike the other files) its contents were not in the
> rebuild's working context, so it could not be restored verbatim. This is a
> placeholder. The authoritative design/architecture write-up survived in full in
> [`HANDOFF.md`](./HANDOFF.md) — read that for the real detail. If you have the
> original `SPEC.md` in a backup, restore it over this file.

## What the design covers (see HANDOFF.md for the full text)

- **Symmetric client-authoritative netcode.** Every player simulates and publishes
  only its own cycle, renders its own cycle from a local sim (instant, stable) and
  everyone else by interpolating along their published trail (never extrapolating).
  The host is one more player that also referees the lobby/countdown/winner.
  See HANDOFF.md → "Architecture: symmetric client-authoritative" and the
  "Netcode journey" of rejected approaches (host-authoritative streaming, opponent
  prediction) and *why* they were rejected.
- **Rendering specifics** — double-width cells, the `_smooth_other` elastic jitter
  buffer, optimistic local view + result reveal, anti-flicker, start sync, dirty
  rendering. See HANDOFF.md → "Rendering specifics".
- **Data model** — the `games` / `players` entities and who writes what.
  See HANDOFF.md → "Data model".
- **Invariants** — the five rules you must not break. See HANDOFF.md → "Invariants".

## Single-player campaign

The campaign mode is specified separately and in full in
[`CAMPAIGN_SPEC.md`](./CAMPAIGN_SPEC.md).
