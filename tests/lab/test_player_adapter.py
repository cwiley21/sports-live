"""Player-stat targets end to end: catalog registration, validation, the adapter and the engine (plan 15.1-19)."""
import json
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import func, select

from src.lab import spec_backtest
from src.lab.players.catalog import STAT_COLUMNS, VOLUME_COLUMNS
from src.lab.players.features import load_played_games
from src.lab.spec import PLAYER_STATS, SpecError, validate_spec
from src.models import LabRun, LabRunPrediction
from tests.lab._player_helpers import seed_lines, seed_player_league

ROOT = Path(__file__).resolve().parents[2]
NBA_RAW = {"sport": "nba", "target": "player_stat", "stat": "pts", "variant": "performance",
           "features": ["pl_stat_l5"], "model_type": "ridge", "first_test_season": 2021}
NFL_RAW = {"sport": "nfl", "target": "player_stat", "stat": "rush_yds", "variant": "performance",
           "features": ["pl_stat_l5", "pl_stat_l10", "pl_home", "pl_rest_days"], "model_type": "ridge",
           "first_test_season": 2019}


def make_run(db, raw):
    spec = validate_spec(raw)
    row = LabRun(kind="backtest", model_key=spec.model_key, spec_json=spec.canonical_dict(),
                 spec_hash=spec.spec_hash, status="queued", created_by="test")
    db.add(row)
    db.commit()
    return int(row.id)


def run(db, raw, **kw):
    kw.setdefault("min_train_rows", 50)
    rid = spec_backtest.run_spec_backtest(db, make_run(db, raw), **kw)
    db.expire_all()
    return rid, db.get(LabRun, rid)


def preds(db, rid):
    return db.execute(select(LabRunPrediction).where(LabRunPrediction.run_id == rid)).scalars().all()


# ---- validation and registration ---------------------------------------------------------------------

def test_a_process_that_imports_only_the_spec_module_validates_a_player_spec():
    code = ("import json, sys; from src.lab.spec import validate_spec; "
            f"s = validate_spec({NBA_RAW!r}); print(json.dumps([s.stat, s.target]))")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout.strip().splitlines()[-1]) == ["pts", "player_stat"]


def test_stat_to_column_mappings_are_fixed_dicts_covering_every_allowed_stat():
    assert isinstance(STAT_COLUMNS, dict) and isinstance(VOLUME_COLUMNS, dict)
    allowed = {(sport, s) for sport, stats in PLAYER_STATS.items() for s in stats}
    assert set(STAT_COLUMNS) == allowed and set(VOLUME_COLUMNS) == allowed
    assert all(isinstance(v, str) and v.isidentifier() for v in STAT_COLUMNS.values())


@pytest.mark.parametrize("stat", ["fg_pct", "pts; DROP TABLE games", "rush_yds", None, 5])
def test_an_unlisted_stat_is_rejected_before_any_query(stat):
    with pytest.raises(SpecError) as ei:
        validate_spec({**NBA_RAW, "stat": stat})
    assert ei.value.code in ("stat_invalid", "stat_required")


def test_the_loader_refuses_a_stat_off_the_allowlist(lab_db):
    with pytest.raises(KeyError):
        load_played_games(lab_db, "nba", "fg_pct", 2017, 2100)


def test_game_and_player_feature_keys_do_not_cross():
    with pytest.raises(SpecError) as ei:
        validate_spec({**NBA_RAW, "features": ["pl_stat_l5", "nba_elo_diff"]})
    assert ei.value.code == "unknown_feature"
    with pytest.raises(SpecError) as ei:
        validate_spec({"sport": "nba", "target": "home_win", "variant": "performance",
                       "features": ["pl_stat_l5"], "model_type": "logistic", "first_test_season": 2021})
    assert ei.value.code == "unknown_feature"


def test_a_player_feature_key_works_for_both_sports_and_blended_needs_the_line():
    assert validate_spec(NBA_RAW).features == ("pl_stat_l5",)
    assert validate_spec(NFL_RAW).sport == "nfl"
    with pytest.raises(SpecError) as ei:
        validate_spec({**NBA_RAW, "variant": "blended"})
    assert ei.value.code == "blended_needs_market"
    with pytest.raises(SpecError) as ei:
        validate_spec({**NBA_RAW, "features": ["pl_stat_l5", "pl_prop_line"]})
    assert ei.value.code == "market_in_performance"
    ok = validate_spec({**NBA_RAW, "variant": "blended", "features": ["pl_stat_l5", "pl_prop_line"]})
    assert ok.variant == "blended"


# ---- the engine end to end ---------------------------------------------------------------------------

def test_an_nba_points_spec_runs_end_to_end_with_espn_game_ids(lab_db):
    league = seed_player_league(lab_db, "nba")
    rid, row = run(lab_db, NBA_RAW)
    assert row.status == "done" and row.error is None
    rows = preds(lab_db, rid)
    assert rows and {r.season for r in rows} == {2021, 2022}
    espn_ids = {g["espn_id"] for g in league.games}
    player_ids = {p.espn_id for p in league.players.values()}
    assert {r.game_id for r in rows} <= espn_ids and {r.entity_id for r in rows} <= player_ids
    assert len({(r.game_id, r.entity_id) for r in rows}) == len(rows)
    assert all(r.y_hat is not None and r.p is None and r.p_const is not None for r in rows)
    m = row.metrics_json
    assert m["target_kind"] == "continuous" and m["n_predictions"] == len(rows)
    json.dumps(m, allow_nan=False)


def test_players_who_did_not_play_have_no_label_and_no_prediction(lab_db):
    league = seed_player_league(lab_db, "nba")
    rid, row = run(lab_db, NBA_RAW)
    assert row.status == "done"
    got = {(r.game_id, r.entity_id) for r in preds(lab_db, rid)}
    dnp = {(g, p.espn_id) for (name, g), r in league.pgs.items() if r.did_not_play
           for p in [league.players[name]] if r.season >= 2021}
    assert dnp, "the fixture must contain did-not-play rows in the test seasons"
    assert not (dnp & got)
    n_played = sum(1 for r in league.pgs.values() if r.season >= 2021 and not r.did_not_play)
    assert len(got) == n_played


def test_an_nfl_rush_yards_spec_runs_end_to_end(lab_db):
    league = seed_player_league(lab_db, "nfl")
    rid, row = run(lab_db, NFL_RAW, min_train_rows=20)
    assert row.status == "done"
    rows = preds(lab_db, rid)
    assert rows and {r.season for r in rows} <= {2019, 2020}
    assert {r.game_id for r in rows} <= {g["espn_id"] for g in league.games}


def test_the_row_guard_fails_with_the_fixed_message(lab_db, monkeypatch):
    from src.lab.backtest import BacktestError
    from src.lab.players import adapter
    seed_player_league(lab_db, "nfl")
    monkeypatch.setattr(adapter, "MAX_ROWS", 10)
    with pytest.raises(BacktestError, match="too many player rows for one run"):
        run(lab_db, NFL_RAW, min_train_rows=20)
    row = lab_db.execute(select(LabRun)).scalars().one()
    assert row.status == "failed" and row.error == "too many player rows for one run"


def test_the_player_load_window_starts_a_bounded_number_of_seasons_before_the_first_test(lab_db, monkeypatch):
    from src.lab.players import adapter
    seed_player_league(lab_db, "nba")                        # seasons 2020-2022
    calls = []
    real_count = adapter.count_player_games

    def count(db, sport, stat, first, last):
        calls.append((stat, first, last))
        return real_count(db, sport, stat, first, last)

    monkeypatch.setattr(adapter, "count_player_games", count)
    monkeypatch.setattr(adapter, "TRAIN_SEASONS_BEFORE_TEST", 1)
    spec = validate_spec(dict(NBA_RAW, first_test_season=2022))
    data = adapter.PlayerStatAdapter("nba").load(lab_db, spec, 2022, min_train_rows=50)
    assert calls == [("pts", 2021, 2100)]
    assert int(data.rows["season"].min()) == 2021             # 2020 is outside the window and never loaded
    monkeypatch.setattr(adapter, "TRAIN_SEASONS_BEFORE_TEST", 4)
    adapter.PlayerStatAdapter("nba").load(lab_db, validate_spec(NBA_RAW), 2021, min_train_rows=50)
    assert calls[-1] == ("pts", 2017, 2100)                   # never before FIRST_TRAIN


def test_lines_are_reported_as_a_share_of_rows(lab_db):
    league = seed_player_league(lab_db, "nba")
    seed_lines(lab_db, league, "player_points", every=4)
    rid, row = run(lab_db, NBA_RAW)
    assert row.status == "done"
    share = row.metrics_json["lines_share"]
    assert 0.1 < share < 0.4
    assert lab_db.execute(select(func.count()).select_from(LabRunPrediction)
                          .where(LabRunPrediction.run_id == rid)).scalar() == row.metrics_json["n_predictions"]


# ---- presets -----------------------------------------------------------------------------------------

def test_every_preset_validates_and_the_nba_one_is_the_player_points_model():
    from src.lab.presets import PRESETS, list_presets
    listed = list_presets()
    assert [p["id"] for p in listed] == list(PRESETS) == [
        "nba_points_vs_prop_line", "nfl_game_total",
        "nfl_game_total_v2", "nfl_game_margin_v1", "nba_player_props_lgbm",
    ]
    for p in listed:
        spec = validate_spec(p["spec"])
        assert p["name"] and p["description"].endswith(".")
        assert spec.model_type in ("ridge", "lightgbm")
    nba = validate_spec(PRESETS["nba_points_vs_prop_line"]["spec"])
    assert nba.target == "player_stat" and nba.stat == "pts" and nba.params == {"alpha": 10.0}
    assert nba.first_test_season == 2023 and len(nba.features) == 7
    lgbm = validate_spec(PRESETS["nba_player_props_lgbm"]["spec"])
    assert lgbm.target == "player_stat" and lgbm.model_type == "lightgbm" and lgbm.first_test_season == 2024
    tot2 = validate_spec(PRESETS["nfl_game_total_v2"]["spec"])
    assert tot2.target == "total_points" and "points_total_pred" in tot2.features and "rest_sum" in tot2.features
    mgn1 = validate_spec(PRESETS["nfl_game_margin_v1"]["spec"])
    assert mgn1.target == "home_margin" and "matchup_margin_pred" in mgn1.features


def test_a_preset_that_fails_validation_raises_instead_of_being_dropped(monkeypatch):
    from src.lab import presets
    bad = {"name": "x", "description": "x.", "spec": {**NBA_RAW, "features": ["not_a_feature"]}}
    monkeypatch.setitem(presets.PRESETS, "bad", bad)
    with pytest.raises(SpecError):
        presets.list_presets()
