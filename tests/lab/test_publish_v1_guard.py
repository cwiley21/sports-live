"""The 2026-11-21 v1 hole: a version frozen with backtest_run_id NULL must never publish from the CLI,
even when a same-spec_hash backtest exists later (publish._backtest_run falls back to it)."""
from sqlalchemy.engine import make_url

from src.admin import cli
from src.config.settings import settings
from tests._pgdb import file_engine
from tests.lab._live_helpers import done_backtest, good_rows, make_version, synthetic_graded

KEY = "nfl_gw_matchup_perf"


def test_publish_refuses_null_backtest(tmp_path, lab_db, capsys, monkeypatch):
    monkeypatch.setattr(settings, "lab_provisional_enabled", True)
    vid = make_version(lab_db, KEY, 1)            # simulates v1: no backtest at freeze time
    done_backtest(lab_db, KEY)                     # same spec_hash backtest finishes later
    synthetic_graded(lab_db, vid, good_rows(3))
    from src.lab import publish as publishing
    assert publishing.evaluate_gate(lab_db, vid)["ok"] is True   # the service-level fallback would allow it
    lab_db.rollback()
    url = file_engine(tmp_path).url.render_as_string(hide_password=False)
    host = make_url(url).host
    rc = cli.main(["--db-url", url, "--allow-local-test-db", "publish", str(vid), "--confirm-host", host, "--yes"])
    assert rc == 2
    assert "no backtest_run_id" in capsys.readouterr().err
    lab_db.rollback()
    assert lab_db.execute(__import__("sqlalchemy").text("SELECT COUNT(*) FROM model_publications")).scalar() == 0
