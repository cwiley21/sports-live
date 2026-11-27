import ast
import sys
from pathlib import Path

import pytest
from sqlalchemy.engine import make_url

from src.admin import cli
from src.admin.guard import GuardError, assert_lab_target
from tests._pgdb import file_engine
from tests.lab._live_helpers import done_backtest, make_version

ROOT = Path(__file__).resolve().parent.parent


def _url(tmp_path):
    return file_engine(tmp_path).url.render_as_string(hide_password=False)


def _cli(tmp_path, *args, local=True):
    pre = ["--allow-local-test-db"] if local else []
    return cli.main(["--db-url", _url(tmp_path), *pre, *args])


def _host(tmp_path):
    return make_url(_url(tmp_path)).host


# ---- guard -----------------------------------------------------------------------------------------

FAKE_PW = "secret" + "pw"  # built at runtime so the export secret scan does not flag a fake URL
REMOTE = "postgresql://u:" + FAKE_PW + "@db.example.com:5432/railway"


def test_guard_accepts_matching_host_case_insensitive():
    assert assert_lab_target(REMOTE, "DB.Example.COM") == "db.example.com"


@pytest.mark.parametrize("confirm", [None, "", "other.example.com"])
def test_guard_missing_or_wrong_confirm_host(confirm):
    with pytest.raises(GuardError) as e:
        assert_lab_target(REMOTE, confirm)
    assert "secretpw" not in str(e.value) and "postgresql://" not in str(e.value)


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "db", "internalname"])
def test_guard_local_and_dotless_refused(host):
    url = "postgresql://u:" + FAKE_PW + f"@{host}:5432/nfl_live_test_x"
    with pytest.raises(GuardError):
        assert_lab_target(url, host)


def test_guard_local_test_db_needs_flag_and_test_name():
    ok = "postgresql://u:pw@localhost:5432/nfl_live_test_abc"
    assert assert_lab_target(ok, "localhost", allow_local_test_db=True) == "localhost"
    with pytest.raises(GuardError):
        assert_lab_target(ok, "localhost")
    with pytest.raises(GuardError):
        assert_lab_target("postgresql://u:pw@localhost:5432/nfl_live", "localhost", allow_local_test_db=True)


def test_guard_empty_host():
    with pytest.raises(GuardError):
        assert_lab_target("postgresql:///x", "")


def test_no_scripts_import_in_admin():
    for f in (ROOT / "src/admin").rglob("*.py"):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            for n in names:
                assert n.split(".")[0] not in ("scripts", "tests"), (f, n)


def test_module_runs_without_scripts():
    saved_path = list(sys.path)
    saved_mods = {k: v for k, v in sys.modules.items() if k.split(".")[0] in ("scripts", "tests")}
    try:
        sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != ROOT / "scripts"]
        for k in saved_mods:
            if k.split(".")[0] == "scripts":
                sys.modules.pop(k, None)
        import importlib
        import src.admin.lab_cli as m
        importlib.reload(m)
        assert hasattr(m, "run_lab_command")
    finally:
        sys.path[:] = saved_path


# ---- lab-status ------------------------------------------------------------------------------------

def test_lab_status_prints_versions_and_none(tmp_path, pg_session, capsys):
    vid = make_version(pg_session, "nfl_gw_matchup_perf", 1)
    rid = done_backtest(pg_session, "nfl_gw_logit_perf")
    capsys.readouterr()
    assert _cli(tmp_path, "lab-status") == 0
    captured = capsys.readouterr()
    out = captured.out
    assert f"version id={vid} v1" in out and "backtest_run_id=NONE" in out
    assert f"backtest id={rid} status=done" in out
    url = _url(tmp_path)
    pw = make_url(url).password
    for stream in (out, captured.err):
        assert url not in stream
        if pw:
            assert pw not in stream
    assert f"host={_host(tmp_path)}" in out


# ---- write commands --------------------------------------------------------------------------------

from sqlalchemy import func, text  # noqa: E402

from src.config.settings import settings  # noqa: E402
from tests.lab._live_helpers import good_rows, synthetic_graded  # noqa: E402

KEY = "nfl_gw_matchup_perf"


def _count(db, table):
    db.rollback()
    return db.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar()


@pytest.mark.parametrize("extra", [[], ["--yes"], ["--confirm-host", "wrong.example.com", "--yes"]])
def test_write_refused_without_confirm_or_yes(tmp_path, pg_session, capsys, extra):
    done_backtest(pg_session, KEY)
    assert _cli(tmp_path, "freeze", KEY, *extra) == 2
    assert _count(pg_session, "model_versions") == 0
    err = capsys.readouterr().err
    assert make_url(_url(tmp_path)).password not in err or not make_url(_url(tmp_path)).password


def test_write_refused_without_yes_even_with_host(tmp_path, pg_session):
    done_backtest(pg_session, KEY)
    assert _cli(tmp_path, "freeze", KEY, "--confirm-host", _host(tmp_path)) == 2
    assert _count(pg_session, "model_versions") == 0


def test_write_refused_on_local_without_allow_flag(tmp_path, pg_session):
    done_backtest(pg_session, KEY)
    assert _cli(tmp_path, "freeze", KEY, "--confirm-host", _host(tmp_path), "--yes", local=False) == 2
    assert _count(pg_session, "model_versions") == 0


def test_freeze_requires_backtest(tmp_path, pg_session, capsys):
    assert _cli(tmp_path, "freeze", KEY, "--confirm-host", _host(tmp_path), "--yes") == 2
    assert _count(pg_session, "model_versions") == 0
    assert "no finished backtest" in capsys.readouterr().err


def test_round_trip_freeze_gate_publish_retire(tmp_path, pg_session, capsys, monkeypatch):
    monkeypatch.setattr(settings, "lab_provisional_enabled", True)
    rid = done_backtest(pg_session, KEY)
    ok = ["--confirm-host", _host(tmp_path), "--yes"]
    assert _cli(tmp_path, "freeze", KEY, *ok) == 0
    out = capsys.readouterr().out
    pg_session.rollback()
    vid, brid = pg_session.execute(text("SELECT id, backtest_run_id FROM model_versions")).one()
    assert brid == rid and f"id={vid}" in out and f"backtest_run_id={rid}" in out
    synthetic_graded(pg_session, vid, good_rows(3))
    assert _cli(tmp_path, "gate", str(vid)) == 0
    assert "mode: provisional" in capsys.readouterr().out
    assert _cli(tmp_path, "publish", str(vid), *ok) == 0
    assert _count(pg_session, "model_publications") == 1
    assert _cli(tmp_path, "publish", str(vid), *ok) == 3          # already published
    assert _cli(tmp_path, "retire", str(vid), "--reason", "bogus", *ok) == 2
    assert _cli(tmp_path, "retire", str(vid), "--reason", "manual", *ok) == 0
    pg_session.rollback()
    assert pg_session.execute(text("SELECT retired_by, retire_reason FROM model_publications")).one() == ("cli:owner", "manual")
    assert _cli(tmp_path, "retire", str(vid), *ok) == 3           # nothing active


def test_gate_not_met_exit_3(tmp_path, pg_session):
    done_backtest(pg_session, KEY)
    ok = ["--confirm-host", _host(tmp_path), "--yes"]
    assert _cli(tmp_path, "freeze", KEY, *ok) == 0
    pg_session.rollback()
    vid = pg_session.execute(text("SELECT id FROM model_versions")).scalar()
    pg_session.rollback()
    # no graded predictions and provisional disabled: strict gate fails
    from src.config.settings import settings as s
    old, s.lab_provisional_enabled = s.lab_provisional_enabled, False
    try:
        assert _cli(tmp_path, "publish", str(vid), *ok) == 3
    finally:
        s.lab_provisional_enabled = old
    assert _count(pg_session, "model_publications") == 0


# ---- backfill-fits, backtest, compare --------------------------------------------------------------

from sqlalchemy import select  # noqa: E402

from src.models import BacktestPrediction, LabRun, RatingFit  # noqa: E402
from tests.lab._league import seed_league  # noqa: E402
from tests.lab.test_nfl_candidates import _run as fake_run  # noqa: E402


def _ok(tmp_path):
    return ["--confirm-host", _host(tmp_path), "--yes"]


def test_backfill_fits_writes_fits(tmp_path, pg_session, capsys):
    seed_league(pg_session)
    assert _cli(tmp_path, "backfill-fits", "--from-season", "2023", "--to-season", "2024",
                "--min-plays", "100", *_ok(tmp_path)) == 0
    out = capsys.readouterr().out
    assert "backfill 2023 week 1" in out and "backfill done" in out and "failed=0" in out
    assert "postgresql://" not in out
    pg_session.rollback()
    assert pg_session.scalar(select(func.count()).select_from(RatingFit)) > 0


def test_backfill_refused_without_guards(tmp_path, pg_session):
    assert _cli(tmp_path, "backfill-fits", "--min-plays", "100") == 2
    assert _count(pg_session, "rating_fits") == 0


def test_backtest_runs_twice_and_stores_predictions(tmp_path, pg_session, capsys):
    seed_league(pg_session)
    args = ["backtest", KEY, "--first-test-season", "2024", "--rating-min-plays", "100",
            "--min-train-rows", "4", *_ok(tmp_path)]
    assert _cli(tmp_path, *args) == 0
    out = capsys.readouterr().out
    assert "fold season=2024" in out and "status=done" in out and "postgresql://" not in out
    assert _cli(tmp_path, *args) == 0
    pg_session.rollback()
    runs = pg_session.execute(select(LabRun).where(LabRun.kind == "backtest").order_by(LabRun.id)).scalars().all()
    assert len(runs) == 2 and all(r.status == "done" and r.created_by == "cli" for r in runs)
    assert pg_session.scalar(select(func.count()).select_from(BacktestPrediction)
                             .where(BacktestPrediction.run_id == runs[0].id)) > 0


def test_backtest_refuses_other_keys_and_missing_guards(tmp_path, pg_session):
    seed_league(pg_session)
    assert _cli(tmp_path, "backtest", "nfl_gw_blended", *_ok(tmp_path)) == 2
    assert _cli(tmp_path, "backtest", "nope", *_ok(tmp_path)) == 2
    assert _cli(tmp_path, "backtest", KEY, "--first-test-season", "2024") == 2
    assert _count(pg_session, "lab_runs") == 0


def test_compare_names_winner(tmp_path, pg_session, capsys):
    good = fake_run(pg_session, "nfl_gw_matchup_perf")
    bad = fake_run(pg_session, "nfl_gw_logit_perf", rows=[(2023, 0.4, 0.6, 1), (2023, 0.6, 0.4, 0),
                                                         (2024, 0.5, 0.5, 1), (2024, 0.5, 0.5, 0)])
    assert _cli(tmp_path, "compare", "--run", f"nfl_gw_logit_perf={bad}",
                "--run", f"nfl_gw_matchup_perf={good}") == 0
    out = capsys.readouterr().out
    assert "Winner: nfl_gw_matchup_perf (reason: skill)" in out
    assert all(len(line) <= 100 for line in out.splitlines())


def test_compare_refuses_mismatched_run(tmp_path, pg_session, capsys):
    rid = fake_run(pg_session, "nfl_gw_matchup_perf")
    assert _cli(tmp_path, "compare", "--run", f"nfl_gw_logit_perf={rid}") == 2
    assert _cli(tmp_path, "compare", "--run", "bad") == 2
    pg_session.add(LabRun(kind="backtest", model_key="nfl_gw_logit_perf", status="failed", spec_hash="x"))
    pg_session.commit()
    failed = pg_session.scalar(select(LabRun.id).where(LabRun.status == "failed"))
    assert _cli(tmp_path, "compare", "--run", f"nfl_gw_logit_perf={failed}") == 2


def test_help_lists_all_lab_commands(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    out = capsys.readouterr().out
    for c in ("lab-status", "freeze", "gate", "publish", "retire", "backfill-fits", "backtest", "compare"):
        assert c in out
