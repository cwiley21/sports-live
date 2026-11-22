"""Phase 12.1 plan 02: P-scan team counters proven against an independent csv recompute."""
import pytest
from sqlalchemy import select

from src.models import NflverseGame, NflversePlay, NflverseTeamGame
from src.nflverse import rollup
from tests._pgdb import file_engine, session_factory
from tests._tendency_ref import _expected, fl, it, raw
from tests.test_nflverse_rollup import db  # noqa: F401  (fixture)


def _rows(db):
    db.expire_all()
    return {(r.game_id, r.team, r.side): r for r in db.execute(select(NflverseTeamGame)).scalars()}


def test_counters_match_independent_recompute(db):  # noqa: F811
    rollup.rebuild_season(db, 2025)
    rows, exp = _rows(db), _expected()
    assert set(rows) == set(exp) and len(rows) == 8
    checked = 0
    for key, e in exp.items():
        for col, val in e.items():
            got = getattr(rows[key], col)
            assert got is not None and abs(got - val) < 1e-9, (key, col, got, val)
            checked += 1
    assert checked > 200
    for r in rows.values():  # plan 03 now writes drive/pace/4th-down counters too
        for col in ("rz_trips", "rz_td", "g4_go", "g4_n", "pace_sec", "pace_n", "npace_sec", "npace_n"):
            assert getattr(r, col) is not None


def test_totals_vs_published_weekly_stats(db):  # noqa: F811
    rollup.rebuild_season(db, 2025)
    off = [r for r in _rows(db).values() if r.side == "off"]
    pbp = raw("pbp_2025_excerpt.csv.gz")
    spikes = sum(1 for r in pbp if r["play_type"] == "qb_spike")
    kneels = sum(1 for r in pbp if r["play_type"] == "qb_kneel")
    games = {r.game_id for r in off}
    stats = [r for r in raw("stats_player_week_2025_excerpt.csv") if r["game_id"] in games]
    att = sum(float(r["attempts"] or 0) for r in stats)
    car = sum(float(r["carries"] or 0) for r in stats)
    assert stats
    assert abs(sum(r.pass_att for r in off) + spikes - att) <= 2 or att == 0
    assert abs(sum(r.rush_att for r in off) + kneels - car) <= 2 or car == 0


def test_proe_identity():
    n = 0
    for r in raw("pbp_2025_excerpt.csv.gz"):
        if r["play_type"] in ("pass", "run") and fl(r["xpass"]) is not None \
                and fl(r["pass_oe"]) is not None:
            assert abs(fl(r["pass_oe"]) - 100 * (it(r["qb_dropback"]) - fl(r["xpass"]))) < 1e-3
            n += 1
    assert n > 50


def test_no_huddle_vs_ftn_disagreement():
    ftn = {(r["nflverse_game_id"], str(int(float(r["nflverse_play_id"])))): r
           for r in raw("ftn_charting_2025_excerpt.csv")}
    bad = 0
    for r in raw("pbp_2025_excerpt.csv.gz"):
        f = ftn.get((r["game_id"], str(int(float(r["play_id"])))))
        if f and it(f["is_no_huddle"]) is not None and it(r["no_huddle"]) is not None:
            bad += it(f["is_no_huddle"]) != it(r["no_huddle"])
    assert bad <= 1


def test_unrebuilt_row_reads_null(db):  # noqa: F811
    db.add(NflverseTeamGame(game_id="x", team="AAA", side="off", season=2024, season_type="REG"))
    db.flush()
    row = db.execute(select(NflverseTeamGame).where(NflverseTeamGame.game_id == "x")).scalar_one()
    assert row.pass_att is None and row.neu_n is None and row.rush_sum is None


def test_incomplete_game_absent_with_new_columns(db):  # noqa: F811
    g = db.execute(select(NflverseGame).where(NflverseGame.game_id == "2025_01_SF_SEA")).scalar_one()
    g.home_score = None
    db.flush()
    rollup.rebuild_season(db, 2025)
    assert {k[0] for k in _rows(db)} == {"2025_01_DAL_PHI"}


@pytest.mark.parametrize("half_secs,wp,qtr,expected", [
    (121, 0.2, 4, 1), (120, 0.2, 4, 0), (500, 0.8, 4, 1), (500, 0.81, 4, 0), (500, 0.5, 5, 0),
    (None, 0.5, 4, 0), (500, None, 4, 0),
])
def test_neutral_boundaries(tmp_path, half_secs, wp, qtr, expected):
    engine = file_engine(tmp_path)
    s = session_factory(engine)()
    s.add(NflverseGame(game_id="G1", season=2025, season_type="REG", week=1, home_team="AAA",
                       away_team="BBB", home_score=1, away_score=0))
    s.add(NflversePlay(game_id="G1", play_id=1, season=2025, season_type="REG", week=1,
                       posteam="AAA", defteam="BBB", play_type="pass", down=2, ydstogo=5,
                       qtr=qtr, wp=wp, half_seconds_remaining=half_secs, qb_dropback=1,
                       pass_attempt=1))
    s.flush()
    rollup.rebuild_season(s, 2025)
    row = s.execute(select(NflverseTeamGame).where(NflverseTeamGame.side == "off")).scalar_one()
    assert (row.neu_n, row.neu_db, row.early_n) == (expected, expected, 1)
    s.close()
    engine.dispose()
