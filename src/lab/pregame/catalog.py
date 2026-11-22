"""The registry of pre-game features: the only names an experiment may ask for (R-07, D-09, D-11).

Learner note (why a catalog). A model should never reach into a source table on its own: it is far too
easy to grab a column that is only known AFTER the game (a score, a closing line, the observed
temperature). Instead every feature is declared here with the exact source columns it reads and the rule
that decides when it was knowable (`available_rule`). The builder in build.py is the one place that
applies those rules, and tests/lab/test_catalog_rules.py plus the leakage suite check them.

Why closing lines are benchmarks, not features (D-09). The closing line is the market's last word and is
only final at kickoff. A model that uses it as an input is no longer a forecast; it is the market plus
noise, and its "skill versus the market" would be meaningless. So the closing columns of `nflverse_games`
are listed in BENCHMARK_ONLY_SOURCES and no FeatureDef may read them. The only market feature is the
OPENING line (`opening_home_no_vig`, the first stored odds snapshot), and it is flagged `uses_market` so
it exists only in the blended variant.

Observed weather is just as forbidden (R-04): temperature and wind recorded on game day are only known
afterward. The `wx_*` features read forecasts that were stored with the time they became available.

Every key here is game level and a difference is always home minus away. `sport` is carried on every
entry so an NBA registry can be added later without changing the builder (R-14).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

SPORT_NFL = "nfl"
SPORT_NBA = "nba"
VARIANTS = ("performance", "blended")


@dataclass(frozen=True)
class FeatureDef:
    """One pre-game feature.

    sources         "table.column" strings: everything the value reads
    available_rule  plain-language rule for when the inputs were knowable (the as_of contract)
    uses_market     True only for odds-based features (blended variant only)
    min_season      first season with the source data (None = all seasons)
    """
    key: str
    sport: str
    label: str
    sources: tuple[str, ...]
    available_rule: str
    uses_market: bool = False
    min_season: Optional[int] = None


# Columns that may never be a feature source: closing lines (benchmark only, D-09), observed weather,
# the final result, unverified quarterback columns (research Pitfalls 2 and 5), and `game_odds` (the
# current odds table, overwritten on every refresh, so it has no history to be "as of").
BENCHMARK_ONLY_SOURCES: frozenset[str] = frozenset({
    "nflverse_games.spread_line",
    "nflverse_games.home_spread",
    "nflverse_games.total_line",
    "nflverse_games.home_moneyline",
    "nflverse_games.away_moneyline",
    "nflverse_games.temp",
    "nflverse_games.wind",
    "nflverse_games.result",
    "nflverse_games.total",
    "nflverse_games.home_qb_id",
    "nflverse_games.away_qb_id",
    "nflverse_games.home_qb_name",
    "nflverse_games.away_qb_name",
    "game_odds.home_ml_odds",
    "game_odds.away_ml_odds",
    "game_odds.spread",
    "game_odds.total",
    "game_odds.fetched_at",
})

_PRIOR = "prior games only: completed games with kickoff_utc < as_of"
# Result-based features also wait for the game to be over (src/lab/availability.py RESULT_LAG).
_RESULT = "prior games only: completed games whose result is known at as_of (kickoff_utc + 6 hours < as_of)"
_SCHEDULE = "schedule fact: stored before the season starts"
_FORECAST = "weather_forecasts.available_at < as_of; prefers captured T-3h, then T-24h"
_GAMES = ("nflverse_games.home_team", "nflverse_games.away_team", "nflverse_games.kickoff_utc")


def _f(key, label, sources, rule, *, uses_market=False, min_season=None) -> FeatureDef:
    return FeatureDef(key=key, sport=SPORT_NFL, label=label, sources=tuple(sources),
                      available_rule=rule, uses_market=uses_market, min_season=min_season)


_AVAIL_SOURCES = (
    "player_status_snapshots.injury_status", "player_status_snapshots.roster_status",
    "player_status_snapshots.team_abbr", "player_status_snapshots.position_abbr",
    "player_status_snapshots.snapshot_at", "nflverse_games.espn",
)
_AVAIL_RULE = ("latest snapshot per player with snapshot_at strictly before as_of; NaN when no usable "
               "snapshot exists (unknown is never healthy)")

_ENTRIES = (
    _f("elo_diff", "Elo difference, home minus away, including home field",
       _GAMES + ("nflverse_games.season", "nflverse_games.home_score", "nflverse_games.away_score"),
       "ratings recorded BEFORE each game; only results known at as_of are applied (kickoff_utc + 6 hours < as_of)"),
    _f("matchup_margin_pred", "Projected margin from the opponent-adjusted ratings",
       ("rating_fits.params_json", "rating_values.off_value", "rating_values.def_value",
        "nflverse_games.home_team", "nflverse_games.away_team"),
       "stored weekly fit with cutoff_utc = the week's first kickoff; trained on games finished before that cutoff minus 7 hours"),
    _f("matchup_pass_epa_diff", "Pass EPA/play matchup edge (home offense vs away defense minus the reverse)",
       ("rating_fits.params_json", "rating_values.off_value", "rating_values.def_value",
        "nflverse_games.home_team", "nflverse_games.away_team"),
       "stored weekly fit with cutoff_utc = the week's first kickoff; trained on games finished before that cutoff minus 7 hours"),
    _f("matchup_rush_epa_diff", "Rush EPA/play matchup edge (home offense vs away defense minus the reverse)",
       ("rating_fits.params_json", "rating_values.off_value", "rating_values.def_value",
        "nflverse_games.home_team", "nflverse_games.away_team"),
       "stored weekly fit with cutoff_utc = the week's first kickoff; trained on games finished before that cutoff minus 7 hours"),
    _f("roll_off_epa_l5_diff", "Offense EPA/play over the last 5 games, home minus away",
       _GAMES + ("nflverse_team_game.sum_epa", "nflverse_team_game.n_epa"),
       _RESULT + "; needs at least 3 prior games"),
    _f("roll_def_epa_l5_diff", "EPA/play allowed over the last 5 games, home minus away",
       _GAMES + ("nflverse_team_game.sum_epa", "nflverse_team_game.n_epa"),
       _RESULT + "; needs at least 3 prior games"),
    _f("rest_diff", "Rest days, home minus away (derived from prior games)",
       _GAMES + ("nflverse_games.gameday",), _PRIOR),
    _f("div_game", "Divisional game flag", ("nflverse_games.div_game",), _SCHEDULE),
    _f("travel_miles_away", "Miles the away team travelled from its previous venue",
       _GAMES + ("nflverse_games.stadium_id",), _PRIOR),
    _f("tz_shift_away_hours", "Time-zone shift of the away team from its previous venue (hours, east positive)",
       _GAMES + ("nflverse_games.stadium_id",), _PRIOR),
    _f("home_streak_home", "Consecutive home games the home team has just played",
       _GAMES, _PRIOR + ", same season"),
    _f("away_streak_road", "Consecutive road games the away team has just played",
       _GAMES, _PRIOR + ", same season"),
    _f("wx_temp_f", "Forecast temperature (F)", ("weather_forecasts.temp_f",), _FORECAST, min_season=2022),
    _f("wx_wind_mph", "Forecast wind (mph)", ("weather_forecasts.wind_mph",), _FORECAST, min_season=2022),
    _f("wx_precip_prob", "Forecast precipitation probability (percent)", ("weather_forecasts.precip_prob",),
       _FORECAST, min_season=2022),
    # The roof is a schedule fact, so this one entry reads the schedule columns, not a forecast column.
    _f("wx_indoor", "Game is played indoors (dome or closed roof)",
       ("nflverse_games.roof", "nflverse_games.stadium_id"), _SCHEDULE, min_season=2022),
    _f("opening_home_no_vig", "Opening-line home win probability, vig removed",
       ("game_odds_history.home_ml_odds", "game_odds_history.away_ml_odds", "game_odds_history.fetched_at"),
       "first game_odds_history snapshot with fetched_at < as_of", uses_market=True),
    _f("avail_out_diff", "Players out or on injured reserve, home count minus away count",
       _AVAIL_SOURCES, _AVAIL_RULE),
    _f("avail_dq_diff", "Players doubtful or questionable, home count minus away count",
       _AVAIL_SOURCES, _AVAIL_RULE),
    _f("avail_qb_out_diff", "Quarterback out or doubtful flag, home minus away (cannot tell a starter from a backup)",
       _AVAIL_SOURCES, _AVAIL_RULE),
)

def _nba(key, label, sources, rule, *, uses_market=False, min_season=None) -> FeatureDef:
    return FeatureDef(key=key, sport=SPORT_NBA, label=label, sources=tuple(sources),
                      available_rule=rule, uses_market=uses_market, min_season=min_season)


# NBA features read ESPN-id keyed data only (games, nba_team_game joined on games.id). as_of is the tip-off
# minus 60 minutes, exactly as for the NFL (src/lab/nba/features.py).
_NBA_GAMES = ("games.home_team_id", "games.away_team_id", "games.game_date", "games.season")
_NBA_RESULT = ("completed same-season games with game_date plus 6 hours strictly before as_of "
               "(RESULT_LAG, src/lab/availability.py)")
_NBA_PRIOR = "prior games only: game_date before as_of"

_NBA_ENTRIES = (
    _nba("nba_elo_diff", "Elo difference, home minus away, including home court",
         _NBA_GAMES + ("games.home_score", "games.away_score"),
         "ratings recorded BEFORE each game at as_of = tip-off minus 60 minutes; only results known at as_of "
         "are applied (" + _NBA_RESULT + ")"),
    _nba("nba_rest_diff", "Rest days, home minus away (Eastern calendar days, capped at 7)",
         _NBA_GAMES, _NBA_PRIOR + ", same season"),
    _nba("nba_net_rtg_season_diff", "Season-to-date net rating per 100 possessions, home minus away",
         ("nba_team_game.pts", "nba_team_game.opp_pts", "nba_team_game.poss_game", "games.game_date"),
         _NBA_RESULT + "; needs at least 3 prior games"),
    _nba("nba_net_rtg_l10_diff", "Net rating per 100 possessions over the last 10 games, home minus away",
         ("nba_team_game.pts", "nba_team_game.opp_pts", "nba_team_game.poss_game", "games.game_date"),
         _NBA_RESULT + "; needs at least 3 prior games"),
    _nba("nba_b2b_home", "Home team is on the second night of a back-to-back (1 or 0)",
         _NBA_GAMES,                                                  # computed from game dates only
         _NBA_PRIOR + ", same season"),
    _nba("nba_b2b_away", "Away team is on the second night of a back-to-back (1 or 0)",
         _NBA_GAMES,                                                  # computed from game dates only
         _NBA_PRIOR + ", same season"),
)

CATALOG: dict[str, FeatureDef] = {entry.key: entry for entry in _ENTRIES + _NBA_ENTRIES}
assert len(CATALOG) == len(_ENTRIES) + len(_NBA_ENTRIES), "duplicate feature key in the catalog"


def features_for(sport: str, variant: str) -> list[str]:
    """Feature keys for a sport and a model variant.

    'performance' never contains a market-derived feature; 'blended' adds the opening-line feature.
    """
    if variant not in VARIANTS:
        raise ValueError(f"unknown variant {variant!r}; expected one of {VARIANTS}")
    return [key for key, d in CATALOG.items()
            if d.sport == sport and (variant == "blended" or not d.uses_market)]
