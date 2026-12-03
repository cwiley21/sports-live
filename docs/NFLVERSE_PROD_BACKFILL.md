# nflverse production backfill (phase 22) - owner-gated runbook

Status: NOT RUN. Nothing in this document was executed by plan 22-08. The backfill is a
production database write and needs the owner's explicit approval at the moment it runs.

What it fills: new `nflverse_plays` columns (pass_location, pass_length, run_location, run_gap, ...) for
pbp 2016-2026, the new FTN columns for 2022-2026, and `nflverse_participation` for 2016-2025.

## 0. What happens on deploy without the backfill

- Migration `p22_nfl_data` is applied by the normal deploy path. It only adds columns and the
  participation table; existing rows keep NULLs in the new columns.
- The existing weekly in-season re-import of `pbp:2026` and `ftn:2026` will populate the new columns
  for 2026 in production on its own. That is existing job behavior and happens only after the owner
  approves the deploy. The 2026 data therefore needs no manual step.
- The historical backfill (2016-2025 digest reset plus participation) is the owner-gated step below.
  Until it runs, spatial endpoints return null/not-recorded buckets for 2016-2025.
- Participation stays off: `nflverse_participation_enabled` (env `NFLVERSE_PARTICIPATION_ENABLED`) is
  False by default, so the daily check imports nothing new on deploy.

## 1. Preconditions (all required)

1. owner approval stated in writing in the session or ticket that runs this (the exact time window
   and the target host).
2. Production backup taken per `docs/POSTGRES.md` (Postgres dump of the production database, restore
   path confirmed). Record the backup identifier here before continuing.
3. Migration `p22_nfl_data` is applied by the normal deploy path (confirm with
   `alembic current` against production, or the deploy log), and the deploy includes the 22-03 and
   22-04 code (parsers for the new columns and the participation job).
4. Disk headroom on the machine running the script: see section 3.

## 2. Participation gate

`nflverse_participation_enabled` (env `NFLVERSE_PARTICIPATION_ENABLED`) defaults to False.

- The backfill passes `--participation`, which enables participation for that process only.
- After the backfill the owner decides on Railway: set `NFLVERSE_PARTICIPATION_ENABLED=true` and leave
  it on so the job picks up 2026 when nflverse publishes it, or leave it false to stop participation
  imports (existing rows stay).

## 3. Archive pre-check (decides expected download volume)

The importer keeps a raw archive under the `nflverse_data_dir` setting. Before the run, inspect where
the script will run and whether the archive exists there: list the `pbp/` and `ftn/` directories under
`nflverse_data_dir` (on Railway: `railway shell`, then `ls`) and count the digest-named files.

| Archive state | Expected download |
|---|---|
| Present (digest-named pbp and ftn files) | pbp and ftn files whose listing carries a digest are reused; only digest-less ftn 2022-2023 and all participation download |
| Absent (fresh volume or ephemeral disk) | pbp about 202 MB + ftn about 36 MB + participation (about 21 MB) all download; measured per-dataset bytes from the local run (22-05-SUMMARY): pbp 202,443,105, participation 20,880,685, stats 14,857,261, ngs 2,006,985, ftn 264,723, other 3,022,073 |

The run needs disk for the archive plus working space; each decompressed file is capped at 800 MB.

## 4. Command sequence

The target database is whatever the process's database setting points at (set it for the shell session only,
never in a committed file). The script refuses any target that is not the local dev database unless
`--confirm-remote-host` is given the exact host: a non-loopback host, a loopback host on a port other
than the configured local port (`NFL_LIVE_PG_PORT`, default 5432), or a database name other than
`nfl_live` / `nfl_live_test_*` all need the confirmation.

SSH-tunnel caveat: the guard only sees the URL. A tunnel to production that listens on
`localhost:<configured local port>` with the database name `nfl_live` looks identical to the local
database and passes without confirmation. Always bind a tunnel to a different local port (for example
`-L 55432:<prod-host>:5432`), which the guard then refuses unless the owner confirms the host. `--dry-run`
never migrates or writes (with `--migrate` it only prints "would migrate"). `--datasets participation`
works on its own; the last participation season comes from the published release listing. The owner
types the host; it is never stored in a file, shell history helper or this document. The script never
prints the database URL or password.

```bash
# 1. dry run first: lists the planned partitions, writes nothing (the host guard still runs first)
python scripts/nflverse_backfill.py --dry-run --reset --participation \
    --confirm-remote-host <production-host-typed-by-owner>

# 2. the backfill (migration is already applied by the deploy, so no --migrate)
python scripts/nflverse_backfill.py --reset --participation \
    --confirm-remote-host <production-host-typed-by-owner>
```

`--reset` clears the pbp/ftn/participation digests (participation when it is requested) so the existing files re-parse with the new columns.
Expected duration: about 15 minutes against a local database (15 min 17 s, 16 digests reset, about 45
jobs, from 22-05); budget 30-60 minutes against a remote database. Exit code 0 means every expected
partition (pbp 2016-2026, ftn 2022-2026, participation 2016-2025) is active.

## 5. Verification SQL

Run read-only against production after the script exits 0. Expected values are the local 22-05 numbers.

```sql
-- pbp coverage per season (expect about 92-93 / 96 / 100)
SELECT season,
  ROUND(100.0 * COUNT(pass_location) FILTER (WHERE pass_attempt = 1) / NULLIF(COUNT(*) FILTER (WHERE pass_attempt = 1), 0), 1) AS pass_location_pct,
  ROUND(100.0 * COUNT(run_location)  FILTER (WHERE rush_attempt = 1) / NULLIF(COUNT(*) FILTER (WHERE rush_attempt = 1), 0), 1) AS run_location_pct,
  ROUND(100.0 * COUNT(run_gap) FILTER (WHERE run_location IN ('left','right'))
        / NULLIF(COUNT(*) FILTER (WHERE run_location IN ('left','right')), 0), 1) AS run_gap_pct
FROM nflverse_plays GROUP BY season ORDER BY season;

-- FTN coverage per season (expect 2022 starting_hash/qb_location about 88, others 100)
SELECT season, COUNT(*) AS plays,
  ROUND(100.0 * COUNT(starting_hash) / COUNT(*), 1) AS starting_hash_pct,
  ROUND(100.0 * COUNT(n_defense_box) / COUNT(*), 1) AS n_defense_box_pct,
  ROUND(100.0 * COUNT(qb_location) / COUNT(*), 1) AS qb_location_pct
FROM nflverse_ftn_plays GROUP BY season ORDER BY season;

-- participation coverage per season (2016-2025 present, 2026 absent;
-- was_pressure 100 from 2023, defense_coverage_type 0 for 2016-2017)
SELECT season, COUNT(*) AS rows,
  ROUND(100.0 * COUNT(route) / COUNT(*), 1) AS route_pct,
  ROUND(100.0 * COUNT(was_pressure) / COUNT(*), 1) AS was_pressure_pct,
  ROUND(100.0 * COUNT(defense_coverage_type) / COUNT(*), 1) AS defense_coverage_pct
FROM nflverse_participation GROUP BY season ORDER BY season;

-- every expected partition active (expect zero rows)
SELECT dataset, partition, state FROM nflverse_assets
WHERE dataset IN ('pbp','ftn','participation') AND state <> 'active';
```

Then spot check one public endpoint, for example
`/analytics/nfl/teams/<espn_team_id>/throw-zones?season=2025` returns non-zero cells.

## 6. Rollback

- Schema: downgrade of `p22_nfl_data` drops only the new columns and the participation table; no
  existing column is touched.
- Participation imports: set `NFLVERSE_PARTICIPATION_ENABLED=false` to stop them (rows stay).
- `reset_digests` only clears stored file digests; it is undone by re-running the daily check (or the
  same script), which re-detects and re-imports the partitions.
- Data restore: use the backup recorded in section 1 if the database must go back to its pre-run state.

## 7. Never

Do not run `scripts/nflverse_backfill.py` against a production host without the owner approval in
section 1, and do not put the production URL or password in this file, shell history helpers or logs.

## 8. Executed 2026-11-28 (in-place variant)

The production Postgres is private-network only and `scripts/` is not in the image, so the backfill ran in place:
1. Backup: `railway ssh --service Postgres-wuoW -- sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -t nflverse_plays -t nflverse_ftn_plays -t nflverse_assets -t nflverse_team_game -t nflverse_player_game -f "$RAILWAY_VOLUME_MOUNT_PATH/pre_p22_backfill.dump"'`. Restore: `pg_restore --clean -U "$POSTGRES_USER" -d "$POSTGRES_DB" <dump>` in the same container.
2. `railway variables --service sportslive --set NFLVERSE_PARTICIPATION_ENABLED=true`, then wait for the redeploy.
3. `MSYS_NO_PATHCONV=1 railway ssh --service sportslive -- /app/.venv/bin/python -c "...reset_digests(db); db.commit(); enqueue_nflverse_check(SessionLocal)"`. The normal job loop does the re-import (about 45 min).
Result: all jobs succeeded; see .planning/phases/23-pass-rush-comparison/23-06-SUMMARY.md.

## 9. Phase 25.1 re-import (local)

Migration `p25_1_cov` adds the participation rusher and man/zone columns. Local run (2026-12-01, target host 127.0.0.1, dry run read first):

```bash
python scripts/nflverse_backfill.py --migrate --reset --participation --datasets participation
```

Exit 0, all participation 2016-2025 active. Measured rows with coverage / rushers / man-zone filled:

| Season | Rows | Coverage | Rushers | Man/zone |
|---|---|---|---|---|
| 2016 | 48434 | 0 | 20280 | 0 |
| 2017 | 47998 | 0 | 19575 | 0 |
| 2018 | 47875 | 18394 | 20681 | 18394 |
| 2019 | 48034 | 18490 | 20800 | 18490 |
| 2020 | 48513 | 18927 | 21127 | 18927 |
| 2021 | 50714 | 19610 | 21976 | 19610 |
| 2022 | 50150 | 18975 | 21408 | 18975 |
| 2023 | 46168 | 22916 | 44873 | 22916 |
| 2024 | 45919 | 22408 | 45904 | 22408 |
| 2025 | 45184 | 22055 | 45175 | 22055 |

Coverage-labelled rows carry rushers and man/zone at 100% (2023: 22909 of 22916 rushers, 2024: 22407 of 22408). The production procedure for this migration is left to plan 13.

## 10. Phase 25.1: participation re-import for coverage (production, owner-run)

Status: NOT RUN. Nothing in this section is run by the executor of plan 25.1-13 (no railway command, no push, no remote database access). Every step needs the owner's explicit approval at the moment it runs. This section uses variable names and Railway commands only; no credentials.

What it does: migration `p25_1_cov` adds two nullable columns to `nflverse_participation` (rusher count and man/zone type) and re-imports nothing. The participation digests must be reset so the existing files re-parse into the new columns. Until then production shows coverage tabs with "Coverage labels are charted from 2018." or an empty coverage list; the app degrades without errors.

1. Backup (table-level, to the Postgres volume), then check the dump is readable:
   ```bash
   railway ssh --service Postgres-wuoW -- sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -t nflverse_participation -t nflverse_assets -f "$RAILWAY_VOLUME_MOUNT_PATH/pre_p25_1_participation.dump"'
   railway ssh --service Postgres-wuoW -- sh -c 'pg_restore -l "$RAILWAY_VOLUME_MOUNT_PATH/pre_p25_1_participation.dump" | head'
   ```
2. Deploy the code containing the `p25_1_cov` migration (the owner pushes). The migration only adds two nullable columns.
3. Confirm `NFLVERSE_PARTICIPATION_ENABLED` is true: `railway variables --service sportslive` (it was set true in section 8).
4. Reset the participation digests and queue the check (on Git Bash keep `MSYS_NO_PATHCONV=1`):
   ```bash
   MSYS_NO_PATHCONV=1 railway ssh --service sportslive -- /app/.venv/bin/python -c "
   from src.core.database import SessionLocal
   from src.nflverse.reparse import reset_digests
   from src.nflverse.jobs import enqueue_nflverse_check
   db = SessionLocal()
   reset_digests(db, ['participation'])
   db.commit()
   enqueue_nflverse_check(SessionLocal)
   "
   ```
5. Wait for the normal job loop (participation is about 21 MB across seasons; allow up to about 45 minutes).
6. Verification SQL (read-only):
   ```sql
   SELECT season, COUNT(*) AS rows,
     COUNT(number_of_pass_rushers) AS rushers,
     COUNT(defense_man_zone_type) AS man_zone
   FROM nflverse_participation GROUP BY season ORDER BY season;
   -- expect rushers populated 2016-2025 (about 100% from 2023), man/zone populated 2018-2025 and 0 for 2016-2017 (local numbers: section 9)

   SELECT dataset, partition, state FROM nflverse_assets
   WHERE dataset = 'participation' AND state <> 'active';
   -- expect zero rows
   ```
7. Endpoint spot check: `GET /analytics/nfl/teams/<espn_team_id>/coverage-pass-rush?season=2025` for one team returns `labels_charted: true`.
8. Rollback: restore the dump table-level (`pg_restore --clean -t nflverse_participation -t nflverse_assets -U "$POSTGRES_USER" -d "$POSTGRES_DB" <dump>` in the Postgres container) or run `alembic downgrade p22_nfl_data`, which drops only the two columns. Reset digests are undone by the daily check, which re-detects and re-imports the partitions.
