# PostgreSQL developer guide

The application runs only on PostgreSQL. Alembic owns the schema, the app
refuses to start on a database that is not at the latest revision, and the
pre-migration SQLite file is kept as a backup. This guide is the single place
to learn how to start the database, change it, test against it, and reason about
what happens when several things touch it at once.

## Quick start

Docker Desktop must be installed with its engine running. In your local `.env`,
set `POSTGRES_PASSWORD` to an alphanumeric secret (generate one with
`uv run python -c "import secrets; print(secrets.token_hex(16))"`). Set
`NFL_LIVE_TEST_ADMIN_URL` using the example below, replacing the placeholder:

```text
NFL_LIVE_TEST_ADMIN_URL=postgresql+psycopg2://nfl_live:<password>@127.0.0.1:5432/postgres
```

Keep the existing live SQLite `DATABASE_URL` until the data copy is verified.
Keep passwords in the ignored `.env` only. Docs and examples use placeholders.

```sh
docker compose up -d db
docker compose ps
docker compose exec -T db pg_isready -U nfl_live -d nfl_live
uv run alembic upgrade head
```

## Daily commands

| Task | Command |
| --- | --- |
| Start the database | `docker compose up -d db` |
| Stop it (data stays in the volume) | `docker compose down` |
| Check it is ready | `docker compose exec -T db pg_isready -U nfl_live -d nfl_live` |
| Apply reviewed migrations | `uv run alembic upgrade head` |
| Run the backend tests | `uv run python -m pytest` |
| Run the app | `uv run python -m uvicorn main:app --reload` |

Never run `docker compose down -v` or remove the `nfl_live_pg` volume to fix a
startup problem: the volume holds the database files.

If a relocated Windows environment has stale console launchers, use
`uv run --no-sync python -m alembic ...` and `uv run --no-sync python -m pytest ...`.

## How the app connects

- `DATABASE_URL` (from `.env` or the process environment) selects the database.
  It must be a `postgresql+psycopg2://` URL; a SQLite URL raises a clear error
  that points at the cutover runbook.
- `src/core/db_engine.py: create_db_engine` is the only place an engine is built.
  `src/core/database.py` wraps it in `engine`, `SessionLocal`, `init_db()` and
  `get_db()`; nothing else lives there.
- **Pool.** A connection pool reuses expensive server connections instead of
  opening one per request. Each app process keeps 10 reusable connections and
  may open up to 10 more during bursts (20 total). `pool_timeout=30` makes a
  request fail after 30 seconds of waiting rather than hang forever when all 20
  are busy. `pool_pre_ping` tests a connection before use and `pool_recycle=1800`
  retires old ones. Size this against PostgreSQL's total connection budget (100
  by default), counting every app or worker process and the scheduler's held
  advisory-lock connections.
- **Session settings** applied to every connection: `timezone=UTC` (so naive
  timestamps keep the meaning they had under SQLite), `lock_timeout=10s` (a
  statement waiting on another transaction's lock fails instead of waiting
  forever) and `idle_in_transaction_session_timeout=60s` (a transaction left
  open by a bug is ended by the server).
- **When the database is down.** `init_db()` runs at import time in `main.py`,
  so the app does not start and prints the connection error. If the database
  goes away while the app is running, requests that need it return server
  errors and scheduled jobs skip their tick (they fail closed). `pool_pre_ping`
  discards dead connections, so service resumes by itself once the database is
  back; no restart is needed.

## Migrations

Apply reviewed revisions manually before starting the application:

```powershell
uv run python -m alembic upgrade head
```

The app's `init_db()` compares the recorded revision with the code's Alembic
head. It never creates tables, runs migrations, or repairs data during startup.
An empty or outdated database raises `SchemaNotAtHead` with the migration
command. The hand-written SQLite `ALTER TABLE` migration code has been deleted.

The chain's base is revision `0001_baseline`. The first new revision names it as
its `down_revision`; each later one names its predecessor. Never edit an applied
revision. The step-by-step recipe for adding a column or table (Phases 14 and 15
start there) is in [alembic/README.md](../alembic/README.md).

Admin, backfill, and roster CLIs accept only a PostgreSQL `--db-url`, apply the
same revision check, and return 2 for an unmigrated database. They create no
tables. Return 0 means success; admin returns 1 for purge failure, 2 for invalid
input/refused actions, and 3 for last-admin protection. Backfill returns 130 when
interrupted and can be resumed. Database credentials are never printed.

## Concurrency explained

Several things can touch the database at once: web requests, the background
scheduler, the provider job queue and one-off CLIs. The design stays simple by
using a few PostgreSQL features and keeping every transaction short.

- **Transactions are all-or-nothing.** A transaction groups statements so either
  all of them take effect (`COMMIT`) or none do (`ROLLBACK`). PostgreSQL also
  applies this to schema changes, so a failed migration leaves no half schema.
- **Keep transactions short.** An open transaction can hold locks and a pooled
  connection. Code therefore commits before any network call (an ESPN or odds
  fetch can take seconds) and never holds a transaction while a job runs.
- **READ COMMITTED** (the PostgreSQL default and what we use) means each
  statement sees only data committed before that statement began. Two requests
  never see each other's half-finished work.
- **Row locks.** An `UPDATE` or `SELECT ... FOR UPDATE` locks the rows it
  touches until the transaction ends. A second writer to the same row waits
  (up to `lock_timeout`), then continues with the committed result.
- **Why the job claim uses `FOR UPDATE SKIP LOCKED`.** The provider job queue
  has several workers asking "give me the next due job". With plain row locks
  they would all line up on the same top row. `SKIP LOCKED` tells PostgreSQL to
  skip rows another worker has already locked and take the next one, so each
  job goes to exactly one worker and nobody waits. The claim runs in one short
  transaction that marks the row `running` and commits at once
  (`src/jobs/runner.py: claim_next`).
- **What an advisory lock is, and why scheduled jobs use one.** An advisory lock
  is a lock on a number you choose, not on a table row; PostgreSQL only tracks
  who holds it. Each interval job hashes its id to a number and tries
  `pg_try_advisory_lock` (non-blocking). If another process already holds it the
  job is skipped for that tick, so a job never runs twice at once even when
  several app processes (or a paused former leader) are alive. The lock lives
  on one dedicated connection for the job's duration and is released when the
  job ends or the connection dies (`src/jobs/leader.py`).
- **Why not SERIALIZABLE.** SERIALIZABLE isolation makes PostgreSQL abort
  transactions that could conflict, and the application must catch those
  failures and retry. The few places that need mutual exclusion (job claims,
  scheduler jobs, last-admin protection) use targeted locks instead, which is
  simpler and cheaper, so no retry machinery is needed.

## Testing

Postgres must be running. Before test modules import the application, pytest
creates one throwaway `nfl_live_test_*` database for the session, overrides the
process's `DATABASE_URL`, and builds its schema with `alembic upgrade head`.
A broken migration fails setup immediately. The live dotenv URL is unchanged.
The database is dropped at shutdown; a later run sweeps leaked disposable names.
Run only one pytest session at a time, since its startup sweep removes old test
databases. The standalone Alembic tests also create isolated scratch databases
to exercise upgrade/downgrade without damaging the shared test schema.

```sh
uv run python -m pytest
```

New database tests should use the `pg_session` or `pg_db_engine` fixture. Use
`tests._pgdb.session_factory(engine)` when the subject needs independent sessions.
Commit seed data that another connection must see, and close every session and
connection. Never call `Base.metadata.create_all` or a startup schema helper:
Alembic owns the schema. Tests that intentionally verify legacy SQLite backup
tools remain isolated exceptions.

Between tests, committed writes trigger guarded `TRUNCATE ... RESTART IDENTITY
CASCADE`. The name guard runs before any connection or SQL, so a live database
cannot be a cleanup target. Read-only tests avoid cleanup. Full 44-table cleanup
measured above the 25 ms budget, so statement tracking restricts cleanup to
committed write targets and their foreign-key dependants. Unknown write SQL or
an explicit `mark_dirty()` (for direct AUTOCOMMIT writes) falls back to all model
tables. `alembic_version` is retained. Cleanup does not fire the row-level
append-only analytics triggers. Pytest reports the count and mean cleanup time.

Why TRUNCATE instead of a savepoint around each test? The app opens its own
sessions and commits through several connections. Those connections cannot see
uncommitted seed data and their commits escape an outer savepoint. Truncating
the committed rows isolates the whole database, including concurrent workers.
Forgotten ORM sessions are rolled back and closed at teardown; idle transactions
that still hold locks are terminated before cleanup, only inside the guarded
disposable database.

Conversion traps:

- PostgreSQL enforces foreign keys: seed parent rows before their children.
- Function-scoped seeds survive for one test; module seeds are wiped by cleanup.
- Shared helper calls now return the same database. Capture a clean comparison
  result and explicitly reset it before running a recovery scenario.
- Order assertions need `ORDER BY`; PostgreSQL has no SQLite `rowid`.
- Datetime query results are native datetimes; naive UTC values remain naive.
- Match boolean and bounded text column types; SQLite accepted looser values.
- Remove test-specific engine event listeners at teardown. Disposing a shared
  engine's connection pool does not remove its listeners.
- Tables created solely by a test are outside model cleanup; explicitly drop or
  reset them when that test sets up its schema.
- Keep password-bearing CLI URLs inside a helper, outside rewritten `assert`
  expressions, so failed assertions cannot display their argument values.

### Test databases

The admin helper accepts only `nfl_live_test_` followed by 1-40 lowercase letters,
digits or underscores, before opening a connection. CREATE/DROP runs outside
transactions on the `postgres` maintenance database. An admin URL naming the live
database is refused.

`admin_url()` reads `NFL_LIVE_TEST_ADMIN_URL` from the environment first, then the
repository `.env`. Otherwise it derives a URL from `POSTGRES_PASSWORD` and the
optional `NFL_LIVE_PG_PORT` (environment overrides `.env`). It always connects to
`postgres`. No app configuration modules are imported.

`sweep_stale_test_databases(keep=...)` removes only valid disposable names not in
`keep`, and skips any database that has an open connection or was created within
the last hour (session databases are named `nfl_live_test_<unix seconds>_<hex>`).
A second pytest run therefore cannot drop a running session's database; a
crashed run's leftover is removed by the first later run after it has been idle
for an hour.

## Ports and storage

The database listens only on `127.0.0.1`. If port 5432 is already taken, set
`NFL_LIVE_PG_PORT` in `.env` and use that same port in both connection URLs.

Never bind-mount the data directory into OneDrive: syncing partially written
database files risks corruption. The `nfl_live_pg` named Docker volume keeps
files inside Docker's VM. PostgreSQL 17 uses `/var/lib/postgresql/data`; changing
to PostgreSQL 18 also requires changing the mount to `/var/lib/postgresql`.

## Legacy tools

These are kept, marked "LEGACY / SQLite only", and are **not supported on
PostgreSQL**. They exist for inspecting the pre-migration SQLite backup:

- `scripts/backup_nfl_db.py`, `scripts/smoke_sgp_resolution.py` and
  `scripts/verify_tendency_reimport.py`.
- `src/nflverse/reimport_tools.py`: SQLite-file backup and read-only checks;
  not used by the running app. The cutover backup step reuses its
  `backup_database`.
- `check_db_location` in `src/ingest/backfill.py` still refuses a SQLite file
  under OneDrive, since WAL files must not be synced. It does nothing for
  PostgreSQL URLs.

`src/core/pg_copy.py` reads the SQLite backup once to copy it into PostgreSQL
(see the cutover runbook). Its `copy --replace` TRUNCATEs every table, so it refuses to run unless `--confirm-replace <database name>` equals the target's `current_database()`; never point it at the live database after cutover. `sqlite_where` in `src/models.py` is kept so the
legacy scripts still build their partial indexes.

## Driver note

The driver is `psycopg2-binary`, kept as the approved dependency (decision D-05).
psycopg 3 is a possible later follow-up; adopting it would require an
`APPROVED_LATER` entry in the dependency gate and explicit sign-off. It is not
adopted here.

## Cutover and rollback

Moving the live data from SQLite to PostgreSQL, verifying it, switching
`DATABASE_URL`, and rolling back are covered in
[POSTGRES_CUTOVER.md](POSTGRES_CUTOVER.md). Do not deploy this branch before the
cutover: the application code no longer runs on SQLite.
