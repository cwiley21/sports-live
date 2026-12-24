"""Database models for users, predictions, and leaderboards."""

from sqlalchemy import BigInteger, CheckConstraint, Column, Integer, String, Float, Date, DateTime, Boolean, ForeignKey, Table, UniqueConstraint, Index, JSON, Text, text, MetaData
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import relationship
import uuid
from datetime import datetime, timezone

# Frozen once 0001_baseline ships: later renames require a migration. Existing
# explicitly named constraints (for example uq_pgs_player_game) stay unchanged.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}
Base = declarative_base(metadata=MetaData(naming_convention=NAMING_CONVENTION))

# Association table for user predictions
user_predictions = Table(
    "user_predictions",
    Base.metadata,
    Column("user_id", Integer, ForeignKey("users.id"), primary_key=True),
    Column("prediction_id", Integer, ForeignKey("predictions.id"), primary_key=True),
)


class User(Base):
    """User model for storing user account information."""

    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    username = Column(String(50), unique=True, nullable=False, index=True)
    email = Column(String(120), unique=True, nullable=False, index=True)
    # True once a provider has verified `email` for this row. NULL means unknown (rows from
    # before this was recorded) and is not trusted for email-based account linking.
    email_verified = Column(Boolean, nullable=True)
    oauth_provider = Column(String(50), nullable=True)  # google, discord, etc.
    oauth_id = Column(String(255), nullable=True, unique=True)
    display_name = Column(String(100))
    avatar_url = Column(String(500), nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    predictions = relationship(
        "Prediction",
        secondary=user_predictions,
        back_populates="users",
    )
    leaderboard_entries = relationship("LeaderboardEntry", back_populates="user")
    bankroll_entries = relationship("BettingBankroll", back_populates="user")

    def __repr__(self):
        return f"<User {self.username}>"


class UserIdentity(Base):
    """One provider account linked to a user; a user has one row per linked provider."""

    __tablename__ = "user_identities"
    __table_args__ = (
        UniqueConstraint("provider", "provider_user_id", name="uq_user_identities_provider_user"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    provider = Column(String(50), nullable=False)
    provider_user_id = Column(String(255), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class AuthSession(Base):
    """One signed-in device/session; JWTs carry its id as the `sid` claim."""

    __tablename__ = "auth_sessions"

    id = Column(String(32), primary_key=True, default=lambda: uuid.uuid4().hex)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    last_reissued_at = Column(DateTime, default=datetime.utcnow)
    revoked_at = Column(DateTime, nullable=True)
    user_agent = Column(String(255), nullable=True)


class Prediction(Base):
    """Prediction model for storing user game predictions."""

    __tablename__ = "predictions"

    id = Column(Integer, primary_key=True)
    game_id = Column(String(50), nullable=False, index=True)
    sport = Column(String(10), nullable=False, index=True, default="nfl", server_default="nfl")
    game_name = Column(String(200), nullable=False)
    prediction_type = Column(String(50), nullable=False)  # spread, moneyline, over_under
    pick = Column(String(50), nullable=False)  # team abbreviation or O/U
    confidence = Column(Float, default=0.5)  # 0.0 to 1.0
    play_type = Column(String(20), nullable=True)  # power, flex (SGP only)
    wager_amount = Column(Float, default=100.0, server_default="100")
    payout_multiplier = Column(Float, nullable=True)
    game_start_time = Column(DateTime, nullable=True)
    is_locked = Column(Boolean, default=False)  # Lock after game starts
    is_correct = Column(Boolean, nullable=True)  # null until game resolves
    points_awarded = Column(Integer, default=0)
    # Line snapshot at pick time (GameOdds.spread/total); NULL for legacy, moneyline and prop picks
    line_spread = Column(Float, nullable=True)
    line_total = Column(Float, nullable=True)
    # SGP resolution (Phase 7); scoring_version NULL = legacy row, 2 = created in Phase 7+
    scoring_version = Column(Integer, nullable=True)
    resolved_at = Column(DateTime, nullable=True)
    void_reason = Column(String(40), nullable=True)
    sgp_hits = Column(Integer, nullable=True)
    sgp_effective_legs = Column(Integer, nullable=True)
    # TOTAL-return multiplier actually paid (0.4 for a 0.4x result, 1.0 for a refund)
    sgp_total_multiplier = Column(Float, nullable=True)
    # Parlay (Phase 7.2): combined decimal incl. same-game haircut at placement /
    # after push-void repricing at settlement; NULL for non-parlay rows
    parlay_decimal_placed = Column(Float, nullable=True)
    parlay_decimal_final = Column(Float, nullable=True)
    # Live betting (Phase 10): NULL = legacy/unknown, False = pregame, True = placed live.
    # odds_as_of is the Odds API market last_update (naive UTC); game_start_time stays kickoff.
    placed_live = Column(Boolean, nullable=True)
    odds_source = Column(String(20), nullable=True)
    odds_provider = Column(String(40), nullable=True)
    odds_as_of = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    users = relationship(
        "User",
        secondary=user_predictions,
        back_populates="predictions",
    )
    sgp_picks = relationship("SGPPick", back_populates="prediction", cascade="all, delete-orphan")
    parlay_legs = relationship("ParlayLeg", back_populates="prediction", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<Prediction{self.game_name} - {self.pick}>"


class LeaderboardEntry(Base):
    """Leaderboard model for tracking weekly/season standings."""

    __tablename__ = "leaderboard_entries"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    sport = Column(String(10), nullable=False, index=True, default="all", server_default="all")
    week = Column(Integer, nullable=False)
    season = Column(Integer, nullable=False)
    total_points = Column(Integer, default=0)
    predictions_made = Column(Integer, default=0)
    predictions_correct = Column(Integer, default=0)
    accuracy = Column(Float, default=0.0)
    rank = Column(Integer, nullable=True)
    points_wagered = Column(Integer, default=0, server_default="0")
    points_won = Column(Integer, default=0, server_default="0")
    net_points = Column(Integer, default=0, server_default="0")
    roi = Column(Float, default=0.0, server_default="0")
    current_streak = Column(Integer, default=0, server_default="0")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    user = relationship("User", back_populates="leaderboard_entries")

    def __repr__(self):
        return f"<LeaderboardEntry Week {self.week} - {self.user.username}: {self.total_points}pts>"


class GameCache(Base):
    """Cache model for storing recently fetched ESPN game data."""

    __tablename__ = "game_cache"

    id = Column(Integer, primary_key=True)
    game_id = Column(String(50), unique=True, nullable=False, index=True)
    game_data = Column(String, nullable=False)  # JSON string
    cached_at = Column(DateTime, default=datetime.utcnow)
    expires_at = Column(DateTime, nullable=False)

    def __repr__(self):
        return f"<GameCache {self.game_id}>"


class GameOdds(Base):
    """Odds for a game (moneyline, spread, total)."""

    __tablename__ = "game_odds"

    # ESPN ids can collide across sports, so a row is identified by (game_id, sport).
    __table_args__ = (Index("uq_game_odds_game_sport", "game_id", "sport", unique=True),)

    id = Column(Integer, primary_key=True)
    game_id = Column(String(50), nullable=False, index=True)
    sport = Column(String(10), nullable=False, index=True)
    home_ml_odds = Column(Integer, nullable=True)
    away_ml_odds = Column(Integer, nullable=True)
    home_ml_prob = Column(Float, nullable=True)
    away_ml_prob = Column(Float, nullable=True)
    spread = Column(Float, nullable=True)
    spread_odds = Column(Integer, nullable=True)  # home-side price
    spread_away_odds = Column(Integer, nullable=True)  # away-side price; NULL = unknown
    total = Column(Float, nullable=True)
    over_odds = Column(Integer, nullable=True)
    under_odds = Column(Integer, nullable=True)
    source = Column(String(50), nullable=True)
    fetched_at = Column(DateTime, default=datetime.utcnow)


class PlayerProp(Base):
    """Player prop lines for SGP."""

    __tablename__ = "player_props"

    id = Column(Integer, primary_key=True)
    game_id = Column(String(50), nullable=False, index=True)
    sport = Column(String(10), nullable=False, index=True)
    player_id = Column(String(50), nullable=False)
    player_name = Column(String(100), nullable=False)
    team = Column(String(10), nullable=False)
    stat_type = Column(String(50), nullable=False)
    line = Column(Float, nullable=False)
    price = Column(Integer, nullable=True)  # Odds API price for payout multiplier
    source = Column(String(50), nullable=True)
    fetched_at = Column(DateTime, default=datetime.utcnow)


class GameOddsHistory(Base):
    """Append-only snapshots of game odds (no FK; independent of game_odds rows)."""

    __tablename__ = "game_odds_history"
    __table_args__ = (Index("ix_game_odds_history_key", "game_id", "sport", "fetched_at"),)

    id = Column(Integer, primary_key=True)
    game_id = Column(String(50), nullable=False)
    sport = Column(String(10), nullable=False)
    home_ml_odds = Column(Integer, nullable=True)
    away_ml_odds = Column(Integer, nullable=True)
    spread = Column(Float, nullable=True)
    spread_odds = Column(Integer, nullable=True)
    spread_away_odds = Column(Integer, nullable=True)
    total = Column(Float, nullable=True)
    over_odds = Column(Integer, nullable=True)
    under_odds = Column(Integer, nullable=True)
    source = Column(String(50), nullable=True)
    content_hash = Column(String(40), nullable=False)
    fetched_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class PlayerPropHistory(Base):
    """Append-only snapshots of player prop lines (no FK to player_props)."""

    __tablename__ = "player_prop_history"
    __table_args__ = (
        Index("ix_player_prop_history_key", "game_id", "sport", "player_id", "stat_type", "fetched_at"),
    )

    id = Column(Integer, primary_key=True)
    game_id = Column(String(50), nullable=False)
    sport = Column(String(10), nullable=False)
    player_id = Column(String(50), nullable=False)
    player_name = Column(String(100), nullable=False)
    team = Column(String(10), nullable=False)
    stat_type = Column(String(50), nullable=False)
    line = Column(Float, nullable=False)
    price = Column(Integer, nullable=True)
    source = Column(String(50), nullable=True)
    content_hash = Column(String(40), nullable=False)
    fetched_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class SGPPick(Base):
    """Single Game Parlay pick (child of Prediction)."""

    __tablename__ = "sgp_picks"

    id = Column(Integer, primary_key=True)
    prediction_id = Column(Integer, ForeignKey("predictions.id"), nullable=False, index=True)
    player_prop_id = Column(Integer, ForeignKey("player_props.id"), nullable=False, index=True)
    pick = Column(String(10), nullable=False)  # more or less
    is_correct = Column(Boolean, nullable=True)
    # Leg snapshot at pick time (player_props rows get replaced on refresh)
    stat_type = Column(String(50), nullable=True)
    line = Column(Float, nullable=True)
    player_name = Column(String(100), nullable=True)
    player_espn_id = Column(String(50), nullable=True)
    # Leg result: pending | hit | miss | void
    leg_status = Column(String(10), nullable=True)
    actual_value = Column(Float, nullable=True)
    void_reason = Column(String(40), nullable=True)
    settled_at = Column(DateTime, nullable=True)

    prediction = relationship("Prediction", back_populates="sgp_picks")


class ParlayLeg(Base):
    """Game parlay leg (child of Prediction with prediction_type='parlay').

    Self-contained: carries its own sport/game/start/odds so legs of any kind can coexist.
    """

    __tablename__ = "parlay_legs"
    __table_args__ = (Index("ix_parlay_legs_sport_game", "sport", "game_id"),)

    id = Column(Integer, primary_key=True)
    prediction_id = Column(Integer, ForeignKey("predictions.id"), nullable=False, index=True)
    sport = Column(String(10), nullable=False)
    game_id = Column(String(50), nullable=False)
    game_name = Column(String(200), nullable=True)
    game_start_time = Column(DateTime, nullable=True)  # naive UTC
    market = Column(String(20), nullable=False)  # moneyline | spread | over_under
    pick = Column(String(50), nullable=False)  # team abbr or OVER/UNDER
    line = Column(Float, nullable=True)  # HOME perspective for spread; total for over_under
    odds_at_pick = Column(Integer, nullable=False)  # American
    decimal_at_pick = Column(Float, nullable=False)
    leg_status = Column(String(10), nullable=False, default="pending")  # pending|won|lost|push|void
    void_reason = Column(String(40), nullable=True)
    home_score_final = Column(Integer, nullable=True)
    away_score_final = Column(Integer, nullable=True)
    settled_at = Column(DateTime, nullable=True)
    # Live betting (Phase 10): per-leg snapshot; odds_as_of is the Odds API market last_update (naive UTC)
    placed_live = Column(Boolean, nullable=True)
    odds_source = Column(String(20), nullable=True)
    odds_provider = Column(String(40), nullable=True)
    odds_as_of = Column(DateTime, nullable=True)

    prediction = relationship("Prediction", back_populates="parlay_legs")


class BettingBankroll(Base):
    """Weekly Betting Points bankroll ledger per user (shared across sports, sport='all')."""

    __tablename__ = "betting_bankroll"
    __table_args__ = (
        UniqueConstraint("user_id", "week", "season", "sport", name="uq_bankroll_user_week_season_sport"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    sport = Column(String(10), nullable=False, index=True, default="all")
    week = Column(Integer, nullable=False)
    season = Column(Integer, nullable=False)
    weekly_allotment = Column(Integer, default=1000)
    running_balance = Column(Integer, default=0)
    current_balance = Column(Integer, default=1000)
    picks_made = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user = relationship("User", back_populates="bankroll_entries")

    def __repr__(self):
        return f"<BettingBankroll user={self.user_id} {self.sport} wk{self.week}/{self.season} bal={self.current_balance}>"


class LLMAdviceCache(Base):
    """Cached LLM betting-advice responses keyed by game + pick."""

    __tablename__ = "llm_advice_cache"

    id = Column(Integer, primary_key=True)
    game_id = Column(String(50), nullable=False, index=True)
    sport = Column(String(10), nullable=False)
    prediction_type = Column(String(50), nullable=False)
    pick = Column(String(50), nullable=False)
    advice = Column(String(2000), nullable=False)
    payload_json = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    expires_at = Column(DateTime, nullable=False)

    def __repr__(self):
        return f"<LLMAdviceCache {self.game_id} {self.pick}>"


class Player(Base):
    """A player, keyed by (espn_id, sport)."""

    __tablename__ = "players"
    __table_args__ = (UniqueConstraint("espn_id", "sport", name="uq_player_espn_sport"),)

    id = Column(Integer, primary_key=True)
    espn_id = Column(String, nullable=False)
    sport = Column(String(10), nullable=False)
    name = Column(String)
    search_name = Column(String, index=True)  # NFKD-folded lowercase
    first_name = Column(String)
    last_name = Column(String)
    position_abbr = Column(String)
    position_name = Column(String)
    jersey = Column(String)
    headshot_url = Column(String)
    current_team_id = Column(String)
    current_team_abbr = Column(String)
    experience_years = Column(Integer)
    # Bio (nullable; filled lazily from the ESPN athlete endpoint)
    birth_date = Column(Date)
    height_in = Column(Float)
    weight_lb = Column(Float)
    college = Column(String)
    birth_place = Column(String)
    draft_year = Column(Integer)
    draft_round = Column(Integer)
    draft_pick = Column(Integer)
    bio_fetched_at = Column(DateTime)
    updated_at = Column(DateTime, default=datetime.utcnow)


class PlayerStatus(Base):
    """Current injury/roster status (one row per player)."""

    __tablename__ = "player_status"

    player_id = Column(Integer, ForeignKey("players.id"), primary_key=True)
    injury_status = Column(String)
    injury_detail = Column(String)
    expected_return = Column(String)
    roster_status = Column(String)  # active/ir/suspended/inactive/free_agent
    updated_at = Column(DateTime, default=datetime.utcnow)


class Game(Base):
    """A game (ESPN event) used for player/team stat ingestion."""

    __tablename__ = "games"
    __table_args__ = (
        Index("ix_games_sport_season_type", "sport", "season", "season_type"),
        Index("ix_games_box_ingested_at", "box_ingested_at"),
    )

    id = Column(Integer, primary_key=True)
    # latent: unique across sports (see commit 5d63c6c for GameOdds); Phase 11 keys always carry sport
    espn_id = Column(String, unique=True, nullable=False)
    sport = Column(String(10), nullable=False)
    season = Column(Integer)
    season_type = Column(Integer)
    week = Column(Integer)
    game_date = Column(DateTime)
    home_team_id = Column(String)
    home_team_abbr = Column(String)
    away_team_id = Column(String)
    away_team_abbr = Column(String)
    home_score = Column(Integer)
    away_score = Column(Integer)
    state = Column(String)  # pre/in/post
    completed = Column(Boolean)
    venue = Column(String)
    box_ingested_at = Column(DateTime, nullable=True)
    # Sticky: set to 1 whenever a suspension is observed; never cleared (MLB)
    was_suspended = Column(Integer, nullable=True)


class PlayerGameStat(Base):
    """One player's stat line in one game (sport-agnostic, nullable typed columns)."""

    __tablename__ = "player_game_stats"
    __table_args__ = (
        UniqueConstraint("player_id", "game_id", name="uq_pgs_player_game"),
        Index("ix_pgs_player_season", "player_id", "season"),
        Index("ix_pgs_team", "team_id"),
        Index("ix_pgs_opponent", "opponent_team_id"),
        Index("ix_pgs_game", "game_id"),
    )

    id = Column(Integer, primary_key=True)
    player_id = Column(Integer, ForeignKey("players.id"), nullable=False)
    game_id = Column(Integer, ForeignKey("games.id"), nullable=False)
    team_id = Column(String)
    team_abbr = Column(String)
    opponent_team_id = Column(String)
    opponent_abbr = Column(String)
    home_away = Column(String(4))
    starter = Column(Boolean, nullable=True)
    did_not_play = Column(Boolean, default=False)
    # denormalized from Game
    sport = Column(String(10))
    season = Column(Integer)
    season_type = Column(Integer)
    game_date = Column(DateTime)
    # NBA
    min = Column(Float)
    pts = Column(Integer)
    reb = Column(Integer)
    oreb = Column(Integer)
    dreb = Column(Integer)
    ast = Column(Integer)
    stl = Column(Integer)
    blk = Column(Integer)
    tov = Column(Integer)
    pf = Column(Integer)
    fgm = Column(Integer)
    fga = Column(Integer)
    fg3m = Column(Integer)
    fg3a = Column(Integer)
    ftm = Column(Integer)
    fta = Column(Integer)
    plus_minus = Column(Integer)
    # NFL
    pass_cmp = Column(Integer)
    pass_att = Column(Integer)
    pass_yds = Column(Integer)
    pass_td = Column(Integer)
    pass_int = Column(Integer)
    pass_sacks = Column(Integer)
    pass_sack_yds = Column(Integer)
    pass_rating = Column(Float)
    rush_att = Column(Integer)
    rush_yds = Column(Integer)
    rush_td = Column(Integer)
    rush_long = Column(Integer)
    rec = Column(Integer)
    rec_tgts = Column(Integer)
    rec_yds = Column(Integer)
    rec_td = Column(Integer)
    rec_long = Column(Integer)
    def_tot = Column(Integer)
    def_solo = Column(Integer)
    def_sacks = Column(Float)
    def_tfl = Column(Float)
    def_pd = Column(Integer)
    def_qb_hits = Column(Integer)
    def_int = Column(Integer)
    def_int_yds = Column(Integer)
    def_int_td = Column(Integer)
    def_ff = Column(Integer)  # always NULL for now
    fum_lost = Column(Integer)
    kick_fgm = Column(Integer)
    kick_fga = Column(Integer)
    kick_xpm = Column(Integer)
    kick_xpa = Column(Integer)
    kick_pts = Column(Integer)
    # MLB (two-way players fill both groups in ONE row; unique key stays (player_id, game_id))
    # pit_outs = innings pitched as integer outs ("6.2" = 20); bat_pitches = pitches seen
    bat_ab = Column(Integer)
    bat_r = Column(Integer)
    bat_h = Column(Integer)
    bat_2b = Column(Integer)
    bat_3b = Column(Integer)
    bat_hr = Column(Integer)
    bat_rbi = Column(Integer)
    bat_bb = Column(Integer)
    bat_so = Column(Integer)
    bat_sb = Column(Integer)
    bat_hbp = Column(Integer)
    bat_pitches = Column(Integer)
    pit_outs = Column(Integer)
    pit_h = Column(Integer)
    pit_r = Column(Integer)
    pit_er = Column(Integer)
    pit_bb = Column(Integer)
    pit_k = Column(Integer)
    pit_hr = Column(Integer)
    pit_pitches = Column(Integer)
    pit_strikes = Column(Integer)
    pit_bf = Column(Integer)
    raw_json = Column(JSON)


class TeamGameStat(Base):
    """One team's totals in one game."""

    __tablename__ = "team_game_stats"
    __table_args__ = (
        UniqueConstraint("team_id", "game_id", name="uq_tgs_team_game"),
        Index("ix_tgs_team_season", "team_id", "season"),
        Index("ix_tgs_opponent", "opponent_team_id"),
    )

    id = Column(Integer, primary_key=True)
    team_id = Column(String, nullable=False)
    team_abbr = Column(String)
    game_id = Column(Integer, ForeignKey("games.id"), nullable=False)
    opponent_team_id = Column(String)
    opponent_abbr = Column(String)
    home_away = Column(String(4))
    sport = Column(String(10))
    season = Column(Integer)
    season_type = Column(Integer)
    game_date = Column(DateTime)
    points_for = Column(Integer)
    points_against = Column(Integer)
    # NFL
    total_yds = Column(Integer)
    pass_yds = Column(Integer)
    rush_yds = Column(Integer)
    turnovers = Column(Integer)
    top_seconds = Column(Integer)
    # NBA
    fgm = Column(Integer)
    fga = Column(Integer)
    fg3m = Column(Integer)
    fg3a = Column(Integer)
    ftm = Column(Integer)
    fta = Column(Integer)
    reb = Column(Integer)
    ast = Column(Integer)
    tov = Column(Integer)
    # MLB (runs are points_for/points_against)
    hits = Column(Integer)
    home_runs = Column(Integer)
    walks = Column(Integer)
    strikeouts = Column(Integer)
    errors = Column(Integer)
    lob = Column(Integer)
    raw_json = Column(JSON)


# ---------------------------------------------------------------------------
# Phase 11: multi-provider data foundation (single schema owner: plan 11-03)
# ---------------------------------------------------------------------------


class ProviderIdLink(Base):
    """Provider entity key -> internal typed ref ('espn:<id>' | 'canon:<id>'), always sport-scoped."""

    __tablename__ = "provider_id_links"
    __table_args__ = (
        UniqueConstraint("provider", "sport", "entity_type", "provider_key", name="uq_provider_link_key"),
        Index("ix_provider_links_status", "status", "entity_type"),
        Index("ix_provider_links_internal", "provider", "sport", "entity_type", "internal_key"),
        Index(
            "uq_provider_player_target", "provider", "sport", "entity_type", "internal_key",
            unique=True,
            sqlite_where=text(
                "entity_type = 'player' AND internal_key IS NOT NULL "
                "AND status IN ('auto','confirmed','created')"
            ),
            postgresql_where=text(
                "entity_type = 'player' AND internal_key IS NOT NULL "
                "AND status IN ('auto','confirmed','created')"
            ),
        ),
        Index(
            "uq_provider_game_team_target", "provider", "sport", "entity_type", "internal_key",
            unique=True,
            sqlite_where=text(
                "entity_type IN ('game','team') AND internal_key IS NOT NULL "
                "AND status IN ('auto','confirmed','created')"
            ),
            postgresql_where=text(
                "entity_type IN ('game','team') AND internal_key IS NOT NULL "
                "AND status IN ('auto','confirmed','created')"
            ),
        ),
    )

    id = Column(Integer, primary_key=True)
    provider = Column(String(40), nullable=False)
    sport = Column(String(10), nullable=False)
    entity_type = Column(String(10), nullable=False)  # player|team|game
    provider_key = Column(String, nullable=False)
    internal_key = Column(String, nullable=True)
    status = Column(String(12), nullable=False)  # auto|confirmed|rejected|quarantined|created
    match_rule = Column(String(20), nullable=False)  # crosswalk_id|exact_profile|manual|none
    locked = Column(Boolean, nullable=False, default=False)
    conflict = Column(Text, nullable=True)
    conflict_reviewed_at = Column(DateTime, nullable=True)
    conflict_reviewed_by = Column(Integer, nullable=True)
    candidates_json = Column(Text, nullable=True)
    provider_snapshot_json = Column(Text, nullable=True)
    decided_by = Column(Integer, nullable=True)
    decided_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)


class ProviderLinkEvent(Base):
    __tablename__ = "provider_link_events"

    id = Column(Integer, primary_key=True)
    link_id = Column(Integer, ForeignKey("provider_id_links.id"), index=True)
    event = Column(String(30))
    detail_json = Column(Text)
    actor_user_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class CanonicalEntity(Base):
    __tablename__ = "canonical_entities"

    id = Column(Integer, primary_key=True)
    entity_type = Column(String(10))
    sport = Column(String(10))
    display_name = Column(String)
    created_by_link_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class AnalyticsValue(Base):
    """Append-only versioned analytics values (DB triggers abort UPDATE/DELETE)."""

    __tablename__ = "analytics_values"
    __table_args__ = (
        UniqueConstraint(
            "metric_key", "calc_version", "source_key", "sport", "entity_type", "entity_key",
            "scope", "period_key", "version", name="uq_analytics_value_version",
        ),
        Index("ix_analytics_lookup", "sport", "entity_type", "entity_key", "metric_key"),
    )

    id = Column(Integer, primary_key=True)
    metric_key = Column(String(80))
    calc_version = Column(Integer)
    source_key = Column(String(40))
    sport = Column(String(10))
    entity_type = Column(String(12))  # player|team|game|lineup|shot
    entity_key = Column(String)
    scope = Column(String(10))  # play|game|season
    period_key = Column(String(40))
    version = Column(Integer)
    value_num = Column(Float, nullable=True)
    value_text = Column(Text, nullable=True)
    value_json = Column(Text, nullable=True)
    sample_size = Column(Integer, nullable=True)
    content_hash = Column(String(64))
    source_as_of = Column(DateTime, nullable=True)
    fetched_at = Column(DateTime, nullable=False)
    available_at = Column(DateTime, nullable=False)
    job_id = Column(Integer, nullable=True)
    source_ref = Column(String, nullable=True)


class ProviderJob(Base):
    __tablename__ = "provider_jobs"
    __table_args__ = (
        Index("ix_provider_jobs_claim", "status", "run_after"),
        Index(
            "uq_provider_jobs_active", "provider", "job_type", "partition_key",
            unique=True,
            sqlite_where=text("status IN ('queued','running','failed')"),
            postgresql_where=text("status IN ('queued','running','failed')"),
        ),
    )

    id = Column(Integer, primary_key=True)
    provider = Column(String(40))
    job_type = Column(String(60))
    partition_key = Column(String(120), nullable=False, default="")
    status = Column(String(10), nullable=False, default="queued")  # queued|running|succeeded|failed
    attempts = Column(Integer, nullable=False, default=0)
    max_attempts = Column(Integer, nullable=False, default=3)
    run_after = Column(DateTime, nullable=False)
    lease_owner = Column(String, nullable=True)
    lease_expires_at = Column(DateTime, nullable=True)
    cursor_json = Column(Text, nullable=True)
    last_error = Column(String(500), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)
    finished_at = Column(DateTime, nullable=True)


class ProviderHealth(Base):
    __tablename__ = "provider_health"

    provider = Column(String(40), primary_key=True)
    job_type = Column(String(60), primary_key=True)
    last_success_at = Column(DateTime, nullable=True)
    last_failure_at = Column(DateTime, nullable=True)
    consecutive_failures = Column(Integer, nullable=False, default=0)
    last_error = Column(String(200), nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow)


class ProviderHealthEvent(Base):
    __tablename__ = "provider_health_events"
    __table_args__ = (Index("ix_provider_health_events_provider_at", "provider", "at"),)

    id = Column(Integer, primary_key=True)
    provider = Column(String(40))
    job_type = Column(String(60))
    outcome = Column(String(8))  # success|failure
    error = Column(String(200), nullable=True)
    at = Column(DateTime, nullable=False)


class ProviderBudgetLedger(Base):
    __tablename__ = "provider_budget_ledger"

    provider = Column(String(40), primary_key=True)
    period_key = Column(String(20), primary_key=True)
    purpose = Column(String(40), primary_key=True)
    units_used = Column(Integer, nullable=False, default=0)
    updated_at = Column(DateTime, default=datetime.utcnow)


class SchedulerLease(Base):
    __tablename__ = "scheduler_leases"

    name = Column(String(40), primary_key=True)
    owner = Column(String, nullable=False)
    expires_at = Column(DateTime, nullable=False)


class SettlementMismatch(Base):
    __tablename__ = "settlement_mismatches"
    __table_args__ = (
        UniqueConstraint("sport", "espn_game_id", "other_provider", "other_final_hash", name="uq_settlement_mismatch"),
    )

    id = Column(Integer, primary_key=True)
    sport = Column(String(10))
    espn_game_id = Column(String)
    other_provider = Column(String(40))
    other_provider_game_key = Column(String)
    other_final_hash = Column(String(64))
    espn_home_score = Column(Integer)
    espn_away_score = Column(Integer)
    other_home_score = Column(Integer)
    other_away_score = Column(Integer)
    home_label = Column(String, nullable=True)
    away_label = Column(String, nullable=True)
    status = Column(String(14), default="open")  # open|acknowledged|dismissed
    detected_at = Column(DateTime, default=datetime.utcnow)
    updated_by = Column(Integer, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow)


class SettlementMismatchEvent(Base):
    __tablename__ = "settlement_mismatch_events"

    id = Column(Integer, primary_key=True)
    mismatch_id = Column(Integer, ForeignKey("settlement_mismatches.id"), index=True)
    from_status = Column(String(14))
    to_status = Column(String(14))
    actor_user_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class UserRole(Base):
    __tablename__ = "user_roles"
    __table_args__ = (UniqueConstraint("user_id", "role", name="uq_user_role"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), index=True)
    role = Column(String(20))  # admin|analyst
    source = Column(String(12))  # manual|bootstrap|cli
    granted_by = Column(Integer, nullable=True)
    granted_at = Column(DateTime, default=datetime.utcnow)
    revoked_at = Column(DateTime, nullable=True)
    revoked_by = Column(Integer, nullable=True)


class RoleAudit(Base):
    __tablename__ = "role_audit"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, index=True)
    role = Column(String(20))
    action = Column(String(8))  # grant|revoke
    source = Column(String(12))
    actor_user_id = Column(Integer, nullable=True)
    at = Column(DateTime, default=datetime.utcnow)


# ---------------------------------------------------------------------------
# Phase 12: nflverse analytics storage (play level, rollups, FTN isolated)
# ---------------------------------------------------------------------------
class NflversePlay(Base):
    # Slim typed play table; columns mirror src.nflverse.columns.PBP_COLUMNS in order.
    __tablename__ = "nflverse_plays"
    __table_args__ = (
        Index("ix_nflverse_plays_season_type", "season", "season_type", "week"),
        Index("ix_nflverse_plays_posteam", "season", "posteam"),
        Index("ix_nflverse_plays_defteam", "season", "defteam"),
    )

    game_id = Column(String(20), primary_key=True)
    play_id = Column(Integer, primary_key=True, autoincrement=False)
    season = Column(Integer, nullable=False)
    season_type = Column(String(4), nullable=False)  # REG|POST
    week = Column(Integer, nullable=True)
    game_date = Column(DateTime, nullable=True)
    home_team = Column(String(4), nullable=True)
    away_team = Column(String(4), nullable=True)
    posteam = Column(String(4), nullable=True)
    defteam = Column(String(4), nullable=True)
    play_type = Column(String(20), nullable=True)
    qtr = Column(Integer, nullable=True)
    down = Column(Integer, nullable=True)
    ydstogo = Column(Integer, nullable=True)
    yardline_100 = Column(Float, nullable=True)
    game_seconds_remaining = Column(Float, nullable=True)
    score_differential = Column(Float, nullable=True)
    epa = Column(Float, nullable=True)
    qb_epa = Column(Float, nullable=True)
    success = Column(Integer, nullable=True)
    cpoe = Column(Float, nullable=True)
    air_yards = Column(Float, nullable=True)
    yards_gained = Column(Float, nullable=True)
    xpass = Column(Float, nullable=True)
    pass_oe = Column(Float, nullable=True)
    wpa = Column(Float, nullable=True)
    wp = Column(Float, nullable=True)
    pass_attempt = Column(Integer, nullable=True)
    rush_attempt = Column(Integer, nullable=True)
    sack = Column(Integer, nullable=True)
    qb_dropback = Column(Integer, nullable=True)
    qb_scramble = Column(Integer, nullable=True)
    qb_spike = Column(Integer, nullable=True)
    qb_kneel = Column(Integer, nullable=True)
    two_point_attempt = Column(Integer, nullable=True)
    complete_pass = Column(Integer, nullable=True)
    touchdown = Column(Integer, nullable=True)
    interception = Column(Integer, nullable=True)
    fumble_lost = Column(Integer, nullable=True)
    passer_player_id = Column(String(20), nullable=True)
    rusher_player_id = Column(String(20), nullable=True)
    receiver_player_id = Column(String(20), nullable=True)
    id = Column(String(30), nullable=True)
    passer_player_name = Column(String(60), nullable=True)
    rusher_player_name = Column(String(60), nullable=True)
    receiver_player_name = Column(String(60), nullable=True)
    shotgun = Column(Integer, nullable=True)
    no_huddle = Column(Integer, nullable=True)
    fixed_drive = Column(Integer, nullable=True)
    fixed_drive_result = Column(String(30), nullable=True)
    half_seconds_remaining = Column(Float, nullable=True)
    third_down_converted = Column(Integer, nullable=True)
    third_down_failed = Column(Integer, nullable=True)
    pass_location = Column(String(10), nullable=True)
    pass_length = Column(String(10), nullable=True)
    run_location = Column(String(10), nullable=True)
    run_gap = Column(String(10), nullable=True)


class NflverseFtnPlay(Base):
    # Licence-isolated (FTN, CC BY-SA 4.0): own table, never joined into an API row set.
    __tablename__ = "nflverse_ftn_plays"

    game_id = Column(String(20), primary_key=True)
    play_id = Column(Integer, primary_key=True, autoincrement=False)
    season = Column(Integer, nullable=False)
    week = Column(Integer, nullable=True)
    n_blitzers = Column(Integer, nullable=True)
    n_pass_rushers = Column(Integer, nullable=True)
    is_play_action = Column(Integer, nullable=True)
    is_screen_pass = Column(Integer, nullable=True)
    is_rpo = Column(Integer, nullable=True)
    is_no_huddle = Column(Integer, nullable=True)
    starting_hash = Column(String(20), nullable=True)
    n_defense_box = Column(Integer, nullable=True)
    qb_location = Column(String(20), nullable=True)


class NflverseParticipation(Base):
    # pbp_participation release. was_pressure is NGS-sourced through 2022 and FTN (CC BY-SA 4.0)
    # from 2023: aggregates only, never raw rows in an API. number_of_pass_rushers and
    # defense_man_zone_type are participation-sourced too: aggregates only, never raw rows.
    __tablename__ = "nflverse_participation"
    __table_args__ = (Index("ix_nflverse_participation_season", "season"),)

    nflverse_game_id = Column(String(20), primary_key=True)
    play_id = Column(Integer, primary_key=True, autoincrement=False)
    season = Column(Integer, nullable=False)
    route = Column(String(40), nullable=True)
    was_pressure = Column(Integer, nullable=True)
    defense_coverage_type = Column(String(30), nullable=True)
    number_of_pass_rushers = Column(Integer, nullable=True)
    defense_man_zone_type = Column(String(30), nullable=True)


class NflversePlayerGame(Base):
    # Per-game rollup sums per player and role (dropback|rush|target); n_* count non-null inputs.
    __tablename__ = "nflverse_player_game"
    __table_args__ = (
        Index("ix_nflverse_pg_window", "season", "season_type", "role", "gsis_id", "game_date"),
    )

    season = Column(Integer, primary_key=True, autoincrement=False)
    season_type = Column(String(4), primary_key=True)
    game_id = Column(String(20), primary_key=True)
    gsis_id = Column(String(20), primary_key=True)
    role = Column(String(12), primary_key=True)
    week = Column(Integer, nullable=True)
    game_date = Column(DateTime, nullable=True)
    team = Column(String(4), nullable=True)
    opp = Column(String(4), nullable=True)
    n = Column(Integer, default=0)
    sum_epa = Column(Float, default=0.0)
    n_epa = Column(Integer, default=0)
    sum_succ = Column(Float, default=0.0)
    n_succ = Column(Integer, default=0)
    sum_cpoe = Column(Float, default=0.0)
    n_cpoe = Column(Integer, default=0)
    sum_air = Column(Float, default=0.0)
    n_air = Column(Integer, default=0)


class NflverseTeamGame(Base):
    # Per-game team rollup; side is off (as posteam) or def (as defteam).
    __tablename__ = "nflverse_team_game"
    __table_args__ = (
        Index("ix_nflverse_tg_window", "season", "season_type", "side", "team", "game_date"),
    )

    game_id = Column(String(20), primary_key=True)
    team = Column(String(4), primary_key=True)
    side = Column(String(3), primary_key=True)  # off|def
    season = Column(Integer, nullable=False)
    season_type = Column(String(4), nullable=False)
    week = Column(Integer, nullable=True)
    game_date = Column(DateTime, nullable=True)
    opp = Column(String(4), nullable=True)
    plays = Column(Integer, default=0)
    sum_epa = Column(Float, default=0.0)
    n_epa = Column(Integer, default=0)
    sum_succ = Column(Float, default=0.0)
    n_succ = Column(Integer, default=0)
    dropbacks = Column(Integer, default=0)
    blitz_n = Column(Integer, default=0)
    blitz_d = Column(Integer, default=0)
    # Phase 12.1 counters: additive sums; NULL = season not rebuilt yet; rates are never stored.
    pass_att = Column(Integer, nullable=True)
    rush_att = Column(Integer, nullable=True)
    sacks = Column(Integer, nullable=True)
    sack_d = Column(Integer, nullable=True)
    scrambles = Column(Integer, nullable=True)
    early_n = Column(Integer, nullable=True)
    early_db = Column(Integer, nullable=True)
    neu_n = Column(Integer, nullable=True)
    neu_db = Column(Integer, nullable=True)
    n_pass_oe = Column(Integer, nullable=True)
    expl = Column(Integer, nullable=True)
    turnovers = Column(Integer, nullable=True)
    shotgun_n = Column(Integer, nullable=True)
    nohuddle_n = Column(Integer, nullable=True)
    air_n = Column(Integer, nullable=True)
    deep_n = Column(Integer, nullable=True)
    t3_conv = Column(Integer, nullable=True)
    t3_att = Column(Integer, nullable=True)
    g4_go = Column(Integer, nullable=True)
    g4_n = Column(Integer, nullable=True)
    rz_trips = Column(Integer, nullable=True)
    rz_td = Column(Integer, nullable=True)
    pace_n = Column(Integer, nullable=True)
    npace_n = Column(Integer, nullable=True)
    pa_n = Column(Integer, nullable=True)
    pa_d = Column(Integer, nullable=True)
    scr_n = Column(Integer, nullable=True)
    scr_d = Column(Integer, nullable=True)
    rpo_n = Column(Integer, nullable=True)
    rpo_d = Column(Integer, nullable=True)
    rush_n = Column(Integer, nullable=True)
    sum_pass_oe = Column(Float, nullable=True)
    yards = Column(Float, nullable=True)
    air_sum = Column(Float, nullable=True)
    pace_sec = Column(Float, nullable=True)
    npace_sec = Column(Float, nullable=True)
    rush_sum = Column(Float, nullable=True)


class NflversePlayerStat(Base):
    # Published nflverse player stats; week 0 is the season row.
    __tablename__ = "nflverse_player_stats"

    season = Column(Integer, primary_key=True, autoincrement=False)
    season_type = Column(String(4), primary_key=True)  # REG|POST
    week = Column(Integer, primary_key=True, autoincrement=False)
    gsis_id = Column(String(20), primary_key=True)
    team = Column(String(4), nullable=True)
    position = Column(String(6), nullable=True)
    targets = Column(Float, nullable=True)
    receptions = Column(Float, nullable=True)
    receiving_air_yards = Column(Float, nullable=True)
    target_share = Column(Float, nullable=True)
    air_yards_share = Column(Float, nullable=True)
    wopr = Column(Float, nullable=True)
    passing_epa = Column(Float, nullable=True)
    passing_cpoe = Column(Float, nullable=True)
    rushing_epa = Column(Float, nullable=True)
    receiving_epa = Column(Float, nullable=True)
    attempts = Column(Float, nullable=True)
    carries = Column(Float, nullable=True)
    passing_yards = Column(Float, nullable=True)
    passing_tds = Column(Float, nullable=True)
    rushing_yards = Column(Float, nullable=True)
    receiving_yards = Column(Float, nullable=True)


class NflverseNgs(Base):
    # Next Gen Stats via nflverse; week 0 is the season row.
    __tablename__ = "nflverse_ngs"

    family = Column(String(10), primary_key=True)  # passing|receiving|rushing
    season = Column(Integer, primary_key=True, autoincrement=False)
    season_type = Column(String(4), primary_key=True)
    week = Column(Integer, primary_key=True, autoincrement=False)
    gsis_id = Column(String(20), primary_key=True)
    position = Column(String(6), nullable=True)
    team = Column(String(4), nullable=True)
    attempts = Column(Float, nullable=True)
    avg_time_to_throw = Column(Float, nullable=True)
    targets = Column(Float, nullable=True)
    receptions = Column(Float, nullable=True)
    avg_separation = Column(Float, nullable=True)
    avg_yac_above_expectation = Column(Float, nullable=True)
    rush_attempts = Column(Float, nullable=True)
    rush_yards_over_expected_per_att = Column(Float, nullable=True)


class NflversePlayer(Base):
    __tablename__ = "nflverse_players"

    gsis_id = Column(String(20), primary_key=True)
    name = Column(String(80), nullable=True)
    position = Column(String(6), nullable=True)
    position_group = Column(String(6), nullable=True)
    latest_team = Column(String(4), nullable=True)
    espn_id = Column(String(20), nullable=True, index=True)
    birth_date = Column(String(12), nullable=True)
    last_season = Column(Integer, nullable=True)


class NflverseGame(Base):
    __tablename__ = "nflverse_games"

    game_id = Column(String(20), primary_key=True)
    season = Column(Integer, nullable=False)
    season_type = Column(String(4), nullable=False)  # REG|POST mapped from game_type
    week = Column(Integer, nullable=True)
    gameday = Column(DateTime, nullable=True)
    home_team = Column(String(4), nullable=True)
    away_team = Column(String(4), nullable=True)
    home_score = Column(Integer, nullable=True)
    away_score = Column(Integer, nullable=True)
    espn = Column(String(20), nullable=True, index=True)
    # Phase 15 additions (Alembic p15_wave_a). Schedule and venue facts are knowable before kickoff.
    gametime = Column(String(8), nullable=True)  # local kickoff "HH:MM" as published by nflverse
    kickoff_utc = Column(DateTime(timezone=True), nullable=True, index=True)
    # Closing lines: benchmark only, never a feature (D-09, R-08).
    # spread_line keeps the nflverse sign (positive = home favored); home_spread is our
    # home-side handicap convention, equal to -spread_line.
    spread_line = Column(Float, nullable=True)
    home_spread = Column(Float, nullable=True)
    total_line = Column(Float, nullable=True)
    home_moneyline = Column(Integer, nullable=True)
    away_moneyline = Column(Integer, nullable=True)
    roof = Column(String(10), nullable=True)
    surface = Column(String(20), nullable=True)
    stadium_id = Column(String(20), nullable=True)
    div_game = Column(Integer, nullable=True)
    home_rest = Column(Integer, nullable=True)
    away_rest = Column(Integer, nullable=True)
    # Observed game-day weather is deliberately absent: it is only known after the game (leakage).


class NflverseAsset(Base):
    # Manifest of one downloaded release asset partition and its activation state.
    __tablename__ = "nflverse_assets"

    dataset = Column(String(40), primary_key=True)
    partition = Column(String(20), primary_key=True)  # season or all
    sha256 = Column(String(64), nullable=True)
    size = Column(Integer, nullable=True)
    release_updated_at = Column(DateTime, nullable=True)
    fetched_at = Column(DateTime, nullable=True)
    activated_at = Column(DateTime, nullable=True)
    row_count = Column(Integer, nullable=True)
    header_hash = Column(String(64), nullable=True)
    state = Column(String(8), nullable=False, default="pending")  # pending|staged|active|failed
    upstream_sha256 = Column(String(64), nullable=True)
    upstream_seen_at = Column(DateTime, nullable=True)
    generation = Column(Integer, nullable=False, default=0)
    report_json = Column(Text, nullable=True)


class NflverseStage(Base):
    # Staged rows awaiting activation, written in units of settings.nflverse_unit_rows.
    __tablename__ = "nflverse_stage"
    __table_args__ = (
        Index("ix_nflverse_stage_unit", "dataset", "partition", "generation", "seq"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    dataset = Column(String(40), nullable=False)
    partition = Column(String(20), nullable=False)
    generation = Column(Integer, nullable=False)
    seq = Column(Integer, nullable=False)
    row_json = Column(Text, nullable=False)


class UserPinnedMetric(Base):
    # Per-user pinned analytics metrics that lead the player, team and outlook views (D-10).
    __tablename__ = "user_pinned_metrics"
    __table_args__ = (
        UniqueConstraint("user_id", "sport", "scope", "metric_key", name="uq_user_pinned_metric"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    sport = Column(String(8), nullable=False)
    scope = Column(String(8), nullable=False)  # player|team
    metric_key = Column(String(80), nullable=False)
    position = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)


# --------------------------------------------------------------------------------------------
# Phase 15 Analytics Lab (Wave A). The schema is owned by alembic/versions/p15_wave_a_schema.py.
#
# Game id namespaces (decision 4): every lab table uses the NFLVERSE game id (for example
# "2016_01_CAR_DEN") except player_status_snapshots, which keeps the ESPN game id because its
# source (games, PlayerStatus) is ESPN. The mapping is always nflverse_games.espn. Preseason
# ESPN games and a few postseason games have no nflverse match and never join: consumers treat
# "no match" as "no model data" and never guess an id.
# --------------------------------------------------------------------------------------------

# JSONB on PostgreSQL (the only database that runs this schema). The generic JSON variant lets
# the legacy SQLite-based copy-tool tests build Base.metadata (same approach as Phase 14).
JSONB_COMPAT = JSON().with_variant(JSONB(), "postgresql")


def _utcnow() -> datetime:
    """Timezone-aware UTC now; every Phase 15 timestamp column is timestamptz."""
    return datetime.now(timezone.utc)


class WeatherForecast(Base):
    """Forecast weather for one game at one lead time (DB trigger aborts UPDATE/DELETE).

    game_id is the NFLVERSE game id. available_at is when the value was knowable: fetched_at for
    live rows, forecast_for minus 6 hours for backfilled 'hist' rows; leakage tests use it (R-07).
    """

    __tablename__ = "weather_forecasts"
    __table_args__ = (
        UniqueConstraint("game_id", "lead_label", name="uq_weather_forecast_game_lead"),
    )

    id = Column(Integer, primary_key=True)
    game_id = Column(String(20), nullable=False)  # nflverse id
    stadium_id = Column(String(20), nullable=True)
    lead_label = Column(String(12), nullable=False)  # 'T-24h' | 'T-3h' | 'hist'
    fetched_at = Column(DateTime(timezone=True), nullable=False)
    available_at = Column(DateTime(timezone=True), nullable=False)
    forecast_for = Column(DateTime(timezone=True), nullable=False)
    temp_f = Column(Float, nullable=True)
    wind_mph = Column(Float, nullable=True)
    precip_prob = Column(Float, nullable=True)  # 0-100
    source = Column(String(30), nullable=False)


class PlayerStatusSnapshot(Base):
    """Injury/roster status captured at a fixed time before a game (DB trigger aborts UPDATE/DELETE).

    game_id is the ESPN game id: the one lab table that does not use nflverse ids. Join to
    nflverse via nflverse_games.espn; preseason and a few postseason games have no match.
    """

    __tablename__ = "player_status_snapshots"
    __table_args__ = (
        UniqueConstraint("label", "game_id", "player_id", name="uq_player_status_snapshot"),
    )

    id = Column(Integer, primary_key=True)
    snapshot_at = Column(DateTime(timezone=True), nullable=False)
    label = Column(String(12), nullable=False)
    game_id = Column(String(50), nullable=False)  # ESPN id (join via nflverse_games.espn)
    player_id = Column(Integer, nullable=False)  # players.id
    injury_status = Column(String, nullable=True)
    injury_detail = Column(String, nullable=True)
    roster_status = Column(String, nullable=True)
    source_updated_at = Column(DateTime(timezone=True), nullable=True)
    # Copied at capture time (15.1-14) so availability features never rebuild a past roster; NULL = unknown.
    team_abbr = Column(String(10), nullable=True)
    position_abbr = Column(String(10), nullable=True)


class PregameFeatureValue(Base):
    """One pre-game feature value as known at as_of (D-03 feature snapshots).

    game_id is the NFLVERSE game id. side is home|away|game.
    """

    __tablename__ = "pregame_feature_values"
    __table_args__ = (
        UniqueConstraint("game_id", "side", "feature_key", "as_of", name="uq_pregame_feature_value"),
    )

    id = Column(BigInteger, primary_key=True)
    game_id = Column(String(20), nullable=False, index=True)  # nflverse id
    side = Column(String(5), nullable=False)  # home|away|game
    feature_key = Column(String(60), nullable=False)
    value = Column(Float, nullable=True)
    as_of = Column(DateTime(timezone=True), nullable=False)
    built_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


class RatingFit(Base):
    """One fitted rating model for a (sport, kind, season, week) cutoff."""

    __tablename__ = "rating_fits"
    __table_args__ = (
        UniqueConstraint("sport", "kind", "season", "week", name="uq_rating_fit_key"),
    )

    id = Column(Integer, primary_key=True)
    sport = Column(String(5), nullable=False)
    kind = Column(String(30), nullable=False)  # e.g. 'ridge_epa'
    season = Column(Integer, nullable=False)
    week = Column(Integer, nullable=False)
    cutoff_utc = Column(DateTime(timezone=True), nullable=False)
    alpha = Column(Float, nullable=False)
    n_plays_pass = Column(Integer, nullable=True)
    n_plays_rush = Column(Integer, nullable=True)
    n_games = Column(Integer, nullable=True)
    params_json = Column(JSONB_COMPAT, nullable=True)  # intercepts, home terms, margin map, win map, residual sd
    fitted_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


class RatingValue(Base):
    """Per-team offense/defense rating from one fit; removed with its fit."""

    __tablename__ = "rating_values"

    fit_id = Column(Integer, ForeignKey("rating_fits.id", ondelete="CASCADE"), primary_key=True)
    team = Column(String(4), primary_key=True)
    unit = Column(String(5), primary_key=True)  # pass|rush
    off_value = Column(Float, nullable=False)
    def_value = Column(Float, nullable=False)


class LabRun(Base):
    """One backtest or training run; job_id is NULL for CLI runs (created_by='cli').

    Mutable: visibility (private by default), progress_json and time_limit_seconds change over a run.
    """

    __tablename__ = "lab_runs"
    __table_args__ = (
        CheckConstraint("visibility IN ('private', 'public')", name="visibility_values"),
    )

    id = Column(Integer, primary_key=True)
    kind = Column(String(20), nullable=False)  # backtest|train
    model_key = Column(String(60), nullable=False)
    spec_json = Column(JSONB_COMPAT, nullable=True)
    spec_hash = Column(String(64), nullable=True)
    status = Column(String(12), nullable=False)  # queued|running|done|failed|timeout
    metrics_json = Column(JSONB_COMPAT, nullable=True)
    error = Column(Text, nullable=True)
    job_id = Column(Integer, ForeignKey("provider_jobs.id"), nullable=True)
    created_by = Column(String(60), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)
    started_at = Column(DateTime(timezone=True), nullable=True)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    visibility = Column(String(8), nullable=False, default="private", server_default="private")
    progress_json = Column(JSONB_COMPAT, nullable=True)
    time_limit_seconds = Column(Integer, nullable=True)


class BacktestPrediction(Base):
    """Out-of-sample prediction from a backtest run. game_id is the NFLVERSE game id."""

    __tablename__ = "backtest_predictions"
    __table_args__ = (
        UniqueConstraint("run_id", "game_id", name="uq_backtest_prediction_run_game"),
    )

    id = Column(BigInteger, primary_key=True)
    run_id = Column(Integer, ForeignKey("lab_runs.id"), nullable=False)
    game_id = Column(String(20), nullable=False)  # nflverse id
    season = Column(Integer, nullable=False)
    week = Column(Integer, nullable=False)
    kickoff_utc = Column(DateTime(timezone=True), nullable=False)
    p_home = Column(Float, nullable=False)
    pred_margin = Column(Float, nullable=True)
    y_home_win = Column(Integer, nullable=False)
    y_home_margin = Column(Float, nullable=False)
    p_market = Column(Float, nullable=True)
    p_elo = Column(Float, nullable=True)
    p_const = Column(Float, nullable=True)


class ModelVersion(Base):
    """A frozen model version (DB trigger aborts UPDATE/DELETE).

    created_by is set at insert because the table is insert-only and it can never be added later.
    """

    __tablename__ = "model_versions"
    __table_args__ = (
        UniqueConstraint("model_key", "version", name="uq_model_version_key_version"),
    )

    id = Column(Integer, primary_key=True)
    model_key = Column(String(60), nullable=False)
    variant = Column(String(12), nullable=False)  # performance|blended
    sport = Column(String(5), nullable=False)
    target = Column(String(30), nullable=False)
    version = Column(Integer, nullable=False)
    spec_json = Column(JSONB_COMPAT, nullable=True)
    spec_hash = Column(String(64), nullable=True)
    recipe_json = Column(JSONB_COMPAT, nullable=True)
    training_window_json = Column(JSONB_COMPAT, nullable=True)
    backtest_run_id = Column(Integer, ForeignKey("lab_runs.id"), nullable=True)
    artifact_json = Column(JSONB_COMPAT, nullable=True)  # written at insert only (table is insert-only)
    created_by = Column(String(60), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


class ModelPublication(Base):
    """Publication of a model version to the public game page; retired_* set on retire."""

    __tablename__ = "model_publications"
    __table_args__ = (
        CheckConstraint("mode IN ('live', 'provisional')", name="mode_values"),
    )

    id = Column(Integer, primary_key=True)
    model_version_id = Column(Integer, ForeignKey("model_versions.id"), nullable=False)
    published_by = Column(String(60), nullable=False)
    published_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)
    retired_at = Column(DateTime(timezone=True), nullable=True)
    retired_by = Column(String(60), nullable=True)
    gate_json = Column(JSONB_COMPAT, nullable=True)  # gate evidence captured at publish time
    mode = Column(String(12), nullable=False, default="live", server_default="live")  # live | provisional
    retire_reason = Column(String(30), nullable=True)  # manual | interval_rule


class LivePrediction(Base):
    """A pre-kickoff prediction written once (DB trigger aborts UPDATE/DELETE).

    game_id is the NFLVERSE game id. market_fetched_at is the fetch time of the odds observation
    behind market_prob (NULL when market_prob is NULL; decision 1). created_at is the actual
    write time, between kickoff minus 60 minutes and kickoff.
    """

    __tablename__ = "live_predictions"
    __table_args__ = (
        UniqueConstraint("model_version_id", "game_id", name="uq_live_prediction_version_game"),
    )

    id = Column(BigInteger, primary_key=True)
    model_version_id = Column(Integer, ForeignKey("model_versions.id"), nullable=False)
    game_id = Column(String(20), nullable=False)  # nflverse id
    p_home = Column(Float, nullable=False)
    pred_margin = Column(Float, nullable=True)
    market_prob = Column(Float, nullable=True)
    market_source = Column(String(30), nullable=True)
    market_fetched_at = Column(DateTime(timezone=True), nullable=True)
    features_json = Column(JSONB_COMPAT, nullable=True)
    fit_json = Column(JSONB_COMPAT, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


class LivePredictionGrade(Base):
    """Grade of one live prediction after the game (DB trigger aborts UPDATE/DELETE)."""

    __tablename__ = "live_prediction_grades"

    id = Column(BigInteger, primary_key=True)
    prediction_id = Column(
        BigInteger, ForeignKey("live_predictions.id", ondelete="RESTRICT"),
        nullable=False, unique=True,
    )
    home_won = Column(Integer, nullable=False)
    brier = Column(Float, nullable=False)
    brier_market = Column(Float, nullable=True)
    logloss = Column(Float, nullable=False)
    graded_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


class LabRunPrediction(Base):
    """Output row of a builder run (mutable). game_id is nflverse id for NFL, ESPN id for NBA."""

    __tablename__ = "lab_run_predictions"
    __table_args__ = (UniqueConstraint("run_id", "game_id", "entity_id"),)

    id = Column(BigInteger, primary_key=True)
    run_id = Column(Integer, ForeignKey("lab_runs.id"), nullable=False, index=True)
    game_id = Column(String(20), nullable=False)
    entity_id = Column(String(40), nullable=False, default="", server_default="")
    season = Column(Integer, nullable=True)
    block = Column(Integer, nullable=True)
    kickoff_utc = Column(DateTime(timezone=True), nullable=True)
    y = Column(Float, nullable=True)
    y_hat = Column(Float, nullable=True)
    p = Column(Float, nullable=True)
    p_market = Column(Float, nullable=True)
    p_elo = Column(Float, nullable=True)
    p_const = Column(Float, nullable=True)
    extra_json = Column(JSONB_COMPAT, nullable=True)


class LiveValuePrediction(Base):
    """Typed continuous live prediction, written once (DB trigger aborts UPDATE/DELETE)."""

    __tablename__ = "live_value_predictions"
    __table_args__ = (UniqueConstraint("model_version_id", "game_id", "entity_id"),)

    id = Column(BigInteger, primary_key=True)
    model_version_id = Column(Integer, ForeignKey("model_versions.id"), nullable=False)
    game_id = Column(String(50), nullable=False)
    entity_id = Column(String(40), nullable=False, default="", server_default="")
    pred_value = Column(Float, nullable=False)
    line_value = Column(Float, nullable=True)
    line_source = Column(String(30), nullable=True)
    line_fetched_at = Column(DateTime(timezone=True), nullable=True)
    features_json = Column(JSONB_COMPAT, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


class LiveValueGrade(Base):
    """Grade of one typed live prediction (DB trigger aborts UPDATE/DELETE)."""

    __tablename__ = "live_value_grades"

    id = Column(BigInteger, primary_key=True)
    prediction_id = Column(
        BigInteger, ForeignKey("live_value_predictions.id", ondelete="RESTRICT"),
        nullable=False, unique=True,
    )
    actual_value = Column(Float, nullable=False)
    abs_error = Column(Float, nullable=False)
    sq_error = Column(Float, nullable=False)
    line_abs_error = Column(Float, nullable=True)
    graded_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


class LabExport(Base):
    """Export request (mutable: status and expiry change). file_token is an opaque CSPRNG value."""

    __tablename__ = "lab_exports"
    __table_args__ = (Index("ix_lab_exports_requested_by_status", "requested_by", "status"),)

    id = Column(Integer, primary_key=True)
    requested_by = Column(String(60), nullable=False)
    dataset = Column(String(40), nullable=False)
    format = Column(String(10), nullable=False)
    filters_json = Column(JSONB_COMPAT, nullable=True)
    mode = Column(String(8), nullable=False)  # inline|queued
    status = Column(String(12), nullable=False)  # queued|running|done|failed|expired
    job_id = Column(Integer, ForeignKey("provider_jobs.id"), nullable=True)
    file_token = Column(String(64), nullable=True, unique=True)
    file_ext = Column(String(8), nullable=True)
    row_count = Column(Integer, nullable=True)
    size_bytes = Column(BigInteger, nullable=True)
    error = Column(String(200), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)
    started_at = Column(DateTime(timezone=True), nullable=True)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=True)


class LabPropWindow(Base):
    """Prop snapshot ledger, insert-only (DB trigger aborts UPDATE/DELETE)."""

    __tablename__ = "lab_prop_windows"
    __table_args__ = (UniqueConstraint("sport", "game_id", "label"),)

    id = Column(Integer, primary_key=True)
    sport = Column(String(10), nullable=False)
    game_id = Column(String(50), nullable=False)
    label = Column(String(12), nullable=False)
    captured_at = Column(DateTime(timezone=True), nullable=False)
    n_props = Column(Integer, nullable=False)
