"""Single source of truth for the nflverse columns we keep per dataset."""

PBP_COLUMNS = (
    "game_id", "play_id", "season", "season_type", "week", "game_date",
    "home_team", "away_team", "posteam", "defteam", "play_type",
    "qtr", "down", "ydstogo", "yardline_100", "game_seconds_remaining", "score_differential",
    "epa", "qb_epa", "success", "cpoe", "air_yards", "yards_gained",
    "xpass", "pass_oe", "wpa", "wp",
    "pass_attempt", "rush_attempt", "sack", "qb_dropback", "qb_scramble", "qb_spike", "qb_kneel",
    "two_point_attempt", "complete_pass", "touchdown", "interception", "fumble_lost",
    "passer_player_id", "rusher_player_id", "receiver_player_id", "id",
    "passer_player_name", "rusher_player_name", "receiver_player_name",
    "shotgun", "no_huddle", "fixed_drive", "fixed_drive_result", "half_seconds_remaining",
    "third_down_converted", "third_down_failed",
    "pass_location", "pass_length", "run_location", "run_gap",
)

FTN_COLUMNS = (
    "nflverse_game_id", "nflverse_play_id", "season", "week",
    "n_blitzers", "n_pass_rushers", "is_play_action", "is_screen_pass", "is_rpo", "is_no_huddle",
    "starting_hash", "n_defense_box", "qb_location",
)

PARTICIPATION_COLUMNS = (
    "nflverse_game_id", "play_id", "route", "was_pressure", "defense_coverage_type",
    "number_of_pass_rushers", "defense_man_zone_type",
)

STATS_COLUMNS = (
    "season", "week", "season_type", "player_id", "team", "position",
    "targets", "receptions", "receiving_air_yards", "target_share", "air_yards_share", "wopr",
    "passing_epa", "passing_cpoe", "rushing_epa", "receiving_epa", "attempts", "carries",
    "passing_yards", "passing_tds", "rushing_yards", "receiving_yards",
)

_NGS_BASE = ("season", "season_type", "week", "player_gsis_id", "player_position", "team_abbr")

NGS_COLUMNS_PASSING = _NGS_BASE + ("attempts", "avg_time_to_throw")
NGS_COLUMNS_RECEIVING = _NGS_BASE + (
    "targets", "receptions", "avg_separation", "avg_yac_above_expectation",
)
NGS_COLUMNS_RUSHING = _NGS_BASE + ("rush_attempts", "rush_yards_over_expected_per_att")

PLAYERS_COLUMNS = (
    "gsis_id", "display_name", "position", "position_group", "latest_team",
    "espn_id", "birth_date", "last_season",
)

GAMES_COLUMNS = (
    "game_id", "season", "game_type", "week", "gameday", "home_team", "away_team",
    "home_score", "away_score", "espn",
    # Phase 15: closing lines (benchmark only) and schedule/venue facts known before kickoff.
    "gametime", "spread_line", "total_line", "home_moneyline", "away_moneyline",
    "roof", "surface", "stadium_id", "div_game", "home_rest", "away_rest",
    # Deliberately NOT listed: the observed game-day weather and result columns, the starting
    # quarterback ids, coaches and referee. They are only known after the game or are unverified,
    # so reading them would leak the outcome into pre-game features.
)
