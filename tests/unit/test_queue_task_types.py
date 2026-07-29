"""Generic queue workers + plugin task types (platform-split D6).

The Celery workers are platform infrastructure; the geometry pipeline's
task types reach them only through the plugin registry.  Wire names and
queue assignments are part of the queue protocol and must not drift.
"""

from __future__ import annotations

import pytest

import sys
from pathlib import Path

from forge_sdk import PluginManifest, PluginRegistry, QueueTaskType, SimplePlugin

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(autouse=True)
def _clean_registry():
    from apps.plugins.registry import reset_registry
    reset_registry()
    yield
    reset_registry()


def test_plugin_task_types_registered_with_wire_names(monkeypatch):
    import plugin_fixture
    from apps.plugins.registry import get_registry

    plugin_fixture.install(monkeypatch, plugin_fixture.sample_plugin())
    types = {tt.name: tt for _pid, tt in get_registry().task_types()}
    assert types["forge.run_widget"].queue == "symbolic"


def test_worker_bootstrap_installs_registered_tasks(monkeypatch):
    import plugin_fixture
    from apps.queue_app import celery_app
    from apps.queue_worker import install_registered_tasks

    plugin_fixture.install(monkeypatch, plugin_fixture.sample_plugin())
    installed = install_registered_tasks(celery_app)
    assert "forge.run_widget" in installed
    assert "forge.run_widget" in celery_app.tasks
    # idempotent: a second bootstrap re-lists, never double-registers
    assert install_registered_tasks(celery_app) == installed


def test_producer_routing_follows_plugin_declaration(monkeypatch):
    import plugin_fixture
    from apps.queue_app import _plugin_route

    plugin_fixture.install(monkeypatch, plugin_fixture.sample_plugin())
    assert _plugin_route("forge.run_widget", None, None, None) == \
        {"queue": "symbolic"}
    # unknown names fall through to Celery's default, never guessed
    assert _plugin_route("forge.mystery_task", None, None, None) is None


def test_task_type_collision_disables_second_plugin():
    def _plugin(pid, name):
        return SimplePlugin(
            PluginManifest(id=pid, display_name=pid, version="1.0.0"),
            register=lambda r: r.add_task_type(
                QueueTaskType(name=name, queue="q", handler=lambda t, p: p)))

    reg = PluginRegistry(forge_version="0.4.0")
    first = reg.register_plugin(_plugin("first-plugin", "forge.same_task"))
    second = reg.register_plugin(_plugin("second-plugin", "forge.same_task"))
    assert first.status == "active"
    assert second.status == "disabled"
    assert "already contributed" in second.error
    assert len(reg.task_types()) == 1


def test_handlerless_task_type_rejected():
    reg = PluginRegistry(forge_version="0.4.0")
    plugin = SimplePlugin(
        PluginManifest(id="lazy-plugin", display_name="x", version="1.0.0"),
        register=lambda r: r.add_task_type(
            QueueTaskType(name="forge.noop", queue="q", handler=None)))
    rec = reg.register_plugin(plugin)
    assert rec.status == "disabled"
    assert "needs a name and a handler" in rec.error
