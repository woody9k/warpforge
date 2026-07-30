"""Run every migration branch this deployment needs (backlog P-5).

The platform owns one Alembic chain; each plugin that persists anything owns
its own, with its own version table.  Upgrading Forge never runs a plugin's
migrations and upgrading a plugin never touches core schema — which is the
only arrangement under which two distributions can evolve their tables
independently.

Before this, plugin tables existed on a server database only if a revision
for them happened to sit in the *platform's* chain, which was true for
geometry and matter purely because those domains used to live in this
repository.  A plugin the platform had never heard of had no schema at all:
verified live against PostgreSQL as ``relation "pendulum_runs" does not
exist``.

Run it as the migrate step instead of bare ``alembic upgrade head``:

    python -m apps.coordinator.migrate            # core, then every plugin
    python -m apps.coordinator.migrate --core     # core only
    python -m apps.coordinator.migrate --list     # what would run

The pre-split revisions that create geometry's and matter's tables stay in
the core chain.  Migration history is append-only — rewriting it to move
those tables would strand every existing deployment — so they are
grandfathered, and ``tests/unit/test_plugin_schema.py`` holds the line that
*new* plugin schema goes in the plugin's own branch.
"""

from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path

log = logging.getLogger("forge.migrate")

#: Resolved from the ``apps`` package, not the repo root: an installed
#: platform has no repo root, and a wheel that omits its migrations cannot
#: migrate its own database — the same failure that once shipped a wheel
#: with no SAGE prompts and no SPA.
CORE_SCRIPT_LOCATION = str(Path(__file__).resolve().parents[1] / "migrations")
CORE_VERSION_TABLE = "alembic_version"


def _database_url() -> str:
    return os.environ.get("DATABASE_URL", "sqlite:///./forge.db")


def _config(script_location: str, version_table: str):
    from alembic.config import Config

    cfg = Config()
    cfg.set_main_option("script_location", script_location)
    cfg.set_main_option("sqlalchemy.url", _database_url())
    # Each branch records its head in its own table; sharing one would make
    # the last branch to run believe it had superseded the others.
    cfg.set_main_option("version_table", version_table)
    cfg.attributes["version_table"] = version_table
    return cfg


def planned() -> list[tuple[str, str, str]]:
    """``(label, script_location, version_table)`` for every branch to run."""
    branches = [("core", CORE_SCRIPT_LOCATION, CORE_VERSION_TABLE)]
    try:
        from apps.plugins.registry import get_registry

        for plugin_id, migrations in get_registry().migrations():
            branches.append((plugin_id, migrations.script_location,
                             migrations.version_table))
    except Exception:  # pragma: no cover — never block core migrations
        log.exception("could not enumerate plugin migration branches")
    return branches


def upgrade_all(revision: str = "head", *, core_only: bool = False) -> list[str]:
    """Upgrade core and (unless ``core_only``) every installed plugin branch.

    Core runs first: a plugin migration may reasonably reference a core
    table, never the other way round.  A plugin branch that fails raises —
    a half-migrated plugin is not something to continue past quietly.
    """
    from alembic import command

    done = []
    for label, script_location, version_table in planned():
        if core_only and label != "core":
            continue
        if not Path(script_location).is_dir():
            raise RuntimeError(
                f"migration branch {label!r} points at {script_location!r}, "
                f"which is not a directory. A plugin must resolve its "
                f"script_location from its own package, not the working "
                f"directory, or it will not survive being installed.")
        log.info("upgrading %s (%s) → %s", label, version_table, revision)
        command.upgrade(_config(script_location, version_table), revision)
        done.append(label)
    return done


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--core", action="store_true",
                    help="run the platform's chain only")
    ap.add_argument("--list", action="store_true",
                    help="print the branches that would run, and exit")
    ap.add_argument("--revision", default="head")
    args = ap.parse_args(argv)

    if args.list:
        for label, location, table in planned():
            print(f"{label:20s} {table:32s} {location}")
        return 0

    done = upgrade_all(args.revision, core_only=args.core)
    print("migrated: " + ", ".join(done))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
