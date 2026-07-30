"""Per-plugin Alembic branches (backlog P-5).

A plugin that persists anything owns its own migration branch and its own
version table, so plugin schema advances independently of core schema.
Before this, a plugin's tables existed on a server database only if a
revision for them happened to sit in the *platform's* chain — true for
geometry and matter only because those domains used to live here. A plugin
the platform had never heard of had no schema at all: confirmed against a
real PostgreSQL as ``relation "pendulum_runs" does not exist``.

These run on SQLite. The PostgreSQL half — where this actually mattered —
is in ``test_schema_ownership.py`` under the ``postgres`` marker.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

INITIAL_REVISION = '''\
"""widget initial schema"""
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
'''

ENV_PY = '''\
from forge_sdk.migrations import run_migrations

run_migrations()
'''


@pytest.fixture()
def branch(tmp_path):
    """A plugin migration branch on disk, as an installed plugin would ship."""
    root = tmp_path / "widget-migrations"
    (root / "versions").mkdir(parents=True)
    (root / "env.py").write_text(ENV_PY)
    (root / "script.py.mako").write_text(
        "# ${message}\nrevision = ${repr(up_revision)}\n")
    (root / "versions" / "0001_initial.py").write_text(INITIAL_REVISION)
    return root


@pytest.fixture()
def env(tmp_path, monkeypatch, branch):
    """A platform with the widget plugin installed, declaring migrations."""
    import plugin_fixture
    from forge_sdk import PluginManifest, SimplePlugin

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/p5.db")
    for mod in [m for m in list(sys.modules) if m.startswith("apps.")]:
        del sys.modules[mod]

    def _register(registry):
        registry.add_persistence_metadata(plugin_fixture.WidgetBase.metadata)
        registry.add_migrations(str(branch))

    plugin = SimplePlugin(
        PluginManifest(id="widget", display_name="Widget Lab", version="1.0.0"),
        register=_register)
    plugin_fixture.install(monkeypatch, plugin)
    return tmp_path


def _tables(url: str) -> set[str]:
    from sqlalchemy import create_engine, inspect

    return set(inspect(create_engine(url)).get_table_names())


def test_a_plugin_branch_creates_its_tables_and_stamps_its_own_version(env):
    from apps.coordinator import migrate

    assert [label for label, _loc, _tbl in migrate.planned()] == ["core", "widget"]
    assert migrate.upgrade_all() == ["core", "widget"]

    tables = _tables(f"sqlite:///{env}/p5.db")
    assert "widget_samples" in tables            # the plugin's own table
    assert "sage_programs" in tables             # core still migrated
    # Two version tables, not one: a shared one would make the last branch to
    # run believe it had superseded the others.
    assert {"alembic_version", "alembic_version_widget"} <= tables


def test_upgrading_is_idempotent(env):
    from apps.coordinator import migrate

    migrate.upgrade_all()
    migrate.upgrade_all()                        # must not collide
    assert "widget_samples" in _tables(f"sqlite:///{env}/p5.db")


def test_core_only_leaves_plugin_schema_alone(env):
    """Upgrading Forge must not run a plugin's migrations: the two
    distributions version independently, and an operator upgrading the
    platform has not consented to a plugin's schema change."""
    from apps.coordinator import migrate

    assert migrate.upgrade_all(core_only=True) == ["core"]
    tables = _tables(f"sqlite:///{env}/p5.db")
    assert "sage_programs" in tables
    assert "widget_samples" not in tables
    assert "alembic_version_widget" not in tables


def test_a_branch_pointing_nowhere_fails_loudly(tmp_path, monkeypatch):
    """The failure mode this will actually hit: a plugin that resolved its
    script_location from the working directory, then got installed."""
    import plugin_fixture
    from forge_sdk import PluginManifest, SimplePlugin

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/p5b.db")
    for mod in [m for m in list(sys.modules) if m.startswith("apps.")]:
        del sys.modules[mod]
    plugin_fixture.install(monkeypatch, SimplePlugin(
        PluginManifest(id="lost", display_name="L", version="1.0.0"),
        register=lambda r: r.add_migrations("migrations-that-do-not-exist")))

    from apps.coordinator import migrate

    with pytest.raises(RuntimeError, match="not a directory"):
        migrate.upgrade_all()


def test_two_plugins_cannot_share_a_version_table():
    from forge_sdk import PluginManifest, PluginRegistry, SimplePlugin

    reg = PluginRegistry(forge_version="0.4.0")
    reg.register_plugin(SimplePlugin(
        PluginManifest(id="a", display_name="A", version="1.0.0"),
        register=lambda r: r.add_migrations("/tmp/a", version_table="shared")))
    record = reg.register_plugin(SimplePlugin(
        PluginManifest(id="b", display_name="B", version="1.0.0"),
        register=lambda r: r.add_migrations("/tmp/b", version_table="shared")))
    assert record.status == "disabled"
    assert "already used" in record.error


def test_a_disabled_plugin_withdraws_its_branch(monkeypatch):
    """A disabled plugin's migrations must not run — its tables are not in
    use, and running them would be schema change nobody asked for."""
    import plugin_fixture
    from apps.plugins.registry import get_registry
    from forge_sdk import PluginManifest, SimplePlugin

    plugin_fixture.install(monkeypatch, SimplePlugin(
        PluginManifest(id="widget", display_name="W", version="1.0.0"),
        register=lambda r: r.add_migrations("/tmp/widget")))
    registry = get_registry()
    assert [pid for pid, _ in registry.migrations()] == ["widget"]
    registry.disable_plugin("widget", "operator")
    assert registry.migrations() == []
