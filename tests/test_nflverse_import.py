from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import func, select

from src.models import NflverseAsset, NflverseStage
from src.nflverse import load
from tests._pgdb import file_engine, session_factory

NOW = datetime(2026, 11, 10, 12, 0, 0)
D1, D2 = "a" * 64, "b" * 64


@pytest.fixture
def db(tmp_path):
    engine = file_engine(tmp_path)
    session = session_factory(engine)()
    yield session
    session.close()
    engine.dispose()


def _begin(db, dataset="pbp", partition="pbp:2025", digest=D1, total=3, **kw):
    return load.begin_generation(db, dataset, partition, digest=digest, size=10, header_hash="h" * 64,
                                 row_total=total, release_updated_at="2026-01-01T00:00:00Z", now=NOW, **kw)


def _stage_count(db):
    return db.execute(select(func.count()).select_from(NflverseStage)).scalar()


def test_begin_generation_increments_and_purges_old_stage(db):
    b1 = _begin(db)
    assert b1 == (1, "new")
    asset = db.get(NflverseAsset, ("pbp", "pbp:2025"))
    assert asset.state == "staged" and asset.generation == 1 and asset.upstream_sha256 == D1
    load.stage_chunk(db, "pbp", "pbp:2025", 1, 0, [{"a": 1}])
    b2 = _begin(db, digest=D2)
    assert b2 == (2, "restage")
    assert _stage_count(db) == 0


def test_stage_chunk_is_idempotent_and_round_trips(db):
    gen = _begin(db).generation
    rows = [{"d": datetime(2025, 9, 7, 13, 0), "x": None, "n": 1.5, "s": "t"}, {"d": None, "x": 2}]
    load.stage_chunk(db, "pbp", "pbp:2025", gen, 3, rows)
    load.stage_chunk(db, "pbp", "pbp:2025", gen, 3, rows)
    load.stage_chunk(db, "pbp", "pbp:2025", gen, 4, [{"z": 9}])
    got = list(load.read_stage(db, "pbp", "pbp:2025", gen))
    assert got == rows + [{"z": 9}]
    assert isinstance(got[0]["d"], datetime)


def test_large_chunk_slices_keep_order(db):
    gen = _begin(db).generation
    rows = [{"i": i} for i in range(4500)]
    load.stage_chunk(db, "pbp", "pbp:2025", gen, 0, rows)
    assert [r["i"] for r in load.read_stage(db, "pbp", "pbp:2025", gen)] == list(range(4500))


def test_unchanged_digest_for_active_asset(db):
    _begin(db)
    asset = db.get(NflverseAsset, ("pbp", "pbp:2025"))
    asset.state, asset.sha256 = "active", D1
    db.flush()
    assert _begin(db) == (1, "unchanged")
    assert db.get(NflverseAsset, ("pbp", "pbp:2025")).state == "active"
    assert _begin(db, force=True).reason == "restage"


def test_load_never_commits():
    source = (Path(__file__).parent.parent / "src" / "nflverse" / "load.py").read_text(encoding="utf-8")
    assert ".commit(" not in source


# ----------------------------------------------------------------------------- finalize
from src.models import (  # noqa: E402
    NflverseFtnPlay, NflverseGame, NflverseNgs, NflversePlay, NflversePlayer, NflversePlayerStat,
)
from src.nflverse import columns as C  # noqa: E402
from src.nflverse import parse  # noqa: E402

FIX = Path(__file__).parent / "fixtures" / "nflverse"


def _pbp_rows(year=2025):
    return list(parse.parse_pbp(parse.stream_rows(FIX / f"pbp_{year}_excerpt.csv.gz", C.PBP_COLUMNS)))


def _count(db, model):
    return db.execute(select(func.count()).select_from(model)).scalar()


def _import(db, dataset, partition, rows, digest=D1, force=False, total=None):
    b = _begin(db, dataset, partition, digest=digest, total=len(rows) if total is None else total, force=force)
    load.stage_chunk(db, dataset, partition, b.generation, 0, rows)
    return b.generation


def _finalize(db, dataset, partition, gen):
    return load.finalize_generation(db, dataset, partition, gen, now=NOW)


def test_finalize_pbp_activates_asset(db):
    rows = _pbp_rows()
    res = _finalize(db, "pbp", "pbp:2025", _import(db, "pbp", "pbp:2025", rows))
    assert res.inserted == len(rows) and res.deleted == 0 and _count(db, NflversePlay) == len(rows)
    a = db.get(NflverseAsset, ("pbp", "pbp:2025"))
    assert a.state == "active" and a.activated_at == NOW and a.row_count == len(rows) and a.sha256 == D1
    assert _count(db, NflverseStage) == 0
    assert '"inserted"' in a.report_json


def test_reimport_is_idempotent(db):
    rows = _pbp_rows()
    _finalize(db, "pbp", "pbp:2025", _import(db, "pbp", "pbp:2025", rows))
    res = _finalize(db, "pbp", "pbp:2025", _import(db, "pbp", "pbp:2025", rows, force=True))
    assert res.unchanged_digest is True and res.deleted == res.inserted == len(rows)
    assert _count(db, NflversePlay) == len(rows)


def test_correction_replaces_changed_and_drops_removed(db):
    rows = _pbp_rows()
    _finalize(db, "pbp", "pbp:2025", _import(db, "pbp", "pbp:2025", rows))
    fixed = [dict(r) for r in rows[:-1]]
    fixed[0]["epa"] = 9.25
    key = (fixed[0]["game_id"], fixed[0]["play_id"])
    gone = (rows[-1]["game_id"], rows[-1]["play_id"])
    _finalize(db, "pbp", "pbp:2025", _import(db, "pbp", "pbp:2025", fixed, digest=D2))
    assert db.get(NflversePlay, key).epa == 9.25
    assert db.get(NflversePlay, gone) is None
    assert _count(db, NflversePlay) == len(fixed)


def test_bad_count_leaves_previous_generation(db):
    rows = _pbp_rows()
    _finalize(db, "pbp", "pbp:2025", _import(db, "pbp", "pbp:2025", rows))
    before = _count(db, NflversePlay)
    gen = _import(db, "pbp", "pbp:2025", rows[:-2], digest=D2, total=len(rows))
    with pytest.raises(ValueError, match="count"):
        _finalize(db, "pbp", "pbp:2025", gen)
    assert _count(db, NflversePlay) == before


def test_duplicate_keys_and_foreign_season_rejected(db):
    rows = _pbp_rows()
    with pytest.raises(ValueError, match="duplicate"):
        _finalize(db, "pbp", "pbp:2025", _import(db, "pbp", "pbp:2025", rows + [rows[0]]))
    other = dict(rows[0], season=2024)
    with pytest.raises(ValueError, match="outside season"):
        _finalize(db, "pbp", "pbp:2025", _import(db, "pbp", "pbp:2025", [other], digest=D2))
    assert _count(db, NflversePlay) == 0


def test_swap_scope_per_season_and_whole_tables(db):
    old, new = _pbp_rows(2016), _pbp_rows(2025)
    _finalize(db, "pbp", "pbp:2016", _import(db, "pbp", "pbp:2016", old))
    _finalize(db, "pbp", "pbp:2025", _import(db, "pbp", "pbp:2025", new))
    assert _count(db, NflversePlay) == len(old) + len(new)
    _finalize(db, "pbp", "pbp:2025", _import(db, "pbp", "pbp:2025", new[:1], digest=D2))
    assert _count(db, NflversePlay) == len(old) + 1

    ngs = []
    for fam in ("passing", "receiving", "rushing"):
        ngs += [dict(r, _family=fam) for r in parse.parse_ngs(
            parse.stream_rows(FIX / f"ngs_{fam}_excerpt.csv", parse.ngs_wanted(fam)), fam)]
    _finalize(db, "ngs", "ngs:all", _import(db, "ngs", "ngs:all", ngs))
    assert _count(db, NflverseNgs) == len(ngs)
    _finalize(db, "ngs", "ngs:all", _import(db, "ngs", "ngs:all", ngs[:2], digest=D2))
    assert _count(db, NflverseNgs) == 2

    ref = [dict(r, _file="players") for r in parse.parse_players(parse.stream_rows(FIX / "players_excerpt.csv", C.PLAYERS_COLUMNS))]
    ref += [dict(r, _file="games") for r in parse.parse_games(parse.stream_rows(FIX / "games_excerpt.csv", C.GAMES_COLUMNS))]
    _finalize(db, "ref", "ref:all", _import(db, "ref", "ref:all", ref))
    assert _count(db, NflversePlayer) > 0 and _count(db, NflverseGame) > 0
    assert _count(db, NflversePlayer) + _count(db, NflverseGame) == len(ref)


def test_stats_tags_dropped_and_ftn_isolated(db):
    stats = [dict(r, _file="reg") for r in parse.parse_stats(
        parse.stream_rows(FIX / "stats_player_reg_2025_excerpt.csv", parse.stats_wanted("season")), "REG", "season")]
    _finalize(db, "stats", "stats:2025", _import(db, "stats", "stats:2025", stats))
    assert _count(db, NflversePlayerStat) == len(stats)
    ftn = list(parse.parse_ftn(parse.stream_rows(FIX / "ftn_charting_2025_excerpt.csv", C.FTN_COLUMNS)))
    res = _finalize(db, "ftn", "ftn:2025", _import(db, "ftn", "ftn:2025", ftn))
    assert _count(db, NflverseFtnPlay) == len(ftn) == res.inserted and _count(db, NflversePlay) == 0
    assert not hasattr(NflversePlay, "n_blitzers")
    assert res.report["by_table"] == {"nflverse_ftn_plays": len(ftn)}
