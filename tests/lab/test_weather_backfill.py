"""The historical-forecast backfill, offline (15-04 Task 3).

A fake `fetch` stands in for Open-Meteo; one test drives the real CLI path through an
httpx.MockTransport to prove it asks the HISTORICAL endpoint. The autouse network blocker stays on.
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select, update

from src.lab import weather_backfill
from src.lab.weather_backfill import Throttle, backfill_weather, build_parser, main
from src.models import NflverseGame, WeatherForecast
from src.providers.base import ProviderTransientError
from tests.lab._league import seed_league
from tests.lab._snapshot_helpers import factory_for

NOW = datetime(2025, 1, 5, 12, 0, tzinfo=timezone.utc)
VENUE_FOR_HOME = {"AAA": "BAL00", "BBB": "CHI98", "CCC": "DEN00", "DDD": "DET00"}  # DET00 is a dome


def payload_for(kickoff):
    day = kickoff.strftime("%Y-%m-%d")
    return {"hourly": {
        "time": [f"{day}T{h:02d}:00" for h in range(24)],
        "temperature_2m": [40.0 + h for h in range(24)],
        "wind_speed_10m": [3.0 + h for h in range(24)],
        "precipitation_probability": [min(h * 3, 100) for h in range(24)],
    }}


class FakeFetch:
    def __init__(self, payload=None, fail=None):
        self.calls, self.payload, self.fail = [], payload, fail

    async def __call__(self, venue, kickoff_utc):
        self.calls.append((venue.stadium_id, kickoff_utc))
        if self.fail is not None:
            raise self.fail
        return self.payload if self.payload is not None else payload_for(kickoff_utc)


class FakeClock:
    """Seconds clock whose sleep() advances it, so the throttle runs instantly."""

    def __init__(self):
        self.t = 0.0
        self.calls = []

    def now(self):
        return self.t

    async def sleep(self, seconds):
        self.t += seconds

    def stamp(self):
        self.calls.append(self.t)


@pytest.fixture
def factory(pg_db_engine):
    return factory_for(pg_db_engine)


@pytest.fixture
def league(lab_db):
    seed = seed_league(lab_db)
    for home, stadium in VENUE_FOR_HOME.items():
        roof = "dome" if stadium == "DET00" else "outdoors"
        lab_db.execute(update(NflverseGame).where(NflverseGame.home_team == home)
                       .values(stadium_id=stadium, roof=roof))
    lab_db.commit()
    seed.n_total = len(seed.fixtures)
    seed.n_indoor = sum(1 for fx in seed.fixtures if fx["home"] == "DDD")
    seed.n_exposed = seed.n_total - seed.n_indoor
    return seed


def fast_throttle():
    clock = FakeClock()
    return Throttle(3000, clock=clock.now, sleep=clock.sleep), clock


def run(factory, fetch, **kwargs):
    throttle, _ = fast_throttle()
    kwargs.setdefault("throttle", throttle)
    kwargs.setdefault("from_season", 2023)
    kwargs.setdefault("to_season", 2024)
    kwargs.setdefault("clock", lambda: NOW)
    return asyncio.run(backfill_weather(factory, fetch, **kwargs))


def rows(db):
    db.rollback()
    return db.execute(select(WeatherForecast).order_by(WeatherForecast.game_id)).scalars().all()


def test_backfill_inserts_hist_rows_with_honest_timestamps(league, factory, lab_db):
    fetch = FakeFetch()
    counts = run(factory, fetch)
    assert counts["considered"] == league.n_total
    assert counts["skipped_indoor"] == league.n_indoor
    assert counts["inserted"] == counts["attempted"] == len(fetch.calls) == league.n_exposed
    assert counts["failures"] == 0 and counts["aborted"] is False
    got = rows(lab_db)
    assert len(got) == league.n_exposed
    kickoffs = {g.game_id: g.kickoff_utc for g in lab_db.execute(select(NflverseGame)).scalars()}
    for r in got:
        assert r.lead_label == "hist" and r.source == "open_meteo"
        assert r.forecast_for == kickoffs[r.game_id]  # the kickoff hour
        assert r.available_at == r.forecast_for - timedelta(hours=6)
        assert r.available_at < kickoffs[r.game_id]  # knowable before kickoff (R-07)
        assert r.fetched_at == NOW  # when we downloaded it, not when it was knowable
        assert (r.temp_f, r.wind_mph) == (40.0 + 17, 3.0 + 17)


def test_indoor_games_are_skipped_and_never_fetched(league, factory, lab_db):
    fetch = FakeFetch()
    run(factory, fetch)
    assert all(stadium != "DET00" for stadium, _ in fetch.calls)
    indoor_ids = {fx["game_id"] for fx in league.fixtures if fx["home"] == "DDD"}
    assert indoor_ids and not indoor_ids & {r.game_id for r in rows(lab_db)}


def test_second_run_is_a_no_op(league, factory, lab_db):
    run(factory, FakeFetch())
    again = FakeFetch()
    counts = run(factory, again)
    assert counts["inserted"] == 0 and counts["attempted"] == 0
    assert counts["already_done"] == league.n_exposed
    assert again.calls == []
    assert len(rows(lab_db)) == league.n_exposed


def test_a_stopped_run_resumes_where_it_left_off(league, factory, lab_db):
    first = run(factory, FakeFetch(), limit=3)
    assert first["attempted"] == 3 and first["inserted"] == 3
    second = run(factory, FakeFetch())
    assert second["already_done"] == 3
    assert second["inserted"] == league.n_exposed - 3
    assert len(rows(lab_db)) == league.n_exposed  # no duplicates, nothing missed


def test_seasons_before_2022_are_rejected_with_a_clear_message(league, factory):
    with pytest.raises(ValueError, match="2022"):
        run(factory, FakeFetch(), from_season=2021)


def test_reversed_range_is_rejected(league, factory):
    with pytest.raises(ValueError):
        run(factory, FakeFetch(), from_season=2024, to_season=2023)


def test_cli_rejects_pre_2022_and_help_mentions_the_flags(capsys):
    assert main(["--from-season", "2019", "--to-season", "2025"]) == 2
    err = capsys.readouterr().err
    assert "2022" in err and "archive" in err
    with pytest.raises(SystemExit) as stop:
        build_parser().parse_args(["--help"])
    assert stop.value.code == 0
    out = capsys.readouterr().out
    assert "--from-season" in out and "--to-season" in out and "--limit" in out


def test_games_without_a_usable_hour_are_counted_not_stored(league, factory, lab_db):
    counts = run(factory, FakeFetch(payload={"hourly": {"time": []}}))
    assert counts["skipped_no_data"] == league.n_exposed and counts["inserted"] == 0
    assert rows(lab_db) == []


def test_unknown_stadium_is_counted_and_skipped(league, factory, lab_db):
    lab_db.execute(update(NflverseGame).where(NflverseGame.home_team == "AAA").values(stadium_id="ZZZ99"))
    lab_db.commit()
    counts = run(factory, FakeFetch())
    assert counts["unknown_venue"] > 0
    assert counts["inserted"] == league.n_exposed - counts["unknown_venue"]


def test_failure_streak_stops_the_run_and_keeps_what_was_stored(league, factory, lab_db, caplog):
    boom = ProviderTransientError("open_meteo upstream status 503 (BAL00)")
    with caplog.at_level(logging.INFO):
        counts = run(factory, FakeFetch(fail=boom), max_consecutive_failures=3)
    assert counts["aborted"] is True and counts["failures"] == 3 and counts["attempted"] == 3
    assert rows(lab_db) == []
    text = caplog.text
    assert "ProviderTransientError" in text and "http" not in text.lower()
    for coordinate in ("39.27", "76.62"):
        assert coordinate not in text


def test_a_success_resets_the_failure_streak(league, factory, lab_db):
    class Flaky(FakeFetch):
        async def __call__(self, venue, kickoff_utc):
            self.calls.append(venue.stadium_id)
            if len(self.calls) % 2 == 1:
                raise ProviderTransientError("x")
            return payload_for(kickoff_utc)

    counts = run(factory, Flaky(), max_consecutive_failures=2)
    assert counts["aborted"] is False
    assert counts["failures"] > 0 and counts["inserted"] > 0
    assert counts["failures"] + counts["inserted"] == counts["attempted"] == league.n_exposed


def test_throttle_never_exceeds_the_hourly_cap():
    clock = FakeClock()
    cap = 20
    throttle = Throttle(cap, clock=clock.now, sleep=clock.sleep)

    async def go():
        for _ in range(500):
            await throttle.wait()
            clock.stamp()

    asyncio.run(go())
    stamps = clock.calls
    assert len(stamps) == 500
    for i, start in enumerate(stamps):  # any half-open one-hour window starting at a call
        in_window = [t for t in stamps[i:] if t < start + 3600]
        assert len(in_window) <= cap
    gaps = [b - a for a, b in zip(stamps, stamps[1:])]
    assert min(gaps) >= 3600 / cap - 1e-9  # evenly spaced: no burst either


def test_throttle_does_not_wait_when_calls_are_already_slow():
    clock = FakeClock()
    throttle = Throttle(3600, clock=clock.now, sleep=clock.sleep)  # 1 second apart

    async def go():
        await throttle.wait()
        clock.t += 10  # the call itself took longer than the spacing
        before = clock.t
        await throttle.wait()
        return before

    assert asyncio.run(go()) == clock.t  # no extra sleep was added


def test_backfill_spreads_its_calls_with_the_throttle(league, factory):
    clock = FakeClock()
    throttle = Throttle(1800, clock=clock.now, sleep=clock.sleep)  # one call per 2 seconds
    stamps = []

    class Stamped(FakeFetch):
        async def __call__(self, venue, kickoff_utc):
            stamps.append(clock.t)
            return await super().__call__(venue, kickoff_utc)

    run(factory, Stamped(), throttle=throttle)
    assert len(stamps) == league.n_exposed
    assert all(b - a >= 2.0 - 1e-9 for a, b in zip(stamps, stamps[1:]))


def test_cli_path_asks_the_historical_endpoint(league, factory, lab_db, monkeypatch):
    """`_run` wires fetch_forecast(historical=True): the request goes to the archive host."""
    from contextlib import asynccontextmanager
    from src.core import database, upstream

    hosts = []

    def handler(request: httpx.Request):
        hosts.append(request.url.host)
        day = request.url.params["start_date"]
        kickoff = datetime.fromisoformat(day + "T17:00:00+00:00")
        return httpx.Response(200, json=payload_for(kickoff))

    @asynccontextmanager
    async def fake_client(*, timeout=5.0, provider="espn"):
        assert provider == "open_meteo"
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            yield client

    monkeypatch.setattr(upstream, "upstream_client", fake_client)
    monkeypatch.setattr(database, "SessionLocal", factory)
    monkeypatch.setattr(weather_backfill.settings, "lab_weather_backfill_max_calls_per_hour", 3_600_000)
    args = SimpleNamespace(from_season=2023, to_season=2024, limit=2)
    counts = asyncio.run(weather_backfill._run(args))
    assert counts["inserted"] == 2
    assert hosts == ["historical-forecast-api.open-meteo.com"] * 2
