"""Shared NBA read helpers (src/nba_analytics/read_common.py) on the throwaway Postgres database.

Nothing here commits: the pg_session fixture rolls back, so each test starts clean.
"""
from datetime import datetime, timedelta

import pytest

from src.analytics import store
from src.config.settings import settings
from src.models import Player, ProviderHealth
from src.nba_analytics import derive, read_common as rc
from src.nba_analytics.models import NbaPlayerGame, NbaTeamGame

NOW = datetime(2026, 11, 17, 12, 0, 0)
SEASON = 2026


# ------------------------------------------------------------------ seeding helpers (shared with test_nba_read_player)

def add_player(db, espn_id, name=None, position="PG", team="1"):
    player = Player(espn_id=str(espn_id), sport="nba", name=name or f"Player {espn_id}",
                    position_abbr=position, current_team_id=team)
    db.add(player)
    db.flush()
    return player


def add_game(db, player, game_id, *, date, minutes=30.0, season=SEASON, season_type=2, team="1",
             pts=20, fga=14, fgm=7, fg3m=2, fta=5, ftm=4, ast=4, tov=2,
             team_min=240, team_fga=90, team_fgm=40, team_fta=25, team_tov=12):
    row = NbaPlayerGame(
        game_id=game_id, player_id=player.id, team_id=team, season=season, season_type=season_type,
        game_date=date, minutes=minutes, pts=pts, fga=fga, fgm=fgm, fg3m=fg3m, fta=fta, ftm=ftm,
        ast=ast, tov=tov, team_min=team_min, team_fga=team_fga, team_fgm=team_fgm, team_fta=team_fta,
        team_tov=team_tov, calc_version=derive.CALC_VERSION)
    db.add(row)
    db.flush()
    return row


def add_team_game(db, team_id, game_id, *, date, season=SEASON, season_type=2, opp="2"):
    row = NbaTeamGame(game_id=game_id, team_id=str(team_id), opp_team_id=str(opp), season=season,
                      season_type=season_type, game_date=date, calc_version=derive.CALC_VERSION)
    db.add(row)
    return row


def put_value(db, metric, source, espn_id, value, minutes, *, period=str(SEASON), fetched_at=NOW,
              calc_version=None, entity_type="player"):
    result = store.write_value(db, store.AnalyticsValueIn(
        metric_key=metric, source_key=source, sport="nba", entity_type=entity_type,
        entity_key=f"espn:{espn_id}", scope="season", period_key=period, value_num=value,
        sample_size=None if minutes is None else int(minutes), fetched_at=fetched_at,
        available_at=fetched_at), calc_version=calc_version)
    db.flush()
    return result


# ------------------------------------------------------------------ pure helpers

def test_floors_and_windows():
    assert rc.floor_for("season") == 500
    assert rc.floor_for("l10") == 200
    assert rc.floor_for("l5") == 100
    assert rc.last_n_for("season") is None and rc.last_n_for("l10") == 10 and rc.last_n_for("l5") == 5
    with pytest.raises(ValueError):
        rc.floor_for("l7")
    assert rc.season_type_ints("both") == (2, 3) and rc.season_type_ints("POST") == (3,)
    assert rc.period_key(2026, "REG") == "2026" and rc.period_key(2026, "POST") == "2026:PST"
    assert rc.period_key(2026, "BOTH") is None


def test_position_group_and_words():
    for abbr in ("PG", "SG", "G", " sg "):
        assert rc.position_group(abbr) == "guards"
    for abbr in ("SF", "PF", "F"):
        assert rc.position_group(abbr) == "forwards"
    assert rc.position_group("C") == "centers"
    for abbr in ("NA", None, "", "XX"):
        assert rc.position_group(abbr) is None
    assert rc.cohort_word("guards") == "guard" and rc.cohort_word("guards", plural=True) == "guards"
    assert rc.cohort_word("forwards") == "forward" and rc.cohort_word("centers", plural=True) == "centers"
    assert rc.cohort_word(None) == "player"


def test_season_label_text():
    assert rc.season_label_text(2026) == "2025-26"
    assert rc.season_label_text(2017) == "2016-17"
    assert rc.season_label_text(2000) == "1999-00"


def test_window_labels_use_real_counts():
    labels = rc.window_labels(3, requested="l5")
    assert [x["id"] for x in labels] == ["l5", "season"]  # L10 would repeat the same three games
    assert labels[0]["text"] == "Last 3 games" and labels[0]["selected"] is True
    assert rc.window_labels(0, requested="season") == []


# ------------------------------------------------------------------ source guard

def test_source_guard(pg_session):
    db = pg_session
    add_player(db, "101")
    rows = [{"source": "nba_stats", "v": 1}, {"source": "derived", "v": 2},
            {"source": "sportradar", "v": 3}, {"source": None, "v": 4}, {"v": 5}]
    assert [r["v"] for r in rc.guard_rows(rows)] == [1, 2]
    assert rc.ALLOWED_SOURCES == frozenset({"nba_stats", "derived"})

    put_value(db, "ts_pct", "nba_stats", "101", 0.6, 900)
    put_value(db, "ts_pct", "sportradar", "101", 0.9, 900)
    got = rc.latest_values(db, ["ts_pct"], "nba_stats", "2026", "player")
    assert [(r["entity_id"], r["value"], r["source"]) for r in got] == [("101", 0.6, "nba_stats")]
    with pytest.raises(ValueError):
        rc.latest_values(db, ["ts_pct"], "sportradar", "2026", "player")
    with pytest.raises(ValueError):
        rc.metric_status(db, "ts_pct", "sportradar", "2026")


def test_latest_values_takes_newest_series_and_attaches_position(pg_session):
    db = pg_session
    add_player(db, "101", position="C")
    put_value(db, "ts_pct", "derived", "101", 0.50, 800, calc_version=1)
    put_value(db, "ts_pct", "derived", "101", 0.55, 800, calc_version=2)
    put_value(db, "ts_pct", "derived", "101", 0.56, 810, calc_version=2)  # correction: version 2 of calc 2
    put_value(db, "efg_pct", "derived", "101", 0.52, 810, calc_version=2)
    got = {r["metric_key"]: r for r in rc.latest_values(db, ["ts_pct", "efg_pct"], "derived", "2026", "player")}
    assert got["ts_pct"]["value"] == 0.56 and got["ts_pct"]["calc_version"] == 2 and got["ts_pct"]["version"] == 2
    assert got["efg_pct"]["position_abbr"] == "C"
    assert rc.latest_values(db, ["ts_pct"], "derived", "2025", "player") == []
    only = rc.latest_values(db, ["ts_pct"], "derived", "2026", "player", entity_keys=["espn:999"])
    assert only == []


def test_latest_values_volume_floor_keeps_the_subject(pg_session):
    db = pg_session
    for espn, minutes in (("101", 900), ("102", 499), ("103", 100)):
        add_player(db, espn)
        put_value(db, "ts_pct", "nba_stats", espn, 0.5, minutes)
    got = rc.latest_values(db, ["ts_pct"], "nba_stats", "2026", "player", min_sample=500,
                           always_entity_keys=["espn:103"])
    assert sorted(r["entity_id"] for r in got) == ["101", "103"]  # 102 is below the floor and not the subject


# ------------------------------------------------------------------ seasons

def test_default_season(pg_session):
    db = pg_session
    assert rc.default_team_season(db, "1") is None  # no data
    assert settings.nba_default_season_min_games == 20
    day = datetime(2025, 1, 1)
    for i in range(25):
        add_team_game(db, "1", 1000 + i, date=day + timedelta(days=i), season=2025)
    for i in range(4):
        add_team_game(db, "1", 2000 + i, date=day + timedelta(days=300 + i), season=2026)
    db.flush()
    assert rc.default_team_season(db, "1") == 2025  # only 4 games in the newest season
    for i in range(4, 19):  # 19 regular-season games: still short of 20
        add_team_game(db, "1", 2000 + i, date=day + timedelta(days=300 + i), season=2026)
    for i in range(5):  # postseason rows never count toward the regular-season threshold
        add_team_game(db, "1", 3000 + i, date=day + timedelta(days=400 + i), season=2026, season_type=3)
    db.flush()
    assert rc.default_team_season(db, "1") == 2025
    add_team_game(db, "1", 2019, date=day + timedelta(days=330), season=2026)
    db.flush()
    assert rc.default_team_season(db, "1") == 2026
    assert rc.default_team_season(db, "2") is None  # another team with no games


def test_season_options(pg_session):
    db = pg_session
    assert rc.season_options(db) == []
    player = add_player(db, "101")
    add_game(db, player, 1, date=datetime(2025, 11, 1))
    options = rc.season_options(db)
    assert options[0] == 2026 and options[-1] == settings.nba_first_season == 2017
    assert options == list(range(2026, 2016, -1))


# ------------------------------------------------------------------ pooled last-N

def test_last_n_pool_orders_by_date_then_game_id_and_skips_zero_minutes(pg_session):
    db = pg_session
    a = add_player(db, "101")
    b = add_player(db, "102")
    day = datetime(2025, 12, 1)
    # seven games for A; games 6 and 7 share a date, so game_id breaks the tie
    for i in range(1, 6):
        add_game(db, a, i, date=day + timedelta(days=i), pts=10 * i, minutes=30)
    add_game(db, a, 6, date=day + timedelta(days=10), pts=100, minutes=30)
    add_game(db, a, 7, date=day + timedelta(days=10), pts=1000, minutes=30)
    # a zero-minute row on the newest date must never count as a "last game"
    add_game(db, a, 8, date=day + timedelta(days=20), pts=5, minutes=0)
    # B played only three games
    for i in range(1, 4):
        add_game(db, b, i, date=day + timedelta(days=i), pts=7, minutes=20)

    types = rc.season_type_ints("REG")
    l5 = {r["player_id"]: r for r in rc.pooled_player_stats(db, SEASON, types, last_n=5)}
    # newest five of A: games 7, 6, 5, 4, 3 -> 1000 + 100 + 50 + 40 + 30
    assert l5[a.id]["games"] == 5 and l5[a.id]["pts"] == 1220 and l5[a.id]["minutes"] == 150
    assert l5[b.id]["games"] == 3 and l5[b.id]["pts"] == 21  # real count, not 5

    season = {r["player_id"]: r for r in rc.pooled_player_stats(db, SEASON, types)}
    assert season[a.id]["games"] == 7 and season[a.id]["pts"] == 10 * 15 + 1100  # zero-minute row excluded

    floor_cut = rc.pooled_player_stats(db, SEASON, types, last_n=5, min_minutes=100)
    assert [r["player_id"] for r in floor_cut] == [a.id]  # B has 60 minutes
    kept = rc.pooled_player_stats(db, SEASON, types, last_n=5, min_minutes=100, include_ids=[b.id])
    assert {r["player_id"] for r in kept} == {a.id, b.id}  # the subject is kept below the floor
    assert rc.pooled_player_stats(db, SEASON, (3,)) == []  # no postseason rows
    assert rc.pooled_player_stats(db, SEASON - 1, types) == []


def test_pooled_usage_and_assist_parts_match_derive(pg_session):
    db = pg_session
    a = add_player(db, "101")
    lines = [
        dict(minutes=34, fga=18, fta=6, tov=3, fgm=8, ast=7, team_fga=95, team_fta=22, team_tov=13, team_fgm=41, team_min=240),
        dict(minutes=27, fga=9, fta=2, tov=1, fgm=4, ast=3, team_fga=88, team_fta=30, team_tov=9, team_fgm=37, team_min=265),
    ]
    for i, line in enumerate(lines, start=1):
        add_game(db, a, i, date=datetime(2025, 11, i), pts=20, **line)
    row = rc.pooled_player_stats(db, SEASON, (2,))[0]
    usage = derive.pooled_ratio([derive.usage_parts(
        l["fga"], l["fta"], l["tov"], l["minutes"], l["team_min"], l["team_fga"], l["team_fta"], l["team_tov"])
        for l in lines])
    ast = derive.pooled_ratio([derive.ast_rate_parts(l["ast"], l["minutes"], l["team_min"], l["team_fgm"], l["fgm"])
                               for l in lines])
    assert row["usage_num"] / row["usage_den"] == pytest.approx(usage)
    assert row["ast_num"] / row["ast_den"] == pytest.approx(ast)
    assert row["calc_version"] == derive.CALC_VERSION


def test_pooled_team_stats_last_n(pg_session):
    db = pg_session
    for i in range(1, 8):
        row = add_team_game(db, "1", i, date=datetime(2025, 11, i))
        row.pts, row.opp_pts, row.poss_game, row.team_min = 100 + i, 90, 98.0, 240
    add_team_game(db, "999", 50, date=datetime(2025, 11, 1))  # not a current team
    db.flush()
    types = (2,)
    l5 = rc.pooled_team_stats(db, SEASON, types, last_n=5)
    assert [r["team_id"] for r in l5] == ["1"]
    assert l5[0]["games"] == 5 and l5[0]["pts"] == sum(100 + i for i in (3, 4, 5, 6, 7))
    assert l5[0]["poss_game"] == 5 * 98.0
    assert rc.pooled_team_stats(db, SEASON, types)[0]["games"] == 7


# ------------------------------------------------------------------ metric status

def test_metric_status(pg_session):
    db = pg_session
    assert rc.metric_status(db, "ts_pct", "nba_stats", "2026", NOW) == "missing"
    put_value(db, "ts_pct", "nba_stats", "101", 0.6, 900, fetched_at=NOW - timedelta(days=2))
    assert rc.metric_status(db, "ts_pct", "nba_stats", "2026", NOW) == "usable"
    assert rc.metric_status(db, "ts_pct", "nba_stats", "2025", NOW) == "missing"  # other period
    # nba_stats binding goes stale after 10 days
    assert rc.metric_status(db, "ts_pct", "nba_stats", "2026", NOW + timedelta(days=8)) == "usable"
    assert rc.metric_status(db, "ts_pct", "nba_stats", "2026", NOW + timedelta(days=8, hours=1)) == "stale"
    # derived binding goes stale after 4 days
    put_value(db, "ts_pct", "derived", "101", 0.58, 900, fetched_at=NOW)
    assert rc.metric_status(db, "ts_pct", "derived", "2026", NOW + timedelta(days=4)) == "usable"
    assert rc.metric_status(db, "ts_pct", "derived", "2026", NOW + timedelta(days=4, seconds=1)) == "stale"

    # a recorded failure newer than the last success marks a metric with NO fresh value as failed ...
    db.add(ProviderHealth(provider="nba_stats", job_type="nba_stats_check",
                          last_success_at=NOW - timedelta(days=30), last_failure_at=NOW - timedelta(hours=1),
                          consecutive_failures=2))
    db.flush()
    later = NOW + timedelta(days=20)
    assert rc.metric_status(db, "ts_pct", "nba_stats", "2026", later) == "failed"
    assert rc.metric_status(db, "efg_pct", "nba_stats", "2026", later) == "failed"  # no rows, failure recorded
    # ... but never hides a fresh value
    assert rc.metric_status(db, "ts_pct", "nba_stats", "2026", NOW) == "usable"
    # the derived source has no provider health, so it is stale rather than failed
    assert rc.metric_status(db, "ts_pct", "derived", "2026", later) == "stale"

