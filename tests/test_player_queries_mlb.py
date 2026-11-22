from tests._pgdb import pg_engine
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

import main
from src.core.database import get_db
from src.data import player_queries as pq
from src.models import Player, TeamGameStat
from tests.test_player_queries import add_line, add_team_rows, mk_game


@pytest.fixture()
def Session():
    eng = pg_engine()

    return sessionmaker(bind=eng)


@pytest.fixture()
def db(Session):
    s = Session()
    yield s
    s.close()


def _player(db, eid, name, pos, team="1"):
    p = Player(espn_id=eid, sport="mlb", name=name, search_name=name.lower(),
               position_abbr=pos, current_team_id=team, current_team_abbr=f"T{team}")
    db.add(p)
    db.flush()
    return p


def _g(db, st, day, home="1", away="2", season=2026):
    g = mk_game(db, "mlb", season, st, day, home, away, 5, 3)
    add_team_rows(db, g)
    return g


def seed_mlb(db):
    hit = _player(db, "10", "Hank Hitter", "RF")
    pit = _player(db, "20", "Pete Pitcher", "SP")
    two = _player(db, "30", "Otto Twoway", "DH")
    zero = _player(db, "40", "Zed Zero", "C")
    # hitter: spring (type 1), 2 regular, 1 postseason
    g = _g(db, 1, 0)
    add_line(db, hit, g, "1", bat_ab=4, bat_h=4, bat_hr=2, bat_rbi=5, bat_bb=0, bat_so=0)
    for i, (ab, h, hr, d2, d3) in enumerate([(4, 2, 1, 1, 0), (5, 1, 0, 0, 0)]):
        g = _g(db, 2, 10 + i, away="3" if i else "2")
        add_line(db, hit, g, "1", bat_ab=ab, bat_h=h, bat_hr=hr, bat_2b=d2, bat_3b=d3,
                 bat_bb=1, bat_so=1, bat_rbi=1, bat_hbp=0)
    g = _g(db, 3, 30)
    add_line(db, hit, g, "1", bat_ab=3, bat_h=3, bat_hr=0, bat_rbi=0, bat_bb=0, bat_so=0)
    # pitcher: 20 + 18 outs
    for i, (outs, er, k, bb, h) in enumerate([(20, 2, 7, 1, 5), (18, 3, 5, 2, 6)]):
        g = _g(db, 2, 10 + i)
        add_line(db, pit, g, "1", pit_outs=outs, pit_er=er, pit_k=k, pit_bb=bb, pit_h=h)
    # two-way
    g = _g(db, 2, 15)
    add_line(db, two, g, "1", bat_ab=4, bat_h=1, bat_hr=1, bat_rbi=1, bat_bb=0, bat_so=2,
             pit_outs=18, pit_er=1, pit_k=9, pit_bb=1, pit_h=2)
    g = _g(db, 2, 16)
    add_line(db, two, g, "1", bat_ab=3, bat_h=0, bat_bb=1, bat_so=1, bat_rbi=0)
    # zero-AB player
    g = _g(db, 2, 17)
    add_line(db, zero, g, "1", bat_ab=0, bat_h=0, bat_bb=1, bat_so=0)
    db.commit()


def test_hitter_regular_only_aggregates(db):
    seed_mlb(db)
    prof = pq.get_player_profile(db, "mlb", "10", current_season=2026)
    strip = prof["stat_strip"]
    assert strip["games"] == 2
    assert strip["totals"]["bat_ab"] == 9 and strip["totals"]["bat_h"] == 3
    assert set(strip["totals"]) == set(pq.STAT_STRIP["mlb:B"])
    seasons = pq.get_seasons(db, "mlb", "10")
    assert len(seasons) == 1 and seasons[0]["games_played"] == 2
    assert seasons[0]["totals"]["bat_h"] == 3
    d = seasons[0]["derived"]
    assert d["avg"] == pytest.approx(3 / 9)
    assert d["obp"] == pytest.approx(5 / 11)
    # TB = (3-1-0-1) + 2*1 + 0 + 4*1 = 7
    assert d["slg"] == pytest.approx(7 / 9)


def test_derive_formulas():
    d = pq.derive("mlb", {"bat_ab": 10, "bat_h": 4, "bat_2b": 1, "bat_3b": 1, "bat_hr": 1,
                          "bat_bb": 0, "bat_hbp": None})
    # TB = 1 + 2 + 3 + 4 = 10
    assert d["slg"] == pytest.approx(1.0)
    assert d["obp"] == pytest.approx(0.4)
    assert d["ops"] == pytest.approx(1.4)
    assert pq.derive("hockey", {}) == {}


def test_splits_preseason_bucket_and_log(db):
    seed_mlb(db)
    sp = pq.get_splits(db, "mlb", "10", 2026)
    assert sp["preseason"]["games"] == 1 and sp["preseason"]["totals"]["bat_h"] == 4
    assert sp["regular"]["games"] == 2 and sp["regular"]["totals"]["bat_h"] == 3
    assert sp["overall"]["games"] == 2 and sp["playoffs"]["games"] == 1
    log = pq.get_game_log(db, "mlb", "10", 2026)
    assert len(log) == 4
    assert "bat_ab" in log[0] and not any(k.startswith("pit_") for k in log[0])


def test_pitcher_derived_and_log(db):
    seed_mlb(db)
    agg = pq.get_seasons(db, "mlb", "20")[0]
    assert agg["totals"]["pit_outs"] == 38
    d = agg["derived"]
    assert d["era"] == pytest.approx(27 * 5 / 38)
    assert d["whip"] == pytest.approx(3 * (3 + 11) / 38)
    assert d["k_per_9"] == pytest.approx(27 * 12 / 38)
    log = pq.get_game_log(db, "mlb", "20", 2026)
    assert "pit_outs" in log[0] and not any(k.startswith("bat_") for k in log[0])
    assert pq.strip_key("mlb", "SP") == "mlb:P" and pq.strip_key("mlb", "1B") == "mlb:B"


def test_two_way_groups_and_gp(db):
    seed_mlb(db)
    log = pq.get_game_log(db, "mlb", "30", 2026)
    assert "bat_ab" in log[0] and "pit_outs" in log[0]
    d = pq.get_seasons(db, "mlb", "30")[0]["derived"]
    assert d["games_batting"] == 2 and d["games_pitching"] == 1


def test_zero_ab_and_missing_extra_bases(db):
    seed_mlb(db)
    d = pq.get_seasons(db, "mlb", "40")[0]["derived"]
    assert d["avg"] is None and d["slg"] is None and d["ops"] is None
    assert d["era"] is None and d["whip"] is None
    # two-way player has bat_2b all NULL -> slg None
    d2 = pq.get_seasons(db, "mlb", "30")[0]["derived"]
    assert d2["slg"] is None and d2["avg"] == pytest.approx(1 / 7)


def test_vs_opponent_and_team_vs_team(db):
    seed_mlb(db)
    for t in db.query(TeamGameStat).filter_by(team_id="1").all():
        t.hits, t.home_runs, t.walks, t.strikeouts, t.errors, t.lob = 8, 1, 2, 9, 0, 6
    db.commit()
    v = pq.get_vs_opponent(db, "mlb", "10", "2", 2026)
    assert v["games"] == 1 and v["totals"]["bat_h"] == 2
    assert {o["team_id"] for o in v["available_opponents"]} == {"2", "3"}
    tv = pq.get_team_vs_team(db, "mlb", "1", "2", 2026)
    assert tv["games"][0]["team"]["hits"] == 8
    assert tv["averages"]["team"]["strikeouts"] == 9


def test_search_and_match(db):
    seed_mlb(db)
    assert pq.search_players(db, "hank", sport="mlb")[0]["espn_id"] == "10"
    assert pq.search_players(db, "hank", sport="nba") == []
    m = pq.match_players_by_names(db, "mlb", ["Hank Hitter", "Nobody"])
    assert m == {"Hank Hitter": "10", "Nobody": None}


def test_overview_mlb(db):
    seed_mlb(db)
    o = pq.get_player_overview(db, "mlb", "10", current_season=2026)
    assert o["keys"] == pq.STAT_STRIP["mlb:B"]
    assert o["highs"]["career"]["bat_h"]["value"] == 2
    o2 = pq.get_player_overview(db, "mlb", "20", current_season=2026)
    assert o2["keys"] == pq.STAT_STRIP["mlb:P"]


def test_game_matchups_mlb(db):
    seed_mlb(db)
    for i in range(6):
        p = _player(db, f"5{i}", f"Bat {i}", "LF")
        g = _g(db, 2, 40 + i)
        add_line(db, p, g, "1", bat_ab=4, bat_h=i)
    opp = _player(db, "90", "Opp Bat", "1B", team="2")
    g = _g(db, 2, 60)
    add_line(db, opp, g, "2", bat_ab=4, bat_h=2)
    db.commit()
    res = pq.get_game_matchups(db, "mlb", "1", "2", 2026)
    home = res["home"]["top_players"]
    hitters = [p for p in home if p["strip_key"] == "mlb:B"]
    pitchers = [p for p in home if p["strip_key"] == "mlb:P"]
    assert len(hitters) == 5 and len(pitchers) == 1
    assert hitters[0]["rank_key"] == "bat_h"
    assert hitters[0]["name"] == "Bat 5" and hitters[0]["rank_value"] == 5
    assert pitchers[0]["rank_key"] == "pit_k"
    assert {m["group"] for m in res["matchups"]} == {"mlb:B", "mlb:P"}
    assert pq.get_game_matchups(db, "mlb", "77", "78", 2026)["matchups"] == []


def test_spring_excluded_from_season_avg(db):
    seed_mlb(db)
    res = pq.get_game_matchups(db, "mlb", "1", "2", 2026)
    hank = next(p for p in res["home"]["top_players"] if p["name"] == "Hank Hitter")
    # regular games only: (2 + 1) / 2, spring 4-for-4 game ignored
    assert hank["season_avg"]["bat_h"] == pytest.approx(1.5)


@pytest.fixture()
def client(Session):
    s = Session()
    seed_mlb(s)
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


def test_api_mlb(client):
    assert client.get("/players/mlb/10").status_code == 200
    r = client.get("/players/mlb/10/gamelog", params={"season": 2026})
    assert r.status_code == 200 and len(r.json()) == 4
    s = client.get("/players/mlb/10/seasons").json()
    assert s[0]["derived"]["avg"] == 0.333
    assert s[0]["derived"]["obp"] == round(5 / 11, 3)
    p = client.get("/players/mlb/20/seasons").json()
    assert p[0]["derived"]["era"] == round(27 * 5 / 38, 2)
    assert p[0]["derived"]["k_per_9"] == round(27 * 12 / 38, 2)
    sp = client.get("/players/mlb/10/splits", params={"season": 2026}).json()
    assert sp["preseason"]["games"] == 1
    assert client.get("/players/mlb/10/overview").status_code == 200
    hits = client.get("/players/search", params={"q": "hank", "sport": "mlb"}).json()
    assert hits[0]["espn_id"] == "10"
    assert client.get("/players/xyz/1").status_code == 422
