"""Backfill nflverse data into the configured database (local dev by default).

Refuses any target that is not the local dev database unless --confirm-remote-host is given the exact
host. "Local" means a loopback host, the configured local Postgres port, and the dev/test database
name. Never prints the database URL or password.

Caveat: the guard only sees the URL. An SSH or proxy tunnel to production that listens on the
configured local port with the local database name is indistinguishable from the local database;
use a different local port for any tunnel (the guard then refuses without confirmation).
"""
from __future__ import annotations

import argparse
import asyncio
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy.engine import make_url

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
FIRST_FTN = 2022
# Used only when the release listing cannot be fetched; the real cap is the published listing.
LAST_PARTICIPATION_FALLBACK = 2025
LOCAL_DB_NAME = "nfl_live"
_TEST_DB_NAME = re.compile(r"nfl_live_test_[a-z0-9_]{1,40}")
_PARTICIPATION_ASSET = re.compile(r"pbp_participation_(\d{4})\.csv")
JOB_TYPES = ("nflverse_check", "nflverse_ref", "nflverse_pbp", "nflverse_stats", "nflverse_ngs",
             "nflverse_ftn", "nflverse_participation", "nflverse_mirror")


def _is_local_target(parsed, local_port: int) -> bool:
    host = (parsed.host or "").strip().lower()
    name = parsed.database or ""
    port = parsed.port or 5432
    return (host in LOCAL_HOSTS and port == int(local_port)
            and (name == LOCAL_DB_NAME or bool(_TEST_DB_NAME.fullmatch(name))))


def guard_database(url, allow_remote_confirmation=None, local_port: int = 5432) -> str:
    """Return the host when the target is the local dev/test database; SystemExit(2) otherwise.

    A loopback host on another port, or any database name other than the local dev/test names,
    needs --confirm-remote-host <exact host> just like a remote host (a tunnel looks like localhost).
    """
    parsed = make_url(str(url))
    if parsed.drivername.startswith("sqlite"):
        return "sqlite-file"
    host = (parsed.host or "").strip().lower()
    if _is_local_target(parsed, local_port):
        return host
    if allow_remote_confirmation and allow_remote_confirmation == parsed.host:
        return parsed.host
    why = ("host is not local" if host not in LOCAL_HOSTS else
           "port is not the configured local port" if (parsed.port or 5432) != int(local_port) else
           "database name is not the local dev/test name")
    print(f"REFUSED: database target {parsed.host!r} ({why}); "
          "pass --confirm-remote-host <exact host> only for a reviewed production run.", file=sys.stderr)
    raise SystemExit(2)


def participation_seasons_from_listing(names) -> set:
    """Seasons with a published pbp_participation_<year>.csv asset."""
    return {int(m.group(1)) for n in names if (m := _PARTICIPATION_ASSET.fullmatch(n))}


class _NoThrottle:
    async def before_request(self, _n):
        return None


async def fetch_participation_seasons():
    """Published participation seasons from the release listing (read-only GitHub API), or None."""
    try:
        from src.core.upstream import upstream_client
        from src.providers.nflverse.adapter import _list_release
        async with upstream_client(timeout=10.0, provider="nflverse") as client:
            listing = await _list_release(client, "pbp_participation", _NoThrottle())
        return participation_seasons_from_listing(listing) or None
    except Exception as exc:  # network or listing failure: caller falls back with a warning
        print(f"warning: could not read the participation listing ({type(exc).__name__}); "
              f"assuming participation ends at {LAST_PARTICIPATION_FALLBACK}", file=sys.stderr)
        return None


def expected_partitions(current: int, datasets, seasons=None, first: int = 2016,
                        participation_seasons=None) -> list:
    """participation_seasons: published seasons from the listing; None = fallback cap."""
    out = []
    for season in range(first, current + 1):
        if seasons and season not in seasons:
            continue
        if "pbp" in datasets:
            out.append(("pbp", str(season)))
        if "ftn" in datasets and season >= FIRST_FTN:
            out.append(("ftn", str(season)))
        if "participation" in datasets and (
                season in participation_seasons if participation_seasons is not None
                else season <= LAST_PARTICIPATION_FALLBACK):
            out.append(("participation", str(season)))
    return out


def missing_partitions(assets: dict, expected: list) -> list:
    """Expected (dataset, partition) keys whose asset is absent or not active."""
    return [k for k in expected if assets.get(k) != "active"]


def exit_status(assets: dict, datasets, seasons, first: int, pub) -> tuple:
    """(missing partitions, ok). The newest season is taken from whatever was requested, so a run
    with --datasets participation (no pbp) can still succeed."""
    known = [int(part) for _ds, part in assets if part.isdigit()] + list(pub or ())
    current = max(known) if known else 0
    missing = missing_partitions(assets, expected_partitions(current, datasets, seasons, first, pub))
    return missing, bool(known) and not missing


def reset_targets(datasets) -> tuple:
    """Requested datasets whose digests --reset clears, in a fixed order."""
    return tuple(d for d in ("pbp", "ftn", "participation") if d in datasets)


def _dir_bytes(path: Path) -> dict:
    sizes: dict = {}
    if path.exists():
        for f in path.rglob("*"):
            if f.is_file():
                sizes[f] = f.stat().st_size
    return sizes


def _dataset_of(path: Path) -> str:
    text = "/".join(part.lower() for part in path.parts[-3:])
    for key in ("participation", "ftn", "pbp", "stats", "ngs"):
        if key in text:
            return key
    return "other"


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--datasets", nargs="+", default=["pbp", "ftn", "participation"])
    p.add_argument("--participation", action="store_true", help="enable participation for this process only")
    p.add_argument("--seasons", nargs="+", type=int)
    p.add_argument("--reset", action="store_true", help="clear pbp/ftn/participation digests so they re-parse")
    p.add_argument("--migrate", action="store_true", help="alembic upgrade head on the target first")
    p.add_argument("--max-jobs", type=int, default=5)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--confirm-remote-host")
    args = p.parse_args(argv)

    from src.config.settings import settings
    host = guard_database(settings.database_url, args.confirm_remote_host,
                          local_port=settings.nfl_live_pg_port)
    print(f"target database host: {host}")

    if args.dry_run:
        # Dry run never migrates, resets, enqueues or writes: it only prints the plan.
        from datetime import datetime
        planned = set(args.datasets)
        if "participation" in planned and not (args.participation or settings.nflverse_participation_enabled):
            print("participation requested but --participation not given; skipping it")
            planned.discard("participation")
        published = asyncio.run(fetch_participation_seasons()) if "participation" in planned else None
        if args.migrate:
            print("would migrate: alembic upgrade head")
        for ds, part in expected_partitions(datetime.utcnow().year, planned,
                                            set(args.seasons) if args.seasons else None,
                                            int(settings.nflverse_first_season), published):
            print(f"would import {ds}:{part}")
        if args.reset:
            print("would reset digests for " + "/".join(reset_targets(planned)))
        return 0

    if args.migrate:
        from src.core.migrations import upgrade_to_head
        upgrade_to_head(settings.database_url)
    settings.nflverse_enabled = True
    if args.participation:
        settings.nflverse_participation_enabled = True

    from sqlalchemy import select

    from src.core.database import SessionLocal
    from src.jobs import runner
    from src.models import NflverseAsset
    from src.nflverse import jobs
    from src.nflverse.reparse import reset_digests

    jobs.register()
    datasets = set(args.datasets)
    if "participation" in datasets and not settings.nflverse_participation_enabled:
        print("participation requested but --participation not given; skipping it")
        datasets.discard("participation")
    seasons = set(args.seasons) if args.seasons else None
    first = int(settings.nflverse_first_season)

    pub = asyncio.run(fetch_participation_seasons()) if "participation" in datasets else None

    data_dir = Path(settings.nflverse_data_dir)
    before = _dir_bytes(data_dir)
    if args.reset:
        with SessionLocal() as db:
            n = reset_digests(db, reset_targets(datasets), seasons)
            db.commit()
        print(f"reset digests: {n}")

    async def go() -> None:
        with SessionLocal() as db:
            runner.enqueue_job(db, "nflverse", "nflverse_check", "all")
            db.commit()
        total = 0
        while True:
            ran = await runner.run_provider_jobs_once(SessionLocal, max_jobs=args.max_jobs, job_types=JOB_TYPES)
            total += ran
            if not ran:
                break
            print(f"ran {total} job(s)", flush=True)

    asyncio.run(go())

    with SessionLocal() as db:
        rows = list(db.scalars(select(NflverseAsset).where(NflverseAsset.dataset.in_(datasets))))
    assets = {(a.dataset, a.partition): a.state for a in rows}
    for a in sorted(rows, key=lambda a: (a.dataset, a.partition)):
        print(f"{a.dataset}:{a.partition} state={a.state} rows={a.row_count} activated_at={a.activated_at}")
    added: dict = {}
    after = _dir_bytes(data_dir)
    for f, size in after.items():
        if f not in before:
            added[_dataset_of(f)] = added.get(_dataset_of(f), 0) + size
    print("archive bytes added per dataset:", added)

    missing, ok = exit_status(assets, datasets, seasons, first, pub)
    if not ok:
        print("expected partitions not active:", missing, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
