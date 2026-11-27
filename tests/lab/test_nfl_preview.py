"""NFL week preview: equal to the official row, cached, single flight, no open transaction (plan 17-06)."""
import asyncio
import threading
import time

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from src.lab import live, nfl_preview, predict, why
from src.models import ModelVersion
from tests.lab._live_helpers import (E1, E2, G1, G2, MIN_TRAIN, WEEK3 as K, history_odds, live_rows, make_version,
                                     minutes_before, prepare_league)

MATCHUP = "nfl_gw_matchup_perf"
LOGIT = "nfl_gw_logit_perf"
BLEND = "nfl_gw_blended"


@pytest.fixture(autouse=True)
def _fresh_cache():
    nfl_preview.clear_cache()
    yield
    nfl_preview.clear_cache()


@pytest.fixture
def world(lab_db):
    prepare_league(lab_db)
    return lab_db


@pytest.fixture
def factory(world):
    return sessionmaker(bind=world.get_bind(), expire_on_commit=False)


def preview(world, factory, vid, **kw):
    v = world.get(ModelVersion, vid)
    return nfl_preview.preview_week(factory, v, 2024, 3, min_train_rows=MIN_TRAIN, **kw)


def write_official(world):
    for e in (E1, E2):
        history_odds(world, e, minutes_before(K, 70))
    return live.write_live_predictions(world, minutes_before(K, 55), min_train_rows=MIN_TRAIN,
                                       elapsed_clock=lambda: 0.0)


@pytest.mark.parametrize("key", [LOGIT, MATCHUP])
def test_preview_equals_official(world, factory, key):
    vid = make_version(world, key)
    got = preview(world, factory, vid)
    assert set(got) == {G1, G2} and all(v is not None for v in got.values())
    write_official(world)
    rows = {r["game_id"]: r for r in live_rows(world, vid)}
    assert set(rows) == {G1, G2}
    for gid, row in rows.items():
        assert got[gid]["p_home"] == pytest.approx(row["p_home"], abs=1e-9)


def test_preview_writes_nothing_and_carries_plain_why_parts(world, factory):
    vid = make_version(world, LOGIT)
    got = preview(world, factory, vid)
    assert live_rows(world) == []
    for entry in got.values():
        parts = entry["why_parts"]
        assert parts is None or (1 <= len(parts) <= 2 and all(isinstance(p, str) for p in parts))
        assert set(entry) == {"p_home", "why_parts"}
        for p in parts or []:
            assert not any(f in p for f in ("elo_diff", "coef", "intercept"))
    m = preview(world, factory, make_version(world, MATCHUP))
    assert all(e["why_parts"] for e in m.values())


def test_ttl_cache(world, factory, monkeypatch):
    vid = make_version(world, LOGIT)
    calls = []
    real = predict.fit_predict_pipeline
    monkeypatch.setattr(predict, "fit_predict_pipeline", lambda *a, **k: (calls.append(1), real(*a, **k))[1])
    clock = [1000.0]
    monkeypatch.setattr(nfl_preview._CACHE, "clock", lambda: clock[0])
    first = preview(world, factory, vid)
    second = preview(world, factory, vid)
    assert len(calls) == 1 and first == second
    clock[0] += nfl_preview.PREVIEW_TTL_SECONDS + 1
    preview(world, factory, vid)
    assert len(calls) == 2
    other = make_version(world, LOGIT, version=2)       # another version has its own key
    preview(world, factory, other)
    assert len(calls) == 3


def test_single_flight(world, factory, monkeypatch):
    vid = make_version(world, LOGIT)
    calls = []
    real = predict.fit_predict_pipeline

    def slow(*a, **k):
        calls.append(1)
        time.sleep(0.4)
        return real(*a, **k)

    monkeypatch.setattr(predict, "fit_predict_pipeline", slow)
    v = world.get(ModelVersion, vid)
    results, errors = [], []
    gate = threading.Barrier(2)

    def worker():
        try:
            gate.wait()
            results.append(nfl_preview.preview_week(factory, v, 2024, 3, min_train_rows=MIN_TRAIN))
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert not errors and len(results) == 2 and len(calls) == 1
    assert results[0] == results[1]


def test_preview_no_open_transaction(world, factory, monkeypatch):
    vid = make_version(world, LOGIT)
    seen = []
    real_build, real_fit = nfl_preview.build_pregame_features, predict.fit_predict_pipeline

    def spy_build(db, *a, **kw):
        seen.append(("build", db.in_transaction()))
        return real_build(db, *a, **kw)

    def spy_fit(*a, **kw):
        seen.append(("fit", [s.in_transaction() for s in sessions]))
        return real_fit(*a, **kw)

    sessions = []

    def tracking():
        s = factory()
        sessions.append(s)
        return s

    monkeypatch.setattr(nfl_preview, "build_pregame_features", spy_build)
    monkeypatch.setattr(predict, "fit_predict_pipeline", spy_fit)
    nfl_preview.preview_week(tracking, world.get(ModelVersion, vid), 2024, 3, min_train_rows=MIN_TRAIN)
    assert ("build", False) in seen
    assert [x for x in seen if x[0] == "fit"] and all(not any(flags) for kind, flags in seen if kind == "fit")
    assert all(not s.in_transaction() for s in sessions)


def test_preview_game_failure_isolated(world, factory, monkeypatch):
    vid = make_version(world, LOGIT)
    real = why.logit_why

    def boom(fit_json, values, home, away, *a, **k):
        if home == "DDD":          # G1 is DDD (home) vs AAA
            raise RuntimeError("boom")
        return real(fit_json, values, home, away, *a, **k)

    monkeypatch.setattr(why, "logit_why", boom)
    got = preview(world, factory, vid)
    assert got[G1] is None and got[G2] is not None and 0 < got[G2]["p_home"] < 1


def test_unpreviewable_week_gives_none_per_game(world, factory):
    vid = make_version(world, LOGIT)
    world.execute(text("DELETE FROM rating_fits WHERE NOT (season = 2024 AND week = 3)"))   # imputed history
    world.commit()
    assert preview(world, factory, vid) == {G1: None, G2: None}
    nfl_preview.clear_cache()
    assert preview(world, factory, make_version(world, LOGIT, version=2, spec_hash="0" * 64)) == {G1: None, G2: None}
    nfl_preview.clear_cache()
    assert preview(world, factory, make_version(world, BLEND)) == {G1: None, G2: None}   # live-only: no preview


def test_too_large_week_is_refused(world, factory, monkeypatch):
    vid = make_version(world, LOGIT)
    monkeypatch.setattr(nfl_preview, "MAX_GAMES_PER_WEEK", 1)
    with pytest.raises(nfl_preview.PreviewRefused):
        preview(world, factory, vid)


def test_async_wrapper_runs_in_a_worker_thread(world, factory, monkeypatch):
    vid = make_version(world, MATCHUP)
    threads = []
    real = nfl_preview._compute
    monkeypatch.setattr(nfl_preview, "_compute", lambda *a, **k: (threads.append(threading.current_thread()), real(*a, **k))[1])
    got = asyncio.run(nfl_preview.preview_week_async(factory, world.get(ModelVersion, vid), 2024, 3,
                                                     min_train_rows=MIN_TRAIN))
    assert set(got) == {G1, G2}
    assert threads and threads[0] is not threading.main_thread()
