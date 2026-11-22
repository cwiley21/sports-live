"""Online PostgreSQL migrations; database selection stays outside committed config."""
from alembic import context
from sqlalchemy import create_engine, pool
from sqlalchemy.engine import make_url

# NOT src.core.database: importing it constructs the application engine.
from src.models import Base
import src.nba_analytics.models  # noqa: F401  (registers Phase 14 tables on Base.metadata)


config = context.config
target_metadata = Base.metadata


def run_migrations_online() -> None:
    url = config.attributes.get("url")
    if url is None:
        from src.config.settings import settings
        url = settings.database_url
    if make_url(url).get_backend_name() != "postgresql":
        raise RuntimeError("Alembic migrations require an explicit PostgreSQL DATABASE_URL")
    # Same lock_timeout as the application engine (src/core/db_engine.py): DDL that cannot get
    # its lock in 10s fails instead of queueing behind a long transaction and, in turn, making
    # every new query on that table queue behind the migration.
    engine = create_engine(
        url, poolclass=pool.NullPool,
        connect_args={"options": "-c lock_timeout=10000"},
    )
    try:
        with engine.connect() as conn:
            context.configure(
                connection=conn, target_metadata=target_metadata,
                compare_type=True, compare_server_default=True,
            )
            # PostgreSQL DDL is transactional: failed migrations roll back entirely.
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    raise NotImplementedError("Use an online PostgreSQL connection to validate and apply migrations")
run_migrations_online()
