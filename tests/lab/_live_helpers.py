"""Builders for the live-writer, grader, publish and public-route tests (Phase 15 plan 10).

The seed league's UNPLAYED week (2024 week 3) is the writer's playground: two games, both kicking off
Sunday 17:00 UTC. `prepare_league` stores every weekly rating fit the writer needs (the writer never fits).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import insert, text

from src.lab.defaults import DEFAULT_MODELS
from src.lab.pregame.build import build_pregame_features
from src.models import GameOdds, LabRun, LivePrediction, LivePredictionGrade, ModelVersion
from tests.lab._league import kickoff_for, seed_league
from tests.lab._pregame_helpers import add_odds

WEEK3 = kickoff_for(2024, 3)
G1, G2 = "2024_03_AAA_DDD", "2024_03_BBB_CCC"   # nflverse ids of the two unplayed games
E1, E2 = "42024031", "42024032"               # their ESPN ids
HOME_ML, AWAY_ML = -150, 130
MIN_TRAIN = 4                                   # the mini league has ten completed games


def prepare_league(db):
    """Seed the league and store every weekly rating fit (once); returns the seed namespace."""
    ns = seed_league(db)
    build_pregame_features(db, fit_missing=True, rating_min_plays=100)  # stores the fits, ends its transaction
    assert db.execute(text("SELECT count(*) FROM rating_fits WHERE season = 2024 AND week = 3")).scalar() == 1
    return ns


def make_version(db, key: str = "nfl_gw_matchup_perf", version: int = 1, *, created_by: str = "test",
                 backtest_run_id: Optional[int] = None, spec_hash: Optional[str] = None, sport: Optional[str] = None) -> int:
    model = DEFAULT_MODELS[key]
    row = ModelVersion(model_key=key, variant=model.variant, sport=sport or model.sport, target=model.target, version=version,
                       spec_json=model.to_json(), spec_hash=spec_hash or model.spec_hash,
                       recipe_json=dict(model.recipe), training_window_json={"first_train_season": model.first_train_season},
                       backtest_run_id=backtest_run_id, created_by=created_by)
    db.add(row)
    db.commit()
    return int(row.id)


def minutes_before(kickoff: datetime, minutes: float) -> datetime:
    """The aware instant `minutes` before kickoff."""
    return kickoff - timedelta(minutes=minutes)


def naive(dt: datetime) -> datetime:
    return dt.replace(tzinfo=None)


def history_odds(db, espn: str, fetched_at: datetime, home_ml: int = HOME_ML, away_ml: int = AWAY_ML) -> None:
    """A game_odds_history row exactly as the app stores it: fetched_at NAIVE UTC."""
    add_odds(db, espn, naive(fetched_at), home_ml, away_ml)
    db.commit()


def current_odds(db, espn: str, fetched_at: datetime, home_ml: int = HOME_ML, away_ml: int = AWAY_ML) -> None:
    """The current game_odds row (one per game and sport), fetched_at NAIVE UTC."""
    db.add(GameOdds(game_id=espn, sport="nfl", home_ml_odds=home_ml, away_ml_odds=away_ml, source="test_current",
                    fetched_at=naive(fetched_at)))
    db.commit()


def live_rows(db, version_id: Optional[int] = None):
    q = "SELECT * FROM live_predictions" + ("" if version_id is None else " WHERE model_version_id = :v")
    return db.execute(text(q + " ORDER BY id"), {"v": version_id}).mappings().all()


def insert_prediction(db, version_id: int, game_id: str, p_home: float, *, market_prob: Optional[float] = None,
                      fit_json: Optional[dict] = None, created_at: Optional[datetime] = None) -> int:
    """A live_predictions row without the writer (synthetic rows for grader, track-record and blend tests)."""
    stamp = created_at or datetime(2024, 9, 8, 15, 0, tzinfo=timezone.utc)
    row = db.execute(insert(LivePrediction.__table__).values(
        model_version_id=version_id, game_id=game_id, p_home=p_home, market_prob=market_prob,
        market_source="test" if market_prob is not None else None, fit_json=fit_json, created_at=stamp
    ).returning(LivePrediction.__table__.c.id)).scalar_one()
    return int(row)


def insert_grade(db, prediction_id: int, home_won: int, p_home: float, market_prob: Optional[float] = None) -> None:
    y = float(home_won)
    db.execute(insert(LivePredictionGrade.__table__).values(
        prediction_id=prediction_id, home_won=home_won, brier=(p_home - y) ** 2,
        brier_market=None if market_prob is None else (market_prob - y) ** 2, logloss=0.5,
        graded_at=datetime(2024, 9, 9, 12, 0, tzinfo=timezone.utc)))


def synthetic_graded(db, version_id: int, rows: list, prefix: str = "SYN") -> None:
    """rows: [(home_won, p_home, market_prob or None)] -> graded live rows on synthetic game ids; commits."""
    for i, (y, p, m) in enumerate(rows):
        pid = insert_prediction(db, version_id, f"{prefix}_{i:04d}", p, market_prob=m)
        insert_grade(db, pid, y, p, m)
    db.commit()


def default_backtest_metrics() -> dict:
    """Stored backtest metrics for a healthy model: 500 predictions, skill interval above zero."""
    return {"n_predictions": 500, "first_test_season": 2019, "last_test_season": 2025,
            "skill_vs_market": 0.01, "skill_ci": [0.002, 0.02], "n_common": 400,
            "overall": {"model": {"n": 500, "brier": 0.24, "accuracy": 0.62, "accuracy_ci": [0.58, 0.66]}}}


def done_backtest(db, key: str = "nfl_gw_matchup_perf", spec_hash: Optional[str] = None,
                  metrics: Optional[dict] = None) -> int:
    """A finished backtest run for the model (what the publish gate looks for)."""
    run = LabRun(kind="backtest", model_key=key, status="done", spec_hash=spec_hash or DEFAULT_MODELS[key].spec_hash,
                 spec_json=DEFAULT_MODELS[key].to_json(), created_by="test",
                 metrics_json=default_backtest_metrics() if metrics is None else metrics)
    db.add(run)
    db.commit()
    return int(run.id)


def good_rows(n: int = 50, market: Optional[float] = 0.5) -> list:
    """n graded rows where the model clearly beats a coin-flip market (skill CI above zero)."""
    return [(i % 2, 0.8 if i % 2 else 0.2, market) for i in range(n)]


def published_version(db, key: str = "nfl_gw_matchup_perf", version: int = 1, *, actor: str = "user:test",
                      rows: Optional[list] = None, prefix: str = "PUB") -> int:
    """A frozen version that passes the gate and is published (backtest done for performance variants)."""
    from src.lab import publish as publishing
    vid = make_version(db, key, version)
    if not DEFAULT_MODELS[key].live_only:
        done_backtest(db, key)
    synthetic_graded(db, vid, good_rows() if rows is None else rows, prefix=f"{prefix}{vid}")
    publishing.publish(db, vid, actor=actor)
    return vid
