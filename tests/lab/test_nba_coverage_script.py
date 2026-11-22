"""The NBA coverage script reports per-season counts and cannot write (plan 15.1-09 Task 1)."""
import io

import pytest
from sqlalchemy.exc import InternalError, DBAPIError
from sqlalchemy.orm import sessionmaker

from scripts import lab_nba_coverage as cov
from src.models import Game
from tests.lab._nba_helpers import seed_nba_seasons


def test_importing_the_script_does_no_work():
    assert callable(cov.main)


def test_main_prints_one_row_per_seeded_season(lab_db, pg_db_engine):
    seed_nba_seasons(lab_db, [2019, 2020, 2021])
    factory = sessionmaker(bind=pg_db_engine, expire_on_commit=False)
    buf = io.StringIO()
    assert cov.main(factory, buf) == 0
    lines = buf.getvalue().splitlines()
    season_rows = [ln.split() for ln in lines[1:] if ln.strip()[:4].isdigit() and len(ln.split()) == 6]
    assert [r[0] for r in season_rows] == ["2019", "2020", "2021"]
    for r in season_rows:
        assert int(r[1]) == 180 and int(r[2]) == 180  # 60 days x 3 games
        assert int(r[3]) == 360 and int(r[4]) == 360   # two team rows per game, all with possessions
    assert "No season has 300" in buf.getvalue()


def test_a_write_inside_the_read_only_transaction_raises(lab_db, pg_db_engine):
    seed_nba_seasons(lab_db, [2019])
    factory = sessionmaker(bind=pg_db_engine, expire_on_commit=False)
    session = factory()
    try:
        cov.collect_coverage(session)
        session.add(Game(espn_id="write-attempt", sport="nba", season=2019, season_type=2))
        with pytest.raises((InternalError, DBAPIError)) as exc:
            session.flush()
        assert "read-only" in str(exc.value).lower()
    finally:
        session.rollback()
        session.close()
