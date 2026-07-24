"""Worker identity: coordinator CA, per-host certificates, signed requests.

Model (docs/worker-fabric-design.md §7): Ed25519 throughout. The
coordinator holds a self-signed CA; approval issues a per-host X.509
certificate binding the worker id (SAN URI forge-worker://<id>) to the
host-generated public key. Agent requests are authenticated by an Ed25519
signature over (method | path | timestamp | nonce | sha256(body)) verified
against the certificate, plus replay protection (clock window + nonce
cache). Production deployments additionally terminate mutual TLS at a
reverse proxy; this layer stays as defense in depth.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey, Ed25519PublicKey,
)
from cryptography.x509.oid import NameOID

CLOCK_WINDOW_S = 120
CERT_VALIDITY_DAYS = 180
CA_VALIDITY_DAYS = 3650


class IdentityError(PermissionError):
    pass


def generate_keypair() -> tuple[str, str]:
    """Return (private_pem, public_pem)."""
    key = Ed25519PrivateKey.generate()
    priv = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    pub = key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode()
    return priv, pub


class CertificateAuthority:
    """Coordinator-internal CA. Root key lives in the data directory (0600)."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._key_path = self.data_dir / "fabric-ca.key"
        self._cert_path = self.data_dir / "fabric-ca.pem"
        if self._key_path.exists():
            self._key = serialization.load_pem_private_key(
                self._key_path.read_bytes(), password=None)
            self._cert = x509.load_pem_x509_certificate(self._cert_path.read_bytes())
        else:
            self._key, self._cert = self._create_root()

    def _create_root(self):
        key = Ed25519PrivateKey.generate()
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "warp-forge-fabric-ca")])
        now = datetime.now(timezone.utc)
        cert = (x509.CertificateBuilder()
                .subject_name(name).issuer_name(name)
                .public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(minutes=5))
                .not_valid_after(now + timedelta(days=CA_VALIDITY_DAYS))
                .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                .sign(key, None))
        self._key_path.write_bytes(key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()))
        self._key_path.chmod(0o600)
        self._cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        return key, cert

    @property
    def ca_pem(self) -> str:
        return self._cert.public_bytes(serialization.Encoding.PEM).decode()

    def issue_worker_certificate(self, worker_id: str, public_key_pem: str) -> str:
        pub = serialization.load_pem_public_key(public_key_pem.encode())
        if not isinstance(pub, Ed25519PublicKey):
            raise IdentityError("worker public key must be Ed25519")
        now = datetime.now(timezone.utc)
        cert = (x509.CertificateBuilder()
                .subject_name(x509.Name([
                    x509.NameAttribute(NameOID.COMMON_NAME, f"forge-worker-{worker_id[:12]}")]))
                .issuer_name(self._cert.subject)
                .public_key(pub)
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(minutes=5))
                .not_valid_after(now + timedelta(days=CERT_VALIDITY_DAYS))
                .add_extension(x509.SubjectAlternativeName(
                    [x509.UniformResourceIdentifier(f"forge-worker://{worker_id}")]),
                    critical=False)
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .sign(self._key, None))
        return cert.public_bytes(serialization.Encoding.PEM).decode()

    def verify_worker_certificate(self, certificate_pem: str) -> tuple[str, str]:
        """Verify chain + validity; return (worker_id, fingerprint)."""
        try:
            cert = x509.load_pem_x509_certificate(certificate_pem.encode())
        except Exception as exc:
            raise IdentityError(f"unparseable certificate: {exc}") from exc
        try:
            self._cert.public_key().verify(cert.signature, cert.tbs_certificate_bytes)
        except Exception as exc:
            raise IdentityError("certificate not signed by fabric CA") from exc
        now = datetime.now(timezone.utc)
        if not (cert.not_valid_before_utc <= now <= cert.not_valid_after_utc):
            raise IdentityError("certificate expired or not yet valid")
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName)
        uris = san.value.get_values_for_type(x509.UniformResourceIdentifier)
        worker_ids = [u.removeprefix("forge-worker://") for u in uris
                      if u.startswith("forge-worker://")]
        if len(worker_ids) != 1:
            raise IdentityError("certificate carries no unique worker identity")
        return worker_ids[0], certificate_fingerprint(certificate_pem)


def certificate_fingerprint(certificate_pem: str) -> str:
    cert = x509.load_pem_x509_certificate(certificate_pem.encode())
    return cert.fingerprint(hashes.SHA256()).hex()


# ------------------------------------------------------- request signatures

def signature_payload(method: str, path: str, timestamp: str, nonce: str,
                      body: bytes) -> bytes:
    body_hash = hashlib.sha256(body or b"").hexdigest()
    return f"{method.upper()}|{path}|{timestamp}|{nonce}|{body_hash}".encode()


def sign_request(private_key_pem: str, method: str, path: str, body: bytes,
                 timestamp: str | None = None, nonce: str | None = None) -> dict[str, str]:
    import secrets
    key = serialization.load_pem_private_key(private_key_pem.encode(), password=None)
    ts = timestamp or str(int(time.time()))
    nc = nonce or secrets.token_hex(16)
    sig = key.sign(signature_payload(method, path, ts, nc, body))
    return {
        "X-Forge-Timestamp": ts,
        "X-Forge-Nonce": nc,
        "X-Forge-Signature": base64.b64encode(sig).decode(),
    }


class ReplayCache:
    """Nonce cache bounded to the clock window."""

    def __init__(self, window_s: int = CLOCK_WINDOW_S):
        self.window_s = window_s
        self._seen: dict[str, float] = {}

    def check_and_store(self, nonce: str, now: float | None = None) -> bool:
        now = now or time.time()
        cutoff = now - 2 * self.window_s
        if len(self._seen) > 10000:
            self._seen = {n: t for n, t in self._seen.items() if t >= cutoff}
        if nonce in self._seen and self._seen[nonce] >= cutoff:
            return False
        self._seen[nonce] = now
        return True


def verify_request(certificate_pem: str, method: str, path: str, body: bytes,
                   timestamp: str, nonce: str, signature_b64: str,
                   replay_cache: ReplayCache, now: float | None = None) -> None:
    """Raise IdentityError unless the signature is fresh, unreplayed, valid."""
    now = now or time.time()
    try:
        ts = int(timestamp)
    except ValueError as exc:
        raise IdentityError("malformed timestamp") from exc
    if abs(now - ts) > CLOCK_WINDOW_S:
        raise IdentityError(f"timestamp outside ±{CLOCK_WINDOW_S}s window")
    if not replay_cache.check_and_store(nonce, now):
        raise IdentityError("nonce replayed")
    cert = x509.load_pem_x509_certificate(certificate_pem.encode())
    try:
        cert.public_key().verify(
            base64.b64decode(signature_b64),
            signature_payload(method, path, timestamp, nonce, body))
    except Exception as exc:
        raise IdentityError("request signature invalid") from exc


# ------------------------------------------------------ scoped upload tokens

def make_upload_token(secret: bytes, attempt_id: str, path: str, sha256hex: str,
                      expires_at: int) -> str:
    msg = f"{attempt_id}|{path}|{sha256hex}|{expires_at}".encode()
    mac = hmac.new(secret, msg, hashlib.sha256).hexdigest()
    return f"{expires_at}.{mac}"


def verify_upload_token(secret: bytes, token: str, attempt_id: str, path: str,
                        sha256hex: str, now: float | None = None) -> None:
    now = now or time.time()
    try:
        expires_s, mac = token.split(".", 1)
        expires_at = int(expires_s)
    except ValueError as exc:
        raise IdentityError("malformed upload token") from exc
    if now > expires_at:
        raise IdentityError("upload token expired")
    expected = make_upload_token(secret, attempt_id, path, sha256hex, expires_at)
    if not hmac.compare_digest(expected, token):
        raise IdentityError("upload token does not authorize this artifact")
