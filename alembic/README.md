# Adding a schema change (Phases 14 and 15 start here)

A migration revision has `upgrade()` and `downgrade()` operations. Revisions form
a chain through `down_revision`, and the database records its current revision in
`alembic_version`. This makes changes ordered, reviewable and repeatable.
`create_all()` only creates missing tables: it neither alters existing tables nor
records which changes were applied.

1. Change `src/models.py`.
2. Select a scratch or development PostgreSQL database **already at the current
   head** with `DATABASE_URL`, then run
   `uv run alembic revision --autogenerate -m "short_slug"`.
3. Review every operation in the generated `alembic/versions/` file and give it a
   readable filename. Autogenerate misses triggers, some check constraints, and
   data migrations; always review server-default changes too.
4. Run `uv run alembic upgrade head`, then
   `uv run pytest tests/test_alembic_baseline.py`. The no-drift test detects a
   mismatch between models and migrations. Extend the stable-baseline revision
   tests when adding a revision; retain their original baseline-id assertions.
5. Commit the model change and revision together.

The baseline id is `0001_baseline`. The first new revision must have
`down_revision = "0001_baseline"`; subsequent revisions name their predecessor.
Never edit an applied revision. Never import application models into revision
files: later model edits must not change old migrations. The naming convention
in `src/models.py` is frozen; renaming a constraint requires a migration.

Data migrations must be idempotent and use bound parameters, for example
`op.get_bind().execute(sa.text("UPDATE example SET value=:value WHERE id=:id"),
{"value": "reviewed", "id": 1})`. Use `op.execute(sa.text(...))` for DDL or
already-bound expressions; `op.execute()` does not take a separate parameter
mapping. Do not interpolate external values into SQL.

The startup guard refuses a database not at the code's head. The operator reviews
and runs `uv run alembic upgrade head` before starting the app; startup never
silently changes the schema. PostgreSQL DDL is transactional, so a failed
migration rolls back rather than leaving half a schema.

`DATABASE_URL` selects the target and overrides `.env`. Supply it explicitly:

```sh
DATABASE_URL='postgresql+psycopg2://user:password@127.0.0.1:5432/scratch' uv run alembic upgrade head
```

In PowerShell, set `$env:DATABASE_URL` for the current process before running the
command. Do not write credentials into `alembic.ini`, shell history, or reports.
Programmatic callers use `alembic_config(url)`; its attributes hold the URL
without ini interpolation (including `%` in passwords). Migrations reject
SQLite URLs and offline mode. Tests use guarded disposable `nfl_live_test_*`
databases, never the application's live database.

If a relocated Windows environment has stale console launchers, use the equivalent
`uv run --no-sync python -m alembic ...` and
`uv run --no-sync python -m pytest ...` commands.
