"""ESPN bio backfill: batching, attempt stamping, no retry loops, no network."""
from datetime import date, datetime, timedelta

import httpx
import pytest

from src.ingest.parse_util import fold_name
from src.models import Player
from src.nba_analytics import bio
from tests._admin_helpers import make_engine_session

NOW = datetime(2026, 11, 17, 12, 0, 0)


def _p(espn_id, sport="nba", birth=None, fetched=None, team="14"):
    name = f"Bio Person {espn_id}"
    return Player(espn_id=espn_id, sport=sport, name=name, search_name=fold_name(name),
                  birth_date=birth, bio_fetched_at=fetched, current_team_id=team)


@pytest.fixture
def db():
    _, factory = make_engine_session()
    s = factory()
    yield s
    s.close()


class Fetcher:
    def __init__(self, table):
        self.table, self.calls = table, []

    def __call__(self, espn_id):
        self.calls.append(espn_id)
        value = self.table.get(espn_id, None)
        if isinstance(value, Exception):
            raise value
        return value


def _get(db, espn_id):
    db.expire_all()
    return db.query(Player).filter_by(espn_id=espn_id, sport="nba").one()


def test_fills_birth_date_and_stamps_attempt(db):
    db.add_all([_p("1"), _p("2"), _p("3")])
    db.commit()
    fetch = Fetcher({"1": {"birth_date": date(1999, 2, 28)}, "2": date(1990, 1, 2),
                     "3": {"birth_date": None}})
    counts = bio.backfill_bios(db, fetch, limit=25, now=NOW)
    db.commit()
    assert counts == {"selected": 3, "filled": 2, "not_found": 1, "errors": 0}
    assert _get(db, "1").birth_date == date(1999, 2, 28)
    assert _get(db, "2").birth_date == date(1990, 1, 2)
    assert _get(db, "3").birth_date is None
    assert all(_get(db, i).bio_fetched_at == NOW for i in "123")


def test_limit_bounds_the_batch_and_team_players_go_first(db):
    db.add_all([_p("10", team=None), _p("11"), _p("12"), _p("13")])
    db.commit()
    fetch = Fetcher({})
    counts = bio.backfill_bios(db, fetch, limit=2, now=NOW)
    assert counts["selected"] == 2
    assert fetch.calls == ["11", "12"]  # the player with no team waits


def test_error_and_missing_bio_never_abort_and_are_not_retried(db):
    db.add_all([_p("20"), _p("21"), _p("22")])
    db.commit()
    fetch = Fetcher({"20": RuntimeError("boom"), "21": None, "22": {"birth_date": date(1995, 5, 5)}})
    counts = bio.backfill_bios(db, fetch, limit=25, now=NOW)
    db.commit()
    assert counts == {"selected": 3, "filled": 1, "not_found": 1, "errors": 1}
    assert _get(db, "20").bio_fetched_at == NOW and _get(db, "20").birth_date is None

    # same day, then 29 days later: the two unresolved players are not selected again
    again = Fetcher({})
    for later in (NOW + timedelta(hours=1), NOW + timedelta(days=29)):
        assert bio.backfill_bios(db, again, limit=25, now=later)["selected"] == 0
    assert again.calls == []

    # past 30 days they are tried again
    retry = Fetcher({"20": {"birth_date": date(1992, 3, 3)}})
    counts = bio.backfill_bios(db, retry, limit=25, now=NOW + timedelta(days=31))
    assert counts["selected"] == 2 and counts["filled"] == 1
    assert sorted(retry.calls) == ["20", "21"]


def test_untouched_players_and_second_run_selects_zero(db):
    db.add_all([_p("30", birth=date(1980, 1, 1)), _p("31", sport="nfl"), _p("32")])
    db.commit()
    fetch = Fetcher({"32": {"birth_date": date(2000, 2, 2)}})
    counts = bio.backfill_bios(db, fetch, limit=25, now=NOW)
    assert counts["selected"] == 1 and fetch.calls == ["32"]
    assert _get(db, "30").birth_date == date(1980, 1, 1) and _get(db, "30").bio_fetched_at is None
    db.expire_all()
    nfl = db.query(Player).filter_by(espn_id="31", sport="nfl").one()
    assert nfl.bio_fetched_at is None
    db.commit()
    again = Fetcher({})
    assert bio.backfill_bios(db, again, limit=25, now=NOW)["selected"] == 0
    assert again.calls == []


def test_implausible_dates_are_not_stored(db):
    db.add_all([_p("40"), _p("41")])
    db.commit()
    fetch = Fetcher({"40": {"birth_date": date(1850, 1, 1)}, "41": {"birth_date": date(2999, 1, 1)}})
    counts = bio.backfill_bios(db, fetch, limit=25, now=NOW)
    assert counts == {"selected": 2, "filled": 0, "not_found": 2, "errors": 0}
    assert _get(db, "40").birth_date is None


def test_three_step_api_does_not_need_a_session_for_fetching(db):
    db.add(_p("50"))
    db.commit()
    targets = bio.select_bio_targets(db, 5, NOW)
    results = bio.fetch_bios(targets, Fetcher({"50": {"birth_date": date(1991, 1, 1)}}))
    assert [r.outcome for r in results] == ["filled"]
    assert bio.apply_bios(db, results, NOW)["filled"] == 1


def test_backfill_does_not_commit(db):
    db.add(_p("60"))
    db.commit()
    bio.backfill_bios(db, Fetcher({"60": {"birth_date": date(1991, 1, 1)}}), now=NOW)
    db.rollback()
    assert _get(db, "60").birth_date is None  # the caller (job runner) owns the commit


def test_default_fetch_bio_with_mock_transport_only(db):
    """The factory is exercised only through an in-process transport; no network."""
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.path.endswith("/404"):
            return httpx.Response(404)
        return httpx.Response(200, json={"athlete": {"dateOfBirth": "1999-02-28T08:00Z"}})

    fetch = bio.default_fetch_bio(min_interval=0, transport=httpx.MockTransport(handler))
    assert fetch("12345")["birth_date"] == date(1999, 2, 28)
    assert fetch("404") is None
    assert "/basketball/nba/athletes/12345" in seen[0]
    with pytest.raises(ValueError):
        fetch("../etc")


def test_fetch_bios_closes_the_fetcher_even_when_a_lookup_blows_up(db):
    """WR-04: the HTTP client behind the fetcher is released on every run."""
    db.add_all([_p("70"), _p("71")])
    db.commit()
    closed = []

    def fetch(espn_id):
        if espn_id == "70":
            raise RuntimeError("boom")
        return {"birth_date": date(1991, 1, 1)}

    fetch.close = lambda: closed.append(1)
    results = bio.fetch_bios(bio.select_bio_targets(db, 5, NOW), fetch)
    assert sorted(r.outcome for r in results) == ["error", "filled"] and closed == [1]


def test_default_fetch_bio_close_releases_the_client():
    fetch = bio.default_fetch_bio(min_interval=0, transport=httpx.MockTransport(lambda r: httpx.Response(404)))
    assert callable(fetch.close)
    fetch.close()
    with pytest.raises(RuntimeError):  # httpx: the client is closed and cannot send again
        fetch("12345")


def test_fetch_bios_stops_starting_lookups_at_the_wall_clock_deadline(db):
    """WR-04: a slow batch ends inside the job lease; unreached players stay eligible."""
    db.add_all([_p(str(80 + i)) for i in range(5)])
    db.commit()
    targets = bio.select_bio_targets(db, 5, NOW)
    ticks = iter(range(0, 1000, 50))  # the fake clock advances 50 s per reading
    seen = []

    def fetch(espn_id):
        seen.append(espn_id)
        return {"birth_date": date(1991, 1, 1)}

    results = bio.fetch_bios(targets, fetch, deadline_seconds=120.0, clock=lambda: float(next(ticks)))
    assert len(results) == len(seen) == 2 and len(results) < len(targets)
    bio.apply_bios(db, results, NOW)
    assert len(bio.select_bio_targets(db, 25, NOW)) == 3  # the three not reached are picked up next run
    assert bio.BATCH_DEADLINE_SECONDS + 20.0 + 0.5 < 300  # + one slow lookup still fits the job lease
