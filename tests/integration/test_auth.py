"""Operator authentication (the gate, not just the endpoints).

Everything here runs with ``FORGE_AUTH=required``, which the rest of the
suite turns off. The gate is a middleware rather than a per-route
dependency because a forgotten dependency is a silently public endpoint; the
price is that the exemption list must be exactly right, so the list itself is
asserted below.
"""

from __future__ import annotations

import sys

import pytest

pytestmark = pytest.mark.auth

ADMIN_PASSWORD = "correct-horse-battery"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_EAGER", "1")
    monkeypatch.setenv("FORGE_AUTH", "required")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/auth.db")
    monkeypatch.setenv("EXPERIMENTS_DIR", str(tmp_path / "experiments"))
    monkeypatch.setenv("FORGE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("FORGE_ADMIN_USERNAME", "root")
    monkeypatch.setenv("FORGE_ADMIN_PASSWORD", ADMIN_PASSWORD)
    for mod in [m for m in list(sys.modules) if m.startswith("apps.")]:
        del sys.modules[mod]
    from fastapi.testclient import TestClient
    from apps.api.main import app
    with TestClient(app) as client:
        yield client


def _login(client, username="root", password=ADMIN_PASSWORD):
    r = client.post("/api/v1/auth/login",
                    json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r


# ------------------------------------------------------------------ the gate

def test_an_unauthenticated_request_is_refused(env):
    assert env.get("/api/v1/sage/programs").status_code == 401
    assert env.post("/api/v1/jobs", json={}).status_code == 401


def test_health_and_login_stay_reachable(env):
    """A load balancer cannot log in, and neither can somebody who has not
    logged in yet."""
    assert env.get("/api/v1/health").status_code == 200
    # wrong password still reaches the endpoint — it just fails
    assert env.post("/api/v1/auth/login",
                    json={"username": "root", "password": "no"}).status_code == 401


def test_the_public_list_is_exactly_what_it_claims(env):
    """The one change that could silently reopen this surface is an addition
    here, so the list is pinned rather than merely described."""
    from apps.api.auth import PUBLIC_PREFIXES

    assert PUBLIC_PREFIXES == (
        "/api/v1/health",
        "/api/v1/auth/login",
        "/api/v1/auth/me",      # answers "not authenticated" rather than 401
        "/api/v1/agents/",      # certificate-signed; stronger than a password
        "/install/",            # installer scripts, fetched before enrollment
    )


def test_agent_endpoints_are_not_behind_the_session_gate(env):
    """Worker agents authenticate with signed requests. A session check in
    front of them would break every enrolled host and prove nothing."""
    r = env.post("/api/v1/agents/enroll", json={})
    assert r.status_code != 401          # refused by the agent API's own rules
    assert r.status_code == 422


def test_login_then_a_real_request(env):
    _login(env)
    assert env.get("/api/v1/sage/programs").status_code == 200
    me = env.get("/api/v1/auth/me").json()
    assert me == {"authenticated": True, "auth_required": True,
                  "username": "root", "role": "admin", "via": "session",
                  "is_admin": True}


def test_logout_ends_the_session_immediately(env):
    _login(env)
    assert env.post("/api/v1/auth/logout").status_code == 200
    assert env.get("/api/v1/sage/programs").status_code == 401


# ---------------------------------------------------------------- identity

def test_the_audit_trail_records_the_proven_identity(env):
    """The point of the whole feature: ``decided_by`` used to be whatever the
    caller typed. Now every row written during a request is labelled with
    the identity that was actually proven."""
    from apps.coordinator import store

    _login(env)
    r = env.post("/api/v1/sage/programs",
                 json={"name": "p", "objective": "o", "autonomy_level": 1},
                 headers={"x-idempotency-key": "k1"})
    assert r.status_code == 201, r.text
    program_id = r.json()["program"]["id"]
    versions = store.entity_versions("program", program_id)
    assert versions
    # both halves: who it was, and what they were doing
    assert versions[0]["actor"].startswith("root via api:create_program")


# ------------------------------------------------------------------- roles

def _make_user(client, username, password, role):
    r = client.post("/api/v1/auth/users",
                    json={"username": username, "password": password,
                          "role": role})
    assert r.status_code == 201, r.text
    return r.json()


def test_a_viewer_may_read_but_not_write(env):
    _login(env)
    _make_user(env, "viewer", "viewer-password-1", "viewer")
    env.post("/api/v1/auth/logout")
    _login(env, "viewer", "viewer-password-1")

    assert env.get("/api/v1/sage/programs").status_code == 200
    r = env.post("/api/v1/sage/programs",
                 json={"name": "p", "objective": "o", "autonomy_level": 1},
                 headers={"x-idempotency-key": "k2"})
    assert r.status_code == 403
    assert "read-only" in r.json()["detail"]


def test_a_member_may_not_reach_the_admin_surface(env):
    """Approving a plan is the action whose entire point is that a person
    with authority took it."""
    _login(env)
    _make_user(env, "member", "member-password-1", "member")
    env.post("/api/v1/auth/logout")
    _login(env, "member", "member-password-1")

    assert env.get("/api/v1/sage/programs").status_code == 200
    r = env.get("/api/v1/sage-admin/approvals")
    assert r.status_code == 403
    assert "administrator" in r.json()["detail"]
    assert env.post("/api/v1/auth/users", json={
        "username": "x", "password": "y" * 12, "role": "admin"}).status_code == 403


# ------------------------------------------------------------------ tokens

def test_an_api_token_authenticates_a_script(env):
    _login(env)
    raw = env.post("/api/v1/auth/tokens", json={"name": "ci"}).json()["token"]
    env.post("/api/v1/auth/logout")

    assert env.get("/api/v1/sage/programs").status_code == 401
    r = env.get("/api/v1/sage/programs", headers={"authorization": f"Bearer {raw}"})
    assert r.status_code == 200
    assert env.get("/api/v1/auth/me",
                   headers={"authorization": f"Bearer {raw}"}).json()["via"] == "token"


def test_a_revoked_token_stops_working(env):
    _login(env)
    raw = env.post("/api/v1/auth/tokens", json={"name": "ci"}).json()["token"]
    token_id = env.get("/api/v1/auth/tokens").json()[0]["id"]
    assert env.delete(f"/api/v1/auth/tokens/{token_id}").status_code == 200
    env.post("/api/v1/auth/logout")
    assert env.get("/api/v1/sage/programs",
                   headers={"authorization": f"Bearer {raw}"}).status_code == 401


def test_the_token_is_stored_only_as_a_digest(env):
    """A database dump must not hand anyone a working credential."""
    from apps.coordinator import store

    _login(env)
    raw = env.post("/api/v1/auth/tokens", json={"name": "ci"}).json()["token"]
    stored = store.list_api_tokens(store.list_users()[0]["id"])
    assert stored and "token_hash" not in stored[0]
    with store.session() as s:
        from apps.coordinator.store import AuthTokenRow
        rows = s.query(AuthTokenRow).all()
        assert rows and all(raw not in r.token_hash for r in rows)


# -------------------------------------------------------------- revocation

def test_disabling_an_account_ends_its_sessions_now(env):
    """Sessions are rows rather than signed cookies precisely so that
    revoking access does not wait for an expiry."""
    _login(env)
    user = _make_user(env, "member", "member-password-1", "member")
    from fastapi.testclient import TestClient
    from apps.api.main import app

    with TestClient(app) as other:
        _login(other, "member", "member-password-1")
        assert other.get("/api/v1/sage/programs").status_code == 200
        assert env.post(f"/api/v1/auth/users/{user['id']}/disable").status_code == 200
        assert other.get("/api/v1/sage/programs").status_code == 401


def test_you_cannot_lock_yourself_out(env):
    """The two ways an administrator could remove their own access are
    refused before anything else is considered."""
    _login(env)
    admin_id = [u for u in env.get("/api/v1/auth/users").json()
                if u["role"] == "admin"][0]["id"]

    r = env.post(f"/api/v1/auth/users/{admin_id}/disable")
    assert r.status_code == 400 and "your own account" in r.json()["detail"]
    r = env.delete(f"/api/v1/auth/users/{admin_id}")
    assert r.status_code == 400 and "your own account" in r.json()["detail"]


def test_the_last_administrator_cannot_be_demoted(env):
    """Locking every admin out of a surface that requires an admin is not
    recoverable from the UI — it needs a database edit — so it is refused
    rather than warned about.

    Demotion is the path that can actually reach this: disable and delete
    both stop at "not your own account" first.
    """
    _login(env)
    _make_user(env, "second", "second-password-1", "admin")
    env.post("/api/v1/auth/logout")
    _login(env, "second", "second-password-1")

    root_id = [u for u in env.get("/api/v1/auth/users").json()
               if u["username"] == "root"][0]["id"]
    second_id = [u for u in env.get("/api/v1/auth/users").json()
                 if u["username"] == "second"][0]["id"]

    # two admins: demoting one is fine
    assert env.post(f"/api/v1/auth/users/{root_id}/role",
                    json={"role": "viewer"}).status_code == 200
    # now "second" is the only one left, and cannot demote itself away
    r = env.post(f"/api/v1/auth/users/{second_id}/role", json={"role": "member"})
    assert r.status_code == 400
    assert "last enabled administrator" in r.json()["detail"]


def test_a_role_change_ends_the_account_s_sessions(env):
    """Sessions were granted under the old authority."""
    from fastapi.testclient import TestClient
    from apps.api.main import app

    _login(env)
    user = _make_user(env, "member", "member-password-1", "member")
    with TestClient(app) as other:
        _login(other, "member", "member-password-1")
        assert other.get("/api/v1/sage/programs").status_code == 200
        assert env.post(f"/api/v1/auth/users/{user['id']}/role",
                        json={"role": "viewer"}).status_code == 200
        assert other.get("/api/v1/sage/programs").status_code == 401


# ------------------------------------------------------------- passwords

def test_passwords_are_hashed_not_stored():
    from apps.coordinator import auth

    stored = auth.hash_password("correct-horse-battery")
    assert "correct-horse-battery" not in stored
    assert stored.startswith("scrypt$")
    assert auth.verify_password("correct-horse-battery", stored)
    assert not auth.verify_password("wrong-horse-battery", stored)


def test_a_short_password_is_refused():
    from apps.coordinator import auth

    with pytest.raises(auth.AuthError, match="12 characters"):
        auth.hash_password("short")


def test_changing_a_password_ends_every_session(env):
    _login(env)
    r = env.post("/api/v1/auth/password", json={"password": "a-new-long-password"})
    assert r.status_code == 200
    assert env.get("/api/v1/sage/programs").status_code == 401
    _login(env, "root", "a-new-long-password")
    assert env.get("/api/v1/sage/programs").status_code == 200


# ------------------------------------------------------------- misconfig

def test_an_unknown_auth_mode_fails_closed(env, monkeypatch):
    """A typo in FORGE_AUTH must not mean "no authentication"."""
    monkeypatch.setenv("FORGE_AUTH", "yes-please")
    r = env.get("/api/v1/sage/programs")
    assert r.status_code == 500
    assert "FORGE_AUTH" in r.json()["detail"]
