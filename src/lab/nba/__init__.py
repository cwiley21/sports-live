"""NBA adapter for the Analytics Lab: schedule semantics and leak-free pregame features.

How this maps to the NFL adapter (src/lab/pregame/nfl.py, src/lab/pregame/build.py): the NFL side keys every
game by the nflverse game id and reads nflverse tables; the NBA side keys every game by the ESPN id
(`games.espn_id`), because ESPN is the only identity the live scoreboard, the odds rows and the
advanced-metrics rollups (`nba_team_game.game_id` = `games.id`) all share. Nothing here reads a provider
that has no ESPN crosswalk, so a game without advanced-metrics rows still gets its schedule features.

Season is the ESPN end-year label (2027 means 2026-27) and a slate date is the US Eastern calendar date of
tip-off. Only regular-season games (season_type 2) feed features and models.
"""
from zoneinfo import ZoneInfo

SPORT = "nba"
REG_SEASON_TYPE = 2
EASTERN = ZoneInfo("America/New_York")
