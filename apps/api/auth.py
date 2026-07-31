"""Authentication endpoints and the request gate.

The gate is a middleware rather than a per-route dependency on purpose: a
dependency has to be *added* to each route, so the failure mode of forgetting
one is an endpoint that is silently public. A middleware's failure mode is the
opposite — a new route is protected until someone deliberately exempts it, and
the exemptions are a short list in one place that a test can read.

Exempt, and why:

* ``/api/v1/health`` — a load balancer cannot log in, and it exposes nothing
  but liveness (plus, deliberately, whether auth is on).
* ``/api/v1/auth/login`` — the way in.
* ``/api/v1/auth/me`` — how the UI asks *whether* it needs to log in. Behind
  the gate it answered 401, the SPA read that as "no authentication
  configured", booted, and only discovered otherwise when the first real
  request failed — so the login card appeared *over* a half-rendered page.
  It reveals nothing: unauthenticated, it says exactly that.
* ``/api/v1/agents/*`` — worker agents authenticate with **certificate-signed
  requests** (`forge_fabric.identity`), which is stronger than a password and
  already enforced inside those handlers. Putting a session check in front of
  them would break every enrolled host and prove nothing.
* ``/install/*`` — the agent installer scripts and source bundle, fetched by
  a host that has no account yet. They are public-by-design already: the
  bundle is served with a checksum and enrollment still needs a token an
  operator issued.
* the SPA and its static files — the login page has to render.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field

from apps.coordinator import auth, store

log = logging.getLogger("forge.auth")

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

#: Prefixes that never require a principal. Kept as data so
#: ``tests/integration/test_auth.py`` can assert the whole list — an
#: accidental addition here is the one change that could silently reopen the
#: surface this module exists to close.
PUBLIC_PREFIXES = (
    "/api/v1/health",
    "/api/v1/auth/login",
    "/api/v1/auth/me",
    "/api/v1/agents/",
    "/install/",
)

#: Everything outside /api is the SPA shell and its assets.
API_PREFIX = "/api/"


def is_public(path: str) -> bool:
    if not path.startswith(API_PREFIX):
        return True                      # SPA, static files, docs
    return any(path.startswith(p) for p in PUBLIC_PREFIXES)


def principal_from_request(request: Request) -> auth.Principal | None:
    """Resolve a principal from a bearer token or the session cookie."""
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return auth.principal_for_token(header[7:].strip())
    cookie = request.cookies.get(auth.SESSION_COOKIE)
    if cookie:
        return auth.principal_for_session(cookie)
    return None


def requires_admin(method: str, path: str) -> bool:
    """Administrative surfaces: approvals, the fleet, provider credentials,
    and accounts. These are the actions whose whole point is that a *person*
    took them."""
    if path.startswith("/api/v1/sage-admin/"):
        return True
    if path.startswith("/api/v1/auth/users"):
        return True
    if path.startswith("/api/v1/sage/providers"):
        return True
    if method != "GET" and (path.startswith("/api/v1/workers")
                            or path.startswith("/api/v1/plugins")):
        return True
    return False


# ------------------------------------------------------------------ routes

class LoginRequest(BaseModel):
    username: str
    password: str


class PasswordRequest(BaseModel):
    password: str = Field(min_length=12)


class UserRequest(BaseModel):
    username: str
    password: str = Field(min_length=12)
    role: str = auth.ROLE_MEMBER


class TokenRequest(BaseModel):
    name: str = "token"
    ttl_days: int | None = None


@router.post("/login")
def login(body: LoginRequest, response: Response, request: Request) -> dict:
    """Exchange a username and password for a session cookie."""
    try:
        user = auth.authenticate(body.username, body.password)
    except auth.AuthError as exc:
        # One audit row per failure, and no detail in the response: the
        # difference between "no such user" and "wrong password" is only
        # useful to someone enumerating accounts.
        log.warning("failed login for %r from %s", body.username,
                    request.client.host if request.client else "?")
        raise HTTPException(401, str(exc)) from exc
    raw, expires = auth.start_session(user["id"])
    response.set_cookie(
        auth.SESSION_COOKIE, raw, httponly=True, samesite="lax",
        # Secure only over TLS: setting it unconditionally would make the
        # cookie silently not work on the plain-HTTP deployments this
        # platform documents (behind a tunnel or a terminating proxy).
        secure=request.url.scheme == "https",
        expires=expires.replace(tzinfo=None).isoformat() + "Z",
        path="/")
    return {"username": user["username"], "role": user["role"],
            "expires_at": expires.isoformat()}


@router.post("/logout")
def logout(response: Response, request: Request) -> dict:
    auth.end_session(request.cookies.get(auth.SESSION_COOKIE, ""))
    response.delete_cookie(auth.SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(request: Request) -> dict:
    """Who the caller is. The UI reads this to decide what to render."""
    principal = getattr(request.state, "principal", None)
    if principal is None:
        return {"authenticated": False, "auth_required": auth.enabled()}
    return {"authenticated": True, "auth_required": auth.enabled(),
            "username": principal.username, "role": principal.role,
            "via": principal.via, "is_admin": principal.is_admin}


@router.post("/password")
def change_password(body: PasswordRequest, request: Request) -> dict:
    """Change your own password. Ends every session, including this one —
    a password change that leaves old sessions alive has not changed much."""
    principal = _principal(request)
    auth.set_password(principal.user_id, body.password)
    return {"ok": True, "note": "all sessions ended; sign in again"}


@router.get("/tokens")
def list_tokens(request: Request) -> list[dict]:
    return store.list_api_tokens(_principal(request).user_id)


@router.post("/tokens", status_code=201)
def create_token(body: TokenRequest, request: Request) -> dict:
    """Mint an API token for scripts and CI. Shown once, stored hashed."""
    principal = _principal(request)
    raw = auth.create_token(principal.user_id, body.name, body.ttl_days)
    return {"token": raw, "name": body.name,
            "note": "shown once; store it now"}


@router.delete("/tokens/{token_id}")
def revoke_token(token_id: str, request: Request) -> dict:
    principal = _principal(request)
    # Scoped to the caller unless they are an admin: one member must not be
    # able to revoke another's token by guessing an id.
    owner = None if principal.is_admin else principal.user_id
    if not store.revoke_api_token(token_id, owner):
        raise HTTPException(404, "unknown token")
    return {"ok": True}


# ------------------------------------------------------------- user admin

@router.get("/users")
def list_users() -> list[dict]:
    return store.list_users()


@router.post("/users", status_code=201)
def create_user(body: UserRequest) -> dict:
    try:
        return auth.create_user(body.username, body.password, body.role)
    except auth.AuthError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/users/{user_id}/disable")
def disable_user(user_id: str, request: Request) -> dict:
    """Disabling ends the account's sessions and revokes its tokens at once."""
    principal = _principal(request)
    if principal.user_id == user_id:
        raise HTTPException(400, "you cannot disable your own account")
    _refuse_last_admin(user_id)
    auth.set_disabled(user_id, True)
    return {"ok": True}


class RoleRequest(BaseModel):
    role: str


@router.post("/users/{user_id}/role")
def set_role(user_id: str, body: RoleRequest, request: Request) -> dict:
    """Change an account's role.

    Without this, an administrator could be created but never demoted, and
    the last-administrator guard below could never actually fire — the only
    other paths (disable, delete) refuse to touch your own account first.
    """
    if body.role not in auth.ROLES:
        raise HTTPException(400, f"role must be one of {', '.join(auth.ROLES)}")
    user = store.load_user(user_id)
    if user is None:
        raise HTTPException(404, "unknown user")
    if body.role != auth.ROLE_ADMIN:
        _refuse_last_admin(user_id)
    user["role"] = body.role
    store.save_user(user)
    # The old role's sessions were granted under different authority.
    store.delete_sessions_for_user(user_id)
    return {"id": user_id, "role": body.role}


@router.post("/users/{user_id}/enable")
def enable_user(user_id: str) -> dict:
    auth.set_disabled(user_id, False)
    return {"ok": True}


@router.delete("/users/{user_id}")
def delete_user(user_id: str, request: Request) -> dict:
    principal = _principal(request)
    if principal.user_id == user_id:
        raise HTTPException(400, "you cannot delete your own account")
    _refuse_last_admin(user_id)
    store.delete_user(user_id)
    return {"ok": True}


def _refuse_last_admin(user_id: str) -> None:
    """Never leave a deployment with no way in.

    Locking every administrator out of a system whose whole surface requires
    an administrator is not a recoverable mistake from the UI — it needs a
    database edit — so it is refused rather than warned about.
    """
    admins = [u for u in store.list_users()
              if u["role"] == auth.ROLE_ADMIN and not u["disabled"]]
    if len(admins) <= 1 and any(u["id"] == user_id for u in admins):
        raise HTTPException(
            400, "this is the last enabled administrator; promote another "
                 "account first or the deployment would have no way in")


def _principal(request: Request) -> auth.Principal:
    principal = getattr(request.state, "principal", None)
    if principal is None:
        raise HTTPException(401, "authentication required")
    return principal
