"""Choosing the active model provider from the admin surface.

Provider identity used to be environment-only (``FORGE_SAGE_PROVIDER``), which
was defensible while a file edit and a restart were the only way to enforce
"an operator decided this". Once authentication shipped, the admin role
enforces it directly — and the Providers screen could configure a provider
completely and then have no way to turn it on.

What these tests hold is the part that is easy to get wrong. Switching
provider changes what a program costs, where its text goes, and whether its
answers are *reasoned or canned* — so the failure modes worth guarding are
about honesty rather than mechanics:

* an environment pin still wins, and the API refuses rather than storing a
  choice the environment would silently override;
* a provider that cannot be constructed never becomes the active one;
* the audit records the **proven principal**, not the literal ``"admin"``;
* an unreadable setting **raises** instead of falling back to the mock, which
  would mean canned research output presented as real.
"""

from __future__ import annotations

import sys

import pytest


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_EAGER", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/act.db")
    monkeypatch.setenv("EXPERIMENTS_DIR", str(tmp_path / "exp"))
    monkeypatch.setenv("FORGE_DATA_DIR", str(tmp_path / "data"))
    # Deliberately *unset*: these tests are about the stored choice, and the
    # environment pin is what would mask it.
    monkeypatch.delenv("FORGE_SAGE_PROVIDER", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    for mod in [m for m in list(sys.modules) if m.startswith("apps.")]:
        del sys.modules[mod]
    from fastapi.testclient import TestClient
    from apps.api.main import app
    with TestClient(app) as client:
        yield client, tmp_path


# --------------------------------------------------------------- precedence

def test_with_nothing_chosen_the_platform_reports_the_mock_and_says_so(env):
    client, _ = env
    d = client.get("/api/v1/sage-admin/providers").json()
    assert d["active"] == "mock"
    assert d["active_source"] == "default"
    assert d["active_locked"] is False


def test_activating_a_provider_persists_and_takes_effect_without_restart(env):
    client, _ = env
    r = client.post("/api/v1/sage-admin/providers/mock/activate", json={})
    assert r.status_code == 200, r.text

    d = client.get("/api/v1/sage-admin/providers").json()
    assert d["active"] == "mock"
    assert d["active_source"] == "stored"

    from apps.coordinator import sage_gateway
    assert sage_gateway.active_provider_spec() == "mock"


def test_a_model_can_be_pinned_in_the_spec(env):
    """``local:qwen/qwen3.5-9b`` — pinning a model without editing the
    provider's stored config."""
    client, _ = env
    from apps.coordinator import sage_gateway

    # Register a provider that builds without any credential, so this test is
    # about spec handling rather than about the local provider's own config.
    monkey = sage_gateway._PROVIDERS
    monkey["fake"] = lambda model=None: _Fake(model)
    try:
        r = client.post("/api/v1/sage-admin/providers/fake/activate",
                        json={"model": "some/model-9b"})
        assert r.status_code == 200, r.text
        assert r.json()["active"] == "fake:some/model-9b"
        assert sage_gateway.active_provider_spec() == "fake:some/model-9b"
    finally:
        monkey.pop("fake", None)
        sage_gateway.reset_provider_cache()


class _Fake:
    def __init__(self, model=None):
        self.model = model


def test_the_environment_pin_still_wins_and_the_api_refuses_to_pretend(
        env, monkeypatch):
    """A control that appears to work and is silently overridden is worse
    than no control."""
    client, _ = env
    client.post("/api/v1/sage-admin/providers/mock/activate", json={})

    monkeypatch.setenv("FORGE_SAGE_PROVIDER", "mock")
    from apps.coordinator import sage_gateway
    sage_gateway.reset_provider_cache()

    d = client.get("/api/v1/sage-admin/providers").json()
    assert d["active_source"] == "environment"
    assert d["active_locked"] is True

    r = client.post("/api/v1/sage-admin/providers/mock/activate", json={})
    assert r.status_code == 409
    assert "FORGE_SAGE_PROVIDER" in r.json()["detail"]


# ------------------------------------------------------------------ refusals

def test_an_unknown_provider_is_refused(env):
    client, _ = env
    r = client.post("/api/v1/sage-admin/providers/nope/activate", json={})
    assert r.status_code == 404
    assert "nope" in r.json()["detail"]


def test_a_provider_that_cannot_be_built_never_becomes_active(env):
    """Constructed before it is stored: otherwise every subsequent role call
    fails instead of this one request."""
    client, _ = env
    r = client.post("/api/v1/sage-admin/providers/anthropic/activate", json={})
    assert r.status_code == 400, r.text

    d = client.get("/api/v1/sage-admin/providers").json()
    assert d["active"] == "mock"
    assert d["active_source"] == "default"     # nothing was stored


# -------------------------------------------------------------------- audit

@pytest.mark.auth
def test_the_audit_records_the_proven_principal_not_the_word_admin(
        tmp_path, monkeypatch):
    """The whole point of authentication is that the trail names a person.
    An earlier cut hardcoded ``"admin"``, which answers none of the questions
    the trail exists for when three accounts hold that role."""
    monkeypatch.setenv("FORGE_EAGER", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/audit.db")
    monkeypatch.setenv("EXPERIMENTS_DIR", str(tmp_path / "exp"))
    monkeypatch.setenv("FORGE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("FORGE_SAGE_PROVIDER", raising=False)
    monkeypatch.setenv("FORGE_AUTH", "required")
    monkeypatch.setenv("FORGE_ADMIN_USERNAME", "rosalind")
    monkeypatch.setenv("FORGE_ADMIN_PASSWORD", "franklin-1952-x")
    for mod in [m for m in list(sys.modules) if m.startswith("apps.")]:
        del sys.modules[mod]

    from fastapi.testclient import TestClient
    from apps.api.main import app
    with TestClient(app) as client:
        login = client.post("/api/v1/auth/login",
                            json={"username": "rosalind",
                                  "password": "franklin-1952-x"})
        assert login.status_code == 200, login.text
        r = client.post("/api/v1/sage-admin/providers/mock/activate", json={})
        assert r.status_code == 200, r.text

        from apps.coordinator import store
        row = store.get_setting_row("sage.active_provider")
        assert row is not None
        assert "rosalind" in row["updated_by"], row["updated_by"]
        assert row["updated_by"] != "admin"


# ------------------------------------------------------------------ honesty

def test_an_unreadable_setting_raises_rather_than_running_the_mock(
        env, monkeypatch):
    """The worst failure this subsystem can have.

    If reading the stored choice fails and we answer ``mock``, SAGE returns
    deterministic canned text that looks exactly like reasoned output. That is
    a hidden fallback (principle 7) presented as a result (principle 2), so a
    read failure has to be loud.
    """
    from apps.coordinator import sage_gateway, store

    sage_gateway.reset_provider_cache()

    def boom(_key):
        raise RuntimeError("connection reset by peer")

    monkeypatch.setattr(store, "get_setting", boom)
    with pytest.raises(RuntimeError, match="connection reset"):
        sage_gateway.active_provider_spec()


def test_a_missing_table_is_the_one_survivable_read_failure(env, monkeypatch):
    """Pre-migration, no operator *can* have chosen anything, so ``mock`` is
    the honest answer rather than a guess."""
    from sqlalchemy.exc import OperationalError

    from apps.coordinator import sage_gateway, store

    sage_gateway.reset_provider_cache()

    def missing(_key):
        raise OperationalError("SELECT 1", {},
                               Exception("no such table: platform_settings"))

    monkeypatch.setattr(store, "get_setting", missing)
    assert sage_gateway.active_provider_spec() == "mock"


# ------------------------------------------------------------------- health

def test_health_reports_the_provider_actually_in_use(env):
    """``/health`` read ``FORGE_SAGE_PROVIDER`` directly, which was correct
    while that was the only way to choose one. Once the choice could be
    stored, a deployment running a local model had a health endpoint calmly
    reporting ``mock`` — misreporting exactly the thing an operator opens it
    to confirm. Found by driving the live stack, not by this suite.
    """
    client, _ = env
    from apps.coordinator import sage_gateway

    sage_gateway._PROVIDERS["fake"] = lambda model=None: _Fake(model)
    try:
        client.post("/api/v1/sage-admin/providers/fake/activate", json={})
        sage = client.get("/api/v1/health").json()["sage"]
        assert sage["provider"] == "fake", sage
        assert sage["provider_source"] == "stored"
    finally:
        sage_gateway._PROVIDERS.pop("fake", None)
        sage_gateway.reset_provider_cache()
