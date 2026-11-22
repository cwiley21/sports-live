"""Resumable multi-season backfill CLI.

    uv run python -m src.ingest.backfill --sport nba --seasons 5
    uv run python -m src.ingest.backfill --sport mlb --seasons 5 [--limit 25]

Each game is committed independently (fresh Session per game), so Ctrl-C is safe and
re-runs skip anything already ingested. Failures are logged to a JSON file and skipped.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from collections import deque
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Awaitable, Callable, Optional

from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from src.core.db_engine import create_db_engine
from src.core.migrations import SchemaNotAtHead, assert_schema_at_head
from src.ingest.espn_client import EspnIngestClient, IngestFetchError
from src.ingest.ingest import TERMINAL_STATES, IngestError, ingest_game
from src.ingest.sports import get_parser
from src.models import Game

MAX_NFL_WEEKS = 25
DEFAULT_FAILURES_FILE = "backfill_failures.json"


@dataclass(frozen=True)
class EventRef:
    id: str
    season_type: int
    week: Optional[int] = None


# ---- enumeration ------------------------------------------------------------

async def _enumerate_nfl(client, season: int) -> list[EventRef]:
    parser = get_parser("nfl")
    out: list[EventRef] = []
    seen: set[str] = set()
    for stype in (1, 2, 3):
        # Probe (2024): week 0 is empty for all types; preseason starts at week 1
        # (HOF game), weeks run until the first empty week.
        for week in range(1, MAX_NFL_WEEKS + 1):
            ids = await client.list_nfl_week_event_ids(season, stype, week)
            if not ids:
                break
            if not parser.include_event(stype, week):
                continue
            for i in ids:
                if i not in seen:
                    seen.add(i)
                    out.append(EventRef(i, stype, week))
    return out


async def _enumerate_nba(client, season: int) -> list[EventRef]:
    parser = get_parser("nba")
    out: list[EventRef] = []
    seen: set[str] = set()
    for stype in (1, 2, 3):  # play-in (type 5) deliberately not requested
        if not parser.include_event(stype, None):
            continue
        for i in await client.list_nba_event_ids(season, stype):
            if i not in seen:
                seen.add(i)
                out.append(EventRef(i, stype, None))
    return out


async def _enumerate_mlb(client, season: int) -> list[EventRef]:
    parser = get_parser("mlb")
    out: list[EventRef] = []
    seen: set[str] = set()
    # regular, postseason, spring: regular first so a --limit smoke run gets pickable games
    for stype in (2, 3, 1):
        if not parser.include_event(stype, None):
            continue
        for i in await client.list_season_event_ids("mlb", season, stype):
            if i not in seen:
                seen.add(i)
                out.append(EventRef(i, stype, None))
    return out


ENUMERATORS: dict[str, Callable[..., Awaitable[list[EventRef]]]] = {
    "nfl": _enumerate_nfl,
    "nba": _enumerate_nba,
    "mlb": _enumerate_mlb,
}


async def enumerate_events(client, sport: str, season: int) -> list[EventRef]:
    try:
        fn = ENUMERATORS[sport]
    except KeyError:
        raise KeyError(f"No backfill enumerator for sport {sport!r}") from None
    return await fn(client, season)


# ---- DB location guard ------------------------------------------------------

class DbLocationError(Exception):
    pass


def check_db_location(url: str, allow: bool = False) -> Optional[str]:
    """Legacy SQLite check: refuse SQLite files under OneDrive (WAL files must not be synced).

    Returns the resolved absolute path (None for in-memory / non-file URLs).
    """
    parsed = make_url(url)
    if not parsed.drivername.startswith("sqlite"):
        return None
    db = parsed.database
    if not db or db == ":memory:":
        return None
    resolved = str(Path(db).resolve())
    if not allow and "onedrive" in resolved.lower():
        raise DbLocationError(
            f"Database path resolves under OneDrive: {resolved}\n"
            "Point DATABASE_URL/--db-url outside OneDrive (see docs/PLAYER_DATA.md) "
            "or pass --allow-onedrive."
        )
    return resolved


# ---- failures file ----------------------------------------------------------

def load_failures(path: Path) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def save_failures(path: Path, failures: list[dict]) -> None:
    Path(path).write_text(json.dumps(failures, indent=2), encoding="utf-8")


def _fmt_eta(seconds: float) -> str:
    return str(timedelta(seconds=max(0, int(seconds))))


# ---- run --------------------------------------------------------------------

async def run_backfill(
    sport: str,
    seasons: list[int],
    *,
    force: bool = False,
    retry_failed: bool = False,
    limit: Optional[int] = None,
    game: Optional[str] = None,
    engine,
    client,
    failures_path: Path | str = DEFAULT_FAILURES_FILE,
    progress: Callable[[str], None] = print,
    batch: int = 10,
) -> dict:
    """Run the backfill. `seasons` are ESPN years in the order to process (current first)."""
    parser = get_parser(sport)
    failures_path = Path(failures_path)
    factory = sessionmaker(bind=engine)
    totals = {"ingested": 0, "skipped": 0, "not_final": 0, "excluded": 0, "terminal": 0, "failed": 0}
    fetched = 0
    stop = False

    # Work list: (season, [EventRef])
    work: list[tuple[Optional[int], list[EventRef]]] = []
    if game:
        work.append((None, [EventRef(str(game), 0, None)]))
    elif retry_failed:
        by_season: dict[Optional[int], list[EventRef]] = {}
        for f in load_failures(failures_path):
            if f.get("sport") == sport:
                by_season.setdefault(f.get("season"), []).append(EventRef(str(f["id"]), 0, None))
        work = list(by_season.items())
    else:
        for season in seasons:
            events = await enumerate_events(client, sport, season)
            work.append((season, events))

    with factory() as db:
        ingested_ids = set()
        if not force:
            rows = db.query(Game.espn_id, Game.box_ingested_at, Game.state).filter(Game.sport == sport).all()
            ingested_ids = {r[0] for r in rows if r[1] is not None or r[2] in TERMINAL_STATES}

    for season, events in work:
        if stop:
            break
        label = f"{sport} {season} ({parser.season_label(season)})" if season else sport
        total = len(events)
        recent: deque[float] = deque(maxlen=20)
        done = 0
        s_failed = 0
        s_counts = {k: 0 for k in totals}
        pending = [e for e in events if force or e.id not in ingested_ids]
        s_counts["skipped"] += total - len(pending)
        totals["skipped"] += total - len(pending)
        done = total - len(pending)
        remaining_fetch = len(pending)
        progress(f"[{label}] {total} events, {len(pending)} to fetch")

        for ev in pending:
            if limit is not None and fetched >= limit:
                stop = True
                break
            t0 = time.monotonic()
            try:
                with factory() as db:
                    res = await ingest_game(db, client, sport, ev.id, force=force)
                status = res.status
            except (IngestError, IngestFetchError) as exc:
                status = "failed"
                err = str(exc)
                fails = [f for f in load_failures(failures_path)
                         if not (f.get("sport") == sport and str(f.get("id")) == ev.id)]
                fails.append({"sport": sport, "season": season, "id": ev.id, "error": err})
                save_failures(failures_path, fails)
                s_failed += 1
            fetched += 1
            done += 1
            remaining_fetch -= 1
            recent.append(time.monotonic() - t0)
            totals[status] += 1
            s_counts[status] += 1
            if status != "failed" and retry_failed:
                fails = [f for f in load_failures(failures_path)
                         if not (f.get("sport") == sport and str(f.get("id")) == ev.id)]
                save_failures(failures_path, fails)
            if done % batch == 0 or remaining_fetch == 0:
                eta = (sum(recent) / len(recent)) * remaining_fetch
                progress(f"[{label}] {done}/{total}  failed={s_failed}  ETA {_fmt_eta(eta)}")

        progress(f"[{label}] season done: " + " ".join(f"{k}={v}" for k, v in s_counts.items()))

    still_failed = [f for f in load_failures(failures_path) if f.get("sport") == sport]
    progress("--- backfill summary ---")
    progress(" ".join(f"{k}={v}" for k, v in totals.items()))
    if still_failed:
        progress(f"Still missing ({len(still_failed)}), retry with --retry-failed:")
        for f in still_failed:
            progress(f"  {f.get('season')} {f.get('id')}: {f.get('error')}")
    progress(f"Next step: uv run python -m src.ingest.rosters --sport {sport}")
    return {**totals, "fetched": fetched, "failures": still_failed}


# ---- CLI --------------------------------------------------------------------

def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m src.ingest.backfill", description="Backfill player/game stats from ESPN.")
    p.add_argument("--sport", required=True, choices=sorted(ENUMERATORS))
    p.add_argument("--seasons", type=int, default=5, help="number of seasons, current first (default 5)")
    p.add_argument("--season", type=int, help="single ESPN season year (overrides --seasons)")
    p.add_argument("--force", action="store_true", help="re-fetch even if already ingested")
    p.add_argument("--retry-failed", action="store_true", help="only retry ids in the failures file")
    p.add_argument("--limit", type=int, help="stop after N games fetched (smoke run)")
    p.add_argument("--game", help="ingest a single event id")
    p.add_argument("--failures-file", default=DEFAULT_FAILURES_FILE)
    p.add_argument("--db-url", default=None, help="PostgreSQL URL; default: DATABASE_URL from settings")
    p.add_argument("--allow-onedrive", action="store_true")
    return p


async def _amain(args, engine) -> dict:
    parser = get_parser(args.sport)
    if args.season:
        seasons = [args.season]
    else:
        seasons = parser.season_range(args.seasons, parser.current_espn_year(date.today()))
    async with EspnIngestClient() as client:
        return await run_backfill(
            args.sport, seasons, force=args.force, retry_failed=args.retry_failed,
            limit=args.limit, game=args.game, engine=engine, client=client,
            failures_path=Path(args.failures_file),
        )


def main(argv: Optional[list[str]] = None) -> int:
    args = build_arg_parser().parse_args(argv)
    if args.db_url:
        url = args.db_url
    else:
        from src.config.settings import settings
        url = settings.database_url
    try:
        check_db_location(url, args.allow_onedrive)
    except DbLocationError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    try:
        engine = create_db_engine(url)
    except ValueError:
        print("ERROR: --db-url must be a PostgreSQL URL.", file=sys.stderr)
        return 2
    try:
        assert_schema_at_head(engine)
        asyncio.run(_amain(args, engine))
    except SchemaNotAtHead as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Interrupted - safe to re-run")
        return 130
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
