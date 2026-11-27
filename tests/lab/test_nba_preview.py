"""NBA preview: equal to the official row, cached, single flight, no open transaction (plan 17-06)."""
import asyncio
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.orm import sessionmaker

from src.lab import nba_preview, predict
from src.lab.nba import live as nba_live
from src.models import ModelVersion
from tests.lab._live_helpers import live_rows, make_version
from tests.lab._nba_helpers import add_nba_game, seed_nba_seasons

KEY = "nba_gw_logit_perf"
K_NAIVE = datetime(2026, 1, 10, 0, 0)
K = K_NAIVE.replace(tzinfo=timezone.utc)
E1, E2 = "9001", "9002"
MIN_TRAIN = 100


@pytest.fixture(autouse=True)
def _fresh_cache():
    nba_preview.clear_cache()
    yield
    nba_preview.clear_cache()


@pytest.fixture
def world(lab_db):
    seed_nba_seasons(lab_db, (2025, 2026))
    add_nba_game(lab_db, E1, 2026, K_NAIVE, "201", "202")
    add_nba_game(lab_db, E2, 2026, K_NAIVE, "203", "204")
    lab_db.commit()
    return lab_db


@pytest.fixture
def factory(world):
    return sessionmaker(bind=world.get_bind(), expire_on_commit=False)


def preview(world, factory, vid, espn=E1, **kw):
    return nba_preview.preview_nba_game(factory, world.get(ModelVersion, vid), espn, min_train_rows=MIN_TRAIN, **kw)


def test_nba_preview_equals_official(world, factory):
    vid = make_version(world, KEY, sport="nba")
    got = {e: preview(world, factory, vid, e) for e in (E1, E2)}
    assert all(v is not None and 0 < v["p_home"] < 1 for v in got.values())
    counts = nba_live.write_nba_live_predictions(world, K - timedelta(minutes=15), min_train_rows=MIN_TRAIN,
                                                 elapsed_clock=lambda: 0.0)
    assert counts["written"] == 2, counts
    for row in live_rows(world, vid):
        assert got[row["game_id"]]["p_home"] == pytest.approx(row["p_home"], abs=1e-9)


def test_nba_preview_writes_nothing(world, factory):
    vid = make_version(world, KEY, sport="nba")
    preview(world, factory, vid)
    assert live_rows(world) == []


def test_nba_ttl_cache(world, factory, monkeypatch):
    vid = make_version(world, KEY, sport="nba")
    calls = []
    real = predict.fit_predict_pipeline
    monkeypatch.setattr(predict, "fit_predict_pipeline", lambda *a, **k: (calls.append(1), real(*a, **k))[1])
    clock = [500.0]
    monkeypatch.setattr(nba_preview._CACHE, "clock", lambda: clock[0])
    a, b = preview(world, factory, vid, E1), preview(world, factory, vid, E2)   # same block: one fit
    preview(world, factory, vid, E1)
    assert len(calls) == 1 and a is not None and b is not None
    clock[0] += nba_preview.PREVIEW_TTL_SECONDS + 1
    preview(world, factory, vid, E1)
    assert len(calls) == 2


def test_nba_single_flight(world, factory, monkeypatch):
    vid = make_version(world, KEY, sport="nba")
    calls = []
    real = predict.fit_predict_pipeline

    def slow(*a, **k):
        calls.append(1)
        time.sleep(0.4)
        return real(*a, **k)

    monkeypatch.setattr(predict, "fit_predict_pipeline", slow)
    v = world.get(ModelVersion, vid)
    results = []
    gate = threading.Barrier(2)

    def worker():
        gate.wait()
        results.append(nba_preview.preview_nba_game(factory, v, E1, min_train_rows=MIN_TRAIN))

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert len(results) == 2 and results[0] == results[1] and results[0] is not None and len(calls) == 1


def test_nba_no_open_transaction_during_fit(world, factory, monkeypatch):
    vid = make_version(world, KEY, sport="nba")
    sessions, seen = [], []
    real = predict.fit_predict_pipeline

    def tracking():
        s = factory()
        sessions.append(s)
        return s

    def spy(*a, **k):
        seen.append([s.in_transaction() for s in sessions])
        return real(*a, **k)

    monkeypatch.setattr(predict, "fit_predict_pipeline", spy)
    nba_preview.preview_nba_game(tracking, world.get(ModelVersion, vid), E1, min_train_rows=MIN_TRAIN)
    assert seen and not any(any(flags) for flags in seen)
    assert all(not s.in_transaction() for s in sessions)


def test_nba_none_when_history_is_too_short_or_game_unknown(world, factory):
    vid = make_version(world, KEY, sport="nba")
    assert nba_preview.preview_nba_game(factory, world.get(ModelVersion, vid), E1, min_train_rows=10 ** 6) is None
    assert preview(world, factory, vid, "no-such-game") is None
    nba_preview.clear_cache()
    bad = make_version(world, KEY, version=2, sport="nba", spec_hash="0" * 64)
    assert preview(world, factory, bad) is None


def test_nba_async_wrapper_uses_a_worker_thread(world, factory, monkeypatch):
    vid = make_version(world, KEY, sport="nba")
    threads = []
    real = nba_preview._compute_block
    monkeypatch.setattr(nba_preview, "_compute_block",
                        lambda *a, **k: (threads.append(threading.current_thread()), real(*a, **k))[1])
    got = asyncio.run(nba_preview.preview_nba_game_async(factory, world.get(ModelVersion, vid), E1,
                                                         min_train_rows=MIN_TRAIN))
    assert got is not None and threads and threads[0] is not threading.main_thread()
