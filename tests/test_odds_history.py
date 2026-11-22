"""Quick 008: append-only odds history snapshots."""
import pytest
from sqlalchemy import inspect

import main
from src.core import odds_history
from src.core.migrations import upgrade_to_head
from src.models import GameOdds, GameOddsHistory, PlayerProp, PlayerPropHistory
from tests._pgdb import file_engine, session_factory


@pytest.fixture
def db(tmp_path):
    engine = file_engine(tmp_path)
    s = session_factory(engine)()
    yield s
    s.close()


def _odds(**kw):
    base = dict(game_id="g1", sport="nfl", home_ml_odds=-150, away_ml_odds=130, spread=-3.5,
                spread_odds=-110, spread_away_odds=-110, total=44.5, over_odds=-110,
                under_odds=-110, source="x")
    base.update(kw)
    return GameOdds(**base)


def _prop(line=1.5, price=-110, name="A"):
    return PlayerProp(game_id="g1", sport="nfl", player_id=name, player_name=name, team="X",
                      stat_type="hits", line=line, price=price, source="x")


def test_first_snapshot_written_then_identical_skipped(db):
    rec = _odds()
    db.add(rec)
    assert odds_history.record_game_odds_snapshot(db, rec) is True
    db.commit()
    assert odds_history.record_game_odds_snapshot(db, rec) is False
    db.commit()
    assert db.query(GameOddsHistory).count() == 1


def test_changed_line_appends_and_keeps_first(db):
    rec = _odds()
    db.add(rec)
    odds_history.record_game_odds_snapshot(db, rec)
    db.commit()
    rec.spread = -4.5
    assert odds_history.record_game_odds_snapshot(db, rec) is True
    db.commit()
    rows = db.query(GameOddsHistory).order_by(GameOddsHistory.id).all()
    assert [r.spread for r in rows] == [-3.5, -4.5]


def test_int_and_float_of_same_value_hash_equal(db):
    """LO-03: -3 (int) and -3.0 (float) store identically, so no duplicate snapshot."""
    first = _odds(spread=-3, total=44, home_ml_odds=-150.0)
    db.add(first)
    assert odds_history.record_game_odds_snapshot(db, first) is True
    db.commit()
    again = _odds(spread=-3.0, total=44.0, home_ml_odds=-150)
    assert odds_history.record_game_odds_snapshot(db, again) is False
    assert odds_history.record_prop_snapshots(db, [_prop(line=1, price=-110.0)]) == 1
    db.commit()
    assert odds_history.record_prop_snapshots(db, [_prop(line=1.0, price=-110)]) == 0
    assert db.query(GameOddsHistory).count() == 1


def test_props_history_survives_delete_and_reinsert(db):
    main._replace_game_props(db, "nfl", "g1", [_prop(), _prop(name="B")])
    db.commit()
    main._replace_game_props(db, "nfl", "g1", [_prop(), _prop(name="B")])
    db.commit()
    assert db.query(PlayerPropHistory).count() == 2
    main._replace_game_props(db, "nfl", "g1", [_prop(line=2.5), _prop(name="B")])
    db.commit()
    hist = db.query(PlayerPropHistory).filter_by(player_id="A").order_by(PlayerPropHistory.id).all()
    assert [h.line for h in hist] == [1.5, 2.5]
    assert db.query(PlayerProp).count() == 2


def test_history_failure_does_not_break_refresh(db, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("nope")
    monkeypatch.setattr(odds_history, "_record_props", boom)
    monkeypatch.setattr(odds_history, "_record_game", boom)
    rec = _odds()
    db.add(rec)
    assert odds_history.record_game_odds_snapshot(db, rec) is False
    main._replace_game_props(db, "nfl", "g1", [_prop()])
    db.commit()
    assert db.query(PlayerProp).count() == 1
    assert db.query(GameOdds).count() == 1
    assert db.query(GameOddsHistory).count() == 0


def test_migration_idempotent(tmp_path):
    engine = file_engine(tmp_path)
    upgrade_to_head(engine.url)
    upgrade_to_head(engine.url)
    insp = inspect(engine)
    assert {"game_odds_history", "player_prop_history"} <= set(insp.get_table_names())
    assert insp.get_foreign_keys("player_prop_history") == []
    idx = {i["name"] for i in insp.get_indexes("game_odds_history")}
    assert "ix_game_odds_history_key" in idx


def test_alternate_lines_for_one_player_stat_do_not_rewrite_every_refresh(db):
    """A fetch with two lines for the same player and stat is one snapshot, compared as a set."""
    alts = [_prop(line=1.5, price=-110), _prop(line=2.5, price=180)]
    assert odds_history.record_prop_snapshots(db, alts) == 2
    db.commit()
    again = [_prop(line=2.5, price=180), _prop(line=1.5, price=-110)]  # same set, other order
    assert odds_history.record_prop_snapshots(db, again) == 0
    db.commit()
    assert db.query(PlayerPropHistory).count() == 2
    moved = [_prop(line=1.5, price=-125), _prop(line=2.5, price=180)]
    assert odds_history.record_prop_snapshots(db, moved) == 2  # full current set is re-written
    db.commit()
    assert db.query(PlayerPropHistory).count() == 4
