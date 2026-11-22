"""Purge of all Sportradar data (trial terms: destroy Data after the trial).

CLI only: never import this module from an HTTP route. The caller owns commit/rollback.
analytics_values carries append-only triggers. Exclusive transactional DDL protects the
temporary delete exception; a savepoint restores the trigger and rows on any failure.
"""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

PURGE_COMMAND = "uv run python -m src.admin purge-sportradar --yes"
SOURCE_KEY = "sportradar"


def _delete_analytics_values(conn) -> int:
    return conn.execute(
        text("DELETE FROM analytics_values WHERE source_key = :s"), {"s": SOURCE_KEY}
    ).rowcount


def _delete_provider_rows(conn) -> dict:
    p = {"p": SOURCE_KEY}
    counts = {}
    for table in ("provider_health_events", "provider_health", "provider_jobs"):
        counts[table] = conn.execute(text(f"DELETE FROM {table} WHERE provider = :p"), p).rowcount
    return counts


_UNDECIDED = (
    "provider = :p AND status = 'quarantined' AND decided_by IS NULL AND locked IS NOT TRUE"
)


def _purge_links(conn) -> dict:
    p = {"p": SOURCE_KEY}
    events = conn.execute(text(
        f"DELETE FROM provider_link_events WHERE link_id IN "
        f"(SELECT id FROM provider_id_links WHERE {_UNDECIDED})"), p).rowcount
    links = conn.execute(text(f"DELETE FROM provider_id_links WHERE {_UNDECIDED}"), p).rowcount
    # Decided links stay (the human decision is ours) but lose the vendor snapshot data.
    scrubbed = conn.execute(text(
        "UPDATE provider_id_links SET provider_snapshot_json = NULL, candidates_json = NULL, "
        "conflict = NULL WHERE provider = :p AND (provider_snapshot_json IS NOT NULL "
        "OR candidates_json IS NOT NULL OR conflict IS NOT NULL)"), p).rowcount
    # Their audit events keep the event name, actor and time, but not the payload: a
    # conflict_logged event carries the incoming Sportradar snapshot (name, birth date, ...).
    scrubbed_events = conn.execute(text(
        "UPDATE provider_link_events SET detail_json = NULL WHERE detail_json IS NOT NULL "
        "AND link_id IN (SELECT id FROM provider_id_links WHERE provider = :p)"), p).rowcount
    # "Create new" decisions made canonical entities named from the Sportradar record. The
    # entity stays (our decision); its vendor-sourced name is replaced with a neutral label.
    renamed = conn.execute(text(
        "UPDATE canonical_entities SET display_name = 'Purged Sportradar entity ' || CAST(id AS VARCHAR) "
        "WHERE created_by_link_id IN (SELECT id FROM provider_id_links WHERE provider = :p) "
        "AND (display_name IS NULL OR display_name != 'Purged Sportradar entity ' || CAST(id AS VARCHAR))"),
        p).rowcount
    return {
        "provider_link_events": events,
        "provider_id_links": links,
        "provider_id_links_scrubbed": scrubbed,
        "provider_link_events_scrubbed": scrubbed_events,
        "canonical_entities_renamed": renamed,
    }


def purge_sportradar_data(db: Session) -> dict:
    """Delete Sportradar rows on the caller's session; returns per-table counts. Does not commit."""
    counts: dict = {}
    with db.begin_nested():
        conn = db.connection()
        # Other sessions must not write while our append-only exception is
        # active. PostgreSQL holds this lock until the caller commits/rolls back.
        conn.execute(text("LOCK TABLE analytics_values IN ACCESS EXCLUSIVE MODE"))
        conn.execute(text("DROP TRIGGER trg_analytics_values_no_delete ON analytics_values"))
        counts["analytics_values"] = _delete_analytics_values(conn)
        conn.execute(text(
            "CREATE TRIGGER trg_analytics_values_no_delete BEFORE DELETE ON analytics_values "
            "FOR EACH ROW EXECUTE FUNCTION analytics_values_append_only()"
        ))
        counts.update(_delete_provider_rows(conn))
        counts.update(_purge_links(conn))
    return counts
