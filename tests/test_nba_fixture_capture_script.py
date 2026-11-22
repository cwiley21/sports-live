"""Offline tests for the developer capture script tests/_nba_fixture_capture.py (plan 14-09 task 1).

The script itself is never run against the real host here: `fetch` is a fake, so the production
client's pacing, headers and breaker are not exercised (tests/test_nba_stats_http.py owns those).
What is pinned here: the trimming rules, the eight capture units, stop-on-first-block behaviour,
the CI refusal and that the derived-reference sums agree with the pooled formulas.
"""
import asyncio
import json
from pathlib import Path

import pytest

from src.providers.base import ProviderTransientError
from src.providers.stats_nba import endpoints, http
from tests import _nba_fixture_capture as cap
from tests.test_nba_rollup import SEASON, seed_game


def _payload(name="LeagueDashTeamStats", headers=("TEAM_ID",), rows=1, extra=True):
    body = {"resource": "x", "resultSets": [{"name": name, "headers": list(headers),
                                              "rowSet": [[i] for i in range(rows)]}]}
    if extra:
        body["parameters"] = {"Season": "2025-26"}
        body["secret_header"] = "must-not-be-saved"
    return body


def test_trim_keeps_headers_cuts_rows_and_drops_envelope():
    payload = {"resource": "shotchartdetail", "parameters": {"a": 1}, "resultSets": [
        {"name": "Shot_Chart_Detail", "headers": ["A", "B"], "rowSet": [[i, i] for i in range(500)]},
        {"name": "LeagueAverages", "headers": ["Z"], "rowSet": [[i] for i in range(40)]},
    ]}
    out = cap.trim_payload(payload)
    assert set(out) == {"resource", "resultSets"}  # nothing but the result sets travels
    shots, league = out["resultSets"]
    assert shots["headers"] == ["A", "B"] and len(shots["rowSet"]) == 200
    assert len(league["rowSet"]) == 40  # the whole LeagueAverages set is kept
    assert cap.result_set_sizes(out) == {"Shot_Chart_Detail": 200, "LeagueAverages": 40}


def test_trim_limits_players_and_lineups_and_handles_single_result_set():
    players = {"resultSets": [{"name": "LeagueDashPlayerStats", "headers": ["P"], "rowSet": [[i] for i in range(90)]}]}
    lineups = {"resultSets": [{"name": "Lineups", "headers": ["G"], "rowSet": [[i] for i in range(120)]}]}
    assert cap.result_set_sizes(cap.trim_payload(players)) == {"LeagueDashPlayerStats": 30}
    assert cap.result_set_sizes(cap.trim_payload(lineups)) == {"Lineups": 40}
    single = {"resultSet": {"name": "Lineups", "headers": ["G"], "rowSet": [[1], [2]]}}
    assert cap.trim_payload(single) == {"resultSet": {"name": "Lineups", "headers": ["G"], "rowSet": [[1], [2]]}}


def test_eight_units_build_valid_params_with_the_production_builder():
    units = cap.capture_units(2026, "1610612738", "1628369")
    assert [u.filename for u in units] == [
        "team_advanced.json", "team_four_factors.json", "player_advanced.json", "lineups_team.json",
        "onoff_team.json", "shotchart_team.json", "shotchart_player.json", "commonplayerinfo.json"]
    for u in units:
        params = endpoints.build_params(u.endpoint, **u.kwargs)  # raises on a bad shape
        assert all(isinstance(v, str) for v in params.values())
    by_name = {u.filename: endpoints.build_params(u.endpoint, **u.kwargs) for u in units}
    assert by_name["shotchart_team.json"]["PlayerID"] == "0"  # assumption A1 under test
    assert by_name["shotchart_player.json"]["PlayerID"] == "1628369"
    assert by_name["lineups_team.json"]["GroupQuantity"] == "5"
    assert by_name["team_four_factors.json"]["MeasureType"] == "Four Factors"
    assert by_name["team_advanced.json"]["Season"] == "2025-26"


def _fake(calls, fail_on=None, error=None):
    async def fetch(endpoint, params):
        calls.append(endpoint)
        if fail_on is not None and len(calls) == fail_on:
            raise error
        return _payload()
    return fetch


def test_capture_writes_eight_trimmed_files(tmp_path, capsys):
    calls = []
    rc = asyncio.run(cap.run_capture(2026, "1610612738", "1628369", tmp_path, fetch=_fake(calls)))
    assert rc == 0 and len(calls) == 8
    files = sorted(p.name for p in tmp_path.iterdir())
    assert len(files) == 8 and "shotchart_team.json" in files
    saved = json.loads((tmp_path / "team_advanced.json").read_text(encoding="utf-8"))
    assert "secret_header" not in saved and "parameters" not in saved
    assert "Files written:" in capsys.readouterr().out  # the final listing line


def test_capture_stops_on_first_block_and_never_retries(tmp_path, capsys):
    calls = []
    boom = http.StatsNbaBlocked("stats.nba.com blocked the request (HTTP 403): leaguedashteamstats")
    rc = asyncio.run(cap.run_capture(2026, "1610612738", "1628369", tmp_path,
                                     fetch=_fake(calls, fail_on=3, error=boom)))
    assert rc == 2 and len(calls) == 3  # stopped at the failing unit, no further requests
    assert sorted(p.name for p in tmp_path.iterdir()) == ["team_advanced.json", "team_four_factors.json"]
    out = capsys.readouterr().out
    assert "STOP: player_advanced.json" in out and "Do NOT retry in a loop" in out


def test_capture_timeout_is_a_stop_too(tmp_path):
    calls = []
    err = ProviderTransientError("stats.nba.com timeout (possible block): leaguedashteamstats")
    rc = asyncio.run(cap.run_capture(2026, "1610612738", "1628369", tmp_path,
                                     fetch=_fake(calls, fail_on=1, error=err)))
    assert rc == 2 and len(calls) == 1 and list(tmp_path.iterdir()) == []


def test_capture_continues_after_a_400_and_flags_the_empty_team_shot_chart(tmp_path, capsys):
    calls = []
    rc = asyncio.run(cap.run_capture(2026, "1610612738", "1628369", tmp_path,
                                     fetch=_fake(calls, fail_on=6, error=ValueError("rejected (HTTP 400)"))))
    out = capsys.readouterr().out
    assert rc == 1 and len(calls) == 8  # a 4xx is recorded, the run goes on
    assert "Failed units: shotchart_team.json" in out
    assert not (tmp_path / "shotchart_team.json").exists()


def test_capture_flags_assumption_a1_when_team_shots_come_back_empty(tmp_path, capsys):
    async def fetch(endpoint, params):
        if endpoint == "shotchartdetail" and params["PlayerID"] == "0":
            return {"resource": "shotchartdetail", "resultSets": [
                {"name": "Shot_Chart_Detail", "headers": ["GAME_ID"], "rowSet": []}]}
        return _payload()
    asyncio.run(cap.run_capture(2026, "1610612738", "1628369", tmp_path, fetch=fetch))
    assert "assumption A1 is wrong" in capsys.readouterr().out


def test_default_fetch_is_the_production_client_with_retries_off(monkeypatch, tmp_path):
    seen = []

    async def fake_get_json(endpoint, params):
        seen.append((endpoint, params))
        return _payload()

    monkeypatch.setattr(http, "get_json", fake_get_json)
    monkeypatch.setattr(http, "RETRY_DELAYS", (10.0, 30.0))  # restored by monkeypatch afterwards
    rc = asyncio.run(cap.run_capture(2026, "1610612738", "1628369", tmp_path))
    assert rc == 0 and len(seen) == 8
    assert http.RETRY_DELAYS == ()  # first failure stops the run: no retry loop (T-14-36)


def test_main_refuses_to_run_in_ci(monkeypatch, capsys):
    monkeypatch.setenv("CI", "true")
    assert cap.main(["capture", "--season", "2026", "--team", "1610612738", "--player", "1628369"]) == 2
    assert "developer-only" in capsys.readouterr().err


def test_main_rejects_non_numeric_ids(monkeypatch):
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    with pytest.raises(SystemExit):
        cap.main(["capture", "--season", "2026", "--team", "1610612738; rm", "--player", "1"])


def test_script_is_not_collected_by_pytest():
    # Collected files must match test_*.py (the leading underscore avoids that) and the script
    # defines no test functions or Test classes, so even an explicit path collects nothing.
    source = Path(cap.__file__).read_text(encoding="utf-8")
    assert Path(cap.__file__).name.startswith("_")
    assert "def test_" not in source and "class Test" not in source


def test_derived_reference_uses_the_pooled_formulas(pg_session, monkeypatch):
    from src.nba_analytics import derive, rollup, teams

    db = pg_session
    seed_game(db, "g1")
    rollup.rebuild_season(db, SEASON)

    ref = cap.compute_team_reference(db, SEASON)
    nba_home = teams.espn_to_nba("1")
    mine = ref[nba_home]
    # LINE_A / LINE_B golden game (calc v2): game possessions 100.356861, home scored 105, allowed 106.
    assert mine["off_rating"] == pytest.approx(100 * 105 / 100.356861)
    assert mine["def_rating"] == pytest.approx(100 * 106 / 100.356861)
    assert mine["net_rating"] == mine["off_rating"] - mine["def_rating"]
    assert mine["pace"] == pytest.approx(derive.pace(100.356861, 240))
    # team turnover rate is total turnovers per possession: 12 / 100.356861 and the opponent's 14
    assert mine["tov_rate"] == pytest.approx(12 / 100.356861)
    assert mine["opp_tov_rate"] == pytest.approx(14 / 100.356861)
    assert mine["efg_pct"] == pytest.approx(derive.efg_pct(40, 10, 90))
    assert mine["ts_pct"] == pytest.approx(derive.ts_pct(105, 90, 20))
    assert set(ref) == {nba_home, teams.espn_to_nba("2")}

    # in-memory mode (nothing stored in the rollup tables) gives the same numbers
    from sqlalchemy import delete
    from src.nba_analytics.models import NbaTeamGame
    db.execute(delete(NbaTeamGame))
    assert cap.compute_team_reference(db, SEASON) == {}
    assert cap.compute_team_reference(db, SEASON, in_memory=True) == ref

    # Player reference: map one NBA id to a seeded ESPN player; an unlinked id is listed, not guessed.
    from sqlalchemy import select
    from src.models import Player
    espn_id = db.execute(select(Player.espn_id).order_by(Player.id)).scalars().first()
    monkeypatch.setattr("src.nba_analytics.stats_writers.resolve_player_key",
                        lambda _db, nba_id: f"espn:{espn_id}" if str(nba_id) == "9001" else None)
    players = cap.compute_player_reference(db, SEASON, ["9001", "9002"])
    assert players["_unresolved"] == ["9002"]
    got = players["9001"]
    assert got["ts_pct"] == pytest.approx(derive.ts_pct(6, 5, 2))  # seed_game: pts 6, fga 5, fta 2
    assert got["efg_pct"] == pytest.approx(derive.efg_pct(3, 1, 5))
    assert got["tov_rate"] == pytest.approx(derive.tov_rate(1, 5, 2))
    assert got["usage_pct"] is not None and got["ast_rate"] is not None
