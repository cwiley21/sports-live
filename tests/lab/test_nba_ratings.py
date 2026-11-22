"""NBA opponent-adjusted ratings: pure fit, result-lag poison, pooled pace, idempotent storage, X-1, refresh."""
import asyncio
import json
import random
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
from sqlalchemy import func, select, text

from src.lab.availability import FEATURE_LEAD, RESULT_LAG
from src.lab.nba import ratings
from src.lab.nba.features import block_key
from src.models import RatingFit
from tests.lab._nba_helpers import seed_nba_seasons

CUTOFF = datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc)
STRONG = {"A": 8.0, "B": 4.0, "C": 0.0, "D": -4.0, "E": -8.0, "F": 0.0}   # offense per 100 above average


def _rows(n_days=40, seed=3, poss_fn=None):
    """Synthetic team-game rows with known offense strengths; every defense is equal."""
    rng = random.Random(seed)
    teams = list(STRONG)
    out = []
    gid = 0
    for d in range(n_days):
        order = teams[:]
        rng.shuffle(order)
        for i in range(0, len(order), 2):
            home, away = order[i], order[i + 1]
            gid += 1
            tip = datetime(2026, 11, 1) + timedelta(days=d)
            poss = poss_fn(gid) if poss_fn else 98.0 + (gid % 5)
            for team, opp, is_home in ((home, away, True), (away, home, False)):
                ppp = 110.0 + STRONG[team] + (2.0 if is_home else 0.0) + rng.uniform(-1, 1)
                out.append((gid, team, opp, is_home, round(ppp * poss / 100.0), poss, tip))
    return pd.DataFrame(out, columns=ratings.COLUMNS)


def test_fit_recovers_offense_order_and_home_edge_and_is_json_safe():
    fit = ratings.fit_nba_ratings(_rows(), CUTOFF, min_games=50)
    assert fit is not None
    off = fit["off"]
    assert off["A"] > off["B"] > off["C"] > off["D"] > off["E"]
    assert fit["home"] > 0
    assert fit["alpha"] in ratings.RIDGE_ALPHAS
    assert fit["resid_sd_margin"] > 0 and fit["resid_sd_total"] > 0
    json.dumps(fit)


def test_the_range_sds_include_the_pace_error_the_projection_makes():
    """ENG-WR-03: the projection scales by the teams' mean pace, so game-to-game possession swings must widen the
    SDs; scoring residuals with each game's actual possessions (the old way) hid that error."""
    import random as _random
    steady = ratings.fit_nba_ratings(_rows(poss_fn=lambda gid: 100.0), CUTOFF, min_games=50)
    swing = _random.Random(11)
    noisy = ratings.fit_nba_ratings(_rows(poss_fn=lambda gid: 100.0 + swing.uniform(-12, 12)), CUTOFF, min_games=50)
    assert noisy["resid_sd_total"] > 2 * steady["resid_sd_total"]
    assert noisy["resid_sd_margin"] > 0 and steady["resid_sd_margin"] > 0


def test_too_few_games_is_none():
    assert ratings.fit_nba_ratings(_rows(n_days=5), CUTOFF) is None
    assert ratings.fit_nba_ratings(_rows(n_days=40), CUTOFF, min_games=10_000) is None


def test_rows_without_possessions_are_dropped():
    rows = _rows()
    rows.loc[rows["game_id"] == 1, "poss"] = None
    base = ratings.fit_nba_ratings(_rows(), CUTOFF, min_games=50)
    fit = ratings.fit_nba_ratings(rows, CUTOFF, min_games=50)
    assert fit["n_games"] == base["n_games"] - 1


def test_result_inside_lag_or_after_cutoff_changes_nothing():
    base = _rows()
    clean = ratings.fit_nba_ratings(base, CUTOFF, min_games=50)
    bound = CUTOFF - FEATURE_LEAD
    late = []
    for gid, tip in ((9001, bound - RESULT_LAG / 2), (9002, CUTOFF + timedelta(days=1))):
        naive = tip.replace(tzinfo=None)
        late += [(gid, "A", "B", True, 150, 100.0, naive), (gid, "B", "A", False, 60, 100.0, naive)]
    poisoned = pd.concat([base, pd.DataFrame(late, columns=ratings.COLUMNS)], ignore_index=True)
    assert ratings.fit_nba_ratings(poisoned, CUTOFF, min_games=50) == clean


def test_pace_is_pooled_total_possessions_over_games():
    def poss(gid):
        return 90.0 if gid % 2 else 110.0

    rows = _rows(poss_fn=poss)
    fit = ratings.fit_nba_ratings(rows, CUTOFF, min_games=50)
    team = rows[rows["team"] == "A"]
    assert fit["pace"]["A"] == pytest.approx(team["poss"].sum() / team["game_id"].nunique())
    assert fit["games"]["A"] == team["game_id"].nunique()


# ------------------------------------------------------------------ storage

SEASON = 2027


@pytest.fixture
def season(lab_db):
    return seed_nba_seasons(lab_db, [SEASON])


def _late_block(lab_db):
    tips = lab_db.execute(text("SELECT game_date FROM games WHERE sport = 'nba' ORDER BY game_date")).scalars().all()
    return block_key(tips[-1])


def _count(db):
    return db.execute(select(func.count()).select_from(RatingFit).where(RatingFit.sport == "nba")).scalar()


def test_ensure_is_idempotent_and_stores_sport_nba_ridge_ppp(lab_db, season):
    block = _late_block(lab_db)
    fit_id, status = ratings.ensure_nba_fit(lab_db, SEASON, block, min_games=40)
    assert status == "fitted" and fit_id is not None
    row = lab_db.get(RatingFit, fit_id)
    assert (row.sport, row.kind, row.season, row.week) == ("nba", "ridge_ppp", SEASON, block)
    assert row.cutoff_utc == ratings.block_cutoff(lab_db, SEASON, block)
    assert row.params_json["n_games"] == row.n_games and "off" in row.params_json
    again = ratings.ensure_nba_fit(lab_db, SEASON, block, min_games=40)
    assert again == (fit_id, "cached") and _count(lab_db) == 1


def test_ensure_is_unavailable_below_the_minimum(lab_db, season):
    block = _late_block(lab_db)
    assert ratings.ensure_nba_fit(lab_db, SEASON, block, min_games=10_000) == (None, "unavailable")
    assert _count(lab_db) == 0


def test_no_open_transaction_while_the_fit_runs(lab_db, season, monkeypatch):
    block = _late_block(lab_db)
    seen = []
    real = ratings.fit_nba_ratings

    def spy(*a, **k):
        seen.append(lab_db.in_transaction())
        return real(*a, **k)

    monkeypatch.setattr(ratings, "fit_nba_ratings", spy)
    lab_db.execute(select(func.count()).select_from(RatingFit))   # leave a transaction open before the call
    assert lab_db.in_transaction()
    ratings.ensure_nba_fit(lab_db, SEASON, block, min_games=40)
    assert seen == [False]
    assert not lab_db.in_transaction()


def test_latest_fit_uses_cutoff_at_or_before_now_and_tip(lab_db, season):
    block = _late_block(lab_db)
    ratings.ensure_nba_fit(lab_db, SEASON, block, min_games=40)
    last = season.by_season[SEASON][-1]
    cutoff = ratings.block_cutoff(lab_db, SEASON, block)
    after = cutoff + timedelta(days=1)
    got = ratings.latest_nba_fit(lab_db, last, now=after)
    assert got["block"] == block and got["params"]["n_games"] > 0 and got["cutoff"] == cutoff
    assert ratings.latest_nba_fit(lab_db, last, now=cutoff - timedelta(seconds=1)) is None
    assert ratings.latest_nba_fit(lab_db, "no-such-game", now=after) is None


def test_refresh_counts_and_second_run_is_cached(pg_db_engine, lab_db, season, monkeypatch):
    from sqlalchemy.orm import sessionmaker
    monkeypatch.setattr(ratings, "MIN_GAMES", 40)
    factory = sessionmaker(bind=pg_db_engine, expire_on_commit=False)
    last_tip = lab_db.execute(text("SELECT max(game_date) FROM games WHERE sport = 'nba'")).scalar()
    now = last_tip.replace(tzinfo=timezone.utc) - timedelta(days=1)
    first = asyncio.run(ratings.refresh_nba_ratings(factory, now))
    assert first["targets"] >= 1 and first["fitted"] >= 1 and first["failed"] == 0
    second = asyncio.run(ratings.refresh_nba_ratings(factory, now))
    assert second["fitted"] == 0 and second["cached"] + second["unavailable"] == second["targets"]
