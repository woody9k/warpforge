"""Operator authentication for the HTTP surface.

The platform had none. `FORGE_BIND` defaults to every interface, so the
documented deployment published an API on which *anyone who could reach the
port* could approve a SAGE plan, revoke a worker, read every credential's
metadata, or submit work — and the audit trail recorded whatever name the
caller typed into `decided_by`. That is the gap this closes, and it is what
gates plugin installation from the UI (backlog P-7), which is code execution
as the Forge process.

Three deliberate decisions:

**Local accounts, not an identity provider.** OIDC/SAML would be the right
answer for an organisation; this is a research platform that has to work on
one laptop, in one lab, with no external dependency and no network egress.
An identity provider can sit in front of it as a reverse proxy today. If
somebody needs SSO in the product, it goes beside this rather than through it.

**Sessions in the database, not signed cookies.** A signed cookie cannot be
revoked before it expires. Disabling an account has to end its sessions *now*,
and it does.

**Passwords hashed with `scrypt`** from the standard library. No new
dependency, memory-hard, and the parameters are recorded in the stored hash so
they can be raised later without invalidating existing passwords.

Nothing here authenticates *worker agents*: they have certificate-signed
requests already (`forge_fabric.identity`), which is a stronger scheme than a
password, and their endpoints stay exempt.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from dataclasses import dataclass
from datetime import timedelta

from apps.coordinator import store
from forge_domain.entities import new_id, utcnow

#: Modes for ``FORGE_AUTH``.  There are two on purpose: a half-authenticated
#: surface is harder to reason about than either end of the range.
MODE_REQUIRED = "required"
MODE_OFF = "off"

ROLE_ADMIN = "admin"
ROLE_MEMBER = "member"
ROLE_VIEWER = "viewer"
ROLES = (ROLE_ADMIN, ROLE_MEMBER, ROLE_VIEWER)

SESSION_COOKIE = "forge_session"
SESSION_TTL = timedelta(hours=12)
TOKEN_PREFIX = "forge_pat_"

#: scrypt work factors.  Recorded per hash, so raising them later leaves
#: existing passwords verifiable until their owners next change them.
#:
#: ``maxmem`` is not optional: OpenSSL refuses above 32 MB by default, and
#: n=2**15 needs ~33 MB, so the stock "strong" parameters fail with
#: "memory limit exceeded" rather than producing a weaker hash.  n=2**14 is
#: the usual interactive setting; the ceiling is raised anyway so the factors
#: can go up without tripping over it.
_MAXMEM = 128 * 1024 * 1024
_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1, "dklen": 32, "maxmem": _MAXMEM}


class AuthError(RuntimeError):
    """Authentication or authorization failed.  Never says which."""


@dataclass(frozen=True)
class Principal:
    """Who is making a request, once proven."""

    user_id: str
    username: str
    role: str
    via: str                    # "session" | "token" | "disabled"

    @property
    def is_admin(self) -> bool:
        return self.role == ROLE_ADMIN

    @property
    def may_write(self) -> bool:
        return self.role in (ROLE_ADMIN, ROLE_MEMBER)

    def label(self) -> str:
        """What the audit trail records.  Derived from the proven identity,
        never from a field the caller filled in."""
        return f"{self.username}"


def mode() -> str:
    """``required`` unless explicitly turned off.

    Safe by default: a deployment that upgrades into having authentication
    gets it, rather than silently continuing without.  ``off`` exists for
    single-user local development and for the test suite, and the health
    endpoint reports it so an operator cannot leave it off by accident.
    """
    value = (os.environ.get("FORGE_AUTH") or MODE_REQUIRED).strip().lower()
    if value not in (MODE_REQUIRED, MODE_OFF):
        raise AuthError(
            f"FORGE_AUTH={value!r} is not one of {MODE_REQUIRED!r}, {MODE_OFF!r}")
    return value


def enabled() -> bool:
    return mode() == MODE_REQUIRED


# --------------------------------------------------------------- passwords

def hash_password(password: str) -> str:
    """``scrypt$n$r$p$salt$hash``, hex-encoded."""
    if len(password) < 12:
        raise AuthError("password must be at least 12 characters")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return (f"scrypt${_SCRYPT['n']}${_SCRYPT['r']}${_SCRYPT['p']}$"
            f"{salt.hex()}${digest.hex()}")


def verify_password(password: str, stored: str) -> bool:
    """Constant-time verification against a stored hash."""
    try:
        scheme, n, r, p, salt_hex, digest_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex),
                                n=int(n), r=int(r), p=int(p),
                                dklen=len(digest_hex) // 2, maxmem=_MAXMEM)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), digest_hex)


# ------------------------------------------------------------------- users

def create_user(username: str, password: str, role: str = ROLE_MEMBER) -> dict:
    username = (username or "").strip().lower()
    if not username:
        raise AuthError("username required")
    if role not in ROLES:
        raise AuthError(f"role must be one of {', '.join(ROLES)}")
    if store.load_user_by_name(username) is not None:
        raise AuthError(f"user {username!r} already exists")
    user = {"id": new_id(), "username": username, "role": role,
            "password_hash": hash_password(password), "disabled": 0,
            "created_at": utcnow()}
    store.save_user(user)
    return {k: v for k, v in user.items() if k != "password_hash"}


def set_password(user_id: str, password: str) -> None:
    user = store.load_user(user_id)
    if user is None:
        raise AuthError("unknown user")
    user["password_hash"] = hash_password(password)
    store.save_user(user)
    # Every existing session belongs to the old password.
    store.delete_sessions_for_user(user_id)


def set_disabled(user_id: str, disabled: bool) -> None:
    user = store.load_user(user_id)
    if user is None:
        raise AuthError("unknown user")
    user["disabled"] = 1 if disabled else 0
    store.save_user(user)
    if disabled:
        # Revoking access has to mean *now*, which is why sessions are rows
        # rather than signed cookies.
        store.delete_sessions_for_user(user_id)
        store.revoke_tokens_for_user(user_id)


def authenticate(username: str, password: str) -> dict:
    """Verify a username/password pair, or raise.

    Deliberately identical failure for "no such user" and "wrong password":
    the difference is only useful to someone enumerating accounts.  The
    dummy verification keeps the timing the same too.
    """
    user = store.load_user_by_name((username or "").strip().lower())
    if user is None:
        verify_password(password or "", hash_password("x" * 12))
        raise AuthError("invalid username or password")
    if user.get("disabled"):
        raise AuthError("invalid username or password")
    if not verify_password(password or "", user["password_hash"]):
        raise AuthError("invalid username or password")
    return user


# ---------------------------------------------------------------- sessions

def start_session(user_id: str) -> tuple[str, object]:
    """Create a session; returns ``(cookie_value, expires_at)``."""
    raw = secrets.token_urlsafe(32)
    expires = utcnow() + SESSION_TTL
    store.save_session({"id": _digest(raw), "user_id": user_id,
                        "created_at": utcnow(), "expires_at": expires})
    return raw, expires


def end_session(cookie_value: str) -> None:
    store.delete_session(_digest(cookie_value or ""))


def principal_for_session(cookie_value: str) -> Principal | None:
    row = store.load_session(_digest(cookie_value or ""))
    if row is None:
        return None
    if _expired(row["expires_at"]):
        store.delete_session(row["id"])
        return None
    user = store.load_user(row["user_id"])
    if user is None or user.get("disabled"):
        return None
    return Principal(user_id=user["id"], username=user["username"],
                     role=user["role"], via="session")


# ------------------------------------------------------------------ tokens

def create_token(user_id: str, name: str, ttl_days: int | None = None) -> str:
    """Mint an API token.  Returned once, stored only as a digest."""
    user = store.load_user(user_id)
    if user is None or user.get("disabled"):
        raise AuthError("unknown user")
    raw = TOKEN_PREFIX + secrets.token_urlsafe(32)
    store.save_api_token({
        "id": new_id(), "user_id": user_id, "name": (name or "token")[:64],
        "token_hash": _digest(raw), "created_at": utcnow(),
        "expires_at": (utcnow() + timedelta(days=ttl_days)) if ttl_days else None,
        "last_used_at": None, "revoked": 0})
    return raw


def principal_for_token(raw: str) -> Principal | None:
    row = store.load_api_token_by_hash(_digest(raw or ""))
    if row is None or row.get("revoked"):
        return None
    if _expired(row.get("expires_at")):
        return None
    user = store.load_user(row["user_id"])
    if user is None or user.get("disabled"):
        return None
    store.touch_api_token(row["id"])
    return Principal(user_id=user["id"], username=user["username"],
                     role=user["role"], via="token")


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _expired(when) -> bool:
    """Has ``when`` passed?

    SQLite hands back naive datetimes while ``utcnow()`` is tz-aware, and
    comparing the two raises rather than returning a wrong answer — which is
    the right failure, but it has to be handled somewhere.  Everything this
    module stores is UTC, so a naive value is read as UTC.
    """
    from datetime import timezone

    if when is None:
        return False
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when <= utcnow()


# --------------------------------------------------------------- bootstrap

def ensure_bootstrap_admin() -> str | None:
    """Create the first administrator if there are no users at all.

    Returns the generated password, once, for the caller to print — or
    ``None`` if an account already exists or the credentials came from the
    environment.  A deployment that starts with authentication required and
    no way in would be a deployment its operator has to take apart.

    ``FORGE_ADMIN_USERNAME`` / ``FORGE_ADMIN_PASSWORD`` set it explicitly;
    otherwise the username is ``admin`` and the password is generated and
    logged **once**, on the first start only.
    """
    if store.count_users() > 0:
        return None
    username = os.environ.get("FORGE_ADMIN_USERNAME", "admin")
    supplied = os.environ.get("FORGE_ADMIN_PASSWORD")
    password = supplied or secrets.token_urlsafe(18)
    create_user(username, password, role=ROLE_ADMIN)
    return None if supplied else password
