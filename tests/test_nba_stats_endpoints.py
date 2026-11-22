"""Offline tests for the stats.nba.com endpoint allowlist, params and partition keys."""
import pytest

from src.config.settings import settings
from src.ingest.sports.nba import NBAParser
from src.providers.stats_nba import endpoints as ep


def test_season_string_2026():
    assert ep.season_string(2026) == "2025-26"


def test_season_string_2000(monkeypatch):
    # 2000 is below the default nba_first_season (2017); lower it to exercise the label format.
    monkeypatch.setattr(settings, "nba_first_season", 2000)
    assert ep.season_string(2000) == "1999-00"


def test_season_string_uses_the_espn_converter():
    assert ep.season_string(2018) == NBAParser().season_label(2018)


def test_season_string_range():
    first = int(settings.nba_first_season)
    top = NBAParser().current_espn_year() + 1
    assert ep.season_string(first)
    assert ep.season_string(top)
    for bad in (first - 1, top + 1, 2000, "2026", None, True, 2026.0):
        with pytest.raises(ValueError):
            ep.season_string(bad)


def test_season_type_map():
    assert ep.season_type_param("REG") == "Regular Season"
    assert ep.season_type_param("PST") == "Playoffs"
    for bad in ("PRE", "reg", "", None, "Regular Season"):
        with pytest.raises(ValueError):
            ep.season_type_param(bad)


def test_unknown_endpoint_rejected():
    for bad in ("nope", "", None, "leaguedashteamstats/../x", "LeagueDashTeamStats"):
        with pytest.raises(ValueError):
            ep.build_params(bad, season_label=2026)


def test_team_params_full_and_fixed():
    adv = ep.build_params("leaguedashteamstats", season_label=2026, season_type="REG")
    assert adv["Season"] == "2025-26" and adv["SeasonType"] == "Regular Season"
    assert adv["MeasureType"] == "Advanced" and adv["PerMode"] == "Totals" and adv["LeagueID"] == "00"
    assert adv["TeamID"] == "0" and adv["PaceAdjust"] == "N" and adv["Month"] == "0"
    ff = ep.build_params("leaguedashteamstats", season_label=2026, season_type="PST", measure_type="Four Factors")
    assert ff["MeasureType"] == "Four Factors" and ff["SeasonType"] == "Playoffs"
    assert all(isinstance(v, str) for v in adv.values())
    with pytest.raises(ValueError):
        ep.build_params("leaguedashteamstats", season_label=2026, measure_type="Base")
    with pytest.raises(ValueError):
        ep.build_params("leaguedashteamstats", season_label=2026, team_id="1610612737")


def test_player_params():
    p = ep.build_params("leaguedashplayerstats", season_label=2026)
    assert p["MeasureType"] == "Advanced" and p["PerMode"] == "Totals" and p["Season"] == "2025-26"


def test_per_team_params_need_a_digit_team_id():
    lin = ep.build_params("leaguedashlineups", season_label=2026, team_id="1610612737")
    assert lin["GroupQuantity"] == "5" and lin["TeamID"] == "1610612737"
    assert lin["MeasureType"] == "Advanced" and lin["PerMode"] == "Totals"
    onoff = ep.build_params("teamplayeronoffdetails", season_label=2026, team_id=1610612737)
    assert onoff["TeamID"] == "1610612737"
    for name in ("leaguedashlineups", "teamplayeronoffdetails", "shotchartdetail"):
        for bad in (None, "", "abc", "12 3", "1;2", "1/2", "-1", "1" * 13, True):
            with pytest.raises(ValueError):
                ep.build_params(name, season_label=2026, team_id=bad)


def test_shot_params_team_and_player():
    team = ep.build_params("shotchartdetail", season_label=2026, team_id="1610612737")
    assert team["PlayerID"] == "0" and team["ContextMeasure"] == "FGA" and team["TeamID"] == "1610612737"
    assert team["LeagueID"] == "00" and "MeasureType" not in team
    one = ep.build_params("shotchartdetail", season_label=2026, team_id="1610612737", player_id="2544")
    assert one["PlayerID"] == "2544"
    with pytest.raises(ValueError):
        ep.build_params("shotchartdetail", season_label=2026, team_id="1610612737", player_id="2544;")


def test_commonplayerinfo_params():
    p = ep.build_params("commonplayerinfo", player_id="2544")
    assert p["PlayerID"] == "2544"
    for bad in (None, "", "x", "1 2"):
        with pytest.raises(ValueError):
            ep.build_params("commonplayerinfo", player_id=bad)
    with pytest.raises(ValueError):
        ep.build_params("commonplayerinfo", player_id="2544", season_label=2026)


def test_params_out_of_range_season_rejected():
    with pytest.raises(ValueError):
        ep.build_params("leaguedashteamstats", season_label=1999)


@pytest.mark.parametrize(
    "key, kind, endpoint, label, stype, team, player",
    [
        ("season:2026:REG:leaguedashteamstats", "season", "leaguedashteamstats", 2026, "REG", None, None),
        ("season:2026:PST:leaguedashplayerstats", "season", "leaguedashplayerstats", 2026, "PST", None, None),
        ("season:2026:REG:leaguedashlineups:team:1610612737", "team_unit", "leaguedashlineups", 2026, "REG", "1610612737", None),
        ("season:2026:REG:shotchartdetail:team:1610612738", "team_unit", "shotchartdetail", 2026, "REG", "1610612738", None),
        ("identity:player:2544", "identity", "commonplayerinfo", None, None, None, "2544"),
    ],
)
def test_partitions_parse(key, kind, endpoint, label, stype, team, player):
    part = ep.parse_partition(key)
    assert (part.kind, part.endpoint, part.label, part.season_type, part.team_id, part.player_id) == (
        kind, endpoint, label, stype, team, player)
    with pytest.raises(Exception):
        part.kind = "x"  # frozen


@pytest.mark.parametrize(
    "bad",
    [
        "season:20x6:REG:leaguedashteamstats",
        "season:2026:REG:",
        "season:2026:PRE:leaguedashteamstats",
        "season:2026:reg:leaguedashteamstats",
        "season:2026:REG:leaguedashteamstats:extra",
        "season:2026:REG:leaguedashteamstats:team:1610612737",  # season endpoint with a team
        "season:2026:REG:leaguedashlineups",  # per-team endpoint without a team
        "season:2026:REG:leaguedashlineups:team:abc",
        "season:2026:REG:leaguedashlineups:team:",
        "season:2026:REG:leaguedashlineups:team:12:3",
        "season:2026:REG:commonplayerinfo",
        "season:2026:REG:notanendpoint",
        "season:2026:REG:leaguedashteamstats/../x",
        "season:2026:REG:leaguedashteamstats ",
        "season:2026:REG:leaguedashteamstats\n",
        "season:2026:REG:leaguedashteamstats?x=1",
        "season:2026:REG:leaguedashteamstats&Season=1999-00",
        "season:2026:REG:leaguedashlineups:team:1610612737/../1",
        "season:1999:REG:leaguedashteamstats",
        "season:2099:REG:leaguedashteamstats",
        "season:٢٠٢٦:REG:leaguedashteamstats",
        "identity:player:",
        "identity:player:2544:x",
        "identity:player:abc",
        "identity:player:2544\n",
        "identity:team:2544",
        "reference:all",
        "",
        None,
        2026,
    ],
)
def test_bad_partitions_rejected(bad):
    with pytest.raises(ValueError):
        ep.parse_partition(bad)


def test_every_endpoint_has_required_sets():
    for name, endpoint in ep.ENDPOINTS.items():
        assert endpoint.path == name
        for measure in endpoint.measures or (None,):
            sets = endpoint.required_sets(measure)
            assert sets and all(headers for headers in sets.values())


def test_team_required_headers_cover_importer_columns():
    adv = ep.ENDPOINTS["leaguedashteamstats"].required_sets("Advanced")["LeagueDashTeamStats"]
    ff = ep.ENDPOINTS["leaguedashteamstats"].required_sets("Four Factors")["LeagueDashTeamStats"]
    assert {"OFF_RATING", "DEF_RATING", "NET_RATING", "PACE", "TS_PCT", "POSS"} <= adv
    assert {"OPP_EFG_PCT", "OPP_TOV_PCT"} <= ff
