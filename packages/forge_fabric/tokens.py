"""One-time enrollment tokens: single-use, short-lived, hashed at rest."""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta

from forge_domain.entities import utcnow
from forge_fabric.entities import EnrollmentToken

DEFAULT_TTL_S = 3600


class TokenError(PermissionError):
    pass


def create_token(ttl_s: int = DEFAULT_TTL_S,
                 scopes: list[str] | None = None) -> tuple[str, EnrollmentToken]:
    """Return (plaintext, record). Plaintext is shown once and never stored."""
    # hex, not urlsafe-base64: tokens are passed as CLI arguments and a
    # leading "-" would be parsed as an option flag (found the hard way)
    plaintext = secrets.token_hex(32)
    record = EnrollmentToken(
        token_hash=hashlib.sha256(plaintext.encode()).hexdigest(),
        scopes=scopes or ["worker"],
        expires_at=utcnow() + timedelta(seconds=ttl_s),
    )
    return plaintext, record


def consume_token(record: EnrollmentToken, presented: str,
                  host_id: str, now: datetime | None = None) -> EnrollmentToken:
    """Validate and mark used. Distinct failures for audit clarity."""
    now = now or utcnow()
    if hashlib.sha256(presented.encode()).hexdigest() != record.token_hash:
        raise TokenError("enrollment token unknown")
    if record.revoked:
        raise TokenError("enrollment token revoked")
    if record.used_at is not None:
        raise TokenError("enrollment token already used")
    if now > record.expires_at:
        raise TokenError("enrollment token expired")
    record.used_at = now
    record.used_by_host_id = host_id
    return record
