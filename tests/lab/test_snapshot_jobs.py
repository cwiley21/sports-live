"""The snapshot jobs end to end on Postgres with fake ESPN and Odds API callables (15-03).

No network: `fetch_odds` is injected (candidates and names come from nflverse rows), and the autouse network blocker stays on.
"""
import logging
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select, text

from src.config import settings
from src.core import odds_history
from src.lab import snapshots
from src.lab.snapshots import snapshot_nfl_odds, snapshot_player_status
from src.models import GameOdds, GameOddsHistory, NflverseGame, PlayerStatusSnapshot
from tests.lab._league import seed_league
from tests.lab._snapshot_helpers import (
    GAME_1, GAME_2, KICKOFF, PAYLOAD, add_players, add_upcoming_games, factory_for,
)

T0 = KICKOFF - timedelta(days=3)  # a Thursday, both unplayed games upcoming


class Clock:
    def __init__(self, at):
        self.at = at

    def naive(self):
        return self.at.astimezone(timezone.utc).replace(tzinfo=None)


@pytest.fixture
def clock(monkeypatch):
    c = Clock(T0)
    monkeypatch.setattr(snapshots, "_utcnow_naive", c.naive)
    monkeypatch.setattr(odds_history, "_utcnow", c.naive)
    return c


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch):
    snapshots.reset_attempts()
    monkeypatch.setattr(settings, "odds_api_key", "test-key")
    monkeypatch.setattr(settings, "lab_odds_snapshot_enabled", True)
    monkeypatch.setattr(settings, "lab_odds_snapshot_interval_minutes", 360)
    monkeypatch.setattr(settings, "lab_odds_snapshot_near_kickoff_marks_minutes", "180,60")
    monkeypatch.setattr(settings, "lab_odds_snapshot_horizon_days", 8)
    monkeypatch.setattr(settings, "lab_odds_snapshot_max_calls_per_run", 16)
    monkeypatch.setattr(settings, "lab_status_snapshot_marks_minutes", "1440,180")
    yield
    snapshots.reset_attempts()


@pytest.fixture
def factory(pg_db_engine):
    return factory_for(pg_db_engine)


@pytest.fixture(autouse=True)
def _fake_names(monkeypatch):
    # seed_league uses made-up team codes, so name resolution is replaced by "Team <code>".
    monkeypatch.setattr(snapshots, "_full_name", lambda code: f"Team {code}")


class Fakes:
    """Fake Odds API. Records calls; payloads can differ per game (found via the home team code)."""

    def __init__(self):
        self.home_to_id = {}
        self.fetch_calls = []
        self.payload = dict(PAYLOAD)
        self.raise_for = {}      # espn_id -> exception to raise from fetch_odds
        self.none_for = set()    # espn_ids for which fetch_odds returns None
        self.stale = False

    async def fetch_odds(self, home, away, sport, *, start_time=None, force_refresh=False):
        espn_id = self.home_to_id[home.split()[-1]]
        self.fetch_calls.append((espn_id, sport, force_refresh))
        if espn_id in self.raise_for:
            raise self.raise_for[espn_id]
        if espn_id in self.none_for:
            return None
        return {**self.payload, "is_stale": self.stale}


def run(factory, fakes, now):
    db = factory()
    try:
        fakes.home_to_id = {h: e for h, e in db.execute(
            select(NflverseGame.home_team, NflverseGame.espn)).all()}
    finally:
        db.close()
    return snapshot_nfl_odds(factory, fakes.fetch_odds, now)


def history_count(db):
    db.rollback()
    return db.execute(select(func.count()).select_from(GameOddsHistory)).scalar_one()


def current(db, game_id):
    db.rollback()
    return db.execute(select(GameOdds).where(GameOdds.game_id == game_id,
                                             GameOdds.sport == "nfl")).scalar_one()


# --- odds ---------------------------------------------------------------------------------------

async def test_history_written_once_per_distinct_payload_but_fetched_at_always_advances(
        lab_db, factory, clock):
    seed_league(lab_db)
    fakes = Fakes()

    first = await run(factory, fakes, T0)
    assert (first["due"], first["fetched"], first["written"]) == (2, 2, 2)
    assert history_count(lab_db) == 2
    fetched_first = current(lab_db, GAME_1).fetched_at
    assert fetched_first == clock.naive()

    # 7 hours later the same line is fetched again: dedupe writes no row, fetched_at still moves
    clock.at = T0 + timedelta(hours=7)
    second = await run(factory, fakes, clock.at)
    assert (second["fetched"], second["written"]) == (2, 0)
    assert history_count(lab_db) == 2
    assert current(lab_db, GAME_1).fetched_at == clock.naive() > fetched_first

    # the line moves: a new history row per game
    clock.at = T0 + timedelta(hours=14)
    fakes.payload["spread"] = -4.5
    third = await run(factory, fakes, clock.at)
    assert (third["fetched"], third["written"]) == (2, 2)
    assert history_count(lab_db) == 4


async def test_stable_line_is_not_refetched_every_tick(lab_db, factory, clock):
    """History goes stale for a stable line; GameOdds.fetched_at keeps the game out of the due list."""
    seed_league(lab_db)
    fakes = Fakes()
    await run(factory, fakes, T0)
    lab_db.execute(text("UPDATE game_odds_history SET fetched_at = fetched_at - interval '5 days'"))
    lab_db.commit()
    fakes.fetch_calls.clear()

    clock.at = T0 + timedelta(minutes=30)
    again = await run(factory, fakes, clock.at)
    assert again["due"] == 0 and fakes.fetch_calls == []

    games, last = snapshots._load_candidates(factory, clock.at, 8)
    assert last[GAME_1] == clock.at - timedelta(minutes=30)  # GameOdds.fetched_at, not the old history


async def test_first_fetch_is_forced_and_later_ones_reuse_the_league_payload(lab_db, factory, clock):
    seed_league(lab_db)
    fakes = Fakes()
    await run(factory, fakes, T0)
    assert fakes.fetch_calls == [(GAME_1, "nfl", True), (GAME_2, "nfl", False)]


async def test_call_cap_is_honoured_and_serves_the_nearest_kickoffs_first(lab_db, factory, clock,
                                                                         monkeypatch):
    add_upcoming_games(lab_db, [(f"9{i}", T0 + timedelta(days=d))
                                for i, d in enumerate((6, 2, 4, 1, 5))])
    monkeypatch.setattr(settings, "lab_odds_snapshot_max_calls_per_run", 3)
    fakes = Fakes()
    counts = await run(factory, fakes, T0)
    assert (counts["due"], counts["attempted"], counts["fetched"]) == (5, 3, 3)
    assert [c[0] for c in fakes.fetch_calls] == ["93", "91", "92"]  # 1, 2 and 4 days out

    # the next tick serves the remaining two, not the same three again
    clock.at = T0 + timedelta(minutes=30)
    fakes.fetch_calls.clear()
    counts = await run(factory, fakes, clock.at)
    assert counts["due"] == 2
    assert sorted(c[0] for c in fakes.fetch_calls) == ["90", "94"]


async def test_a_failing_fetch_does_not_stop_the_loop_and_logs_no_secret(
        lab_db, factory, clock, caplog, monkeypatch):
    secret = "SUPERSECRETKEY987"
    monkeypatch.setattr(settings, "odds_api_key", secret)
    seed_league(lab_db)
    fakes = Fakes()
    fakes.raise_for[GAME_1] = RuntimeError(f"upstream said no: https://x/odds?apiKey={secret}")
    with caplog.at_level(logging.DEBUG, logger="src.lab.snapshots"):
        counts = await run(factory, fakes, T0)
    assert (counts["failed"], counts["fetched"]) == (1, 1)
    assert [c[0] for c in fakes.fetch_calls] == [GAME_1, GAME_2]
    assert fakes.fetch_calls[1][2] is True  # nothing succeeded yet, so the next one is still forced
    assert GAME_1 in caplog.text
    assert secret not in caplog.text and "apiKey" not in caplog.text
    lab_db.rollback()
    assert lab_db.execute(select(GameOdds.game_id)).scalars().all() == [GAME_2]


async def test_a_failed_game_is_not_retried_every_tick(lab_db, factory, clock):
    seed_league(lab_db)
    fakes = Fakes()
    fakes.raise_for[GAME_1] = RuntimeError("boom")
    await run(factory, fakes, T0)
    fakes.fetch_calls.clear()
    clock.at = T0 + timedelta(minutes=30)
    await run(factory, fakes, clock.at)
    assert fakes.fetch_calls == []  # neither the failed game nor the stored one is due again yet


async def test_skipped_no_key_when_fetch_returns_none_without_a_key(lab_db, factory, clock,
                                                                    monkeypatch):
    monkeypatch.setattr(settings, "odds_api_key", None)
    seed_league(lab_db)
    fakes = Fakes()
    fakes.none_for = {GAME_1, GAME_2}
    counts = await run(factory, fakes, T0)
    assert counts["skipped_no_key"] == 2 and counts["fetched"] == 0 and counts["written"] == 0
    assert len(fakes.fetch_calls) == 1  # no key: the remaining games are not even tried
    assert history_count(lab_db) == 0


async def test_none_with_a_key_means_no_price_yet_and_the_loop_continues(lab_db, factory, clock):
    seed_league(lab_db)
    fakes = Fakes()
    fakes.none_for = {GAME_1}
    counts = await run(factory, fakes, T0)
    assert (counts["no_odds"], counts["fetched"], counts["skipped_no_key"]) == (1, 1, 0)
    assert [c[0] for c in fakes.fetch_calls] == [GAME_1, GAME_2]


async def test_a_stale_last_known_good_payload_is_not_stored(lab_db, factory, clock):
    seed_league(lab_db)
    fakes = Fakes()
    fakes.stale = True
    counts = await run(factory, fakes, T0)
    assert counts["failed"] == 2 and counts["fetched"] == 0
    assert history_count(lab_db) == 0


async def test_disabled_flag_does_nothing(lab_db, factory, clock, monkeypatch):
    monkeypatch.setattr(settings, "lab_odds_snapshot_enabled", False)
    seed_league(lab_db)
    fakes = Fakes()
    counts = await run(factory, fakes, T0)
    assert counts["due"] == 0 and fakes.fetch_calls == []


async def test_played_games_and_other_sports_are_ignored(lab_db, factory, clock):
    seed_league(lab_db)
    fakes = Fakes()
    await run(factory, fakes, T0)
    assert {c[0] for c in fakes.fetch_calls} == {GAME_1, GAME_2}  # the 10 played games are state 'post'


# --- player status ------------------------------------------------------------------------------

def status_rows(db, label="T-24h"):
    db.rollback()
    return db.execute(select(PlayerStatusSnapshot).where(PlayerStatusSnapshot.label == label)
                      .order_by(PlayerStatusSnapshot.game_id, PlayerStatusSnapshot.player_id)).scalars().all()


def test_status_snapshot_is_idempotent_on_a_second_run(lab_db, factory):
    seed_league(lab_db)
    add_players(lab_db)
    now = KICKOFF - timedelta(hours=20)
    assert snapshot_player_status(factory, now) == 4
    assert snapshot_player_status(factory, now) == 0
    assert snapshot_player_status(factory, now + timedelta(hours=1)) == 0
    assert len(status_rows(lab_db)) == 4


def test_player_without_a_status_row_is_stored_with_nulls_not_active(lab_db, factory):
    seed_league(lab_db)
    ids = add_players(lab_db)
    snapshot_player_status(factory, KICKOFF - timedelta(hours=20))
    by_player = {r.player_id: r for r in status_rows(lab_db) if r.game_id == GAME_1}
    nothing = by_player[ids.aaa_none]
    assert nothing.roster_status is None and nothing.injury_status is None
    assert nothing.injury_detail is None and nothing.source_updated_at is None
    hurt = by_player[ids.aaa_status]
    assert (hurt.injury_status, hurt.injury_detail, hurt.roster_status) == ("Questionable", "knee", "active")
    assert hurt.source_updated_at == datetime(2024, 9, 20, 15, 30, tzinfo=timezone.utc)
    assert by_player[ids.ddd].roster_status == "ir"


def test_stored_game_id_is_the_espn_id_and_every_rostered_player_is_kept(lab_db, factory):
    seed_league(lab_db)
    ids = add_players(lab_db)
    now = KICKOFF - timedelta(hours=20)
    snapshot_player_status(factory, now)
    rows = status_rows(lab_db)
    assert {r.game_id for r in rows} == {GAME_1, GAME_2}  # ESPN ids, not 2024_03_AAA_DDD
    assert {r.player_id for r in rows if r.game_id == GAME_1} == {ids.aaa_status, ids.aaa_none, ids.ddd}
    assert {r.player_id for r in rows if r.game_id == GAME_2} == {ids.bbb}
    assert all(r.snapshot_at == now for r in rows)


def test_status_rows_are_insert_only(lab_db, factory):
    seed_league(lab_db)
    add_players(lab_db)
    snapshot_player_status(factory, KICKOFF - timedelta(hours=20))
    from sqlalchemy.exc import DBAPIError
    with pytest.raises(DBAPIError):
        with lab_db.begin_nested():
            lab_db.execute(text("UPDATE player_status_snapshots SET roster_status = 'active'"))


def test_new_status_rows_carry_team_and_position_at_capture(lab_db, factory):
    seed_league(lab_db)
    add_players(lab_db)
    lab_db.execute(text("UPDATE players SET position_abbr = 'QB' WHERE espn_id = '1001'"))
    lab_db.commit()
    snapshot_player_status(factory, KICKOFF - timedelta(hours=20))
    rows = [r for r in status_rows(lab_db) if r.game_id == GAME_1]
    assert rows and all(r.team_abbr in ("AAA", "DDD") for r in rows)  # GAME_1 is AAA @ DDD
    assert {r.team_abbr for r in rows} == {"AAA", "DDD"}
    assert {r.position_abbr for r in rows if r.team_abbr == "AAA"} >= {"QB"}
