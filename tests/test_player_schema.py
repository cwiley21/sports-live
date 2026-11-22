"""PostgreSQL player schema and data constraints."""

from datetime import datetime

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from src.core.migrations import upgrade_to_head
from tests._pgdb import pg_engine
from src.models import Game, Player, PlayerGameStat, PlayerStatus, TeamGameStat

TABLES = {"players", "player_status", "games", "player_game_stats", "team_game_stats"}


@pytest.fixture
def session():
    eng = pg_engine()
    s = sessionmaker(bind=eng)()
    yield s
    s.close()


def _seed(s):
    p = Player(espn_id="1", sport="nba", name="A B", search_name="a b")
    g = Game(espn_id="g1", sport="nba", season=2025, season_type=2, game_date=datetime(2025, 1, 1))
    s.add_all([p, g])
    s.commit()
    return p, g


def test_rows_and_nullable_nfl_columns(session):
    p, g = _seed(session)
    session.add(PlayerStatus(player_id=p.id, injury_status="Out"))
    session.add(PlayerGameStat(player_id=p.id, game_id=g.id, sport="nba", pts=30, min=35.5))
    session.add(TeamGameStat(team_id="t1", game_id=g.id, sport="nba", points_for=100))
    session.commit()
    row = session.query(PlayerGameStat).one()
    assert row.pts == 30 and row.pass_yds is None and row.def_ff is None


def test_unique_player_game(session):
    p, g = _seed(session)
    session.add(PlayerGameStat(player_id=p.id, game_id=g.id))
    session.commit()
    session.add(PlayerGameStat(player_id=p.id, game_id=g.id))
    with pytest.raises(IntegrityError):
        session.commit()


def test_unique_team_game(session):
    _, g = _seed(session)
    session.add(TeamGameStat(team_id="t1", game_id=g.id))
    session.commit()
    session.add(TeamGameStat(team_id="t1", game_id=g.id))
    with pytest.raises(IntegrityError):
        session.commit()


def test_unique_player_espn_sport(session):
    _seed(session)
    session.add(Player(espn_id="1", sport="nba"))
    with pytest.raises(IntegrityError):
        session.commit()


def test_baseline_tables_remain_after_repeated_upgrade():
    """Alembic idempotence replaces retired SQLite journal-mode checks."""
    eng = pg_engine()
    upgrade_to_head(eng.url)
    upgrade_to_head(eng.url)
    assert TABLES <= set(inspect(eng).get_table_names())
