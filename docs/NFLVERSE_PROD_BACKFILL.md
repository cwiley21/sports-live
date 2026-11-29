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

`--reset` clears the pbp/ftn digests so the existing files re-parse with the new columns.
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
