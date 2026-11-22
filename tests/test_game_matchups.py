import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.orm import sessionmaker

import main
from src.core.database import get_db
from src.data import player_queries as pq
from src.models import Player, PlayerStatus
from tests.test_player_queries import add_line, mk_game
from tests._pgdb import pg_engine


def mk_player(db, sport, eid, name, pos, team):
    p = Player(espn_id=eid, sport=sport, name=name, search_name=name.lower(),
               position_abbr=pos, current_team_id=team, current_team_abbr=f"T{team}")
    db.add(p)
    db.flush()
    return p


def seed_nba(db, extra_players=0):
    """Team 1 has 3 players, team 2 has 2 (+extra on team 1)."""
    ps = {
        "a1": mk_player(db, "nba", "11", "A One", "G", "1"),
        "a2": mk_player(db, "nba", "12", "A Two", "F", "1"),
        "a3": mk_player(db, "nba", "13", "A Three", "C", "1"),
        "b1": mk_player(db, "nba", "21", "B One", "G", "2"),
        "b2": mk_player(db, "nba", "22", "B Two", "F", "2"),
    }
    for i in range(extra_players):
        ps[f"x{i}"] = mk_player(db, "nba", f"9{i}", f"Extra {i}", "F", "1")
    pts = {"a1": 30, "a2": 20, "a3": 10, "b1": 25, "b2": 15}
    for i in range(3):
        g = mk_game(db, "nba", 2025, 2, i, "1", "2", 100, 90)
        for k, p in ps.items():
            add_line(db, p, g, p.current_team_id, min=30.0, pts=pts.get(k, 5) + i, reb=5, ast=5)
    # a game vs a third team: must not count toward vs_opp
    g = mk_game(db, "nba", 2025, 2, 10, "1", "3", 100, 90)
    add_line(db, ps["a1"], g, "1", min=30.0, pts=100, reb=5, ast=5)
    # preseason row
    g = mk_game(db, "nba", 2025, 1, -5, "1", "2", 100, 90)
    add_line(db, ps["a1"], g, "1", min=30.0, pts=500, reb=5, ast=5)
    # DNP row
    g = mk_game(db, "nba", 2025, 2, 11, "1", "2", 100, 90)
    add_line(db, ps["a2"], g, "1", dnp=True)
    db.commit()
    return ps


def seed_nfl(db):
    ps = {
        "qb1": mk_player(db, "nfl", "1", "QB Home", "QB", "10"),
        "wr1": mk_player(db, "nfl", "2", "WR Home 1", "WR", "10"),
        "wr2": mk_player(db, "nfl", "3", "WR Home 2", "WR", "10"),
        "wr3": mk_player(db, "nfl", "4", "WR Home 3", "WR", "10"),
        "qb2": mk_player(db, "nfl", "5", "QB Away", "QB", "20"),
        "lb2": mk_player(db, "nfl", "6", "LB Away", "LB", "20"),
    }
    g = mk_game(db, "nfl", 2025, 2, 0, "10", "20", 24, 20)
    add_line(db, ps["qb1"], g, "10", pass_yds=300, pass_att=30, pass_cmp=20)
    add_line(db, ps["wr1"], g, "10", rec_yds=100, rec=7)
    add_line(db, ps["wr2"], g, "10", rec_yds=80, rec=6)
    add_line(db, ps["wr3"], g, "10", rec_yds=10, rec=1)
    add_line(db, ps["qb2"], g, "20", pass_yds=200, pass_att=30, pass_cmp=15)
    add_line(db, ps["lb2"], g, "20", def_tot=9)
    db.commit()
    return ps


def new_session():
    eng = pg_engine()
    return sessionmaker(bind=eng)


@pytest.fixture()
def db():
    s = new_session()()
    yield s
    s.close()


def test_nba_ranking_and_season_avg_excludes_preseason(db):
    seed_nba(db)
    r = pq.get_game_matchups(db, "nba", "1", "2", season=2025)
    names = [p["name"] for p in r["home"]["top_players"]]
    assert names == ["A One", "A Two", "A Three"]
    a1 = r["home"]["top_players"][0]
    # 3 games vs team 2 (30,31,32) + 100 vs team 3; preseason 500 excluded
    assert a1["games"] == 4
    assert a1["season_avg"]["pts"] == pytest.approx((30 + 31 + 32 + 100) / 4)
    assert a1["strip_key"] == "nba"
    assert set(a1["season_avg"]) == set(pq.STAT_STRIP["nba"])


def test_vs_opp_only_against_other_team(db):
    seed_nba(db)
    r = pq.get_game_matchups(db, "nba", "1", "2", season=2025)
    a1 = r["home"]["top_players"][0]
    assert a1["vs_opp"]["games"] == 3
    assert a1["vs_opp"]["avg"]["pts"] == pytest.approx(31)
    b1 = r["away"]["top_players"][0]
    assert b1["vs_opp"]["games"] == 3
    assert b1["vs_opp"]["avg"]["pts"] == pytest.approx(26)


def test_dnp_rows_not_counted(db):
    seed_nba(db)
    r = pq.get_game_matchups(db, "nba", "1", "2", season=2025)
    a2 = [p for p in r["home"]["top_players"] if p["name"] == "A Two"][0]
    assert a2["games"] == 3


def test_matchups_pair_by_rank_with_none(db):
    seed_nba(db)
    r = pq.get_game_matchups(db, "nba", "1", "2", season=2025)
    m = r["matchups"]
    assert [x["group"] for x in m] == ["nba"] * 3
    assert m[0]["home"]["name"] == "A One" and m[0]["away"]["name"] == "B One"
    assert m[1]["home"]["name"] == "A Two" and m[1]["away"]["name"] == "B Two"
    assert m[2]["home"]["name"] == "A Three" and m[2]["away"] is None


def test_per_team_limit(db):
    seed_nba(db, extra_players=3)
    r = pq.get_game_matchups(db, "nba", "1", "2", season=2025, per_team=2)
    assert len(r["home"]["top_players"]) == 2
    assert len(r["matchups"]) == 2


def test_injury_status_surfaced_and_out_sorted_last(db):
    ps = seed_nba(db)
    db.add(PlayerStatus(player_id=ps["a1"].id, injury_status="Out"))
    db.add(PlayerStatus(player_id=ps["a2"].id, injury_status="Questionable"))
    db.commit()
    r = pq.get_game_matchups(db, "nba", "1", "2", season=2025)
    top = r["home"]["top_players"]
    assert top[-1]["name"] == "A One" and top[-1]["injury_status"] == "Out"
    q = [p for p in top if p["name"] == "A Two"][0]
    assert q["injury_status"] == "Questionable"


def test_nfl_slots(db):
    seed_nfl(db)
    r = pq.get_game_matchups(db, "nfl", "10", "20", season=2025)
    home = r["home"]["top_players"]
    assert [p["strip_key"] for p in home] == ["nfl:QB", "nfl:WR", "nfl:WR"]
    assert [p["name"] for p in home] == ["QB Home", "WR Home 1", "WR Home 2"]
    away = r["away"]["top_players"]
    assert [p["strip_key"] for p in away] == ["nfl:QB", "nfl:DEF"]
    groups = [(m["group"], m["home"] is not None, m["away"] is not None) for m in r["matchups"]]
    assert groups == [
        ("nfl:QB", True, True),
        ("nfl:WR", True, False),
        ("nfl:WR", True, False),
        ("nfl:DEF", False, True),
    ]


def test_unknown_teams_have_no_matchups(db):
    seed_nba(db)
    r = pq.get_game_matchups(db, "nba", "777", "888", season=2025)
    assert r["home"]["top_players"] == [] and r["away"]["top_players"] == []
    assert r["matchups"] == []


def test_empty_db_has_no_matchups(db):
    r = pq.get_game_matchups(db, "nba", "1", "2")
    assert r["matchups"] == []


def _count(db):
    eng = db.get_bind()
    n = [0]

    def bump(*a, **k):
        n[0] += 1

    event.listen(eng, "before_cursor_execute", bump)
    try:
        pq.get_game_matchups(db, "nba", "1", "2", season=2025)
    finally:
        event.remove(eng, "before_cursor_execute", bump)
    return n[0]


def test_query_count_bounded(db):
    seed_nba(db)
    small = _count(db)
    for i in range(6):
        p = mk_player(db, "nba", f"7{i}", f"More {i}", "F", "2")
        g = mk_game(db, "nba", 2025, 2, 30 + i, "1", "2", 100, 90)
        add_line(db, p, g, "2", min=20.0, pts=8, reb=1, ast=1)
    db.commit()
    big = _count(db)
    assert small <= 6 and big == small


@pytest.fixture()
def client():
    Session = new_session()
    s = Session()
    seed_nba(s)
    s.close()

    def override():
        d = Session()
        try:
            yield d
        finally:
            d.close()

    main.app.dependency_overrides[get_db] = override
    yield TestClient(main.app)
    main.app.dependency_overrides.pop(get_db, None)


def test_api_matchup(client):
    r = client.get("/teams/nba/1/matchup/2/players?season=2025")
    assert r.status_code == 200
    j = r.json()
    assert j["home"]["top_players"][0]["name"] == "A One"
    assert j["home"]["top_players"][0]["season_avg"]["pts"] == pytest.approx(48.2, abs=0.06)
    assert len(j["matchups"]) == 3 and j["matchups"][2]["away"] is None


def test_api_unknown_teams_200(client):
    r = client.get("/teams/nba/777/matchup/888/players?season=2025")
    assert r.status_code == 200
    assert r.json()["matchups"] == []
    assert client.get("/teams/nba/1/matchup/2/players?per_team=9").status_code == 422
