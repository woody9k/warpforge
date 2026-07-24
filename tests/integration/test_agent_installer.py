"""Agent installer distribution: script templating, bundle integrity,
bundle contents allowlist, and preflight behavior."""

import hashlib
import io
import sys
import tarfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_EAGER", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/forge-test.db")
    monkeypatch.setenv("EXPERIMENTS_DIR", str(tmp_path / "experiments"))
    monkeypatch.setenv("FORGE_DATA_DIR", str(tmp_path / "data"))
    for mod in [m for m in list(sys.modules) if m.startswith("apps.")]:
        del sys.modules[mod]
    from fastapi.testclient import TestClient
    from apps.api.main import app
    with TestClient(app) as c:
        yield c


def test_installer_script_served_with_coordinator_url(client):
    r = client.get("/install/agent.sh")
    assert r.status_code == 200
    body = r.text
    assert "__COORDINATOR_URL__" not in body        # placeholder substituted
    assert "http://testserver" in body
    assert "set -euo pipefail" in body
    assert "sha256sum" in body                      # bundle verification present
    assert "systemd" in body


def test_bundle_checksum_matches_and_contents_are_allowlisted(client):
    bundle = client.get("/install/agent-bundle.tar.gz")
    assert bundle.status_code == 200
    digest = client.get("/install/agent-bundle.sha256").text.strip()
    assert hashlib.sha256(bundle.content).hexdigest() == digest

    with tarfile.open(fileobj=io.BytesIO(bundle.content), mode="r:gz") as tf:
        names = tf.getnames()
    # the agent needs these
    assert any(n.startswith("apps/agent") for n in names)
    assert any(n.startswith("packages/forge_fabric") for n in names)
    assert any(n.startswith("packages/forge_math") for n in names)
    assert any(n.startswith("metrics/minkowski") for n in names)
    assert "pyproject.toml" in names
    assert "docker/requirements-agent.txt" in names
    # the agent must NOT receive service internals or secrets
    assert not any("store.py" in n for n in names)          # no DB layer
    assert not any(n.startswith("apps/api") for n in names)  # no service code
    assert not any(".forge-data" in n or "fabric-ca" in n for n in names)
    assert not any("__pycache__" in n for n in names)


def test_preflight_reports_eligibility(client):
    from apps.agent.preflight import run_preflight
    eligible, checks = run_preflight("http://testserver-nonexistent:1")
    names = {c["name"]: c for c in checks}
    assert names["python_version"]["ok"]
    assert not names["coordinator"]["ok"]           # unreachable → hard fail
    assert eligible is False
    eligible2, checks2 = run_preflight(None)
    assert eligible2 is False                       # no coordinator URL → not eligible
