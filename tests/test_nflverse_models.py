"""Phase 12 storage layout: tables, keys and constraints."""

from tests._pgdb import pg_engine

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from src.models import (
    Base,
    NflverseAsset,
    NflverseFtnPlay,
    NflverseGame,
    NflverseNgs,
    NflversePlay,
    NflversePlayer,
    NflversePlayerGame,
    NflversePlayerStat,
    NflverseStage,
    NflverseTeamGame,
    User,
    UserPinnedMetric,
)
from src.nflverse.columns import PBP_COLUMNS

TABLES = {
    "nflverse_plays", "nflverse_ftn_plays", "nflverse_player_game", "nflverse_team_game",
    "nflverse_player_stats", "nflverse_ngs", "nflverse_players", "nflverse_games",
    "nflverse_assets", "nflverse_stage", "user_pinned_metrics",
}


@pytest.fixture
def engine():
    eng = pg_engine()

    yield eng
    eng.dispose()


@pytest.fixture
def db(engine):
    s = sessionmaker(bind=engine)()
    yield s
    s.close()


def test_baseline_has_eleven_nflverse_tables(engine):
    names = set(Base.metadata.tables)
    assert TABLES <= names
    from sqlalchemy import inspect
    assert TABLES <= set(inspect(engine).get_table_names())


def test_play_columns_match_contract_and_ftn_is_separate():
    assert [c.name for c in NflversePlay.__table__.columns] == list(PBP_COLUMNS)
    assert NflverseFtnPlay.__tablename__ != NflversePlay.__tablename__
    ftn_cols = {c.name for c in NflverseFtnPlay.__table__.columns}
    assert "play_type" not in ftn_cols and "epa" not in ftn_cols
    assert {"starting_hash", "n_defense_box", "qb_location"} <= ftn_cols
    from src.models import NflverseParticipation
    part = NflverseParticipation.__table__
    assert [c.name for c in part.primary_key.columns] == ["nflverse_game_id", "play_id"]
    assert {"season", "route", "was_pressure", "defense_coverage_type",
            "number_of_pass_rushers", "defense_man_zone_type"} <= set(part.c.keys())


def test_duplicate_play_key_rejected(db):
    db.add(NflversePlay(game_id="2025_01_A_B", play_id=1, season=2025, season_type="REG"))
    db.commit()
    db.add(NflversePlay(game_id="2025_01_A_B", play_id=1, season=2025, season_type="REG"))
    with pytest.raises(IntegrityError):
        db.commit()


def test_pinned_metric_unique(db):
    db.add(User(username="u", email="u@example.com"))
    db.commit()
    uid = db.query(User).one().id
    db.add(UserPinnedMetric(user_id=uid, sport="nfl", scope="player", metric_key="cpoe"))
    db.commit()
    db.add(UserPinnedMetric(user_id=uid, sport="nfl", scope="team", metric_key="cpoe"))
    db.commit()
    db.add(UserPinnedMetric(user_id=uid, sport="nfl", scope="player", metric_key="cpoe"))
    with pytest.raises(IntegrityError):
        db.commit()


def test_asset_pk_rejects_duplicates(db):
    db.add(NflverseAsset(dataset="pbp", partition="2025", state="pending", generation=0))
    db.commit()
    db.add(NflverseAsset(dataset="pbp", partition="2025", state="pending", generation=0))
    with pytest.raises(IntegrityError):
        db.commit()


def test_other_models_importable():
    for model in (NflverseGame, NflverseNgs, NflversePlayer, NflversePlayerGame,
                  NflversePlayerStat, NflverseStage, NflverseTeamGame):
        assert model.__table__.primary_key.columns
