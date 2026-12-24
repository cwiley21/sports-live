"""Phase 25.1 plan 01: participation coverage columns and their migration."""
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect
from sqlalchemy.pool import NullPool

from src.core.migrations import alembic_config
from tests import _pgadmin
from tests._pgdb import pg_engine

NEW = ("number_of_pass_rushers", "defense_man_zone_type")


def _has_new(insp):
    cols = {c["name"]: c for c in insp.get_columns("nflverse_participation")}
    return all(n in cols and cols[n]["nullable"] for n in NEW)


def _has_none(insp):
    return not (set(NEW) & {c["name"] for c in insp.get_columns("nflverse_participation")})


def test_schema_on_test_db():
    assert _has_new(inspect(pg_engine()))


def test_single_head_and_parent():
    script = ScriptDirectory.from_config(alembic_config("postgresql://x/y"))
    assert script.get_heads() == ["p31_id_map"]
    assert script.get_revision("p25_1_cov").down_revision == "p22_nfl_data"


def test_migration_round_trip():
    from alembic import command

    name = _pgadmin.create_test_database()
    try:
        url = _pgadmin.test_database_url(name)
        cfg = alembic_config(url)
        engine = create_engine(url, poolclass=NullPool)
        try:
            command.upgrade(cfg, "head")
            assert _has_new(inspect(engine))
            command.downgrade(cfg, "p22_nfl_data")
            assert _has_none(inspect(engine))
            command.upgrade(cfg, "head")
            assert _has_new(inspect(engine))
        finally:
            engine.dispose()
    finally:
        _pgadmin.drop_test_database(name)
