import copy
import json
from pathlib import Path

import pytest

from src.providers.sportradar import parse
from src.providers.sportradar.parse import ParseError

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests/fixtures/sportradar"


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def test_hierarchy():
    teams = parse.parse_hierarchy(load("hierarchy.json"))
    assert [t["alias"] for t in teams] == ["MIA", "BOS", "LAL", "GSW"]
    assert teams[0]["reference"] == "1610612748"
    assert teams[3]["sr_id"] is None
    assert teams[0]["market"] == "Miami"


def test_hierarchy_missing_key_fails_loudly():
    p = load("hierarchy.json")
    del p["conferences"][0]["divisions"][0]["teams"][0]["alias"]
    with pytest.raises(ParseError, match="alias"):
        parse.parse_hierarchy(p)


def test_hierarchy_ignores_unknown_keys():
    p = load("hierarchy.json")
    p["conferences"][0]["divisions"][0]["teams"][0]["brand_new"] = {"x": 1}
    assert len(parse.parse_hierarchy(p)) == 4


def test_team_profile_birth_spellings_and_iso():
    out = parse.parse_team_profile(load("team_profile_1.json"))
    assert out["team"]["alias"] == "MIA"
    pl = out["players"]
    assert len(pl) == 4
    assert pl[0]["birth_date"] == "1999-02-28"
    assert pl[1]["birth_date"] == "1997-07-04"
    assert pl[3]["birth_date"] is None
    assert pl[0]["primary_position"] == "PG"
    assert pl[2]["sr_id"] is None


def test_team_profile_player_without_id():
    p = load("team_profile_1.json")
    del p["players"][1]["id"]
    with pytest.raises(ParseError, match="players\\[1\\]"):
        parse.parse_team_profile(p)


def test_team_statistics_null_and_zero_semantics():
    out = parse.parse_team_statistics(load("team_statistics_1.json"))
    p1, p2, p3, p4 = out["players"]
    assert "usage_pct" not in p3["total"]
    assert "usage_pct" in p1["total"]
    assert p4["total"]["field_goals_at_rim_att"] == 0.0
    assert "field_goals_at_rim_pct" not in p4["total"]
    assert p1["total"]["fast_break_pts"] == 0.0
    assert out["own"]["total"]["true_shooting_pct"] == 0.582
    assert all(isinstance(v, float) for v in out["own"]["total"].values())
    assert out["opponents"]["total"]["points_in_paint"] == 840.0
    assert out["team"] == {"uuid": "fixture-team-0001-0000-000000000001", "alias": None, "reference": None}


def test_team_statistics_accepts_alias_and_reference_when_present():
    p = load("team_statistics_1.json")
    p["alias"], p["reference"] = "MIA", 1610612748
    out = parse.parse_team_statistics(p)
    assert out["team"]["alias"] == "MIA" and out["team"]["reference"] == "1610612748"


def test_team_statistics_requires_team_id():
    p = load("team_statistics_1.json")
    del p["id"]
    with pytest.raises(ParseError):
        parse.parse_team_statistics(p)


def test_schedule_timestamps():
    games = parse.parse_schedule(load("daily_schedule.json"))
    assert [g["status"] for g in games] == ["closed", "inprogress", "postponed"]
    assert games[0]["scheduled"] == "2026-11-12T00:00:00+00:00"
    assert games[1]["scheduled"] == "2026-11-12T01:30:00+00:00"
    assert games[0]["home_alias"] == "MIA" and games[0]["away_reference"] == "1610612747"


def test_summary_contract():
    out = parse.parse_summary(load("game_summary.json"))
    assert out["game"]["status"] == "closed"
    assert out["home"]["alias"] == "MIA"
    assert out["home"]["players"][0]["stats"]["fast_break_pts"] == 0.0
    assert "steals_pct" not in out["home"]["players"][1]["stats"]
    assert out["away"]["players"] == []


def test_pbp_shots_only():
    shots = parse.parse_pbp(load("pbp_excerpt.json"))
    assert [s["event_type"] for s in shots] == ["twopointmade", "threepointmiss", "twopointmiss"]
    assert shots[0]["made"] is True and shots[0]["points"] == 2
    assert shots[1]["three_point_shot"] is True and shots[1]["shot_distance"] == 24.5
    assert shots[2]["action_area"] == "midrange"


def test_parsers_do_not_mutate_input():
    p = load("team_statistics_1.json")
    before = copy.deepcopy(p)
    parse.parse_team_statistics(p)
    assert p == before


def test_parse_module_is_pure():
    src = (ROOT / "src/providers/sportradar/parse.py").read_text(encoding="utf-8")
    for banned in ("sqlalchemy", "httpx", "settings", "src.models"):
        assert banned not in src
