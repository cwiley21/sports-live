"""Database setup and session management (PostgreSQL only).

Schema changes are made by Alembic revisions (see alembic/README.md and docs/POSTGRES.md).
This module only builds the engine and sessions and refuses an un-migrated database.
"""

from sqlalchemy.orm import sessionmaker, Session

from src.config import settings
from src.core.db_engine import create_db_engine
from src.core.migrations import assert_schema_at_head

# Application engines are PostgreSQL-only (see docs/POSTGRES.md for the legacy backup file).
try:
    engine = create_db_engine(settings.database_url, echo=settings.sql_echo)
except ValueError:
    raise ValueError(
        "Run the cutover in docs/POSTGRES_CUTOVER.md or point DATABASE_URL at Postgres."
    ) from None

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def init_db():
    """Refuse an unreviewed schema; migration revisions are applied manually.

    Startup validates the revision, never creates tables or repairs user data.
    """
    assert_schema_at_head(engine)


def get_db() -> Session:
    """Dependency for getting database session in FastAPI routes."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
