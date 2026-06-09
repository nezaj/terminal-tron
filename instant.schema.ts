// Docs: https://www.instantdb.com/docs/modeling-data

import { i } from "@instantdb/core";

const _schema = i.schema({
  entities: {
    $files: i.entity({
      path: i.string().unique().indexed(),
      url: i.string(),
    }),
    $users: i.entity({
      email: i.string().unique().indexed().optional(),
    }),
    games: i.entity({
      code: i.string().unique().indexed(), // 4-char join code, e.g. "K7Q2"
      status: i.string().indexed(), // "lobby"|"countdown"|"playing"|"finished"
      width: i.number(),
      height: i.number(),
      tick: i.number(),
      hostId: i.string(), // player id of the host
      winnerName: i.string().optional(), // round winner's name
      winnerId: i.string().optional(), // player id of the round winner ("" = draw)
      scores: i.json().optional(), // match tally: { [playerId]: roundWins }, host-written
      matchOver: i.boolean().optional(), // true once a rider reaches MATCH_WINS
      frame: i.json().optional(), // (legacy, unused) host-composed render snapshot
      tickMs: i.number().optional(), // host-controlled tick interval (speed dial)
      createdAt: i.number().indexed(),
      startsAt: i.number().optional(), // countdown target (epoch ms)
    }),
    players: i.entity({
      name: i.string(),
      colorIdx: i.number(),
      x: i.number(), // each player publishes its OWN cycle state
      y: i.number(),
      dir: i.string(), // committed dir: up|down|left|right
      pendingDir: i.string().optional(), // (legacy, unused)
      alive: i.boolean(),
      trail: i.json().optional(), // own trail (encoded cells), self-published
      joinedAt: i.number().indexed(),
    }),
  },
  links: {
    gamePlayers: {
      forward: { on: "players", has: "one", label: "game" },
      reverse: { on: "games", has: "many", label: "players" },
    },
  },
  rooms: {},
});

type _AppSchema = typeof _schema;
interface AppSchema extends _AppSchema {}
const schema: AppSchema = _schema;

export type { AppSchema };
export default schema;
