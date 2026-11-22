"""D-08 compare_finals: idempotent mismatch log that never touches settlement."""
import ast
import asyncio
import threading
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

from src.jobs import budget, registry as job_registry, runner
from src.models import (Game, ProviderHealth, ProviderIdLink, ProviderJob, Prediction, SettlementMismatch,
                        SettlementMismatchEvent, User)
from src.providers import registry as provider_registry
from src.providers.base import SCORES, SPORTS, FinalScore, ProviderSpec
from src.settlement import mismatch
from tests import providers_fixture
from tests._pgdb import file_engine, session_factory

NOW = datetime(2026, 11, 10, 12, 0, 0)
SEED = providers_fixture.load_fixture("espn_seed")
B = providers_fixture.FixtureProviderB()


def run(coro):
    return asyncio.run(coro)


def _link(db, provider, sport, key, internal):
    db.add(ProviderIdLink(provider=provider, sport=sport, entity_type="game", provider_key=key,
                          internal_key=internal, status="auto", match_rule="crosswalk_id"))


@pytest.fixture
def env(tmp_path):
    engine = file_engine(tmp_path)
    factory = session_factory(engine)
    with factory() as db:
        for g in SEED["games"]:
            db.add(Game(espn_id=g["espn_id"], sport=g["sport"], season=g["season"],
                        game_date=datetime.fromisoformat(g["game_date"]),
                        home_team_abbr=g["home_team_abbr"], away_team_abbr=g["away_team_abbr"],
                        home_score=g["home_score"], away_score=g["away_score"],
                        state=g["state"], completed=g["completed"]))
        _link(db, "fixture_b", "nfl", "B-G1", "espn:G1")
        _link(db, "fixture_b", "nba", "B-G2", "espn:G2")
        user = User(username="u", email="u@example.com")
        pred = Prediction(game_id="G1", sport="nfl", game_name="A @ B", prediction_type="moneyline",
                          pick="AAA", wager_amount=100.0, payout_multiplier=2.0,
                          game_start_time=NOW - timedelta(hours=6), created_at=NOW - timedelta(hours=8))
        pred.users.append(user)
        db.add(pred)
        db.commit()
    return factory


def _count(factory):
    with factory() as s:
        return s.query(SettlementMismatch).count()


def _compare(factory, finals, sport="nba", provider="fixture_b"):
    with factory() as db:
        out = mismatch.compare_finals_once(db, provider, sport, finals, NOW)
        db.commit()
    return out


def _nba_finals():
    return B.final_scores("nba")  # B-G2 110-101 vs ESPN 110-104


def test_disagreement_logged_once(env):
    out = _compare(env, _nba_finals())
    assert out == {"compared": 1, "inserted": 1, "skipped_unlinked": 0, "skipped_not_final": 0, "agreed": 0}
    with env() as s:
        row = s.query(SettlementMismatch).one()
        assert (row.sport, row.espn_game_id, row.other_provider, row.status) == ("nba", "G2", "fixture_b", "open")
        assert (row.espn_home_score, row.espn_away_score, row.other_home_score, row.other_away_score) == (110, 104, 110, 101)
        assert row.other_final_hash == mismatch.final_hash("B-G2", 110, 101)


def test_agreeing_final_creates_nothing(env):
    out = _compare(env, B.final_scores("nfl"), sport="nfl")
    assert out["agreed"] == 1 and out["inserted"] == 0 and _count(env) == 0


def test_rerun_adds_nothing(env):
    _compare(env, _nba_finals())
    out = _compare(env, _nba_finals())
    assert out["inserted"] == 0 and _count(env) == 1


def test_agreeing_correction_adds_none(env):
    _compare(env, _nba_finals())
    raw = B.corrections()[0]
    fixed = FinalScore("B-G2", "nba", raw["home_score"], raw["away_score"], "CCC", "DDD")
    assert _compare(env, [fixed])["agreed"] == 1
    assert _count(env) == 1


def test_still_disagreeing_correction_adds_one(env):
    _compare(env, _nba_finals())
    out = _compare(env, [FinalScore("B-G2", "nba", 108, 104, "CCC", "DDD")])
    assert out["inserted"] == 1 and _count(env) == 2
    with env() as s:
        assert {(m.other_home_score, m.other_away_score) for m in s.query(SettlementMismatch)} == {(110, 101), (108, 104)}


def test_unlinked_and_not_final_skipped(env):
    with env() as db:
        db.query(Game).filter_by(espn_id="G2").update({"state": "in", "completed": False})
        db.commit()
    finals = _nba_finals() + [FinalScore("B-NOPE", "nba", 1, 2, "", "")]
    out = _compare(env, finals)
    assert out == {"compared": 0, "inserted": 0, "skipped_unlinked": 1, "skipped_not_final": 1, "agreed": 0}
    with env() as db:
        db.query(Game).filter_by(espn_id="G2").update({"state": "post", "home_score": None})
        db.commit()
    assert _compare(env, _nba_finals())["skipped_not_final"] == 1  # null score never compared
    assert _count(env) == 0


def _dump(factory):
    with factory() as s:
        return [tuple(map(tuple, s.execute(text(f"SELECT * FROM {t} ORDER BY id")).fetchall()))
                for t in ("games", "predictions")]


def test_settlement_fields_byte_identical(env):
    before = _dump(env)
    _compare(env, _nba_finals())
    _compare(env, [FinalScore("B-G2", "nba", 108, 104, "CCC", "DDD")])
    with env() as db:
        row = db.query(SettlementMismatch).first()
        mismatch.set_mismatch_status(db, row.id, "dismissed", actor_user_id=1, now=NOW)
        db.commit()
    assert _dump(env) == before


def test_status_transitions_and_audit(env):
    _compare(env, _nba_finals())
    with env() as db:
        mid = db.query(SettlementMismatch).one().id
        for target in ("acknowledged", "dismissed", "open", "dismissed", "open", "acknowledged", "open"):
            row = mismatch.set_mismatch_status(db, mid, target, actor_user_id=7, now=NOW)
            assert row.status == target and row.updated_by == 7
        db.commit()
        events = db.query(SettlementMismatchEvent).order_by(SettlementMismatchEvent.id).all()
        assert [(e.from_status, e.to_status) for e in events][:2] == [("open", "acknowledged"), ("acknowledged", "dismissed")]
        assert len(events) == 7 and all(e.actor_user_id == 7 for e in events)
        with pytest.raises(mismatch.MismatchTransitionError):
            mismatch.set_mismatch_status(db, mid, "open")  # open -> open
        mismatch.set_mismatch_status(db, mid, "dismissed")
        with pytest.raises(mismatch.MismatchTransitionError):
            mismatch.set_mismatch_status(db, mid, "acknowledged")  # dismissed -> acknowledged not allowed
        with pytest.raises(mismatch.MismatchTransitionError):
            mismatch.set_mismatch_status(db, mid, "bogus")
        with pytest.raises(mismatch.MismatchNotFound):
            mismatch.set_mismatch_status(db, 9999, "dismissed")
        db.rollback()


def test_concurrent_status_change_one_winner(env):
    _compare(env, _nba_finals())
    with env() as db:
        mid = db.query(SettlementMismatch).one().id
    results, barrier = [], threading.Barrier(2)

    def worker(user):
        with env() as db:
            barrier.wait()
            try:
                mismatch.set_mismatch_status(db, mid, "acknowledged", actor_user_id=user, now=NOW)
                db.commit()
                results.append("ok")
            except mismatch.MismatchTransitionError:
                db.rollback()
                results.append("lost")

    threads = [threading.Thread(target=worker, args=(i,)) for i in (1, 2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == ["lost", "ok"]
    with env() as db:
        assert db.query(SettlementMismatchEvent).count() == 1


def test_list_mismatches(env):
    _compare(env, _nba_finals())
    with env() as db:
        rows = mismatch.list_mismatches(db)
        assert len(rows) == 1
        r = rows[0]
        assert set(r) == {"id", "sport", "espn_game_id", "home_label", "away_label", "other_provider", "espn_final",
                          "other_final", "status", "detected_at", "updated_by", "updated_at"}
        assert r["espn_final"] == {"home_score": 110, "away_score": 104} and r["other_final"]["away_score"] == 101
        assert mismatch.list_mismatches(db, "acknowledged") == []
        with pytest.raises(ValueError):
            mismatch.list_mismatches(db, "weird")


def test_comparator_makes_no_network_call(env):
    # the autouse network block raises on any httpx use; the module also imports no HTTP client
    _compare(env, _nba_finals())
    source = Path(mismatch.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
    for bad in ("httpx", "src.data", "src.ingest", "src.providers.espn", "src.core.upstream"):
        assert not any(m == bad or m.startswith(bad + ".") for m in imported), bad
    assert "upstream_client" not in source


# ---- handler through the job runner

def _enqueue_and_claim(factory, provider, partition):
    with factory() as s:
        job, _ = runner.enqueue_job(s, provider, "compare_finals", partition, now=NOW)
        s.commit()
        return job.id, runner.claim_next(s, "w", NOW).lease_owner


def _run_job(factory, job_id, token, resolver=None):
    return run(runner.run_job(factory, job_id, token, budget_resolver=resolver, now_fn=lambda: NOW))


def test_handler_runs_via_job_runner(env):
    restore = providers_fixture.install()
    try:
        mismatch.register()
        mismatch.register()  # idempotent
        job_id, token = _enqueue_and_claim(env, "fixture_b", "nba:fixture_b")
        assert _run_job(env, job_id, token) == "succeeded"
        assert _count(env) == 1
        with env() as s:
            assert s.get(ProviderJob, job_id).status == "succeeded"
    finally:
        restore()


def test_handler_rejects_mismatched_partition(env):
    restore = providers_fixture.install()
    try:
        mismatch.register()
        job_id, token = _enqueue_and_claim(env, "fixture_b", "nba:fixture_a")
        assert _run_job(env, job_id, token) == "failed"
        assert _count(env) == 0
    finally:
        restore()


class PagedScores:
    """Budgeted synthetic scores port: reserves before each outbound page; network spy counts calls."""

    def __init__(self, pages=2):
        self.pages = pages
        self.network_calls = 0

    async def fetch_final_scores(self, sport, game_keys=None, *, request_context):
        for _ in range(self.pages):
            await request_context.before_request()
            self.network_calls += 1
        return [FinalScore("X1", "nfl", 27, 21, "AAA", "BBB")]


def _budgeted(kind, adapter, monkeypatch, cap):
    provider_registry.ensure_loaded()
    provider_registry.register_provider(ProviderSpec(
        key="bud_s", label="Budgeted scores", capabilities=frozenset({SCORES}), sports=frozenset(SPORTS),
        pool="bud_s", breaker_name="bud_s", budget_kind=kind, budget_cap_setting="bud_s_cap",
        budget_period="day", adapter=adapter, request_costs={"fetch_final_scores": 2}))
    monkeypatch.setattr(budget, "_setting_cap", lambda name: cap)


def _link_x1(factory):
    with factory() as db:
        _link(db, "bud_s", "nfl", "X1", "espn:G1")
        db.commit()


def _ledger(factory):
    with factory() as s:
        return s.execute(text("SELECT units_used FROM provider_budget_ledger")).fetchall()


def test_handler_budget_refusal_defers_before_network(env, monkeypatch):
    adapter = PagedScores()
    _budgeted("persisted_counter", adapter, monkeypatch, cap=1)  # cost 2 > cap
    mismatch.register()
    _link_x1(env)
    job_id, token = _enqueue_and_claim(env, "bud_s", "nfl:bud_s")
    assert _run_job(env, job_id, token, budget.make_budget_resolver(env, lambda: NOW)) == "deferred"
    assert adapter.network_calls == 0
    with env() as s:
        job = s.get(ProviderJob, job_id)
        assert job.status == "queued" and (job.attempts or 0) == 0 and job.run_after > NOW
        assert s.query(ProviderHealth).count() == 0
    assert _count(env) == 0


def test_handler_reserves_before_each_page_then_compares(env, monkeypatch):
    adapter = PagedScores()
    _budgeted("persisted_counter", adapter, monkeypatch, cap=4)
    mismatch.register()
    _link_x1(env)
    job_id, token = _enqueue_and_claim(env, "bud_s", "nfl:bud_s")
    assert _run_job(env, job_id, token, budget.make_budget_resolver(env, lambda: NOW)) == "succeeded"
    assert adapter.network_calls == 2 and _ledger(env) == [(4,)]
    assert _count(env) == 1


def test_handler_unknown_provider_usage_defers_without_ledger(env, monkeypatch):
    adapter = PagedScores()
    _budgeted("provider_reported", adapter, monkeypatch, cap=100)  # no usage reader -> unknown
    mismatch.register()
    _link_x1(env)
    job_id, token = _enqueue_and_claim(env, "bud_s", "nfl:bud_s")
    assert _run_job(env, job_id, token, budget.make_budget_resolver(env, lambda: NOW)) == "deferred"
    assert adapter.network_calls == 0 and _ledger(env) == []
