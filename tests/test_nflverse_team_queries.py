"""Team page, roster and outlook payloads over seeded team rollups."""
from tests._pgdb import pg_engine

import statistics
from datetime import datetime, timedelta

import pytest
from sqlalchemy.orm import sessionmaker

from src.analytics.nfl import queries as q
from src.analytics.nfl import team_queries as tq
from src.models import NflverseAsset, NflverseTeamGame, ProviderHealth
from src.nflverse.teams import TEAM_INFO, team_info

NOW = datetime(2026, 1, 10)
REL = datetime(2026, 1, 5, 8, 30)
D0 = datetime(2025, 9, 7)
CODES = sorted(v["abbr"] for v in TEAM_INFO.values())
ESPN = {v["abbr"]: k for k, v in TEAM_INFO.items()}
RAW_FTN_FIELDS = {"n_blitzers", "n_pass_rushers", "is_play_action", "is_screen_pass", "is_rpo",
                  "is_no_huddle", "play_id"}


@pytest.fixture
def db():
    engine = pg_engine()

    s = sessionmaker(bind=engine, expire_on_commit=False)()
    q.clear_cohort_cache()
    yield s
    s.close()


def off_epa(i):
    return 0.01 * i - 0.15


def def_epa(i):
    return 0.15 - 0.01 * i  # team index 31 allows the least


def seed(db, season=2025, games=8, stype="REG", codes=CODES, blitz=True, start=1):
    for i, code in enumerate(codes):
        for g in range(start, start + games):
            gid = f"{season}_{stype}_{g:02d}_{code}"
            for side, epa in (("off", off_epa(i)), ("def", def_epa(i))):
                db.add(NflverseTeamGame(
                    game_id=gid, team=code, side=side, season=season, season_type=stype, week=g,
                    game_date=D0 + timedelta(days=7 * g), opp="ZZZ", plays=60, sum_epa=epa * 60, n_epa=60,
                    sum_succ=60 * (0.45 + 0.001 * i), n_succ=60, dropbacks=35,
                    blitz_n=i if (blitz and side == "def") else 0,
                    blitz_d=40 if (blitz and side == "def") else 0))


def assets(db, season=2025, ftn=True):
    names = [("pbp", str(season))] + ([("ftn", str(season))] if ftn else [])
    for ds, part in names + [("ref", "all")]:
        if db.get(NflverseAsset, (ds, part)) is None:
            db.add(NflverseAsset(dataset=ds, partition=part, sha256="a", state="active",
                                 activated_at=NOW - timedelta(days=3), release_updated_at=REL))
    if db.get(ProviderHealth, ("nflverse", "nflverse_check")) is None:
        db.add(ProviderHealth(provider="nflverse", job_type="nflverse_check",
                              last_success_at=NOW - timedelta(hours=1)))


@pytest.fixture
def league(db):
    seed(db)
    assets(db)
    db.commit()
    return db


def page(db, code, window="season", st="REG", season=2025, **kw):
    return tq.build_team_page(db, ESPN[code], season, st, window, now=NOW, **kw)


def row(p, key):
    return next(r for g in p["rows"].values() for r in g if r["key"] == key)


def test_pooled_value_ranks_and_lower_better(league):
    p = page(league, CODES[10])
    r = row(p, "team_off_epa_per_play")
    assert r["value"] == pytest.approx(off_epa(10)) and r["n"] == 480
    assert r["rank"] == 32 - 10 and r["rank_of"] == 32
    d = row(p, "team_def_epa_per_play_allowed")
    assert d["value"] == pytest.approx(def_epa(10)) and d["rank"] == 32 - 10  # lowest allowed ranks first
    best = row(page(league, CODES[31]), "team_def_epa_per_play_allowed")
    assert best["rank"] == 1
    # L5 pools only the last five games
    p5 = page(league, CODES[10], window="l5")
    assert row(p5, "team_off_epa_per_play")["n"] == 300


def test_ties_share_rank_and_distribution(league):
    for g in league.query(NflverseTeamGame).filter_by(team=CODES[1], side="off"):
        g.sum_epa = off_epa(0) * 60  # tie team 1 with team 0
    league.commit()
    q.clear_cohort_cache()
    r0 = row(page(league, CODES[0]), "team_off_epa_per_play")
    r1 = row(page(league, CODES[1]), "team_off_epa_per_play")
    assert r0["rank"] == r1["rank"] == 31 and r0["rank_of"] == 32
    vals = [off_epa(i) for i in range(32)]
    vals[1] = off_epa(0)
    dist = r0["league_distribution"]
    assert dist["mean"] == pytest.approx(statistics.fmean(vals)) and dist["sd"] == pytest.approx(statistics.pstdev(vals))
    assert dist["min"] == pytest.approx(min(vals)) and dist["max"] == pytest.approx(max(vals))
    assert r0["league_avg"] == pytest.approx(dist["mean"])


def test_windows_and_zero_games(db):
    seed(db, games=3, codes=CODES[:4])
    assets(db)
    db.commit()
    p = page(db, CODES[0], window="l5")
    assert p["games_completed"] == 3
    assert [w["text"] for w in p["windows"]] == ["Last 3 games", "Season"]
    assert row(p, "team_off_epa_per_play")["rank_of"] == 4
    empty = page(db, CODES[20])
    assert empty["games_completed"] == 0 and empty["windows"] == [] and empty["has_usable_data"] is False
    assert all(not v for v in empty["rows"].values())


def test_post_filter_ranks_inside_season_type(league):
    seed(league, stype="POST", codes=CODES[:6], games=2, start=20)
    league.commit()
    q.clear_cohort_cache()
    post = page(league, CODES[2], st="POST")
    assert row(post, "team_off_epa_per_play")["rank_of"] == 6 and post["games_completed"] == 2
    both = page(league, CODES[2], st="BOTH")
    assert both["games_completed"] == 10
    assert row(both, "team_off_epa_per_play")["n"] == 600
    assert page(league, CODES[20], st="POST")["games_completed"] == 0


def test_blitz_rate_source_and_season_gate(league):
    p = page(league, CODES[10])
    b = row(p, "team_def_blitz_rate")
    assert b["value"] == pytest.approx(10 / 40) and b["n"] == 320 and b["rank_of"] == 32
    assert "FTN Data via nflverse" in b["source_text"]
    assert b["coverage_text"] == "Blitz rate is available for 2025."  # only 2025 is charted here
    assert p["attribution"]["ftn"] is True
    flat = {k for r in p["rows"]["charting"] for k in r} | {k for t in p["teams"] for k in t}
    assert not (flat & RAW_FTN_FIELDS)
    seed(league, season=2021, blitz=False)
    assets(league, season=2021, ftn=False)
    league.commit()
    old = page(league, CODES[10], season=2021)
    assert old["rows"]["charting"] == [] and old["attribution"]["ftn"] is False
    assert row(old, "team_off_epa_per_play")["status"] == "usable"


def test_teams_table_and_tile_keys(league):
    p = page(league, CODES[10])
    assert len(p["teams"]) == 32
    t = next(t for t in p["teams"] if t["abbr"] == CODES[10])
    assert t["id"] == ESPN[CODES[10]] and t["off_rank"] == 22 and t["def_rank"] == 22 and t["n"] == 480
    assert t["off_value"] == pytest.approx(off_epa(10)) and t["source_as_of"]
    assert p["tile_keys"] == list(tq.TILE_DEFAULTS)
    pinned = page(league, CODES[10], pinned_keys=("team_def_blitz_rate",))
    assert pinned["tile_keys"][0] == "team_def_blitz_rate" and len(pinned["tile_keys"]) == 4
    assert pinned["rows"]["charting"][0]["key"] == "team_def_blitz_rate"


def test_takeaways_and_windows_present(league):
    p = page(league, CODES[31])
    assert isinstance(p["takeaways"]["t4"], str) and isinstance(p["takeaways"]["t5"], str)
    assert "strong offense, strong defense" in p["takeaways"]["t5"]
    assert p["windows"] and p["season_only_note"] is False


def test_team_object_and_source_as_of(league):
    p = page(league, CODES[10])
    assert p["team"] == team_info(ESPN[CODES[10]])
    assert set(p["team"]) == {"id", "abbr", "name", "color", "alternate_color", "logo", "logo_dark"}
    assert all(t["team"] == team_info(t["id"]) for t in p["teams"])
    assert all(r["source_as_of"] for g in p["rows"].values() for r in g)
    assert p["attribution"]["source_as_of"] and tq.build_team_page(league, "999", 2025, "REG", "season", now=NOW) is None


def test_no_pressure_and_no_raw_ftn():
    import inspect
    src = inspect.getsource(tq)
    assert "pressure" not in src.lower() and "nflverse_ftn_plays" not in src and "NflverseFtnPlay" not in src


# ----------------------------------------------------------------------------- roster
from src.models import (  # noqa: E402
    Game, NflversePlayer, NflversePlayerGame, NflversePlayerStat, Player, ProviderIdLink,
)

TEAM = CODES[10]


def person(db, gsis, pos, espn=None, team=TEAM, name=None, link=True):
    db.add(NflversePlayer(gsis_id=gsis, name=name or f"Name {gsis}", position=pos, position_group=pos,
                          latest_team=team))
    if espn:
        db.add(Player(espn_id=espn, sport="nfl", name=name or f"Name {gsis}", position_abbr=pos,
                      current_team_id=ESPN[team], headshot_url=f"http://h/{espn}.png"))
        if link:
            db.add(ProviderIdLink(provider="nflverse", sport="nfl", entity_type="player", provider_key=gsis,
                                  internal_key=f"espn:{espn}", status="auto", match_rule="crosswalk_id"))


def pgames(db, gsis, role, count, n, epa):
    for i in range(1, count + 1):
        db.add(NflversePlayerGame(
            season=2025, season_type="REG", game_id=f"g{i:02d}", gsis_id=gsis, role=role, week=i,
            game_date=D0 + timedelta(days=7 * i), team="AAA", opp="BBB", n=n, sum_epa=epa * n, n_epa=n,
            sum_succ=n * 0.5, n_succ=n, sum_cpoe=n, n_cpoe=n, sum_air=n * 8.0, n_air=n))


@pytest.fixture
def roster_db(league):
    db = league
    db.add(NflverseAsset(dataset="stats", partition="2025", sha256="a", state="active",
                         activated_at=NOW - timedelta(days=3), release_updated_at=REL))
    for k in range(4):  # other QBs shape the cohort
        person(db, f"OQ{k}", "QB", team=CODES[k])
        pgames(db, f"OQ{k}", "dropback", 8, 20, 0.05 * k)
    person(db, "QA", "QB", "1001", name="Alpha QB")
    person(db, "QB2", "QB", "1002", name="Beta QB")
    person(db, "QN", "QB", "1003", name="Gamma QB", link=False)
    pgames(db, "QA", "dropback", 8, 10, 0.2)
    pgames(db, "QB2", "dropback", 8, 25, 0.1)
    person(db, "R1", "RB", "2001")
    pgames(db, "R1", "rush", 8, 15, 0.05)
    for gsis, espn, pos, share in (("W1", "3001", "WR", 0.3), ("W2", "3002", "TE", 0.1), ("W3", "3003", "WR", 0.2)):
        person(db, gsis, pos, espn)
        pgames(db, gsis, "target", 8, 10, 0.1 * share * 10)
        db.add(NflversePlayerStat(season=2025, season_type="REG", week=0, gsis_id=gsis, targets=80.0,
                                  target_share=share, air_yards_share=0.2, wopr=0.3))
    person(db, "KK", "K", "9001")  # kickers never appear
    db.commit()
    q.clear_cohort_cache()
    return db


def roster(db, window="season", st="REG"):
    return {g["key"]: g["rows"] for g in tq.roster_for_team(db, ESPN[TEAM], 2025, st, window, now=NOW)}


def test_roster_groups_order_and_headline(roster_db):
    r = roster(roster_db)
    assert list(r) == ["QB", "RB", "REC"]
    assert [x["name"] for x in r["QB"]] == ["Beta QB", "Alpha QB", "Gamma QB"]
    beta = r["QB"][0]
    assert beta["headline_metric"] == "epa_per_dropback" and beta["n"] == 200
    assert beta["value"] == pytest.approx(0.1) and beta["peer_avg"] is not None
    assert r["QB"][2]["value"] is None and r["QB"][2]["n"] is None  # unlinked: plain link, no number
    assert r["RB"][0]["headline_metric"] == "epa_per_rush"
    assert all(x["headline_metric"] == "target_share" for x in r["REC"])
    assert not any(x["position"] == "K" for g in r.values() for x in g)
    short = roster(roster_db, window="l5")
    assert all(x["headline_metric"] == "epa_per_target" for x in short["REC"])
    assert short["REC"][0]["n"] == 50


def test_roster_row_fields_and_no_peer_chip(roster_db):
    row_ = roster(roster_db)["RB"][0]
    assert {"espn_id", "name", "position", "headshot", "headline_metric", "value", "peer_avg", "n"} <= set(row_)
    assert row_["headshot"].startswith("http") and row_["espn_id"] == "2001"
    assert row_["value"] == pytest.approx(0.05) and row_["peer_avg"] is None  # only RB with data: no other peers


# ----------------------------------------------------------------------------- outlook
def game(db, away, home, eid="E1", state="pre", season=2025, completed=False):
    db.add(Game(espn_id=eid, sport="nfl", season=season, state=state, completed=completed,
                away_team_id=ESPN[away], away_team_abbr=away, home_team_id=ESPN[home], home_team_abbr=home))
    db.commit()


def outlook(db, eid="E1", window="season", **kw):
    return tq.build_outlook(db, eid, window, NOW, **kw)


def test_outlook_structure_and_team_objects(league):
    game(league, CODES[20], CODES[17])
    o = outlook(league)
    assert o["away"]["team"] == team_info(ESPN[CODES[20]]) and o["home"]["team"] == team_info(ESPN[CODES[17]])
    assert [(t["side"], t["key"]) for t in o["tiles"]] == [
        ("away", "team_off_epa_per_play"), ("home", "team_def_epa_per_play_allowed"),
        ("home", "team_off_epa_per_play"), ("away", "team_def_epa_per_play_allowed")]
    t = o["tiles"][0]
    mean_off = statistics.fmean(off_epa(i) for i in range(32))
    assert t["rank"] == 32 - 20 and t["rank_of"] == 32 and t["delta"] == pytest.approx(off_epa(20) - mean_off)
    assert o["games_completed"] == 8 and o["season_type"] == "REG" and o["attribution"]["source_as_of"]
    assert len(o["tape"]) == 2
    assert [r["key"] for r in o["tape"][0]["rows"]] == ["team_off_epa_per_play", "team_off_success_rate"]
    row_ = o["tape"][0]["rows"][0]
    assert row_["away_value"] == pytest.approx(off_epa(20)) and row_["home_value"] == pytest.approx(def_epa(17))
    assert -2.5 <= row_["away_z"] <= 2.5 and row_["home_z"] > 0  # defense z is inverted


def test_outlook_verdicts_edge_and_even(league):
    game(league, CODES[20], CODES[17], "E1")  # gap +3 steps = 0.325 SD
    game(league, CODES[19], CODES[17], "E2")  # gap +2 steps = 0.217 SD
    game(league, CODES[14], CODES[17], "E3")  # gap -3 steps
    a = outlook(league, "E1")["tape"]
    assert a[0]["verdict"]["text"] == f"{CODES[20]} offense has the edge"
    assert a[1]["verdict"]["text"] == f"{CODES[20]} defense has the edge"  # home off 17 vs away def 20
    assert outlook(league, "E2")["tape"][0]["verdict"]["text"] == "Even matchup"
    assert outlook(league, "E3")["tape"][0]["verdict"]["text"] == f"{CODES[17]} defense has the edge"
    assert a[0]["verdict"]["gap"] == pytest.approx(3 / statistics.pstdev(range(32)), rel=1e-6)


def test_outlook_t6_names_defender_and_hides(league):
    game(league, CODES[20], CODES[17], "E1")
    t6 = outlook(league)["t6"]
    assert CODES[17] in t6 and "faces" in t6
    game(league, CODES[20], CODES[17], "LIVE", state="in")
    game(league, CODES[20], CODES[17], "DONE", state="post", completed=True)
    assert outlook(league, "LIVE") is None and outlook(league, "DONE") is None
    assert outlook(league, "NOPE") is None


def test_outlook_hidden_week_one_and_no_fallback(db):
    seed(db, season=2024, codes=CODES)
    assets(db, season=2024)
    db.commit()
    game(db, CODES[1], CODES[2], "E1", season=2025)
    assert outlook(db) is None  # no 2025 games for either team: no fall back to 2024
    seed(db, season=2025, stype="POST", games=2, codes=CODES)
    assets(db, season=2025)
    db.commit()
    assert outlook(db) is None  # REG data only
    seed(db, season=2025, codes=CODES[:30])
    db.commit()
    game(db, CODES[31], CODES[1], "E9")
    assert outlook(db, "E9") is None  # one team has no completed REG game


def test_outlook_window_uses_smaller_count(db):
    seed(db, codes=CODES[:30], games=8)
    seed(db, codes=CODES[30:], games=3)
    assets(db)
    db.commit()
    game(db, CODES[0], CODES[31])
    o = outlook(db, window="l5")
    assert o["games_completed"] == 3 and [w["text"] for w in o["windows"]] == ["Last 3 games", "Season"]


def test_outlook_pinned_keys_lead(league):
    game(league, CODES[20], CODES[17])
    base = outlook(league)
    assert [t["key"] for t in base["tiles"]][:2] == ["team_off_epa_per_play", "team_def_epa_per_play_allowed"]
    p = outlook(league, pinned_keys=("team_def_epa_per_play_allowed",))
    assert [t["key"] for t in p["tiles"]][:2] == ["team_def_epa_per_play_allowed"] * 2
    pinned = outlook(league, pinned_keys=("team_def_success_rate_allowed",))
    assert [r["key"] for r in pinned["tape"][0]["rows"]] == ["team_off_success_rate", "team_off_epa_per_play"]
    assert [r["key"] for r in pinned["tape"][1]["rows"]][0] == "team_off_success_rate"
    assert [r["key"] for r in base["tape"][0]["rows"]][0] == "team_off_epa_per_play"


def test_blitz_coverage_text_names_only_imported_seasons(league):
    """HI-02: FTN 2022-2023 never imported, so the text must not claim them."""
    for season in (2024, 2026):
        seed(league, season=season)
    seed(league, season=2023, blitz=False)
    league.commit()
    assert tq.blitz_coverage_text(league) == "Blitz rate is available for 2024 to 2026."
    assert tq.season_spans([2022, 2024, 2025]) == "2022 and 2024 to 2025"
    assert tq.season_spans([2019, 2022, 2024, 2025]) == "2019, 2022 and 2024 to 2025"
