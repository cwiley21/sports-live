"""Pregame weather FORECASTS from Open-Meteo for outdoor NFL games (Phase 15, R-04, D-07).

Only forecasts are stored. Measured weather for a finished game (the temperature and wind that
nflverse publishes in its schedule file) is knowable only AFTER kickoff, so a model trained on it
would learn something it can never have live. That is leakage, and this module never reads it:
the forecast endpoints below are the only network calls, and every stored row carries
`available_at`, the instant its value became knowable. The feature builder (plan 07) keeps a row
only when `available_at <= as_of`, which is how the leakage suite proves a feature was legal.

Why two lead times: a forecast made a day out and one made three hours out differ, and a bettor
could have seen either. The job stores one row per (game, lead label) the first time each mark is
due ('T-24h', 'T-3h') and never changes it (insert-only table, ON CONFLICT DO NOTHING: the first
capture wins).

Dome and closed-roof games, and venues missing from `src/lab/venues.py`, get no row on purpose.
Their weather features are missing by design (R-04), never guessed or imputed.

HTTP goes through httpx via `upstream_client(provider="open_meteo")`. That pools one client per
provider name without any registry entry, and Open-Meteo is deliberately NOT a registered provider
(the Phase 11 contract freezes the provider set). Open-Meteo is free for non-commercial use and its
data is CC BY 4.0, so the Analytics tab credits "Weather data by Open-Meteo.com" (plan 11).

Database rule (13.1): sessions are short. A Session reads the candidates and is closed, the
network calls run with no transaction open, and each row is inserted in its own short session
(the server kills a transaction idle for more than 60 s).

This module must not import `main` (the app imports this module, not the other way round).
"""
from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Mapping, Optional

import httpx
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.config import settings
from src.lab.snapshots import _status_windows as mark_windows, parse_marks
from src.lab.venues import Venue, get_venue, is_weather_exposed
from src.models import NflverseGame, WeatherForecast
from src.providers.base import ProviderTransientError

logger = logging.getLogger(__name__)

SOURCE = "open_meteo"
HOURLY_VARIABLES = ("temperature_2m", "wind_speed_10m", "precipitation_probability")
LOOKAHEAD_DAYS = 3  # games further out than this have no mark due yet (the largest mark is 24 h)
HIST_LEAD_HOURS = 6  # backfilled rows: available_at = forecast_for - 6 h (documented approximation)

# Sanity ranges for values taken from untrusted JSON; anything outside is treated as missing.
_TEMP_F = (-80.0, 140.0)
_WIND_MPH = (0.0, 250.0)
_PRECIP_PROB = (0.0, 100.0)


# --------------------------------------------------------------------------------------------
# Client and parser (pure apart from the one GET)
# --------------------------------------------------------------------------------------------

def _aware_utc(value: datetime) -> datetime:
    """Aware UTC for a naive (read as UTC) or aware datetime."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def target_hour(kickoff_utc: datetime) -> datetime:
    """The whole UTC hour nearest kickoff (a :30 kickoff rounds up)."""
    return (_aware_utc(kickoff_utc) + timedelta(minutes=30)).replace(minute=0, second=0, microsecond=0)


async def fetch_forecast(client, lat: float, lon: float, kickoff_utc: datetime, *,
                         historical: bool = False, label: str = "forecast") -> dict:
    """One GET for the hourly forecast on the kickoff date; returns the decoded JSON object.

    Only the three hourly variables are requested, in Fahrenheit and mph, with times in UTC, for
    the single UTC date holding the kickoff hour. `historical=True` uses the historical-forecast
    archive (forecasts as they were issued, not measured weather).

    Errors: transport failures, 429 and 5xx raise `ProviderTransientError`; any other non-2xx
    status, a redirect, or a body that is not a JSON object raises `ValueError`. Messages carry
    `label` (a venue id) only, never the URL or the coordinates.
    """
    url = settings.open_meteo_historical_base_url if historical else settings.open_meteo_base_url
    day = target_hour(kickoff_utc).date().isoformat()
    params = {
        "latitude": f"{lat:.4f}",
        "longitude": f"{lon:.4f}",
        "hourly": ",".join(HOURLY_VARIABLES),
        "temperature_unit": "fahrenheit",
        "wind_speed_unit": "mph",
        "timezone": "UTC",
        "start_date": day,
        "end_date": day,
    }
    try:
        resp = await client.get(url, params=params, follow_redirects=False)
    except httpx.TransportError as exc:
        raise ProviderTransientError(
            f"open_meteo transport failure: {type(exc).__name__} ({label})") from None
    code = resp.status_code
    if code == 429 or code >= 500:
        raise ProviderTransientError(f"open_meteo upstream status {code} ({label})")
    if not 200 <= code < 300:
        raise ValueError(f"open_meteo unexpected status {code} ({label})")
    try:
        payload = resp.json()
    except ValueError:
        raise ValueError(f"open_meteo response is not JSON ({label})") from None
    if not isinstance(payload, dict):
        raise ValueError(f"open_meteo response is not an object ({label})")
    return payload


def _number(value: Any, bounds: tuple[float, float]) -> Optional[float]:
    """A finite in-range number as float; None for null, bool, text, NaN or out-of-range values."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or not bounds[0] <= number <= bounds[1]:
        return None
    return number


def pick_hour(payload: Mapping[str, Any], kickoff_utc: datetime) -> Optional[dict]:
    """The hourly entry nearest kickoff as {forecast_for, temp_f, wind_mph, precip_prob}, or None.

    Reads the three hourly arrays by key only. Returns None, never an imputed value, when the
    payload has no entry within one hour of kickoff, when a variable array is missing, or when
    any of the three values at that hour is null or invalid. `forecast_for` is a tz-aware UTC
    datetime (the request asks for UTC, so the response times are UTC).
    """
    hourly = payload.get("hourly") if isinstance(payload, Mapping) else None
    if not isinstance(hourly, Mapping):
        return None
    times = hourly.get("time")
    if not isinstance(times, list):
        return None
    kickoff = _aware_utc(kickoff_utc)
    best_index, best_gap, best_time = None, None, None
    for index, raw in enumerate(times):
        if not isinstance(raw, str):
            continue
        try:
            moment = _aware_utc(datetime.fromisoformat(raw))
        except ValueError:
            continue
        gap = abs(moment - kickoff)
        # Ties (a :30 kickoff sits between two hours) go to the later hour, as target_hour does.
        if best_gap is None or gap < best_gap or (gap == best_gap and moment > best_time):
            best_index, best_gap, best_time = index, gap, moment
    if best_index is None or best_gap > timedelta(hours=1):
        return None
    values = []
    for name, bounds in zip(HOURLY_VARIABLES, (_TEMP_F, _WIND_MPH, _PRECIP_PROB)):
        series = hourly.get(name)
        if not isinstance(series, list) or best_index >= len(series):
            return None
        number = _number(series[best_index], bounds)
        if number is None:
            return None
        values.append(number)
    return {"forecast_for": best_time, "temp_f": values[0], "wind_mph": values[1],
            "precip_prob": values[2]}


# --------------------------------------------------------------------------------------------
# Storage
# --------------------------------------------------------------------------------------------

def insert_forecast_row(session_factory: Callable[[], Any], *, game_id: str, stadium_id: Optional[str],
                        label: str, fetched_at: datetime, available_at: datetime,
                        picked: Mapping[str, Any]) -> bool:
    """Insert one forecast row in its own short session; True when a new row was written.

    `INSERT ... ON CONFLICT (game_id, lead_label) DO NOTHING`: the first capture wins, so a retry
    or a second worker can never write a duplicate, and the insert-only trigger is never asked to
    update anything.
    """
    stmt = pg_insert(WeatherForecast).values(
        game_id=game_id, stadium_id=stadium_id, lead_label=label,
        fetched_at=fetched_at, available_at=available_at, forecast_for=picked["forecast_for"],
        temp_f=picked["temp_f"], wind_mph=picked["wind_mph"], precip_prob=picked["precip_prob"],
        source=SOURCE,
    ).on_conflict_do_nothing(index_elements=["game_id", "lead_label"])
    db = session_factory()
    try:
        result = db.execute(stmt)
        db.commit()
        return bool(result.rowcount)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


# --------------------------------------------------------------------------------------------
# The leader-gated capture job
# --------------------------------------------------------------------------------------------

async def capture_weather(
    session_factory: Callable[[], Any],
    fetch: Callable[[Venue, datetime], Awaitable[Mapping[str, Any]]],
    now: datetime,
) -> dict:
    """Store a forecast for every upcoming exposed NFL game whose T-24h / T-3h mark is due.

    `fetch(venue, kickoff_utc)` returns the Open-Meteo payload (main.py passes `fetch_forecast`
    bound to a pooled client; tests pass a fake), so no test touches the network.

    Mark-crossed rule (the job runs every 15 minutes and a missed run must not skip a mark): a
    mark is due for a game when no row exists yet for (game, label) AND
    `lower_bound < kickoff - now <= mark`, where `lower_bound` is the next smaller mark, or 75
    minutes for the smallest. With marks 1440 and 180, 'T-24h' is due while
    180 < kickoff - now <= 1440 and 'T-3h' while 75 < kickoff - now <= 180. The 75-minute floor
    keeps a late capture ahead of the live writer's as_of (kickoff minus 60 minutes); below it
    nothing is written and the mark is never retried.

    A row is stamped `fetched_at = available_at = now`. The feature builder filters
    `available_at <= as_of`, so a late capture cannot leak into an earlier prediction.

    Returns counts: considered, due, inserted, skipped_indoor, unknown_venue, no_data, failed.
    A failure for one game is logged with the game id and venue id only (never coordinates or
    URLs) and the loop continues; there is no retry inside a run.
    """
    counts = {"considered": 0, "due": 0, "inserted": 0, "skipped_indoor": 0,
              "unknown_venue": 0, "no_data": 0, "failed": 0}
    if not settings.lab_weather_enabled:
        return counts
    windows = mark_windows(parse_marks(settings.lab_weather_marks_minutes))
    if not windows:
        return counts
    now_u = _aware_utc(now)

    db = session_factory()
    try:
        games = db.execute(
            select(NflverseGame.game_id, NflverseGame.kickoff_utc, NflverseGame.roof,
                   NflverseGame.stadium_id)
            .where(NflverseGame.kickoff_utc > now_u,
                   NflverseGame.kickoff_utc <= now_u + timedelta(days=LOOKAHEAD_DAYS))
            .order_by(NflverseGame.kickoff_utc, NflverseGame.game_id)
        ).all()
        existing = set()
        if games:
            existing = {(r[0], r[1]) for r in db.execute(
                select(WeatherForecast.game_id, WeatherForecast.lead_label)
                .where(WeatherForecast.game_id.in_([g[0] for g in games]))
            ).all()}
    finally:
        db.close()  # end the read transaction before any network call

    work: list[tuple[str, datetime, str, Optional[str], Venue]] = []
    for game_id, kickoff, roof, stadium_id in games:
        counts["considered"] += 1
        venue = get_venue(stadium_id)
        if venue is None:
            counts["unknown_venue"] += 1
            logger.info("lab weather: game %s has an unknown venue, skipped", game_id)
            continue
        if not is_weather_exposed(roof, venue.roof_default):
            counts["skipped_indoor"] += 1
            continue
        ahead = _aware_utc(kickoff) - now_u
        for label, mark, lower in windows:
            if (game_id, label) in existing:
                continue
            if timedelta(minutes=lower) < ahead <= timedelta(minutes=mark):
                work.append((game_id, _aware_utc(kickoff), label, stadium_id, venue))
    counts["due"] = len(work)

    for game_id, kickoff, label, stadium_id, venue in work:
        try:
            payload = await fetch(venue, kickoff)
            picked = pick_hour(payload, kickoff)
            if picked is None:
                counts["no_data"] += 1
                logger.info("lab weather: no usable hour for game %s %s (venue %s)",
                            game_id, label, venue.stadium_id)
                continue
            wrote = insert_forecast_row(
                session_factory, game_id=game_id, stadium_id=stadium_id, label=label,
                fetched_at=now_u, available_at=now_u, picked=picked)
        except Exception as exc:
            # Class name only: the exception text of an HTTP client can carry the request URL.
            counts["failed"] += 1
            logger.warning("lab weather: capture failed for game %s %s venue %s (%s)",
                           game_id, label, venue.stadium_id, type(exc).__name__)
            continue
        counts["inserted"] += int(wrote)
        logger.info("lab weather: game %s %s stored=%s", game_id, label, bool(wrote))

    logger.info("lab weather capture: %s", counts)
    return counts
