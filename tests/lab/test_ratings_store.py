"""Stored weekly rating fits: idempotence, staleness, round trip, races and the X-1 session rule."""
import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, insert, select
from sqlalchemy.orm import Session, sessionmaker

from src.lab.ratings import store
from src.lab.ratings.ridge_unit import (
    fit_ratings_from_frame, load_game_frame, load_play_frame, project_game,
)
from src.models import NflverseGame, NflversePlay, RatingFit, RatingValue
from tests.lab._league import _plays_for, kickoff_for, seed_league

MIN_PLAYS = 100
ALPHA = 1.0


def _counts(db):
    db.rollback()
    return (db.scalar(select(func.count()).select_from(RatingFit)),
            db.scalar(select(func.count()).select_from(RatingValue)))


def _add_extra_completed_game(db, game_id="2023_04_BBB_AAA", season=2023, week=4):
    """A completed game with plays that kicked off before the 2024 weeks (makes stored fits stale)."""
    kickoff = datetime(2023, 10, 1, 17, 0, tzinfo=timezone.utc)
    fx = {"game_id": game_id, "season": season, "week": week, "home": "AAA", "away": "BBB",
          "kickoff": kickoff}
    db.add(NflverseGame(game_id=game_id, season=season, season_type="REG", week=week,
                        gameday=kickoff.replace(tzinfo=None, hour=0), home_team="AAA", away_team="BBB",
                        home_score=27, away_score=20, kickoff_utc=kickoff))
    db.flush()
    plays, _ = _plays_for(fx)
    db.execute(insert(NflversePlay.__table__), plays)
    db.commit()


def test_week_cutoff_is_the_earliest_kickoff_of_the_week(lab_db):
    seed_league(lab_db)
    assert store.week_cutoff(lab_db, 2024, 2) == kickoff_for(2024, 2)
    assert store.week_cutoff(lab_db, 2030, 1) is None


def test_ensure_fit_stores_two_value_rows_per_team_and_is_idempotent(lab_db):
    seed_league(lab_db)
    first = store.ensure_fit(lab_db, 2024, 3, alpha=ALPHA, min_plays=MIN_PLAYS)
    assert first is not None
    fits, values = _counts(lab_db)
    assert (fits, values) == (1, 8)  # 4 teams x (pass, rush)

    row = lab_db.get(RatingFit, first)
    assert (row.sport, row.kind, row.season, row.week) == ("nfl", "ridge_epa", 2024, 3)
    assert row.cutoff_utc == kickoff_for(2024, 3)
    assert row.n_games == 10 and row.alpha == ALPHA
    assert (row.n_plays_pass, row.n_plays_rush) == (800, 500)
    assert {"a", "b", "resid_sd", "win_coef", "win_intercept", "n_pass_pg", "n_rush_pg", "alpha",
            "intercept", "home"} <= set(row.params_json)

    second = store.ensure_fit(lab_db, 2024, 3, alpha=ALPHA, min_plays=MIN_PLAYS)
    assert second == first
    assert _counts(lab_db) == (1, 8)


def test_second_call_does_not_fit_again(lab_db, monkeypatch):
    seed_league(lab_db)
    calls = []
    real = store.fit_ratings_from_frame
    monkeypatch.setattr(store, "fit_ratings_from_frame",
                        lambda *a, **k: calls.append(1) or real(*a, **k))
    store.ensure_fit(lab_db, 2024, 3, alpha=ALPHA, min_plays=MIN_PLAYS)
    store.ensure_fit(lab_db, 2024, 3, alpha=ALPHA, min_plays=MIN_PLAYS)
    assert len(calls) == 1


def test_stale_fit_is_replaced_when_a_new_completed_game_arrives(lab_db):
    seed_league(lab_db)
    first = store.ensure_fit(lab_db, 2024, 2, alpha=ALPHA, min_plays=MIN_PLAYS)
    assert lab_db.get(RatingFit, first).n_games == 8

    _add_extra_completed_game(lab_db)
    # not replaced when asked to leave stale fits alone
    assert store.ensure_fit(lab_db, 2024, 2, alpha=ALPHA, min_plays=MIN_PLAYS,
                            replace_if_stale=False) == first
    second = store.ensure_fit(lab_db, 2024, 2, alpha=ALPHA, min_plays=MIN_PLAYS)
    assert second is not None and second != first
    lab_db.rollback()
    assert lab_db.get(RatingFit, first) is None  # old fit gone (its values cascade with it)
    assert lab_db.get(RatingFit, second).n_games == 9
    assert _counts(lab_db) == (1, 8)


def test_no_fit_when_there_are_too_few_plays_and_nothing_is_written(lab_db):
    seed_league(lab_db)
    assert store.ensure_fit(lab_db, 2024, 3) is None                       # default 5000 plays per unit
    assert store.ensure_fit(lab_db, 2023, 1, min_plays=MIN_PLAYS) is None  # nothing before week 1
    assert store.ensure_fit(lab_db, 2030, 1, min_plays=MIN_PLAYS) is None  # no such week
    assert _counts(lab_db) == (0, 0)


def test_load_fit_round_trips_the_dataclass(lab_db):
    seed_league(lab_db)
    fit_id = store.ensure_fit(lab_db, 2024, 3, alpha=ALPHA, min_plays=MIN_PLAYS,
                              alpha_grid_mse={"5": {"mse_total": 0.1}})
    loaded = store.load_fit(lab_db, fit_id)
    expected = fit_ratings_from_frame(load_play_frame(lab_db), load_game_frame(lab_db),
                                      kickoff_for(2024, 3), ALPHA, min_plays=MIN_PLAYS)
    assert loaded.teams == expected.teams
    assert loaded.cutoff_utc == expected.cutoff_utc
    for unit in ("pass", "rush"):
        for team in expected.teams:
            assert loaded.off[unit][team] == pytest.approx(expected.off[unit][team], abs=1e-12)
            assert loaded.defense[unit][team] == pytest.approx(expected.defense[unit][team], abs=1e-12)
        assert loaded.intercept[unit] == pytest.approx(expected.intercept[unit], abs=1e-12)
        assert loaded.home[unit] == pytest.approx(expected.home[unit], abs=1e-12)
    for field in ("alpha", "a", "b", "resid_sd", "win_coef", "win_intercept", "n_pass_pg",
                  "n_rush_pg", "n_games", "n_train_games"):
        assert getattr(loaded, field) == pytest.approx(getattr(expected, field), abs=1e-12)
    assert loaded.n_plays == expected.n_plays
    assert loaded.alpha_grid_mse == {"5": {"mse_total": 0.1}}
    # and the loaded fit projects exactly like the in-memory one
    assert project_game(loaded, "AAA", "DDD")["margin_hat"] == pytest.approx(
        project_game(expected, "AAA", "DDD")["margin_hat"], abs=1e-9)


def test_load_fit_unknown_id_raises(lab_db):
    with pytest.raises(LookupError):
        store.load_fit(lab_db, 999999)


def test_latest_fit_for_game_uses_the_games_own_week(lab_db):
    seed_league(lab_db)
    league = seed_league(lab_db)
    store.ensure_fit(lab_db, 2024, 3, alpha=ALPHA, min_plays=MIN_PLAYS)
    upcoming = league.unplayed_ids[0]
    fit = store.latest_fit_for_game(lab_db, upcoming)
    assert fit is not None and fit.cutoff_utc == kickoff_for(2024, 3)
    assert store.latest_fit_for_game(lab_db, "2023_01_BBB_AAA") is None  # that week has no stored fit
    assert store.latest_fit_for_game(lab_db, "no_such_game") is None


def test_concurrent_double_call_leaves_exactly_one_fit(pg_db_engine, lab_db, monkeypatch):
    seed_league(lab_db)
    factory = sessionmaker(bind=pg_db_engine, expire_on_commit=False)
    barrier = threading.Barrier(2, timeout=30)
    real = store.fit_ratings_from_frame

    def meet_then_fit(*args, **kwargs):
        barrier.wait()  # both workers have finished their read phase and see no stored fit
        return real(*args, **kwargs)

    monkeypatch.setattr(store, "fit_ratings_from_frame", meet_then_fit)

    def work():
        with factory() as db:
            return store.ensure_fit(db, 2024, 3, alpha=ALPHA, min_plays=MIN_PLAYS)

    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(lambda _: work(), range(2)))
    assert ids[0] == ids[1] and ids[0] is not None
    assert _counts(lab_db) == (1, 8)


# ---------------------------------------------------------------------------
# X-1: no transaction is open while the ridge fit runs
# ---------------------------------------------------------------------------

class _FitSpy:
    """Replaces fit_ratings_from_frame and records whether the given sessions are in a transaction."""

    def __init__(self, monkeypatch, sessions):
        self.sessions = sessions
        self.in_transaction = []
        real = store.fit_ratings_from_frame

        def spy(*args, **kwargs):
            self.in_transaction.append([s.in_transaction() for s in self.sessions()])
            return real(*args, **kwargs)

        monkeypatch.setattr(store, "fit_ratings_from_frame", spy)


def test_no_open_transaction_when_the_fit_starts_first_fit_and_stale_refit(lab_db, monkeypatch):
    seed_league(lab_db)
    spy = _FitSpy(monkeypatch, lambda: [lab_db])

    # first fit: frames not passed in, so ensure_fit loads them itself
    assert store.ensure_fit(lab_db, 2024, 2, alpha=ALPHA, min_plays=MIN_PLAYS) is not None
    assert spy.in_transaction == [[False]]

    # stale refit: an open read transaction exists before the call, a new game makes the fit stale
    _add_extra_completed_game(lab_db)
    lab_db.execute(select(func.count()).select_from(RatingFit))
    assert lab_db.in_transaction()
    assert store.ensure_fit(lab_db, 2024, 2, alpha=ALPHA, min_plays=MIN_PLAYS) is not None
    assert spy.in_transaction == [[False], [False]]
    assert not lab_db.in_transaction()  # and the write phase committed


def test_no_open_transaction_when_frames_are_passed_in(lab_db, monkeypatch):
    seed_league(lab_db)
    plays, games = load_play_frame(lab_db), load_game_frame(lab_db)
    spy = _FitSpy(monkeypatch, lambda: [lab_db])
    lab_db.execute(select(func.count()).select_from(RatingFit))  # leave a transaction open
    assert lab_db.in_transaction()
    assert store.ensure_fit(lab_db, 2024, 3, alpha=ALPHA, min_plays=MIN_PLAYS,
                            plays=plays, games=games) is not None
    assert spy.in_transaction == [[False]]


def test_refresh_closes_its_listing_session_before_any_fit_starts(pg_db_engine, lab_db, monkeypatch):
    seed_league(lab_db)
    base = sessionmaker(bind=pg_db_engine, expire_on_commit=False)
    created: list[Session] = []

    def factory():
        s = base()
        created.append(s)
        return s

    spy = _FitSpy(monkeypatch, lambda: list(created))
    now = kickoff_for(2024, 3) - timedelta(days=2)
    counts = asyncio.run(store.refresh_current_ratings(factory, now, min_plays=MIN_PLAYS))

    assert counts == {"targets": 1, "fitted": 1, "cached": 0, "unavailable": 0, "failed": 0}
    assert len(spy.in_transaction) == 1
    assert len(spy.in_transaction[0]) >= 2           # the listing session and the fit's own session
    assert spy.in_transaction[0] == [False] * len(spy.in_transaction[0])
    assert all(not s.in_transaction() for s in created)  # and every session was closed afterwards
    assert _counts(lab_db) == (1, 8)


def test_refresh_only_targets_weeks_with_a_game_in_the_next_eight_days(pg_db_engine, lab_db):
    seed_league(lab_db)
    factory = sessionmaker(bind=pg_db_engine, expire_on_commit=False)
    # the first game of the league is 9 days away: outside the 8-day horizon, nothing is targeted
    far = kickoff_for(2023, 1) - timedelta(days=9)
    assert asyncio.run(store.refresh_current_ratings(factory, far, min_plays=MIN_PLAYS))["targets"] == 0
    # after kickoff nothing is upcoming either
    late = kickoff_for(2024, 3) + timedelta(hours=1)
    assert asyncio.run(store.refresh_current_ratings(factory, late, min_plays=MIN_PLAYS))["targets"] == 0
    assert _counts(lab_db) == (0, 0)


def test_refresh_is_cached_on_the_second_run_and_refits_when_stale(pg_db_engine, lab_db):
    seed_league(lab_db)
    factory = sessionmaker(bind=pg_db_engine, expire_on_commit=False)
    now = kickoff_for(2024, 3) - timedelta(days=2)
    run = lambda: asyncio.run(store.refresh_current_ratings(factory, now, min_plays=MIN_PLAYS))  # noqa: E731
    assert run()["fitted"] == 1
    assert run() == {"targets": 1, "fitted": 0, "cached": 1, "unavailable": 0, "failed": 0}
    _add_extra_completed_game(lab_db)
    assert run()["fitted"] == 1
    assert _counts(lab_db) == (1, 8)


def test_refresh_counts_a_failed_fit_and_keeps_going(pg_db_engine, lab_db, monkeypatch):
    seed_league(lab_db)
    factory = sessionmaker(bind=pg_db_engine, expire_on_commit=False)

    def boom(*a, **k):
        raise RuntimeError("fit exploded")

    monkeypatch.setattr(store, "fit_ratings_from_frame", boom)
    now = kickoff_for(2024, 3) - timedelta(days=2)
    counts = asyncio.run(store.refresh_current_ratings(factory, now, min_plays=MIN_PLAYS))
    assert counts["failed"] == 1 and counts["fitted"] == 0
    assert _counts(lab_db) == (0, 0)


def test_stored_fit_with_another_alpha_is_replaced_even_when_the_game_count_is_unchanged(lab_db):
    seed_league(lab_db)
    old = store.ensure_fit(lab_db, 2024, 3, alpha=ALPHA, min_plays=MIN_PLAYS)
    assert lab_db.get(RatingFit, old).alpha == ALPHA
    # asked to leave stale fits alone: the old fit is returned untouched
    assert store.ensure_fit(lab_db, 2024, 3, alpha=200.0, min_plays=MIN_PLAYS, replace_if_stale=False) == old

    new = store.ensure_fit(lab_db, 2024, 3, alpha=200.0, min_plays=MIN_PLAYS)
    assert new is not None and new != old
    lab_db.rollback()
    assert lab_db.get(RatingFit, old) is None
    row = lab_db.get(RatingFit, new)
    assert row.alpha == 200.0 and row.n_games == 10
    assert _counts(lab_db) == (1, 8)
    assert store.ensure_fit(lab_db, 2024, 3, alpha=200.0, min_plays=MIN_PLAYS) == new  # now current: cached


def test_stored_fit_for_a_moved_week_cutoff_is_replaced(lab_db):
    seed_league(lab_db)
    old = store.ensure_fit(lab_db, 2024, 3, alpha=ALPHA, min_plays=MIN_PLAYS)
    lab_db.execute(NflverseGame.__table__.update().where(
        NflverseGame.season == 2024, NflverseGame.week == 3).values(
        kickoff_utc=NflverseGame.kickoff_utc + timedelta(days=1)))  # the schedule moved the whole week
    lab_db.commit()
    new = store.ensure_fit(lab_db, 2024, 3, alpha=ALPHA, min_plays=MIN_PLAYS)
    assert new != old
    lab_db.rollback()
    assert lab_db.get(RatingFit, new).cutoff_utc == kickoff_for(2024, 3) + timedelta(days=1)


def test_feature_builder_refits_a_stored_fit_built_with_an_old_alpha(lab_db):
    from src.lab.pregame import nfl
    from src.lab.pregame.build import build_pregame_features
    from src.lab.ratings.ridge_unit import ALPHA_SELECTED

    league = seed_league(lab_db)
    target = league.unplayed_ids[0]
    old = store.ensure_fit(lab_db, 2024, 3, alpha=ALPHA, min_plays=MIN_PLAYS)  # not the selected alpha
    assert ALPHA != ALPHA_SELECTED

    # read-only build: the incompatible fit counts as missing, so no rating features come from it
    features, _ = build_pregame_features(lab_db, game_ids=[target], feature_keys=list(nfl.RATING_KEYS),
                                         rating_min_plays=MIN_PLAYS)
    assert features[list(nfl.RATING_KEYS)].isna().all().all()
    lab_db.rollback()
    assert lab_db.get(RatingFit, old).alpha == ALPHA  # a read-only build never replaces a fit

    features, _ = build_pregame_features(lab_db, game_ids=[target], feature_keys=list(nfl.RATING_KEYS),
                                         fit_missing=True, rating_min_plays=MIN_PLAYS)
    assert features[list(nfl.RATING_KEYS)].notna().all().all()
    lab_db.rollback()
    assert lab_db.get(RatingFit, old) is None
    assert lab_db.scalar(select(RatingFit.alpha).where(RatingFit.season == 2024, RatingFit.week == 3)) == ALPHA_SELECTED
