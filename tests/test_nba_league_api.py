"""build_league and GET /analytics/nba/league on the throwaway Postgres database (Phase 19, HUB-02/04).

Seeding reuses test_nba_read_team: team t scores 100 + t and allows 90 + 2t per 100 possessions, so
team 30 has the best offense, team 1 the best defense and the best net (10 - t).
"""
from datetime import timedelta

import pytest

from src.nba_analytics.read_team import build_league, default_league_season
from tests._nba_api_helpers import BASE, HDR, all_keys, all_sources, make_env, schema_keys
from tests.test_nba_read_team import TEAM_IDS, full_trio, put_team_values, seed_team_games
from tests.test_nba_leaders import seed as seed_leader
from tests.test_nba_read_windows import NOW, SEASON


def league(db, **kw):
    kw.setdefault("season", SEASON)
    return build_league(db, kw.pop("season"), kw.pop("st", "REG"), kw.pop("window", "season"), now=NOW)


def by_abbr_id(payload):
    return {t["id"]: t for t in payload["teams"]}


def test_thirty_teams_with_ranks_and_net(pg_session):
    db = pg_session
    seed_team_games(db)
    payload = league(db)
    assert payload["sport"] == "nba" and payload["season"] == SEASON and payload["rank_of"] == 30
    assert len(payload["teams"]) == 30
    teams = by_abbr_id(payload)
    assert teams["30"]["off_rank"] == 1 and teams["1"]["off_rank"] == 30
    assert teams["1"]["def_rank"] == 1 and teams["30"]["def_rank"] == 30  # lower DRtg is better
    assert teams["1"]["net"] == pytest.approx(9.0) and teams["1"]["net_rank"] == 1
    assert teams["30"]["net_rank"] == 30
    for t in teams.values():
        assert t["net"] == pytest.approx(t["off_value"] - t["def_value"])
        assert t["games"] == 24 and t["early_sample"] is False
    assert [t["net_rank"] for t in payload["teams"]] == list(range(1, 31))  # sorted by net rank
    assert payload["source"] == "derived" and payload["attribution"]["nba_stats"] is False
    assert [c["key"] for c in payload["leaders"]["categories"]] == ["ppg", "ts_pct", "apg", "rpg"]


def test_net_rank_ties_share_a_rank(pg_session):
    db = pg_session
    seed_team_games(db, pts_of=lambda t: 140 if t in (1, 2) else 100 + t, opp_of=lambda t: 100)
    teams = by_abbr_id(league(db))
    assert teams["1"]["net_rank"] == 1 and teams["2"]["net_rank"] == 1
    assert teams["30"]["net_rank"] == 3  # rank 2 is skipped


def test_l5_differs_from_season_and_is_derived(pg_session):
    db = pg_session
    seed_team_games(db, late_bonus={"1": 40})
    full_trio(db)
    season = by_abbr_id(league(db))
    l5 = league(db, window="l5")
    assert season["1"]["source"] == "nba_stats"
    assert l5["source"] == "derived" and {t["source"] for t in l5["teams"]} == {"derived"}
    assert by_abbr_id(l5)["1"]["off_value"] == pytest.approx(141.0)
    assert by_abbr_id(l5)["1"]["games"] == 5
    assert season["1"]["off_value"] != by_abbr_id(l5)["1"]["off_value"]
    assert [w["id"] for w in l5["windows"]] == ["l5", "l10", "season"]


def test_same_source_rule(pg_session):
    db = pg_session
    seed_team_games(db)
    full_trio(db)
    assert {t["source"] for t in league(db)["teams"]} == {"nba_stats"}
    assert league(db)["attribution"]["nba_stats"] is True


def test_29_teams_or_stale_use_derived_for_every_team(pg_session):
    db = pg_session
    seed_team_games(db)
    full_trio(db, off_count=29)
    assert {t["source"] for t in league(db)["teams"]} == {"derived"}


def test_stale_nba_stats_use_derived(pg_session):
    db = pg_session
    seed_team_games(db)
    full_trio(db, fetched_at=NOW - timedelta(days=30))
    payload = league(db)
    assert {t["source"] for t in payload["teams"]} == {"derived"}


def test_early_sample_and_missing_team(pg_session):
    db = pg_session
    seed_team_games(db, games=2, teams=range(1, 30))  # team 30 has no games at all
    payload = league(db)
    teams = by_abbr_id(payload)
    assert teams["1"]["early_sample"] is True and teams["1"]["games"] == 2
    assert teams["30"]["usable"] is False and teams["30"]["net"] is None and teams["30"]["net_rank"] is None
    assert teams["30"]["games"] is None and teams["30"]["early_sample"] is False
    assert payload["rank_of"] == 29
    assert payload["teams"][-1]["id"] == "30"  # unranked last


def test_default_season_prefers_full_season(pg_session):
    db = pg_session
    seed_team_games(db, season=2025)
    seed_team_games(db, season=2026, games=3)
    assert default_league_season(db, "REG") == 2025  # 2026 has fewer than the minimum games
    assert league(db, season=None)["season"] == 2025
    assert league(db, season=2026)["season"] == 2026


def test_default_season_falls_back_to_latest_with_games(pg_session):
    db = pg_session
    seed_team_games(db, games=3)
    assert default_league_season(db, "REG") == SEASON


def test_no_games_returns_empty(pg_session):
    payload = league(pg_session, season=None)
    assert payload["season"] is None and payload["teams"] == []
    payload = league(pg_session, season=2024)
    assert payload["teams"] == [] and payload["rank_of"] == 0


def test_invalid_window_raises(pg_session):
    with pytest.raises(ValueError):
        build_league(pg_session, SEASON, "REG", "bogus")


def test_route_headers_and_validation(pg_session, monkeypatch):
    db = pg_session
    seed_team_games(db)
    client, _ = make_env(monkeypatch, db)
    r = client.get(f"{BASE}/league", headers=HDR)
    assert r.status_code == 200
    assert r.headers["Cache-Control"] == "public, max-age=300"
    body = r.json()
    assert len(body["teams"]) == 30 and body["season"] == SEASON
    assert set(TEAM_IDS) == {t["id"] for t in body["teams"]}
    assert client.get(f"{BASE}/league?window=bogus", headers=HDR).status_code == 422
    assert client.get(f"{BASE}/league?season=1900", headers=HDR).status_code == 422
    assert client.get(f"{BASE}/league?window=L5&season_type=reg", headers=HDR).status_code == 200


def test_route_includes_leaders_with_floor_text(pg_session, monkeypatch):
    db = pg_session
    seed_team_games(db)
    for espn in range(1, 8):
        seed_leader(db, espn, pts=10 + espn)
    client, _ = make_env(monkeypatch, db)
    body = client.get(f"{BASE}/league", headers=HDR).json()
    leaders = body["leaders"]
    assert leaders["floor_text"] == "Minimum 500 minutes played. Ranks are among qualifying players."
    assert [c["key"] for c in leaders["categories"]] == ["ppg", "ts_pct", "apg", "rpg"]
    ppg = leaders["categories"][0]
    assert len(ppg["rows"]) == 5 and ppg["rank_of"] == 7 and ppg["rows"][0]["rank"] == 1
    assert all(len(c["rows"]) <= 5 for c in leaders["categories"])


def test_leaders_are_season_wide_for_l5(pg_session):
    db = pg_session
    seed_team_games(db)
    for espn in range(1, 4):
        seed_leader(db, espn, pts=10 + espn)
    assert league(db, window="l5")["leaders"] == league(db)["leaders"]


def test_leaders_empty_without_player_data(pg_session):
    db = pg_session
    seed_team_games(db)
    leaders = league(db)["leaders"]
    assert len(leaders["categories"]) == 4 and all(c["rows"] == [] for c in leaders["categories"])
    empty = league(db, season=2024)
    assert empty["leaders"] is None and empty["teams"] == []


def test_no_restricted_sources_or_extra_keys(pg_session, monkeypatch):
    db = pg_session
    seed_team_games(db)
    put_team_values(db, "team_off_rating", {t: 987.654 for t in TEAM_IDS}, source="sportradar")
    seed_leader(db, 1)
    client, _ = make_env(monkeypatch, db)
    text = client.get(f"{BASE}/league", headers=HDR).text
    assert "sportradar" not in text and "987.654" not in text
    body = client.get(f"{BASE}/league", headers=HDR).json()
    assert all_sources(body) <= {"nba_stats", "derived"}
    assert all_keys(body) <= schema_keys()
