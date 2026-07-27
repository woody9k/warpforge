"""Agent-facing Worker Fabric API (certificate-signed).

Isolated from the admin router by construction: certificate identity is
never admin authority, and every endpoint here (except enroll/certificate
bootstrap) requires a valid signed request from an enrolled, non-revoked
host. See docs/fabric-protocol.md for the wire contract.
"""

from __future__ import annotations

import json
import logging
from datetime import timedelta

from fastapi import APIRouter, HTTPException, Request

from apps.coordinator import fabric_runtime as rt
from apps.coordinator import store
from forge_domain.entities import utcnow
from forge_fabric.entities import (
    AgentEvent, AttemptState, EnrollmentToken, ExecutionAttempt, Job,
    JobLease, JobState, LeaseState, WorkerHost, WorkerHostState,
)
from forge_fabric.identity import IdentityError, ReplayCache, verify_request
from forge_fabric.ratelimit import HostRateLimiters
from forge_fabric.statemachine import IllegalTransition, transition
from forge_fabric.tokens import TokenError, consume_token

log = logging.getLogger("forge.fabric.agents")
router = APIRouter(prefix="/api/v1/agents", tags=["fabric-agents"])

_replay = ReplayCache()
_limiter = HostRateLimiters()

LEASE_ACTIVE_TTL_S = 300


async def _authenticate(request: Request) -> WorkerHost:
    """Verify the full envelope; return the enrolled host."""
    worker_id = request.headers.get("x-forge-worker-id", "")
    cert_b64 = request.headers.get("x-forge-cert", "")
    ts = request.headers.get("x-forge-timestamp", "")
    nonce = request.headers.get("x-forge-nonce", "")
    sig = request.headers.get("x-forge-signature", "")
    if not all([worker_id, cert_b64, ts, nonce, sig]):
        raise HTTPException(401, "missing authentication headers")
    import base64
    try:
        cert_pem = base64.b64decode(cert_b64).decode()
    except Exception as exc:
        raise HTTPException(401, "malformed certificate header") from exc

    payload = store.load_worker_host(worker_id)
    if payload is None:
        rt.audit(worker_id, "security", "unknown_worker_identity", severity="warning")
        raise HTTPException(401, "unknown worker")
    host = WorkerHost.model_validate(payload)
    if host.state in (WorkerHostState.REVOKED, WorkerHostState.QUARANTINED):
        rt.audit(host.id, "security", "revoked_or_quarantined_access_attempt",
                 severity="warning")
        raise HTTPException(403, f"worker is {host.state.value}")
    try:
        cert_worker_id, fingerprint = rt.ca().verify_worker_certificate(cert_pem)
        if cert_worker_id != worker_id or fingerprint != host.cert_fingerprint:
            raise IdentityError("certificate does not match enrolled identity")
        body = await request.body()
        verify_request(cert_pem, request.method, request.url.path, body,
                       ts, nonce, sig, _replay)
    except IdentityError as exc:
        rt.audit(host.id, "security", "authentication_failed",
                 {"reason": str(exc)}, severity="warning")
        raise HTTPException(401, str(exc)) from exc
    return host


# --------------------------------------------------------------- enrollment

@router.post("/enroll", status_code=201)
def enroll(body: dict) -> dict:
    token_plain = body.get("token", "")
    pubkey = body.get("public_key_pem", "")
    if not token_plain or not pubkey:
        raise HTTPException(422, "token and public_key_pem required")
    import hashlib
    record_payload = store.enrollment_token_by_hash(
        hashlib.sha256(token_plain.encode()).hexdigest())
    if record_payload is None:
        rt.audit("unenrolled", "security", "enrollment_unknown_token", severity="warning")
        raise HTTPException(403, "enrollment token unknown")
    record = EnrollmentToken.model_validate(record_payload)
    host = WorkerHost(
        display_name=body.get("display_name", "unnamed-host"),
        state=WorkerHostState.PENDING_APPROVAL,
        public_key_pem=pubkey,
        architecture=body.get("inventory_summary", {}).get("architecture", ""),
        operating_system=body.get("inventory_summary", {}).get("operating_system", ""),
        agent_version=body.get("agent_version", ""),
        inventory=body.get("inventory_summary", {}),
        enrollment_token_id=record.id,
    )
    try:
        consume_token(record, token_plain, host.id)
    except TokenError as exc:
        rt.audit("unenrolled", "security", "enrollment_token_rejected",
                 {"reason": str(exc)}, severity="warning")
        raise HTTPException(403, str(exc)) from exc
    store.save_enrollment_token(record)
    store.save_worker_host(host)
    rt.audit(host.id, "enrollment", "enrollment_requested",
             {"display_name": host.display_name})
    return {"worker_id": host.id, "state": host.state.value,
            "note": "awaiting administrator approval; poll /agents/certificate"}


@router.post("/certificate")
def fetch_certificate(body: dict) -> dict:
    """One-time certificate pickup after approval; bound to the enrolled key."""
    worker_id = body.get("worker_id", "")
    pubkey = body.get("public_key_pem", "")
    payload = store.load_worker_host(worker_id)
    if payload is None:
        raise HTTPException(404, "unknown worker")
    host = WorkerHost.model_validate(payload)
    if host.state == WorkerHostState.PENDING_APPROVAL:
        return {"pending": True}
    if host.state not in (WorkerHostState.APPROVED, WorkerHostState.VALIDATING):
        raise HTTPException(403, f"worker is {host.state.value}")
    if pubkey != host.public_key_pem:
        rt.audit(host.id, "security", "certificate_pickup_key_mismatch",
                 severity="warning")
        raise HTTPException(403, "public key does not match enrollment")
    if host.certificate_issued:
        rt.audit(host.id, "security", "certificate_reissue_refused", severity="warning")
        raise HTTPException(403, "certificate already issued; renewal requires admin")
    cert = rt.ca().issue_worker_certificate(host.id, pubkey)
    from forge_fabric.identity import certificate_fingerprint
    host.certificate_pem = cert
    host.cert_fingerprint = certificate_fingerprint(cert)
    host.certificate_issued = True
    if host.state == WorkerHostState.APPROVED:
        host.state = transition(host.state, WorkerHostState.VALIDATING)
    store.save_worker_host(host)
    rt.audit(host.id, "enrollment", "certificate_issued",
             {"fingerprint": host.cert_fingerprint})
    return {"certificate_pem": cert, "ca_pem": rt.ca().ca_pem,
            "state": host.state.value}


# ---------------------------------------------------------------- heartbeat

@router.post("/heartbeat")
async def heartbeat(request: Request, body: dict) -> dict:
    host = await _authenticate(request)
    host.last_heartbeat = utcnow()
    host.agent_version = body.get("agent_version", host.agent_version)
    if body.get("resources"):
        host.inventory["live"] = body["resources"]
    # A host that is calling home is not offline.  The miss-heartbeat path
    # can mark READY → SUSPECT → OFFLINE while the single-threaded agent is
    # busy executing a job (no heartbeats mid-run); when it resumes we must
    # put it back on the schedulable path.  OFFLINE → READY is not a legal
    # direct transition — step through SUSPECT.
    if host.state == WorkerHostState.OFFLINE:
        host.state = transition(host.state, WorkerHostState.SUSPECT)
    if host.state == WorkerHostState.SUSPECT:
        host.state = transition(host.state, WorkerHostState.READY)
    store.save_worker_host(host)
    for lease_id in body.get("lease_renewals", []):
        lp = store.load_lease(lease_id)
        if lp and lp["worker_host_id"] == host.id:
            lease = JobLease.model_validate(lp)
            if lease.status == LeaseState.ACTIVE:
                lease.status = transition(lease.status, LeaseState.RENEWING)
                lease.status = transition(lease.status, LeaseState.ACTIVE)
                lease.renewed_at = utcnow()
                lease.expires_at = utcnow() + timedelta(seconds=LEASE_ACTIVE_TTL_S)
                store.save_lease(lease)
    commands = []
    if host.state == WorkerHostState.DRAINING:
        commands.append("drain")
    if host.scheduling_paused:
        commands.append("pause")
    return {"acknowledged": True, "commands": commands}


@router.post("/inventory")
async def inventory(request: Request, body: dict) -> dict:
    host = await _authenticate(request)
    host.inventory = body
    host.architecture = body.get("architecture", host.architecture)
    host.operating_system = body.get("operating_system", host.operating_system)
    store.save_worker_host(host)
    return {"acknowledged": True}


# ------------------------------------------------------------------- offers

@router.get("/offers")
async def offers(request: Request) -> list[dict]:
    host = await _authenticate(request)
    out = []
    for lp in store.open_leases(host.id):
        lease = JobLease.model_validate(lp)
        if lease.status != LeaseState.OFFERED:
            continue
        job_payload = store.load_fabric_job(lease.job_id)
        if job_payload is None:
            continue
        out.append({"lease": lp, "job": job_payload,
                    "runtime_profile": rt.NATIVE_PROFILE.model_dump()})
    return out


@router.post("/leases/{lease_id}/accept")
async def accept_lease(lease_id: str, request: Request) -> dict:
    host = await _authenticate(request)
    lease = _own_lease(host, lease_id)
    lease.status = transition(lease.status, LeaseState.ACCEPTED)
    lease.status = transition(lease.status, LeaseState.ACTIVE)
    lease.expires_at = utcnow() + timedelta(seconds=LEASE_ACTIVE_TTL_S)
    store.save_lease(lease)
    attempt = ExecutionAttempt.model_validate(store.load_attempt(lease.attempt_id))
    attempt.status = transition(attempt.status, AttemptState.STARTING)
    attempt.started_at = utcnow()
    store.save_attempt(attempt)
    job = Job.model_validate(store.load_fabric_job(lease.job_id))
    job.status = JobState.RUNNING
    store.save_fabric_job(job)
    rt.audit(host.id, "lease", "lease_accepted", {"lease": lease_id},
             attempt_id=lease.attempt_id)
    return {"lease": lease.model_dump(mode="json")}


@router.post("/leases/{lease_id}/reject")
async def reject_lease(lease_id: str, request: Request, body: dict) -> dict:
    host = await _authenticate(request)
    lease = _own_lease(host, lease_id)
    lease.status = transition(lease.status, LeaseState.REJECTED)
    lease.rejection_reason = body or {"reason": "unspecified"}
    store.save_lease(lease)
    attempt = ExecutionAttempt.model_validate(store.load_attempt(lease.attempt_id))
    attempt.status = transition(attempt.status, AttemptState.FAILED)
    attempt.failure_category = "lease_rejected"
    attempt.failure_evidence = lease.rejection_reason
    attempt.ended_at = utcnow()
    store.save_attempt(attempt)
    rt._requeue_or_fail(lease.job_id)
    rt.audit(host.id, "lease", "lease_rejected", lease.rejection_reason,
             attempt_id=lease.attempt_id, severity="warning")
    return {"acknowledged": True}


def _own_lease(host: WorkerHost, lease_id: str) -> JobLease:
    lp = store.load_lease(lease_id)
    if lp is None:
        raise HTTPException(404, "lease not found")
    lease = JobLease.model_validate(lp)
    if lease.worker_host_id != host.id:
        rt.audit(host.id, "security", "foreign_lease_access_attempt",
                 {"lease": lease_id}, severity="warning")
        raise HTTPException(403, "lease belongs to another worker")
    return lease


# ----------------------------------------------------------------- attempts

@router.post("/attempts/{attempt_id}/status")
async def attempt_status(attempt_id: str, request: Request, body: dict) -> dict:
    host = await _authenticate(request)
    ap = store.load_attempt(attempt_id)
    if ap is None or ap["worker_host_id"] != host.id:
        raise HTTPException(403, "attempt not found for this worker")
    attempt = ExecutionAttempt.model_validate(ap)
    new_status = body.get("status")
    attempt.peak_usage = body.get("peak_usage", attempt.peak_usage)
    attempt.provenance = body.get("provenance", attempt.provenance)

    if new_status == "running":
        attempt.status = transition(attempt.status, AttemptState.RUNNING)
    elif new_status == "uploading":
        attempt.status = transition(attempt.status, AttemptState.UPLOADING)
    elif new_status == "failed":
        attempt.status = transition(attempt.status, AttemptState.FAILED)
        attempt.failure_category = body.get("failure_category", "worker_reported")
        attempt.failure_evidence = body.get("failure_evidence", {})
        attempt.ended_at = utcnow()
        rt._requeue_or_fail(attempt.job_id)
        _release_lease(attempt)
    elif new_status == "completed":
        # agent claims completion → coordinator verifies before COMPLETED
        attempt.status = transition(attempt.status, AttemptState.VERIFYING)
        staging = rt.artifact_staging_dir(attempt_id)
        ok, problems = rt.verify_completed_attempt(attempt, staging)
        if ok:
            attempt.status = transition(attempt.status, AttemptState.COMPLETED)
            attempt.ended_at = utcnow()
            attempt.bundle_ref = attempt.provenance.get("experiment_id")
            job = Job.model_validate(store.load_fabric_job(attempt.job_id))
            job.status = JobState.COMPLETED
            store.save_fabric_job(job)
        else:
            attempt.status = transition(attempt.status,
                                        AttemptState.QUARANTINED_ARTIFACTS)
            attempt.failure_category = "verification_failed"
            attempt.failure_evidence = {"problems": problems}
            attempt.ended_at = utcnow()
            rt._requeue_or_fail(attempt.job_id)
            rt.audit(host.id, "validation", "attempt_quarantined",
                     {"problems": problems}, severity="warning",
                     attempt_id=attempt_id)
        _release_lease(attempt)
    else:
        raise HTTPException(422, f"unknown status {new_status!r}")
    store.save_attempt(attempt)
    return {"status": attempt.status.value,
            "problems": attempt.failure_evidence.get("problems", [])}


def _release_lease(attempt: ExecutionAttempt) -> None:
    lp = store.load_lease(attempt.lease_id)
    if lp:
        lease = JobLease.model_validate(lp)
        if lease.status in (LeaseState.ACTIVE, LeaseState.RENEWING):
            lease.status = transition(lease.status, LeaseState.RELEASED)
            store.save_lease(lease)


# ------------------------------------------------------------------- events

@router.post("/events")
async def events(request: Request, body: list[dict]) -> dict:
    host = await _authenticate(request)
    accepted = 0
    for ev in body:
        allowed, first_throttle = _limiter.allow(host.id)
        if not allowed:
            if first_throttle:
                rt.audit(host.id, "security", "telemetry_throttled",
                         severity="warning")
            break
        seq = int(ev.get("sequence", 0))
        if seq <= host.event_sequence:
            rt.audit(host.id, "security", "event_sequence_replay",
                     {"sequence": seq}, severity="warning")
            continue
        host.event_sequence = seq
        store.save_agent_event(AgentEvent(
            host_id=host.id, attempt_id=ev.get("attempt_id"),
            category=ev.get("category", "execution"),
            event_type=ev.get("event_type", "unknown"),
            severity=ev.get("severity", "info"),
            payload=ev.get("payload", {}), sequence=seq))
        accepted += 1
    store.save_worker_host(host)
    return {"accepted": accepted, "dropped": len(body) - accepted}


# ---------------------------------------------------------------- self-tests

@router.post("/self-tests/{capability}")
async def submit_selftest(capability: str, request: Request, body: dict) -> dict:
    host = await _authenticate(request)
    cap = rt.apply_selftest_evidence(host, capability, body)
    return {"capability": capability, "state": cap.state.value,
            "problems": cap.self_test_result.get("problems", [])}


# ----------------------------------------------------------------- artifacts

@router.post("/artifacts/authorize")
async def authorize_artifacts(request: Request, body: dict) -> dict:
    host = await _authenticate(request)
    attempt_id = body.get("attempt_id", "")
    ap = store.load_attempt(attempt_id)
    if ap is None or ap["worker_host_id"] != host.id:
        rt.audit(host.id, "security", "artifact_authorize_foreign_attempt",
                 {"attempt": attempt_id}, severity="warning")
        raise HTTPException(403, "attempt not found for this worker")
    tokens = {}
    for f in body.get("files", []):
        path = f["path"]
        if path.startswith("/") or ".." in path.split("/"):
            rt.audit(host.id, "security", "artifact_path_traversal_rejected",
                     {"path": path}, severity="warning")
            raise HTTPException(422, f"illegal artifact path {path!r}")
        tokens[path] = rt.upload_token_for(attempt_id, path, f["sha256"])
    return {"upload_tokens": tokens, "ttl_s": 600}


@router.put("/artifacts/{attempt_id}/{path:path}")
async def upload_artifact(attempt_id: str, path: str, request: Request) -> dict:
    # authenticated by the scoped token, not the certificate envelope —
    # tokens are attempt+path+digest bound and short-lived
    token = request.query_params.get("token", "")
    body = await request.body()
    digest = rt.sha256_bytes(body)
    from forge_fabric.identity import IdentityError, verify_upload_token
    try:
        verify_upload_token(rt.artifact_secret(), token, attempt_id, path, digest)
    except IdentityError as exc:
        rt.audit("unknown", "security", "artifact_upload_rejected",
                 {"attempt": attempt_id, "path": path, "reason": str(exc)},
                 severity="warning")
        raise HTTPException(403, str(exc)) from exc
    if path.startswith("/") or ".." in path.split("/"):
        raise HTTPException(422, "illegal artifact path")
    dest = rt.artifact_staging_dir(attempt_id) / path
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(body)
    return {"stored": path, "sha256": digest, "bytes": len(body)}
