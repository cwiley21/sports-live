# Sports Live

A sports dashboard for following NFL, NBA, and MLB games, exploring player and team stats, and making predictions with virtual points. Built with React, TypeScript, and FastAPI.

I started this project to bring the scores, stats, odds, and matchup information I use into one place. It has grown into a full-stack application with background imports, prediction settlement, accounts, an analytics lab, and tools for working with several sports data providers.

## Live demo

[Open the live demo](https://sports-live-rose.vercel.app)

The deployed site shows the public pages only: scores, games, players, teams, and analytics. Sign-in features are not offered there. The frontend and API run on separate free subdomains, and the session cookie cannot cross sites, so sign-in cannot work in that setup. The signed-in features (picks and parlays, bankroll and My Stats, the Analytics Lab, and the admin tools) work when you run the app locally; see [the demo walkthrough](docs/DEMO.md) and [DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Features

- NFL, NBA, and MLB scoreboards, game details, box scores, play-by-play, and scoring summaries.
- Player and team pages with stored game logs, season stats, splits, and NFL analytics from nflverse.
- Game predictions, player props, and parlays with virtual points, pick history, and automated settlement.
- An analytics lab with point-in-time features, predictive baselines, and walk-forward evaluation.
- Provider adapters, identity linking, resumable imports, request budgets, and health monitoring.
- Authentication, roles, and administration tools for provider data and identity conflicts.

Provider features depend on configuration and data coverage. Sportradar includes a restricted preview; its integration does not mean all provider data is publicly displayed.

## Stack and architecture

| Layer | Tools |
| --- | --- |
| Frontend | React 18, TypeScript, Vite, React Query, Zustand, Recharts |
| API | Python 3.12+, FastAPI, Pydantic, HTTPX |
| Storage | SQLAlchemy, PostgreSQL, Alembic |
| Background work | APScheduler and a database-backed provider job queue |
| Game updates | Server-sent events and cached provider requests |
| Data | ESPN, The Odds API, nflverse, optional Sportradar |

The React client calls the FastAPI backend. Provider adapters fetch and normalize data, while background jobs handle imports and refreshes. The database stores identities, game stats, picks, and analytics records. Provider links and provenance keep records traceable to their source.

Some of the engineering work behind the interface:

- **Identity matching:** Crosswalks and review tools connect players and teams across feeds with different IDs and names.
- **Settlement:** Resolution accounts for pushes, voided legs, postponed games, and repeat processing, with dedicated regression tests.
- **Import recovery:** Jobs track progress, leases, retries, and request budgets so interrupted imports can resume.
- **Database migration:** PostgreSQL and reviewed Alembic revisions replace SQLite startup migrations, with disposable databases for testing.

## Local development

Requirements: Python 3.12+, uv, Node.js 22.12+, and Docker with Compose.

Follow [the PostgreSQL guide](docs/POSTGRES.md) and [the Alembic guide](alembic/README.md) for database setup. Changing the connection URL alone does not migrate data from an older SQLite installation; see [the cutover guide](docs/POSTGRES_CUTOVER.md).

Copy `.env.example` to `.env` and configure the database and application settings. For a fresh PostgreSQL installation:

```sh
uv sync
docker compose up -d db
# Configure DATABASE_URL for PostgreSQL before applying migrations.
uv run python -m alembic upgrade head
uv run python -m uvicorn main:app --reload
```

In another terminal:

```sh
cd frontend
npm install
npm run dev
```

See [the frontend environment example](frontend/.env.example) for client configuration. External providers and authentication require the relevant settings and credentials. Optional integrations may need separate services that run locally. Keep local credentials out of version control.

## Verification

```sh
uv run python -m pytest
cd frontend
npm run typecheck                                     # fast type check, no env needed
VITE_API_URL=https://api.example.invalid npm run ci   # typecheck + rewrite check + build
```

PowerShell: `$env:VITE_API_URL='https://api.example.invalid'; npm run ci`

The production build refuses to run unless `VITE_API_URL` is an `https://` origin, so a deploy cannot ship a bundle that calls `localhost`.

The backend has more than 4,500 tests covering authentication, imports, settlement, analytics, and database behavior. Tests create disposable PostgreSQL databases using the guarded configuration in [the PostgreSQL guide](docs/POSTGRES.md).

## Docs

- [Architecture](docs/ARCHITECTURE.md)
- [Deployment](docs/DEPLOYMENT.md)
- [Releasing](docs/RELEASING.md)
- [Demo walkthrough](docs/DEMO.md)
- [Visualization engine README](frontend/src/viz/README.md): surfaces, primitives, plots, presets and known data limits

## Coding-agent assistance

I used coding agents to help plan and implement features, write tests, debug issues, and work through the migration. Agent assistance is part of how this project was built. The code, tests, and development history are available here for review.

## License

Released under the [MIT License](LICENSE).

## Author

Christian Wiley · [GitHub](https://github.com/cwiley21)
