import os

from alembic import context
from sqlalchemy import engine_from_config, pool

from apps.coordinator.store import all_metadata

config = context.config
if url := os.environ.get("DATABASE_URL"):
    config.set_main_option("sqlalchemy.url", url)

# Core metadata plus active plugins' contributions (platform-split Phase 2):
# the Alembic history stays unified, but the model classes live with their
# owners, so autogenerate must see the combined picture.
target_metadata = all_metadata()


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
