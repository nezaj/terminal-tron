"""InstantDB glue for Terminal Tron.

Writes go through the sync `Instant` client. Live reads come from a background
thread running `AsyncInstant.subscribe_query`, which keeps a thread-safe snapshot
of the game (and its players) for the render loop to poll.
"""

from __future__ import annotations

import asyncio
import random
import threading
import time

from dotenv import load_dotenv
from instantdb import AsyncInstant, Instant, id

from game import HEIGHT, MAX_PLAYERS, WIDTH

load_dotenv()  # populate INSTANT_APP_ID / INSTANT_APP_ADMIN_TOKEN from .env

# Unambiguous code alphabet (no O/0/I/1).
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def now_ms() -> int:
    return int(time.time() * 1000)


def make_db() -> Instant:
    return Instant()  # reads INSTANT_APP_ID / INSTANT_APP_ADMIN_TOKEN from env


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
        db = AsyncInstant()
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
