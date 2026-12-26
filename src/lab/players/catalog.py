"""Player-stat target: the fixed stat and feature dictionaries (plan 15.1-19).

Learner notes
-------------
* No column name is ever built from request text. A spec's `stat` is validated against the allowlist in
  `src.lab.spec.PLAYER_STATS`, and then mapped to a column through the dictionaries below. The data loader
  selects a fixed list of columns, so even a stat that slipped past validation could not reach a query.
* Feature keys are the same for NBA and NFL (`sport="any"`): "the average of the player's stat over the last
  5 games" means the same thing in both. The stat itself comes from the spec.
* `pl_prop_line` is the only market feature: the newest stored prop line strictly before the prediction time
  (never the closing-window capture), so it exists only in blended specs and only where a line was captured.
"""
from __future__ import annotations

from src.lab.pregame.catalog import SPORT_NBA, FeatureDef

SPORT_ANY = "any"

STAT_COLUMNS = {
    ("nba", "pts"): "pts", ("nba", "reb"): "reb", ("nba", "ast"): "ast", ("nba", "fg3m"): "fg3m",
    ("nfl", "pass_yds"): "pass_yds", ("nfl", "rush_yds"): "rush_yds", ("nfl", "rec_yds"): "rec_yds",
    ("nfl", "rec"): "rec",
}
# the usage column that goes with each stat: minutes for NBA, attempts or targets for NFL
VOLUME_COLUMNS = {
    ("nba", "pts"): "min", ("nba", "reb"): "min", ("nba", "ast"): "min", ("nba", "fg3m"): "min",
    ("nfl", "pass_yds"): "pass_att", ("nfl", "rush_yds"): "rush_att", ("nfl", "rec_yds"): "rec_tgts",
    ("nfl", "rec"): "rec_tgts",
}
# the Odds API market key that the prop history stores as stat_type
PROP_STAT_TYPES = {
    ("nba", "pts"): "player_points", ("nba", "reb"): "player_rebounds", ("nba", "ast"): "player_assists",
    ("nba", "fg3m"): "player_threes",
    ("nfl", "pass_yds"): "player_pass_yds", ("nfl", "rush_yds"): "player_rush_yds",
    ("nfl", "rec_yds"): "player_reception_yds", ("nfl", "rec"): "player_receptions",
}

PLAYER_FEATURE_KEYS = ("pl_stat_l5", "pl_stat_l10", "pl_stat_season", "pl_vol_l5", "pl_opp_allowed_l10",
                       "pl_home", "pl_rest_days")
NBA_PLAYER_FEATURE_KEYS = ("pl_min_l5", "pl_min_l10", "pl_rate_per_min_l10", "pl_usg_l10",
                           "pl_opp_pace_l10", "pl_opp_allowed_per100_l10", "pl_b2b")
MARKET_FEATURE_KEYS = ("pl_prop_line",)
_PGS = "player_game_stats"
_NPG = "nba_player_game"
_NTG = "nba_team_game"


def _d(key: str, label: str, sources: tuple, rule: str, *, sport: str = SPORT_ANY,
       uses_market: bool = False) -> FeatureDef:
    return FeatureDef(key=key, sport=sport, label=label, sources=sources, available_rule=rule,
                      uses_market=uses_market, min_season=None)


PLAYER_CATALOG = {d.key: d for d in (
    _d("pl_stat_l5", "Player stat, mean of last 5 games", (f"{_PGS}.<stat>", "games.game_date"),
       "mean of the last 5 prior played games whose result was known (tip-off plus 6 hours before as_of); "
       "needs 3 games"),
    _d("pl_stat_l10", "Player stat, mean of last 10 games", (f"{_PGS}.<stat>", "games.game_date"),
       "mean of the last 10 prior played games whose result was known; needs 5 games"),
    _d("pl_stat_season", "Player stat, season to date mean", (f"{_PGS}.<stat>", "games.game_date"),
       "mean of the player's prior games this season whose result was known; needs 3 games"),
    _d("pl_vol_l5", "Player usage, mean of last 5 games", (f"{_PGS}.<usage>", "games.game_date"),
       "mean minutes (NBA) or attempts and targets (NFL) over the last 5 known prior games; needs 3 games"),
    _d("pl_opp_allowed_l10", "Opponent total allowed, last 10 games",
       (f"{_PGS}.<stat>", f"{_PGS}.opponent_team_id", "games.game_date"),
       "the opponent's last 10 known prior games of the stat summed over all players against it; needs 5"),
    _d("pl_home", "Player is at home", (f"{_PGS}.home_away",), "a schedule fact known before tip-off"),
    _d("pl_rest_days", "Days since the player's previous game", ("games.game_date",),
       "days since the previous known game, capped at 14"),
    _d("pl_min_l5", "Player minutes, mean of last 5 games",
       (f"{_NPG}.minutes", f"{_PGS}.min", "games.game_date"),
       "mean minutes over the last 5 known prior games; needs 3 games", sport=SPORT_NBA),
    _d("pl_min_l10", "Player minutes, mean of last 10 games",
       (f"{_NPG}.minutes", f"{_PGS}.min", "games.game_date"),
       "mean minutes over the last 10 known prior games; needs 5 games", sport=SPORT_NBA),
    _d("pl_rate_per_min_l10", "Player stat per minute, pooled over last 10 games",
       (f"{_PGS}.<stat>", f"{_NPG}.minutes", f"{_PGS}.min", "games.game_date"),
       "sum of stat over sum of minutes across the last 10 known prior games; needs 5 games", sport=SPORT_NBA),
    _d("pl_usg_l10", "Player usage share, pooled over last 10 games",
       (f"{_NPG}.fga", f"{_NPG}.fta", f"{_NPG}.tov", f"{_NPG}.minutes",
        f"{_NPG}.team_min", f"{_NPG}.team_fga", f"{_NPG}.team_fta", f"{_NPG}.team_tov", "games.game_date"),
       "pooled usage share over the last 10 known prior games from nba_player_game; needs 5 games",
       sport=SPORT_NBA),
    _d("pl_opp_pace_l10", "Opponent pace (possessions per 48 minutes), last 10 games",
       (f"{_NTG}.poss_game", f"{_NTG}.team_min", "games.game_date"),
       "pooled opponent possessions per 48 minutes over the last 10 known prior games; needs 5 games",
       sport=SPORT_NBA),
    _d("pl_opp_allowed_per100_l10", "Opponent stat allowed per 100 possessions, last 10 games",
       (f"{_PGS}.<stat>", f"{_NTG}.poss_game", f"{_PGS}.opponent_team_id", "games.game_date"),
       "opponent stat allowed per 100 possessions over the last 10 known prior games; needs 5 games",
       sport=SPORT_NBA),
    _d("pl_b2b", "Player's team is on the second night of a back-to-back (1 or 0)",
       (f"{_PGS}.team_id", "games.game_date"),
       "1 if the team's previous known game was 1 US Eastern calendar day earlier, else 0",
       sport=SPORT_NBA),
    _d("pl_prop_line", "Newest prop line before the prediction time", ("player_prop_history.line",),
       "the newest stored line strictly before as_of, never the closing-window capture", uses_market=True),
)}


def player_catalog() -> dict:
    return PLAYER_CATALOG
