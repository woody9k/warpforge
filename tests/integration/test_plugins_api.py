"""The operator's plugin view (/api/v1/plugins).

Read-only by design: the platform reports what is installed, what each
plugin contributed, and why anything is disabled.  Acquiring and installing
plugins stays outside the API — see docs/plugin-installation-design.md.
"""

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))


def _client(tmp_path, monkeypatch, plugins, extra_env=None):
    monkeypatch.setenv("FORGE_EAGER", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/plugins.db")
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


def test_reports_manifest_claims_beside_contributions(tmp_path, monkeypatch):
    import plugin_fixture

    client = _client(tmp_path, monkeypatch, [plugin_fixture.sample_plugin(
        owner="lab@example.org",
        safety_policies=["Widget assembly never exceeds 3 units."])])
    body = client.get("/api/v1/plugins").json()

    assert body["entry_point_group"] == "forge.plugins"
    assert body["platform_version"]
    (widget,) = body["plugins"]
    assert widget["id"] == "widget"
    assert widget["status"] == "active" and widget["error"] is None
    assert widget["display_name"] == "Widget Lab"
    assert widget["owner"] == "lab@example.org"
    assert widget["compatible_forge"] == ">=0.4,<0.5"
    assert widget["safety_policies"] == [
        "Widget assembly never exceeds 3 units."]
    # what it actually contributed, not just what it claimed
    assert widget["contributions"]["sage_tools"] == 2
    assert widget["contributions"]["persistence_metadata"] == 1


def test_empty_when_nothing_is_installed(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch, [])
    body = client.get("/api/v1/plugins").json()
    assert body["plugins"] == []
    assert body["platform_version"]


def test_disabled_plugin_reports_its_reason(tmp_path, monkeypatch):
    """The whole point of the page: when a plugin is not running, say why."""
    import plugin_fixture

    client = _client(tmp_path, monkeypatch, [plugin_fixture.sample_plugin()],
                     {"FORGE_PLUGINS_DISABLE": "widget"})
    (widget,) = client.get("/api/v1/plugins").json()["plugins"]
    assert widget["status"] == "disabled"
    assert "FORGE_PLUGINS_DISABLE" in widget["error"]
    # a disabled plugin contributed nothing, and says so
    assert widget["contributions"] == {}


def test_broken_plugin_reports_its_traceback(tmp_path, monkeypatch):
    import plugin_fixture
    from forge_sdk import PluginManifest, SimplePlugin

    def _explode(registry):
        raise RuntimeError("register blew up")

    broken = SimplePlugin(
        PluginManifest(id="broken", display_name="Broken", version="1.0.0"),
        register=_explode)
    client = _client(tmp_path, monkeypatch,
                     [broken, plugin_fixture.sample_plugin()])
    plugins = {p["id"]: p for p in client.get("/api/v1/plugins").json()["plugins"]}
    assert plugins["broken"]["status"] == "disabled"
    assert "register blew up" in plugins["broken"]["error"]
    assert plugins["widget"]["status"] == "active"


def test_incompatible_plugin_reports_the_version_range(tmp_path, monkeypatch):
    import plugin_fixture

    client = _client(tmp_path, monkeypatch, [plugin_fixture.sample_plugin(
        compatible_forge=">=99.0")])
    (widget,) = client.get("/api/v1/plugins").json()["plugins"]
    assert widget["status"] == "disabled"
    assert "requires Forge >=99.0" in widget["error"]
    assert widget["compatible_forge"] == ">=99.0"


def test_endpoint_is_read_only(tmp_path, monkeypatch):
    """No install/enable/disable verbs: acquiring a plugin executes code as
    this process, so it is an operator act outside the API."""
    import plugin_fixture

    client = _client(tmp_path, monkeypatch, [plugin_fixture.sample_plugin()])
    for method in ("post", "put", "patch", "delete"):
        response = getattr(client, method)("/api/v1/plugins")
        assert response.status_code == 405, method
