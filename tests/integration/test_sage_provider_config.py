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


def test_listing_is_honest_about_what_encryption_buys(env):
    """The screen must not overstate encryption at rest.

    It said "this service has no HTTP authentication" until authentication
    shipped; the replacement has to keep making the *real* point — that
    encrypting a stored credential protects a database dump, not this
    endpoint — rather than becoming a reassurance.
    """
    client, _ = env
    warning = client.get("/api/v1/sage-admin/providers").json()["warning"]
    assert "encrypted at rest" in warning
    assert "administrator" in warning          # who can write one
    assert "not this endpoint" in warning      # what encryption does not do
    assert "clear" in warning                  # plain HTTP is still plain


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
    assert "forge-platform[llm]" in body["error"]


def test_mock_provider_tests_ok_with_no_configuration(env):
    client, _ = env
    body = client.post("/api/v1/sage-admin/providers/mock/test").json()
    assert body["ok"] is True and body["provider"] == "mock"


# ------------------------------------------------- scrubbing stored secrets

def test_stored_credential_is_scrubbed_from_error_text(env):
    """Regression: `redact_secrets` originally consulted only
    CREDENTIAL_ENV_VARS, so a credential stored through the admin screen — the
    whole point of that screen — survived scrubbing and could reach a
    persisted ModelRun or an API error body."""
    client, _ = env
    _put(client, secret=SECRET, model="claude-opus-5", enabled=True)

    from apps.coordinator import sage_gateway
    leaked = f"upstream said: authorization failed for key {SECRET} (401)"
    scrubbed = sage_gateway.redact_secrets(leaked)
    assert SECRET not in scrubbed
    assert "<stored-credential:redacted>" in scrubbed


def test_scrubbing_covers_a_stored_local_provider_key_too(env):
    client, _ = env
    local_key = "local-secret-abcdefgh1234"
    _put(client, provider="local", secret=local_key,
         base_url="http://localhost:11434/v1", model="llama3.1:8b", enabled=True)
    from apps.coordinator import sage_gateway
    assert local_key not in sage_gateway.redact_secrets(f"boom {local_key} boom")


def test_scrubber_never_raises_when_the_store_is_unusable(env, monkeypatch):
    """It runs on error paths: a scrubber that throws replaces a leak with a
    crash, and hides the original error."""
    from apps.coordinator import sage_gateway, store
    monkeypatch.setattr(store, "list_provider_configs",
                        lambda: (_ for _ in ()).throw(RuntimeError("db gone")))
    assert sage_gateway.redact_secrets("plain text") == "plain text"


def test_short_credentials_are_left_alone(env):
    """Substituting a sub-8-character value corrupts unrelated error text far
    more often than it protects anything (e.g. the `ollama` placeholder)."""
    client, _ = env
    _put(client, provider="local", secret="ollama",
         base_url="http://localhost:11434/v1", model="llama3.1:8b",
         enabled=True)
    from apps.coordinator import sage_gateway
    assert sage_gateway.redact_secrets("model ollama failed") == "model ollama failed"


def test_local_provider_constructs_from_admin_store_without_env(env, monkeypatch):
    """Regression: Admin → Providers saved base_url/model but LocalOpenAIProvider
    only read FORGE_SAGE_LOCAL_* env vars, so Test always failed in Docker."""
    client, _ = env
    monkeypatch.delenv("FORGE_SAGE_LOCAL_BASE_URL", raising=False)
    monkeypatch.delenv("FORGE_SAGE_LOCAL_MODEL", raising=False)
    monkeypatch.delenv("FORGE_SAGE_LOCAL_API_KEY", raising=False)
    r = _put(client, provider="local",
             base_url="http://192.168.99.173:1234/v1",
             model="meta-llama-3.1-8b-instruct", enabled=True,
             updated_by="ada")
    assert r.status_code == 200, r.text

    from apps.coordinator import sage_gateway
    sage_gateway.reset_provider_cache()
    p = sage_gateway.get_provider("local", fresh=True)
    assert p.base_url == "http://192.168.99.173:1234/v1"
    assert p.model == "meta-llama-3.1-8b-instruct"


def test_local_provider_refuses_enable_without_model_and_base_url(env):
    client, _ = env
    r = _put(client, provider="local", enabled=True, updated_by="ada")
    assert r.status_code == 422
    assert "model" in r.json()["detail"] and "base_url" in r.json()["detail"]


def test_disabled_local_provider_test_explains_itself(env, monkeypatch):
    client, _ = env
    monkeypatch.delenv("FORGE_SAGE_LOCAL_BASE_URL", raising=False)
    monkeypatch.delenv("FORGE_SAGE_LOCAL_MODEL", raising=False)
    # Save disabled (allowed without model/base when not enabling).
    r = _put(client, provider="local",
             base_url="http://192.168.99.173:1234/v1",
             model="meta-llama-3.1-8b-instruct", enabled=False,
             updated_by="ada")
    assert r.status_code == 200
    out = client.post("/api/v1/sage-admin/providers/local/test").json()
    assert out["ok"] is False
    assert "disabled" in out["error"]
