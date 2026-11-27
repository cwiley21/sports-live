"""Target guard for admin commands that write to a database (Phase 17, T-17-01/T-17-02).

Ported by pattern from scripts/prod_db_copy.py (the image does not contain scripts/). Error messages may name
the host but never the URL, user or password.
"""
from __future__ import annotations

from urllib.parse import urlsplit

BLOCKED_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0", "host.docker.internal", "db"}
TEST_DB_PREFIX = "nfl_live_test_"


class GuardError(Exception):
    """A refused target; the message is safe to print."""


def url_host(url: str | None) -> str:
    """The lower-cased host of a URL ('' when missing or unparsable). Never raises."""
    if not url:
        return ""
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def _dbname(url: str) -> str:
    try:
        return urlsplit(url).path.lstrip("/")
    except ValueError:
        return ""


def assert_lab_target(url: str | None, confirm_host: str | None, *, allow_local_test_db: bool = False) -> str:
    """Return the lower-cased host if a lab write may target this URL, else raise GuardError."""
    host = url_host(url)
    if not host:
        raise GuardError("the database URL has no host")
    local = host in BLOCKED_HOSTS or "." not in host
    if local:
        if not (allow_local_test_db and _dbname(url or "").startswith(TEST_DB_PREFIX)):
            raise GuardError(f"host rule: '{host}' is a local or internal host")
    if not confirm_host or confirm_host.strip().lower() != host:
        raise GuardError(f"--confirm-host must exactly equal the database host ('{host}')")
    return host
