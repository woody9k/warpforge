"""Alembic owns the schema of a server database; ``create_all`` does not.

Regression cover for B-25.  ``store.engine()`` used to call
``Base.metadata.create_all()`` unconditionally, which writes no
``alembic_version`` row — so any table it created was one Alembic could not
subsequently manage, and the next ``alembic upgrade head`` died on
``DuplicateTable`` with the version table stranded mid-chain.

**These tests only mean something against a real PostgreSQL.**  The SQLite path
the rest of the suite runs on cannot see this class of fault at all: it has no
separate migrate step in practice, and ``create_all`` there is the intended
behaviour.  Set ``FORGE_TEST_POSTGRES_URL`` to a server the tests may create and
drop scratch databases on, e.g.::

    docker run -d --name pg -e POSTGRES_USER=forge -e POSTGRES_PASSWORD=forge \
        -e POSTGRES_DB=forge -p 55432:5432 postgres:16-alpine
    FORGE_TEST_POSTGRES_URL=postgresql+psycopg2://forge:forge@localhost:55432/forge \
        pytest tests/integration/test_schema_ownership.py -q

Without it the PostgreSQL tests skip (CI supplies it via a service container);
the SQLite test at the bottom always runs.
"""

from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

import pytest

# The store itself needs the `service` extra; a math-only `.[dev]` install must
# still be able to collect the suite.
pytest.importorskip("sqlalchemy", reason="needs the 'service' extra")

from sqlalchemy import create_engine, inspect, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]

#: The revision the observed 2026-07-25 failure stranded the database at: the
#: last pre-SAGE migration.  ``afd4a495a7c7`` is the one that follows it and
#: creates ``sage_approvals``.
PRE_SAGE_REVISION = "c2608b583cd3"


def _server_url() -> str:
    url = os.environ.get("FORGE_TEST_POSTGRES_URL")
    if url:
        return url
    if os.environ.get("CI"):
        # A silent skip in CI is indistinguishable from a pass, and the fault
        # these tests cover is invisible to every other test in the suite.
        pytest.fail(
            "FORGE_TEST_POSTGRES_URL is unset in CI. These tests must not skip "
            "there — the workflow provides a postgres service container."
        )
    pytest.skip("FORGE_TEST_POSTGRES_URL is not set; needs a real PostgreSQL")


@pytest.fixture()
def pg_url():
    """An empty, uniquely named scratch database, dropped afterwards."""
    base = make_url(_server_url())
    name = f"forge_test_{uuid.uuid4().hex[:12]}"
    admin = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
        yield base.set(database=name).render_as_string(hide_password=False)
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


@pytest.fixture()
def fresh_store(monkeypatch):
    """Import ``apps.coordinator.store`` with no cached engine.

    The module memoises its engine in a global, so every test needs its own
    import — same pattern as the other store suites.
    """
    loaded = []

    def _load(url: str):
        monkeypatch.setenv("DATABASE_URL", url)
        for mod in [m for m in list(sys.modules) if m.startswith("apps.")]:
            del sys.modules[mod]
        from apps.coordinator import store as store_mod
        loaded.append(store_mod)
        return store_mod

    yield _load

    # Dispose and purge: the scratch database is dropped WITH (FORCE) right
    # after this, and a memoised engine pointing at a database that no longer
    # exists is inherited by whatever test imports the store next — which
    # fails far from here, in a module that never touched PostgreSQL.
    for store_mod in loaded:
        try:
            store_mod.engine().dispose()
        except Exception:                      # never mask the real failure
            pass
    for mod in [m for m in list(sys.modules) if m.startswith("apps.")]:
        del sys.modules[mod]


def _alembic(url: str, revision: str) -> None:
    """Run ``alembic upgrade <revision>`` against ``url`` in-process."""
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "apps" / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    # apps/migrations/env.py prefers DATABASE_URL over the ini when it is set, and
    # the fixtures set it — keep the two in agreement.
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = url
    try:
        command.upgrade(cfg, revision)
    finally:
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous


def _head_revision() -> str:
    """The head the migration chain currently declares (not hard-coded here)."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "apps" / "migrations"))
    return ScriptDirectory.from_config(cfg).get_current_head()


def _tables(url: str) -> set[str]:
    eng = create_engine(url)
    try:
        return set(inspect(eng).get_table_names())
    finally:
        eng.dispose()


def _stamped_revision(url: str) -> str | None:
    eng = create_engine(url)
    try:
        if not inspect(eng).has_table("alembic_version"):
            return None
        with eng.connect() as conn:
            return conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
    finally:
        eng.dispose()


# --------------------------------------------------------------------------
# The two ways an unstamped schema used to get created.
# --------------------------------------------------------------------------

@pytest.mark.postgres
def test_unmigrated_database_fails_loud_and_creates_nothing(pg_url, fresh_store):
    """An app process opening an unmigrated PostgreSQL must refuse, not bootstrap.

    Before the fix this created the entire schema with no ``alembic_version``,
    and ``alembic upgrade head`` then died on the *first* migration
    (``relation "candidate_scores" already exists``).
    """
    store = fresh_store(pg_url)

    with pytest.raises(store.UnmanagedSchemaError) as excinfo:
        store.engine()

    assert "alembic upgrade head" in str(excinfo.value)
    assert _tables(pg_url) == set(), "refusing to start must leave the database untouched"

    # The database is still migratable — that is the whole point of refusing.
    _alembic(pg_url, "head")
    assert "sage_approvals" in _tables(pg_url)


@pytest.mark.postgres
def test_stale_stamped_database_is_left_for_alembic(pg_url, fresh_store):
    """The observed 2026-07-25 failure, reproduced end to end.

    A database stamped at the pre-SAGE head, opened by a build whose models
    already include the SAGE tables.  ``create_all`` used to fill in exactly
    the tables ``afd4a495a7c7`` was about to add, so the subsequent upgrade
    died with ``relation "sage_approvals" already exists`` and left
    ``alembic_version`` at ``c2608b583cd3``.
    """
    _alembic(pg_url, PRE_SAGE_REVISION)
    assert "sage_approvals" not in _tables(pg_url)

    store = fresh_store(pg_url)
    store.engine()  # stamped, so Alembic owns it: no error, and no new tables

    assert "sage_approvals" not in _tables(pg_url), (
        "create_all must not materialise tables a pending migration will add"
    )
    assert _stamped_revision(pg_url) == PRE_SAGE_REVISION

    # The migration that used to collide now applies cleanly, and the version
    # advances instead of stranding at PRE_SAGE_REVISION.
    _alembic(pg_url, "head")
    assert "sage_approvals" in _tables(pg_url)
    assert _stamped_revision(pg_url) == _head_revision()


@pytest.mark.postgres
def test_foreign_schema_without_alembic_version_is_rejected(pg_url, fresh_store):
    """Tables but no ``alembic_version`` — an unmanaged schema, not an empty one.

    Distinct message: recreating is not the only option, adopting it with
    ``alembic stamp`` may be. Either way the process must not proceed.
    """
    eng = create_engine(pg_url)
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE somebody_elses (id integer primary key)"))
    eng.dispose()

    store = fresh_store(pg_url)
    with pytest.raises(store.UnmanagedSchemaError) as excinfo:
        store.engine()

    message = str(excinfo.value)
    assert "alembic stamp" in message
    # Not merely "the foreign table survived" — nothing of ours was added.
    assert _tables(pg_url) == {"somebody_elses"}


# --------------------------------------------------------------------------
# The path that must keep working.
# --------------------------------------------------------------------------

@pytest.mark.postgres
def test_migrated_database_opens_and_round_trips(pg_url, fresh_store):
    """After ``alembic upgrade head`` the app starts and persists normally.

    Round-trips a *core* entity: this suite tests the platform's schema
    ownership, and the platform has no domain entity to persist since the
    Phase 3 cutover.
    """
    _alembic(pg_url, "head")
    store = fresh_store(pg_url)

    from forge_fabric.entities import WorkerHost

    host = WorkerHost(display_name="schema-ownership-probe")
    store.save_worker_host(host)
    assert store.load_worker_host(host.id) is not None


@pytest.mark.postgres
def test_repeated_engine_calls_after_failure_keep_raising(pg_url, fresh_store):
    """A rejected database must not be quietly accepted on the second call."""
    store = fresh_store(pg_url)
    for _ in range(2):
        with pytest.raises(store.UnmanagedSchemaError):
            store.engine()


# --------------------------------------------------------------------------
# SQLite keeps bootstrapping — no PostgreSQL needed, so this one always runs.
# --------------------------------------------------------------------------

def test_sqlite_still_bootstraps_without_alembic(tmp_path, fresh_store):
    """The dev convenience the guard deliberately preserves.  Plugin tables
    are covered in test_store_ownership against the synthetic plugin; here
    the platform's own schema is what matters."""
    store = fresh_store(f"sqlite:///{tmp_path}/dev.db")
    store.engine()
    tables = _tables(f"sqlite:///{tmp_path}/dev.db")
    assert "sage_approvals" in tables   # core
    assert "fabric_jobs" in tables      # core


# ------------------------------------------------- plugin branches (P-5)

@pytest.mark.postgres
def test_a_plugin_branch_creates_its_tables_on_postgres(pg_url, fresh_store,
                                                        monkeypatch, tmp_path):
    """The failure this fixes, on the database where it actually happened.

    A plugin whose tables were in no migration had no schema on a server
    database: ``relation "pendulum_runs" does not exist``, confirmed live on
    2026-07-30. SQLite never showed it, because ``create_all`` runs there.
    """
    sys.path.insert(0, str(REPO_ROOT / "tests"))
    import plugin_fixture
    from forge_sdk import PluginManifest, SimplePlugin

    branch = tmp_path / "widget-migrations"
    (branch / "versions").mkdir(parents=True)
    (branch / "env.py").write_text(
        "from forge_sdk.migrations import run_migrations\n\nrun_migrations()\n")
    (branch / "script.py.mako").write_text("# ${message}\n")
    (branch / "versions" / "0001.py").write_text(
        '''"""widget initial"""
from alembic import op
import sqlalchemy as sa

revision = "widget0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "widget_samples",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("label", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("widget_samples")
''')

    monkeypatch.setenv("DATABASE_URL", pg_url)
    store = fresh_store(pg_url)
    plugin_fixture.install(monkeypatch, SimplePlugin(
        PluginManifest(id="widget", display_name="W", version="1.0.0"),
        register=lambda r: (r.add_persistence_metadata(
            plugin_fixture.WidgetBase.metadata),
            r.add_migrations(str(branch)))))

    from apps.coordinator import migrate
    assert migrate.upgrade_all() == ["core", "widget"]

    tables = set(inspect(create_engine(pg_url)).get_table_names())
    assert "widget_samples" in tables
    assert {"alembic_version", "alembic_version_widget"} <= tables
    # and the app opens it: the schema is Alembic-owned, so no create_all
    assert store.engine() is not None
