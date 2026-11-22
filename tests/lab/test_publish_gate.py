"""Freeze, the publish gate, publish and retire (service level; the routes are in test_lab_roles.py)."""
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from src.config.settings import settings
from src.lab import publish as publishing
from src.lab import versions
from src.models import ModelPublication, ModelVersion
from src.lab.spec import validate_spec
from tests.lab._live_helpers import default_backtest_metrics, done_backtest, good_rows, make_version, published_version, synthetic_graded

MATCHUP, BLEND = "nfl_gw_matchup_perf", "nfl_gw_blended"


@pytest.fixture
def strict_gate(monkeypatch):
    """The strict Phase 15 gate: no provisional path."""
    monkeypatch.setattr(settings, "lab_provisional_enabled", False)


def _gate(db, vid):
    return publishing.evaluate_gate(db, vid)


# ----------------------------------------------------------------------- the gate table

def test_no_backtest_blocks_a_performance_version(lab_db):
    vid = make_version(lab_db, MATCHUP)
    synthetic_graded(lab_db, vid, good_rows())
    gate = _gate(lab_db, vid)
    assert gate["ok"] is False and gate["backtest_required"] is True and gate["backtest_ok"] is False
    assert any("backtest" in r for r in gate["reasons"])


def test_a_backtest_of_another_recipe_does_not_count(lab_db):
    vid = make_version(lab_db, MATCHUP)
    done_backtest(lab_db, MATCHUP, spec_hash="f" * 64)
    synthetic_graded(lab_db, vid, good_rows())
    assert _gate(lab_db, vid)["backtest_ok"] is False


def test_49_graded_predictions_block_and_50_pass(lab_db, strict_gate):
    vid = make_version(lab_db, MATCHUP)
    done_backtest(lab_db, MATCHUP)
    synthetic_graded(lab_db, vid, good_rows(49))
    gate = _gate(lab_db, vid)
    assert gate["ok"] is False and gate["n_graded"] == 49 and gate["min_predictions"] == 50
    assert any("49 graded" in r for r in gate["reasons"])
    synthetic_graded(lab_db, vid, good_rows(1), prefix="EXTRA")
    gate = _gate(lab_db, vid)
    assert gate["ok"] is True and gate["n_graded"] == 50 and gate["reasons"] == []
    assert gate["ci_lo"] > 0 and gate["backtest_ok"] is True and gate["backtest_run_id"] is not None


def test_a_skill_interval_straddling_zero_passes_with_the_interval_shown(lab_db):
    vid = make_version(lab_db, MATCHUP)
    done_backtest(lab_db, MATCHUP)
    # market is a coin flip; the model leans 0.52 to the right side in half the games and the wrong side in the rest
    rows = [(1, 0.52, 0.5) if i % 2 == 0 else (1, 0.48, 0.5) for i in range(50)]
    synthetic_graded(lab_db, vid, rows)
    gate = _gate(lab_db, vid)
    assert gate["ci_lo"] < 0 < gate["ci_hi"] and gate["ok"] is True


def test_an_interval_entirely_below_zero_blocks_when_required(lab_db, monkeypatch):
    vid = make_version(lab_db, MATCHUP)
    done_backtest(lab_db, MATCHUP)
    bad = [(i % 2, 0.9 if i % 2 == 0 else 0.1, 0.5) for i in range(50)]      # confidently wrong every time
    synthetic_graded(lab_db, vid, bad)
    gate = _gate(lab_db, vid)
    assert gate["ci_hi"] < 0 and gate["ok"] is False and gate["ci_required"] is True
    assert any("below zero" in r for r in gate["reasons"])
    monkeypatch.setattr(settings, "lab_publish_require_ci", False)
    assert _gate(lab_db, vid)["ok"] is True                                  # the planner default can be changed


def test_blended_passes_with_no_backtest_at_50_graded(lab_db):
    vid = make_version(lab_db, BLEND)
    synthetic_graded(lab_db, vid, good_rows())
    gate = _gate(lab_db, vid)
    assert gate["ok"] is True and gate["backtest_required"] is False
    assert "R-08" in gate["blended_note"] and "no backtest can exist" in gate["blended_note"]


def test_the_threshold_comes_from_settings(lab_db, monkeypatch):
    monkeypatch.setattr(settings, "lab_publish_min_predictions", 10)
    vid = make_version(lab_db, BLEND)
    synthetic_graded(lab_db, vid, good_rows(10))
    assert _gate(lab_db, vid)["ok"] is True and _gate(lab_db, vid)["min_predictions"] == 10


def test_an_unknown_version_is_a_lookup_error(lab_db):
    with pytest.raises(LookupError):
        _gate(lab_db, 999999)


# ----------------------------------------------------------------------- provisional branch

def test_provisional_ok_with_a_good_backtest_and_3_graded(lab_db):
    vid = make_version(lab_db, MATCHUP)
    done_backtest(lab_db, MATCHUP)
    synthetic_graded(lab_db, vid, good_rows(3))
    gate = _gate(lab_db, vid)
    assert gate["ok"] is True and gate["mode"] == "provisional" and gate["reasons"] == []
    assert gate["provisional_allowed"] is True and gate["notes"]
    bt = gate["backtest"]
    assert bt["n_predictions"] == 500 and bt["first_season"] == 2019 and bt["market_compared"] is True
    assert set(gate) >= {"mode", "provisional_allowed", "backtest", "backtest_reasons", "notes"}


@pytest.mark.parametrize("n_common,compared", [(0, False), (1, False), (4, False), (5, True)])
def test_market_compared_needs_the_interval_minimum_of_common_games(lab_db, n_common, compared):
    """SRV-WR-03: the evidence says "compared with the market" only from MIN_N_FOR_INTERVAL common games.

    The provisional-gate policy itself is unchanged: a backtest with no market comparison still qualifies."""
    vid = make_version(lab_db, MATCHUP)
    done_backtest(lab_db, MATCHUP, metrics={**default_backtest_metrics(), "n_common": n_common})
    synthetic_graded(lab_db, vid, good_rows(3))
    gate = _gate(lab_db, vid)
    assert gate["backtest"]["n_common"] == n_common and gate["backtest"]["market_compared"] is compared
    assert gate["ok"] is True and gate["mode"] == "provisional"


def test_provisional_disabled_blocks_with_the_strict_reason(lab_db, strict_gate):
    vid = make_version(lab_db, MATCHUP)
    done_backtest(lab_db, MATCHUP)
    synthetic_graded(lab_db, vid, good_rows(3))
    gate = _gate(lab_db, vid)
    assert gate["ok"] is False and gate["mode"] is None
    assert any("3 graded live predictions; at least 50 are required" in r for r in gate["reasons"])


def test_provisional_needs_a_backtest_of_the_exact_recipe(lab_db):
    vid = make_version(lab_db, MATCHUP)
    done_backtest(lab_db, MATCHUP, spec_hash="f" * 64)
    synthetic_graded(lab_db, vid, good_rows(3))
    gate = _gate(lab_db, vid)
    assert gate["ok"] is False and gate["mode"] is None and gate["provisional_allowed"] is False


def test_blended_is_never_provisional(lab_db):
    vid = make_version(lab_db, BLEND)
    synthetic_graded(lab_db, vid, good_rows(3))
    gate = _gate(lab_db, vid)
    assert gate["ok"] is False and gate["mode"] is None and gate["provisional_allowed"] is False


def test_a_small_backtest_sample_is_not_admissible(lab_db):
    vid = make_version(lab_db, MATCHUP)
    done_backtest(lab_db, MATCHUP, metrics=default_backtest_metrics() | {"n_predictions": 40})
    synthetic_graded(lab_db, vid, good_rows(3))
    gate = _gate(lab_db, vid)
    assert gate["ok"] is False and any("backtest sample" in r for r in gate["backtest_reasons"])


def test_a_backtest_interval_below_zero_is_not_admissible(lab_db, monkeypatch):
    vid = make_version(lab_db, MATCHUP)
    done_backtest(lab_db, MATCHUP,
                  metrics=default_backtest_metrics() | {"skill_ci": [-0.03, -0.004], "skill_vs_market": -0.01})
    synthetic_graded(lab_db, vid, good_rows(3))
    gate = _gate(lab_db, vid)
    assert gate["ok"] is False and any("backtest 95 percent" in r for r in gate["backtest_reasons"])
    monkeypatch.setattr(settings, "lab_publish_require_ci", False)
    assert _gate(lab_db, vid)["mode"] == "provisional"


def test_a_failing_live_interval_blocks_in_both_modes(lab_db):
    vid = make_version(lab_db, MATCHUP)
    done_backtest(lab_db, MATCHUP)
    synthetic_graded(lab_db, vid, [(i % 2, 0.9 if i % 2 == 0 else 0.1, 0.5) for i in range(10)])
    gate = _gate(lab_db, vid)
    assert gate["ok"] is False and gate["mode"] is None
    assert any("below zero" in r for r in gate["reasons"])


def test_50_graded_with_a_healthy_interval_is_live_mode(lab_db):
    vid = make_version(lab_db, MATCHUP)
    done_backtest(lab_db, MATCHUP)
    synthetic_graded(lab_db, vid, good_rows(50))
    gate = _gate(lab_db, vid)
    assert gate["ok"] is True and gate["mode"] == "live"


def test_publish_stores_the_mode_with_its_evidence_in_one_commit(lab_db):
    vid = make_version(lab_db, MATCHUP)
    done_backtest(lab_db, MATCHUP)
    synthetic_graded(lab_db, vid, good_rows(3))
    row = publishing.publish(lab_db, vid, actor="user:5")
    pub = lab_db.execute(select(ModelPublication).where(ModelPublication.id == row.id)).scalar_one()
    assert pub.mode == "provisional" and pub.gate_json["mode"] == "provisional"
    assert pub.gate_json["backtest"]["n_predictions"] == 500


def test_a_failed_provisional_publish_leaves_no_row(lab_db):
    vid = make_version(lab_db, MATCHUP)
    synthetic_graded(lab_db, vid, good_rows(3))             # no backtest
    with pytest.raises(publishing.GateNotMet):
        publishing.publish(lab_db, vid, actor="user:5")
    assert lab_db.execute(select(ModelPublication)).first() is None


def test_a_normal_publish_records_live_mode(lab_db):
    vid = published_version(lab_db, MATCHUP)
    pub = lab_db.execute(select(ModelPublication).where(ModelPublication.model_version_id == vid)).scalar_one()
    assert pub.mode == "live" and pub.retire_reason is None


# ----------------------------------------------------------------------- interval rule and record mode

BAD_ROWS = [(i % 2, 0.9 if i % 2 == 0 else 0.1, 0.5) for i in range(10)]     # confidently wrong every time


def _provisional(db, key=MATCHUP, version=1, rows=None, prefix="PRV"):
    """A provisional publication (3 healthy graded rows by default), published through the service."""
    vid = make_version(db, key, version)
    done_backtest(db, key)
    synthetic_graded(db, vid, good_rows(3) if rows is None else rows, prefix=f"{prefix}{vid}")
    publishing.publish(db, vid, actor="user:1")
    return vid


def test_record_mode_switches_to_live_by_itself_at_the_minimum(lab_db):
    from src.lab import live
    vid = _provisional(lab_db)
    pub = publishing.active_publication(lab_db, vid)
    assert pub.mode == "provisional"
    assert publishing.record_mode(pub, live.track_record(lab_db, vid)) == "provisional"
    synthetic_graded(lab_db, vid, good_rows(47), prefix="MORE")
    track = live.track_record(lab_db, vid)
    assert track["n"] == 50 and publishing.record_mode(pub, track) == "live"
    assert pub.mode == "provisional"                                            # the stored row is untouched


def test_interval_failed_only_when_required_and_entirely_below_zero(monkeypatch):
    assert publishing.interval_failed({"ci_hi": -0.01}) is True
    assert publishing.interval_failed({"ci_hi": 0.01}) is False
    assert publishing.interval_failed({"ci_hi": None}) is False
    monkeypatch.setattr(settings, "lab_publish_require_ci", False)
    assert publishing.interval_failed({"ci_hi": -0.01}) is False


def test_enforce_interval_rule_retires_a_failing_provisional_publication_and_keeps_the_row(lab_db):
    vid = _provisional(lab_db)
    synthetic_graded(lab_db, vid, BAD_ROWS, prefix="BAD")
    assert publishing.enforce_interval_rule(lab_db) == {"checked": 1, "retired": 1}
    lab_db.expire_all()
    pub = lab_db.execute(select(ModelPublication).where(ModelPublication.model_version_id == vid)).scalar_one()
    assert pub.retired_by == "system:interval_rule" and pub.retire_reason == "interval_rule"
    assert pub.retired_at is not None and pub.mode == "provisional"
    assert publishing.enforce_interval_rule(lab_db) == {"checked": 0, "retired": 0}      # idempotent


def test_enforce_interval_rule_leaves_a_healthy_provisional_and_a_live_publication_alone(lab_db):
    healthy = _provisional(lab_db)
    live_vid = make_version(lab_db, "nfl_gw_logit_perf", 1)
    done_backtest(lab_db, "nfl_gw_logit_perf")
    synthetic_graded(lab_db, live_vid, good_rows(50), prefix="LV")
    publishing.publish(lab_db, live_vid, actor="user:1")
    synthetic_graded(lab_db, live_vid, BAD_ROWS * 10, prefix="LVBAD")                   # live record turns bad
    assert publishing.enforce_interval_rule(lab_db) == {"checked": 1, "retired": 0}
    assert publishing.active_publication(lab_db, healthy) is not None
    pub = publishing.active_publication(lab_db, live_vid)
    assert pub is not None and pub.mode == "live" and pub.retired_at is None


def test_manual_retire_records_the_reason_and_keeps_the_row(lab_db):
    vid = published_version(lab_db, MATCHUP)
    row = publishing.retire(lab_db, vid, actor="user:9")
    assert row.retire_reason == "manual"
    assert lab_db.execute(select(ModelPublication)).scalar_one().id == row.id


def test_retire_with_an_unknown_reason_is_refused(lab_db):
    vid = published_version(lab_db, MATCHUP)
    with pytest.raises(ValueError):
        publishing.retire(lab_db, vid, actor="user:9", reason="because I said so")
    assert publishing.active_publication(lab_db, vid) is not None


# ----------------------------------------------------------------------- publish and retire

def test_publish_writes_gate_json_and_published_by(lab_db):
    vid = published_version(lab_db, MATCHUP, actor="user:7")
    pub = lab_db.execute(select(ModelPublication).where(ModelPublication.model_version_id == vid)).scalar_one()
    assert pub.published_by == "user:7" and pub.published_at is not None and pub.retired_at is None
    assert pub.gate_json["ok"] is True and pub.gate_json["n_graded"] == 50 and pub.gate_json["min_predictions"] == 50


def test_publish_refuses_when_the_gate_is_not_met_and_writes_nothing(lab_db):
    vid = make_version(lab_db, MATCHUP)
    with pytest.raises(publishing.GateNotMet) as exc:
        publishing.publish(lab_db, vid, actor="user:1")
    assert exc.value.gate["ok"] is False and exc.value.gate["n_graded"] == 0
    assert lab_db.execute(select(ModelPublication)).first() is None


def test_double_publish_of_an_active_version_is_refused(lab_db):
    vid = published_version(lab_db, MATCHUP)
    with pytest.raises(publishing.AlreadyPublished):
        publishing.publish(lab_db, vid, actor="user:2")
    assert len(lab_db.execute(select(ModelPublication)).scalars().all()) == 1


def test_retire_sets_retired_at_and_retired_by_and_allows_a_later_republish(lab_db):
    vid = published_version(lab_db, MATCHUP, actor="user:7")
    row = publishing.retire(lab_db, vid, actor="user:9")
    assert row.retired_at is not None and row.retired_by == "user:9" and row.published_by == "user:7"
    with pytest.raises(publishing.NotPublished):
        publishing.retire(lab_db, vid, actor="user:9")
    publishing.publish(lab_db, vid, actor="user:7")                           # a new publication row
    assert len(lab_db.execute(select(ModelPublication)).scalars().all()) == 2


def test_actor_is_required_and_at_most_60_characters(lab_db):
    vid = make_version(lab_db, BLEND)
    for bad in ("", "   ", "x" * 61, None):
        with pytest.raises(ValueError):
            publishing.publish(lab_db, vid, actor=bad)
        with pytest.raises(ValueError):
            versions.freeze_version(lab_db, MATCHUP, actor=bad)
    with pytest.raises(LookupError):
        publishing.retire(lab_db, 999999, actor="user:1")


# ----------------------------------------------------------------------- freeze

def test_freeze_increments_the_version_stores_the_actor_and_the_recipe(lab_db):
    run_id = done_backtest(lab_db, MATCHUP)
    done_backtest(lab_db, MATCHUP, spec_hash="f" * 64)
    v1 = versions.freeze_version(lab_db, MATCHUP, actor="user:3")
    v2 = versions.freeze_version(lab_db, MATCHUP, actor="user:4")
    assert (v1.version, v2.version) == (1, 2) and v1.created_by == "user:3" and v2.created_by == "user:4"
    assert v1.backtest_run_id == run_id and v1.variant == "performance" and v1.sport == "nfl"
    assert v1.spec_json["key"] == MATCHUP and len(v1.spec_hash) == 64 and v1.recipe_json["family"]
    assert v1.training_window_json["first_train_season"] == 2016 and "walk-forward" in v1.training_window_json["policy"]
    other = versions.freeze_version(lab_db, "nfl_gw_logit_perf", actor="user:3")
    assert other.version == 1                                                  # numbering is per model key


def test_the_blended_version_has_no_backtest_and_unknown_keys_are_refused(lab_db):
    blended = versions.freeze_version(lab_db, BLEND, actor="user:3")
    assert blended.backtest_run_id is None and blended.variant == "blended"
    with pytest.raises(ValueError) as exc:
        versions.freeze_version(lab_db, "x; DROP TABLE model_versions", actor="user:3")
    assert "DROP" not in str(exc.value)


def test_frozen_versions_are_insert_only(lab_db):
    row = versions.freeze_version(lab_db, MATCHUP, actor="user:3")
    for statement in ("UPDATE model_versions SET created_by = 'someone else'", "DELETE FROM model_versions"):
        with pytest.raises(DBAPIError, match="append-only"):
            with lab_db.begin_nested():
                lab_db.execute(text(statement))
    assert lab_db.get(ModelVersion, row.id).created_by == "user:3"


# ----------------------------------------------------------------------- builder versions (plan 15.1-21)

def _builder_version(db, raw, *, metrics=None, run_hash=None):
    """An analyst version frozen from a done run (the run's metrics replaced by healthy stored ones)."""
    from src.models import LabRun
    spec = validate_spec(raw)
    run = LabRun(kind="backtest", model_key=spec.model_key, spec_json=spec.canonical_dict(), status="done",
                 spec_hash=run_hash or spec.spec_hash, created_by="user:1",
                 metrics_json=default_backtest_metrics() if metrics is None else metrics)
    db.add(run)
    db.commit()
    row = ModelVersion(model_key=spec.model_key, variant=spec.variant, sport=spec.sport, target=spec.target,
                       version=1, spec_json=spec.canonical_dict(), spec_hash=spec.spec_hash, recipe_json={},
                       training_window_json={}, backtest_run_id=run.id, created_by="user:1")
    db.add(row)
    db.commit()
    return int(row.id)


BUILDER_RAW = {"sport": "nfl", "target": "home_win", "variant": "performance",
               "features": ["elo_diff", "rest_diff"], "first_test_season": 2024, "model_type": "logistic"}


def test_a_non_win_probability_builder_version_cannot_be_published(lab_db):
    raw = {**BUILDER_RAW, "target": "home_margin", "model_type": "ridge"}
    vid = _builder_version(lab_db, raw)
    synthetic_graded(lab_db, vid, good_rows())          # a long record does not help
    gate = _gate(lab_db, vid)
    assert gate["ok"] is False and gate["mode"] is None
    assert ("publication of this target is not available yet: only win-probability models can be published"
            in gate["reasons"])
    with pytest.raises(publishing.GateNotMet):
        publishing.publish(lab_db, vid, actor="user:1")


def test_a_builder_win_probability_version_reaches_a_provisional_verdict(lab_db):
    vid = _builder_version(lab_db, BUILDER_RAW)
    synthetic_graded(lab_db, vid, good_rows(3))
    gate = _gate(lab_db, vid)
    assert gate["ok"] is True and gate["mode"] == "provisional" and gate["backtest_ok"] is True
    assert gate["reasons"] == []


def test_a_builder_backtest_with_another_spec_hash_is_not_accepted(lab_db):
    vid = _builder_version(lab_db, BUILDER_RAW, run_hash="e" * 64)
    synthetic_graded(lab_db, vid, good_rows(3))
    gate = _gate(lab_db, vid)
    assert gate["ok"] is False and gate["backtest_ok"] is False
