"""Encryption at rest for operator-supplied provider credentials.

The platform's original stance was that credentials are *never* persisted:
read from the environment inside a provider constructor, never logged, never
written to a ModelRun, never returned by the API.  Storing them at all is a
deliberate step away from that, taken so an operator can configure a provider
from the admin UI instead of restarting the process with new env vars.

This module exists to make that step as small as possible:

* **Encrypted at rest.**  Ciphertext is what lands in the database, so a stray
  ``forge.db``, a backup, or a ``pg_dump`` does not hand over live keys.
* **The master key never enters the database.**  It lives beside the fabric CA
  key and artifact secret under ``FORGE_DATA_DIR``, mode 600, generated on
  first use — the same pattern ``fabric_runtime.artifact_secret`` already
  establishes for local secrets.
* **Decryption is one function**, called only where a provider is constructed.
  Nothing else in the codebase turns ciphertext back into a credential, so
  there is exactly one place to audit.

What this does **not** do, and must not be read as doing: it does not make the
service safe to expose.  There is no HTTP auth (limitations #13); anyone who
can reach the admin port can write a credential and cause it to be used.
Encryption at rest protects the *artifact*, not the *endpoint*.
"""

from __future__ import annotations

import base64
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

#: Filename under FORGE_DATA_DIR.  Mirrors ``artifact-secret`` next to it.
MASTER_KEY_FILE = "provider-secret-key"


class SecretError(RuntimeError):
    """Raised when a stored credential cannot be read or written."""


def data_dir() -> Path:
    """The local secret/state directory (same resolution as fabric_runtime)."""

    d = Path(os.environ.get("FORGE_DATA_DIR",
                            Path(__file__).resolve().parents[2] / ".forge-data"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def master_key() -> bytes:
    """Return the at-rest encryption key, generating it on first use.

    Written 0600 before any secret is stored.  If the file is lost, previously
    stored credentials are unrecoverable — that is the intended failure mode
    (they are re-enterable, and an unreadable key must never silently become a
    new empty one, which would look like "all credentials vanished" rather
    than "the key is missing").
    """

    path = data_dir() / MASTER_KEY_FILE
    if not path.exists():
        path.write_bytes(Fernet.generate_key())
        path.chmod(0o600)
    key = path.read_bytes().strip()
    try:
        Fernet(key)
    except Exception as exc:  # malformed/truncated file — fail loud, never regenerate
        raise SecretError(
            f"master key at {path} is unreadable ({type(exc).__name__}); refusing "
            "to regenerate it, because that would silently orphan every stored "
            "credential. Restore the file, or delete it and re-enter the "
            "credentials.") from exc
    return key


def encrypt(plaintext: str) -> str:
    """Encrypt a credential for storage.  Returns URL-safe base64 ciphertext."""

    if not plaintext:
        raise SecretError("refusing to store an empty credential")
    return Fernet(master_key()).encrypt(plaintext.encode()).decode()


def decrypt(ciphertext: str) -> str:
    """Decrypt a stored credential.  The only path back to plaintext."""

    try:
        return Fernet(master_key()).decrypt(ciphertext.encode()).decode()
    except InvalidToken as exc:
        raise SecretError(
            "stored credential could not be decrypted — the master key under "
            "FORGE_DATA_DIR does not match the one that encrypted it") from exc


def fingerprint(plaintext: str) -> str:
    """A short, non-reversible identifier for display.

    Lets the UI show *which* credential is stored (and whether it changed)
    without ever returning the secret.  Truncated deliberately: enough to
    distinguish two keys, far too little to brute-force one.
    """

    import hashlib
    digest = hashlib.blake2b(plaintext.encode(), digest_size=8).hexdigest()
    return f"blake2b:{digest}"


def last4(plaintext: str) -> str:
    """Last four characters, for human recognition of a stored key."""

    return plaintext[-4:] if len(plaintext) >= 8 else "····"


def redact_for_display(plaintext: str) -> dict:
    """The only shape a stored credential may take in an API response."""

    return {"stored": True, "last4": last4(plaintext),
            "fingerprint": fingerprint(plaintext)}


def base64_sanity() -> bool:
    """Cheap self-check that the key file round-trips (used by /health)."""

    try:
        token = encrypt("healthcheck")
        return decrypt(token) == "healthcheck" and base64.urlsafe_b64decode(
            master_key()) is not None
    except Exception:
        return False
