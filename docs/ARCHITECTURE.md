# Architecture

Sports Live is a React single-page app talks to one FastAPI service. The service reads live data from sports
providers, stores what it needs in PostgreSQL, and runs background jobs in the same process.

```
┌──────────────── Browser ────────────────┐
│ React 18 + TypeScript (Vite)            │
│  React Query: server state, polling     │
│  Zustand: sport, auth status, bet slip  │
│  EventSource: live scoreboard and games │
└───────┬───────────────────────▲─────────┘
        │ JSON over HTTPS        │ SSE
        │ (cookie auth)          │
┌───────▼───────────────────────┴─────────┐
│ FastAPI (main.py + src/api/*)           │
│  /games  /nba/games  /mlb/games         │  per-sport routes share helpers
│  /players /teams /analytics /admin      │
│  /auth (OAuth: Google, GitHub, Discord) │
│                                         │
│ APScheduler (in-process)                │
│  settlement · odds/props refresh ·      │
│  roster/status · provider job runner    │
└───────┬─────────────────────▲───────────┘
        │ SQLAlchemy           │ httpx (retry, circuit breaker, stale cache)
┌───────▼──────────┐   ┌──────┴──────────────────────────────────┐
│ PostgreSQL       │   │ ESPN · The Odds API · nflverse ·          │
│ Alembic-managed  │   │ Sportradar (optional, trial-gated)        │
└──────────────────┘   └───────────────────────────────────────────┘
```

## Frontend (`frontend/src`)

See the [Visualization engine README](../frontend/src/viz/README.md) for the SVG viz engine (surfaces, primitives, plots, presets).

| Area | Notes |
|---|---|
| `config/sports.ts` | Sport registry (NFL, NBA, MLB): API prefix, period labels, overtime style, pick rules, and `gamePath()` for shareable URLs |
| `api/`, `hooks/` | Typed axios client (`withCredentials`) and React Query hooks. Live games use SSE with a polling fallback (`useLiveStream`) |
| `pages/` | Scores, game detail (state-adaptive Preview / Live / Recap / Box tabs), player, team, Picks, My Stats, Admin, Sportradar preview. Heavy pages are code-split (`routes/lazyPages.ts`) |
| `store/` | Zustand: selected sport, auth status, bet slip (single-game binding, leg cap, duplicate guard) |
| `components/auth` | `RequireAuth` / `RequireRole` route guards. The server enforces the same rules |

Routes are sport-qualified where the id alone is ambiguous: `/games/:sport/:id`,
`/players/:sport/:espnId`, `/teams/:sport/:teamId`.

## Backend (`src/`)

| Package | Responsibility |
|---|---|
| `data/` | ESPN scoreboard, summary and box-score parsing per sport; odds mapping; team form |
| `core/` | Auth tokens and session cookie, roles, prediction and parlay resolution, SGP payout and settlement, SSE streams, resilience (retry, circuit breaker, stale-value cache) |
| `ingest/` | Rate-limited ESPN ingest client, idempotent per-game ingest, resumable backfill CLI, roster refresh |
| `providers/` | Provider adapters (ESPN, The Odds API, nflverse, Sportradar) behind one capability registry |
| `jobs/` | Database-backed job queue (`SKIP LOCKED` claims, leases, retries, request budgets) and scheduler leadership (DB lease plus advisory locks) |
| `linking/` | Cross-provider identity matching for players and teams, with an admin review queue for conflicts |
| `nflverse/`, `analytics/` | nflverse import and rollups; NFL advanced metrics, team tendencies, and the metric catalog behind the Advanced tabs |
| `settlement/` | Mismatch detection between provider results and settled picks |
| `sportradar/` | Optional trial integration, preview access gate, and a purge command for trial-data deadlines |
| `api/` | Routers for players, teams, analytics, admin, and Sportradar preview |

### Picks and settlement

Users stake virtual "Betting Points", not money. Pick types:

- **Straight picks:** moneyline, spread, total. Locked at game start.
- **Same-game parlays (SGP):** player-prop legs with Power and Flex payout tables.
- **Game parlays:** straight legs across games at one stake.
- **Live picks:** in-game picks against live odds.

Scheduled jobs settle finished games idempotently. They handle pushes, voided legs, postponed or
suspended games, and MLB tie and spring-training rules. A box-score gate and settle buffer keep
legs from resolving on incomplete stats.

### Authentication

OAuth sign-in through Authlib. The API sets an `httpOnly`, `SameSite=Lax` session cookie with a
sliding reissue, rejects cookie-carrying writes from unlisted origins, and refuses unsafe production
settings at startup (wildcard CORS, localhost origins, weak secrets). Roles (`admin`, `analyst`) are
stored server-side, and the Sportradar preview has its own access gate. Admins are bootstrapped only from provider-verified emails.

### Database

PostgreSQL through SQLAlchemy 2, with schema changes in Alembic revisions (`alembic/`). Tests create
disposable databases (see [POSTGRES.md](POSTGRES.md)). Older SQLite installations need the copy and
cutover steps in [POSTGRES_CUTOVER.md](POSTGRES_CUTOVER.md).

## Deployment shape

Static SPA on Vercel, one persistent FastAPI process (API, SSE and scheduler together) on Railway,
and managed PostgreSQL. The public demo uses separate free subdomains, so the session cookie cannot
cross sites. A deploy-time demo flag (`VITE_PUBLIC_DEMO=true`) hides sign-in, picks, Lab and admin
in the deployed frontend; local development is unchanged. A custom shared parent domain would be
needed for sign-in to work in production. See [DEPLOYMENT.md](DEPLOYMENT.md).

## Implemented

| Area | Status |
|---|---|
| NFL, NBA, MLB scores, game pages, box scores, play-by-play, news | Implemented |
| Player and team pages with stored game logs, seasons, splits, search | Implemented |
| Straight picks, SGPs, game parlays, live picks, automated settlement, My Stats | Implemented (local only; not on the public demo) |
| OAuth sign-in, roles, admin tools for providers, identity links, settlement mismatches | Implemented (local only; not on the public demo) |
| nflverse NFL analytics and advanced NBA analytics | Implemented |
| Analytics Lab (point-in-time features, baselines, walk-forward evaluation) | Implemented (local only; not on the public demo) |
| Provider job queue with resumable imports and request budgets; optional Sportradar preview | Implemented |
