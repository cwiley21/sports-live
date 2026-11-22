
from tests._pgdb import pg_engine
from datetime import datetime, timedelta

import pytest
from sqlalchemy.orm import sessionmaker

from src.data import player_queries as pq
from src.models import Game, Player, PlayerGameStat, PlayerStatus, TeamGameStat

BASE = datetime(2025, 1, 1)
_gid = [0]


@pytest.fixture()
def db():
    eng = pg_engine()

    s = sessionmaker(bind=eng)()
    yield s
    s.close()


def mk_game(db, sport, season, st, day, home, away, hs, as_, completed=True):
    _gid[0] += 1
    g = Game(
        espn_id=f"g{_gid[0]}", sport=sport, season=season, season_type=st,
        game_date=BASE + timedelta(days=day), home_team_id=home, home_team_abbr=f"T{home}",
        away_team_id=away, away_team_abbr=f"T{away}", home_score=hs, away_score=as_,
        completed=completed, box_ingested_at=datetime.utcnow(),
    )
    db.add(g)
    db.flush()
    return g


def add_line(db, p, g, me, **stats):
    home = g.home_team_id == me
    opp = g.away_team_id if home else g.home_team_id
    r = PlayerGameStat(
        player_id=p.id, game_id=g.id, team_id=me, team_abbr=f"T{me}",
        opponent_team_id=opp, opponent_abbr=f"T{opp}",
        home_away="home" if home else "away", sport=g.sport, season=g.season,
        season_type=g.season_type, game_date=g.game_date,
        did_not_play=stats.pop("dnp", False), **stats,
    )
    db.add(r)
    # team rows (both sides) for regular/post/pre
    return r


def add_team_rows(db, g):
    for tid, oid, ha, pf, pa in (
        (g.home_team_id, g.away_team_id, "home", g.home_score, g.away_score),
        (g.away_team_id, g.home_team_id, "away", g.away_score, g.home_score),
    ):
        if db.query(TeamGameStat).filter_by(team_id=tid, game_id=g.id).first():
            continue
        db.add(TeamGameStat(
            team_id=tid, team_abbr=f"T{tid}", game_id=g.id, opponent_team_id=oid,
            opponent_abbr=f"T{oid}", home_away=ha, sport=g.sport, season=g.season,
            season_type=g.season_type, game_date=g.game_date, points_for=pf, points_against=pa,
        ))


def seed(db, with_preseason=True):
    luka = Player(espn_id="1", sport="nba", name="Luka Dončić", search_name="luka doncic",
                  position_abbr="G", current_team_abbr="T1")
    luka2 = Player(espn_id="2", sport="nba", name="Jalen Williams", search_name="jalen williams",
                   position_abbr="F", current_team_abbr="T1")
    luka3 = Player(espn_id="3", sport="nba", name="Jaylin Williams", search_name="jalen williams",
                   position_abbr="C", current_team_abbr="T2")
    qb = Player(espn_id="9", sport="nfl", name="Pat QB", search_name="pat qb", position_abbr="QB",
                current_team_abbr="T1")
    db.add_all([luka, luka2, luka3, qb])
    db.flush()
    db.add(PlayerStatus(player_id=luka.id, injury_status="Questionable", roster_status="active"))

    # season 2025: 8 regular games (opp 2 or 3, alternating home/away), 1 DNP, 1 playoff
    for i in range(8):
        opp = "2" if i % 2 == 0 else "3"
        home = i % 2 == 0
        g = mk_game(db, "nba", 2025, 2, i, "1" if home else opp, opp if home else "1", 100, 90)
        add_team_rows(db, g)
        add_line(db, luka, g, "1", min=30.0, pts=20 + i, reb=5, ast=5, fgm=8, fga=16,
                 fg3m=2, fg3a=6, ftm=2, fta=4)
    g = mk_game(db, "nba", 2025, 2, 8, "1", "2", 100, 90)
    add_team_rows(db, g)
    add_line(db, luka, g, "1", dnp=True)
    g = mk_game(db, "nba", 2025, 3, 20, "2", "1", 80, 85)
    add_team_rows(db, g)
    add_line(db, luka, g, "1", min=40.0, pts=40, reb=10, ast=10, fgm=15, fga=25,
             fg3m=3, fg3a=8, ftm=7, fta=8)
    # season 2024: 2 regular games
    for i in range(2):
        g = mk_game(db, "nba", 2024, 2, -300 + i, "1", "2", 100, 90)
        add_team_rows(db, g)
        add_line(db, luka, g, "1", min=28.0, pts=10, reb=2, ast=2, fgm=4, fga=10,
                 fg3m=1, fg3a=3, ftm=1, fta=2)
    if with_preseason:
        for i in range(2):
            g = mk_game(db, "nba", 2025, 1, -30 + i, "1", "99", 100, 90)
            add_team_rows(db, g)
            add_line(db, luka, g, "1", min=10.0, pts=99, reb=30, ast=30, fgm=30, fga=30,
                     fg3m=10, fg3a=10, ftm=10, fta=10)
    # a preseason-only season
    if with_preseason:
        g = mk_game(db, "nba", 2026, 1, 400, "1", "99", 100, 90)
        add_team_rows(db, g)
        add_line(db, luka, g, "1", min=10.0, pts=50, reb=1, ast=1, fgm=1, fga=1)

    # NFL QB: 6 games
    for i in range(6):
        g = mk_game(db, "nfl", 2025, 2, i * 7, "1" if i % 2 == 0 else "5", "5" if i % 2 == 0 else "1",
                    24, 20)
        add_team_rows(db, g)
        add_line(db, qb, g, "1", pass_cmp=20, pass_att=30, pass_yds=250 + i, pass_td=2, pass_int=1)
    db.commit()
    return luka


def test_preseason_excluded_from_aggregates(db):
    seed(db, True)
    with_pre = (
        pq.get_seasons(db, "nba", "1"),
        pq.get_splits(db, "nba", "1"),
        pq.get_player_profile(db, "nba", "1", current_season=2025)["stat_strip"],
    )
    db.query(PlayerGameStat).filter(PlayerGameStat.season_type == 1).delete()
    db.commit()
    without = (
        pq.get_seasons(db, "nba", "1"),
        pq.get_splits(db, "nba", "1"),
        pq.get_player_profile(db, "nba", "1", current_season=2025)["stat_strip"],
    )
    assert with_pre[0] == without[0]
    assert with_pre[2] == without[2]
    for k in ("overall", "last_5", "last_10", "home", "away", "regular", "playoffs"):
        assert with_pre[1][k] == without[1][k]
    assert with_pre[1]["preseason"]["games"] == 3
    assert without[1]["preseason"]["games"] == 0


def test_game_log_labels_preseason_and_dnp(db):
    seed(db)
    log = pq.get_game_log(db, "nba", "1", 2025)
    assert {r["season_type"] for r in log} == {1, 2, 3}
    assert log[0]["date"] >= log[-1]["date"]
    assert sum(1 for r in log if r["did_not_play"]) == 1
    assert len(pq.get_game_log(db, "nba", "1", 2025, season_type=1)) == 2
    reg = pq.get_game_log(db, "nba", "1", 2025, season_type=2)
    assert all(r["result"] in ("W", "L", None) for r in reg)
    assert reg[0]["team_score"] is not None


def test_seasons_and_dnp(db):
    seed(db)
    seasons = pq.get_seasons(db, "nba", "1")
    assert [s["season"] for s in seasons] == [2025, 2024]  # 2026 preseason-only absent
    s25 = seasons[0]
    assert s25["games_played"] == 8  # DNP + playoff + preseason excluded
    assert s25["averages"]["pts"] == pytest.approx(sum(20 + i for i in range(8)) / 8)
    assert s25["totals"]["reb"] == 40
    assert s25["derived"]["fg_pct"] == pytest.approx(0.5)


def test_splits(db):
    seed(db)
    sp = pq.get_splits(db, "nba", "1", season=2025)
    assert sp["overall"]["games"] == 8
    assert sp["last_5"]["games"] == 5
    assert sp["last_5"]["averages"]["pts"] == pytest.approx(sum(20 + i for i in range(3, 8)) / 5)
    assert sp["home"]["games"] + sp["away"]["games"] == sp["overall"]["games"]
    assert sp["playoffs"]["games"] == 1 and sp["playoffs"]["averages"]["pts"] == 40
    career = pq.get_splits(db, "nba", "1")
    assert career["scope"] == "career"
    assert career["overall"]["games"] == 10


def test_profile_default_season_and_fallback(db):
    seed(db)
    # current season 2026 has only preseason -> fallback to 2025
    prof = pq.get_player_profile(db, "nba", "1", current_season=2026)
    assert prof["default_season"] == 2025
    assert prof["fallback"] is True
    assert prof["status"]["injury_status"] == "Questionable"
    assert prof["stat_strip"]["games"] == 8
    # NBA latest game season in DB is 2026 -> default 2026 impossible; with 2025 current still fallback
    prof2 = pq.get_player_profile(db, "nba", "1", current_season=2025)
    assert prof2["default_season"] == 2025
    assert pq.get_player_profile(db, "nba", "nope") is None


def test_profile_no_fallback_when_latest(db):
    seed(db, with_preseason=False)
    prof = pq.get_player_profile(db, "nba", "1", current_season=2025)
    assert prof["default_season"] == 2025 and prof["fallback"] is False


def test_vs_opponent(db):
    seed(db)
    r = pq.get_vs_opponent(db, "nba", "1", "2", season=2025)
    ids = {o["team_id"] for o in r["available_opponents"]}
    assert ids == {"2", "3"}  # non-league club 99 omitted
    assert r["games"] == 4
    assert {g["opponent_team_id"] for g in r["game_log"]} == {"2"}
    types = {g["season_type"] for g in r["game_log"]}
    assert 2 in types and 3 in types
    nobody = pq.get_vs_opponent(db, "nba", "1", "99", season=2025)
    assert nobody["games"] == 2 - 2  # preseason only: no regular-season averages
    assert len(nobody["game_log"]) == 2


def test_team_vs_team(db):
    seed(db)
    r = pq.get_team_vs_team(db, "nba", "1", "2", season=2025)
    assert r["games"]
    g0 = r["games"][0]
    assert g0["team"]["points"] is not None and g0["opponent"]["points"] is not None
    assert g0["team"]["team_id"] == "1" and g0["opponent"]["team_id"] == "2"
    assert r["averages"]["team"]["points"] is not None
    assert len(pq.get_team_vs_team(db, "nba", "1", "2", limit=1)["games"]) == 1


def test_nfl_log_groups_and_derive(db):
    seed(db)
    log = pq.get_game_log(db, "nfl", "9", 2025)
    assert "pass_yds" in log[0] and "kick_fgm" not in log[0]
    s = pq.get_seasons(db, "nfl", "9")[0]
    assert s["derived"]["comp_pct"] == pytest.approx(20 / 30)
    assert s["derived"]["yds_per_carry"] is None


def test_derive_zero_denominator():
    d = pq.derive("nba", {"pts": 0, "reb": 0, "ast": 0, "fgm": 0, "fga": 0, "fg3m": 0,
                          "fg3a": 0, "ftm": 0, "fta": 0})
    assert d["fg_pct"] is None and d["fg3_pct"] is None and d["ft_pct"] is None
    assert d["ts_pct"] is None and d["pra"] == 0
    assert pq.derive("nfl", {})["comp_pct"] is None


def test_search_accent_insensitive(db):
    seed(db)
    hits = pq.search_players(db, "doncic")
    assert [h["name"] for h in hits] == ["Luka Dončić"]
    assert hits[0]["sport"] == "nba"
    assert pq.search_players(db, "pat", sport="nba") == []
    assert pq.search_players(db, "pat", sport="nfl")[0]["sport"] == "nfl"


def test_match_names(db):
    seed(db)
    m = pq.match_players_by_names(db, "nba", ["Luka Dončić", "luka doncic", "Jalen Williams", "Nobody"])
    assert m["Luka Dončić"] == "1" and m["luka doncic"] == "1"
    assert m["Jalen Williams"] is None  # ambiguous
    assert m["Nobody"] is None
    assert pq.match_player_by_name(db, "nba", "Jalen Williams") is None
    assert pq.match_player_by_name(db, "nba", "Jalen Williams", team_abbr="T2") == "3"
    assert pq.match_player_by_name(db, "nba", "Luka Doncic") == "1"
    assert pq.match_player_by_name(db, "nfl", "Luka Doncic") is None
