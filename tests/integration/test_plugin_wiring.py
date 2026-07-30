"""App-level plugin wiring (platform-split Phase 2/3).

Asserted against the synthetic widget plugin (tests/plugin_fixture.py), not
against geometry or matter: the platform's contract tests must keep working
when no domain plugin exists in this repository at all.  The properties
under test are the contract's, not any domain's — routes served, status
reported, operator disable withdrawing a plugin cleanly, and the platform
standing up with no plugins whatsoever.
"""

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))


def _fresh_client(tmp_path, monkeypatch, plugins, extra_env=None):
    monkeypatch.setenv("FORGE_EAGER", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/forge-test.db")
    monkeypatch.setenv("EXPERIMENTS_DIR", str(tmp_path / "experiments"))
    for k, v in (extra_env or {}).items():
        monkeypatch.setenv(k, v)
    for mod in [m for m in list(sys.modules) if m.startswith("apps.")]:
        del sys.modules[mod]
    import plugin_fixture

    plugin_fixture.install(monkeypatch, *plugins)
    from fastapi.testclient import TestClient
    from apps.api.main import app
    return TestClient(app)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    import plugin_fixture
    return _fresh_client(tmp_path, monkeypatch, [plugin_fixture.sample_plugin()])


def test_plugin_routes_served_and_reported(client):
    assert client.get("/api/v1/widgets").json() == [
        {"id": "sample", "label": "sample widget"}]

    health = client.get("/api/v1/health").json()
    plugins = {p["id"]: p for p in health["plugins"]}
    assert set(plugins) == {"widget"}
    widget = plugins["widget"]
    assert widget["status"] == "active" and widget["error"] is None
    assert widget["display_name"] == "Widget Lab"
    assert widget["contributions"] == {
        "api_routers": 1, "sage_tools": 2, "selftest_suites": 1,
        "task_types": 1, "persistence_metadata": 1, "sage_packs": 1,
        "experiment_protocols": 1}


def test_operator_disable_withdraws_plugin(tmp_path, monkeypatch):
    import plugin_fixture

    client = _fresh_client(tmp_path, monkeypatch, [plugin_fixture.sample_plugin()],
                           {"FORGE_PLUGINS_DISABLE": "widget"})

    # the plugin's route is gone, not erroring
    assert client.get("/api/v1/widgets").status_code == 404

    health = client.get("/api/v1/health")
    assert health.status_code == 200
    widget = {p["id"]: p for p in health.json()["plugins"]}["widget"]
    assert widget["status"] == "disabled"
    assert "FORGE_PLUGINS_DISABLE" in widget["error"]


def test_platform_serves_itself_with_no_plugins(tmp_path, monkeypatch):
    """The behavioral requirement in full: no plugin installed at all, and
    the shell, health, fabric, and SAGE surfaces still work."""
    client = _fresh_client(tmp_path, monkeypatch, [])

    health = client.get("/api/v1/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok"          # not degraded: core checks only
    assert body["plugins"] == []
    assert client.get("/api/v1/workers").status_code == 200
    assert client.get("/api/v1/sage/programs").status_code == 200
    assert client.get("/api/v1/queue-workers").status_code == 200


def test_broken_plugin_is_isolated_and_reported(tmp_path, monkeypatch):
    """A plugin whose register hook raises must not take the platform — or
    a healthy sibling — down with it."""
    import plugin_fixture
    from forge_sdk import PluginManifest, SimplePlugin

    def _explode(registry):
        raise RuntimeError("plugin is broken")

    broken = SimplePlugin(
        PluginManifest(id="broken", display_name="Broken", version="1.0.0"),
        register=_explode)
    client = _fresh_client(tmp_path, monkeypatch,
                           [broken, plugin_fixture.sample_plugin()])

    plugins = {p["id"]: p for p in client.get("/api/v1/health").json()["plugins"]}
    assert plugins["broken"]["status"] == "disabled"
    assert "plugin is broken" in plugins["broken"]["error"]
    assert plugins["widget"]["status"] == "active"
    assert client.get("/api/v1/widgets").status_code == 200
