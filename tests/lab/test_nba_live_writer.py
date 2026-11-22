"""The NBA live writer: one insert-only row per (frozen NBA version, game), written between T-60 and T-20.

History is two seasons of the deterministic multi-season league; the playground is two unplayed games that tip
off together at K (naive UTC in the database, aware here). The writer's clock is the `now` argument.
"""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from src.lab.baselines.market import no_vig_home
from src.lab.nba import live as nba_live
from src.lab import predict
from src.models import GameOdds, GameOddsHistory
from tests.lab._live_helpers import live_rows, make_version
from tests.lab._nba_helpers import add_nba_game, seed_nba_seasons

KEY = "nba_gw_logit_perf"
K_NAIVE = datetime(2026, 1, 10, 0, 0)
K = K_NAIVE.replace(tzinfo=timezone.utc)
E1, E2 = "9001", "9002"
MIN_TRAIN = 100


@pytest.fixture
def world(lab_db):
    seed_nba_seasons(lab_db, (2025, 2026))
    add_nba_game(lab_db, E1, 2026, K_NAIVE, "201", "202")
    add_nba_game(lab_db, E2, 2026, K_NAIVE, "203", "204")
    lab_db.commit()
    return lab_db


def at(minutes):
    return K - timedelta(minutes=minutes)


def run(db, now, *, elapsed_clock=lambda: 0.0, **kw):
    kw.setdefault("min_train_rows", MIN_TRAIN)
    return nba_live.write_nba_live_predictions(db, now, elapsed_clock=elapsed_clock, **kw)


def history_price(db, espn, fetched_at, home_ml=-150, away_ml=130):
    db.add(GameOddsHistory(game_id=espn, sport="nba", home_ml_odds=home_ml, away_ml_odds=away_ml, source="test",
                           content_hash=f"{espn}-{fetched_at.isoformat()}-{home_ml}", fetched_at=fetched_at.replace(tzinfo=None)))
    db.commit()


def current_price(db, espn, fetched_at, home_ml=-110, away_ml=-110):
    db.add(GameOdds(game_id=espn, sport="nba", home_ml_odds=home_ml, away_ml_odds=away_ml, source="test_current",
                    fetched_at=fetched_at.replace(tzinfo=None)))
    db.commit()


def fresh(db, *ids, minutes=70):
    for e in ids:
        history_price(db, e, at(minutes))


# ----------------------------------------------------------------------- identity and reproducibility

def test_one_frozen_version_one_game_one_insert_only_row_with_the_espn_id(world):
    vid = make_version(world, KEY, sport="nba")
    fresh(world, E1, E2)
    counts = run(world, at(30))
    assert counts["due"] == 2 and counts["written"] == 2, counts
    rows = live_rows(world, vid)
    assert sorted(r["game_id"] for r in rows) == [E1, E2]                    # the ESPN id, not a nflverse id
    row = [r for r in rows if r["game_id"] == E1][0]
    assert 0.0 < row["p_home"] < 1.0 and row["pred_margin"] is None
    assert row["features_json"]["as_of"] == (K - timedelta(minutes=60)).isoformat()   # T-60 whatever the write time
    fit = row["fit_json"]
    assert fit["season"] == 2026 and fit["block"] == 202602 and fit["train_max_kickoff"]
    assert row["market_prob"] == pytest.approx(no_vig_home(-150, 130))
    again = run(world, at(29))
    assert again["due"] == 0 and again["written"] == 0
    assert [r["id"] for r in live_rows(world, vid)] == [r["id"] for r in rows]


def test_the_write_time_does_not_change_the_prediction(world):
    v1 = make_version(world, KEY, 1, sport="nba")
    fresh(world, E1, E2)
    run(world, at(55))
    v2 = make_version(world, KEY, 2, sport="nba")
    run(world, at(25))
    a = [r for r in live_rows(world, v1) if r["game_id"] == E1][0]
    b = [r for r in live_rows(world, v2) if r["game_id"] == E1][0]
    assert a["p_home"] == pytest.approx(b["p_home"], abs=1e-12)
    assert a["features_json"]["values"] == b["features_json"]["values"]


def test_training_rows_are_strictly_before_the_block_bound(world):
    make_version(world, KEY, sport="nba")
    fresh(world, E1, E2)
    run(world, at(30))
    row = live_rows(world)[0]
    from src.lab.availability import training_bound
    import pandas as pd
    # the block's first tip-off is K itself (the only 2026-01 games), so training ends before K - 7 hours
    assert pd.Timestamp(row["fit_json"]["train_max_kickoff"]) < training_bound(pd.Timestamp(K))


# ----------------------------------------------------------------------- timing and price rules

def test_a_game_more_than_60_minutes_away_is_not_due(world):
    make_version(world, KEY, sport="nba")
    fresh(world, E1, E2, minutes=120)
    counts = run(world, at(61))
    assert counts["due"] == 0 and live_rows(world) == []


def test_a_started_game_with_no_row_is_skipped_and_never_written(world):
    make_version(world, KEY, sport="nba")
    fresh(world, E1, E2)
    for now in (K, K + timedelta(minutes=10)):
        counts = run(world, now)
        assert counts["written"] == 0 and counts["skipped_started"] == 2
    assert live_rows(world) == []


def test_no_fresh_price_defers_until_the_cutoff_then_writes_with_a_null_market(world):
    vid = make_version(world, KEY, sport="nba")
    counts = run(world, at(40))
    assert counts["deferred_waiting_odds"] == 2 and counts["written"] == 0 and live_rows(world) == []
    counts = run(world, at(20))
    assert counts["written"] == 2 and counts["written_at_cutoff"] == 2
    row = live_rows(world, vid)[0]
    assert row["market_prob"] is None and row["market_source"] is None and row["market_fetched_at"] is None


def test_a_stale_price_does_not_count_as_fresh(world):
    make_version(world, KEY, sport="nba")
    history_price(world, E1, at(120))                           # older than T-90
    history_price(world, E2, at(120))
    counts = run(world, at(40))
    assert counts["deferred_waiting_odds"] == 2 and counts["written"] == 0


def test_the_newer_of_current_and_history_supplies_the_market(world):
    vid = make_version(world, KEY, sport="nba")
    history_price(world, E1, at(80), -150, 130)
    current_price(world, E1, at(65), -110, -110)               # newer: no-vig 0.5
    history_price(world, E2, at(70), -150, 130)
    current_price(world, E2, at(85), -300, 250)                # older than history
    run(world, at(55))
    rows = {r["game_id"]: r for r in live_rows(world, vid)}
    assert rows[E1]["market_prob"] == pytest.approx(0.5) and rows[E1]["market_source"] == "test_current"
    assert rows[E2]["market_prob"] == pytest.approx(no_vig_home(-150, 130)) and rows[E2]["market_source"] == "test"
    assert rows[E1]["market_fetched_at"] is not None


def test_a_price_fetched_after_now_is_never_used(world):
    vid = make_version(world, KEY, sport="nba")
    history_price(world, E1, at(40))                            # fetched after the write time below
    history_price(world, E2, at(40))
    counts = run(world, at(50))
    assert counts["deferred_waiting_odds"] == 2 and live_rows(world, vid) == []
    run(world, at(19))
    assert live_rows(world, vid)[0]["market_prob"] is not None  # visible once now has passed it


def test_predictions_are_discarded_if_computation_reaches_tip_off(world):
    make_version(world, KEY, sport="nba")
    fresh(world, E1, E2)
    clock = iter([0.0, 2.0]).__next__
    counts = run(world, K - timedelta(seconds=1), elapsed_clock=clock)
    assert counts["due"] == 2 and counts["skipped_started"] == 2 and counts["written"] == 0
    assert live_rows(world) == []


# ----------------------------------------------------------------------- guards and session rule

def test_a_version_whose_recipe_changed_is_skipped(world):
    make_version(world, KEY, sport="nba", spec_hash="0" * 64)
    fresh(world, E1, E2)
    counts = run(world, at(55))
    assert counts["skipped_spec_mismatch"] == 1 and counts["written"] == 0 and live_rows(world) == []


def test_too_little_history_counts_skipped_no_train(world):
    make_version(world, KEY, sport="nba")
    fresh(world, E1, E2)
    counts = run(world, at(55), min_train_rows=10_000)
    assert counts["skipped_no_train"] == 2 and counts["written"] == 0 and live_rows(world) == []


def test_the_nba_writer_ignores_nfl_versions(world):
    make_version(world, "nfl_gw_matchup_perf")
    fresh(world, E1, E2)
    counts = run(world, at(55))
    assert counts["due"] == 0 and live_rows(world) == []


def test_x1_no_transaction_is_open_when_features_are_built_or_a_pipeline_is_fit(world, monkeypatch):
    make_version(world, KEY, sport="nba")
    fresh(world, E1, E2)
    seen = []
    real_build, real_fit = nba_live.build_nba_features, predict.fit_predict_pipeline

    def spy_build(*a, **kw):
        seen.append(("build", world.in_transaction()))
        return real_build(*a, **kw)

    def spy_fit(*a, **kw):
        seen.append(("fit", world.in_transaction()))
        return real_fit(*a, **kw)

    monkeypatch.setattr(nba_live, "build_nba_features", spy_build)
    monkeypatch.setattr(predict, "fit_predict_pipeline", spy_fit)
    counts = run(world, at(55))
    assert counts["written"] == 2
    assert ("build", False) in seen and ("fit", False) in seen
    assert all(not in_tx for _, in_tx in seen)
    assert not world.in_transaction()


def test_the_async_wrapper_opens_and_closes_its_own_session(world, monkeypatch):
    import asyncio
    from sqlalchemy.orm import sessionmaker
    make_version(world, KEY, sport="nba")
    fresh(world, E1, E2)
    monkeypatch.setattr(nba_live, "MIN_TRAIN_ROWS", MIN_TRAIN)
    monkeypatch.setattr(nba_live.write_nba_live_predictions, "__kwdefaults__",
                        {**nba_live.write_nba_live_predictions.__kwdefaults__, "min_train_rows": MIN_TRAIN})
    factory = sessionmaker(bind=world.get_bind(), expire_on_commit=False)
    opened = []

    def tracking_factory():
        s = factory()
        opened.append(s)
        return s

    counts = asyncio.run(nba_live.run_nba_live_writer(tracking_factory, at(55)))
    assert counts["written"] == 2 and len(opened) == 1
    assert not opened[0].in_transaction()
    world.expire_all()
    assert len(live_rows(world)) == 2


def test_the_writer_source_formats_no_caller_value_into_sql():
    import inspect
    src = inspect.getsource(nba_live)
    assert 'f"SELECT' not in src and "f'SELECT" not in src and ".format(" not in src
    assert not world_has_fstring_sql(src)


def world_has_fstring_sql(src: str) -> bool:
    import re
    return bool(re.search(r"""f["'][^"']*\b(SELECT|INSERT|UPDATE|DELETE)\b""", src))


def test_the_lab_isolation_no_settlement_tables_are_touched(world):
    make_version(world, KEY, sport="nba")
    fresh(world, E1, E2)
    run(world, at(55))
    assert world.execute(text("SELECT count(*) FROM predictions")).scalar() == 0
