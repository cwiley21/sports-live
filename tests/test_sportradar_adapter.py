"""Offline tests for the Sportradar adapter (fixture transport, fake key)."""
import asyncio

import pytest

from src.providers import capabilities, registry
from src.providers.base import CapabilityUnavailable, NoopRequestContext
from src.providers.sportradar import http, teams
from src.providers.sportradar.adapter import RestartImport, SportradarAdapter, parse_partition
from tests.sportradar_fixture_provider import build_hierarchy, install_sportradar_fixtures, team_uuid

KEY = "FAKE-SECRET-0123456789abcdef"
CTX = NoopRequestContext()


def run(coro):
    return asyncio.run(coro)


def fetch(partition, cursor):
    return run(SportradarAdapter().fetch_analytics("nba", partition_key=partition, cursor=cursor,
                                                    request_context=CTX))


def drain(partition, start=None, limit=None):
    """Run units from a start cursor; returns (rows, cursor, done)."""
    cursor, rows, done, n = start or {}, [], False, 0
    while not done and (limit is None or n < limit):
        batch = fetch(partition, cursor)
        rows.extend(batch.rows)
        cursor, done, n = batch.next_cursor, batch.done, n + 1
    return rows, cursor, done


@pytest.fixture
def fx(monkeypatch):
    return install_sportradar_fixtures(monkeypatch, key=KEY)


def test_reference_all_teams_31_requests(fx):
    rows, cursor, done = drain("reference:all")
    assert done and len(fx.calls) == 31
    assert fx.calls[0]["path"].endswith("/league/hierarchy.json")
    assert sum(r["kind"] == "team" for r in rows) == 30
    assert sum(r["kind"] == "roster" for r in rows) == 30
    assert cursor["team_index"] == 30 and len(cursor["teams"]) == 30


def test_cursor_progression_and_done_only_last(fx):
    first = fetch("reference:all", {})
    assert first.done is False and first.next_cursor["team_index"] == 0
    assert first.next_cursor["teams"][0] == team_uuid(list(teams.NBA_TEAMS)[0])
    cursor, flags = first.next_cursor, []
    for n in range(30):
        batch = fetch("reference:all", cursor)
        assert len(batch.rows) == 1 and batch.next_cursor["team_index"] == n + 1
        flags.append(batch.done)
        cursor = batch.next_cursor
    assert flags == [False] * 29 + [True]
    assert fx.calls[1]["path"].endswith(f"/teams/{first.next_cursor['teams'][0]}/profile.json")


def test_crash_resume_equivalent_to_clean_run(fx):
    clean, _, _ = drain("reference:all")
    assert len(fx.calls) == 31
    part, cursor, _ = drain("reference:all", limit=13)
    before = len(fx.calls)
    rest, _, done = drain("reference:all", start=cursor)  # a fresh run from the saved cursor
    assert done and part + rest == clean
    assert len(fx.calls) - before == 31 - 13


def test_season_partition_paths(fx):
    rows, _, done = drain("season:2026:REG", limit=3)
    first_team = team_uuid(list(teams.NBA_TEAMS)[0])
    assert fx.calls[1]["path"].endswith(f"/seasons/2026/REG/teams/{first_team}/statistics.json")
    assert rows[-1]["kind"] == "team_stats" and not done


def test_check_all_dated_path(fx):
    batch = fetch("check:all", {"date": "2026-11-11"})
    assert batch.done and len(fx.calls) == 1
    assert fx.calls[0]["path"].endswith("/games/2026/11/11/schedule.json")
    assert [r["kind"] for r in batch.rows] == ["game"] * 3


@pytest.mark.parametrize("cursor", [None, {}, {"date": "2026-13-45"}, {"date": "11/11/2026"}, {"date": 5}])
def test_check_bad_date(fx, cursor):
    with pytest.raises(ValueError):
        fetch("check:all", cursor)
    assert fx.calls == []


@pytest.mark.parametrize("key", ["game:abc", "season:2026:reg", "season:2026:XXX", "season:2012:REG",
                                 "season:2999:REG", "reference:../x", "season:2026:REG/../", None, "",
                                 "reference:all:x"])
def test_bad_partition(fx, key):
    with pytest.raises(ValueError):
        parse_partition(key)
    with pytest.raises(ValueError):
        fetch(key, {})
    assert fx.calls == []


def test_tampered_cursor(fx):
    good = team_uuid("1610612737")
    for bad in ({"teams": [f"../{good}"], "team_index": 0}, {"teams": [good], "team_index": 1},
                {"teams": [good], "team_index": -1}, {"teams": [good], "team_index": True},
                {"teams": "x", "team_index": 0}, {"teams": [], "team_index": 0}, {"teams": [good]}):
        with pytest.raises(RestartImport) as exc:
            fetch("reference:all", bad)
        assert exc.value.reset_cursor is True and isinstance(exc.value, ValueError)
    assert fx.calls == []


def test_unknown_alias_fails_before_profiles(monkeypatch):
    payload = build_hierarchy()
    payload["conferences"][0]["divisions"][0]["teams"][0]["alias"] = "ZZZ"
    fx = install_sportradar_fixtures(monkeypatch, responses={"hierarchy.json": (200, payload)})
    with pytest.raises(teams.UnknownTeamCode):
        fetch("reference:all", {})
    assert len(fx.calls) == 1


def test_key_only_in_x_api_key_header(fx):
    fetch("reference:all", {})
    for call in fx.calls:
        assert call["headers"]["x-api-key"] == KEY
        assert KEY not in call["path"]
        assert all(KEY not in v for k, v in call["headers"].items() if k != "x-api-key")


def test_other_sport_rejected(fx):
    with pytest.raises(ValueError):
        run(SportradarAdapter().fetch_analytics("nfl", partition_key="reference:all", cursor={},
                                                request_context=CTX))
    assert fx.calls == []


@pytest.fixture
def loaded():
    registry.restore_state({"specs": {}, "aliases": {}, "loaded": False})
    registry.ensure_loaded()


async def _noreserve(provider, cost):
    return None


def test_403_surfaces_auth_error_not_unavailable(monkeypatch, loaded):
    install_sportradar_fixtures(monkeypatch, key=KEY, responses={"hierarchy.json": (403, "<html>no</html>")})
    with pytest.raises(http.SportradarAuthError):
        run(capabilities.execute_capability("nba", "analytics", reserve_budget=_noreserve,
                                            partition_key="reference:all", cursor={}))


def test_429_throttle_is_unavailable_without_key_in_causes(monkeypatch, loaded):
    install_sportradar_fixtures(monkeypatch, key=KEY,
                                responses={"hierarchy.json": (429, {"message": "slow down"})})
    with pytest.raises(CapabilityUnavailable) as exc:
        run(capabilities.execute_capability("nba", "analytics", reserve_budget=_noreserve,
                                            partition_key="reference:all", cursor={}))
    assert exc.value.causes and all(KEY not in c for c in exc.value.causes)
    assert KEY not in str(exc.value)


def _stats_404(monkeypatch, stype, refs):
    responses = {f"/{stype}/teams/{team_uuid(r)}/statistics.json": (404, {"message": "not found"})
                 for r in refs}
    return install_sportradar_fixtures(monkeypatch, key=KEY, responses=responses)


def test_pst_404_skips_team_and_advances(monkeypatch):
    """WR-01: non-playoff teams have no PST statistics; skip them instead of failing the import."""
    refs = list(teams.NBA_TEAMS)
    fx = _stats_404(monkeypatch, "PST", refs[:12])
    rows, cursor, done = drain("season:2025:PST")
    assert done and cursor["team_index"] == 30 and len(fx.calls) == 31
    assert sum(r["kind"] == "team_missing" for r in rows) == 12
    assert sum(r["kind"] == "team_stats" for r in rows) == 18
    missing = {r["team"]["uuid"] for r in rows if r["kind"] == "team_missing"}
    assert missing == {team_uuid(r) for r in refs[:12]}


def test_reg_404_still_fails(monkeypatch):
    _stats_404(monkeypatch, "REG", list(teams.NBA_TEAMS)[:1])
    first = fetch("season:2026:REG", {})
    with pytest.raises(http.SportradarNotFound):
        fetch("season:2026:REG", first.next_cursor)
    assert issubclass(http.SportradarNotFound, ValueError)


def test_reference_404_still_fails(monkeypatch):
    ref = list(teams.NBA_TEAMS)[0]
    install_sportradar_fixtures(monkeypatch, key=KEY,
                                responses={f"/teams/{team_uuid(ref)}/profile.json": (404, {"message": "x"})})
    first = fetch("reference:all", {})
    with pytest.raises(ValueError):
        fetch("reference:all", first.next_cursor)
