"""PostgreSQL baseline preserves MLB columns, nullable history and uniqueness."""

from datetime import datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from src.core.migrations import upgrade_to_head
from src.models import Game, Player, PlayerGameStat, Prediction, TeamGameStat
from tests._pgdb import pg_engine

# Frozen feature-column contract, independent of the retired additive migrations.
MLB_COLS = {
    "player_game_stats": "bat_ab bat_r bat_h bat_2b bat_3b bat_hr bat_rbi bat_bb bat_so bat_sb bat_hbp bat_pitches pit_outs pit_h pit_r pit_er pit_bb pit_k pit_hr pit_pitches pit_strikes pit_bf".split(),
    "team_game_stats": "hits home_runs walks strikeouts errors lob".split(),
    "games": ["was_suspended"],
    "predictions": "line_spread line_total scoring_version resolved_at void_reason sgp_hits sgp_effective_legs sgp_total_multiplier parlay_decimal_placed parlay_decimal_final placed_live odds_source odds_provider odds_as_of".split(),
}


def _cols(eng, table):
    with eng.connect() as conn:
        return set(conn.execute(text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name=:table"
        ), {"table": table}).scalars())


def test_baseline_has_all_mlb_columns():
    eng = pg_engine()
    for table, cols in MLB_COLS.items():
        assert set(cols) <= _cols(eng, table)
    assert "bat_ab" in MLB_COLS["player_game_stats"] and "lob" in MLB_COLS["team_game_stats"]


def test_nullable_mlb_columns_preserve_existing_records(pg_session):
    """Pre-feature records can keep unknown stats; startup must not rewrite them."""
    player = Player(espn_id="p1", sport="mlb", name="A", search_name="a")
    game = Game(espn_id="g1", sport="mlb")
    pg_session.add_all([player, game])
    pg_session.flush()
    pg_session.add_all([
        PlayerGameStat(player_id=player.id, game_id=game.id, sport="mlb"),
        TeamGameStat(team_id="t", game_id=game.id, sport="mlb"),
        Prediction(game_id="g1", sport="mlb", game_name="x", prediction_type="spread", pick="NYY"),
    ])
    pg_session.commit()
    pg_session.expire_all()
    for model in (Game, Player, PlayerGameStat, TeamGameStat, Prediction):
        assert pg_session.query(model).count() == 1
    assert pg_session.query(Prediction).one().line_spread is None
    assert pg_session.query(Game).one().was_suspended is None
    assert pg_session.query(PlayerGameStat).one().bat_ab is None
    assert pg_session.query(TeamGameStat).one().lob is None


def test_upgrade_is_idempotent_and_preserves_mlb_records():
    eng = pg_engine()
    with sessionmaker(bind=eng)() as session:
        session.add(Game(espn_id="g1", sport="mlb", was_suspended=1))
        session.commit()
    before = {table: _cols(eng, table) for table in MLB_COLS}
    upgrade_to_head(eng.url)
    upgrade_to_head(eng.url)
    assert before == {table: _cols(eng, table) for table in MLB_COLS}
    with sessionmaker(bind=eng)() as session:
        game = session.query(Game).one()
        assert game.espn_id == "g1" and game.was_suspended == 1


def test_two_way_player_single_row(pg_session):
    p = Player(espn_id="1", sport="mlb", name="Two Way", search_name="two way")
    g = Game(espn_id="g1", sport="mlb", season=2026, season_type=2, game_date=datetime(2026, 5, 1))
    pg_session.add_all([p, g])
    pg_session.commit()
    pg_session.add(PlayerGameStat(player_id=p.id, game_id=g.id, sport="mlb", bat_ab=4, bat_h=2, pit_outs=20, pit_k=7))
    pg_session.commit()
    row = pg_session.query(PlayerGameStat).one()
    assert row.bat_ab == 4 and row.pit_outs == 20
    pg_session.add(PlayerGameStat(player_id=p.id, game_id=g.id, sport="mlb", pit_outs=3))
    with pytest.raises(IntegrityError):
        pg_session.commit()
    pg_session.rollback()
