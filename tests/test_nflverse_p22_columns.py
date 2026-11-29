"""Phase 22 plan 01: new pbp/ftn columns, participation table, migration, no re-import on deploy."""
from datetime import timedelta
from pathlib import Path

from sqlalchemy import create_engine, inspect, select
from sqlalchemy.pool import NullPool

from src.core.migrations import alembic_config
from src.models import NflverseAsset, ProviderJob
from src.nflverse import columns as COL
from src.nflverse.parse import ParseReport, parse_ftn, parse_pbp, stream_rows
from tests import _pgadmin
from tests._pgdb import pg_engine
from tests.test_nflverse_check import (  # noqa: F401  (env is a fixture)
    STATE, T0, _settle_all_active, env, queued, run_check,
)

FIX = Path(__file__).parent / "fixtures" / "nflverse"
PBP_NEW = ("pass_location", "pass_length", "run_location", "run_gap")
FTN_NEW = ("starting_hash", "n_defense_box", "qb_location")


def test_column_tuples_pinned():
    assert len(COL.PBP_COLUMNS) == 57 and COL.PBP_COLUMNS[-4:] == PBP_NEW
    assert len(COL.FTN_COLUMNS) == 13 and COL.FTN_COLUMNS[-3:] == FTN_NEW


def test_parse_ftn_n_defense_box_guard():
    base = {"nflverse_game_id": "2025_01_A_B", "season": "2025", "week": "1"}
    rows = [dict(base, nflverse_play_id=str(i), n_defense_box=v, starting_hash="L", qb_location="U")
            for i, v in enumerate(("7", "52", None), start=1)]
    report = ParseReport()
    out = list(parse_ftn(rows, report))
    assert [r["n_defense_box"] for r in out] == [7, None, None]
    assert report.ftn_out_of_range == 1
    assert out[0]["starting_hash"] == "L" and out[0]["qb_location"] == "U"
    rows2 = [dict(base, nflverse_play_id="9", n_defense_box="3", starting_hash=None, qb_location=None)]
    assert list(parse_ftn(rows2))[0]["starting_hash"] is None


def test_parse_ftn_fixture_new_columns():
    out = list(parse_ftn(stream_rows(FIX / "ftn_charting_2025_excerpt.csv", COL.FTN_COLUMNS)))
    assert out
    assert all(r["n_defense_box"] is None or 0 <= r["n_defense_box"] <= 11 for r in out)
    assert any(r["n_defense_box"] is not None for r in out)
    assert all(r["starting_hash"] is not None and r["qb_location"] is not None for r in out)


def test_middle_run_has_no_gap():
    rows = list(parse_pbp(stream_rows(FIX / "pbp_2025_excerpt.csv.gz", COL.PBP_COLUMNS)))
    middle = [r for r in rows if r["run_location"] == "middle"]
    sided = [r for r in rows if r["run_location"] in ("left", "right")]
    assert middle and all(r["run_gap"] is None for r in middle)
    assert any(r["run_gap"] is not None for r in sided)


def _assert_new_schema(insp):
    cols = {c["name"]: c for c in insp.get_columns("nflverse_plays")}
    assert all(n in cols and cols[n]["nullable"] for n in PBP_NEW)
    cols = {c["name"]: c for c in insp.get_columns("nflverse_ftn_plays")}
    assert all(n in cols and cols[n]["nullable"] for n in FTN_NEW)
    assert insp.get_pk_constraint("nflverse_participation")["constrained_columns"] == [
        "nflverse_game_id", "play_id"]
    assert {c["name"] for c in insp.get_columns("nflverse_participation")} >= {
        "season", "route", "was_pressure", "defense_coverage_type"}


def test_schema_on_test_db():
    _assert_new_schema(inspect(pg_engine()))


def _absent(insp):
    names = set(insp.get_table_names())
    pbp = {c["name"] for c in insp.get_columns("nflverse_plays")}
    ftn = {c["name"] for c in insp.get_columns("nflverse_ftn_plays")}
    return ("nflverse_participation" not in names and not (set(PBP_NEW) & pbp)
            and not (set(FTN_NEW) & ftn))


def test_migration_round_trip():
    from alembic import command

    name = _pgadmin.create_test_database()
    try:
        url = _pgadmin.test_database_url(name)
        cfg = alembic_config(url)
        engine = create_engine(url, poolclass=NullPool)
        try:
            command.upgrade(cfg, "head")
            _assert_new_schema(inspect(engine))
            command.downgrade(cfg, "p15_1_lab")
            assert _absent(inspect(engine))
            command.upgrade(cfg, "head")
            _assert_new_schema(inspect(engine))
        finally:
            engine.dispose()
    finally:
        _pgadmin.drop_test_database(name)


def test_check_enqueues_nothing_after_column_addition(env):
    """The full wanted set is seeded active at its upstream digest; a check job then finds
    nothing to do. Changed in-season digests would still re-import as before (not tested here)."""
    run_check(env)
    with env() as db:
        assert len(queued(env)) > 0  # non-vacuous: an empty manifest does enqueue every partition
    _settle_all_active(env)
    with env() as db:
        before = {(a.dataset, a.partition): a.sha256 for a in db.scalars(select(NflverseAsset))}
    assert before and all(before.values())
    assert {"pbp", "ftn"} <= {d for d, _ in before}
    run_check(env, T0 + timedelta(days=1))
    assert queued(env) == []
    with env() as db:
        assert db.scalars(select(ProviderJob).where(ProviderJob.job_type != "nflverse_check")).all() == []
        after = {(a.dataset, a.partition): a.sha256 for a in db.scalars(select(NflverseAsset))}
    assert after == before
