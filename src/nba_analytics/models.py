"""Phase 14 NBA advanced-analytics tables (schema owned by Alembic revision p14_nba_analytics).

Design rules:
- Rates are never stored. Every row holds raw counters (and minutes); a season or last-N-games
  rate is computed at read time from pooled sums (a season TS% is total points over total
  shooting attempts, not the mean of 82 game percentages).
- ``season`` is the ESPN end-year label everywhere (2026 = the 2025-26 season) and
  ``season_type`` is ESPN's integer (2 regular season, 3 postseason).
- ``poss_game`` on ``nba_team_game`` is symmetric: both team rows of one game carry the same
  number. Phase 15 (R-10) reads it together with ``pts`` and ``opp_pts`` for points per 100
  possessions and pace.
- Column types of game_id / team_id / player_id match ``games`` / ``team_game_stats`` /
  ``player_game_stats`` so joins need no casts. There are NO foreign keys to the ESPN tables:
  rollups are rebuilt by delete-and-insert and must never block (or cascade from) an ESPN
  re-ingest.
- NBA.com ids (``nba_team_id``, ``nba_player_id``, person ids inside ``player_ids``) are
  strings, for example "1610612737".
"""
from datetime import datetime

from sqlalchemy import (
    JSON, Boolean, Column, DateTime, Float, Index, Integer, PrimaryKeyConstraint, String, Text,
)
from sqlalchemy.dialects.postgresql import JSONB

from src.models import Base


# JSONB on PostgreSQL (the only database that runs this schema). The generic JSON variant exists
# solely so legacy tooling that renders Base.metadata on a throwaway SQLite file (the pg_copy
# source fixtures) can still compile the table; it never reaches a real database.
JSONB_COMPAT = JSON().with_variant(JSONB(), "postgresql")


def _counter() -> Column:
    return Column(Integer, default=0, nullable=False)


class NbaTeamGame(Base):
    """One team's per-game counters, its opponent's counters, and the game possessions."""

    __tablename__ = "nba_team_game"
    __table_args__ = (
        PrimaryKeyConstraint("game_id", "team_id", name="pk_nba_team_game"),
        Index("ix_nba_tg_window", "season", "season_type", "team_id", "game_date"),
    )

    game_id = Column(Integer, nullable=False)  # games.id
    team_id = Column(String, nullable=False)  # ESPN team id, as team_game_stats.team_id
    opp_team_id = Column(String)
    season = Column(Integer)
    season_type = Column(Integer)
    game_date = Column(DateTime)
    is_home = Column(Boolean)
    # own counters
    fga = _counter()
    fgm = _counter()
    fg3m = _counter()
    fta = _counter()
    ftm = _counter()
    oreb = _counter()
    tov = _counter()
    pts = _counter()
    # opponent counters
    opp_fga = _counter()
    opp_fgm = _counter()
    opp_fg3m = _counter()
    opp_fta = _counter()
    opp_ftm = _counter()
    opp_oreb = _counter()
    opp_tov = _counter()
    opp_pts = _counter()
    team_min = Column(Integer)  # 240 + 25 * ot_periods
    ot_periods = Column(Integer, default=0, nullable=False)
    poss_game = Column(Float)  # symmetric game possessions (same on both team rows)
    calc_version = Column(Integer, nullable=False)
    built_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class NbaPlayerGame(Base):
    """One player's per-game counters plus the team totals usage and assist rate need."""

    __tablename__ = "nba_player_game"
    __table_args__ = (
        PrimaryKeyConstraint("game_id", "player_id", name="pk_nba_player_game"),
        Index("ix_nba_pg_window", "season", "season_type", "player_id", "game_date"),
        Index("ix_nba_pg_team_game", "team_id", "game_id"),
    )

    game_id = Column(Integer, nullable=False)  # games.id
    player_id = Column(Integer, nullable=False)  # players.id
    team_id = Column(String)
    season = Column(Integer)
    season_type = Column(Integer)
    game_date = Column(DateTime)
    minutes = Column(Float, nullable=False)  # only rows with minutes > 0 are stored
    pts = _counter()
    fga = _counter()
    fgm = _counter()
    fg3m = _counter()
    fta = _counter()
    ftm = _counter()
    ast = _counter()
    tov = _counter()
    # team totals in the same game
    team_min = Column(Integer)
    team_fga = _counter()
    team_fgm = _counter()
    team_fta = _counter()
    team_tov = _counter()
    calc_version = Column(Integer, nullable=False)
    built_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class NbaLineupSeason(Base):
    """Season lineup group from stats.nba.com (5-man or smaller groups)."""

    __tablename__ = "nba_lineup_season"
    __table_args__ = (
        PrimaryKeyConstraint(
            "season", "season_type", "nba_team_id", "group_id", name="pk_nba_lineup_season",
        ),
    )

    season = Column(Integer, nullable=False)
    season_type = Column(Integer, nullable=False)
    nba_team_id = Column(String, nullable=False)
    group_id = Column(String, nullable=False)
    player_ids = Column(JSONB_COMPAT, nullable=False)  # list of NBA.com person ids (strings)
    group_name = Column(Text)
    minutes = Column(Float)
    gp = Column(Integer)
    poss = Column(Float, nullable=True)
    off_rating = Column(Float, nullable=True)
    def_rating = Column(Float, nullable=True)
    net_rating = Column(Float, nullable=True)
    fetched_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class NbaShot(Base):
    """One shot attempt (ShotChartDetail). About 2.4 million rows over 11 seasons."""

    __tablename__ = "nba_shot"
    __table_args__ = (
        PrimaryKeyConstraint(
            "season", "season_type", "game_id", "game_event_id", "nba_player_id",
            name="pk_nba_shot",
        ),
        Index("ix_nba_shot_player", "season", "season_type", "nba_player_id"),
        Index("ix_nba_shot_team", "season", "season_type", "nba_team_id"),
    )

    season = Column(Integer, nullable=False)
    season_type = Column(Integer, nullable=False)
    game_id = Column(String, nullable=False)  # NBA.com game id (string, not games.id)
    game_event_id = Column(Integer, nullable=False)
    nba_player_id = Column(String, nullable=False)
    nba_team_id = Column(String)
    loc_x = Column(Integer)  # tenths of feet, as the API returns them
    loc_y = Column(Integer)
    made = Column(Boolean)
    shot_type = Column(String)  # 2PT or 3PT
    zone_basic = Column(String)
    zone_area = Column(String)
    zone_range = Column(String)
    distance_ft = Column(Float)


class NbaShotLeagueZone(Base):
    """League-wide totals per shot zone, the baseline for zone comparisons."""

    __tablename__ = "nba_shot_league_zone"
    __table_args__ = (
        PrimaryKeyConstraint("season", "season_type", "zone_basic", name="pk_nba_shot_league_zone"),
    )

    season = Column(Integer, nullable=False)
    season_type = Column(Integer, nullable=False)
    zone_basic = Column(String, nullable=False)
    fga = Column(Integer, default=0, nullable=False)
    fgm = Column(Integer, default=0, nullable=False)
    fg_pct = Column(Float)
    fetched_at = Column(DateTime, default=datetime.utcnow, nullable=False)
