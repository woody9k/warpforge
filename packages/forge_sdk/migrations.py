"""Boilerplate for a plugin's Alembic branch (backlog P-5).

A plugin that owns tables ships its own migration branch:

```
forge_pendulum/
  migrations/
    env.py          →  from forge_sdk.migrations import run_migrations
                       run_migrations(target_metadata=Base.metadata)
    versions/
      0001_initial.py
```

and declares it from ``register()``:

```python
registry.add_migrations(str(Path(__file__).parent / "migrations"))
```

Resolve the path from the plugin's own package, never the working
directory, or it will not survive being installed as a wheel.

``run_migrations`` exists so that env.py is two lines rather than forty, and
so the one thing a plugin must not get wrong — writing its head into the
**version table the platform assigned it** rather than into
``alembic_version`` — cannot be got wrong by copying the stock template.  A
branch that shared ``alembic_version`` with the platform would make the last
branch to run believe it had superseded the others.
"""

from __future__ import annotations

from typing import Any


def run_migrations(target_metadata: Any = None) -> None:
    """Run this branch, honouring the version table the runner assigned.

    Call from a plugin's ``migrations/env.py``.  Handles both Alembic modes;
    the URL comes from the config the runner built (which reads
    ``DATABASE_URL``), so a plugin never reads the environment itself.
    """
    from alembic import context
    from sqlalchemy import engine_from_config, pool

    config = context.config
    version_table = (config.get_main_option("version_table", None)
                     or "alembic_version")

    if context.is_offline_mode():
        context.configure(
            url=config.get_main_option("sqlalchemy.url"),
            target_metadata=target_metadata,
            version_table=version_table,
            literal_binds=True,
            dialect_opts={"paramstyle": "named"},
        )
        with context.begin_transaction():
            context.run_migrations()
        return

    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection,
                          target_metadata=target_metadata,
                          version_table=version_table)
        with context.begin_transaction():
            context.run_migrations()
