import json
from datetime import date
from pathlib import Path

import pytest

from src.ingest.parse_util import outs_from_ip
from src.ingest.sports import get_parser
from src.ingest.sports.mlb import MLBParser
from src.models import PlayerGameStat, TeamGameStat

FIX = Path(__file__).parent / "fixtures" / "mlb"
P = MLBParser()


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def by_team(lines):
    out = {}
    for ln in lines:
        out.setdefault(ln.team_id, []).append(ln)
    return out


def test_registry():
    assert get_parser("mlb").sport == "mlb"
    assert get_parser("MLB") is get_parser("mlb")


def test_seasons():
    assert P.season_label(2026) == "2026"
    assert P.current_espn_year(date(2026, 2, 1)) == 2025
    assert P.current_espn_year(date(2026, 3, 1)) == 2026
    assert P.current_espn_year(date(2026, 10, 20)) == 2026
    assert P.season_range(5, 2026) == [2026, 2025, 2024, 2023, 2022]
    assert all(P.include_event(t, None) for t in (1, 2, 3))
    assert not P.include_event(4, None) and not P.include_event(5, None)


def test_outs_from_ip():
    assert outs_from_ip("6.2") == 20
    assert outs_from_ip("0.1") == 1
    assert outs_from_ip("7") == 21
    assert outs_from_ip("6.0") == 18
    assert outs_from_ip(6.2) == 20
    assert outs_from_ip(None) is None
    assert outs_from_ip("") is None
    assert outs_from_ip("--") is None
    assert outs_from_ip("abc") is None


@pytest.mark.parametrize("fname,season,stype,state,status,completed", [
    ("summary_final_regular.json", 2026, 2, "post", "STATUS_FINAL", True),
    ("summary_final_postseason.json", 2026, 3, "post", "STATUS_FINAL", True),
    ("summary_final_spring.json", 2025, 1, "post", "STATUS_FINAL", True),
    ("summary_pre.json", 2026, 2, "pre", "STATUS_SCHEDULED", False),
    ("summary_in_progress.json", 2026, 2, "in", "STATUS_IN_PROGRESS", False),
    ("summary_postponed.json", 2025, 2, "post", "STATUS_POSTPONED", False),
    ("summary_suspended.json", 2025, 2, "post", "STATUS_SUSPENDED", False),
])
def test_parse_game(fname, season, stype, state, status, completed):
    g = P.parse_game(load(fname))
    assert (g.season, g.season_type, g.state, g.status_name, g.completed) == (
        season, stype, state, status, completed)
    assert g.sport == "mlb" and g.week is None
    assert g.home_team_id and g.away_team_id


def test_regular_game_scores_and_teams():
    s = load("summary_final_regular.json")
    g = P.parse_game(s)
    assert (g.home_abbr, g.home_score, g.away_abbr, g.away_score) == ("TB", 2, "ATH", 1)
    teams = {t.team_abbr: t for t in P.parse_team_stats(s)}
    assert (teams["TB"].points_for, teams["TB"].points_against) == (2, 1)
    assert (teams["ATH"].points_for, teams["ATH"].points_against) == (1, 2)
    assert teams["TB"].home_away == "home"
    assert teams["TB"].typed == {"hits": 6, "home_runs": 1, "walks": 1,
                                 "strikeouts": 10, "errors": 0, "lob": 10}


def test_tied_final():
    s = load("summary_tied.json")
    g = P.parse_game(s)
    assert g.completed and g.status_name == "STATUS_FINAL"
    assert g.home_score == g.away_score == 1
    for t in P.parse_team_stats(s):
        assert t.points_for == t.points_against == 1


def test_boxscore_totals_match_runs():
    s = load("summary_final_regular.json")
    teams = {t.team_id: t for t in P.parse_team_stats(s)}
    for tid, lines in by_team(P.parse_boxscore_players(s)).items():
        assert sum(x.typed.get("bat_r", 0) for x in lines) == teams[tid].points_for
        # runs allowed by this team's pitchers equal the opponent's runs
        assert sum(x.typed.get("pit_r", 0) for x in lines) == teams[tid].points_against
        assert len({x.espn_player_id for x in lines}) == len(lines)
    outs = {tid: sum(x.typed.get("pit_outs") or 0 for x in lines)
            for tid, lines in by_team(P.parse_boxscore_players(s)).items()}
    # TB (home, won) pitched 9 innings; ATH (away) pitched 8 (home team did not bat in the 9th)
    assert outs["30"] == 27 and outs["11"] == 24


def test_two_way_player_single_line():
    s = load("summary_final_twoway.json")
    lines = [x for x in P.parse_boxscore_players(s) if x.espn_player_id == "39832"]
    assert len(lines) == 1
    t = lines[0].typed
    assert t["bat_ab"] == 3 and t["bat_pitches"] == 11
    assert t["pit_outs"] == 18 and t["pit_k"] == 9
    assert (t["pit_pitches"], t["pit_strikes"]) == (110, 73)
    assert set(lines[0].raw) == {"batting", "pitching"}
    assert not lines[0].did_not_play


def test_extras_linescores():
    s = load("summary_final_extras.json")
    teams = P.parse_team_stats(s)
    assert max(len(t.raw["linescores"]) for t in teams) > 9
    for lines in by_team(P.parse_boxscore_players(s)).values():
        assert sum(x.typed.get("pit_outs") or 0 for x in lines) == 30


def test_typed_keys_are_model_columns():
    pcols = {c.name for c in PlayerGameStat.__table__.columns}
    tcols = {c.name for c in TeamGameStat.__table__.columns}
    for f in ("summary_final_regular.json", "summary_final_twoway.json", "summary_final_extras.json"):
        s = load(f)
        for ln in P.parse_boxscore_players(s):
            assert set(ln.typed) <= pcols
            # unobservable per-athlete columns are never guessed
            assert not {"bat_2b", "bat_3b", "bat_sb", "bat_hbp", "pit_bf"} & set(ln.typed)
        for t in P.parse_team_stats(s):
            assert set(t.typed) <= tcols


def test_starters_and_positions():
    lines = P.parse_boxscore_players(load("summary_final_regular.json"))
    assert any(x.starter for x in lines)
    assert all(x.position_abbr for x in lines)


@pytest.mark.parametrize("fname", ["summary_postponed.json", "summary_pre.json"])
def test_no_players_games_parse(fname):
    s = load(fname)
    assert P.parse_boxscore_players(s) == []
    assert len(P.parse_team_stats(s)) == 2


def test_suspended_parses():
    s = load("summary_suspended.json")
    assert P.parse_boxscore_players(s)
    assert len(P.parse_team_stats(s)) == 2


def test_roster_grouped():
    entries = P.parse_roster(load("roster_team.json"), "19", "LAD")
    assert len(entries) > 20
    assert all(e.team_id == "19" and e.team_abbr == "LAD" for e in entries)
    assert all(e.roster_status == "active" for e in entries)


def test_roster_il_and_flat():
    rj = {"athletes": [
        {"id": "1", "displayName": "A", "status": {"type": "injured-list", "name": "15-Day Injured List"}},
        {"id": "2", "displayName": "B", "status": {"type": "active", "name": "Active"}},
        {"id": "3", "displayName": "C", "status": {"type": "active", "name": "Active"},
         "injuries": [{"status": "60-Day IL"}]},
    ]}
    e = {x.espn_player_id: x for x in P.parse_roster(rj, "1", "BAL")}
    assert e["1"].roster_status == "ir"
    assert e["2"].roster_status == "active"
    assert e["3"].roster_status == "ir"


def test_placeholder_game_does_not_raise():
    s = {"header": {"id": "9", "competitions": [{"competitors": [{"homeAway": "home"}, {"homeAway": "away"}]}]}}
    g = P.parse_game(s)
    assert g.home_team_id == "" and g.away_team_id == ""
    assert P.parse_boxscore_players(s) == [] and P.parse_team_stats(s) == []
    assert P.parse_summary_injuries(s) == []
