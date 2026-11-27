"""Phase 17 owner decision (2026-11-27): a version whose backtest trails the market may be published provisionally
only when the owner explicitly accepts it; the acceptance is stored with the gate evidence, disclosed on the public
card, and exempts the publication from the provisional interval auto-retire (the weakness is already disclosed)."""
import pytest
from sqlalchemy import select

from src.api import lab_public
from src.config.settings import settings
from src.lab import publish as publishing
from src.models import ModelPublication
from tests.lab._live_helpers import default_backtest_metrics, done_backtest, good_rows, make_version, synthetic_graded

MATCHUP = "nfl_gw_matchup_perf"
BELOW = {"skill_ci": [-0.085, -0.028], "skill_vs_market": -0.056}


@pytest.fixture(autouse=True)
def _provisional_on(monkeypatch):
    monkeypatch.setattr(settings, "lab_provisional_enabled", True)
    monkeypatch.setattr(settings, "lab_publish_require_ci", True)


def _below_market_version(db):
    vid = make_version(db, MATCHUP)
    done_backtest(db, MATCHUP, metrics=default_backtest_metrics() | BELOW)
    return vid


def test_below_market_backtest_is_refused_without_acceptance(lab_db):
    vid = _below_market_version(lab_db)
    gate = publishing.evaluate_gate(lab_db, vid)
    lab_db.rollback()
    assert gate["ok"] is False and gate["below_market_accepted"] is False
    assert publishing.BELOW_MARKET_REASON in gate["backtest_reasons"]
    with pytest.raises(publishing.GateNotMet):
        publishing.publish(lab_db, vid, actor="cli:owner")


def test_owner_acceptance_publishes_provisional_and_records_it(lab_db):
    vid = _below_market_version(lab_db)
    gate = publishing.evaluate_gate(lab_db, vid, accept_below_market=True)
    lab_db.rollback()
    assert gate["ok"] is True and gate["mode"] == "provisional" and gate["below_market_accepted"] is True
    assert any("Owner accepted" in n for n in gate["notes"])
    publishing.publish(lab_db, vid, actor="cli:owner", accept_below_market=True)
    row = lab_db.execute(select(ModelPublication).where(ModelPublication.model_version_id == vid)).scalars().one()
    assert row.mode == "provisional" and row.gate_json["below_market_accepted"] is True
    assert publishing.below_market_accepted(row) is True


def test_acceptance_does_not_waive_other_reasons(lab_db):
    vid = make_version(lab_db, MATCHUP)
    done_backtest(lab_db, MATCHUP, metrics=default_backtest_metrics() | BELOW | {"n_predictions": 40})
    gate = publishing.evaluate_gate(lab_db, vid, accept_below_market=True)
    lab_db.rollback()
    assert gate["ok"] is False and gate["below_market_accepted"] is False
    assert any("backtest sample" in r for r in gate["backtest_reasons"])


def test_public_card_discloses_and_is_not_auto_retired(lab_db):
    vid = _below_market_version(lab_db)
    publishing.publish(lab_db, vid, actor="cli:owner", accept_below_market=True)
    # A live record whose interval lies below zero would normally hide and retire a provisional publication.
    synthetic_graded(lab_db, vid, [(i % 2, 0.9 if i % 2 == 0 else 0.1, 0.5) for i in range(10)])
    out = publishing.enforce_interval_rule(lab_db)
    assert out.get("retired", 0) == 0
    resp = lab_public._models_response(lab_db, "nfl", "NO_SUCH_GAME")
    assert resp["models"], "accepted publication must stay visible"
    rec = resp["models"][0]["record"]
    assert rec["disclosure"] == publishing.BELOW_MARKET_DISCLOSURE
    lab_public.ModelsResponse.model_validate(resp)


def test_ordinary_publication_has_no_disclosure(lab_db):
    vid = make_version(lab_db, MATCHUP)
    done_backtest(lab_db, MATCHUP)
    synthetic_graded(lab_db, vid, good_rows(3))
    publishing.publish(lab_db, vid, actor="cli:owner")
    resp = lab_public._models_response(lab_db, "nfl", "NO_SUCH_GAME")
    assert resp["models"][0]["record"]["disclosure"] is None
