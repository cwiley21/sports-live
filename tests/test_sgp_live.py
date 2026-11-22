from src.core import sgp
from src.core.sgp_live import LIVE_LABELS, live_leg_values


def _box():
    return {"teams": [
        {"team": "LAL", "categories": [{"name": "players", "athletes": [
            {"id": "1", "name": "Luka Doncic", "stats": {"PTS": "18", "REB": "7", "AST": "5", "3PT": "3-7", "TO": "--"}},
            {"id": "2", "name": "Sam Jones", "stats": {"PTS": "4"}},
        ]}]},
        {"team": "BOS", "categories": [{"name": "players", "athletes": [
            {"id": "3", "name": "Sam Jones", "stats": {"PTS": "9"}},
        ]}]},
        {"team": "KC", "categories": [
            {"name": "passing", "athletes": [{"id": "10", "name": "Pat Mahomes",
                                              "stats": {"C/ATT": "20/30", "YDS": "250", "TD": "2"}}]},
            {"name": "rushing", "athletes": [{"id": "10", "name": "Pat Mahomes",
                                              "stats": {"CAR": "3", "YDS": "21", "TD": "0"}}]},
        ]},
        {"team": "NYY", "categories": [{"name": "batting", "athletes": [
            {"id": "20", "name": "Aaron Judge", "stats": {"H": "2", "HR": "1"}}]}]},
    ]}


def _leg(key, stat, pid=None, name=None):
    return {"key": key, "player_espn_id": pid, "player_name": name, "stat_type": stat}


def test_single_and_combo_and_made_part():
    r = live_leg_values("nba", _box(), [
        _leg(1, "player_points", "1"), _leg(2, "player_points_rebounds_assists", "1"),
        _leg(3, "player_threes", "1")])
    assert r == {1: 18.0, 2: 30.0, 3: 3.0}


def test_nfl_category_aware():
    r = live_leg_values("nfl", _box(), [
        _leg(1, "player_pass_yds", "10"), _leg(2, "player_rush_yds", "10"),
        _leg(3, "player_pass_rush_yds", "10"), _leg(4, "player_pass_completions", "10"),
        _leg(5, "player_pass_attempts", "10")])
    assert r == {1: 250.0, 2: 21.0, 3: 271.0, 4: 20.0, 5: 30.0}


def test_mlb():
    r = live_leg_values("mlb", _box(), [_leg(1, "batter_hits", "20"), _leg(2, "batter_home_runs", "20")])
    assert r == {1: 2.0, 2: 1.0}


def test_name_fallback_and_ambiguity():
    r = live_leg_values("nba", _box(), [
        _leg(1, "player_points", None, "Luka Doncic"),
        _leg(2, "player_points", None, "Sam Jones"),
        _leg(3, "player_points", "999", "Luka Doncic")])
    assert r == {1: 18.0, 2: None, 3: 18.0}


def test_none_cases():
    r = live_leg_values("nba", _box(), [
        _leg(1, "player_points", "404"), _leg(2, "player_unknown", "1"),
        _leg(3, "player_turnovers", "1"), _leg(4, "player_assists", None, None)])
    assert r == {1: None, 2: None, 3: None, 4: None}


def test_parity_with_settlement_map():
    for sport, mapping in LIVE_LABELS.items():
        assert set(mapping) <= set(sgp.STAT_COLUMNS[sport]), sport
        for market, parts in mapping.items():
            assert len(parts) == len(sgp.STAT_COLUMNS[sport][market]), (sport, market)
