"""App-level plugin wiring (platform-split Phase 2).

The geometry and matter domains reach the API through the plugin registry.
These tests pin the wiring: routes still served, plugin status surfaced in
/api/v1/health, and FORGE_PLUGINS_DISABLE actually withdrawing a domain's
endpoints without touching the rest of the platform.
"""

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))


def _fresh_client(tmp_path, monkeypatch, extra_env=None):
    monkeypatch.setenv("FORGE_EAGER", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/forge-test.db")
    monkeypatch.setenv("EXPERIMENTS_DIR", str(tmp_path / "experiments"))
    for k, v in (extra_env or {}).items():
        monkeypatch.setenv(k, v)
    for mod in [m for m in list(sys.modules) if m.startswith("apps.")]:
        del sys.modules[mod]
    from fastapi.testclient import TestClient
    from apps.api.main import app
    return TestClient(app)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    return _fresh_client(tmp_path, monkeypatch)


def test_plugin_routes_served_and_reported(client):
    # both domains reachable through registry-mounted routers
    metrics = client.get("/api/v1/metrics")
    assert metrics.status_code == 200
    assert {m["name"] for m in metrics.json()} >= {"minkowski", "schwarzschild"}
    assert client.get("/api/v1/matter/materials").status_code == 200

    health = client.get("/api/v1/health").json()
    plugins = {p["id"]: p for p in health["plugins"]}
    assert set(plugins) == {"geometry", "matter"}
    for p in plugins.values():
        assert p["status"] == "active"
        assert p["error"] is None
        assert p["contributions"]["api_routers"] == 1
        assert p["contributions"]["sage_tools"] > 0
    assert plugins["geometry"]["display_name"] == "Spacetime Geometry (Metric Forge)"


def test_operator_disable_withdraws_domain(tmp_path, monkeypatch):
    client = _fresh_client(tmp_path, monkeypatch,
                           {"FORGE_PLUGINS_DISABLE": "matter"})

    # matter endpoints are gone, not erroring
    assert client.get("/api/v1/matter/materials").status_code == 404

    # geometry and the platform shell are untouched
    assert client.get("/api/v1/metrics").status_code == 200
    health = client.get("/api/v1/health")
    assert health.status_code == 200
    plugins = {p["id"]: p for p in health.json()["plugins"]}
    assert plugins["matter"]["status"] == "disabled"
    assert "FORGE_PLUGINS_DISABLE" in plugins["matter"]["error"]
    assert plugins["geometry"]["status"] == "active"


def test_platform_shell_survives_all_plugins_disabled(tmp_path, monkeypatch):
    """The 'Forge runs without plugins' property, approximated with the two
    in-repo plugins force-disabled: shell, health, fabric, and SAGE stay up."""
    client = _fresh_client(tmp_path, monkeypatch,
                           {"FORGE_PLUGINS_DISABLE": "geometry,matter"})

    assert client.get("/api/v1/metrics").status_code == 404
    assert client.get("/api/v1/matter/materials").status_code == 404

    health = client.get("/api/v1/health")
    assert health.status_code == 200
    body = health.json()
    assert all(p["status"] == "disabled" for p in body["plugins"])
    # core subsystems still routed
    assert client.get("/api/v1/workers").status_code == 200
    assert client.get("/api/v1/sage/programs").status_code == 200
