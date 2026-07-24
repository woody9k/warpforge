"""Worker Fabric core: tokens, state machines, identity, rate limits."""

import time
from datetime import timedelta

import pytest

from forge_domain.entities import utcnow
from forge_fabric.entities import (
    AttemptState, CapabilityState, LeaseState, WorkerHostState,
)
from forge_fabric.identity import (
    CertificateAuthority, IdentityError, ReplayCache, certificate_fingerprint,
    generate_keypair, make_upload_token, sign_request, signature_payload,
    verify_request, verify_upload_token,
)
from forge_fabric.ratelimit import HostRateLimiters
from forge_fabric.statemachine import IllegalTransition, transition
from forge_fabric.tokens import TokenError, consume_token, create_token


# ------------------------------------------------------------------ tokens

def test_token_single_use():
    plain, record = create_token()
    consume_token(record, plain, "host-1")
    with pytest.raises(TokenError, match="already used"):
        consume_token(record, plain, "host-2")


def test_token_expiry_and_revocation():
    plain, record = create_token(ttl_s=1)
    record.expires_at = utcnow() - timedelta(seconds=1)
    with pytest.raises(TokenError, match="expired"):
        consume_token(record, plain, "h")
    plain2, record2 = create_token()
    record2.revoked = True
    with pytest.raises(TokenError, match="revoked"):
        consume_token(record2, plain2, "h")


def test_token_wrong_plaintext_rejected():
    _, record = create_token()
    with pytest.raises(TokenError, match="unknown"):
        consume_token(record, "not-the-token", "h")


def test_token_stored_hashed():
    plain, record = create_token()
    assert plain not in record.token_hash
    assert len(record.token_hash) == 64


# ----------------------------------------------------------- state machines

def test_host_transitions_enforced():
    s = WorkerHostState.PENDING_APPROVAL
    s = transition(s, WorkerHostState.APPROVED)
    s = transition(s, WorkerHostState.VALIDATING)
    s = transition(s, WorkerHostState.READY)
    with pytest.raises(IllegalTransition):
        transition(WorkerHostState.PENDING_APPROVAL, WorkerHostState.READY)
    with pytest.raises(IllegalTransition):
        transition(WorkerHostState.REVOKED, WorkerHostState.READY)  # terminal


def test_attempt_append_only():
    for terminal in (AttemptState.COMPLETED, AttemptState.FAILED,
                     AttemptState.LEASE_EXPIRED, AttemptState.CANCELLED):
        with pytest.raises(IllegalTransition):
            transition(terminal, AttemptState.RUNNING)


def test_lease_and_capability_paths():
    lease = transition(LeaseState.OFFERED, LeaseState.ACCEPTED)
    lease = transition(lease, LeaseState.ACTIVE)
    assert transition(lease, LeaseState.RELEASED) == LeaseState.RELEASED
    with pytest.raises(IllegalTransition):
        transition(LeaseState.REJECTED, LeaseState.ACTIVE)
    cap = transition(CapabilityState.DETECTED, CapabilityState.VALIDATING)
    assert transition(cap, CapabilityState.READY) == CapabilityState.READY
    with pytest.raises(IllegalTransition):
        transition(CapabilityState.DETECTED, CapabilityState.READY)  # no self-test skip


# ---------------------------------------------------------------- identity

@pytest.fixture()
def ca(tmp_path):
    return CertificateAuthority(tmp_path)


def test_certificate_binds_worker_identity(ca):
    priv, pub = generate_keypair()
    cert = ca.issue_worker_certificate("worker-42", pub)
    worker_id, fp = ca.verify_worker_certificate(cert)
    assert worker_id == "worker-42"
    assert fp == certificate_fingerprint(cert)


def test_foreign_ca_rejected(tmp_path, ca):
    other = CertificateAuthority(tmp_path / "other")
    priv, pub = generate_keypair()
    forged = other.issue_worker_certificate("worker-42", pub)
    with pytest.raises(IdentityError, match="not signed by fabric CA"):
        ca.verify_worker_certificate(forged)


def test_request_signature_roundtrip(ca):
    priv, pub = generate_keypair()
    cert = ca.issue_worker_certificate("w", pub)
    body = b'{"x": 1}'
    headers = sign_request(priv, "POST", "/api/v1/agents/heartbeat", body)
    verify_request(cert, "POST", "/api/v1/agents/heartbeat", body,
                   headers["X-Forge-Timestamp"], headers["X-Forge-Nonce"],
                   headers["X-Forge-Signature"], ReplayCache())


def test_replayed_nonce_rejected(ca):
    priv, pub = generate_keypair()
    cert = ca.issue_worker_certificate("w", pub)
    cache = ReplayCache()
    h = sign_request(priv, "GET", "/api/v1/agents/offers", b"")
    verify_request(cert, "GET", "/api/v1/agents/offers", b"",
                   h["X-Forge-Timestamp"], h["X-Forge-Nonce"],
                   h["X-Forge-Signature"], cache)
    with pytest.raises(IdentityError, match="replayed"):
        verify_request(cert, "GET", "/api/v1/agents/offers", b"",
                       h["X-Forge-Timestamp"], h["X-Forge-Nonce"],
                       h["X-Forge-Signature"], cache)


def test_tampered_body_rejected(ca):
    priv, pub = generate_keypair()
    cert = ca.issue_worker_certificate("w", pub)
    h = sign_request(priv, "POST", "/p", b"original")
    with pytest.raises(IdentityError, match="signature invalid"):
        verify_request(cert, "POST", "/p", b"tampered",
                       h["X-Forge-Timestamp"], h["X-Forge-Nonce"],
                       h["X-Forge-Signature"], ReplayCache())


def test_stale_timestamp_rejected(ca):
    priv, pub = generate_keypair()
    cert = ca.issue_worker_certificate("w", pub)
    old = str(int(time.time()) - 500)
    h = sign_request(priv, "GET", "/p", b"", timestamp=old)
    with pytest.raises(IdentityError, match="window"):
        verify_request(cert, "GET", "/p", b"", old, h["X-Forge-Nonce"],
                       h["X-Forge-Signature"], ReplayCache())


def test_wrong_key_signature_rejected(ca):
    priv_a, pub_a = generate_keypair()
    priv_b, _ = generate_keypair()
    cert_a = ca.issue_worker_certificate("a", pub_a)
    h = sign_request(priv_b, "GET", "/p", b"")  # signed with B's key
    with pytest.raises(IdentityError, match="signature invalid"):
        verify_request(cert_a, "GET", "/p", b"", h["X-Forge-Timestamp"],
                       h["X-Forge-Nonce"], h["X-Forge-Signature"], ReplayCache())


# ------------------------------------------------------------ upload tokens

def test_upload_token_scoping():
    secret = b"s" * 32
    exp = int(time.time()) + 60
    tok = make_upload_token(secret, "attempt-1", "manifest.json", "abc", exp)
    verify_upload_token(secret, tok, "attempt-1", "manifest.json", "abc")
    for bad in (("attempt-2", "manifest.json", "abc"),
                ("attempt-1", "other.json", "abc"),
                ("attempt-1", "manifest.json", "def")):
        with pytest.raises(IdentityError):
            verify_upload_token(secret, tok, *bad)


def test_upload_token_expiry():
    secret = b"s" * 32
    tok = make_upload_token(secret, "a", "p", "h", int(time.time()) - 1)
    with pytest.raises(IdentityError, match="expired"):
        verify_upload_token(secret, tok, "a", "p", "h")


# --------------------------------------------------------------- rate limit

def test_event_rate_limiting():
    lim = HostRateLimiters(rate_per_min=60, burst=5)
    allowed = [lim.allow("h1")[0] for _ in range(10)]
    assert allowed[:5] == [True] * 5
    assert not all(allowed[5:])
    ok, first = lim.allow("h1")
    assert not ok and not first  # first throttle already flagged
    assert lim.allow("h2")[0]    # other hosts unaffected
