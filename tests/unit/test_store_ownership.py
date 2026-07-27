"""Persistence ownership split (platform-split Phase 2, risk R2).

Model classes for domain tables live with their plugins and reach the
platform only through registry.add_persistence_metadata.  Table names and
the unified Alembic history are unchanged — this suite pins the ownership
boundary, not new DDL.
"""

from __future__ import annotations

import sys

import pytest

from forge_sdk import PluginManifest, PluginRegistry, SimplePlugin


@pytest.fixture(autouse=True)
def _clean_registry():
    from apps.plugins.registry import reset_registry
    reset_registry()
    yield
    reset_registry()


GEOMETRY_TABLES = {"metrics", "experiments", "computation_results",
                   "validation_results", "candidate_scores"}
MATTER_TABLES = {"matter_configurations", "matter_analyses"}


def test_core_metadata_has_no_domain_tables():
    from apps.coordinator.store import Base

    core = set(Base.metadata.tables)
    assert not (core & GEOMETRY_TABLES)
    assert not (core & MATTER_TABLES)
    # the platform's own tables are still here
    assert {"workers", "fabric_worker_hosts", "sage_programs"} <= core


def test_plugin_metadata_owns_its_tables():
    from apps.coordinator.store_geometry import GeometryBase
    from apps.coordinator.store_matter import MatterBase

    assert set(GeometryBase.metadata.tables) == GEOMETRY_TABLES
    assert set(MatterBase.metadata.tables) == MATTER_TABLES


def test_all_metadata_covers_every_table():
    from apps.coordinator.store import all_metadata

    names = set()
    for m in all_metadata():
        names |= set(m.tables)
    assert GEOMETRY_TABLES | MATTER_TABLES <= names
    assert "sage_programs" in names


def test_compat_shims_route_to_owning_module():
    from apps.coordinator import store, store_geometry, store_matter

    assert store.save_experiment is store_geometry.save_experiment
    assert store.ExperimentRow is store_geometry.ExperimentRow
    assert store.save_matter_configuration is store_matter.save_matter_configuration
    assert store.MatterAnalysisRow is store_matter.MatterAnalysisRow
    with pytest.raises(AttributeError):
        store.not_a_store_function


def _fresh_store(monkeypatch, tmp_path, extra_env=None):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/ownership.db")
    for k, v in (extra_env or {}).items():
        monkeypatch.setenv(k, v)
    for mod in [m for m in list(sys.modules) if m.startswith("apps.")]:
        del sys.modules[mod]
    from apps.coordinator import store
    return store


def test_sqlite_bootstrap_creates_plugin_tables(monkeypatch, tmp_path):
    from sqlalchemy import inspect

    store = _fresh_store(monkeypatch, tmp_path)
    tables = set(inspect(store.engine()).get_table_names())
    assert GEOMETRY_TABLES | MATTER_TABLES <= tables
    assert "sage_programs" in tables


def test_disabled_plugin_tables_not_bootstrapped(monkeypatch, tmp_path):
    """A fresh SQLite dev database only materializes tables whose owning
    plugin is active — the persistence half of Forge-runs-without-plugins."""
    from sqlalchemy import inspect

    store = _fresh_store(monkeypatch, tmp_path,
                         {"FORGE_PLUGINS_DISABLE": "matter"})
    tables = set(inspect(store.engine()).get_table_names())
    assert not (tables & MATTER_TABLES)
    assert GEOMETRY_TABLES <= tables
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
