# Player data backfill

## Database location (read first)

The application database is PostgreSQL. See [POSTGRES.md](POSTGRES.md) for how to start it,
apply migrations (`uv run alembic upgrade head`) and why it never lives under OneDrive.
Verify before any backfill:

- The backfill prints the resolved database URL (without the password) on startup.
- It exits with code 2 if the database has not been migrated to the current revision.
- The server and the backfill both read `DATABASE_URL` (the backfill also accepts `--db-url`,
  which must be a PostgreSQL URL).

History: before the PostgreSQL migration the live database was a SQLite file under
`%LOCALAPPDATA%/nfl-live`, kept outside OneDrive so its WAL files were not synced. That file
remains as the pre-migration backup. The "refuse a SQLite file under OneDrive" check in
`src/ingest/backfill.py` now only applies to that legacy SQLite file.

## Running the backfill

```
uv run python -m src.ingest.backfill --sport nba --seasons 5
uv run python -m src.ingest.backfill --sport nfl --seasons 5
uv run python -m src.ingest.backfill --sport nba --limit 25      # smoke run
uv run python -m src.ingest.backfill --sport nba --retry-failed  # only previously failed ids
uv run python -m src.ingest.backfill --sport nba --force --game ESPN_EVENT_ID
uv run python -m src.ingest.backfill --sport nfl --season 2024   # single ESPN season year
```

- Seasons are processed current first, then back. Preseason, regular season and playoffs are
  included; NBA play-in and the NFL Pro Bowl are not.
- Expected duration: about 2 hours for NFL + NBA at ~1 request/second. Preseason adds about
  700 requests (roughly 12 more minutes).
- Resumable: each game is committed independently, so Ctrl-C is safe ("Interrupted - safe to
  re-run", exit 130). Re-running skips already-ingested games.
- Safe to run alongside the server (PostgreSQL handles concurrent writers). The two are separate processes and are not
  rate-coordinated (worst case ~2 req/s combined).
- In-progress games of the current season are stored as stubs and picked up by the live job.

## Failures

A failing game is logged to `backfill_failures.json` (override with `--failures-file`) as
`{sport, season, id, error}`, merged without overwriting, and skipped. The end-of-run summary
lists anything still missing. `--retry-failed` retries only those ids and removes the ones
that succeed.

## Rosters/status

After the backfill, run one full sweep per sport so rookies and players with 0 games get loaded:

```
uv run python -m src.ingest.rosters --sport nfl
uv run python -m src.ingest.rosters --sport nba
```

Each sweep also fetches player bios (one request per player, max 50 per team, skipped if fetched
in the last 30 days), so the first run takes ~10 min for NBA and ~30 min for NFL; progress is
printed per team. Add `--no-bios` for a roster/status-only sweep (~1 request per team).

## MLB

```
uv run python -m src.ingest.backfill --sport mlb --seasons 5     # full backfill
uv run python -m src.ingest.backfill --sport mlb --limit 25      # smoke run
uv run python -m src.ingest.rosters --sport mlb                  # roster sweep (add --no-bios to skip bios)
```

- Seasons are calendar years. ESPN event types are walked in the order 2 (regular), 3 (postseason),
  1 (spring training), so a `--limit` smoke run ingests real pickable games first.
- Volume: about 15k fetches (~2.5k regular + ~470 spring + ~45 postseason per season, x5 seasons),
  roughly 4 hours at 1 request/second. Resumable; safe to run while the server is up.
- The MLB columns are part of the Alembic baseline; run `uv run alembic upgrade head` first
  (see "Database location" above). There is no automatic schema change on startup.
- Only STATUS_FINAL games are ingested; suspended games stay not-final (and `games.was_suspended`
  is set sticky) until they resume and finish. Non-club events (All-Star) are stored as `excluded`.
- Live jobs skip MLB discovery in Dec-Feb.
