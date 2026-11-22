"""Offline tests for the stats.nba.com normalizers and adapter (MockTransport only, no network)."""
import asyncio
import copy
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

import httpx
import pytest

from src.providers.base import NoopRequestContext, ProviderTransientError
from src.providers.stats_nba import adapter as adapter_mod
from src.providers.stats_nba import endpoints, http, normalize, parse
from src.providers.stats_nba.adapter import RestartImport, StatsNbaAdapter, team_ids
from tests._nba_stats_helpers import load_fixture, mock_client, reset_http_state

CTX = NoopRequestContext()
TEAMS = team_ids()

# endpoint path -> fixture file; leaguedashteamstats serves both measure types from one file.
FIXTURE_FOR = {
    "leaguedashteamstats": "team_advanced.json",
    "leaguedashplayerstats": "player_advanced.json",
    "leaguedashlineups": "lineups_team.json",
    "teamplayeronoffdetails": "onoff_team.json",
    "shotchartdetail": "shotchart_team.json",
    "commonplayerinfo": "commonplayerinfo.json",
}


@pytest.fixture
def fx(monkeypatch):
    """Install a MockTransport client behind the adapter; `fx.calls` records every request."""
    reset_http_state(monkeypatch)
    state = type("State", (), {})()
    state.calls, state.override = [], {}

    def handler(request):
        endpoint = request.url.path.rsplit("/", 1)[-1]
        state.calls.append((endpoint, dict(request.url.params)))
        body = state.override.get(endpoint)
        if body is None:
            body = load_fixture(FIXTURE_FOR[endpoint])
        return httpx.Response(200, json=body)

    @asynccontextmanager
    async def fake_upstream(*, timeout=5.0, provider="espn"):
        assert provider == "nba_stats"
        async with mock_client(handler) as client:
            yield client

    monkeypatch.setattr(adapter_mod, "upstream_client", fake_upstream)
    return state


def fetch(partition, cursor=None, sport="nba"):
    return asyncio.run(StatsNbaAdapter().fetch_analytics(
        sport, partition_key=partition, cursor=cursor, request_context=CTX))


def kinds(rows):
    return sorted({r["kind"] for r in rows})


# ----------------------------------------------------------------------------- normalizers

def sets_for(fixture, endpoint, measure=None):
    required = endpoints.ENDPOINTS[endpoint].required_sets(measure)
    return parse.result_sets_to_rows(load_fixture(fixture), required)


def test_team_advanced_and_four_factors_are_typed():
    adv = normalize.normalize_team_advanced(sets_for("team_advanced.json", "leaguedashteamstats", "Advanced"))
    assert len(adv) == 3 and list(adv[0])[0] == "kind"
    first = adv[0]
    assert first == {
        "kind": "team_advanced", "nba_team_id": "1610612737", "gp": 60, "min": 2880.0, "poss": 5990.0,
        "off_rating": 114.2, "def_rating": 115.0, "net_rating": -0.8, "pace": 100.1,
        "efg_pct": 0.541, "ts_pct": 0.581, "tov_pct": 0.139,
    }
    ff = normalize.normalize_team_four_factors(
        sets_for("team_advanced.json", "leaguedashteamstats", "Four Factors"))
    assert ff[0] == {"kind": "team_four_factors", "nba_team_id": "1610612737",
                     "opp_efg_pct": 0.549, "opp_tov_pct": 0.128}


def test_player_advanced_ids_are_strings():
    rows = normalize.normalize_player_advanced(sets_for("player_advanced.json", "leaguedashplayerstats"))
    assert [r["nba_player_id"] for r in rows] == ["1000001", "1000002", "1000003"]
    assert rows[0]["name"] == "Synthetic Guard" and rows[0]["nba_team_id"] == "1610612737"
    assert rows[0]["usg_pct"] == 0.281 and rows[0]["tov_pct"] == 0.141 and rows[0]["gp"] == 55


def test_lineups_split_group_id_into_players():
    rows = normalize.normalize_lineups(sets_for("lineups_team.json", "leaguedashlineups"))
    assert len(rows) == 2
    assert rows[0]["player_ids"] == ["1000001", "1000004", "1000005", "1000006", "1000007"]
    assert rows[0]["group_id"] == "-1000001-1000004-1000005-1000006-1000007-"
    assert rows[0]["net_rating"] == 9.3 and rows[1]["net_rating"] == -3.4


def test_onoff_joins_on_and_off_court():
    rows = normalize.normalize_onoff(sets_for("onoff_team.json", "teamplayeronoffdetails"))
    assert [r["nba_player_id"] for r in rows] == ["1000001", "1000004"]
    assert rows[0] == {"kind": "onoff", "nba_team_id": "1610612737", "nba_player_id": "1000001",
                       "on_min": 1760.5, "on_net": 3.9, "off_min": 1119.5, "off_net": -8.6}


def test_onoff_one_sided_player_and_team_fallback():
    sets = {
        "PlayersOnCourtTeamPlayerOnOffDetails": [{"VS_PLAYER_ID": 7, "MIN": 10, "NET_RATING": 1.5}],
        "PlayersOffCourtTeamPlayerOnOffDetails": [{"VS_PLAYER_ID": 8, "MIN": 20, "NET_RATING": -2}],
    }
    rows = normalize.normalize_onoff(sets, team_id="1610612737")
    assert rows[0]["nba_player_id"] == "7" and rows[0]["off_min"] is None and rows[0]["on_net"] == 1.5
    assert rows[1]["nba_player_id"] == "8" and rows[1]["on_min"] is None and rows[1]["off_net"] == -2.0
    assert {r["nba_team_id"] for r in rows} == {"1610612737"}
    with pytest.raises(ValueError):  # no TEAM_ID in the row and none supplied
        normalize.normalize_onoff(sets)


def test_shots_are_typed_with_bool_made():
    sets = sets_for("shotchart_team.json", "shotchartdetail")
    shots = normalize.normalize_shots(sets)
    assert len(shots) == 5
    assert shots[0] == {
        "kind": "shot", "nba_team_id": "1610612737", "nba_player_id": "1000001", "game_id": "0022500001",
        "game_event_id": 4, "loc_x": 0, "loc_y": 5, "made": True, "shot_type": "2PT Field Goal",
        "zone_basic": "Restricted Area", "zone_area": "Center(C)", "zone_range": "Less Than 8 ft.",
        "distance_ft": 0,
    }
    assert shots[1]["made"] is False and shots[1]["loc_x"] == 235


def test_league_zone_sums_attempts_and_recomputes_pct():
    sets = {"LeagueAverages": [
        {"SHOT_ZONE_BASIC": "Mid-Range", "FGA": 100, "FGM": 40, "FG_PCT": 0.4},
        {"SHOT_ZONE_BASIC": "Mid-Range", "FGA": 300, "FGM": 90, "FG_PCT": 0.3},
        {"SHOT_ZONE_BASIC": "Restricted Area", "FGA": None, "FGM": None, "FG_PCT": None},
    ]}
    rows = normalize.normalize_shot_league_zone(sets)
    assert rows[0] == {"kind": "shot_league_zone", "zone_basic": "Mid-Range", "fga": 400, "fgm": 130,
                       "fg_pct": 0.325}
    assert rows[1]["fga"] is None and rows[1]["fg_pct"] is None
    fixture_rows = normalize.normalize_shot_league_zone(sets_for("shotchart_team.json", "shotchartdetail"))
    assert [r["zone_basic"] for r in fixture_rows] == [
        "Restricted Area", "Right Corner 3", "Mid-Range", "Above the Break 3"]


def test_player_info_parses_birthdate_and_team():
    rows = normalize.normalize_player_info(sets_for("commonplayerinfo.json", "commonplayerinfo"))
    assert rows == [{"kind": "player_info", "nba_player_id": "1000001", "name": "Synthetic Guard",
                     "birthdate": date(1999, 3, 14), "position": "Guard", "nba_team_id": "1610612737"}]


@pytest.mark.parametrize("raw,expected", [
    ("1999-03-14T00:00:00", date(1999, 3, 14)), ("1999-03-14", date(1999, 3, 14)),
    ("", None), (None, None), ("not a date", None), ("1999-13-45T00:00:00", None),
])
def test_birthdate_is_tolerant(raw, expected):
    sets = {"CommonPlayerInfo": [{"PERSON_ID": 5, "BIRTHDATE": raw, "TEAM_ID": 0}]}
    row = normalize.normalize_player_info(sets)[0]
    assert row["birthdate"] == expected and row["nba_team_id"] is None  # TEAM_ID 0 is "no team"


def test_nulls_become_none_not_crashes_but_a_missing_id_is_loud():
    sets = {"LeagueDashTeamStats": [{"TEAM_ID": 1610612737.0, "GP": None, "MIN": "n/a", "PACE": float("nan")}]}
    row = normalize.normalize_team_advanced(sets)[0]
    assert row["nba_team_id"] == "1610612737"  # a whole float must not become "1610612737.0"
    assert row["gp"] is None and row["min"] is None and row["pace"] is None and row["net_rating"] is None
    for bad in (None, "", "abc", True, "12.5"):
        with pytest.raises(ValueError):
            normalize.normalize_team_advanced({"LeagueDashTeamStats": [{"TEAM_ID": bad}]})


def test_made_flag_none_stays_none():
    sets = sets_for("shotchart_team.json", "shotchartdetail")
    sets = copy.deepcopy(sets)
    sets["Shot_Chart_Detail"][0]["SHOT_MADE_FLAG"] = None
    assert normalize.normalize_shots(sets)[0]["made"] is None


# ----------------------------------------------------------------------------- season units

def test_team_season_issues_advanced_and_four_factors_calls(fx):
    batch = fetch("season:2026:REG:leaguedashteamstats")
    assert batch.done is True and batch.next_cursor == {}
    assert [c[0] for c in fx.calls] == ["leaguedashteamstats"] * 2
    assert [c[1]["MeasureType"] for c in fx.calls] == ["Advanced", "Four Factors"]
    assert fx.calls[0][1]["Season"] == "2025-26" and fx.calls[0][1]["SeasonType"] == "Regular Season"
    assert kinds(batch.rows) == ["team_advanced", "team_four_factors"]
    assert sum(r["kind"] == "team_advanced" for r in batch.rows) == 3


def test_playoffs_partition_uses_playoffs_season_type(fx):
    fetch("season:2026:PST:leaguedashplayerstats")
    assert fx.calls[0][1]["SeasonType"] == "Playoffs"


def test_player_season_is_one_call(fx):
    batch = fetch("season:2026:REG:leaguedashplayerstats")
    assert len(fx.calls) == 1 and batch.done is True
    assert kinds(batch.rows) == ["player_advanced"]


# ----------------------------------------------------------------------------- per-team units

def test_team_ids_are_30_sorted_digit_strings():
    assert len(TEAMS) == 30 and TEAMS == sorted(TEAMS) and len(set(TEAMS)) == 30
    assert all(t.isdigit() and t.startswith("1610612") for t in TEAMS)


def test_per_team_starts_at_index_zero_and_advances(fx):
    batch = fetch("season:2026:REG:leaguedashlineups:team:all")
    assert fx.calls[0][1]["TeamID"] == TEAMS[0] and fx.calls[0][1]["GroupQuantity"] == "5"
    assert batch.done is False and batch.next_cursor == {"teams": TEAMS, "team_index": 1}
    assert kinds(batch.rows) == ["lineup"]


def test_resume_from_saved_cursor_and_last_team_is_done(fx):
    cursor = {"teams": TEAMS, "team_index": 29}
    batch = fetch("season:2026:REG:leaguedashlineups:team:all", cursor)
    assert fx.calls[0][1]["TeamID"] == TEAMS[29]
    assert batch.done is True and batch.next_cursor["team_index"] == 30
    mid = fetch("season:2026:REG:leaguedashlineups:team:all", {"teams": TEAMS, "team_index": 7})
    assert fx.calls[1][1]["TeamID"] == TEAMS[7] and mid.done is False


def test_full_run_makes_one_call_per_team_and_only_the_last_is_done(fx):
    cursor, flags = None, []
    for _ in range(30):
        batch = fetch("season:2026:REG:teamplayeronoffdetails:team:all", cursor)
        flags.append(batch.done)
        cursor = batch.next_cursor
    assert flags == [False] * 29 + [True]
    assert [c[1]["TeamID"] for c in fx.calls] == TEAMS


def test_concrete_team_partition_is_one_unit(fx):
    batch = fetch(f"season:2026:REG:leaguedashlineups:team:{TEAMS[3]}")
    assert len(fx.calls) == 1 and fx.calls[0][1]["TeamID"] == TEAMS[3]
    assert batch.done is True and batch.next_cursor == {}


def test_onoff_and_shots_endpoints(fx):
    onoff = fetch("season:2026:REG:teamplayeronoffdetails:team:all")
    assert kinds(onoff.rows) == ["onoff"] and len(onoff.rows) == 2
    shots = fetch("season:2026:REG:shotchartdetail:team:all")
    assert kinds(shots.rows) == ["shot", "shot_league_zone"]
    assert sum(r["kind"] == "shot" for r in shots.rows) == 5
    assert fx.calls[-1][1]["PlayerID"] == "0" and fx.calls[-1][1]["ContextMeasure"] == "FGA"


@pytest.mark.parametrize("cursor", [
    {"teams": "1610612737", "team_index": 0},          # not a list
    {"teams": [], "team_index": 0},                    # empty list
    {"teams": ["1610612737", 5], "team_index": 0},     # not all strings
    {"teams": ["1610612737", "x/../y"], "team_index": 0},  # not digit strings
    {"teams": ["1610612737"], "team_index": 1},        # index out of range
    {"teams": ["1610612737"], "team_index": -1},
    {"teams": ["1610612737"], "team_index": True},     # bool index
    {"teams": ["1610612737"], "team_index": "0"},
    {"teams": ["1610612737"]},                         # missing index
    {"team_index": 0},                                 # missing teams
])
def test_invalid_cursor_restarts_without_a_request(fx, cursor):
    with pytest.raises(RestartImport) as err:
        fetch("season:2026:REG:leaguedashlineups:team:all", cursor)
    assert isinstance(err.value, ValueError) and err.value.reset_cursor is True
    assert fx.calls == []


# ----------------------------------------------------------------------------- identity

def test_identity_makes_exactly_one_commonplayerinfo_call(fx):
    batch = fetch("identity:player:1000001")
    assert fx.calls == [("commonplayerinfo", {"LeagueID": "", "PlayerID": "1000001"})]
    assert batch.done is True and batch.next_cursor == {}
    assert [r["kind"] for r in batch.rows] == ["player_info"]
    assert batch.rows[0]["birthdate"] == date(1999, 3, 14)


def test_identity_for_a_different_player_is_rejected(fx):
    with pytest.raises(ValueError, match="different player"):
        fetch("identity:player:1000999")


def test_identity_unknown_player_gives_no_rows(fx):
    body = load_fixture("commonplayerinfo.json")
    body["resultSets"][0]["rowSet"] = []
    fx.override["commonplayerinfo"] = body
    batch = fetch("identity:player:1000001")
    assert batch.rows == () and batch.done is True


# ----------------------------------------------------------------------------- guards

def test_non_nba_sport_is_refused_before_any_request(fx):
    for sport in ("nfl", "mlb", "NBA"):
        with pytest.raises(ValueError, match="does not serve"):
            fetch("season:2026:REG:leaguedashteamstats", sport=sport)
    assert fx.calls == []


@pytest.mark.parametrize("partition", [
    None, "", "reference:all", "season:2026:REG", "season:2026:REG:unknown",
    "season:2026:REG:leaguedashteamstats:team:all",       # season endpoint has no team form
    "season:2026:REG:leaguedashlineups",                  # team endpoint needs a team
    "season:2026:REG:leaguedashlineups:team:ALL",
    "season:2026:REG:leaguedashlineups:team:all/../x",
    "season:2026:REG:commonplayerinfo",
    "season:1900:REG:leaguedashteamstats:team:all",
    "season:2026:XXX:leaguedashlineups:team:all",
    "identity:player:abc",
])
def test_invalid_partitions_are_refused_before_any_request(fx, partition):
    with pytest.raises(ValueError):
        fetch(partition)
    assert fx.calls == []


def test_schema_drift_fails_loudly_and_returns_no_rows(fx):
    body = load_fixture("lineups_team.json")
    body["resultSets"][0]["headers"].remove("NET_RATING")
    for row in body["resultSets"][0]["rowSet"]:
        row.pop(-1)
    fx.override["leaguedashlineups"] = body
    with pytest.raises(ValueError, match="schema drift"):
        fetch("season:2026:REG:leaguedashlineups:team:all")


def test_missing_result_set_is_drift(fx):
    body = load_fixture("shotchart_team.json")
    body["resultSets"] = body["resultSets"][:1]  # LeagueAverages gone
    fx.override["shotchartdetail"] = body
    with pytest.raises(ValueError, match="schema drift"):
        fetch("season:2026:REG:shotchartdetail:team:all")


def test_a_block_surfaces_as_a_transient_error_not_empty_data(monkeypatch):
    reset_http_state(monkeypatch)

    @asynccontextmanager
    async def blocked(*, timeout=5.0, provider="espn"):
        async with mock_client(lambda request: httpx.Response(403)) as client:
            yield client

    monkeypatch.setattr(adapter_mod, "upstream_client", blocked)
    with pytest.raises(ProviderTransientError):
        fetch("season:2026:REG:leaguedashplayerstats")
    with pytest.raises(http.StatsNbaBlocked):
        fetch("identity:player:1000001")


def test_no_host_string_outside_http_py():
    root = Path(adapter_mod.__file__).parent
    for name in ("adapter.py", "normalize.py", "endpoints.py", "parse.py", "__init__.py"):
        text = (root / name).read_text(encoding="utf-8")
        assert "https://" not in "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#")), name
