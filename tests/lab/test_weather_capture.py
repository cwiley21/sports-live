"""The forecast capture job on Postgres with a fake fetch (15-04 Task 2).

No network: `fetch(venue, kickoff_utc)` is injected and the autouse network blocker stays on.
seed_league gives two unplayed games (2024 week 3, kickoff 2024-09-22 17:00 UTC); the helper below
points them at real venue ids because the league's own `STD_*` stadium ids are not in VENUES.
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update

from src.config import settings
from src.lab.venues import get_venue
from src.lab.weather import capture_weather, insert_forecast_row
from src.models import NflverseGame, WeatherForecast
from src.providers.base import ProviderTransientError
from tests.lab._league import seed_league
from tests.lab._snapshot_helpers import factory_for

KICKOFF = datetime(2024, 9, 22, 17, 0, tzinfo=timezone.utc)
G1, G2 = "2024_03_AAA_DDD", "2024_03_BBB_CCC"  # the two unplayed games in the mini league


def at(minutes_before_kickoff):
    return KICKOFF - timedelta(minutes=minutes_before_kickoff)


def payload_for(kickoff, temp=61.5):
    """A response in the real shape: 24 hourly entries for the kickoff date, values vary by hour."""
    day = kickoff.strftime("%Y-%m-%d")
    return {"hourly": {
        "time": [f"{day}T{h:02d}:00" for h in range(24)],
        "temperature_2m": [temp + h for h in range(24)],
        "wind_speed_10m": [5.0 + h / 2 for h in range(24)],
        "precipitation_probability": [min(h * 4, 100) for h in range(24)],
    }}


class FakeFetch:
    def __init__(self, fail_for=(), payload=None):
        self.calls = []
        self.fail_for = set(fail_for)
        self.payload = payload

    async def __call__(self, venue, kickoff_utc):
        self.calls.append((venue.stadium_id, kickoff_utc))
        if venue.stadium_id in self.fail_for:
            raise ProviderTransientError("open_meteo upstream status 503 (x)")
        return self.payload if self.payload is not None else payload_for(kickoff_utc)


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    monkeypatch.setattr(settings, "lab_weather_enabled", True)
    monkeypatch.setattr(settings, "lab_weather_marks_minutes", "1440,180")


@pytest.fixture
def factory(pg_db_engine):
    return factory_for(pg_db_engine)


@pytest.fixture
def league(lab_db):
    seed = seed_league(lab_db)
    # G1 at Baltimore (outdoors), G2 at Chicago (outdoors): both are in VENUES.
    for game_id, stadium in ((G1, "BAL00"), (G2, "CHI98")):
        lab_db.execute(update(NflverseGame).where(NflverseGame.game_id == game_id)
                       .values(stadium_id=stadium, roof="outdoors"))
    lab_db.commit()
    return seed


def run(factory, fetch, now):
    return asyncio.run(capture_weather(factory, fetch, now))


def rows(db):
    db.rollback()  # see rows committed by other sessions
    return db.execute(select(WeatherForecast).order_by(WeatherForecast.game_id,
                                                       WeatherForecast.lead_label)).scalars().all()


def test_game_at_t_minus_24h_gets_one_row(league, factory, lab_db):
    fetch = FakeFetch()
    now = at(20 * 60)
    counts = run(factory, fetch, now)
    assert counts["considered"] == 2 and counts["due"] == 2 and counts["inserted"] == 2
    got = rows(lab_db)
    assert [(r.game_id, r.lead_label) for r in got] == [(G1, "T-24h"), (G2, "T-24h")]
    row = got[0]
    assert row.source == "open_meteo" and row.stadium_id == "BAL00"
    assert row.forecast_for == KICKOFF  # the hour of kickoff, tz-aware
    assert (row.temp_f, row.wind_mph, row.precip_prob) == (61.5 + 17, 5.0 + 8.5, 68.0)
    assert row.fetched_at == now and row.available_at == now


def test_running_twice_inserts_nothing_new(league, factory, lab_db):
    run(factory, FakeFetch(), at(20 * 60))
    again = FakeFetch()
    counts = run(factory, again, at(19 * 60))
    assert counts["inserted"] == 0 and counts["due"] == 0
    assert again.calls == []  # nothing is due, so nothing is fetched
    assert len(rows(lab_db)) == 2


def test_first_capture_wins_when_a_row_already_exists(league, factory, lab_db):
    picked = {"forecast_for": KICKOFF, "temp_f": 50.0, "wind_mph": 3.0, "precip_prob": 0.0}
    kwargs = dict(game_id=G1, stadium_id="BAL00", label="T-24h", fetched_at=at(1000),
                  available_at=at(1000), picked=picked)
    assert insert_forecast_row(factory, **kwargs) is True
    assert insert_forecast_row(factory, **{**kwargs, "picked": {**picked, "temp_f": 99.0}}) is False
    only = [r for r in rows(lab_db) if r.game_id == G1]
    assert len(only) == 1 and only[0].temp_f == 50.0


def test_t_minus_3h_mark_is_separate_from_the_t_minus_24h_mark(league, factory, lab_db):
    run(factory, FakeFetch(), at(20 * 60))
    counts = run(factory, FakeFetch(), at(150))
    assert counts["inserted"] == 2
    assert sorted((r.game_id, r.lead_label) for r in rows(lab_db)) == [
        (G1, "T-24h"), (G1, "T-3h"), (G2, "T-24h"), (G2, "T-3h")]


def test_only_the_3h_mark_is_due_inside_the_last_three_hours(league, factory, lab_db):
    run(factory, FakeFetch(), at(150))
    assert [r.lead_label for r in rows(lab_db)] == ["T-3h", "T-3h"]


@pytest.mark.parametrize("roof, stadium", [
    ("dome", "BAL00"),        # schedule says dome: wins over the venue default
    ("closed", "DAL00"),      # retractable roof closed for the game
    (None, "DET00"),          # no schedule value: the venue default is a dome
    (None, "PHO00"),          # no schedule value and a retractable roof: not exposed, never guessed
])
def test_dome_and_closed_games_get_no_weather(league, factory, lab_db, roof, stadium):
    lab_db.execute(update(NflverseGame).where(NflverseGame.game_id == G1)
                   .values(roof=roof, stadium_id=stadium))
    lab_db.commit()
    fetch = FakeFetch()
    counts = run(factory, fetch, at(20 * 60))
    assert counts["skipped_indoor"] == 1 and counts["inserted"] == 1
    assert [r.game_id for r in rows(lab_db)] == [G2]
    assert all(call[0] != stadium for call in fetch.calls)


def test_open_roof_game_at_a_retractable_stadium_is_captured(league, factory, lab_db):
    lab_db.execute(update(NflverseGame).where(NflverseGame.game_id == G1)
                   .values(roof="open", stadium_id="DAL00"))
    lab_db.commit()
    run(factory, FakeFetch(), at(20 * 60))
    assert G1 in {r.game_id for r in rows(lab_db)}


def test_unknown_stadium_is_skipped_and_counted(league, factory, lab_db):
    lab_db.execute(update(NflverseGame).where(NflverseGame.game_id == G1).values(stadium_id="ZZZ99"))
    lab_db.execute(update(NflverseGame).where(NflverseGame.game_id == G2).values(stadium_id=None))
    lab_db.commit()
    fetch = FakeFetch()
    counts = run(factory, fetch, at(20 * 60))
    assert counts["unknown_venue"] == 2 and counts["inserted"] == 0
    assert fetch.calls == [] and rows(lab_db) == []


def test_a_failing_fetch_is_survived_and_logged_without_coordinates(league, factory, lab_db, caplog):
    fetch = FakeFetch(fail_for={"BAL00"})
    with caplog.at_level(logging.INFO):
        counts = run(factory, fetch, at(20 * 60))
    assert counts["failed"] == 1 and counts["inserted"] == 1
    assert [r.game_id for r in rows(lab_db)] == [G2]
    text = caplog.text
    assert G1 in text and "BAL00" in text  # game id and venue id are logged
    for venue_id in ("BAL00", "CHI98"):
        v = get_venue(venue_id)
        for coordinate in (f"{v.lat:.2f}", f"{abs(v.lon):.2f}", str(v.lat), str(v.lon)):
            assert coordinate not in text
    assert "http" not in text.lower()


def test_failed_game_is_retried_on_the_next_tick(league, factory, lab_db):
    run(factory, FakeFetch(fail_for={"BAL00"}), at(20 * 60))
    counts = run(factory, FakeFetch(), at(20 * 60 - 15))
    assert counts["inserted"] == 1 and counts["due"] == 1
    assert {r.game_id for r in rows(lab_db)} == {G1, G2}


def test_unusable_payload_writes_no_row(league, factory, lab_db):
    counts = run(factory, FakeFetch(payload={"hourly": {"time": []}}), at(20 * 60))
    assert counts["no_data"] == 2 and counts["inserted"] == 0
    assert rows(lab_db) == []


def test_rows_are_knowable_before_kickoff(league, factory, lab_db):
    run(factory, FakeFetch(), at(20 * 60))
    run(factory, FakeFetch(), at(100))
    got = rows(lab_db)
    assert len(got) == 4
    kickoffs = {g.game_id: g.kickoff_utc for g in lab_db.execute(select(NflverseGame)).scalars()}
    for r in got:
        assert r.available_at <= r.fetched_at
        assert r.available_at < kickoffs[r.game_id]
        assert r.fetched_at < kickoffs[r.game_id]


def test_late_first_capture_still_writes_the_24h_row_exactly_once(league, factory, lab_db):
    """The job first runs 20 h before kickoff: the T-24h mark was crossed earlier (a skipped tick)."""
    run(factory, FakeFetch(), at(20 * 60))
    run(factory, FakeFetch(), at(20 * 60 - 15))
    run(factory, FakeFetch(), at(20 * 60 - 30))
    assert [(r.game_id, r.lead_label) for r in rows(lab_db)] == [(G1, "T-24h"), (G2, "T-24h")]


def test_before_the_24h_mark_nothing_is_due(league, factory, lab_db):
    fetch = FakeFetch()
    counts = run(factory, fetch, at(1441))
    assert counts["due"] == 0 and fetch.calls == [] and rows(lab_db) == []
    assert run(factory, fetch, at(1440))["inserted"] == 2  # the mark itself is inclusive


def test_capture_below_the_lower_bound_writes_nothing_and_is_not_retried(league, factory, lab_db):
    fetch = FakeFetch()
    assert run(factory, fetch, at(70))["due"] == 0  # 70 minutes before kickoff: below the 75 floor
    assert run(factory, fetch, at(60))["due"] == 0
    assert run(factory, fetch, at(5))["due"] == 0
    assert fetch.calls == [] and rows(lab_db) == []


def test_floor_boundary_is_exclusive_at_75_and_inclusive_just_above(league, factory, lab_db):
    fetch = FakeFetch()
    assert run(factory, fetch, at(75))["due"] == 0
    assert run(factory, fetch, at(76))["inserted"] == 2
    assert {r.lead_label for r in rows(lab_db)} == {"T-3h"}


def test_games_outside_the_lookahead_and_finished_games_are_not_considered(league, factory, lab_db):
    fetch = FakeFetch()
    counts = run(factory, fetch, KICKOFF - timedelta(days=5))
    assert counts["considered"] == 0 and fetch.calls == []
    after = run(factory, fetch, KICKOFF + timedelta(hours=1))
    assert after["considered"] == 0 and rows(lab_db) == []


def test_disabled_setting_does_nothing(league, factory, lab_db, monkeypatch):
    monkeypatch.setattr(settings, "lab_weather_enabled", False)
    fetch = FakeFetch()
    counts = run(factory, fetch, at(20 * 60))
    assert sum(counts.values()) == 0 and fetch.calls == [] and rows(lab_db) == []


def test_no_session_is_open_during_the_fetch(league, pg_db_engine):
    """13.1 kills transactions idle for 60 s: the capture must hold none while it waits on the network."""
    from sqlalchemy import text
    from sqlalchemy.orm import sessionmaker

    factory = sessionmaker(bind=pg_db_engine, expire_on_commit=False)
    open_during_fetch = []

    async def fetch(venue, kickoff_utc):
        with pg_db_engine.connect() as probe:
            n = probe.execute(text(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                "AND pid <> pg_backend_pid() AND state = 'idle in transaction'")).scalar()
        open_during_fetch.append(n)
        return payload_for(kickoff_utc)

    asyncio.run(capture_weather(factory, fetch, at(20 * 60)))
    assert open_during_fetch and all(n == 0 for n in open_during_fetch)
