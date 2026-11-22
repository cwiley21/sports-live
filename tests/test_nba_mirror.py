"""mirror_season: derived season values into analytics_values, on the throwaway Postgres database.

Nothing here commits: the pg_session fixture rolls back, so each test starts clean.
"""
from datetime import datetime

import pytest
from sqlalchemy import func, select, update

from src.models import AnalyticsValue, Player, PlayerGameStat
from src.nba_analytics import derive, mirror, rollup
from src.nba_analytics.models import NbaPlayerGame, NbaTeamGame
from tests.test_nba_rollup import LINE_A, LINE_B, SEASON, seed_game

NOW = datetime(2026, 11, 17, 12, 0, 0)
TEAM_KEYS = {"team_off_rating", "team_def_rating", "team_net_rating", "pace", "team_efg_pct",
             "team_tov_rate", "team_opp_efg_pct", "team_opp_tov_rate"}
PLAYER_KEYS = {"ts_pct", "efg_pct", "usage_pct", "ast_rate", "tov_rate"}

# Second game: different totals, so a pooled season value differs from the mean of game values.
LINE_C = dict(fga=100, fgm=45, fg3m=8, fta=30, ftm=22, tov=9, team_tov=1, oreb=12, dreb=34, pts=120)
LINE_D = dict(fga=80, fgm=33, fg3m=9, fta=10, ftm=8, tov=16, team_tov=0, oreb=6, dreb=40, pts=83)


def _values(db, entity_type=None, metric_key=None):
    stmt = select(AnalyticsValue).where(AnalyticsValue.source_key == "derived")
    if entity_type:
        stmt = stmt.where(AnalyticsValue.entity_type == entity_type)
    if metric_key:
        stmt = stmt.where(AnalyticsValue.metric_key == metric_key)
    return list(db.execute(stmt.order_by(AnalyticsValue.entity_key, AnalyticsValue.version)).scalars())


def _by_entity(db, metric_key, entity_type):
    return {r.entity_key: r for r in _values(db, entity_type, metric_key)}


def _two_games(db):
    """Teams 1 and 2 play twice; every player appears in both games (second game is heavier)."""
    g1 = seed_game(db, "g1")
    g2 = seed_game(db, "g2", line_home=LINE_C, line_away=LINE_D)
    for team in ("1", "2"):
        first = db.execute(select(PlayerGameStat.player_id).where(
            PlayerGameStat.game_id == g1.id, PlayerGameStat.team_id == team)
            .order_by(PlayerGameStat.id)).scalars().all()
        second = db.execute(select(PlayerGameStat).where(
            PlayerGameStat.game_id == g2.id, PlayerGameStat.team_id == team)
            .order_by(PlayerGameStat.id)).scalars().all()
        for keep, row in zip(first, second):
            row.player_id = keep
            row.pts, row.fga, row.fgm, row.fg3m, row.fta, row.ftm = 30, 20, 10, 3, 10, 7
            row.ast, row.tov = 6, 3
    db.flush()
    rollup.rebuild_season(db, SEASON)
    return g1, g2


def test_team_values_are_pooled_and_net_equals_off_minus_def(pg_session):
    db = pg_session
    g1, g2 = _two_games(db)
    counts = mirror.mirror_season(db, SEASON, "REG", NOW, None)
    assert counts["skipped_unknown_player"] == 0

    rows = list(db.execute(select(NbaTeamGame)).scalars())
    for team in ("1", "2"):
        mine = [r for r in rows if r.team_id == team]
        pts, opp_pts = sum(r.pts for r in mine), sum(r.opp_pts for r in mine)
        poss = sum(r.poss_game for r in mine)
        off = _by_entity(db, "team_off_rating", "team")[f"espn:{team}"]
        dfn = _by_entity(db, "team_def_rating", "team")[f"espn:{team}"]
        net = _by_entity(db, "team_net_rating", "team")[f"espn:{team}"]
        assert off.value_num == pytest.approx(100 * pts / poss)
        assert dfn.value_num == pytest.approx(100 * opp_pts / poss)
        assert net.value_num == off.value_num - dfn.value_num  # exactly, not approximately
        assert off.sample_size == round(poss) == net.sample_size
        # pooled is not the mean of the two single-game ratings
        mean_of_games = sum(100 * r.pts / r.poss_game for r in mine) / len(mine)
        assert off.value_num != pytest.approx(mean_of_games)

    pace = _by_entity(db, "pace", "team")["espn:1"]
    poss1 = sum(r.poss_game for r in rows if r.team_id == "1")
    assert pace.value_num == pytest.approx(48 * poss1 / (480 / 5))  # two regulation games


def test_all_team_metrics_are_written_with_labels_and_fractions(pg_session):
    db = pg_session
    _two_games(db)
    mirror.mirror_season(db, SEASON, "REG", NOW, 7)
    team_rows = _values(db, "team")
    assert {r.metric_key for r in team_rows} == TEAM_KEYS
    assert len(team_rows) == 2 * len(TEAM_KEYS)
    for r in team_rows:
        assert r.source_key == "derived" and r.calc_version == derive.CALC_VERSION == 2
        assert r.scope == "season" and r.period_key == str(SEASON) and r.sport == "nba"
        assert r.source_ref == f"derived:nba_rollup:v2:{SEASON}:REG"
        assert r.job_id == 7 and r.available_at == NOW and r.source_as_of == datetime(2025, 11, 1)
    # percentages are fractions
    efg = _by_entity(db, "team_efg_pct", "team")["espn:1"].value_num
    assert efg == pytest.approx((40 + 0.5 * 10 + 45 + 0.5 * 8) / (90 + 100))
    # team turnover rate = pooled total turnovers / pooled possessions (calc v2, official TM_TOV_PCT)
    mine = [r for r in db.execute(select(NbaTeamGame)).scalars() if r.team_id == "1"]
    tov = _by_entity(db, "team_tov_rate", "team")["espn:1"].value_num
    assert tov == pytest.approx(sum(r.tov for r in mine) / sum(r.poss_game for r in mine))
    assert sum(r.tov for r in mine) == 12 + 9  # official totals (typed counts are 11 and 8)
    assert 0 < tov < 1
    opp_tov = _by_entity(db, "team_opp_tov_rate", "team")["espn:1"].value_num
    assert opp_tov == pytest.approx(sum(r.opp_tov for r in mine) / sum(r.poss_game for r in mine))
    assert sum(r.opp_tov for r in mine) == 14 + 16
    opp_efg = _by_entity(db, "team_opp_efg_pct", "team")["espn:1"].value_num
    assert opp_efg == pytest.approx((38 + 0.5 * 12 + 33 + 0.5 * 9) / (85 + 80))


def test_player_values_are_pooled_and_usage_is_a_fraction(pg_session):
    db = pg_session
    _two_games(db)
    counts = mirror.mirror_season(db, SEASON, "REG", NOW, None)
    assert counts["skipped_zero"] == 0

    players = _values(db, "player")
    assert {r.metric_key for r in players} == PLAYER_KEYS
    assert len(players) == 10 * len(PLAYER_KEYS)  # ten players, five metrics each
    assert all(r.source_key == "derived" and r.calc_version == 2 for r in players)

    usage = [r.value_num for r in players if r.metric_key == "usage_pct"]
    assert usage and all(0 < v < 1.0 for v in usage)  # a fraction, 0.27 not 27

    # one home player: game 1 line (6 pts, 5 FGA, 2 FTA) + game 2 line (30 pts, 20 FGA, 10 FTA)
    home_ids = db.execute(select(Player.espn_id).join(
        NbaPlayerGame, NbaPlayerGame.player_id == Player.id).where(NbaPlayerGame.team_id == "1")).scalars().all()
    key = f"espn:{sorted(set(home_ids))[0]}"
    ts = _by_entity(db, "ts_pct", "player")[key]
    pooled = (6 + 30) / (2 * ((5 + 20) + 0.44 * (2 + 10)))
    per_game_mean = (6 / (2 * (5 + 0.44 * 2)) + 30 / (2 * (20 + 0.44 * 10))) / 2
    assert ts.value_num == pytest.approx(pooled)
    assert ts.value_num != pytest.approx(per_game_mean)
    assert ts.sample_size == 96  # total minutes, two games of 48
    efg = _by_entity(db, "efg_pct", "player")[key]
    assert efg.value_num == pytest.approx((3 + 0.5 * 1 + 10 + 0.5 * 3) / (5 + 20))
    tov = _by_entity(db, "tov_rate", "player")[key]
    assert tov.value_num == pytest.approx((1 + 3) / ((5 + 20) + 0.44 * (2 + 10) + (1 + 3)))

    # usage pooled by hand: player plays x (team min / 5) over minutes x team plays, per game, summed
    num = (5 + 0.44 * 2 + 1) * 48 + (20 + 0.44 * 10 + 3) * 48
    den = 48 * (90 + 0.44 * 20 + 12) + 48 * (100 + 0.44 * 30 + 9)
    assert _by_entity(db, "usage_pct", "player")[key].value_num == pytest.approx(num / den)


def test_single_game_usage_matches_the_formula(pg_session):
    db = pg_session
    seed_game(db, "solo")
    rollup.rebuild_season(db, SEASON)
    mirror.mirror_season(db, SEASON, "REG", NOW, None)
    # play = 5 + 0.44 x 2 + 1 = 6.88; team plays = 90 + 0.44 x 20 + 12 = 110.8; on floor 48 of 240 / 5
    expected = (6.88 * 48) / (48 * 110.8)
    home = [r.value_num for r in _values(db, "player", "usage_pct")
            if r.value_num == pytest.approx(expected)]
    assert len(home) == 5
    assert all(r.value_num < 1.0 for r in _values(db, "player", "usage_pct"))


def test_rerun_writes_nothing_and_a_changed_rollup_writes_corrections(pg_session):
    db = pg_session
    g1, _ = _two_games(db)
    first = mirror.mirror_season(db, SEASON, "REG", NOW, None)
    assert first["written"] == 2 * len(TEAM_KEYS) + 10 * len(PLAYER_KEYS)
    assert first["unchanged"] == 0 and first["corrections"] == 0
    total = db.scalar(select(func.count()).select_from(AnalyticsValue))

    again = mirror.mirror_season(db, SEASON, "REG", datetime(2026, 11, 18), None)
    assert again["written"] == 0 and again["corrections"] == 0
    assert again["unchanged"] == first["written"]
    assert db.scalar(select(func.count()).select_from(AnalyticsValue)) == total

    # the rollup changes (a corrected score): append a new version, keep the old one
    db.execute(update(NbaTeamGame).where(NbaTeamGame.game_id == g1.id, NbaTeamGame.team_id == "1")
               .values(pts=NbaTeamGame.pts + 10))
    db.execute(update(NbaTeamGame).where(NbaTeamGame.game_id == g1.id, NbaTeamGame.team_id == "2")
               .values(opp_pts=NbaTeamGame.opp_pts + 10))
    third = mirror.mirror_season(db, SEASON, "REG", datetime(2026, 11, 19), None)
    assert third["corrections"] >= 2 and third["written"] == 0
    off = _values(db, "team", "team_off_rating")
    team1 = [r for r in off if r.entity_key == "espn:1"]
    assert [r.version for r in team1] == [1, 2]
    assert team1[1].value_num > team1[0].value_num  # history preserved, latest is higher


def test_v2_values_are_a_new_series_and_do_not_overwrite_v1(pg_session, monkeypatch):
    db = pg_session
    _two_games(db)
    with monkeypatch.context() as m:
        m.setattr(derive, "CALC_VERSION", 1)  # pretend an earlier run wrote the v1 series
        v1 = mirror.mirror_season(db, SEASON, "REG", NOW, None)
    assert derive.CALC_VERSION == 2

    v2 = mirror.mirror_season(db, SEASON, "REG", datetime(2026, 11, 18), None)
    # calc_version is part of the series key: every value is a brand-new row, never a correction
    assert v2["written"] == v1["written"] and v2["unchanged"] == 0 and v2["corrections"] == 0
    rows = _values(db, "team", "team_off_rating")
    assert sorted((r.entity_key, r.calc_version, r.version) for r in rows if r.entity_key == "espn:1") == [
        ("espn:1", 1, 1), ("espn:1", 2, 1)]
    refs = {r.calc_version: r.source_ref for r in rows}
    assert refs == {1: f"derived:nba_rollup:v1:{SEASON}:REG", 2: f"derived:nba_rollup:v2:{SEASON}:REG"}
    # readers take the highest calc_version
    from src.analytics import store
    best = store.latest_rows(db, sport="nba", entity_type="team", entity_key="espn:1",
                             metric_key="team_off_rating", period_key=str(SEASON))
    assert [r.calc_version for r in best] == [2]


def test_postseason_uses_the_pst_period_key(pg_session):
    db = pg_session
    seed_game(db, "reg")
    seed_game(db, "playoff", home="3", away="4", season_type=3)
    rollup.rebuild_season(db, SEASON)
    reg = mirror.mirror_season(db, SEASON, "REG", NOW, None)
    pst = mirror.mirror_season(db, SEASON, "PST", NOW, None)
    assert reg["written"] == pst["written"] == 2 * len(TEAM_KEYS) + 10 * len(PLAYER_KEYS)
    periods = {(r.entity_key, r.period_key) for r in _values(db, "team", "pace")}
    assert periods == {("espn:1", "2026"), ("espn:2", "2026"), ("espn:3", "2026:PST"), ("espn:4", "2026:PST")}
    refs = {r.source_ref for r in _values(db, "team", "pace")}
    assert refs == {f"derived:nba_rollup:v2:{SEASON}:REG", f"derived:nba_rollup:v2:{SEASON}:PST"}


def test_unknown_players_and_zero_denominators_are_skipped(pg_session):
    db = pg_session
    g = seed_game(db, "edge")
    rollup.rebuild_season(db, SEASON)
    # a rollup row whose player is not in the players table
    ghost = db.execute(select(NbaPlayerGame).limit(1)).scalar_one()
    db.add(NbaPlayerGame(
        game_id=g.id, player_id=999_999_999, team_id="1", season=SEASON, season_type=2,
        game_date=ghost.game_date, minutes=12.0, pts=4, fga=3, fgm=2, fg3m=0, fta=0, ftm=0,
        ast=1, tov=1, team_min=240, team_fga=90, team_fgm=40, team_fta=20, team_tov=12,
        calc_version=2, built_at=NOW))
    # a real player who took no shots and committed no turnovers: ratios over zero are skipped
    quiet = Player(espn_id="quiet-1", sport="nba", name="Quiet Player")
    db.add(quiet)
    db.flush()
    db.add(NbaPlayerGame(
        game_id=g.id, player_id=quiet.id, team_id="1", season=SEASON, season_type=2,
        game_date=ghost.game_date, minutes=10.0, pts=0, fga=0, fgm=0, fg3m=0, fta=0, ftm=0,
        ast=0, tov=0, team_min=240, team_fga=90, team_fgm=40, team_fta=20, team_tov=12,
        calc_version=2, built_at=NOW))
    counts = mirror.mirror_season(db, SEASON, "REG", NOW, None)
    assert counts["skipped_unknown_player"] == 1
    assert counts["skipped_zero"] == 3  # ts_pct, efg_pct, tov_rate
    mine = {r.metric_key: r.value_num for r in _values(db, "player") if r.entity_key == "espn:quiet-1"}
    assert set(mine) == {"usage_pct", "ast_rate"}  # true zeros over a positive denominator are kept
    assert mine["usage_pct"] == 0.0 and mine["ast_rate"] == 0.0
    assert not [r for r in _values(db, "player") if r.entity_key.endswith("999999999")]
    assert all(r.value_num is not None for r in _values(db))


def test_other_seasons_and_empty_season_write_nothing(pg_session):
    db = pg_session
    seed_game(db, "old", season=SEASON - 1)
    rollup.rebuild_season(db, SEASON - 1)
    counts = mirror.mirror_season(db, SEASON, "REG", NOW, None)
    assert counts == {k: 0 for k in mirror.COUNT_KEYS}
    assert _values(db) == []


def test_rejects_unknown_season_type(pg_session):
    with pytest.raises(ValueError):
        mirror.mirror_season(pg_session, SEASON, "PRE", NOW, None)


def test_mirror_never_commits_and_labels_are_registered_derived_sources():
    import inspect
    source = inspect.getsource(mirror)
    assert ".commit()" not in "\n".join(line for line in source.splitlines() if not line.lstrip().startswith("#"))
    from src.analytics import registry
    for key in TEAM_KEYS | PLAYER_KEYS:
        assert "derived" in {b.source_key for b in registry.get_metric(key).sources}
