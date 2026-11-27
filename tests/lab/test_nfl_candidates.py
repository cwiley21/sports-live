"""Pooled 2023-25 candidate metrics: exact values, determinism, window exclusion, tie ordering."""
from datetime import datetime, timezone

import pytest

from src.lab import nfl_candidates
from src.lab.nfl_candidates import pooled_metrics, rank_candidates
from src.models import BacktestPrediction, LabRun

KICK = datetime(2024, 9, 8, 17, 0, tzinfo=timezone.utc)

# (season, p_model, p_market, y)
CORE = [
    (2023, 0.8, 0.6, 1), (2023, 0.2, 0.4, 0),
    (2024, 0.6, 0.5, 1), (2024, 0.4, 0.5, 0),
]


def _run(db, key="m", rows=CORE, extra=()):
    run = LabRun(kind="backtest", model_key=key, status="done", spec_hash="h" + key)
    db.add(run)
    db.flush()
    for i, (season, p, mk, y) in enumerate([*rows, *extra]):
        db.add(BacktestPrediction(
            run_id=run.id, game_id=f"{season}_{i:02d}_AAA_BBB", season=season, week=1 + i % 17,
            kickoff_utc=KICK, p_home=p, y_home_win=y, y_home_margin=1.0 if y else -1.0, p_market=mk))
    db.commit()
    return run.id


def test_exact_skill_on_known_data(lab_db):
    rid = _run(lab_db)
    m = pooled_metrics(lab_db, rid)
    assert m["n"] == 4 and m["n_with_market"] == 4
    assert m["brier_model"] == pytest.approx(0.1)
    assert m["brier_market"] == pytest.approx(0.205)
    assert m["skill"] == pytest.approx(1 - 0.1 / 0.205)
    assert m["accuracy"] == 1.0
    assert m["n_by_season"] == {2023: 2, 2024: 2, 2025: 0}
    assert m["skill_ci"][0] is not None and m["skill_ci"][0] <= m["skill"] <= m["skill_ci"][1]
    assert m["calibration"]


def test_deterministic(lab_db):
    rid = _run(lab_db)
    assert pooled_metrics(lab_db, rid) == pooled_metrics(lab_db, rid)


def test_window_excludes_other_seasons(lab_db):
    junk = [(2022, 0.99, 0.5, 0), (2026, 0.01, 0.5, 1)]
    clean = pooled_metrics(lab_db, _run(lab_db, "a"))
    dirty = pooled_metrics(lab_db, _run(lab_db, "b", extra=junk))
    assert dirty["n"] == 4
    assert {k: v for k, v in dirty.items() if k != "run_id"} == {k: v for k, v in clean.items() if k != "run_id"}


def test_missing_market_counts_for_accuracy_not_skill(lab_db):
    rid = _run(lab_db, extra=[(2025, 0.9, None, 0)])
    m = pooled_metrics(lab_db, rid)
    assert m["n"] == 5 and m["n_with_market"] == 4
    assert m["accuracy"] == pytest.approx(4 / 5)
    assert m["skill"] == pytest.approx(1 - 0.1 / 0.205)


def test_empty_run_does_not_raise(lab_db):
    rid = _run(lab_db, rows=[])
    m = pooled_metrics(lab_db, rid)
    assert m["n"] == 0 and m["skill"] is None


def test_rank_by_skill_then_accuracy_then_calibration(lab_db):
    good = _run(lab_db, "good")
    bad = _run(lab_db, "bad", rows=[(s, 0.5, mk, y) for s, _, mk, y in CORE])
    table = rank_candidates(lab_db, [("bad", bad), ("good", good)])
    assert table["winner"] == "good"
    assert [r["model_key"] for r in table["table"]] == ["good", "bad"]
    assert [r["rank"] for r in table["table"]] == [1, 2]


def test_ties_never_raise_and_keep_input_order(lab_db):
    a = _run(lab_db, "a")
    b = _run(lab_db, "b")
    res = rank_candidates(lab_db, [("a", a), ("b", b)])
    assert res["winner"] == "a"
    assert rank_candidates(lab_db, [])["winner"] is None


def test_equal_skill_falls_back_to_accuracy(lab_db, monkeypatch):
    a = _run(lab_db, "a")
    b = _run(lab_db, "b")
    real = nfl_candidates.pooled_metrics

    def fake(db, run_id, seasons=nfl_candidates.CANDIDATE_SEASONS):
        m = real(db, run_id, seasons)
        return {**m, "skill": 0.01, "accuracy": 0.5 if run_id == a else 0.6}

    monkeypatch.setattr(nfl_candidates, "pooled_metrics", fake)
    assert rank_candidates(lab_db, [("a", a), ("b", b)])["winner"] == "b"
