from collections import defaultdict
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import delete, select, update

from src.models import NflverseGame, NflversePlayerGame, NflversePlayerStat, NflverseTeamGame
from src.nflverse import columns as C
from src.nflverse import load, parse, rollup
from tests._pgdb import file_engine, session_factory

FIX = Path(__file__).parent / "fixtures" / "nflverse"
NOW = datetime(2026, 11, 10, 12, 0, 0)
GAMES = ("2025_01_DAL_PHI", "2025_01_SF_SEA")


def _load(db, dataset, partition, rows):
    b = load.begin_generation(db, dataset, partition, digest="a" * 64, size=1, header_hash="h" * 64,
                              row_total=len(rows), release_updated_at=NOW, now=NOW, force=True)
    load.stage_chunk(db, dataset, partition, b.generation, 0, rows)
    load.finalize_generation(db, dataset, partition, b.generation, now=NOW)


def _plays():
    return list(parse.parse_pbp(parse.stream_rows(FIX / "pbp_2025_excerpt.csv.gz", C.PBP_COLUMNS)))


@pytest.fixture
def db(tmp_path):
    engine = file_engine(tmp_path)
    session = session_factory(engine)()
    _load(session, "pbp", "pbp:2025", _plays())
    games = [dict(r, _file="games") for r in parse.parse_games(
        parse.stream_rows(FIX / "games_excerpt.csv", C.GAMES_COLUMNS))]
    players = [dict(r, _file="players") for r in parse.parse_players(
        parse.stream_rows(FIX / "players_excerpt.csv", C.PLAYERS_COLUMNS))]
    _load(session, "ref", "ref:all", players + games)
    ftn = list(parse.parse_ftn(parse.stream_rows(FIX / "ftn_charting_2025_excerpt.csv", C.FTN_COLUMNS)))
    _load(session, "ftn", "ftn:2025", ftn)
    stats = [dict(r, _file="week") for r in parse.parse_stats(
        parse.stream_rows(FIX / "stats_player_week_2025_excerpt.csv", parse.stats_wanted("week")), "REG", "week")]
    _load(session, "stats", "stats:2025", stats)
    yield session
    session.close()
    engine.dispose()


def _pg(db, role):
    db.expire_all()
    return {(r.game_id, r.gsis_id): r for r in db.execute(select(NflversePlayerGame).where(
        NflversePlayerGame.role == role)).scalars()}


def test_roles_follow_documented_filters(db):
    out = rollup.rebuild_season(db, 2025)
    assert out["player_game"] > 0
    plays = _plays()
    exp = defaultdict(lambda: [0, 0.0])
    for p in plays:
        if p["qb_dropback"] == 1 and not p["qb_spike"] and not p["two_point_attempt"] and p["id"]:
            e = exp[(p["game_id"], p["id"])]
            e[0] += 1
            e[1] += p["qb_epa"] or 0.0
    got = _pg(db, "dropback")
    assert set(got) == set(exp)
    for k, (n, s) in exp.items():
        assert got[k].n == n and abs(got[k].sum_epa - s) < 1e-9
    rush = defaultdict(int)
    for p in plays:
        if p["play_type"] == "run" and not p["qb_scramble"] and not p["two_point_attempt"] and p["rusher_player_id"]:
            rush[(p["game_id"], p["rusher_player_id"])] += 1
    assert {k: v.n for k, v in _pg(db, "rush").items()} == dict(rush)
    tgt = {(p["game_id"], p["receiver_player_id"]) for p in plays
           if p["receiver_player_id"] and p["play_type"] == "pass" and not p["two_point_attempt"]}
    assert set(_pg(db, "target")) == tgt


def test_incomplete_games_excluded(db):
    db.execute(update(NflverseGame).where(NflverseGame.game_id == "2025_01_SF_SEA").values(home_score=None))
    rollup.rebuild_season(db, 2025)
    games = {r[0] for r in db.execute(select(NflversePlayerGame.game_id)).all()}
    assert games == {"2025_01_DAL_PHI"}
    db.execute(delete(NflverseGame))
    rollup.rebuild_season(db, 2025)
    assert db.execute(select(NflversePlayerGame)).first() is None
    assert db.execute(select(NflverseTeamGame)).first() is None


def test_target_n_uses_published_targets(db):
    rollup.rebuild_season(db, 2025)
    plays = _plays()
    counts = defaultdict(int)
    for p in plays:
        if p["receiver_player_id"] and p["play_type"] == "pass" and not p["two_point_attempt"]:
            counts[(p["game_id"], p["receiver_player_id"], p["week"])] += 1
    pub = {r.gsis_id: r for r in db.execute(select(NflversePlayerStat)).scalars()}
    got = _pg(db, "target")
    checked = 0
    for (g, pid, wk), c in counts.items():
        row = got[(g, pid)]
        assert row.n_epa <= c
        if pid in pub and pub[pid].targets is not None:
            assert row.n == int(pub[pid].targets)
            checked += 1
        else:
            assert row.n == c
    assert checked > 0
    # force a divergence: published targets change n but not n_epa
    key = next(k for k in got if k[1] in pub and pub[k[1]].targets is not None)
    before = got[key].n_epa
    db.execute(update(NflversePlayerStat).where(NflversePlayerStat.gsis_id == key[1]).values(targets=99))
    rollup.rebuild_season(db, 2025)
    row = _pg(db, "target")[key]
    assert row.n == 99 and row.n_epa == before


def _team_rows(db):
    db.expire_all()
    return {(r.game_id, r.team, r.side): r for r in db.execute(select(NflverseTeamGame)).scalars()}


def test_team_rows_match_hand_counts(db):
    rollup.rebuild_season(db, 2025)
    rows = _team_rows(db)
    exp = defaultdict(lambda: {"plays": 0, "epa": 0.0, "db": 0, "succ": 0.0})
    for p in _plays():
        if p["play_type"] in ("pass", "run") and not p["two_point_attempt"] and p["posteam"]:
            for side, team in (("off", p["posteam"]), ("def", p["defteam"])):
                e = exp[(p["game_id"], team, side)]
                e["plays"] += 1
                e["epa"] += p["epa"] or 0.0
                e["succ"] += p["success"] or 0
                e["db"] += 1 if p["qb_dropback"] == 1 else 0
    assert set(rows) == set(exp) and len(rows) == 8
    for k, e in exp.items():
        r = rows[k]
        assert r.plays == e["plays"] and r.dropbacks == e["db"]
        assert abs(r.sum_epa - e["epa"]) < 1e-9 and abs(r.sum_succ - e["succ"]) < 1e-9
    r = rows[("2025_01_DAL_PHI", "PHI", "off")]
    assert r.opp == "DAL" and r.season_type == "REG" and r.week == 1
    assert rows[("2025_01_DAL_PHI", "DAL", "def")].opp == "PHI"


def test_blitz_counts_and_no_ftn_season(db):
    rollup.rebuild_season(db, 2025)
    ftn = {(f["game_id"], f["play_id"]): f["n_blitzers"] for f in parse.parse_ftn(
        parse.stream_rows(FIX / "ftn_charting_2025_excerpt.csv", C.FTN_COLUMNS))}
    n = d = 0
    for p in _plays():
        if (p["play_type"] in ("pass", "run") and not p["two_point_attempt"] and p["qb_dropback"] == 1
                and p["defteam"] == "PHI" and p["game_id"] == "2025_01_DAL_PHI"):
            nb = ftn.get((p["game_id"], p["play_id"]))
            d += nb is not None
            n += nb is not None and nb >= 1
    r = _team_rows(db)[("2025_01_DAL_PHI", "PHI", "def")]
    assert d > 0 and (r.blitz_n, r.blitz_d) == (n, d)
    db.execute(text_delete_ftn())
    rollup.rebuild_season(db, 2025)
    assert all(r.blitz_d == 0 and r.blitz_n == 0 for r in _team_rows(db).values())


def text_delete_ftn():
    from src.models import NflverseFtnPlay
    return delete(NflverseFtnPlay)


def test_rebuild_idempotent_and_season_scoped(db):
    rollup.rebuild_season(db, 2025)

    def snap():
        db.expire_all()
        return sorted((r.season, r.game_id, r.gsis_id, r.role, r.n, r.sum_epa, r.opp, r.season_type)
                      for r in db.execute(select(NflversePlayerGame)).scalars())

    first = snap()
    db.add(NflversePlayerGame(season=2024, season_type="REG", game_id="x", gsis_id="y", role="rush", n=1))
    db.flush()
    rollup.rebuild_season(db, 2025)
    again = [r for r in snap() if r[0] == 2025]
    assert again == first
    assert any(r[0] == 2024 for r in snap())
    assert set(rollup.rebuild_all(db)) == {2025}


def test_cpoe_and_air_only_when_present(db):
    rollup.rebuild_season(db, 2025)
    exp = defaultdict(lambda: [0.0, 0, 0.0, 0])
    for p in _plays():
        if p["qb_dropback"] == 1 and not p["qb_spike"] and not p["two_point_attempt"] and p["id"]:
            e = exp[(p["game_id"], p["id"])]
            if p["cpoe"] is not None:
                e[0] += p["cpoe"]
                e[1] += 1
            if p["pass_attempt"] == 1 and p["air_yards"] is not None:
                e[2] += p["air_yards"]
                e[3] += 1
    got = _pg(db, "dropback")
    for k, (sc, nc, sa, na) in exp.items():
        r = got[k]
        assert abs(r.sum_cpoe - sc) < 1e-9 and r.n_cpoe == nc
        assert abs(r.sum_air - sa) < 1e-9 and r.n_air == na
    assert any(abs(r.sum_cpoe) > 1 for r in got.values())
    assert all(r.sum_cpoe == 0 and r.n_air == 0 for r in _pg(db, "rush").values())
