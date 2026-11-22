"""One-off backfill of historical weather FORECASTS for past outdoor NFL games (Phase 15, research Pitfall 2).

Run it by hand, from the repository root:

    python -m src.lab.weather_backfill --from-season 2022 --to-season 2025 [--limit N]

Why it exists: the scheduled capture (src/lab/weather.py) only accrues forecasts from now on. Open-Meteo's
historical-forecast archive holds past forecasts for outdoor games, and the archive starts around 2022,
which is why earlier seasons are refused.

NOT a modeling input. The archive is stitched together from the early hours of successive model runs, so
the lead time of one archived value is unknown and it is not proven to have existed six hours (or any time)
before kickoff. Every backfilled row gets `lead_label = 'hist'` and `available_at = forecast_for - 6 hours`,
which is a label for the reference table only, NOT an availability claim. The feature builder
(src/lab/pregame/nfl.py `weather_family`) ignores every label except the captured 'T-3h' and 'T-24h', so
'hist' rows never reach a model or a backtest. They would need a fixed-lead or single-run source (Open-Meteo
Previous Runs / Single Runs) with a verified issue time before they could. `fetched_at` is the time this
script downloaded the value. Only forecasts are stored, never measured weather.

Safe to stop and re-run: games that already have a 'hist' row are skipped (resumable) and the
insert is `ON CONFLICT DO NOTHING` (idempotent). Calls are spread evenly so the hourly count stays
under `lab_weather_backfill_max_calls_per_hour` (default 3000, below the free tier's 5,000/hour and
600/minute), and the run stops early after a streak of failures instead of hammering the service.

It uses the database named by DATABASE_URL, so point that at the database you mean to fill. It never
prints the URL. No test or CI job calls Open-Meteo; this is a manual step.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Mapping, Optional

from sqlalchemy import select

from src.config import settings
from src.lab.venues import Venue, get_venue, is_weather_exposed
from src.lab.weather import HIST_LEAD_HOURS, _aware_utc, fetch_forecast, insert_forecast_row, pick_hour
from src.models import NflverseGame, WeatherForecast

logger = logging.getLogger(__name__)

MIN_SEASON = 2022  # the historical-forecast archive starts around 2022
HIST_LABEL = "hist"
MAX_CONSECUTIVE_FAILURES = 10


class Throttle:
    """Spread calls evenly so no hour contains more than `max_calls_per_hour` of them.

    The clock and the sleep are injected so a test can prove the cap without waiting. The first
    call goes through at once; each later call waits until `3600 / max_calls_per_hour` seconds
    after the previous allowance. Even spacing also keeps the per-minute rate far below the free
    tier's 600 calls/minute, which a plain "N per hour" counter would not (it allows a burst).
    """

    def __init__(self, max_calls_per_hour: int, *, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep):
        if max_calls_per_hour < 1:
            raise ValueError("max_calls_per_hour must be at least 1")
        self.interval = 3600.0 / max_calls_per_hour
        self._clock, self._sleep = clock, sleep
        self._next_at: Optional[float] = None

    async def wait(self) -> None:
        now = self._clock()
        if self._next_at is None:
            self._next_at = now + self.interval
            return
        delay = self._next_at - now
        if delay > 0:
            await self._sleep(delay)
            now = self._next_at
        self._next_at = max(now, self._next_at) + self.interval


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


async def backfill_weather(
    session_factory: Callable[[], Any],
    fetch: Callable[[Venue, datetime], Awaitable[Mapping[str, Any]]],
    *,
    from_season: int,
    to_season: int,
    limit: Optional[int] = None,
    throttle: Optional[Throttle] = None,
    clock: Callable[[], datetime] = _utc_now,
    max_consecutive_failures: int = MAX_CONSECUTIVE_FAILURES,
) -> dict:
    """Fill 'hist' forecast rows for past, weather-exposed games in the season range.

    `fetch(venue, kickoff_utc)` must call the HISTORICAL forecast endpoint (the CLI passes
    `fetch_forecast(..., historical=True)`); tests pass a fake. `limit` caps the number of fetches
    (not games considered). `clock()` stamps `fetched_at` at insert time.

    Returns counts: considered, already_done, skipped_indoor, unknown_venue, attempted, inserted,
    skipped_no_data, failures, aborted (True when the failure streak stopped the run).
    Raises ValueError for a season before 2022 or a reversed range.
    """
    if from_season < MIN_SEASON:
        raise ValueError(
            f"from-season {from_season} is before {MIN_SEASON}: the Open-Meteo historical-forecast "
            f"archive starts around {MIN_SEASON}, so earlier games cannot be backfilled")
    if to_season < from_season:
        raise ValueError("to-season must not be before from-season")
    counts = {"considered": 0, "already_done": 0, "skipped_indoor": 0, "unknown_venue": 0,
              "attempted": 0, "inserted": 0, "skipped_no_data": 0, "failures": 0, "aborted": False}
    throttle = throttle or Throttle(settings.lab_weather_backfill_max_calls_per_hour)

    now_u = _aware_utc(clock())
    db = session_factory()
    try:
        games = db.execute(
            select(NflverseGame.game_id, NflverseGame.kickoff_utc, NflverseGame.roof,
                   NflverseGame.stadium_id)
            .where(NflverseGame.season >= from_season, NflverseGame.season <= to_season,
                   NflverseGame.kickoff_utc.is_not(None), NflverseGame.kickoff_utc < now_u)
            .order_by(NflverseGame.kickoff_utc, NflverseGame.game_id)
        ).all()
        done = {r[0] for r in db.execute(
            select(WeatherForecast.game_id).where(WeatherForecast.lead_label == HIST_LABEL)).all()}
    finally:
        db.close()  # no transaction stays open while the slow, throttled network calls run

    todo: list[tuple[str, datetime, Optional[str], Venue]] = []
    for game_id, kickoff, roof, stadium_id in games:
        counts["considered"] += 1
        venue = get_venue(stadium_id)
        if venue is None:
            counts["unknown_venue"] += 1
            continue
        if not is_weather_exposed(roof, venue.roof_default):
            counts["skipped_indoor"] += 1
            continue
        if game_id in done:
            counts["already_done"] += 1
            continue
        todo.append((game_id, _aware_utc(kickoff), stadium_id, venue))

    streak = 0
    for game_id, kickoff, stadium_id, venue in todo:
        if limit is not None and counts["attempted"] >= limit:
            break
        await throttle.wait()
        counts["attempted"] += 1
        try:
            picked = pick_hour(await fetch(venue, kickoff), kickoff)
            if picked is None:
                counts["skipped_no_data"] += 1
                streak = 0
                logger.info("weather backfill: no usable hour for game %s (venue %s)",
                            game_id, venue.stadium_id)
                continue
            wrote = insert_forecast_row(
                session_factory, game_id=game_id, stadium_id=stadium_id, label=HIST_LABEL,
                fetched_at=_aware_utc(clock()),
                available_at=picked["forecast_for"] - timedelta(hours=HIST_LEAD_HOURS),
                picked=picked)
        except Exception as exc:
            # Class name only: the exception text of an HTTP client can carry the request URL.
            counts["failures"] += 1
            streak += 1
            logger.warning("weather backfill: failed for game %s venue %s (%s)",
                           game_id, venue.stadium_id, type(exc).__name__)
            if streak >= max_consecutive_failures:
                counts["aborted"] = True
                logger.error("weather backfill: %d failures in a row, stopping; re-run later to resume",
                             streak)
                break
            continue
        streak = 0
        counts["inserted"] += int(wrote)
    return counts


# --------------------------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.lab.weather_backfill",
        description="Backfill Open-Meteo historical weather FORECASTS (lead_label 'hist') for past "
                    "outdoor NFL games. Resumable and idempotent; uses the database in DATABASE_URL.")
    parser.add_argument("--from-season", type=int, required=True,
                        help=f"first season to fill (the archive starts around {MIN_SEASON})")
    parser.add_argument("--to-season", type=int, required=True, help="last season to fill, inclusive")
    parser.add_argument("--limit", type=int, default=None,
                        help="stop after this many Open-Meteo calls (useful for a small first run)")
    return parser


async def _run(args: argparse.Namespace) -> dict:
    from src.core.database import SessionLocal
    from src.core.upstream import upstream_client

    async with upstream_client(timeout=settings.lab_weather_timeout_seconds,
                               provider="open_meteo") as client:
        async def fetch(venue, kickoff_utc):
            return await fetch_forecast(client, venue.lat, venue.lon, kickoff_utc,
                                        historical=True, label=venue.stadium_id)

        return await backfill_weather(SessionLocal, fetch, from_season=args.from_season,
                                      to_season=args.to_season, limit=args.limit)


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.from_season < MIN_SEASON:
        print(f"error: --from-season {args.from_season} is before {MIN_SEASON}; the Open-Meteo "
              f"historical-forecast archive starts around {MIN_SEASON}.", file=sys.stderr)
        return 2
    if args.to_season < args.from_season:
        print("error: --to-season must not be before --from-season.", file=sys.stderr)
        return 2
    if args.limit is not None and args.limit < 1:
        print("error: --limit must be at least 1.", file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    summary = asyncio.run(_run(args))
    print("weather backfill summary:")
    for key in ("considered", "already_done", "skipped_indoor", "unknown_venue", "attempted",
                "inserted", "skipped_no_data", "failures", "aborted"):
        print(f"  {key}: {summary[key]}")
    return 1 if summary["aborted"] else 0


if __name__ == "__main__":
    sys.exit(main())
