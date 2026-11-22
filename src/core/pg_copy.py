"""One-time, verified SQLite -> PostgreSQL data copy (Phase 13.1, decision D-04).

    uv run python -m src.core.pg_copy backup  --source nfl-live.db
    uv run python -m src.core.pg_copy preflight --source BACKUP.db --target postgresql+psycopg2://...
    uv run python -m src.core.pg_copy copy      --source BACKUP.db --target ... [--replace --confirm-replace DBNAME]
    uv run python -m src.core.pg_copy verify    --source BACKUP.db --target ...
    uv run python -m src.core.pg_copy apply-repairs --target ... [--source BACKUP.db]

Exit codes: 0 ok, 2 preflight failure, 3 verify failure, 4 usage / other error.

Why it is built this way (the short version for a student reading along):

* Typed copy. Each table is read with ``select(table)`` through the model's own
  ``Table`` objects, so SQLAlchemy turns SQLite's 0/1 into real booleans, text into
  datetimes and JSON text into Python objects; the same typed table then inserts into
  Postgres. We never move raw text, which avoids double-encoded JSON and bool-vs-int
  errors.
* JSON NULL trap. SQLAlchemy's plain JSON type writes Python ``None`` as the JSON value
  ``null``, not SQL NULL. We clone every table and switch JSON columns to
  ``JSON(none_as_null=True)`` for both reading and writing, so SQL NULL stays SQL NULL.
  (A stored JSON text ``null`` also reads back as ``None``, so it lands as SQL NULL; the
  application treats both identically.)
* All or nothing. The whole load is one Postgres transaction, in foreign-key order
  (parents before children), streamed in batches so the biggest tables never sit in
  memory. A failure leaves the target empty. ``--replace`` begins with one TRUNCATE so a
  rerun converges to the same data. Because that TRUNCATE ... CASCADE destroys every row,
  ``--replace`` is refused unless ``--confirm-replace DBNAME`` names the target's
  ``current_database()`` exactly; re-running the old command against the live database
  therefore fails instead of overwriting it with a stale snapshot.
* The source is read-only. The SQLite file is only ever opened through a ``mode=ro`` URI.
  Point this tool at a BACKUP copy, never the live file.
* Proof, not hope. ``verify`` compares row counts, a SHA-256 over every row of every
  table (both sides read through the same typed select and canonicalized), spot checks
  of whole rows, and that each id sequence is ahead of its table's maximum id.
* Identifiers. Table names come only from ``Base.metadata`` and are quoted with the
  dialect's identifier preparer; every value is a bound parameter.
* Reports never contain passwords, and never contain values from ``users`` or
  ``auth_sessions``.

The three one-time repairs that used to run at every startup (identity backfill, the
betting_bankroll legacy delete and the nflverse stale-partition re-queue) are counted in
preflight and applied once, on the target, by ``apply-repairs``.
"""
from __future__ import annotations

import argparse
import decimal
import hashlib
import itertools
import json
import os
import random
import re
import sqlite3
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy import (
    Float, Integer, JSON, MetaData, String, TypeDecorator, bindparam, collate, create_engine, insert,
    select, text,
)
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.dialects import postgresql
from sqlalchemy.pool import NullPool

from src.core.db_engine import create_db_engine
from src.core.migrations import SchemaNotAtHead, assert_schema_at_head
from src.models import Base

EXIT_OK, EXIT_PREFLIGHT, EXIT_VERIFY, EXIT_OTHER = 0, 2, 3, 4
BATCH = 5000
INT32_MIN, INT32_MAX = -(2 ** 31), 2 ** 31 - 1
# Reports must never carry values from these tables (PII, session secrets, OAuth subject ids
# in user_identities that duplicate users.oauth_id); session ids are secrets themselves, so
# that table's keys are hidden too.
PII_VALUE_TABLES = frozenset({"users", "auth_sessions", "user_identities"})
PII_KEY_TABLES = frozenset({"auth_sessions"})
_TRUNC = 80
_PREPARER = postgresql.dialect().identifier_preparer
_SAFE_REGCLASS = re.compile(r'^[A-Za-z0-9_."$]+$')
# (dataset, table, column) of the nflverse stale-season repair.
_STALE_SPECS = (("pbp", "nflverse_plays", "shotgun"), ("stats", "nflverse_player_stats", "passing_yards"))


class TargetNotEmpty(RuntimeError):
    """The target already holds rows and --replace was not given."""


class ReplaceNotConfirmed(RuntimeError):
    """--replace was given without --confirm-replace naming the target database."""


# --------------------------------------------------------------------------- helpers

def quote(name: str) -> str:
    """Quote a table name, but only if it is one of the model tables (injection guard)."""
    if name not in Base.metadata.tables:
        raise ValueError(f"Unknown table name: {name[:60]!r}")
    return _PREPARER.quote(name)


class _FloatAsFloat(TypeDecorator):
    """Float column that always yields a Python float (or None).

    SQLite stores a whole number in an INTEGER-affinity column as an integer even when the
    model types the column as Float (for example ``predictions.wager_amount``). Left alone,
    the source reads ``100`` and PostgreSQL reads ``100.0``: numerically equal, but the
    canonical digest text differs. Coercing on read, on both sides, makes the copy write true
    floats and makes verify compare numerically. Only plain Float columns are wrapped.
    """

    impl = Float
    cache_ok = True

    def process_result_value(self, value, dialect):
        return None if value is None else float(value)


def table_clones() -> dict[str, "object"]:
    """{name: Table} in parent-first order; JSON -> none_as_null, Float -> always-float reads."""
    meta = MetaData()
    clones = {}
    for table in Base.metadata.sorted_tables:
        clone = table.to_metadata(meta)
        for column in clone.columns:
            if isinstance(column.type, JSON):
                column.type = JSON(none_as_null=True)
            elif isinstance(column.type, Float) and not column.type.asdecimal:
                column.type = _FloatAsFloat(precision=column.type.precision)
        clones[table.name] = clone
    return clones


def open_source(path) -> Engine:
    """Read-only SQLAlchemy engine on a SQLite file (mode=ro; any write raises)."""
    p = Path(path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"SQLite source file not found: {p}")
    uri = p.as_uri() + "?mode=ro"
    return create_engine("sqlite://", creator=lambda: sqlite3.connect(uri, uri=True), poolclass=NullPool)


def _default_backup_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    root = Path(base) if base else Path.home() / ".local" / "share"
    return root / "nfl-live" / "backups"


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _utc_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _pk_columns(clone):
    return list(clone.primary_key.columns)


def _pk_repr(table_name: str, clone, row) -> str:
    if table_name in PII_KEY_TABLES:
        return "<hidden>"
    return ",".join(repr(row._mapping[c.key]) for c in _pk_columns(clone))[:_TRUNC]


def _order_by(clone, dialect_name: str):
    cols = _pk_columns(clone) or [c for c in clone.columns if not isinstance(c.type, JSON)]
    out = []
    for col in cols:
        expr = col
        # Postgres sorts text by locale, SQLite by bytes. Collate "C" (bytewise) so both
        # sides produce the same row order and therefore the same digest.
        if dialect_name == "postgresql" and isinstance(col.type, String):
            expr = collate(col, "C")
        out.append(expr.asc().nulls_first())
    return out


def _count(conn, name: str) -> int:
    return conn.execute(text(f"SELECT COUNT(*) FROM {quote(name)}")).scalar_one()


def _norm(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (decimal.Decimal, float)):
        return repr(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    return value  # bool, int, str, None, dict, list


def _canon(row) -> str:
    return json.dumps([_norm(v) for v in row], sort_keys=True, separators=(",", ":"), default=str)


def _short(value) -> str:
    return repr(value)[:_TRUNC]


# --------------------------------------------------------------------------- backup

def backup(source_path, dest_dir=None) -> dict:
    """Copy the SQLite file to a backup (integrity check, count compare, outside OneDrive)."""
    from src.nflverse.reimport_tools import backup_database

    dest_dir = Path(dest_dir) if dest_dir else _default_backup_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"nfl-live.pre-postgres-{_stamp()}.db"
    return backup_database(source_path, dest)


# --------------------------------------------------------------------------- repairs (count + apply)

def _identity_where() -> str:
    return ("u.oauth_provider IS NOT NULL AND u.oauth_id IS NOT NULL AND NOT EXISTS ("
            "SELECT 1 FROM user_identities i WHERE i.provider = u.oauth_provider "
            "AND i.provider_user_id = u.oauth_id)")


def _stale_seasons(conn, table: str, column: str) -> list[str]:
    # table/column come from the constant _STALE_SPECS, never from input.
    return [str(r[0]) for r in conn.execute(text(
        f"SELECT season FROM {table} GROUP BY season HAVING MAX({column}) IS NULL ORDER BY season"))]


def _requeue_stmt():
    return text("UPDATE nflverse_assets SET sha256 = NULL, upstream_seen_at = :now "
                "WHERE dataset = :d AND sha256 IS NOT NULL AND partition IN :parts"
                ).bindparams(bindparam("parts", expanding=True))


def repair_counts(engine: Engine) -> dict:
    """How many rows each former startup repair would touch (read-only)."""
    out = {"identities_missing": 0, "bankroll_legacy_rows": 0, "nflverse_stale": {}}
    with engine.connect() as conn:
        tables = set(_table_names(conn))
        if {"users", "user_identities"} <= tables:
            out["identities_missing"] = conn.execute(text(
                f"SELECT COUNT(*) FROM users u WHERE {_identity_where()}")).scalar_one()
        if "betting_bankroll" in tables:
            out["bankroll_legacy_rows"] = conn.execute(text(
                "SELECT COUNT(*) FROM betting_bankroll WHERE sport != 'all'")).scalar_one()
        for dataset, table, column in _STALE_SPECS:
            if table not in tables:
                continue
            seasons = _stale_seasons(conn, table, column)
            queued = 0
            if seasons and "nflverse_assets" in tables:
                queued = conn.execute(text(
                    "SELECT COUNT(*) FROM nflverse_assets WHERE dataset = :d AND sha256 IS NOT NULL "
                    "AND partition IN :parts").bindparams(bindparam("parts", expanding=True)),
                    {"d": dataset, "parts": seasons}).scalar_one()
            out["nflverse_stale"][dataset] = {"seasons": seasons, "assets_to_requeue": queued}
    out["needed"] = bool(out["identities_missing"] or out["bankroll_legacy_rows"]
                         or any(v["seasons"] for v in out["nflverse_stale"].values()))
    out["status"] = "repairs_needed" if out["needed"] else "clean"
    return out


def _table_names(conn) -> list[str]:
    if conn.dialect.name == "sqlite":
        rows = conn.exec_driver_sql("SELECT name FROM sqlite_master WHERE type = 'table'")
    else:
        rows = conn.exec_driver_sql("SELECT table_name FROM information_schema.tables "
                                    "WHERE table_schema = current_schema()")
    return [r[0] for r in rows]


def apply_repairs(target_engine: Engine, *, now: datetime | None = None) -> dict:
    """Apply the three former startup repairs to the TARGET in one transaction. Idempotent."""
    now = now or _utc_naive()
    out = {"identities_inserted": 0, "bankroll_deleted": 0, "nflverse_assets_requeued": {}}
    with target_engine.begin() as conn:
        out["identities_inserted"] = conn.execute(text(
            "INSERT INTO user_identities (user_id, provider, provider_user_id, created_at) "
            f"SELECT u.id, u.oauth_provider, u.oauth_id, :now FROM users u WHERE {_identity_where()}"
        ), {"now": now}).rowcount
        out["bankroll_deleted"] = conn.execute(text(
            "DELETE FROM betting_bankroll WHERE sport != 'all'")).rowcount
        for dataset, table, column in _STALE_SPECS:
            seasons = _stale_seasons(conn, table, column)
            out["nflverse_assets_requeued"][dataset] = 0
            if seasons:
                out["nflverse_assets_requeued"][dataset] = conn.execute(
                    _requeue_stmt(), {"now": now, "d": dataset, "parts": seasons}).rowcount
    return out


# --------------------------------------------------------------------------- preflight

def _scan_table(engine: Engine, name: str, clone, errors: list) -> None:
    """Stream one table looking for NUL characters and out-of-range 32-bit integers."""
    cols = list(clone.columns)
    text_idx = [(i, c.name) for i, c in enumerate(cols) if isinstance(c.type, String)]
    int_idx = [(i, c.name) for i, c in enumerate(cols) if isinstance(c.type, Integer)]
    if not text_idx and not int_idx:
        return
    seen: dict[tuple[str, str], list] = {}
    try:
        with engine.connect() as conn:
            result = conn.execution_options(stream_results=True).execute(select(clone))
            for part in result.partitions(BATCH):
                for row in part:
                    for i, col in text_idx:
                        v = row[i]
                        if isinstance(v, str) and "\x00" in v:
                            hit = seen.setdefault(("nul", col), [_pk_repr(name, clone, row), 0])
                            hit[1] += 1
                    for i, col in int_idx:
                        v = row[i]
                        if v is None:
                            continue
                        if not isinstance(v, int) or not INT32_MIN <= v <= INT32_MAX:
                            hit = seen.setdefault(("int", col), [_pk_repr(name, clone, row), 0])
                            hit[1] += 1
    except Exception as exc:  # unreadable value; type name only, never the value
        errors.append(f"{name}: rows could not be read as typed values ({type(exc).__name__})")
        return
    for (kind, col), (pk, count) in seen.items():
        what = "contains a NUL character" if kind == "nul" else "has a non-32-bit-integer value"
        errors.append(f"{name}.{col} {what} in {count} row(s); first row pk={pk}")


def preflight(source, target_engine: Engine, *, replace: bool = False) -> dict:
    """Read-only checks of the source and target; returns {ok, errors, warnings, repairs, ...}."""
    own = isinstance(source, (str, os.PathLike))
    src = open_source(source) if own else source
    errors: list[str] = []
    warnings: list[str] = []
    clones = table_clones()
    counts: dict[str, int] = {}
    repairs: dict = {}
    unreadable: set[str] = set()
    try:
        with src.connect() as conn:
            present = {n for n in _table_names(conn) if not n.startswith("sqlite_") and n != "alembic_version"}
            expected = set(clones)
            if present - expected:
                errors.append("source has tables unknown to the models: " + ", ".join(sorted(present - expected)))
            if expected - present:
                errors.append("source is missing model tables: " + ", ".join(sorted(expected - present)))
            if conn.exec_driver_sql("PRAGMA integrity_check").fetchall() != [("ok",)]:
                errors.append("PRAGMA integrity_check did not return ok")
            fk_rows = conn.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
            if fk_rows:
                tables = sorted({r[0] for r in fk_rows})[:10]
                errors.append(f"{len(fk_rows)} foreign key violation(s) in: {', '.join(tables)}")
            for name, clone in clones.items():
                if name not in present:
                    continue
                columns = {r[1] for r in conn.exec_driver_sql(f"PRAGMA table_info({quote(name)})")}
                model_cols = {c.name for c in clone.columns}
                if model_cols - columns:
                    unreadable.add(name)
                    errors.append(f"{name}: source lacks columns " + ", ".join(sorted(model_cols - columns)))
                if columns - model_cols:
                    warnings.append(f"{name}: source has columns not in the model (not copied): "
                                    + ", ".join(sorted(columns - model_cols)))
                counts[name] = _count(conn, name)
        for name, clone in clones.items():
            if name in present and name not in unreadable:
                _scan_table(src, name, clone, errors)
        repairs = repair_counts(src)
        if repairs["needed"]:
            warnings.append("repairs_needed: run apply-repairs after the copy is verified: "
                            + json.dumps({k: v for k, v in repairs.items() if k not in ("needed",)},
                                         default=str))
    finally:
        if own:
            src.dispose()
    try:
        assert_schema_at_head(target_engine)
    except SchemaNotAtHead as exc:
        errors.append(str(exc))
    except Exception as exc:
        errors.append(f"target database is not reachable or not migrated ({type(exc).__name__})")
    else:
        if not replace:
            with target_engine.connect() as conn:
                for name in clones:
                    if conn.execute(text(f"SELECT EXISTS (SELECT 1 FROM {quote(name)})")).scalar_one():
                        errors.append(f"target table {name} is not empty (use --replace to overwrite)")
                        break
    return {"ok": not errors, "errors": errors, "warnings": warnings, "repairs": repairs,
            "source_counts": counts}


# --------------------------------------------------------------------------- copy

def _sequenced_tables(clones) -> list[tuple[str, str]]:
    """(table, column) for single-column Integer autoincrement primary keys."""
    out = []
    for name, clone in clones.items():
        pk = _pk_columns(clone)
        if len(pk) == 1 and clone.autoincrement_column is not None and isinstance(pk[0].type, Integer):
            out.append((name, pk[0].name))
    return out


def _serial_sequence(conn, table: str, column: str):
    return conn.execute(text("SELECT pg_get_serial_sequence(:tbl, :col)"),
                        {"tbl": quote(table), "col": column}).scalar_one()


def copy_all(source_engine: Engine, target_engine: Engine, *, replace: bool = False,
             confirm_replace: Optional[str] = None, batch: int = BATCH) -> dict:
    """Copy every table in one Postgres transaction, then reset the id sequences.

    ``replace`` TRUNCATEs every table first, so it also requires ``confirm_replace`` to equal
    the target's ``current_database()``; this stops a rerun against the live database."""
    clones = table_clones()
    result: dict = {"tables": {}, "no_sequence": [], "sequences_reset": [], "warnings": []}
    started = time.monotonic()
    with source_engine.connect() as src, target_engine.begin() as dst:
        # The load can outlast the server's idle-in-transaction guard between batches.
        dst.exec_driver_sql("SET LOCAL idle_in_transaction_session_timeout = 0")
        if not replace:
            for name in clones:
                if dst.execute(text(f"SELECT EXISTS (SELECT 1 FROM {quote(name)})")).scalar_one():
                    raise TargetNotEmpty(f"target table {name} is not empty (use --replace to overwrite)")
        else:
            database = dst.execute(text("SELECT current_database()")).scalar_one()
            if confirm_replace != database:
                raise ReplaceNotConfirmed(
                    f"--replace erases every table in database {database!r}; pass "
                    f"--confirm-replace {database} to confirm that is the intended target")
            # One TRUNCATE (not per-table DELETEs) is why a rerun converges to identical data.
            dst.execute(text("TRUNCATE TABLE " + ", ".join(quote(n) for n in clones)
                             + " RESTART IDENTITY CASCADE"))
        for name, clone in clones.items():
            t0 = time.monotonic()
            total = 0
            stream = src.execution_options(stream_results=True).execute(select(clone))
            for part in stream.partitions(batch):
                rows = [dict(r._mapping) for r in part]
                if rows:
                    dst.execute(insert(clone), rows)
                    total += len(rows)
            result["tables"][name] = {"rows": total, "seconds": round(time.monotonic() - t0, 3)}
        for name, column in _sequenced_tables(clones):
            seq = _serial_sequence(dst, name, column)
            if seq is None:
                result["no_sequence"].append(name)
                result["warnings"].append(f"{name}: autoincrement id has no serial sequence")
                continue
            q_table, q_col = quote(name), _PREPARER.quote(column)
            dst.execute(text(
                f"SELECT setval(pg_get_serial_sequence(:tbl, :col), COALESCE(MAX({q_col}), 1), "
                f"MAX({q_col}) IS NOT NULL) FROM {q_table}"), {"tbl": q_table, "col": column})
            result["sequences_reset"].append(name)
    result["total_rows"] = sum(t["rows"] for t in result["tables"].values())
    result["seconds"] = round(time.monotonic() - started, 3)
    return result


# --------------------------------------------------------------------------- verify

def _digest(engine: Engine, name: str, clone) -> tuple[int, str]:
    h, n = hashlib.sha256(), 0
    with engine.connect() as conn:
        order = _order_by(clone, conn.dialect.name)
        result = conn.execution_options(stream_results=True).execute(select(clone).order_by(*order))
        for part in result.partitions(BATCH):
            for row in part:
                h.update(_canon(row).encode("utf-8"))
                h.update(b"\n")
            n += len(part)
    return n, h.hexdigest()


def _locate_mismatch(src_engine: Engine, dst_engine: Engine, name: str, clone) -> dict:
    """Find the first differing row and column between the two ordered streams."""
    hide_values = name in PII_VALUE_TABLES
    names = [c.name for c in clone.columns]
    with src_engine.connect() as s, dst_engine.connect() as d:
        s_rows = s.execution_options(stream_results=True).execute(
            select(clone).order_by(*_order_by(clone, s.dialect.name)))
        d_rows = d.execution_options(stream_results=True).execute(
            select(clone).order_by(*_order_by(clone, d.dialect.name)))
        for a, b in itertools.zip_longest(s_rows, d_rows):
            if a is None or b is None:
                row = a if a is not None else b
                return {"table": name, "pk": _pk_repr(name, clone, row), "column": None,
                        "problem": "row missing in target" if b is None else "row missing in source"}
            if _canon(a) == _canon(b):
                continue
            for i, col in enumerate(names):
                if _canon([a[i]]) != _canon([b[i]]):
                    info = {"table": name, "pk": _pk_repr(name, clone, a), "column": col}
                    if hide_values:
                        info.update(source_value_repr="<redacted>", target_value_repr="<redacted>")
                    else:
                        info.update(source_value_repr=_short(a[i]), target_value_repr=_short(b[i]))
                    return info
    return {"table": name, "pk": None, "column": None, "problem": "digest differs; row not located"}


def _spot_ids(engine: Engine, name: str, clone, seed: int) -> list[int]:
    pk = _pk_columns(clone)[0]
    with engine.connect() as conn:
        if name == "predictions":
            return list(conn.execute(select(pk).order_by(pk.desc()).limit(20)).scalars())
        ids = sorted(conn.execute(select(pk)).scalars())
    if name == "users":
        return ids
    return random.Random(seed).sample(ids, min(50, len(ids)))


def _spot_rows(engine: Engine, clone, ids: list[int]) -> dict:
    pk = _pk_columns(clone)[0]
    out = {}
    with engine.connect() as conn:
        for i in range(0, len(ids), 500):
            for row in conn.execute(select(clone).where(pk.in_(ids[i:i + 500]))):
                out[row._mapping[pk.key]] = _canon(row)
    return out


def _sequence_check(dst_engine: Engine, clones) -> dict:
    out = {}
    with dst_engine.connect() as conn:
        for name, column in _sequenced_tables(clones):
            seq = _serial_sequence(conn, name, column)
            if seq is None:
                out[name] = {"ok": False, "problem": "no serial sequence"}
                continue
            if not _SAFE_REGCLASS.match(seq):
                out[name] = {"ok": False, "problem": "unexpected sequence name"}
                continue
            last_value, is_called = conn.execute(text(f"SELECT last_value, is_called FROM {seq}")).one()
            max_id = conn.execute(text(f"SELECT MAX({_PREPARER.quote(column)}) FROM {quote(name)}")).scalar_one()
            ok = max_id is None or (last_value >= max_id and bool(is_called))
            out[name] = {"ok": ok, "last_value": last_value, "is_called": bool(is_called), "max_id": max_id}
    return out


def verify(source_engine: Engine, target_engine: Engine, *, spot_seed: int = 1) -> dict:
    """Compare counts, full-row SHA-256 digests, spot checks and sequences."""
    clones = table_clones()
    tables: dict = {}
    mismatches: list = []
    for name, clone in clones.items():
        s_n, s_hash = _digest(source_engine, name, clone)
        t_n, t_hash = _digest(target_engine, name, clone)
        match = s_n == t_n and s_hash == t_hash
        tables[name] = {"source": s_n, "target": t_n, "source_sha256": s_hash,
                        "target_sha256": t_hash, "match": match}
        if not match:
            mismatches.append(_locate_mismatch(source_engine, target_engine, name, clone))
    spot: dict = {}
    for name in ("predictions", "users", "player_game_stats"):
        clone = clones[name]
        ids = _spot_ids(source_engine, name, clone, spot_seed)
        a, b = _spot_rows(source_engine, clone, ids), _spot_rows(target_engine, clone, ids)
        bad = sorted(i for i in ids if a.get(i) != b.get(i))
        spot[name] = {"checked": len(ids), "ok": not bad, "mismatched_ids": bad}
    sequences = _sequence_check(target_engine, clones)
    ok = (all(t["match"] for t in tables.values()) and all(s["ok"] for s in spot.values())
          and all(s["ok"] for s in sequences.values()))
    return {"ok": ok, "tables": tables, "spot": spot, "sequences": sequences, "mismatches": mismatches}


# --------------------------------------------------------------------------- CLI

def _write_report(path, report: dict) -> Path:
    path = Path(path) if path else _default_backup_dir() / f"copy-report-{_stamp()}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, default=str, sort_keys=True), encoding="utf-8")
    return path


def _print_verify(result: dict) -> None:
    for name, t in result["tables"].items():
        print(f"{name}  source={t['source']} target={t['target']}  {'OK' if t['match'] else 'MISMATCH'}")
    for m in result["mismatches"]:
        print(f"MISMATCH table={m['table']} column={m.get('column')} pk={m.get('pk')}", file=sys.stderr)
    bad_spot = [n for n, s in result["spot"].items() if not s["ok"]]
    bad_seq = [n for n, s in result["sequences"].items() if not s["ok"]]
    if bad_spot:
        print("MISMATCH spot checks: " + ", ".join(bad_spot), file=sys.stderr)
    if bad_seq:
        print("MISMATCH sequences: " + ", ".join(bad_seq), file=sys.stderr)
    print("verify: " + ("OK" if result["ok"] else "FAILED"))


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m src.core.pg_copy",
                                description="One-time SQLite -> PostgreSQL copy with verification.",
                                epilog="Exit codes: 0 ok, 2 preflight failure, 3 verify failure, 4 usage/other.")
    sub = p.add_subparsers(dest="command", required=True)
    sp = sub.add_parser("backup", help="back up the SQLite file (outside OneDrive)")
    sp.add_argument("--source", required=True, help="SQLite file path")
    sp.add_argument("--dest-dir", default=None)
    for name, help_ in (("preflight", "read-only checks, no writes"),
                        ("copy", "preflight, copy in one transaction, then verify"),
                        ("verify", "compare counts, row hashes, spot checks, sequences"),
                        ("apply-repairs", "apply the former startup repairs on the target")):
        sp = sub.add_parser(name, help=help_)
        sp.add_argument("--source", required=(name != "apply-repairs"),
                        help="SQLite FILE PATH (a backup copy, not the live file)"
                             + ("; when given, verify must pass first" if name == "apply-repairs" else ""))
        sp.add_argument("--target", required=True, help="PostgreSQL URL")
        sp.add_argument("--report", default=None, help="JSON report path")
        if name in ("preflight", "copy"):
            sp.add_argument("--replace", action="store_true", help="truncate the target first")
        if name == "copy":
            sp.add_argument("--confirm-replace", default=None, metavar="DBNAME",
                            help="required with --replace: the target's database name "
                                 "(its current_database()), to confirm the erase")
    return p


def main(argv=None) -> int:
    try:
        args = build_arg_parser().parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else EXIT_OTHER
    try:
        if args.command == "backup":
            result = backup(args.source, args.dest_dir)
            print(json.dumps(result, indent=2))
            return EXIT_OK
        url = make_url(args.target)
        if url.get_backend_name() != "postgresql":
            print("ERROR: --target must be a PostgreSQL URL.", file=sys.stderr)
            return EXIT_OTHER
        print("target: " + url.render_as_string(hide_password=True))
        target = create_db_engine(url)
        source = open_source(args.source) if args.source else None
        try:
            return _run(args, source, target)
        finally:
            target.dispose()
            if source is not None:
                source.dispose()
    except Exception as exc:
        # Avoid echoing connection strings or row values; the type and a short message only.
        message = f"{type(exc).__name__}: {str(exc)[:200]}"
        password = make_url(args.target).password if getattr(args, "target", None) else None
        if password:
            message = message.replace(password, "***")
        print("ERROR: " + message, file=sys.stderr)
        return EXIT_OTHER


def _run(args, source, target) -> int:
    report: dict = {"command": args.command, "started": _utc_naive().isoformat() + "Z",
                    "target": make_url(args.target).render_as_string(hide_password=True)}

    def finish(code: int) -> int:
        report["exit_code"] = code
        print("report: " + str(_write_report(args.report, report)))
        return code

    if args.command == "apply-repairs":
        if source is not None:
            report["verify"] = verify(source, target)
            _print_verify(report["verify"])
            if not report["verify"]["ok"]:
                return finish(EXIT_VERIFY)
        report["repairs_applied"] = apply_repairs(target)
        print("repairs: " + json.dumps(report["repairs_applied"]))
        return finish(EXIT_OK)

    if args.command == "copy" and args.replace and not args.confirm_replace:
        print("ERROR: --replace truncates every table in the target; add "
              "--confirm-replace <target database name> to confirm.", file=sys.stderr)
        return finish(EXIT_OTHER)

    if args.command in ("preflight", "copy"):
        report["preflight"] = preflight(source, target, replace=args.replace)
        for msg in report["preflight"]["errors"]:
            print("ERROR: " + msg, file=sys.stderr)
        for msg in report["preflight"]["warnings"]:
            print("WARNING: " + msg[:300])
        print("preflight: " + ("OK" if report["preflight"]["ok"] else "FAILED"))
        if not report["preflight"]["ok"]:
            return finish(EXIT_PREFLIGHT)
        if args.command == "preflight":
            return finish(EXIT_OK)
        report["copy"] = copy_all(source, target, replace=args.replace,
                                 confirm_replace=args.confirm_replace)
        print(f"copy: {report['copy']['total_rows']} rows in {report['copy']['seconds']}s")
    report["verify"] = verify(source, target)
    _print_verify(report["verify"])
    return finish(EXIT_OK if report["verify"]["ok"] else EXIT_VERIFY)


if __name__ == "__main__":
    raise SystemExit(main())
