"""PostgreSQL connection policy, independent of settings and application imports."""
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine, URL, make_url


def create_db_engine(url: str | URL, *, echo: bool = False,
                     pool_size: int = 10, max_overflow: int = 10) -> Engine:
    if make_url(url).drivername.startswith("sqlite"):
        raise ValueError("SQLite is no longer supported by this engine; see docs/POSTGRES.md")
    # Each connection costs a server process. Reuse ten, with at most ten extra
    # per app process (of 100 server connections); advisory locks also use a slot.
    # Exhaustion must raise after 30s rather than hang indefinitely.
    return create_engine(
        url, echo=echo, pool_size=pool_size, max_overflow=max_overflow,
        pool_timeout=30, pool_recycle=1800, pool_pre_ping=True,
        connect_args={
            "application_name": "nfl-live",
            # UTC preserves naive timestamps. Bound lock waits and abandoned
            # transactions: never hold a transaction across a network call.
            "options": "-c timezone=UTC -c lock_timeout=10000 "
                       "-c idle_in_transaction_session_timeout=60000",
        },
    )
