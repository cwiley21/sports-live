"""Application configuration with environment-based settings."""

import logging
import math
import os
from datetime import date

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings
from typing import Literal, Optional
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

DEFAULT_JWT_SECRET = "your-secret-key-change-in-production"
MIN_SECRET_LENGTH = 32
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _default_nflverse_dir() -> str:
    """Per-user data dir: %LOCALAPPDATA%/nfl-live/nflverse, else ~/.local/share/nfl-live/nflverse."""
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "nfl-live", "nflverse")


def _weak_secret(value: Optional[str]) -> bool:
    secret = (value or "").strip()
    return secret == DEFAULT_JWT_SECRET or len(secret) < MIN_SECRET_LENGTH


def _secret_error(name: str, environment: str) -> str:
    return (
        f"{name} must be a random value of at least {MIN_SECRET_LENGTH} characters when "
        f"ENVIRONMENT={environment}. Generate one with: "
        'uv run python -c "import secrets; print(secrets.token_urlsafe(48))"'
    )


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    # Environment
    # Anything else is refused at startup, so a typo can't silently skip the production checks.
    environment: Literal["development", "staging", "production"] = "development"
    debug: bool = True
    # SQLAlchemy statement logging. Separate from `debug` (which defaults to true): echo logs
    # every bound parameter, including session ids and emails. Opt in with SQL_ECHO=true.
    sql_echo: bool = False

    # API
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    api_title: str = "NFL Live"
    api_version: str = "2.0.0"

    # Frontend
    frontend_url: str = "http://localhost:5173"

    # CORS
    # Used outside development (development always allows the local frontends). Credentials are
    # always on for cookie auth, so these must be explicit origins: validate_auth_config enforces it.
    cors_origins: list[str] = ["http://localhost:3000", "http://localhost:5173"]
    # Deprecated and ignored. Kept only so a .env that still sets CORS_CREDENTIALS keeps loading,
    # because unknown keys are refused at startup. Remove once those lines are gone.
    cors_credentials: bool = False

    # ESPN API
    espn_scoreboard_url: str = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"
    espn_summary_url: str = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/summary"
    espn_news_url: str = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/news"
    espn_nfl_team_roster_url: str = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/teams/{team_id}/roster"
    espn_nfl_team_schedule_url: str = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/teams/{team_id}/schedule"
    espn_nfl_player_gamelog_url: str = "https://site.web.api.espn.com/apis/site/v2/sports/football/nfl/athletes/{player_id}/gamelog"
    espn_nba_scoreboard_url: str = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard"
    espn_nba_summary_url: str = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary"
    espn_nba_news_url: str = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/news"
    espn_nba_team_roster_url: str = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/{team_id}/roster"
    espn_nba_team_schedule_url: str = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/{team_id}/schedule"
    espn_nba_player_gamelog_url: str = "https://site.web.api.espn.com/apis/site/v2/sports/basketball/nba/athletes/{player_id}/gamelog"
    espn_mlb_scoreboard_url: str = "https://site.api.espn.com/apis/site/v2/sports/baseball/mlb/scoreboard"
    espn_mlb_summary_url: str = "https://site.api.espn.com/apis/site/v2/sports/baseball/mlb/summary"
    espn_mlb_news_url: str = "https://site.api.espn.com/apis/site/v2/sports/baseball/mlb/news"
    espn_mlb_team_roster_url: str = "https://site.api.espn.com/apis/site/v2/sports/baseball/mlb/teams/{team_id}/roster"
    espn_mlb_team_schedule_url: str = "https://site.api.espn.com/apis/site/v2/sports/baseball/mlb/teams/{team_id}/schedule"
    espn_mlb_player_gamelog_url: str = "https://site.web.api.espn.com/apis/site/v2/sports/baseball/mlb/athletes/{player_id}/gamelog"
    # Locked decision: suspended/postponed MLB picks are void (refunded) if the game is not
    # final within this many hours of scheduled first pitch.
    mlb_suspended_void_after_hours: int = 72
    # Only prop keys confirmed in research; more are deferred.
    odds_api_player_markets_mlb: str = "batter_hits,batter_doubles,batter_home_runs"

    # ESPN standings (Phase 18). Always requested with params level=3 and an explicit season.
    espn_nfl_standings_url: str = "https://site.api.espn.com/apis/v2/sports/football/nfl/standings"
    espn_nba_standings_url: str = "https://site.api.espn.com/apis/v2/sports/basketball/nba/standings"
    espn_mlb_standings_url: str = "https://site.api.espn.com/apis/v2/sports/baseball/mlb/standings"

    # Ollama / LLM
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2"
    llm_advice_cache_ttl_seconds: int = 3600  # 1 hour

    # Embedded Gemini Analyst
    llm_provider: Literal["auto", "gemini", "ollama"] = "auto"
    gemini_api_key: Optional[SecretStr] = Field(default=None, exclude=True, repr=False)
    gemini_model: str = "gemini-2.5-flash"
    gemini_daily_call_cap: int = 250
    gemini_user_daily_cap: int = 15
    gemini_timeout_seconds: float = 20.0

    # Advice data freshness (seconds)
    advice_form_cache_ttl_seconds: int = 14400  # 4h - bumped in Phase 03.1 (team form/roster is a slow-changing read)
    advice_roster_cache_ttl_seconds: int = 14400  # 4h - bumped in Phase 03.1
    advice_odds_stale_seconds: int = 1800
    advice_data_stale_seconds: int = 1800

    # Resilience: upstream timeouts, retry policy, circuit breakers (Phase 03.1)
    upstream_timeout_seconds: float = 5.0
    espn_retry_max_attempts_live: int = 2
    espn_retry_max_attempts_background: int = 4
    espn_retry_base_delay_seconds: float = 0.5
    espn_circuit_breaker_threshold: int = 5
    espn_circuit_breaker_cooldown_seconds: int = 60
    live_fallback_enabled: bool = False  # CHAIN-05 kill switch for the live provider chain
    espn_refusal_cooldown_seconds: int = 900  # breaker cooldown after an ESPN 401/403 (switch on only)
    odds_retry_max_attempts_live: int = 1
    odds_retry_max_attempts_background: int = 3
    odds_retry_base_delay_seconds: float = 1.0
    odds_circuit_breaker_threshold: int = 3
    odds_circuit_breaker_cooldown_seconds: int = 120

    # Player-data ingestion client (Phase 05.1)
    ingest_requests_per_second: float = 1.0
    ingest_http_timeout_seconds: float = 20.0
    ingest_jobs_enabled: bool = True

    # Freshness TTLs for in-memory caches (Phase 03.1)
    espn_live_status_cache_ttl_seconds: int = 10
    espn_pregame_status_cache_ttl_seconds: int = 300
    odds_fetch_cache_ttl_seconds: int = 600

    # Odds API (The Odds API by default)
    odds_api_base_url: str = "https://api.the-odds-api.com/v4"
    odds_api_key: Optional[str] = None
    odds_api_regions: str = "us"
    odds_api_markets: str = "h2h,spreads,totals"

    # BALLDONTLIE (Phase 32 smoke; Phase 33 NFL adapter). Declared so a .env that holds the key
    # still loads; nothing reads it until the adapter exists.
    balldontlie_api_key: Optional[str] = None

    # Live betting (Phase 10). Values are the user's recorded answers; see 10-LIVE-DECISIONS.md.
    # Q1, revised D-02: max age of an Odds API market last_update; see 10-LIVE-DECISIONS.md.
    live_max_age_odds_api_seconds: int = 45
    # Q2: user chose Odds API only; no ESPN live source exists, so setting this True only logs a warning; see 10-LIVE-DECISIONS.md.
    live_espn_enabled: bool = False
    # Q3: The Odds API is the only live source; see 10-LIVE-DECISIONS.md.
    live_source_order: str = "odds_api"
    # Q6: sports with live betting (MLB stays in scope via The Odds API); see 10-LIVE-DECISIONS.md.
    live_sports: str = "nfl,nba,mlb"
    # Q7: pinned bookmaker for live quotes; see 10-LIVE-DECISIONS.md.
    live_odds_api_bookmaker: str = "draftkings"
    # Q5 + cap scope: live betting closes when the provider's account-wide usage figure
    # (x-requests-used, which includes pregame odds and props) would pass this; a missing or
    # unparseable figure also closes it; a value of 0 or below closes live betting (there is no
    # "no cap" value); pregame odds and props are never limited by it (plan 10-03). See 10-LIVE-DECISIONS.md.
    live_odds_api_credit_cap_per_month: int = 250
    # Later decision "Accept 40s": per-user, per-game minimum gap between live-odds GETs (plan 10-04);
    # not a freshness limit. See 10-LIVE-DECISIONS.md.
    live_refresh_min_interval_seconds: int = 40
    # Later decision "Reuse for display": display reads of one sport within this window share one
    # Odds API response (plan 10-03); Place always fetches fresh and never reads it; not a freshness
    # limit. See 10-LIVE-DECISIONS.md.
    live_display_reuse_seconds: int = 40
    # Plan 10-02 (not a user decision): an Odds API market last_update at most this far ahead of the
    # server clock counts as age 0; anything further ahead fails closed (is_quote_fresh).
    live_clock_skew_tolerance_seconds: int = 5
    odds_api_player_markets_nfl: str = (
        "player_pass_yds,player_pass_tds,player_rush_yds,player_rush_attempts,player_receptions,"
        "player_reception_yds,player_reception_tds,player_rush_tds,player_pass_attempts,"
        "player_pass_completions,player_pass_interceptions,player_pass_rush_yds,"
        "player_pass_rush_reception_yds,player_pass_rush_reception_tds,player_rush_reception_yds,"
        "player_rush_reception_tds,player_reception_longest,player_rush_longest,player_pass_longest_completion,"
        "player_sacks,player_solo_tackles,player_tackles_assists,player_defensive_interceptions,"
        "player_field_goals,player_kicking_points,player_pats,player_tds_over,player_1st_td,"
        "player_anytime_td,player_last_td"
    )
    odds_api_player_markets_nba: str = (
        "player_points,player_points_q1,player_rebounds,player_rebounds_q1,player_assists,"
        "player_assists_q1,player_threes,player_blocks,player_steals,player_blocks_steals,"
        "player_turnovers,player_points_rebounds_assists,player_points_rebounds,player_points_assists,"
        "player_rebounds_assists,player_field_goals,player_frees_made,player_frees_attempts,"
        "player_first_basket,player_first_team_basket,player_double_double,player_triple_double,"
        "player_method_of_first_basket"
    )

    # Database
    database_url: str = "postgresql+psycopg2://nfl_live@127.0.0.1:5432/nfl_live"
    # Shared .env also configures Compose and test administration. Declare these
    # explicitly so strict dotenv loading accepts them without exposing secrets.
    postgres_password: Optional[SecretStr] = Field(default=None, exclude=True, repr=False)
    nfl_live_test_admin_url: Optional[SecretStr] = Field(default=None, exclude=True, repr=False)
    nfl_live_pg_port: int = 5432

    # OAuth
    oauth_google_client_id: Optional[str] = None
    oauth_google_client_secret: Optional[str] = None
    oauth_discord_client_id: Optional[str] = None
    oauth_discord_client_secret: Optional[str] = None
    oauth_github_client_id: Optional[str] = None
    oauth_github_client_secret: Optional[str] = None
    oauth_apple_client_id: Optional[str] = None
    oauth_apple_client_secret: Optional[str] = None

    # JWT / Auth
    jwt_secret_key: str = DEFAULT_JWT_SECRET
    jwt_algorithm: str = "HS256"
    jwt_expiration_hours: int = 720  # 30 days (AUTH-05)
    session_secret_key: Optional[str] = None  # OAuth handshake cookie; falls back to jwt_secret_key
    auth_dev_bypass: bool = False  # dev_user fallback; only honoured when environment == development
    auth_cookie_name: str = "access_token"

    # Phase 11: roles bootstrap. Comma separated plain string (NOT list[str]: pydantic-settings
    # parses list env values as JSON). Use admin_emails_set for the normalised set.
    admin_emails: str = ""

    # Phase 11: optional providers, all off by default
    nflverse_enabled: bool = False
    # Phase 22: participation is owner-gated; production enables it only as part of the approved
    # backfill (runbook 22-08). While False the adapter neither lists nor classifies it.
    nflverse_participation_enabled: bool = False

    # Phase 12: nflverse analytics (data dir lives outside the repo and OneDrive)
    nflverse_data_dir: str = _default_nflverse_dir()
    nflverse_stale_after_days: int = 4
    nflverse_unapplied_digest_hours: int = 48
    nflverse_unit_rows: int = 12000
    nflverse_max_download_bytes: int = 100_000_000
    nflverse_max_decompressed_bytes: int = 800_000_000
    nflverse_first_season: int = 2016
    sportradar_enabled: bool = False
    sportradar_api_key: Optional[str] = None
    sportradar_access_level: str = "trial"
    sportradar_base_url: str = "https://api.sportradar.com/nba"
    # 31 calendar days x 30 = 930 stays under the 1,000 rolling 30-day trial quota
    # (RESEARCH Pitfall 2). Never switch this to a monthly cap.
    sportradar_daily_call_cap: int = 30
    sportradar_min_interval_seconds: float = 2.0
    sportradar_trial_ends_on: Optional[date] = None
    nba_stats_enabled: bool = False
    # ESPN play-by-play shots into nba_shot after each NBA box score; off until the owner opts in.
    # Older games: python -m src.nba_analytics.espn_shots --season <end year>.
    nba_espn_shots_enabled: bool = False
    # --- Phase 14: NBA stats.nba.com ---
    # nba_stats_enabled (above) stays False until an operator opts in. There is deliberately NO
    # base-URL setting: the host is a constant in src/providers/stats_nba/http.py (SSRF, D-01).
    nba_stats_min_interval_seconds: float = 3.0
    nba_stats_jitter_seconds: float = 1.0
    nba_stats_connect_timeout_seconds: float = 10.0
    nba_stats_read_timeout_seconds: float = 20.0
    nba_stats_breaker_failures: int = 3
    nba_stats_breaker_cooldown_seconds: int = 3600
    nba_first_season: int = 2017  # ESPN end-year label of 2016-17
    nba_default_season_min_games: int = 20
    # Phase 14 scheduling (plan 14-14). Both default OFF in code, so a fresh install or an empty
    # .env schedules nothing automatic for NBA analytics. An operator opts in, then restarts.
    #   nba_derive_enabled: schedule the daily local nba_derive job (no network; it rebuilds the
    #     season rollups and the derived mirror in the database).
    #   nba_bio_backfill_enabled: schedule the daily ESPN bio backfill (calls ESPN, 25 players per run).
    # nba_stats_enabled (above) separately gates the stats.nba.com daily check.
    nba_derive_enabled: bool = False
    nba_bio_backfill_enabled: bool = False
    # Phase 31 (ID-04): schedule the nflverse ESPN-id seed (daily plus on NFL week change). Controls
    # ONLY the scheduled seed job, never public-request writes. It writes provider_id_links rows, so
    # it stays OFF in production until the owner approves; restart to change.
    id_map_seed_enabled: bool = False
    # Phase 31 (WR-04 owner decision 2026-12-09): public-request writes of link and review-queue rows
    # (provider_id_links auto links and quarantined rows written while translating a fallback body).
    # OFF in production until the owner approves; independent of the seed job. Takes effect only
    # with live_fallback_enabled on. With it off, the request path still matches read-only: exact,
    # unambiguous matches are served with their ESPN id and nothing is written.
    id_map_request_writes_enabled: bool = False

    # Phase 11: scheduler lease and provider job runner tuning
    scheduler_lease_ttl_seconds: int = 60
    provider_runner_enabled: bool = True
    provider_job_tick_seconds: int = 300
    # Phase 15.1 (SRV-WR-06): the Lab job tick (spec runs, queued exports) has its own switch, independent of the
    # provider runner. When it is off, POST /lab/runs and queued exports answer 503 lab_runner_disabled.
    lab_runner_enabled: bool = True
    provider_job_lease_seconds: int = 300
    provider_job_backoff_base_seconds: int = 60
    provider_job_default_max_attempts: int = 3
    provider_error_max_chars: int = 200

    # --- Phase 15: Analytics Lab snapshot jobs (NFL only) ---
    # Defaults are deliberately modest: The Odds API credit budget was not measured (research A4).
    # The odds job wakes every 30 minutes but a pure rule decides whether any game is due, and the
    # per-run cap bounds the worst case. Marks are minutes before kickoff, comma separated.
    lab_odds_snapshot_enabled: bool = True
    lab_odds_snapshot_interval_minutes: int = 360
    lab_odds_snapshot_near_kickoff_marks_minutes: str = "180,60"
    lab_odds_snapshot_horizon_days: int = 8
    lab_odds_snapshot_max_calls_per_run: int = 16
    lab_status_snapshot_marks_minutes: str = "1440,180"

    # --- Phase 15: pregame weather FORECASTS from Open-Meteo (free, no key; NFL only) ---
    # Only forecasts are stored, never measured weather (leakage, R-04/R-07). Free-tier limits are
    # 600 calls/min, 5,000/hour, 10,000/day; the backfill stays well under the hourly one.
    open_meteo_base_url: str = "https://api.open-meteo.com/v1/forecast"
    open_meteo_historical_base_url: str = "https://historical-forecast-api.open-meteo.com/v1/forecast"
    lab_weather_enabled: bool = True
    lab_weather_marks_minutes: str = "1440,180"
    lab_weather_timeout_seconds: float = 10.0
    lab_weather_backfill_max_calls_per_hour: int = 3000

    # --- Phase 15: opponent-adjusted team ratings (ridge on EPA/play, NFL only) ---
    # The job keeps one stored fit per (season, week) up to date as games complete; the outlook only
    # reads stored fits. It does nothing when every upcoming week already has a current fit.
    lab_ratings_enabled: bool = True
    lab_ratings_refresh_hours: int = 6
    # Phase 15.1 plan 15: NBA opponent-adjusted ratings (points per 100 possessions plus pace), same refresh style.
    lab_nba_ratings_enabled: bool = True
    lab_nba_ratings_refresh_hours: int = 6
    # Phase 15 plan 09: backtests run in a child process with a time limit.
    # Phase 15.1 plan 12: the single run limit is 15 minutes (CONTEXT decision); no second timeout exists.
    lab_train_timeout_seconds: int = 900
    # Phase 15.1 plan 18: an analyst may have at most this many queued or running spec runs (429 beyond it).
    lab_max_open_runs_per_user: int = 3
    lab_backtest_first_test_season: int = 2018
    # Phase 15 plan 10: publish gate (D-15). Planner defaults; the API response shows them to the admin.
    lab_publish_min_predictions: int = 50
    lab_publish_require_ci: bool = True
    # Phase 15.1 plan 01 (15.1-CONTEXT provisional publish): an admin may publish once the backtest gate passes,
    # before the live record reaches lab_publish_min_predictions. Labelled provisional until it does.
    lab_provisional_enabled: bool = True
    lab_provisional_min_backtest_predictions: int = 100
    # Phase 15 plan 10: live writer and grader (leader-gated). The writer ticks every 10 minutes and only acts
    # on games kicking off within 60 minutes; the grader runs every 15 minutes.
    lab_live_enabled: bool = True
    lab_live_interval_minutes: int = 10
    # Phase 15.1 plan 07: NBA live writer and grader (also needs lab_live_enabled). The writer idles when no NBA
    # version is frozen, so leaving this on costs one cheap query per tick.
    lab_nba_live_enabled: bool = True
    # Phase 15.1 plan 12 exports (CONTEXT Exports): files are deleted after 24 hours; the total-size cap exists
    # because C: is nearly full; EXPORT_DIR may point at another drive.
    export_dir: str = "exports"
    lab_export_max_total_bytes: int = 200_000_000
    lab_export_ttl_hours: int = 24
    lab_export_inline_max_rows: int = 20000
    # Phase 15.1 plan 12 prop snapshots (CONTEXT player-prop odds history): opening, 24 h, 2 h and closing only.
    # Default off because every pull spends Odds API credits.
    lab_prop_snapshot_enabled: bool = False
    lab_prop_snapshot_marks_minutes: str = "1440,120,10"
    lab_prop_snapshot_max_calls_per_run: int = 12

    @property
    def admin_emails_set(self) -> frozenset[str]:
        return frozenset(
            e.strip().lower() for e in (self.admin_emails or "").split(",") if e.strip()
        )
    
    # Caching (in seconds)
    cache_ttl_scoreboard: int = 30
    cache_ttl_game: int = 15
    cache_ttl_news: int = 300
    cache_ttl_standings: int = 600
    cache_ttl_bracket_live: int = 300
    cache_ttl_bracket_final: int = 86400

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        case_sensitive = False

    @field_validator("sportradar_api_key", "sportradar_trial_ends_on", "gemini_api_key", mode="before")
    @classmethod
    def _blank_sportradar_to_none(cls, value):
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("llm_provider", mode="before")
    @classmethod
    def _normalize_llm_provider(cls, value):
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("gemini_daily_call_cap", "gemini_user_daily_cap", mode="before")
    @classmethod
    def _check_gemini_caps(cls, value, info):
        if isinstance(value, bool):
            raise ValueError(f"{info.field_name} must be an integer")
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise ValueError(f"{info.field_name} must be an integer") from None
        if number < 0:
            raise ValueError(f"{info.field_name} must be non-negative")
        return number

    @field_validator("gemini_timeout_seconds", mode="before")
    @classmethod
    def _check_gemini_timeout(cls, value):
        if isinstance(value, bool):
            raise ValueError("gemini_timeout_seconds must be a number")
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError("gemini_timeout_seconds must be a number") from None
        if not (math.isfinite(number) and 1.0 <= number <= 120.0):
            raise ValueError("gemini_timeout_seconds must be between 1 and 120")
        return number

    @field_validator("sportradar_access_level", mode="before")
    @classmethod
    def _check_sportradar_access_level(cls, value):
        level = value.strip().lower() if isinstance(value, str) else value
        if level not in {"trial", "production"}:
            raise ValueError("sportradar_access_level must be 'trial' or 'production'")
        return level

    @field_validator("sportradar_base_url", mode="before")
    @classmethod
    def _check_sportradar_base_url(cls, value):
        # Pin the host so the API key can never be sent to another server.
        if not isinstance(value, str):
            raise ValueError("sportradar_base_url must be a string")
        try:
            parts = urlsplit(value.strip())
            host = parts.hostname
            port = parts.port
        except ValueError:
            raise ValueError("sportradar_base_url is not a valid URL") from None
        if (
            parts.scheme != "https"
            or host != "api.sportradar.com"
            or parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment
            or port is not None
        ):
            raise ValueError("sportradar_base_url must be https://api.sportradar.com/...")
        return value.strip().rstrip("/")

    @field_validator("sportradar_daily_call_cap", mode="before")
    @classmethod
    def _check_sportradar_cap(cls, value):
        if isinstance(value, bool):
            raise ValueError("sportradar_daily_call_cap must be an integer")
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise ValueError("sportradar_daily_call_cap must be an integer") from None
        if not 1 <= number <= 1000:
            raise ValueError("sportradar_daily_call_cap must be between 1 and 1000")
        return number

    @field_validator("sportradar_min_interval_seconds", mode="before")
    @classmethod
    def _check_sportradar_interval(cls, value):
        if isinstance(value, bool):
            raise ValueError("sportradar_min_interval_seconds must be a number")
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError("sportradar_min_interval_seconds must be a number") from None
        if not number >= 1.0:
            raise ValueError("sportradar_min_interval_seconds must be at least 1.0")
        return number

    @field_validator("nba_stats_min_interval_seconds", mode="before")
    @classmethod
    def _check_nba_stats_interval(cls, value):
        if isinstance(value, bool):
            raise ValueError("nba_stats_min_interval_seconds must be a number")
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError("nba_stats_min_interval_seconds must be a number") from None
        if not (math.isfinite(number) and 1.0 <= number <= 60.0):
            raise ValueError("nba_stats_min_interval_seconds must be between 1 and 60")
        return number

    @field_validator("nba_stats_connect_timeout_seconds", "nba_stats_read_timeout_seconds", mode="before")
    @classmethod
    def _check_nba_stats_timeouts(cls, value, info):
        # 0, negative, inf or huge would disable the per-request time bound (WR-03)
        if isinstance(value, bool):
            raise ValueError(f"{info.field_name} must be a number")
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{info.field_name} must be a number") from None
        if not (math.isfinite(number) and 1.0 <= number <= 60.0):
            raise ValueError(f"{info.field_name} must be between 1 and 60")
        return number

    @field_validator("espn_refusal_cooldown_seconds", mode="before")
    @classmethod
    def _check_espn_refusal_cooldown(cls, value):
        if isinstance(value, bool):
            raise ValueError("espn_refusal_cooldown_seconds must be an integer")
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise ValueError("espn_refusal_cooldown_seconds must be an integer") from None
        if not 60 <= number <= 7 * 24 * 3600:
            raise ValueError("espn_refusal_cooldown_seconds must be between 60 and 604800")
        return number

    @field_validator("nba_stats_breaker_failures", mode="before")
    @classmethod
    def _check_nba_stats_breaker_failures(cls, value):
        if isinstance(value, bool):
            raise ValueError("nba_stats_breaker_failures must be an integer")
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise ValueError("nba_stats_breaker_failures must be an integer") from None
        if not 1 <= number <= 20:
            raise ValueError("nba_stats_breaker_failures must be between 1 and 20")
        return number

    @field_validator("nba_stats_breaker_cooldown_seconds", mode="before")
    @classmethod
    def _check_nba_stats_breaker_cooldown(cls, value):
        # a cooldown of 0 reopens the breaker on its next check, which disables it (WR-03)
        if isinstance(value, bool):
            raise ValueError("nba_stats_breaker_cooldown_seconds must be an integer")
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise ValueError("nba_stats_breaker_cooldown_seconds must be an integer") from None
        if not 60 <= number <= 7 * 24 * 3600:
            raise ValueError("nba_stats_breaker_cooldown_seconds must be between 60 and 604800")
        return number

    @field_validator("nba_stats_jitter_seconds", mode="before")
    @classmethod
    def _check_nba_stats_jitter(cls, value):
        if isinstance(value, bool):
            raise ValueError("nba_stats_jitter_seconds must be a number")
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError("nba_stats_jitter_seconds must be a number") from None
        if not 0.0 <= number <= 5.0:
            raise ValueError("nba_stats_jitter_seconds must be between 0 and 5")
        return number

    @field_validator("nba_first_season", mode="before")
    @classmethod
    def _check_nba_first_season(cls, value):
        if isinstance(value, bool):
            raise ValueError("nba_first_season must be an integer")
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise ValueError("nba_first_season must be an integer") from None
        if not 2000 <= number <= date.today().year + 1:
            raise ValueError("nba_first_season must be between 2000 and next year")
        return number

    @field_validator("environment", mode="before")
    @classmethod
    def _normalize_environment(cls, value):
        return value.strip().lower() if isinstance(value, str) else value

    @property
    def dev_bypass_enabled(self) -> bool:
        return bool(self.auth_dev_bypass) and self.environment == "development"

    def get_session_secret(self) -> str:
        return self.session_secret_key or self.jwt_secret_key

    def validate_auth_config(self) -> None:
        """Fail fast on unsafe auth configuration (development only warns)."""
        if self.environment != "development":
            if _weak_secret(self.jwt_secret_key):
                raise RuntimeError(_secret_error("JWT_SECRET_KEY", self.environment))
            # A blank SESSION_SECRET_KEY is fine: it falls back to the checked JWT_SECRET_KEY.
            if self.session_secret_key and _weak_secret(self.session_secret_key):
                raise RuntimeError(_secret_error("SESSION_SECRET_KEY", self.environment))
        if self.auth_dev_bypass and self.environment != "development":
            raise RuntimeError("AUTH_DEV_BYPASS may only be enabled when ENVIRONMENT=development")
        if self.environment == "development" and _weak_secret(self.jwt_secret_key):
            logger.warning("JWT_SECRET_KEY is blank, short or the insecure default; set a random value in .env")
        self._validate_cors()

    def _validate_cors(self) -> None:
        origins = self.get_cors_origins()
        if "*" in origins:
            raise RuntimeError('CORS_ORIGINS must not contain "*": credentials are enabled for cookie auth')
        if self.environment == "development":
            return
        local = [o for o in origins if urlsplit(o).hostname in _LOCAL_HOSTS]
        if local:
            raise RuntimeError(
                f"CORS_ORIGINS must not include localhost when ENVIRONMENT={self.environment} "
                f"(found {local}). Set it to your deployed frontend, for example "
                'CORS_ORIGINS=["https://app.example.com"]'
            )
        frontend = self.frontend_url.rstrip("/")
        if frontend not in origins:
            raise RuntimeError(
                f"FRONTEND_URL ({frontend}) must be listed in CORS_ORIGINS when "
                f"ENVIRONMENT={self.environment}, or the deployed app's own API calls will fail"
            )

    def get_cors_origins(self) -> list[str]:
        """Get appropriate CORS origins based on environment."""
        if self.environment == "production":
            # In production, only allow specified origins
            return self.cors_origins
        elif self.environment == "staging":
            return self.cors_origins + ["https://staging.nfl-live.local"]
        else:  # development
            # Allow local frontend dev servers
            return ["http://localhost:3000", "http://localhost:5173", "http://127.0.0.1:3000", "http://127.0.0.1:5173"]


settings = Settings()
