# SQLite to PostgreSQL cutover runbook

This is the step-by-step procedure for moving the live data from the SQLite file
to the PostgreSQL database, switching the app over, and going back if needed.
It was rehearsed end to end on a backup copy of the real data (2026-11-17); the
timings below are measured, not estimated. Day-to-day PostgreSQL usage is in
[POSTGRES.md](POSTGRES.md).

Pre-migration commit (the last commit that runs on SQLite):
`bf38566af04c4032c23aecfab040015ff11eaa82` (`bf38566`). Rollback needs it.

## Overview

The copy tool is `src/core/pg_copy.py` (`uv run python -m src.core.pg_copy ...`).
It never reads the live file directly except for `backup`:

1. `backup` makes a consistent snapshot of the live SQLite file with SQLite's
   backup API (safe even if the app is running), checks it, and stores it under
   `%LOCALAPPDATA%\nfl-live\backups\nfl-live.pre-postgres-<UTC>.db`.
2. `alembic upgrade head` creates the empty PostgreSQL schema.
3. `preflight` reads the backup read-only and checks that it can be copied.
4. `copy` loads every table in one transaction (all or nothing), then runs
   `verify` automatically.
5. `apply-repairs` applies the three data repairs that used to run at app
   startup. It is needed only when preflight reports `repairs_needed`.
6. You review the JSON report, switch `.env`, start the app, and smoke test.

`verify` proves the copy: row counts per table, a SHA-256 over every row of every
table on both sides, spot checks (the 20 newest predictions, all users, 50 random
player game rows) and a check that each auto-increment sequence is ahead of its
largest id.

### What can go wrong

| Risk | What protects you |
| --- | --- |
| The app writes to SQLite while you copy | Stop everything first (Preconditions). The copy reads a snapshot, so rows written after the backup are not copied. |
| A table cannot be copied (NUL character in text, number larger than 32 bits, missing column) | `preflight` names the table and column and stops with exit code 2. Nothing is written. |
| The copy fails halfway | It is one transaction, so PostgreSQL is left empty, not half full. |
| The copy is wrong | `verify` stops with exit code 3 and names the first differing table, key and column. Do not switch `.env`. |
| Disk fills up | Free space of at least twice the SQLite file size is needed on the drive holding `%LOCALAPPDATA%`. |
| Docker is not running | Start Docker Desktop, then `docker compose up -d db`. |

## Preconditions

- [ ] Docker Desktop is running and `docker compose ps` shows `db` as `healthy`.
- [ ] Free disk space on the `%LOCALAPPDATA%` drive is at least 2x the live file
      (about 1.4 GB now; the file is 668 MB). `backup` also refuses to run when
      space is short.
- [ ] Nothing that uses the database is running: no `uvicorn`/`uv run` terminal,
      no scheduler, no ingest, backfill or admin CLI, no Jupyter or editor that
      opens the file.
- [ ] Windows Task Scheduler has no `nfl-live` task that could start the app
      while you work. Open Task Scheduler, look for `nfl-live` entries, and
      disable them for now. (Re-enable them afterwards.)
- [ ] `.env` has `POSTGRES_PASSWORD` set and the live `DATABASE_URL` still points
      at SQLite (it is only switched in step 9).
- [ ] You have about 25 minutes without the app (see Timings).

## Steps

Commands are PowerShell, run from the repository root. Replace
`<live postgres URL>` with
`postgresql+psycopg2://nfl_live:<password>@127.0.0.1:5432/nfl_live`, using the
`POSTGRES_PASSWORD` from your `.env` (and `NFL_LIVE_PG_PORT` if you changed the
port). The tool masks the password in everything it prints and writes. Do not
paste the password into notes, tickets or chat.

### 1. Stop the app and every process that uses the database

Stop uvicorn, the scheduler and any CLI. Then confirm that nothing is a writer:

```powershell
Get-CimInstance Win32_Process |
  Where-Object { $_.CommandLine -match 'nfl-live' -and $_.Name -match 'python|uvicorn' } |
  Select-Object ProcessId, CommandLine
```

This must print nothing. Then check that the write-ahead log is quiet for ten
seconds (these commands only read file metadata and never open the database):

```powershell
$d = "$env:LOCALAPPDATA\nfl-live"
Get-Item "$d\nfl-live.db","$d\nfl-live.db-wal" -ErrorAction SilentlyContinue |
  Select-Object Name, Length, LastWriteTime
Start-Sleep 10
Get-Item "$d\nfl-live.db","$d\nfl-live.db-wal" -ErrorAction SilentlyContinue |
  Select-Object Name, Length, LastWriteTime
```

The two listings must be identical. Note the size and time of `nfl-live.db`; you
will compare them at the end (the file must not change because of the copy).

> **About `-wal` and `-shm` files.** Opening a SQLite database in WAL mode, even
> for reading, creates (or keeps) `nfl-live.db-wal` and `nfl-live.db-shm` beside
> it. After `backup` you will see a 0-byte `-wal` and a 32 KB `-shm` appear. That
> is normal and harmless: the main `nfl-live.db` file's size and modification
> time did not change in the rehearsal. Only a *growing* or *recently modified*
> `-wal` before the backup means something is still writing.

### 2. Fresh backup (the only command that touches the live file)

```powershell
uv run python -m src.core.pg_copy backup --source "$env:LOCALAPPDATA\nfl-live\nfl-live.db"
```

It prints the backup path, its size and the table counts. Write the path down
and use it as `<BACKUP>` below. Never pass the live path to any other
subcommand: `preflight`, `copy`, `verify` and `apply-repairs` take the backup.

### 3. Create the schema in PostgreSQL

```powershell
$env:DATABASE_URL = "<live postgres URL>"
uv run python -m alembic upgrade head
Remove-Item Env:DATABASE_URL
```

The target database must be empty apart from the schema. If the stale-launcher
problem from POSTGRES.md bites, use `uv run --no-sync python -m alembic ...`.

### 4. Preflight

```powershell
uv run python -m src.core.pg_copy preflight --source "<BACKUP>" --target "<live postgres URL>" --report reports\cutover-preflight.json
```

Expected: `preflight: OK`, exit code 0. If it prints errors it names the
`table.column` and the first row; stop and ask for help (a fix is either a tool
change or a decision about your data). Warnings include `repairs_needed` (see
step 6).

### 5. Copy (includes verify)

```powershell
uv run python -m src.core.pg_copy copy --source "<BACKUP>" --target "<live postgres URL>" --report reports\cutover-copy-report.json
```

Expected: one `OK` line per table (44), then `verify: OK` and exit code 0.
Exit code 3 means verify found a difference: do **not** switch `.env`; keep the
report and ask for help. To retry on the same, still unused database, add
`--replace --confirm-replace <target database name>` (it truncates the target first; the confirmation must equal the target's database name or the copy refuses to start). Never use `--replace` after the app
has started writing to PostgreSQL.

### 6. Apply repairs (only if preflight said `repairs_needed`)

The three one-time repairs (create missing sign-in identity rows, delete legacy
non-`all` bankroll rows, mark stale nflverse downloads for re-import) used to run
when the app started. They now run once, here:

```powershell
uv run python -m src.core.pg_copy apply-repairs --source "<BACKUP>" --target "<live postgres URL>"
```

It verifies first (refuses with exit code 3 if the copy is not correct), runs in
one transaction, and can safely be run twice. In the rehearsal preflight reported
status `clean` (0 identities missing, 0 legacy bankroll rows, 0 stale nflverse
assets), so this step was skipped. Re-check on the day: the data can change.

### 7. Review the report

Open `reports\cutover-copy-report.json`. Check `"ok": true`, every table
`"match": true`, `sequences` all `"ok": true`, and `spot` all `"ok": true`. The
report contains counts and digests only; values from `users` and `auth_sessions`
are redacted. The counts should be close to what the backup step printed (for
example predictions and users).

### 8. Check that the live file is unchanged

Repeat the size and time listing for `nfl-live.db` from step 1. They must be the
same (the `-wal`/`-shm` sidecars may now exist, see the note above).

### 9. Switch `.env`

Edit `.env` (do not commit it):

- Replace the `DATABASE_URL=sqlite:///...` line with
  `DATABASE_URL=postgresql+psycopg2://nfl_live:<password>@127.0.0.1:5432/nfl_live`.
- Keep the old line right above it, commented, so rollback is a one-line edit:
  `# ROLLBACK_SQLITE_DATABASE_URL=sqlite:///C:/Users/<you>/AppData/Local/nfl-live/nfl-live.db`
  (a path only, no password).

### 10. Start the app and smoke test

```powershell
uv run python -m uvicorn main:app --reload
```

The app must boot (the schema head check passes). Then work through the
**Smoke** checklist:

- [ ] `GET /health` returns `healthy`.
- [ ] Sign in (or use the dev bypass user) and the frontend loads games and odds.
- [ ] Your existing predictions and bankroll look right.
- [ ] Player search and a player page work (for example search "mahomes").
- [ ] Place a test prediction, check it appears, then void or delete it if the
      app allows. Do not leave test rows behind.
- [ ] Trigger a provider job or data refresh while you keep browsing.
- [ ] Watch the uvicorn log for `deadlock`, `lock timeout`, `could not obtain
      lock`, `database is locked`, `FATAL`, `StringDataRightTruncation`, and
      connection pool timeouts. None should appear.
- [ ] Optional: `docker compose exec -T db psql -U nfl_live -d nfl_live -tAc "SELECT count(*) FROM pg_stat_activity WHERE datname='nfl_live'"`
      stays well under the pool budget (20 connections per app process).

### 11. Re-enable Task Scheduler entries

Re-enable any `nfl-live` task you disabled in the preconditions.

### 12. Keep the files

This runbook never deletes the live `nfl-live.db` or the backup. After about a
week of stable use you may archive the SQLite files (move them somewhere safe;
do not delete the only copy).

## Timings (rehearsal on 2026-11-17, 668 MB file, 1,935,990 rows, 44 tables)

| Step | Measured |
| --- | --- |
| `backup` (668,008,448 bytes) | 95 s |
| `alembic upgrade head` (empty database) | 3 s |
| `preflight` (stand-alone) | 133 s |
| `copy`, data load in one transaction | 427 s (455 s on the `--replace` re-run) |
| `copy` total command (its own preflight + load + verify) | 787 s (782 s on the re-run) |
| `verify` (derived: total minus preflight minus load) | about 190 to 230 s |
| `apply-repairs` | not needed (preflight `clean`) |
| App boot against the copied database (`import main`) | 5 s |
| **Total downtime estimate** | **about 20 minutes** (backup 2, alembic under 1, preflight 2, copy 13, review and switch 3) |

Plan for 25 minutes. Most of the time is hashing and loading `player_game_stats`
(685,018 rows), `nflverse_plays` (508,076) and `nflverse_player_stats` (217,562).

### Rehearsal row counts (all 44 tables matched in count and SHA-256)

| Table | Rows | Table | Rows |
| --- | ---: | --- | ---: |
| `analytics_values` | 64,710 | `player_prop_history` | 210 |
| `auth_sessions` | 4 | `player_props` | 2,008 |
| `betting_bankroll` | 5 | `player_status` | 12,905 |
| `canonical_entities` | 0 | `players` | 12,905 |
| `game_cache` | 0 | `predictions` | 8 |
| `game_odds` | 3 | `provider_budget_ledger` | 3 |
| `game_odds_history` | 0 | `provider_health` | 14 |
| `games` | 22,139 | `provider_health_events` | 231 |
| `leaderboard_entries` | 0 | `provider_id_links` | 6,612 |
| `llm_advice_cache` | 0 | `provider_jobs` | 90 |
| `nflverse_assets` | 29 | `provider_link_events` | 6,681 |
| `nflverse_ftn_plays` | 208,341 | `role_audit` | 1 |
| `nflverse_games` | 7,548 | `scheduler_leases` | 0 |
| `nflverse_ngs` | 28,119 | `settlement_mismatch_events` | 0 |
| `nflverse_player_game` | 75,006 | `settlement_mismatches` | 0 |
| `nflverse_player_stats` | 217,562 | `sgp_picks` | 5 |
| `nflverse_players` | 24,867 | `team_game_stats` | 41,289 |
| `nflverse_plays` | 508,076 | `user_identities` | 2 |
| `nflverse_stage` | 0 | `user_pinned_metrics` | 0 |
| `nflverse_team_game` | 11,588 | `user_predictions` | 8 |
| `parlay_legs` | 0 | `user_roles` | 1 |
| `player_game_stats` | 685,018 | `users` | 2 |
| **Total (44 tables)** | **1,935,990** | | |

The rehearsal also confirmed idempotence: a second `copy --replace --confirm-replace <database>` into the same
database converged to byte-identical digests for all 44 tables, and the app
imported and served `/health`, `/auth/providers` and `/players/search` against the
copied database with no `deadlock`, `lock timeout`, `FATAL` or pool errors in the
log.

### What the rehearsal found

The first rehearsal verify failed on `predictions.wager_amount` (8 rows): SQLite
had stored whole numbers as integers (`100`) in a column the model types as
`Float`, and PostgreSQL stores them as `100.0`. The values were equal, but the
digest text differed. This was a bug in the checker, not data loss. It was fixed
in commit `e5fa1e1` (Float columns are read as floats on both sides, with a
regression test), and the rehearsal was re-run to a clean 44 of 44. If verify
ever reports a difference between `100` and `100.0`-style values again, treat it
as a tool bug and stop; do not switch `.env`.

## Rollback

Before `.env` is switched (steps 1 to 8): do nothing to the live data. The live
SQLite file and the backup are untouched. To discard a failed attempt, stop; the
empty or partly prepared PostgreSQL schema can be re-used with `--replace --confirm-replace <database>`. Nothing
else is needed.

After `.env` is switched (steps 9 onward):

1. Stop the app.
2. In `.env`, set `DATABASE_URL` back to the commented SQLite line
   (`ROLLBACK_SQLITE_DATABASE_URL`) and comment out the PostgreSQL line.
3. Check out the pre-migration commit, because the migrated code no longer starts
   on SQLite (it requires PostgreSQL and a head-checked schema):
   `git checkout bf38566` (full hash
   `bf38566af04c4032c23aecfab040015ff11eaa82`). Commit or set aside your own
   uncommitted changes first; do not use `git stash` if other worktrees exist
   (see the project notes), commit them to a branch instead.
4. Start the app as before (`uv run uvicorn main:app`).

Anything written to PostgreSQL after the cutover is **not** in the SQLite file.
Keeping it would need a reverse export from PostgreSQL to SQLite, which is not
provided in this phase. If you roll back after real use, those writes (new
predictions, bankroll changes, new accounts) are lost unless you export them
yourself first (for example `pg_dump` of the specific tables).

The SQLite file and the backup are never deleted by this runbook. The PostgreSQL
data lives in the Docker volume `nfl_live_pg`; never run `docker compose down -v`.

## Open questions - default chosen

These were decided in plan 01 (change before the cutover if you disagree):

1. Postgres image: `postgres:17`. PostgreSQL 18 would also need the data mount
   changed to `/var/lib/postgresql` together with the image tag; a wrong mount
   silently loses data on container recreation.
2. `leaderboard_entries.sport` default: keep the model's `'all'` (the live table is
   empty).
3. Scheduler exclusivity: a PostgreSQL advisory lock replaces the OS file lock;
   the database lease stays.
4. Startup data repairs (nflverse re-import reset, identity backfill, bankroll
   DELETE) are removed from startup and evaluated once in the copy preflight
   (step 6).
5. SQLite-only scripts are kept and marked legacy/unsupported on PostgreSQL, not
   deleted.
6. The driver stays `psycopg2-binary`.

## Executed cutover record (2026-11-17)

The real cutover was run following this runbook. No secrets are recorded here.

- Pre-migration commit for rollback: `bf38566`.
- App stopped by the user first. Process scan found no python or uvicorn
  process; the `-wal` file was 0 bytes and unchanged over 10 s.
- Fresh backup:
  `%LOCALAPPDATA%\nfl-live\backups\nfl-live.pre-postgres-20261117T165627Z.db`
  (668,008,448 bytes). The live `nfl-live.db` was only passed to `backup`; its
  size (668,008,448) and modification time were identical before the copy and
  after the smoke test.
- Reports: `reports/cutover-preflight.json`, `reports/cutover-copy-report.json`,
  `reports/cutover-verify-report.json` (counts and digests only).

| Step | Result | Time |
| --- | --- | --- |
| `backup` | OK | 30 s |
| `alembic upgrade head` (empty `nfl_live`) | head `0001_baseline`, 45 tables | 3 s |
| `preflight` | OK, 0 errors, 0 warnings, repairs `clean` (`apply-repairs` not needed) | 62 s |
| `copy` (load, then verify) | exit 0, `verify: OK` | 695 s total, load 400 s |
| separate `verify` | exit 0 | 191 s |

Verify result: 44 of 44 tables equal by row count and SHA-256 (1,935,990 rows),
29 of 29 sequences ahead of their largest id, spot checks ok (predictions 8,
users 2, player_game_stats 50), no mismatches. The user reviewed the report and
approved before `.env` was switched. The user then edited `.env` themselves:
`DATABASE_URL` now points at `127.0.0.1:5432/nfl_live`, and the old SQLite URL is
kept as the commented `# ROLLBACK_SQLITE_DATABASE_URL=` line.

Smoke test (about 2 minutes, `python -m uvicorn main:app --port 8000`):

- The app booted on PostgreSQL (the schema head check passed; `pg_stat_activity`
  showed an `nfl-live` application connection) and `/health` returned `healthy`.
- A read loop of 615 requests over `/health`, `/games`, `/players/search` (two
  queries) and `/props` returned 200 every time (0 non-200).
- At the same time a roster-only ingest ran (`python -m src.ingest.rosters
  --sport nfl --no-bios`): 32 of 32 teams, 2,488 players and statuses upserted,
  0 failed, 37 s, exit 0. This is a real write to the live data, so
  `players` is now 12,906 rows (one new player) and is no longer identical to
  the backup, as expected.
- The application, ingest and read-loop logs contained none of `deadlock`,
  `lock timeout`, `could not obtain lock`, `database is locked`, `FATAL`,
  `StringDataRightTruncation`, `QueuePool` or connection pool timeouts, and no
  traceback.
- Connection count for `nfl_live` was 2 while under load, 7 at the busiest
  sample, and 1 (the probe itself) after the backend was stopped. The pool
  budget is 20 per app process.
- The smoke backend was stopped afterwards. The live SQLite file and the backup
  are kept and untouched.
- Free disk space on the C: drive was only about 2 GB at the end: archive older
  backups under `%LOCALAPPDATA%\nfl-live\backups` when convenient.
