"""Persistence ownership split (platform-split Phase 2, risk R2).

Model classes for domain tables live with their plugins and reach the
platform only through registry.add_persistence_metadata.  Table names and
the unified Alembic history are unchanged — this suite pins the ownership
boundary, not new DDL.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from forge_sdk import PluginManifest, PluginRegistry, SimplePlugin

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

#: Tables the synthetic plugin owns.  Domain tables are asserted in the
#: experiments repository, where the domains live.
PLUGIN_TABLES = {"widget_samples"}


def test_core_metadata_holds_only_platform_tables():
    from apps.coordinator.store import Base
    import plugin_fixture

    core = set(Base.metadata.tables)
    assert plugin_fixture.TABLE_NAME not in core
    assert {"workers", "fabric_worker_hosts", "sage_programs"} <= core


def test_plugin_metadata_owns_its_tables():
    import plugin_fixture

    assert set(plugin_fixture.WidgetBase.metadata.tables) == PLUGIN_TABLES


def test_all_metadata_covers_core_plus_active_plugins(monkeypatch):
    import plugin_fixture
    from apps.coordinator.store import all_metadata

    plugin_fixture.install(monkeypatch, plugin_fixture.sample_plugin())
    names = set()
    for m in all_metadata():
        names |= set(m.tables)
    assert PLUGIN_TABLES <= names
    assert "sage_programs" in names


def _fresh_store(monkeypatch, tmp_path, extra_env=None):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/ownership.db")
    for k, v in (extra_env or {}).items():
        monkeypatch.setenv(k, v)
    for mod in [m for m in list(sys.modules) if m.startswith("apps.")]:
        del sys.modules[mod]
    import plugin_fixture

    plugin_fixture.install(monkeypatch, plugin_fixture.sample_plugin())
    from apps.coordinator import store
    return store


def test_sqlite_bootstrap_creates_plugin_tables(monkeypatch, tmp_path):
    from sqlalchemy import inspect

    store = _fresh_store(monkeypatch, tmp_path)
    tables = set(inspect(store.engine()).get_table_names())
    assert PLUGIN_TABLES <= tables
    assert "sage_programs" in tables


def test_disabled_plugin_tables_not_bootstrapped(monkeypatch, tmp_path):
    """A fresh SQLite dev database only materializes tables whose owning
    plugin is active — the persistence half of Forge-runs-without-plugins."""
    from sqlalchemy import inspect

    store = _fresh_store(monkeypatch, tmp_path,
                         {"FORGE_PLUGINS_DISABLE": "widget"})
    tables = set(inspect(store.engine()).get_table_names())
    assert not (tables & PLUGIN_TABLES)
    assert "sage_programs" in tables


def test_cross_plugin_table_collision_disables_second():
    from sqlalchemy import Column, MetaData, String, Table

    def _plugin(pid, metadata):
        return SimplePlugin(
            PluginManifest(id=pid, display_name=pid, version="1.0.0"),
            register=lambda r: r.add_persistence_metadata(metadata))

    m1, m2 = MetaData(), MetaData()
    Table("shared_observations", m1, Column("id", String(64), primary_key=True))
    Table("shared_observations", m2, Column("id", String(64), primary_key=True))

    reg = PluginRegistry(forge_version="0.4.0")
    first = reg.register_plugin(_plugin("first-plugin", m1))
    second = reg.register_plugin(_plugin("second-plugin", m2))
    assert first.status == "active"
    assert second.status == "disabled"
    assert "already contributed" in second.error
    assert len(reg.persistence_metadata()) == 1
