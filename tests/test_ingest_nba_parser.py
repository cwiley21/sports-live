import copy
import json
from datetime import date
from pathlib import Path

import pytest

from src.ingest.sports import get_parser
from src.ingest.sports.nba import NBAParser

FIX = Path(__file__).parent / "fixtures"
P = NBAParser()


@pytest.fixture(scope="module")
def summary():
    return json.loads((FIX / "ingest" / "nba_summary_final.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def roster():
    return json.loads((FIX / "ingest" / "nba_roster.json").read_text(encoding="utf-8"))


def test_registry():
    assert get_parser("nba").sport == "nba"
    assert get_parser("NBA") is get_parser("nba")
    with pytest.raises(KeyError):
        get_parser("curling")


def test_seasons():
    assert P.season_label(2025) == "2024-25"
    assert P.season_label(2000) == "1999-00"
    assert P.season_range(5, 2027) == [2027, 2026, 2025, 2024, 2023]
    assert [P.season_label(y) for y in P.season_range(5, 2027)][-1] == "2022-23"
    assert P.current_espn_year(date(2026, 10, 20)) == 2027
    assert P.current_espn_year(date(2027, 3, 1)) == 2027


def test_include_event():
    assert P.include_event(1, 3) and P.include_event(2, 3) and P.include_event(3, 3)
    assert not P.include_event(5, 1)
    assert not P.include_event(4, 1)


def test_parse_game(summary):
    g = P.parse_game(summary)
    assert g.sport == "nba" and g.season == 2026 and g.season_type == 2
    assert g.state == "post" and g.status_name == "STATUS_FINAL" and g.completed
    assert g.home_score == 139 and g.away_score is not None
    assert g.home_team_id and g.away_team_id and g.home_team_id != g.away_team_id
    assert g.game_date.year == 2026 and g.game_date.tzinfo is None
    assert g.venue == "Xfinity Mobile Arena"


def test_players(summary):
    lines = P.parse_boxscore_players(summary)
    assert len(lines) > 15
    dnp = [l for l in lines if l.did_not_play]
    assert len(dnp) >= 6
    for l in dnp:
        assert l.typed == {}  # no stats at all (NULL on insert)
    played = [l for l in lines if not l.did_not_play]
    assert any(l.starter is True for l in played)
    sample = played[0]
    for key in ("min", "pts", "reb", "ast", "tov", "stl", "blk", "oreb", "dreb", "pf",
                "fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "plus_minus"):
        assert key in sample.typed
    assert "stats" in sample.raw and "FG" in sample.raw["stats"]
    # consistency: fgm <= fga, reb = oreb + dreb
    for l in played:
        assert l.typed["fgm"] <= l.typed["fga"]
        assert l.typed["reb"] == l.typed["oreb"] + l.typed["dreb"]


def test_specific_line_mapping(summary):
    # Olivier-Maxence Prosper: active:false in ESPN but played 21 minutes -> treated as played
    line = next(l for l in P.parse_boxscore_players(summary) if l.espn_player_id == "4595400")
    assert line.did_not_play is False and line.starter is True
    assert line.typed["min"] == 21.0 and line.typed["pts"] == 11
    assert (line.typed["fgm"], line.typed["fga"]) == (4, 6)
    assert (line.typed["fg3m"], line.typed["fg3a"]) == (1, 1)
    assert (line.typed["ftm"], line.typed["fta"]) == (2, 3)
    assert line.typed["plus_minus"] == 8


def test_player_points_sum_to_team_score(summary):
    lines = P.parse_boxscore_players(summary)
    for t in P.parse_team_stats(summary):
        total = sum(l.typed["pts"] for l in lines if l.team_id == t.team_id and not l.did_not_play)
        assert total == t.points_for


def test_team_stats(summary):
    teams = P.parse_team_stats(summary)
    assert len(teams) == 2
    a, b = teams
    assert a.points_for == b.points_against and b.points_for == a.points_against
    assert {a.home_away, b.home_away} == {"home", "away"}
    mem = next(t for t in teams if t.team_abbr == "MEM")
    assert (mem.typed["fgm"], mem.typed["fga"]) == (48, 97)
    assert (mem.typed["fg3m"], mem.typed["fg3a"]) == (17, 43)
    assert (mem.typed["ftm"], mem.typed["fta"]) == (16, 21)
    assert mem.typed["reb"] == 44 and mem.typed["ast"] == 26
    assert "totalTurnovers" in mem.raw["stats"] and "turnovers" in mem.raw["stats"]


def test_inactive_but_stats_present_is_played(summary):
    s = copy.deepcopy(summary)
    for a in s["boxscore"]["players"][0]["statistics"][0]["athletes"]:
        a["active"] = False
    lines = [l for l in P.parse_boxscore_players(s) if l.team_id == str(s["boxscore"]["players"][0]["team"]["id"])]
    assert any(not l.did_not_play for l in lines)


def test_zero_minutes_is_dnp(summary):
    s = copy.deepcopy(summary)
    a = s["boxscore"]["players"][0]["statistics"][0]["athletes"][0]
    a["didNotPlay"] = False
    a["stats"] = ["0"] + a["stats"][1:]
    line = next(l for l in P.parse_boxscore_players(s) if l.espn_player_id == a["athlete"]["id"])
    assert line.did_not_play and line.typed == {}


def test_roster(roster):
    entries = P.parse_roster(roster, "29", "MEM")
    assert len(entries) == len(roster["athletes"]) > 10
    boozer = next(e for e in entries if e.espn_player_id == "5041935")
    assert boozer.roster_status == "active" and boozer.injury_status is None
    assert boozer.position_abbr == "F" and boozer.experience_years == 0
    assert boozer.team_id == "29" and boozer.team_abbr == "MEM"
    grant = next(e for e in entries if e.name == "Jerami Grant")
    assert grant.roster_status == "active" and grant.injury_status == "Day-To-Day"


def test_roster_status_variants(roster):
    r = copy.deepcopy(roster)
    r["athletes"] = r["athletes"][:3]
    r["athletes"][0]["injuries"] = [{"status": "Out"}]
    r["athletes"][1]["status"] = {"type": "suspension", "name": "Suspension"}
    r["athletes"][2]["status"] = {"type": "injured-reserve", "name": "Injured Reserve"}
    e = P.parse_roster(r, "29", "MEM")
    assert (e[0].roster_status, e[0].injury_status) == ("active", "Out")
    assert e[1].roster_status == "suspended"
    assert e[2].roster_status == "ir"


def test_summary_injuries_flatten(summary):
    inj = P.parse_summary_injuries(summary)
    assert inj, "fixture has injuries"
    first = inj[0]
    assert first["team_id"] == "20" and first["athlete_id"] == "5105637"
    assert first["status"] == "Day-To-Day" and first["detail"] == "Sprain"
    assert first["return_date"] == "2026-10-16"
    assert len(inj) == sum(len(t["injuries"]) for t in summary["injuries"])


def test_summary_injuries_nested_and_missing():
    s = {"injuries": [
        {"team": {"id": 7}, "injuries": [
            {"status": "Out", "athlete": {"id": 1}},
            {"status": "Questionable", "athlete": {"id": 2},
             "details": {"detail": "Knee", "returnDate": "2026-01-01"}},
            {"status": "Out"},
        ]},
        {"team": {"id": 8}},
    ]}
    assert P.parse_summary_injuries(s) == [
        {"team_id": "7", "athlete_id": "1", "status": "Out", "detail": None, "return_date": None},
        {"team_id": "7", "athlete_id": "2", "status": "Questionable", "detail": "Knee", "return_date": "2026-01-01"},
    ]
    assert P.parse_summary_injuries({}) == []


def test_roster_parsers_capture_birth_date():
    from datetime import date
    for sport, f in (("nba", "ingest/nba_roster.json"), ("nfl", "ingest/nfl_roster.json"),
                     ("mlb", "mlb/roster_team.json")):
        import json
        from pathlib import Path
        from src.ingest.sports import get_parser
        data = json.loads((Path(__file__).parent / "fixtures" / f).read_text(encoding="utf-8"))
        es = get_parser(sport).parse_roster(data, "1", "T")
        assert es and any(isinstance(e.birth_date, date) for e in es)
