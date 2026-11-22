"""Explicit schema migrations and startup validation.

Startup refuses a mismatched revision instead of silently changing the schema:
an operator reviews and runs migrations before starting the application.
"""
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy.engine import Engine, URL


REPO_ROOT = Path(__file__).resolve().parents[2]


class SchemaNotAtHead(RuntimeError):
    """The database must be migrated before application startup."""


def alembic_config(url: str | URL | None = None) -> Config:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "alembic"))
    # Attributes bypass ConfigParser interpolation, including '%' in passwords.
    if url is not None:
        cfg.attributes["url"] = url
    return cfg


def head_revision() -> str:
    return ScriptDirectory.from_config(alembic_config()).get_current_head()


def upgrade_to_head(url: str | URL | None = None) -> None:
    command.upgrade(alembic_config(url), "head")


def assert_schema_at_head(engine: Engine) -> None:
    expected = head_revision()
    with engine.connect() as conn:
        current = MigrationContext.configure(conn).get_current_revision()
    if current != expected:
        raise SchemaNotAtHead(
            f"database at {current!r}, code expects {expected!r}; "
            "run: uv run alembic upgrade head"
        )
