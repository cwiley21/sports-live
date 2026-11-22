import json
from pathlib import Path

from src.data.espn_parse import parse_top_performers

FIX = Path(__file__).parent / "fixtures"


def _comp(path: str, i: int = 0) -> dict:
    return json.loads((FIX / path).read_text(encoding="utf-8"))["events"][i]["competitions"][0]


def _leader(name: str, athlete_id: str, short: str, line: str) -> dict:
    return {"name": name, "leaders": [{"displayValue": line, "athlete": {
        "id": athlete_id, "displayName": short, "shortName": short}}]}


def test_nfl_final_uses_competition_leaders():
    top = parse_top_performers(_comp("espn_nfl_scoreboard.json", 1))
    assert top["scope"] == "game"
    assert [p["category"] for p in top["players"]] == ["PASS", "RUSH", "REC"]
    assert all(p["id"] and p["teamAbbr"] and p["line"] for p in top["players"])


def test_nfl_pregame_is_season_scope():
    top = parse_top_performers(_comp("espn_nfl_scoreboard.json", 0))
    assert top["scope"] == "season"


def test_mlb_final_one_rating_leader_per_team_away_first():
    comp = _comp("mlb/scoreboard_day.json")
    top = parse_top_performers(comp)
    away = next(c for c in comp["competitors"] if c["homeAway"] == "away")
    assert top["scope"] == "game"
    assert len(top["players"]) == 2
    assert top["players"][0]["teamAbbr"] == away["team"]["abbreviation"]


def test_nba_rating_preferred_over_points():
    comp = {
        "status": {"type": {"state": "post"}},
        "competitors": [
            {"homeAway": "home", "team": {"id": "1", "abbreviation": "PHI"}, "leaders": [
                _leader("points", "9", "A. Points", "40"),
                _leader("rating", "7", "T. Maxey", "31 PTS, 6 AST")]},
            {"homeAway": "away", "team": {"id": "2", "abbreviation": "ORL"}, "leaders": [
                _leader("points", "8", "D. Bane", "34")]},
        ],
    }
    top = parse_top_performers(comp)
    assert [(p["teamAbbr"], p["name"], p["line"]) for p in top["players"]] == [
        ("ORL", "D. Bane", "34"), ("PHI", "T. Maxey", "31 PTS, 6 AST")]


def test_nba_pregame_uses_per_team_season_rating_leaders():
    comp = {
        "status": {"type": {"state": "pre"}},
        "leaders": [],
        "competitors": [
            {"homeAway": "home", "team": {"id": "1", "abbreviation": "ATL"}, "leaders": [
                _leader("pointsPerGame", "5", "N. Alexander-Walker", "22.1"),
                _leader("rating", "7", "J. Johnson", "19.8 PPG, 8.8 RPG, 7.6 APG, 0.9 SPG, 0.6 BPG")]},
            {"homeAway": "away", "team": {"id": "2", "abbreviation": "LAL"}, "leaders": [
                _leader("pointsPerGame", "8", "L. Doncic", "33.0")]},
        ],
    }
    top = parse_top_performers(comp)
    assert top["scope"] == "season"
    assert [(p["teamAbbr"], p["name"], p["line"]) for p in top["players"]] == [
        ("LAL", "L. Doncic", "33.0"), ("ATL", "J. Johnson", "19.8 PPG, 8.8 RPG, 7.6 APG")]


def test_pregame_without_leaders_is_none():
    comp = {"status": {"type": {"state": "pre"}}, "competitors": [
        {"homeAway": "home", "team": {"id": "1"}, "leaders": []},
        {"homeAway": "away", "team": {"id": "2"}}]}
    assert parse_top_performers(comp) is None
    assert parse_top_performers(None) is None
