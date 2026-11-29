"""build_throw_zones / build_run_gaps: grids that tie out to season totals with null buckets."""
from tests._pgdb import pg_engine

from datetime import datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from src.analytics.nfl import spatial_queries as sq
from src.models import NflverseAsset, NflverseGame, NflversePlay, NflverseTeamGame
from src.nflverse import rollup

G22, G21, GX = "2022_01_AAA_BBB", "2021_01_AAA_BBB", "2022_02_AAA_BBB"
PBP_RELEASE = datetime(2026, 1, 5)


@pytest.fixture
def db():
    s = sessionmaker(bind=pg_engine(), expire_on_commit=False)()
    yield s
    s.close()


def _pass(gid, pid, season, pos, dfn, loc, length, comp, epa, passer="Q1", rec="R1", **kw):
    base = dict(game_id=gid, play_id=pid, season=season, season_type="REG", week=1, posteam=pos,
                defteam=dfn, play_type="pass", qb_dropback=1, pass_attempt=1, sack=0, complete_pass=comp,
                two_point_attempt=0, epa=epa, id=passer, passer_player_id=passer, receiver_player_id=rec,
                pass_location=loc, pass_length=length)
    base.update(kw)
    return NflversePlay(**base)


def _run(gid, pid, season, pos, dfn, loc, gap, yards, success, rusher="B1", **kw):
    base = dict(game_id=gid, play_id=pid, season=season, season_type="REG", week=1, posteam=pos,
                defteam=dfn, play_type="run", rush_attempt=1, qb_dropback=0, two_point_attempt=0,
                epa=0.1, yards_gained=yards, success=success, id=rusher, rusher_player_id=rusher,
                run_location=loc, run_gap=gap)
    base.update(kw)
    return NflversePlay(**base)


def seed_zones(db, A="AAA", B="BBB"):
    for gid, season, week, score in ((G22, 2022, 1, 20), (G21, 2021, 1, 17), (GX, 2022, 2, None)):
        db.add(NflverseGame(game_id=gid, season=season, season_type="REG", week=week, home_team=B,
                            away_team=A, home_score=score, away_score=10))
    rows = [
        _pass(G22, 1, 2022, A, B, "left", "short", 1, 0.5),
        _pass(G22, 2, 2022, A, B, "left", "deep", 0, -0.2),
        _pass(G22, 3, 2022, A, B, "middle", "short", 1, 0.3),
        _pass(G22, 4, 2022, A, B, "right", "deep", 1, 1.0),
        _pass(G22, 5, 2022, A, B, "right", "short", 0, -0.4),
        _pass(G22, 6, 2022, A, B, None, "short", 1, 0.1),          # NULL lane, known depth
        _pass(G22, 7, 2022, A, B, "left", None, 0, -0.1),          # NULL length, known lane
        _pass(G22, 8, 2022, A, B, None, None, 0, 0.0),
        _pass(G22, 9, 2022, A, B, "left", "short", 0, -1.0, pass_attempt=0, sack=1),   # sack out
        _pass(G22, 10, 2022, A, B, "left", "short", 1, 2.0, two_point_attempt=1),      # two-point out
        _pass(G22, 11, 2022, B, A, "right", "deep", 1, 2.0, passer="Q2", rec="R2"),
        _pass(G21, 1, 2021, A, B, "left", "short", 1, 0.4),                            # other season
        _pass(GX, 1, 2022, A, B, "left", "short", 1, 5.0),                             # incomplete game
        _run(G22, 20, 2022, A, B, "left", "end", 5, 1),
        _run(G22, 21, 2022, A, B, "left", "guard", 3, 0),
        _run(G22, 22, 2022, A, B, "right", "tackle", -1, 0),
        _run(G22, 23, 2022, A, B, "middle", None, 4, 1),            # middle run, null gap
        _run(G22, 24, 2022, A, B, "left", None, 2, 0),              # left run, null gap
        _run(G22, 25, 2022, A, B, "right", "weird", 1, 0),          # unexpected spelling
        _run(G22, 26, 2022, A, B, None, None, 6, 1),                # null location
        _run(G22, 27, 2022, A, B, "left", "end", 40, 1, two_point_attempt=1),          # two-point out
        _run(G22, 28, 2022, A, B, "left", "end", 7, 1, rusher="Q1", qb_scramble=1),    # scramble
        _run(G22, 29, 2022, B, A, "right", "guard", 8, 1, rusher="B2"),
        _run(G21, 20, 2021, A, B, "left", "end", 9, 1),
        _run(GX, 20, 2022, A, B, "left", "end", 9, 1),
    ]
    db.add_all(rows)
    # production partition format: bare season. stats must not leak into the pbp attribution.
    db.add(NflverseAsset(dataset="pbp", partition="2022", sha256="a", state="active",
                         activated_at=datetime(2026, 2, 1), release_updated_at=PBP_RELEASE))
    db.add(NflverseAsset(dataset="stats", partition="2022", sha256="a", state="active",
                         activated_at=datetime(2026, 3, 1), release_updated_at=datetime(2026, 3, 1)))
    db.commit()


def _cell_sums(cells):
    return {k: sum(c[k] for c in cells) for k in ("attempts", "completions", "epa_sum")}


def _tie(cells, total):
    s = _cell_sums(cells)
    assert s["attempts"] == total["attempts"] and s["completions"] == total["completions"]
    assert s["epa_sum"] == pytest.approx(total["epa_sum"])


@pytest.mark.parametrize("kind,key,attempts,completions", [
    ("qb", "Q1", 8, 4), ("receiver", "R1", 8, 4), ("offense", "AAA", 8, 4), ("defense", "BBB", 8, 4)])
def test_throw_cells_sum_to_total(db, kind, key, attempts, completions):
    seed_zones(db)
    r = sq.build_throw_zones(db, kind, key, 2022, "REG")
    assert r["total"]["attempts"] == attempts and r["total"]["completions"] == completions
    assert r["total"]["epa_sum"] == pytest.approx(0.5 - 0.2 + 0.3 + 1.0 - 0.4 + 0.1 - 0.1 + 0.0)
    assert len(r["cells"]) == 12
    _tie(r["cells"], r["total"])
    _tie(r["league"], r["league_total"])
    assert r["league_total"]["attempts"] == 9 and r["league_total"]["completions"] == 5
    assert r["available"] is True and r["last_completed_season"] == 2022
    assert r["attribution"] == {"nflverse": True, "ftn": False, "ngs": False,
                               "source_as_of": PBP_RELEASE.isoformat()}
    assert sq.build_throw_zones(db, kind, key, 2021, "REG")["attribution"]["source_as_of"] is None


def test_null_lane_not_recorded(db):
    seed_zones(db)
    cells = {(c["lane"], c["depth"]): c for c in sq.build_throw_zones(db, "qb", "Q1", 2022)["cells"]}
    assert cells[("not_recorded", "short")]["attempts"] == 1
    assert cells[("not_recorded", "short")]["completions"] == 1
    assert cells[("left", "not_recorded")]["attempts"] == 1
    assert cells[("not_recorded", "not_recorded")]["attempts"] == 1
    assert cells[("left", "short")]["attempts"] == 1          # sack and two-point excluded
    assert cells[("left", "short")]["completion_pct"] == pytest.approx(1.0)
    assert cells[("left", "deep")]["epa_per_attempt"] == pytest.approx(-0.2)
    # empty cell: counts zero, rates None (never 0)
    assert cells[("middle", "deep")]["attempts"] == 0
    assert cells[("middle", "deep")]["completion_pct"] is None
    assert cells[("middle", "deep")]["epa_per_attempt"] is None


@pytest.mark.parametrize("kind,key,carries,yards", [
    ("rusher", "B1", 7, 5 + 3 - 1 + 4 + 2 + 1 + 6), ("offense", "AAA", 8, 27), ("defense", "BBB", 8, 27)])
def test_gap_buckets_sum_to_carries(db, kind, key, carries, yards):
    seed_zones(db)
    r = sq.build_run_gaps(db, kind, key, 2022, "REG")
    assert r["total"]["carries"] == carries and r["total"]["yards"] == pytest.approx(yards)
    assert sum(b["carries"] for b in r["buckets"]) == carries
    assert sum(b["yards"] for b in r["buckets"]) == pytest.approx(yards)
    assert sum(b["carries"] for b in r["league"]) == r["league_total"]["carries"] == 9
    assert sum(b["yards"] for b in r["league"]) == pytest.approx(r["league_total"]["yards"])
    assert len(r["buckets"]) == len(sq.GAP_BUCKETS)


def test_middle_run_in_no_gap_bucket(db):
    seed_zones(db)
    b = {x["key"]: x for x in sq.build_run_gaps(db, "rusher", "B1", 2022)["buckets"]}
    assert b["middle"]["label"] == "Middle (no gap)" and b["middle"]["carries"] == 1
    assert b["middle"]["ypc"] == pytest.approx(4.0) and b["middle"]["success_pct"] == pytest.approx(1.0)
    assert b["left_unknown_gap"]["carries"] == 1 and b["right_unknown_gap"]["carries"] == 1  # weird -> unknown
    assert b["not_recorded"]["carries"] == 1 and b["left_end"]["carries"] == 1
    assert b["right_end"]["carries"] == 0 and b["right_end"]["ypc"] is None
    assert b["right_end"]["success_pct"] is None


def test_empty_season_zeroed_with_none_rates(db):
    seed_zones(db)
    r = sq.build_run_gaps(db, "offense", "AAA", 2026, "REG")
    assert r["available"] is False and r["last_completed_season"] == 2022
    assert r["total"]["carries"] == 0 and all(b["ypc"] is None for b in r["buckets"])
    z = sq.build_throw_zones(db, "offense", "AAA", 2026, "REG")
    assert z["available"] is False and all(c["completion_pct"] is None for c in z["cells"])


def test_unknown_subject_none(db):
    seed_zones(db)
    assert sq.build_throw_zones(db, "qb", "NOPE", 2022) is None
    assert sq.build_run_gaps(db, "rusher", "NOPE", 2022) is None


def test_totals_tie_to_team_game(db):
    seed_zones(db)
    rollup.rebuild_season(db, 2022)
    db.commit()
    for team in ("AAA", "BBB"):
        for kind, side in (("offense", "off"), ("defense", "def")):
            tg = db.execute(select(NflverseTeamGame).where(
                NflverseTeamGame.season == 2022, NflverseTeamGame.team == team,
                NflverseTeamGame.side == side)).scalar_one()
            assert sq.build_throw_zones(db, kind, team, 2022)["total"]["attempts"] == tg.pass_att
            assert sq.build_run_gaps(db, kind, team, 2022)["total"]["carries"] == tg.rush_att
