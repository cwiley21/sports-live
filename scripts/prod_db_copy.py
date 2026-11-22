#!/usr/bin/env python3
"""Guarded helper to copy the local database to a remote production Postgres.

The remote URL is read ONLY from the environment variable RAILWAY_DATABASE_PUBLIC_URL.
It is never accepted on the command line, never printed unredacted and never written
to disk. Every remote subcommand requires --confirm-host with the exact host of that
URL, and refuses local or Docker-internal hosts.

Subcommands: dump, restore, analyze, purge-sportradar, verify, counts.
Run from the repo root; requires Docker.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

REPO = Path(__file__).resolve().parents[1]
URL_ENV = "RAILWAY_DATABASE_PUBLIC_URL"
IMAGE_TAG = "nfl-live-api:prod-copy"
PG_IMAGE = "postgres:17"
DUMP_NAME = "nfl_live.dump"
LOCAL_DB_USER = "nfl_live"
LOCAL_DB_NAME = "nfl_live"
BLOCKED_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0", "host.docker.internal", "db"}
COUNT_TABLES = ["games", "players", "team_game_stats", "analytics_values"]


class GuardError(Exception):
    pass


def parse_target(url: str | None) -> dict:
    if not url:
        raise GuardError(f"{URL_ENV} is not set")
    parts = urlsplit(url)
    if parts.scheme not in ("postgresql", "postgres"):
        raise GuardError("URL scheme must be postgresql:// or postgres://")
    return {
        "host": parts.hostname or "",
        "port": parts.port or 5432,
        "user": unquote(parts.username or ""),
        "password": unquote(parts.password or ""),
        "dbname": parts.path.lstrip("/"),
    }


def redact(url: str | None) -> str:
    if not url:
        return "<unset>"
    try:
        t = parse_target(url)
    except GuardError:
        return "<invalid url>"
    return f"postgresql://{t['user']}:***@{t['host']}:{t['port']}/{t['dbname']}"


def assert_remote_target(url: str | None, confirm_host: str | None) -> dict:
    t = parse_target(url)
    host = t["host"].lower()
    if not host:
        raise GuardError("URL has no host")
    if host in BLOCKED_HOSTS:
        raise GuardError(f"host rule: '{host}' is a local or Docker-internal host")
    if "." not in host:
        raise GuardError("host rule: host has no dot (looks like an internal name)")
    if not confirm_host or confirm_host.strip().lower() != host:
        raise GuardError("--confirm-host must exactly equal the URL host")
    return t


def build_restore_cmd(dump_path: str, target: dict, rerun: bool = False) -> list[str]:
    cmd = ["docker", "run", "--rm", "-e", "PGPASSWORD", "-v", f"{dump_path}:/in/{DUMP_NAME}:ro",
           PG_IMAGE, "pg_restore", "--no-owner", "--no-acl", "-j", "4"]
    if rerun:
        cmd += ["--clean", "--if-exists"]
    cmd += ["-h", target["host"], "-p", str(target["port"]), "-U", target["user"],
            "-d", target["dbname"], f"/in/{DUMP_NAME}"]
    return cmd


def build_psql_cmd(target: dict, sql: str) -> list[str]:
    return ["docker", "run", "--rm", "-e", "PGPASSWORD", PG_IMAGE, "psql", "-h", target["host"],
            "-p", str(target["port"]), "-U", target["user"], "-d", target["dbname"],
            "-v", "ON_ERROR_STOP=1", "-At", "-c", sql]


def build_purge_cmd(image: str = IMAGE_TAG) -> list[str]:
    # The URL is forwarded by variable name only; it never appears in this argv.
    # --db-url is a GLOBAL admin option and must precede the subcommand.
    return ["docker", "run", "--rm", "-e", "DATABASE_URL", "-e", "SPORTRADAR_ENABLED=false",
            "--entrypoint", "sh", image, "-c",
            'exec python -m src.admin --db-url "$DATABASE_URL" purge-sportradar --yes']


def build_alembic_cmd(image: str = IMAGE_TAG) -> list[str]:
    return ["docker", "run", "--rm", "-e", "DATABASE_URL", "-e", "SPORTRADAR_ENABLED=false",
            "--entrypoint", "sh", image, "-c", "exec alembic current"]


def _env_for(url: str, target: dict) -> dict:
    env = dict(os.environ)
    env["PGPASSWORD"] = target["password"]
    env["DATABASE_URL"] = url
    env["MSYS_NO_PATHCONV"] = "1"
    return env


def _run(cmd, env=None, capture=False) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, env=env, text=True, capture_output=capture)


def ensure_image() -> None:
    have = _run(["docker", "image", "inspect", IMAGE_TAG], capture=True)
    if have.returncode != 0:
        print(f"building {IMAGE_TAG} ...")
        r = _run(["docker", "build", "-t", IMAGE_TAG, str(REPO)])
        if r.returncode != 0:
            raise SystemExit("FAIL: image build failed")


def _guard(args) -> tuple[str, dict]:
    url = os.environ.get(URL_ENV)
    try:
        t = assert_remote_target(url, getattr(args, "confirm_host", None))
    except GuardError as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        raise SystemExit(2)
    print(f"target: {redact(url)}")
    return url, t


def _local_db_container() -> str:
    r = _run(["docker", "compose", "ps", "-q", "db"], capture=True)
    cid = (r.stdout or "").strip().splitlines()
    if r.returncode != 0 or not cid:
        raise SystemExit("FAIL: local db container not found via docker compose (is it running?)")
    return cid[0]


def cmd_dump(args) -> int:
    dest = REPO / DUMP_NAME
    if dest.exists() and not args.overwrite:
        print(f"REFUSED: {dest.name} exists; pass --overwrite", file=sys.stderr)
        return 2
    print("Reminder: stop the local app/scheduler first. The dump file is git-ignored; do not share it.")
    cid = _local_db_container()
    inner = f"/tmp/{DUMP_NAME}"
    r = _run(["docker", "exec", cid, "pg_dump", "--format=custom", "--no-owner", "--no-acl",
              "-U", LOCAL_DB_USER, "-d", LOCAL_DB_NAME, "-f", inner])
    if r.returncode == 0:
        r = _run(["docker", "cp", f"{cid}:{inner}", str(dest)], env={**os.environ, "MSYS_NO_PATHCONV": "1"})
        _run(["docker", "exec", cid, "rm", "-f", inner])
    print("PASS: dump written" if r.returncode == 0 else "FAIL: dump")
    return r.returncode


def cmd_restore(args) -> int:
    url, t = _guard(args)
    dump = REPO / DUMP_NAME
    if not dump.exists():
        print(f"FAIL: {DUMP_NAME} not found; run dump first", file=sys.stderr)
        return 1
    r = _run(build_restore_cmd(str(dump), t, args.rerun), env=_env_for(url, t))
    print("PASS: restore finished" if r.returncode == 0 else f"FAIL: pg_restore rc={r.returncode}")
    return r.returncode


def cmd_analyze(args) -> int:
    url, t = _guard(args)
    r = _run(build_psql_cmd(t, "ANALYZE;"), env=_env_for(url, t))
    print("PASS: analyze" if r.returncode == 0 else "FAIL: analyze")
    return r.returncode


def cmd_purge(args) -> int:
    url, t = _guard(args)
    ensure_image()
    r = _run(build_purge_cmd(), env=_env_for(url, t))
    print("PASS: purge-sportradar" if r.returncode == 0 else f"FAIL: purge rc={r.returncode}")
    return r.returncode


def _scalar(url, t, sql) -> str:
    r = _run(build_psql_cmd(t, sql), env=_env_for(url, t), capture=True)
    if r.returncode != 0:
        raise SystemExit("FAIL: query failed")
    return (r.stdout or "").strip()


def cmd_verify(args) -> int:
    url, t = _guard(args)
    ensure_image()
    ok = True
    print("version:", _scalar(url, t, "SELECT version()"))
    a = _run(build_alembic_cmd(), env=_env_for(url, t), capture=True)
    head = a.returncode == 0 and "(head)" in (a.stdout or "") + (a.stderr or "")
    print("alembic at head:", "PASS" if head else "FAIL")
    ok &= head
    checks = {
        "analytics_values source_key=sportradar":
            "SELECT count(*) FROM analytics_values WHERE source_key='sportradar'",
        "provider_jobs provider=sportradar": "SELECT count(*) FROM provider_jobs WHERE provider='sportradar'",
        "provider_health provider=sportradar": "SELECT count(*) FROM provider_health WHERE provider='sportradar'",
    }
    for label, sql in checks.items():
        n = _scalar(url, t, sql)
        good = n == "0"
        ok &= good
        print(f"{label}: {n} {'PASS' if good else 'FAIL'}")
    for tbl in COUNT_TABLES:
        print(f"rows {tbl}: {_scalar(url, t, f'SELECT count(*) FROM {tbl}')}")
    print("PASS: verify" if ok else "FAIL: verify")
    return 0 if ok else 1


def cmd_counts(args) -> int:
    sql = " UNION ALL ".join(f"SELECT '{x}', count(*) FROM {x}" for x in COUNT_TABLES)
    if args.target == "local":
        cid = _local_db_container()
        r = _run(["docker", "exec", cid, "psql", "-U", LOCAL_DB_USER, "-d", LOCAL_DB_NAME, "-At", "-c", sql],
                 capture=True)
    else:
        url, t = _guard(args)
        r = _run(build_psql_cmd(t, sql), env=_env_for(url, t), capture=True)
    print(r.stdout or "", end="")
    print("PASS: counts" if r.returncode == 0 else "FAIL: counts")
    return r.returncode


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("dump")
    d.add_argument("--overwrite", action="store_true")
    d.set_defaults(fn=cmd_dump)
    for name, fn in (("restore", cmd_restore), ("analyze", cmd_analyze),
                     ("purge-sportradar", cmd_purge), ("verify", cmd_verify)):
        p = sub.add_parser(name)
        p.add_argument("--confirm-host", default=None)
        if name == "restore":
            p.add_argument("--rerun", action="store_true", help="pass --clean --if-exists to pg_restore")
        p.set_defaults(fn=fn)
    c = sub.add_parser("counts")
    c.add_argument("--target", choices=["local", "remote"], required=True)
    c.add_argument("--confirm-host", default=None)
    c.set_defaults(fn=cmd_counts)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
