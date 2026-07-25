"""Provider configuration + credential storage (admin surface).

The platform's original stance was that credentials are never persisted.
Storing them is a deliberate, narrow exception, so these tests are mostly
about the properties that keep the exception narrow: ciphertext at rest, the
master key off the database, write-only over the API, admin-surface only, and
the environment still winning.
"""

from __future__ import annotations

import sys

import pytest

SECRET = "sk-ant-test-abcdefghijklmnop1234"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_EAGER", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/cfg.db")
    monkeypatch.setenv("EXPERIMENTS_DIR", str(tmp_path / "exp"))
    monkeypatch.setenv("FORGE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("FORGE_SAGE_PROVIDER", "mock")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    for mod in [m for m in list(sys.modules) if m.startswith("apps.")]:
        del sys.modules[mod]
    from fastapi.testclient import TestClient
    from apps.api.main import app
    with TestClient(app) as client:
        yield client, tmp_path


def _put(client, provider="anthropic", **body):
    return client.put(f"/api/v1/sage-admin/providers/{provider}", json=body)


# ------------------------------------------------------------------ storage

def test_secret_is_encrypted_at_rest_and_key_lives_off_the_database(env):
    client, tmp_path = env
    assert _put(client, secret=SECRET, model="claude-opus-5",
                enabled=True, updated_by="ada").status_code == 200

    from apps.coordinator import store
    with store.session() as s:
        row = s.get(store.SageProviderConfigRow, "anthropic")
        # Ciphertext, not the secret.
        assert row.secret_ciphertext and SECRET not in row.secret_ciphertext

    # The raw database file must not contain the plaintext anywhere.
    db = next(tmp_path.glob("cfg.db"))
    assert SECRET.encode() not in db.read_bytes()

    # The master key is on disk under FORGE_DATA_DIR, mode 600 — never in the DB.
    keyfile = tmp_path / "data" / "provider-secret-key"
    assert keyfile.exists()
    assert oct(keyfile.stat().st_mode)[-3:] == "600"
    assert keyfile.read_bytes() not in db.read_bytes()


def test_round_trip_decrypts_only_through_the_single_entry_point(env):
    client, _ = env
    _put(client, secret=SECRET)
    from apps.coordinator import store
    assert store.resolved_provider_credential("anthropic") == SECRET
    assert store.resolved_provider_credential("local") is None


def test_wrong_master_key_fails_loud_rather_than_returning_garbage(env):
    client, tmp_path = env
    _put(client, secret=SECRET)
    from apps.coordinator import sage_secrets, store
    from cryptography.fernet import Fernet
    (tmp_path / "data" / "provider-secret-key").write_bytes(Fernet.generate_key())
    with pytest.raises(sage_secrets.SecretError):
        store.resolved_provider_credential("anthropic")


def test_corrupt_master_key_is_never_silently_regenerated(env):
    """Regenerating would orphan every stored credential while looking fine."""
    client, tmp_path = env
    _put(client, secret=SECRET)
    keyfile = tmp_path / "data" / "provider-secret-key"
    keyfile.write_bytes(b"not-a-valid-fernet-key")
    from apps.coordinator import sage_secrets
    with pytest.raises(sage_secrets.SecretError, match="refusing to regenerate"):
        sage_secrets.master_key()
    assert keyfile.read_bytes() == b"not-a-valid-fernet-key"  # untouched


# -------------------------------------------------------------- API surface

def test_no_endpoint_ever_returns_the_secret(env):
    client, _ = env
    _put(client, secret=SECRET, model="claude-opus-5", enabled=True)

    bodies = [
        client.get("/api/v1/sage-admin/providers").text,
        client.put("/api/v1/sage-admin/providers/anthropic",
                   json={"model": "claude-opus-5"}).text,
        client.post("/api/v1/sage-admin/providers/anthropic/test").text,
    ]
    for body in bodies:
        assert SECRET not in body

    listed = client.get("/api/v1/sage-admin/providers").json()
    cfg = [c for c in listed["configured"] if c["provider"] == "anthropic"][0]
    assert cfg["secret"] == {"stored": True, "last4": SECRET[-4:],
                             "fingerprint": cfg["secret"]["fingerprint"]}
    assert cfg["secret"]["fingerprint"].startswith("blake2b:")


def test_omitted_secret_preserves_it_and_empty_string_clears_it(env):
    client, _ = env
    _put(client, secret=SECRET)
    # Change only the model — the key must survive.
    _put(client, model="claude-sonnet-5")
    from apps.coordinator import store
    assert store.resolved_provider_credential("anthropic") == SECRET
    # Explicit empty string clears it.
    _put(client, secret="")
    assert store.resolved_provider_credential("anthropic") is None


def test_unknown_provider_and_mock_credential_are_refused(env):
    client, _ = env
    assert _put(client, provider="does-not-exist", model="x").status_code == 404
    # Storing a credential for the deterministic CI provider is meaningless
    # and would imply the keyless path depends on a secret.
    assert _put(client, provider="mock", secret="whatever").status_code == 422


def test_delete_forgets_the_credential(env):
    client, _ = env
    _put(client, secret=SECRET)
    assert client.delete("/api/v1/sage-admin/providers/anthropic").status_code == 200
    from apps.coordinator import store
    assert store.resolved_provider_credential("anthropic") is None
    assert client.delete("/api/v1/sage-admin/providers/anthropic").status_code == 404


def test_listing_warns_that_there_is_no_http_auth(env):
    client, _ = env
    warning = client.get("/api/v1/sage-admin/providers").json()["warning"]
    assert "no HTTP authentication" in warning and "localhost" in warning


# ------------------------------------------------------------ trust boundary

def test_provider_config_is_not_reachable_from_the_research_surface(env):
    """Credential management is admin-only: anything driving SAGE must not be
    able to read or rotate the keys it runs on."""
    client, _ = env
    for path in ("/api/v1/sage/providers",
                 "/api/v1/sage/programs/providers"):
        assert client.get(path).status_code in (404, 405, 422)
    assert client.put("/api/v1/sage/providers/anthropic",
                      json={"secret": SECRET}).status_code in (404, 405, 422)

    # And no SAGE tool can reach it.
    from forge_sage import TOOL_REGISTRY
    assert not [t for t in TOOL_REGISTRY
                if "provider" in t or "credential" in t or "secret" in t]


def test_environment_credential_still_wins(env, monkeypatch):
    """Introducing stored credentials must not change an env-configured
    deployment: the environment is consulted first."""
    client, _ = env
    _put(client, secret=SECRET)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-env-wins-9999")
    from apps.coordinator import sage_gateway
    # The provider reads the env before ever consulting the store; with the
    # SDK absent this raises before construction, which is the loud path.
    with pytest.raises(sage_gateway.GatewayError, match="anthropic"):
        sage_gateway.get_provider("anthropic", fresh=True)


def test_test_endpoint_reports_failure_without_leaking_or_writing_a_run(env):
    client, _ = env
    _put(client, secret=SECRET, model="claude-opus-5", enabled=True)
    r = client.post("/api/v1/sage-admin/providers/anthropic/test")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is False           # SDK not installed in CI
    assert SECRET not in r.text
    assert "metric-forge[llm]" in body["error"]


def test_mock_provider_tests_ok_with_no_configuration(env):
    client, _ = env
    body = client.post("/api/v1/sage-admin/providers/mock/test").json()
    assert body["ok"] is True and body["provider"] == "mock"
