"""Typed live predictions, grades and the value track record (plan 15.1-24).

NFL margin and total versions come from real frozen engine runs on the seed league. NBA and player versions are
frozen with an artifact fitted directly (the same pipeline path), because their engine runs need far more history
than a unit test should seed.
"""
import copy
import hashlib
import math
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from src.lab import live_values, metrics, serialize, spec_backtest, versions
from src.lab.pipelines import build_pipeline
from src.lab.pregame.build import LEAD_MINUTES, build_pregame_features
from src.lab.prop_lines import _closing_label
from src.lab.spec import validate_spec
from src.models import (Game, GameOddsHistory, LiveValueGrade, LiveValuePrediction, ModelVersion, Player,
                        PlayerGameStat)
from tests.lab._builder_helpers import NFL_RAW, done_spec_run
from tests.lab._live_helpers import E1, E2, G1, G2, MIN_TRAIN, WEEK3 as K, make_version, minutes_before, prepare_league
from tests.lab._nba_helpers import add_nba_game, seed_nba_seasons
from tests.lab._player_helpers import add_prop_history, add_prop_window, seed_player_league

MARGIN_RAW = {**NFL_RAW, "target": "home_margin", "model_type": "ridge"}
TOTAL_RAW = {**NFL_RAW, "target": "total_points", "model_type": "ridge"}
NBA_K_NAIVE = datetime(2026, 1, 10, 0, 0)
NBA_K = NBA_K_NAIVE.replace(tzinfo=timezone.utc)
NBA_E1, NBA_E2 = "9001", "9002"
NBA_MARGIN_RAW = {"sport": "nba", "target": "home_margin", "variant": "performance", "features": ["nba_elo_diff"],
                  "model_type": "ridge", "first_test_season": 2026}
NBA_TOTAL_RAW = {**NBA_MARGIN_RAW, "target": "total_points"}
PLAYER_RAW = {"sport": "nba", "target": "player_stat", "stat": "pts", "variant": "performance",
              "features": ["pl_stat_l5", "pl_stat_l10"], "model_type": "ridge", "first_test_season": 2022}
PK_K_NAIVE = datetime(2022, 1, 10, 0, 0)
PK_K = PK_K_NAIVE.replace(tzinfo=timezone.utc)
PK_GAME = "9101"


def at(minutes, kickoff=K):
    return minutes_before(kickoff, minutes)


def run_nfl(db, now, **kw):
    return live_values.write_live_value_predictions(db, now, sport="nfl", elapsed_clock=lambda: 0.0, **kw)


def run_nba(db, now, **kw):
    return live_values.write_live_value_predictions(db, now, sport="nba", elapsed_clock=lambda: 0.0, **kw)


def add_line(db, sport, espn, fetched_at, *, spread=-3.5, total=45.5, source="test"):
    db.add(GameOddsHistory(game_id=espn, sport=sport, spread=spread, total=total, source=source,
                           content_hash=hashlib.sha1(f"{espn}{sport}{fetched_at.isoformat()}{spread}{total}".encode()).hexdigest(),
                           fetched_at=fetched_at.replace(tzinfo=None)))
    db.commit()


def value_rows(db, version_id=None):
    q = "SELECT * FROM live_value_predictions" + ("" if version_id is None else " WHERE model_version_id = :v")
    return db.execute(text(q + " ORDER BY id"), {"v": version_id}).mappings().all()


def typed_version(db, raw, *, artifact=True, version=1, spec_hash=None, tamper=False):
    """A frozen builder version whose artifact is fitted directly on random data in the spec's feature order."""
    spec = validate_spec(raw)
    feats = list(spec.features)
    rng = np.random.default_rng(7)
    X = pd.DataFrame(rng.normal(size=(80, len(feats))), columns=feats)
    y = X.sum(axis=1) * 3.0 + rng.normal(size=80)
    pipe = build_pipeline(spec.model_type, spec.params, "continuous")
    pipe.fit(X, y)
    env = serialize.build_artifact(pipe, spec.model_type, "continuous", feats, 80, spec.spec_hash)
    if tamper:
        env = copy.deepcopy(env)
        env["checksum"] = "0" * 64
    row = ModelVersion(model_key=spec.model_key, variant=spec.variant, sport=spec.sport, target=spec.target,
                       version=version, spec_json=spec.canonical_dict(), spec_hash=spec_hash or spec.spec_hash,
                       recipe_json={}, training_window_json={}, artifact_json=env if artifact else None,
                       created_by="user:1")
    db.add(row)
    db.commit()
    return int(row.id), pipe


@pytest.fixture
def world(lab_db):
    prepare_league(lab_db)
    return lab_db


@pytest.fixture
def final_fits(monkeypatch):
    fits = []
    real = spec_backtest.build_pipeline

    def build(*a, **k):
        pipe = real(*a, **k)
        real_fit = pipe.fit

        def fit(X, y, *args, **kw):
            fits.append({"pipe": pipe, "X": X.copy()})
            return real_fit(X, y, *args, **kw)

        pipe.fit = fit
        return pipe

    monkeypatch.setattr(spec_backtest, "build_pipeline", build)
    return fits


def frozen(db, raw):
    rid = done_spec_run(db, raw)
    return versions.freeze_run(db, rid, actor="user:1")


def nfl_lines(db, minutes=70, **kw):
    for e in (E1, E2):
        add_line(db, "nfl", e, at(minutes), **kw)


# ------------------------------------------------------------------------------------------------- NFL writer

@pytest.mark.parametrize("raw,line", [(MARGIN_RAW, 3.5), (TOTAL_RAW, 45.5)])
def test_stored_pred_value_equals_the_engine_pipeline_and_the_line_is_the_market(world, final_fits, raw, line):
    version = frozen(world, raw)
    pipe = final_fits[-1]["pipe"]
    nfl_lines(world)
    counts = run_nfl(world, at(30))
    assert counts["written"] == 2 and counts["skipped_spec_mismatch"] == 0, counts
    feats, _ = build_pregame_features(world, game_ids=[G1, G2], feature_keys=list(raw["features"]),
                                      include_market=False, fit_missing=False, lead_minutes=LEAD_MINUTES)
    world.rollback()
    cols = version.artifact_json["features"]
    expected = pipe.predict(feats.reindex([G1, G2])[cols].astype(float))
    rows = {r["game_id"]: r for r in value_rows(world, version.id)}
    assert abs(rows[G1]["pred_value"] - expected[0]) <= 1e-9 and abs(rows[G2]["pred_value"] - expected[1]) <= 1e-9
    r = rows[G1]
    assert r["entity_id"] == "" and r["line_value"] == pytest.approx(line) and r["line_source"] == "test"
    assert r["line_fetched_at"] == at(70)
    assert r["features_json"]["as_of"] == (K - timedelta(minutes=60)).isoformat()
    assert set(r["features_json"]["values"]) == set(raw["features"])


def test_nothing_is_written_when_the_write_time_reaches_kickoff(world):
    typed_version(world, MARGIN_RAW)
    nfl_lines(world)
    ticks = iter([0.0, 31 * 60.0])    # the compute took 31 minutes: the write moment is past kickoff
    counts = live_values.write_live_value_predictions(world, at(30), sport="nfl", elapsed_clock=lambda: next(ticks))
    assert counts["written"] == 0 and counts["skipped_started"] == 2 and value_rows(world) == []
    assert run_nfl(world, K)["written"] == 0 and run_nfl(world, K + timedelta(minutes=5))["written"] == 0
    assert value_rows(world) == []


def test_a_rerun_writes_nothing_and_a_home_win_version_is_ignored(world):
    vid, _ = typed_version(world, MARGIN_RAW)
    make_version(world)                                              # a registry home_win version
    nfl_lines(world)
    assert run_nfl(world, at(30))["written"] == 2
    again = run_nfl(world, at(29))
    assert again["due"] == 0 and again["written"] == 0 and len(value_rows(world, vid)) == 2
    assert len(value_rows(world)) == 2


def test_no_line_defers_until_the_cutoff_then_writes_with_a_null_line(world):
    vid, _ = typed_version(world, MARGIN_RAW)
    counts = run_nfl(world, at(40))
    assert counts["due"] == 2 and counts["deferred_waiting_line"] == 2 and counts["written"] == 0
    assert value_rows(world) == []
    counts = run_nfl(world, at(19))
    assert counts["written"] == 2 and counts["written_at_cutoff"] == 2
    row = value_rows(world, vid)[0]
    assert row["line_value"] is None and row["line_source"] is None and row["line_fetched_at"] is None


def test_a_stale_line_does_not_count_as_fresh(world):
    typed_version(world, MARGIN_RAW)
    nfl_lines(world, minutes=120)
    counts = run_nfl(world, at(40))
    assert counts["deferred_waiting_line"] == 2 and counts["written"] == 0


def test_a_game_more_than_60_minutes_away_is_not_due(world):
    typed_version(world, MARGIN_RAW)
    nfl_lines(world)
    assert run_nfl(world, at(61))["due"] == 0


def test_a_spec_mismatch_and_a_tampered_artifact_write_nothing(world):
    typed_version(world, MARGIN_RAW, tamper=True)
    typed_version(world, TOTAL_RAW, spec_hash="f" * 64)
    typed_version(world, {**MARGIN_RAW, "features": ["elo_diff"]}, artifact=False)
    nfl_lines(world)
    counts = run_nfl(world, at(30))
    assert counts["written"] == 0 and counts["skipped_spec_mismatch"] >= 3 and counts["skipped_no_artifact"] == 2
    assert value_rows(world) == []


def test_an_artifact_for_another_spec_is_refused(world):
    other_vid, _ = typed_version(world, TOTAL_RAW)
    spec = validate_spec(MARGIN_RAW)
    donor = world.get(ModelVersion, other_vid).artifact_json
    row = ModelVersion(model_key=spec.model_key, variant=spec.variant, sport=spec.sport, target=spec.target,
                       version=1, spec_json=spec.canonical_dict(), spec_hash=spec.spec_hash, recipe_json={},
                       training_window_json={}, artifact_json=donor, created_by="user:1")
    world.add(row)
    world.commit()
    world.execute(text("DELETE FROM live_value_predictions"))
    nfl_lines(world)
    counts = run_nfl(world, at(30))
    assert counts["skipped_spec_mismatch"] >= 2
    assert value_rows(world, row.id) == []


def test_the_writer_holds_no_transaction_while_it_replays_the_artifact(world, monkeypatch):
    typed_version(world, MARGIN_RAW)
    nfl_lines(world)
    seen = []
    real = serialize.predict_artifact

    def spy(env, X):
        seen.append(world.in_transaction())
        return real(env, X)

    monkeypatch.setattr(serialize, "predict_artifact", spy)
    assert run_nfl(world, at(30))["written"] == 2
    assert seen and not any(seen)


# ------------------------------------------------------------------------------------------------- grader

def _insert_pred(db, vid, game_id, pred, line=None, entity=""):
    row = LiveValuePrediction(model_version_id=vid, game_id=game_id, entity_id=entity, pred_value=pred,
                              line_value=line, created_at=datetime(2024, 9, 1, tzinfo=timezone.utc))
    db.add(row)
    db.commit()
    return int(row.id)


def _grades(db):
    return db.execute(text("SELECT * FROM live_value_grades ORDER BY id")).mappings().all()


def test_grading_arithmetic_for_margin_and_total(world):
    mv, _ = typed_version(world, MARGIN_RAW)
    tv, _ = typed_version(world, TOTAL_RAW)
    played = world.execute(text(
        "SELECT game_id, home_score, away_score FROM nflverse_games WHERE home_score IS NOT NULL ORDER BY game_id "
        "LIMIT 1")).first()
    gid, h, a = played.game_id, played.home_score, played.away_score
    p1 = _insert_pred(world, mv, gid, 4.0, line=2.5)
    p2 = _insert_pred(world, tv, gid, 40.0)
    _insert_pred(world, mv, G1, 1.0)                                  # an unplayed game is never graded
    counts = live_values.grade_live_value_predictions(world, datetime(2024, 10, 1, tzinfo=timezone.utc), sport="nfl")
    assert counts["graded"] == 2 and counts["skipped_dnp"] == 0
    g = {r["prediction_id"]: r for r in _grades(world)}
    margin, total = float(h - a), float(h + a)
    assert g[p1]["actual_value"] == margin and g[p1]["abs_error"] == pytest.approx(abs(4.0 - margin))
    assert g[p1]["sq_error"] == pytest.approx((4.0 - margin) ** 2)
    assert g[p1]["line_abs_error"] == pytest.approx(abs(2.5 - margin))
    assert g[p2]["actual_value"] == total and g[p2]["abs_error"] == pytest.approx(abs(40.0 - total))
    assert g[p2]["line_abs_error"] is None
    again = live_values.grade_live_value_predictions(world, datetime(2024, 10, 2, tzinfo=timezone.utc), sport="nfl")
    assert again["graded"] == 0 and len(_grades(world)) == 2


def test_the_typed_tables_reject_update_and_delete(world):
    mv, _ = typed_version(world, MARGIN_RAW)
    pid = _insert_pred(world, mv, G1, 1.0)
    for statement in ("UPDATE live_value_predictions SET pred_value = 0", "DELETE FROM live_value_predictions"):
        with pytest.raises(DBAPIError):
            with world.begin_nested():
                world.execute(text(statement))
    assert world.execute(text("SELECT pred_value FROM live_value_predictions WHERE id = :i"), {"i": pid}).scalar() == 1.0


# ------------------------------------------------------------------------------------------------- NBA

@pytest.fixture
def nba(lab_db):
    seed_nba_seasons(lab_db, (2025, 2026))
    add_nba_game(lab_db, NBA_E1, 2026, NBA_K_NAIVE, "201", "202")
    add_nba_game(lab_db, NBA_E2, 2026, NBA_K_NAIVE, "203", "204")
    lab_db.commit()
    return lab_db


def nba_lines(db, minutes=70):
    for e in (NBA_E1, NBA_E2):
        add_line(db, "nba", e, at(minutes, NBA_K), spread=-6.5, total=221.5)


@pytest.mark.parametrize("raw,line", [(NBA_MARGIN_RAW, 6.5), (NBA_TOTAL_RAW, 221.5)])
def test_an_nba_version_is_written_for_nba_games_and_graded(nba, raw, line):
    vid, pipe = typed_version(nba, raw)
    nba_lines(nba)
    counts = run_nba(nba, at(30, NBA_K))
    assert counts["written"] == 2, counts
    rows = {r["game_id"]: r for r in value_rows(nba, vid)}
    assert sorted(rows) == [NBA_E1, NBA_E2] and rows[NBA_E1]["entity_id"] == ""
    assert rows[NBA_E1]["line_value"] == pytest.approx(line) and math.isfinite(rows[NBA_E1]["pred_value"])
    nba.execute(text("UPDATE games SET completed = true, state = 'post', home_score = 110, away_score = 100 "
                     "WHERE espn_id = :e AND sport = 'nba'"), {"e": NBA_E1})
    nba.commit()
    graded = live_values.grade_live_value_predictions(nba, NBA_K + timedelta(hours=4), sport="nba")
    assert graded["graded"] == 1
    actual = 10.0 if raw["target"] == "home_margin" else 210.0
    grade = _grades(nba)[0]
    assert grade["actual_value"] == actual and grade["abs_error"] == pytest.approx(abs(rows[NBA_E1]["pred_value"] - actual))


def test_a_slow_nfl_pass_moves_the_nba_pass_clock_forward(nba, monkeypatch):
    """SRV-CR-02: the NBA pass's tip-off guard counts the NFL pass time; no row is written after tip-off."""
    import asyncio
    from sqlalchemy.orm import sessionmaker
    vid, _ = typed_version(nba, NBA_MARGIN_RAW)
    nba_lines(nba)
    clock = {"t": 1000.0}
    monkeypatch.setattr(live_values, "monotonic", lambda: clock["t"])
    real = live_values.write_live_value_predictions
    seen = {}

    def slow_nfl(db, now, *, sport):
        seen[sport] = now
        if sport == "nfl":
            clock["t"] += 31 * 60      # the NFL pass took 31 minutes
            return {}
        return real(db, now, sport=sport, elapsed_clock=lambda: 0.0)

    monkeypatch.setattr(live_values, "write_live_value_predictions", slow_nfl)
    factory = sessionmaker(bind=nba.get_bind(), expire_on_commit=False)
    start = at(30, NBA_K)                                  # the job starts 30 minutes before tip-off
    counts = asyncio.run(live_values.run_live_value_writer(factory, start))
    assert seen["nfl"] == start and seen["nba"] == start + timedelta(minutes=31)
    assert counts["written"] == 0 and counts["skipped_started"] == 2
    nba.expire_all()
    assert value_rows(nba, vid) == []
    monkeypatch.setattr(live_values, "write_live_value_predictions",
                        lambda db, now, *, sport: {} if sport == "nfl" else real(db, now, sport=sport))
    fast = asyncio.run(live_values.run_live_value_writer(factory, start))
    assert fast["written"] == 2
    nba.expire_all()
    rows = value_rows(nba, vid)
    assert len(rows) == 2 and all(r["created_at"] < NBA_K for r in rows)


def test_an_nba_row_with_no_elo_is_dropped_not_median_imputed(nba, monkeypatch):
    """ENG-WR-09: one finite feature is not enough when the spec's Elo is missing."""
    from src.lab.nba import adapter as nba_adapter
    raw = {**NBA_MARGIN_RAW, "features": ["nba_elo_diff", "nba_rest_diff"]}
    vid, _ = typed_version(nba, raw)
    nba_lines(nba)
    real = nba_adapter.build_nba_features

    def no_elo_for_e1(db, **kw):
        feats, prov = real(db, **kw)
        feats = feats.copy()
        if NBA_E1 in feats.index:
            feats.loc[NBA_E1, "nba_elo_diff"] = float("nan")
            feats.loc[NBA_E1, "nba_rest_diff"] = 1.0           # another feature is finite: still not scored
        return feats, prov

    monkeypatch.setattr(nba_adapter, "build_nba_features", no_elo_for_e1)
    counts = run_nba(nba, at(30, NBA_K))
    assert counts["written"] == 1, counts
    assert [r["game_id"] for r in value_rows(nba, vid)] == [NBA_E2]


def test_an_nba_version_never_writes_for_an_nfl_game_and_vice_versa(world):
    nfl_vid, _ = typed_version(world, MARGIN_RAW)
    add_nba_game(world, NBA_E1, 2026, K.replace(tzinfo=None), "201", "202")
    world.commit()
    nba_vid, _ = typed_version(world, NBA_MARGIN_RAW)
    nfl_lines(world)
    add_line(world, "nba", NBA_E1, at(70), spread=-2.0)
    run_nfl(world, at(30))
    run_nba(world, at(30))
    assert {r["game_id"] for r in value_rows(world, nfl_vid)} == {G1, G2}
    assert {r["game_id"] for r in value_rows(world, nba_vid)} == {NBA_E1}


# ------------------------------------------------------------------------------------------------- players

@pytest.fixture
def pl(lab_db):
    league = seed_player_league(lab_db, "nba", seasons=(2021, 2022), steps=12)
    g = Game(espn_id=PK_GAME, sport="nba", season=2022, season_type=2, game_date=PK_K_NAIVE, home_team_id="301",
             home_team_abbr="T301", away_team_id="302", away_team_abbr="T302", state="pre", completed=False)
    lab_db.add(g)
    lab_db.commit()
    return lab_db, league


STAT_TYPE = "player_points"


def prop(db, name, line, minutes, label="open", window=True):
    when = at(minutes, PK_K)
    add_prop_history(db, "nba", PK_GAME, name, STAT_TYPE, line, when)
    have = db.execute(text("SELECT 1 FROM lab_prop_windows WHERE sport = 'nba' AND game_id = :g AND label = :l"),
                      {"g": PK_GAME, "l": label}).first()
    if window and have is None:
        add_prop_window(db, "nba", PK_GAME, label, when)
    db.commit()


def run_pl(db, now, **kw):
    return live_values.write_live_value_predictions(db, now, sport="nba", elapsed_clock=lambda: 0.0, **kw)


def test_player_without_a_prop_line_is_not_predicted(pl):
    db, league = pl
    vid, _ = typed_version(db, PLAYER_RAW)
    with_line, without = "Player 301 1", "Player 301 2"
    prop(db, with_line, 12.5, 80)
    counts = run_pl(db, at(30, PK_K))
    assert counts["written"] == 1, counts
    rows = value_rows(db, vid)
    assert [r["entity_id"] for r in rows] == [league.players[with_line].espn_id]
    assert rows[0]["game_id"] == PK_GAME and rows[0]["line_value"] == 12.5
    assert league.players[without].espn_id not in {r["entity_id"] for r in rows}


def test_two_stored_spellings_of_one_player_give_one_prediction(pl):
    db, league = pl
    vid, _ = typed_version(db, PLAYER_RAW)
    prop(db, "Player 301 1", 12.5, 80)
    prop(db, "Player 301 1 Jr.", 13.5, 85)            # another fetch wrote the name with a suffix
    counts = run_pl(db, at(30, PK_K))
    assert counts["written"] == 1, counts
    assert [r["entity_id"] for r in value_rows(db, vid)] == [league.players["Player 301 1"].espn_id]


def test_two_players_in_the_game_sharing_a_folded_name_are_not_predicted(pl):
    db, league = pl
    vid, _ = typed_version(db, PLAYER_RAW)
    league.players["Player 302 1"].name = "Player 301 1"   # same display name on the other team in this game
    db.commit()
    prop(db, "Player 301 1", 12.5, 80)
    counts = run_pl(db, at(30, PK_K))
    assert counts["written"] == 0 and value_rows(db, vid) == []


def test_the_live_player_history_load_is_bounded_to_the_seasons_features_need(pl, monkeypatch):
    from src.lab.players import adapter
    db, _ = pl
    typed_version(db, PLAYER_RAW)
    calls = []
    real_load = adapter.load_played_games

    def load(db_, sport, stat, first, last):
        calls.append((sport, stat, first, last))
        return real_load(db_, sport, stat, first, last)

    monkeypatch.setattr(adapter, "load_played_games", load)
    prop(db, "Player 301 1", 12.5, 80)
    assert run_pl(db, at(30, PK_K))["written"] == 1
    assert calls == [("nba", "pts", 2021, 2022)]              # the game's season and the one before, not 2017+


def test_the_player_line_source_names_a_non_closing_window_and_the_closing_line_is_never_used(pl):
    db, league = pl
    vid, _ = typed_version(db, PLAYER_RAW)
    name = "Player 301 1"
    closing = _closing_label()
    prop(db, name, 12.5, 80, label="open")
    prop(db, name, 19.5, 62, label=closing)           # a capture in the closing window, still before as_of
    run_pl(db, at(30, PK_K))
    row = value_rows(db, vid)[0]
    assert row["line_value"] == 12.5 and row["line_source"] == "open" and row["line_source"] != closing
    assert row["line_fetched_at"] == at(80, PK_K)


def test_a_line_captured_at_or_after_as_of_is_not_a_comparison_line(pl):
    db, _ = pl
    vid, _ = typed_version(db, PLAYER_RAW)
    prop(db, "Player 301 1", 30.5, 50)                # after as_of (tip - 60): nothing earlier exists
    assert run_pl(db, at(30, PK_K))["written"] == 0 and value_rows(db, vid) == []


def test_player_rows_follow_the_price_rule_and_never_pass_tipoff(pl):
    db, _ = pl
    typed_version(db, PLAYER_RAW)
    prop(db, "Player 301 1", 12.5, 200)               # fetched before tip - 90: stale
    counts = run_pl(db, at(40, PK_K))
    assert counts["deferred_waiting_line"] == 1 and counts["written"] == 0
    counts = run_pl(db, at(19, PK_K))                 # the cutoff: the line exists, so the row is written
    assert counts["written"] == 1 and counts["written_at_cutoff"] == 1
    assert run_pl(db, PK_K)["written"] == 0


def test_did_not_play_is_not_graded(pl):
    db, league = pl
    vid, _ = typed_version(db, PLAYER_RAW)
    played, dnp = "Player 301 1", "Player 301 2"
    prop(db, played, 12.5, 80)
    prop(db, dnp, 8.5, 80)
    assert run_pl(db, at(30, PK_K))["written"] == 2
    gpk = db.query(Game).filter_by(espn_id=PK_GAME).one()
    gpk.completed, gpk.state, gpk.home_score, gpk.away_score = True, "post", 100, 90
    for name, stat, did_not_play in ((played, 17, False), (dnp, None, True)):
        pid = db.query(Player).filter_by(name=name).one().id
        db.add(PlayerGameStat(player_id=pid, game_id=gpk.id, team_id="301", opponent_team_id="302",
                              home_away="home", did_not_play=did_not_play, sport="nba", season=2022, season_type=2,
                              game_date=PK_K_NAIVE, min=None if did_not_play else 30.0, pts=stat))
    db.commit()
    counts = live_values.grade_live_value_predictions(db, PK_K + timedelta(hours=4), sport="nba")
    assert counts["graded"] == 1 and counts["skipped_dnp"] == 1 and counts["candidates"] == 2
    grade = _grades(db)[0]
    assert grade["actual_value"] == 17.0 and grade["line_abs_error"] == pytest.approx(4.5)
    again = live_values.grade_live_value_predictions(db, PK_K + timedelta(hours=5), sport="nba")
    assert again["graded"] == 0 and again["skipped_dnp"] == 1
    # SRV-WR-02: once the game is past the grade window the ungradeable row is no longer read every tick
    later = PK_K + timedelta(days=live_values.PLAYER_GRADE_WINDOW_DAYS, hours=1)
    assert live_values.grade_live_value_predictions(db, later, sport="nba") ==         {"candidates": 0, "graded": 0, "skipped_dnp": 0}
    assert len(_grades(db)) == 1


def test_a_late_stat_inside_the_window_is_still_graded(pl):
    """SRV-WR-02: the window only drops rows that stayed ungradeable; a stat that lands a few days late counts."""
    db, _ = pl
    typed_version(db, PLAYER_RAW)
    name = "Player 301 1"
    prop(db, name, 12.5, 80)
    assert run_pl(db, at(30, PK_K))["written"] == 1
    gpk = db.query(Game).filter_by(espn_id=PK_GAME).one()
    gpk.completed, gpk.state, gpk.home_score, gpk.away_score = True, "post", 100, 90
    db.commit()
    assert live_values.grade_live_value_predictions(db, PK_K + timedelta(hours=4), sport="nba")["skipped_dnp"] == 1
    pid = db.query(Player).filter_by(name=name).one().id
    db.add(PlayerGameStat(player_id=pid, game_id=gpk.id, team_id="301", opponent_team_id="302", home_away="home",
                          did_not_play=False, sport="nba", season=2022, season_type=2, game_date=PK_K_NAIVE,
                          min=30.0, pts=20))
    db.commit()
    counts = live_values.grade_live_value_predictions(db, PK_K + timedelta(days=3), sport="nba")
    assert counts["graded"] == 1 and _grades(db)[0]["actual_value"] == 20.0


def test_count_keys_are_stable(world):
    assert set(run_nfl(world, at(30))) == set(live_values._COUNT_KEYS)
    assert set(live_values.grade_live_value_predictions(world, at(30), sport="nfl")) == set(live_values._GRADE_KEYS)


# ------------------------------------------------------------------------------------------------- track record

def _graded(db, vid, rows):
    for i, (pred, line, actual) in enumerate(rows):
        pid = _insert_pred(db, vid, f"SYN{vid}_{i:04d}", pred, line=line)
        err = pred - actual
        db.add(LiveValueGrade(prediction_id=pid, actual_value=actual, abs_error=abs(err), sq_error=err * err,
                              line_abs_error=None if line is None else abs(line - actual),
                              graded_at=datetime(2024, 10, 1, tzinfo=timezone.utc)))
    db.commit()


def test_value_track_record_arithmetic_and_seeded_interval(world):
    vid, _ = typed_version(world, MARGIN_RAW)
    rows = [(3.0, 1.0, 2.0), (-2.0, -4.0, -3.0), (6.0, 6.0, 1.0), (0.0, 2.0, 4.0), (7.0, 3.0, 5.0),
            (1.0, None, 0.0)]
    _graded(world, vid, rows)
    t = live_values.value_track_record(world, vid)
    errs = [abs(p - a) for p, _l, a in rows]
    assert t["n"] == 6 and t["mae"] == pytest.approx(sum(errs) / 6)
    assert t["rmse"] == pytest.approx(math.sqrt(sum(e * e for e in errs) / 6))
    lined = [(abs(p - a), abs(l - a)) for p, l, a in rows if l is not None]
    assert t["n_with_line"] == 5 and t["mae_line"] == pytest.approx(sum(b for _, b in lined) / 5)
    assert t["mae_diff"] == pytest.approx(sum(a for a, _ in lined) / 5 - sum(b for _, b in lined) / 5)
    again = live_values.value_track_record(world, vid)
    assert again["mae_diff_ci"] == t["mae_diff_ci"] and len(t["mae_diff_ci"]) == 2
    assert t["mae_diff_ci"][0] <= t["mae_diff_ci"][1]
    assert "Small sample" in t["text"]
    assert not any("brier" in k for k in t)


def test_value_track_record_has_no_interval_below_five_lined_rows_and_states_the_evidence_sentence(world):
    vid, _ = typed_version(world, MARGIN_RAW)
    _graded(world, vid, [(3.0, 1.0, 2.0), (1.0, 1.0, 2.0)])
    t = live_values.value_track_record(world, vid)
    assert t["mae_diff"] is None and t["mae_diff_ci"] is None and t["n_with_line"] == 2
    assert "evidence, not a probability score" in t["text"]
    empty = live_values.value_track_record(world, 999999)
    assert empty["n"] == 0 and empty["mae"] is None and "evidence, not a probability score" in empty["text"]


# ------------------------------------------------------------------------------------------------- admin view and wrappers

def _walk_keys(value):
    if isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from _walk_keys(v)
    elif isinstance(value, list):
        for v in value:
            yield from _walk_keys(v)


def test_the_admin_list_shows_a_margin_version_with_a_value_track_and_no_brier_key(world, lab_client, monkeypatch):
    from src.config import settings
    from tests._admin_helpers import add_user, bearer
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    vid, _ = typed_version(world, MARGIN_RAW)
    home_win_id = make_version(world)
    _graded(world, vid, [(3.0, 1.0, 2.0), (1.0, 2.0, 0.0)])
    auth = bearer(world, add_user(world, "analyst_v", ["analyst"]))
    body = lab_client.get("/lab/model-versions", headers=auth).json()
    by_id = {v["id"]: v for v in body["versions"]}
    typed, binary = by_id[vid], by_id[home_win_id]
    assert typed["track"] is None and typed["value_track"] is not None
    assert typed["value_track"]["n"] == 2 and "evidence, not a probability score" in typed["value_track"]["text"]
    assert not any("brier" in str(k).lower() for k in _walk_keys(typed))
    assert typed["gate"]["ok"] is False and typed["gate"]["reasons"]
    assert binary["track"] is not None and "value_track" not in binary and "brier" in binary["track"]


def test_the_scheduled_wrappers_run_nfl_then_nba_and_merge_counts(monkeypatch):
    import asyncio
    order = []
    closed = []

    class FakeDb:
        def close(self):
            closed.append(True)

    def fake_write(db, now, *, sport):
        order.append(("write", sport))
        return {"due": 1, "written": 2 if sport == "nfl" else 3}

    def fake_grade(db, now, *, sport):
        order.append(("grade", sport))
        return {"candidates": 1, "graded": 1, "skipped_dnp": 2 if sport == "nba" else 0}

    monkeypatch.setattr(live_values, "write_live_value_predictions", fake_write)
    monkeypatch.setattr(live_values, "grade_live_value_predictions", fake_grade)
    now = datetime(2024, 9, 22, tzinfo=timezone.utc)
    written = asyncio.run(live_values.run_live_value_writer(FakeDb, now))
    graded = asyncio.run(live_values.run_live_value_grader(FakeDb, now))
    assert order == [("write", "nfl"), ("write", "nba"), ("grade", "nfl"), ("grade", "nba")]
    assert written["written"] == 5 and written["due"] == 2 and graded["skipped_dnp"] == 2 and graded["graded"] == 2
    assert set(written) == set(live_values._COUNT_KEYS) and closed == [True] * 4
