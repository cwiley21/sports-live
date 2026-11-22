"""Offline tests for the stats.nba.com result-set parser (synthetic fixtures)."""
import copy

import pytest

from src.providers.stats_nba import endpoints as ep
from src.providers.stats_nba.parse import result_sets_to_rows
from tests._nba_stats_helpers import FIXTURES, load_fixture

CASES = [
    ("team_advanced.json", "leaguedashteamstats", "Advanced"),
    ("team_advanced.json", "leaguedashteamstats", "Four Factors"),
    ("player_advanced.json", "leaguedashplayerstats", "Advanced"),
    ("lineups_team.json", "leaguedashlineups", "Advanced"),
    ("onoff_team.json", "teamplayeronoffdetails", "Advanced"),
    ("shotchart_team.json", "shotchartdetail", None),
    ("commonplayerinfo.json", "commonplayerinfo", None),
]


def test_six_synthetic_fixtures_exist():
    assert len(list(FIXTURES.glob("*.json"))) == 6
    assert (FIXTURES / "README.md").read_text(encoding="utf-8").startswith("# Synthetic")


@pytest.mark.parametrize("fixture, endpoint, measure", CASES)
def test_fixtures_satisfy_required_headers(fixture, endpoint, measure):
    required = ep.ENDPOINTS[endpoint].required_sets(measure)
    out = result_sets_to_rows(load_fixture(fixture), required)
    assert set(out) == set(required)
    assert all(isinstance(rows, list) for rows in out.values())


def test_rows_become_dicts_per_set():
    out = result_sets_to_rows(load_fixture("team_advanced.json"), {"LeagueDashTeamStats": {"TEAM_ID", "NET_RATING"}})
    rows = out["LeagueDashTeamStats"]
    assert len(rows) == 3
    assert rows[0]["TEAM_ID"] == 1610612737 and rows[0]["NET_RATING"] == -0.8
    assert rows[1]["TEAM_NAME"] == "Boston Celtics"


def test_shots_and_league_averages_in_one_payload():
    out = result_sets_to_rows(
        load_fixture("shotchart_team.json"),
        ep.ENDPOINTS["shotchartdetail"].required_sets(),
    )
    shots = out["Shot_Chart_Detail"]
    assert len(shots) == 5
    restricted = [s for s in shots if s["SHOT_ZONE_BASIC"] == "Restricted Area" and s["LOC_X"] == 0]
    assert restricted and restricted[0]["LOC_Y"] == 5
    corner = [s for s in shots if s["SHOT_ZONE_BASIC"] == "Right Corner 3"]
    assert (corner[0]["LOC_X"], corner[0]["LOC_Y"]) == (235, 20)
    assert {r["SHOT_ZONE_BASIC"] for r in out["LeagueAverages"]} >= {"Restricted Area", "Right Corner 3"}


def test_onoff_on_and_off_sets():
    out = result_sets_to_rows(load_fixture("onoff_team.json"), ep.ENDPOINTS["teamplayeronoffdetails"].required_sets("Advanced"))
    on = {r["VS_PLAYER_ID"]: r["NET_RATING"] for r in out["PlayersOnCourtTeamPlayerOnOffDetails"]}
    off = {r["VS_PLAYER_ID"]: r["NET_RATING"] for r in out["PlayersOffCourtTeamPlayerOnOffDetails"]}
    assert set(on) == set(off) == {1000001, 1000004}


def test_empty_rowset_gives_empty_list():
    payload = copy.deepcopy(load_fixture("team_advanced.json"))
    payload["resultSets"][0]["rowSet"] = []
    assert result_sets_to_rows(payload, {"LeagueDashTeamStats": {"TEAM_ID"}}) == {"LeagueDashTeamStats": []}


def test_single_resultset_dict_form():
    payload = {"resultSet": {"name": "CommonPlayerInfo", "headers": ["PERSON_ID"], "rowSet": [[7]]}}
    assert result_sets_to_rows(payload, {"CommonPlayerInfo": {"PERSON_ID"}}) == {"CommonPlayerInfo": [{"PERSON_ID": 7}]}


def test_missing_header_raises_naming_set_and_header_but_no_values():
    payload = copy.deepcopy(load_fixture("team_advanced.json"))
    payload["resultSets"][0]["headers"].remove("NET_RATING")
    for row in payload["resultSets"][0]["rowSet"]:
        del row[8]
    with pytest.raises(ValueError) as ei:
        result_sets_to_rows(payload, {"LeagueDashTeamStats": {"TEAM_ID", "NET_RATING"}})
    msg = str(ei.value)
    assert msg == "stats.nba.com schema drift: set LeagueDashTeamStats missing header NET_RATING"
    assert "Atlanta" not in msg and "1610612737" not in msg


def test_missing_set_raises():
    payload = load_fixture("team_advanced.json")
    with pytest.raises(ValueError) as ei:
        result_sets_to_rows(payload, {"Lineups": {"GROUP_ID"}})
    assert str(ei.value) == "stats.nba.com schema drift: set Lineups missing"


@pytest.mark.parametrize(
    "payload",
    [None, [], "x", {}, {"resultSets": "x"}, {"resultSets": [None]}, {"resultSets": [{"name": 3}]}],
)
def test_bad_payload_shapes_raise(payload):
    with pytest.raises(ValueError):
        result_sets_to_rows(payload, {"X": {"A"}})


def test_malformed_rows_and_headers_raise_without_values():
    secret = "ROW-VALUE-SECRET"
    short = {"resultSets": [{"name": "X", "headers": ["A", "B"], "rowSet": [[secret]]}]}
    with pytest.raises(ValueError) as ei:
        result_sets_to_rows(short, {"X": {"A"}})
    assert secret not in str(ei.value)
    not_list = {"resultSets": [{"name": "X", "headers": ["A"], "rowSet": [secret]}]}
    with pytest.raises(ValueError) as ei:
        result_sets_to_rows(not_list, {"X": {"A"}})
    assert secret not in str(ei.value)
    bad_headers = {"resultSets": [{"name": "X", "headers": [1, 2], "rowSet": []}]}
    with pytest.raises(ValueError):
        result_sets_to_rows(bad_headers, {"X": {"A"}})
    no_rows = {"resultSets": [{"name": "X", "headers": ["A"]}]}
    with pytest.raises(ValueError):
        result_sets_to_rows(no_rows, {"X": {"A"}})


def test_only_required_sets_are_returned():
    out = result_sets_to_rows(load_fixture("shotchart_team.json"), {"LeagueAverages": {"FGA"}})
    assert list(out) == ["LeagueAverages"]
