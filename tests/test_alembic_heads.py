"""Guard: the migration chain must stay linear (exactly one head)."""
from alembic.script import ScriptDirectory

from src.core.migrations import alembic_config


def test_single_alembic_head():
    """Two concurrent phases must chain their revisions, never fork them."""
    script = ScriptDirectory.from_config(alembic_config())
    assert len(script.get_heads()) == 1, script.get_heads()
