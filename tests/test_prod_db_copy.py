import importlib.util
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "prod_db_copy_under_test", Path(__file__).resolve().parents[1] / "scripts" / "prod_db_copy.py")
mod = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(mod)

SCHEME = "postgresql"
URL = f"{SCHEME}://app_user:s3cretpw@example.proxy.rlwy.net:5432/appdb"


def test_parse_and_redact():
    t = mod.parse_target(URL)
    assert t["host"] == "example.proxy.rlwy.net" and t["port"] == 5432
    r = mod.redact(URL)
    assert "s3cretpw" not in r and "example.proxy.rlwy.net" in r


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "::1", "0.0.0.0",
                                  "host.docker.internal", "db", "internalname"])
def test_blocked_hosts(host):
    h = f"[{host}]" if ":" in host else host
    with pytest.raises(mod.GuardError):
        mod.assert_remote_target(f"{SCHEME}://u:p@{h}:5432/d", host)


def test_missing_or_bad_url():
    with pytest.raises(mod.GuardError):
        mod.assert_remote_target(None, "x.y")
    with pytest.raises(mod.GuardError):
        mod.assert_remote_target("", "x.y")
    with pytest.raises(mod.GuardError):
        mod.assert_remote_target("mysql://u:p@example.com/d", "example.com")


def test_confirm_host_must_match():
    with pytest.raises(mod.GuardError) as e:
        mod.assert_remote_target(URL, "other.example.com")
    assert "s3cretpw" not in str(e.value)
    with pytest.raises(mod.GuardError):
        mod.assert_remote_target(URL, None)
    assert mod.assert_remote_target(URL, "EXAMPLE.proxy.rlwy.net")["host"] == "example.proxy.rlwy.net"


def test_purge_command_shape():
    cmd = mod.build_purge_cmd()
    joined = " ".join(cmd)
    assert "purge-sportradar" in joined and "--yes" in joined and "--db-url" in joined
    # --db-url is global: it must precede the subcommand
    assert joined.index("--db-url") < joined.index("purge-sportradar")
    assert "SPORTRADAR_ENABLED=false" in cmd
    assert "ENVIRONMENT" not in joined.replace("SPORTRADAR_ENABLED", "")
    assert "DATABASE_URL" in cmd and "s3cretpw" not in joined and "://" not in joined


def test_restore_command():
    t = mod.parse_target(URL)
    cmd = mod.build_restore_cmd("/x/nfl_live.dump", t)
    assert "postgres:17" in cmd and "pg_restore" in cmd
    assert "--no-owner" in cmd and "--no-acl" in cmd and "--clean" not in cmd
    assert "s3cretpw" not in " ".join(cmd)
    assert "--clean" in mod.build_restore_cmd("/x/nfl_live.dump", t, rerun=True)


def test_guard_exit_code_2_without_env(monkeypatch):
    monkeypatch.delenv(mod.URL_ENV, raising=False)
    with pytest.raises(SystemExit) as e:
        mod.main(["purge-sportradar", "--confirm-host", "localhost"])
    assert e.value.code == 2
