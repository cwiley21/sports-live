from datetime import datetime
from pathlib import Path

from sqlalchemy import text

import pytest

from src.admin import cli
from src.config.settings import settings
from src.models import AnalyticsValue
from tests._pgdb import file_engine, session_factory

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 11, 12, 12, 0, 0)


@pytest.fixture(autouse=True)
def _disabled(monkeypatch):
    # A developer .env may have Sportradar on; these tests cover the disabled path.
    monkeypatch.setattr(settings, "sportradar_enabled", False)


def _cli(tmp_path, *args):
    # Keep credentials out of rewritten assertion expressions and failure reprs.
    url = file_engine(tmp_path).url.render_as_string(hide_password=False)
    return cli.main(["--db-url", url, *args])


def _seed(tmp_path):
    engine = file_engine(tmp_path)
    with session_factory(engine)() as s:
        for i, src in enumerate(("sportradar", "sportradar", "nflverse")):
            s.add(AnalyticsValue(
                metric_key="m", calc_version=1, source_key=src, sport="nba", entity_type="player",
                entity_key=f"e{i}", scope="season", period_key="2026", version=1, value_num=1.0,
                content_hash="h", fetched_at=NOW, available_at=NOW))
        s.commit()
    return engine


def _count(engine, where):
    with engine.connect() as c:
        return c.execute(text(f"SELECT COUNT(*) FROM analytics_values WHERE {where}")).scalar()


def test_requires_yes(tmp_path, capsys):
    engine = _seed(tmp_path)
    assert _cli(tmp_path, "purge-sportradar") == 2
    err = capsys.readouterr().err
    assert "This cannot be undone." in err
    assert _count(engine, "source_key='sportradar'") == 2
    engine.dispose()


def test_purge_with_yes(tmp_path, capsys):
    engine = _seed(tmp_path)
    assert _cli(tmp_path, "purge-sportradar", "--yes") == 0
    out = capsys.readouterr().out
    assert "This cannot be undone." in out
    assert "OK: purged 2" in out
    assert _count(engine, "source_key='sportradar'") == 0
    assert _count(engine, "source_key='nflverse'") == 1
    engine.dispose()


def test_purge_empty_db(tmp_path, capsys):
    engine = file_engine(tmp_path)
    assert _cli(tmp_path, "purge-sportradar", "--yes") == 0
    assert "OK: purged 0" in capsys.readouterr().out
    engine.dispose()


def test_no_http_route_references_purge():
    files = [ROOT / "main.py", *(ROOT / "src/api").rglob("*.py")]
    for f in files:
        text_ = f.read_text(encoding="utf-8")
        assert "purge_sportradar_data" not in text_, f
        assert "purge-sportradar" not in text_, f


def test_purge_refused_while_enabled(tmp_path, capsys, monkeypatch):
    """WR-08: purging while enabled would be undone by the next daily check."""
    engine = _seed(tmp_path)
    monkeypatch.setattr(settings, "sportradar_enabled", True)
    assert _cli(tmp_path, "purge-sportradar", "--yes") == 2
    err = capsys.readouterr().err
    assert "SPORTRADAR_ENABLED=false" in err and "--force" in err
    assert _count(engine, "source_key='sportradar'") == 2
    assert _cli(tmp_path, "purge-sportradar", "--yes", "--force") == 0
    assert "OK: purged 2" in capsys.readouterr().out
    assert _count(engine, "source_key='sportradar'") == 0
    engine.dispose()


def test_force_without_yes_still_refused(tmp_path, capsys, monkeypatch):
    engine = _seed(tmp_path)
    monkeypatch.setattr(settings, "sportradar_enabled", True)
    assert _cli(tmp_path, "purge-sportradar", "--force") == 2
    assert _count(engine, "source_key='sportradar'") == 2
    engine.dispose()
