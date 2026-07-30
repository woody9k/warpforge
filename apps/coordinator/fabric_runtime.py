"""Coordinator-side Worker Fabric runtime.

Glue between the pure forge_fabric package and the service layer: CA
lifecycle, local-host auto-registration, job creation from experiments,
scheduling sweeps, attempt verification (checksums + known-answer
validation), and heartbeat/lease timeout handling.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
from datetime import timedelta
from pathlib import Path

from apps.coordinator import store
from apps.coordinator.bundles import experiments_dir
from apps.coordinator.provenance import file_checksum
from forge_domain.entities import utcnow
from forge_fabric.entities import (
    AgentEvent, AttemptState, CapabilityState, ExecutionAttempt, Job,
    JobLease, JobRequirements, JobState, LeaseState, PlacementPolicy,
    Reservations, RuntimeCapability, RuntimeProfile, WorkerHost,
    WorkerHostState,
)
from forge_fabric.identity import CertificateAuthority, certificate_fingerprint
from forge_fabric.resources import collect_inventory
from forge_fabric.scheduler import NoEligibleWorker, schedule_job
from forge_fabric.selftests import CAPABILITY_SUITES, verify_selftest_evidence
from forge_fabric.statemachine import transition
from forge_fabric.tokens import create_token

log = logging.getLogger("forge.fabric")

AGENT_VERSION = "0.3.0"
HEARTBEAT_INTERVAL_S = 15
MISSED_HEARTBEATS_SUSPECT = 3

def native_capabilities() -> list[str]:
    """Capabilities this deployment can validate: the platform baseline plus
    whatever installed plugins registered suites for.  Derived rather than
    hardcoded — the capability names used to be geometry's (symbolic_sympy,
    numerical_numpy), which put domain vocabulary in core infrastructure."""
    _ensure_plugin_suites()
    return sorted(CAPABILITY_SUITES)


#: The runtime profile the local coordinator host advertises.  Its capability
#: list is filled in at registration time from native_capabilities().
NATIVE_PROFILE = RuntimeProfile(
    name="warp-forge-native-cpu",
    version="0.3.0",
    runtime_type="native",
    architectures=["linux-x86_64", "linux-arm64", "darwin-arm64", "windows-x86_64"],
    capabilities=["baseline_execution"],
    self_test_suite="baseline-cpu-v1",
    resource_defaults={"cpu_threads": 2, "memory_gb": 4, "scratch_gb": 5},
    precision={"float64": "validated"},
)


def data_dir() -> Path:
    d = Path(os.environ.get("FORGE_DATA_DIR",
                            Path(__file__).resolve().parents[2] / ".forge-data"))
    d.mkdir(parents=True, exist_ok=True)
    return d


_ca: CertificateAuthority | None = None


def ca() -> CertificateAuthority:
    global _ca
    if _ca is None:
        _ca = CertificateAuthority(data_dir())
    return _ca


def artifact_secret() -> bytes:
    p = data_dir() / "artifact-secret"
    if not p.exists():
        p.write_bytes(secrets.token_bytes(32))
        p.chmod(0o600)
    return p.read_bytes()


def audit(host_id: str, category: str, event_type: str, payload: dict | None = None,
          severity: str = "info", attempt_id: str | None = None) -> None:
    store.save_agent_event(AgentEvent(
        host_id=host_id, attempt_id=attempt_id, category=category,
        event_type=event_type, severity=severity, payload=payload or {}))


# ----------------------------------------------------- local-agent bootstrap

BOOTSTRAP_TOKEN_FILE = "bootstrap-enrollment-token"
BOOTSTRAP_TOKEN_TTL_S = 86_400


def ensure_bootstrap_enrollment_token() -> str | None:
    """Mint a single-use enrollment token for an agent that shares our data
    directory, and return the path it was written to.

    This replaces ``register_local_host()``, which self-enrolled the
    coordinator as a WorkerHost with a self-issued certificate and left it at
    ``validating`` **forever**: nothing ever ran its self-tests, because
    ``apply_selftest_evidence`` is only reachable from the remote-agent HTTP
    endpoint and no process played that role for it (F-14, confirmed live).
    The design always said the coordinator host is "normalized into the same
    model, not special-cased" (worker-fabric-design §8) — self-enrollment was
    the special case, and a real agent process is the normalization.  Now a
    genuine agent enrolls it, over the same API, with self-test evidence that
    carries the same weight as any other host's.

    The token is written into ``FORGE_DATA_DIR``, which already holds the CA
    *private key*: anything that can read this file could already mint
    certificates directly, so the token adds no exposure there.  It is
    deliberately opt-in (``FORGE_BOOTSTRAP_ENROLLMENT_TOKEN=1``) so no
    deployment starts handing out enrollment tokens because it upgraded.

    Enrollment still lands in ``pending_approval``: a human approves what
    joins the fleet, including this one.  A stack that has never had that
    approval has no capacity, and now says so honestly instead of showing a
    host that looks half-ready.
    """
    if os.environ.get("FORGE_BOOTSTRAP_ENROLLMENT_TOKEN") != "1":
        return None
    path = data_dir() / BOOTSTRAP_TOKEN_FILE
    if path.exists():
        return str(path)

    _ensure_plugin_suites()  # capability rows record their suite names
    plaintext, record = create_token(ttl_s=BOOTSTRAP_TOKEN_TTL_S)
    store.save_enrollment_token(record)
    path.write_text(plaintext)
    path.chmod(0o600)
    audit("admin", "enrollment", "bootstrap_token_created",
          {"token_id": record.id, "ttl_s": BOOTSTRAP_TOKEN_TTL_S,
           "path": str(path)})
    return str(path)


# ------------------------------------------------------------------- jobs

#: Job type used when a submitter does not name one.  Kept for the geometry
#: path that has always submitted without a type; a job type belongs to the
#: plugin that owns the executor for it (backlog P-3), so new callers should
#: say which one they mean.
DEFAULT_JOB_TYPE = "metric_experiment"


def create_experiment_job(experiment_payload: dict, placement: dict | None = None,
                          requirements: dict | None = None,
                          job_type: str | None = None) -> Job:
    job = Job(
        experiment_id=experiment_payload.get("id"),
        job_type=job_type or DEFAULT_JOB_TYPE,
        payload={"experiment": experiment_payload},
        runtime_profile_hash=NATIVE_PROFILE.hash,
        # No implicit capability requirement: what a job needs is the
        # caller's (or the contributing plugin's) statement, not something
        # core infers from a job type it does not own.
        requirements=JobRequirements(**(requirements or {})),
        placement=PlacementPolicy(**(placement or {})),
    )
    store.save_fabric_job(job)
    return job


def dispatch_pending_jobs() -> list[dict]:
    """One scheduling sweep: offer leases for pending jobs."""
    results = []
    hosts = [WorkerHost.model_validate(p) for p in store.list_worker_hosts()]
    caps = {hid: [RuntimeCapability.model_validate(c) for c in cl]
            for hid, cl in store.all_capabilities().items()}
    leases = [JobLease.model_validate(p) for p in store.open_leases()]

    for payload in store.list_fabric_jobs(status="pending"):
        job = Job.model_validate(payload)
        prior_hosts = [a["worker_host_id"] for a in store.attempts_for_job(job.id)
                       if a["status"] in ("failed", "lease_expired",
                                          "quarantined_artifacts")]
        try:
            attempt, lease, chosen = schedule_job(
                job, hosts, caps, leases, prior_hosts)
        except NoEligibleWorker as exc:
            results.append({"job": job.id, "scheduled": False,
                            "reasons": exc.reasons})
            if len(prior_hosts) >= job.retry_policy.max_attempts:
                job.status = JobState.FAILED
                store.save_fabric_job(job)
            continue
        job.status = JobState.SCHEDULED
        store.save_fabric_job(job)
        store.save_attempt(attempt)
        store.save_lease(lease)
        leases.append(lease)
        audit(chosen.id, "lease", "lease_offered",
              {"job": job.id, "lease": lease.id, "resources": lease.resources},
              attempt_id=attempt.id)
        results.append({"job": job.id, "scheduled": True,
                        "worker": chosen.display_name, "lease": lease.id})
    return results


# --------------------------------------------------------------- heartbeats

def process_missed_heartbeats() -> list[str]:
    """Mark silent hosts suspect/offline and expire their leases.

    Hosts with an accepted/active/renewing lease are skipped: the agent loop
    is single-threaded and does not heartbeat while executing a job, so
    silence during an active lease is expected work, not a dead worker.
    Marking those hosts offline was a live footgun — a scheduling sweep
    mid-job would expire the lease and re-queue the work.
    """
    now = utcnow()
    actions = []
    for payload in store.list_worker_hosts():
        host = WorkerHost.model_validate(payload)
        if host.state not in (WorkerHostState.READY, WorkerHostState.BUSY,
                              WorkerHostState.SUSPECT):
            continue
        if host.last_heartbeat is None:
            continue
        # Active work ⇒ silence is expected; do not demote.
        if any(lp["status"] in ("accepted", "active", "renewing")
               for lp in store.open_leases(host.id)):
            continue
        silent_s = (now - host.last_heartbeat).total_seconds()
        if silent_s > MISSED_HEARTBEATS_SUSPECT * HEARTBEAT_INTERVAL_S \
                and host.state != WorkerHostState.SUSPECT:
            host.state = transition(host.state, WorkerHostState.SUSPECT)
            store.save_worker_host(host)
            audit(host.id, "health", "host_suspect",
                  {"silent_seconds": silent_s}, severity="warning")
            actions.append(f"{host.display_name}: suspect")
        grace = 2 * MISSED_HEARTBEATS_SUSPECT * HEARTBEAT_INTERVAL_S
        if silent_s > grace:
            for lease_payload in store.open_leases(host.id):
                lease = JobLease.model_validate(lease_payload)
                lease.status = transition(lease.status, LeaseState.EXPIRED)
                store.save_lease(lease)
                attempt_payload = store.load_attempt(lease.attempt_id)
                if attempt_payload:
                    attempt = ExecutionAttempt.model_validate(attempt_payload)
                    if attempt.status not in (AttemptState.COMPLETED,
                                              AttemptState.FAILED,
                                              AttemptState.CANCELLED,
                                              AttemptState.LEASE_EXPIRED):
                        attempt.status = transition(attempt.status,
                                                    AttemptState.LEASE_EXPIRED)
                        attempt.ended_at = now
                        attempt.failure_category = "lease_expired"
                        store.save_attempt(attempt)
                        _requeue_or_fail(attempt.job_id)
                audit(host.id, "lease", "lease_expired_worker_lost",
                      {"lease": lease.id}, severity="warning",
                      attempt_id=lease.attempt_id)
                actions.append(f"{host.display_name}: lease {lease.id[:8]} expired")
            if host.state == WorkerHostState.SUSPECT:
                host.state = transition(host.state, WorkerHostState.OFFLINE)
                store.save_worker_host(host)
                actions.append(f"{host.display_name}: offline")
    return actions


def _requeue_or_fail(job_id: str) -> None:
    payload = store.load_fabric_job(job_id)
    if payload is None:
        return
    job = Job.model_validate(payload)
    failures = [a for a in store.attempts_for_job(job_id)
                if a["status"] in ("failed", "lease_expired", "quarantined_artifacts")]
    job.status = (JobState.FAILED if len(failures) >= job.retry_policy.max_attempts
                  else JobState.PENDING)
    store.save_fabric_job(job)


# ------------------------------------------------------------- verification

def verify_completed_attempt(attempt: ExecutionAttempt, staging_dir: Path) -> tuple[bool, list[str]]:
    """Coordinator-side verification: manifest exists, every checksum
    matches, known-answer validations present and passing. Only then does
    the attempt complete and the bundle promote to the experiment store."""
    problems = []
    manifest_path = staging_dir / "manifest.json"
    if not manifest_path.exists():
        return False, ["bundle manifest missing"]
    manifest = json.loads(manifest_path.read_text())
    for name, digest in manifest.get("artifact_checksums", {}).items():
        p = staging_dir / name
        if not p.exists():
            problems.append(f"artifact {name} missing")
        elif file_checksum(p) != digest:
            problems.append(f"artifact {name} checksum mismatch")
    validations = manifest.get("validation_summary", {})
    if validations.get("total", 0) < 1:
        problems.append("no validation results in bundle")
    elif validations.get("failed", 0) > 0:
        problems.append(f"{validations['failed']} validation(s) failed")
    # Cross-check the id the bundle names against the id the attempt claims,
    # when the bundle names one at all. `manifest["experiment"]["id"]` is
    # *geometry's* manifest shape; a second domain's bundle names its entity
    # differently, and reading that key unconditionally is how the first
    # non-geometry fabric job died in coordinator verification (P-3).
    claimed = attempt.provenance.get("experiment_id")
    in_bundle = (manifest.get("experiment") or {}).get("id") or manifest.get("run")
    if in_bundle and claimed and in_bundle != claimed:
        problems.append("bundle entity id does not match attempt")
    if not problems:
        # File it under the id the *coordinator* recorded on the attempt, not
        # one read out of a worker-supplied manifest.
        entity_id = claimed or in_bundle
        if not entity_id:
            return False, ["bundle names no entity and the attempt claims none"]
        dest = experiments_dir() / entity_id
        if not dest.exists():
            import shutil
            shutil.copytree(staging_dir, dest)
    return (not problems), problems


# ------------------------------------------------------------- self-tests

def _ensure_plugin_suites() -> None:
    """Plugin selftest suites sync into fabric's registry when the
    process-wide plugin registry is built; verification must never run
    against a stale suite table regardless of which entry path got here."""
    from apps.plugins.registry import get_registry
    get_registry()


def apply_selftest_evidence(host: WorkerHost, capability_name: str,
                            evidence: dict) -> RuntimeCapability:
    _ensure_plugin_suites()
    caps = [RuntimeCapability.model_validate(c)
            for c in store.capabilities_for_host(host.id)]
    match = [c for c in caps if c.name == capability_name]
    if not match:
        cap = RuntimeCapability(host_id=host.id, name=capability_name,
                                runtime_profile_hash=NATIVE_PROFILE.hash,
                                self_test_suite=CAPABILITY_SUITES.get(capability_name, ""))
    else:
        cap = match[0]
    ok, problems = verify_selftest_evidence(capability_name, evidence)
    if cap.state in (CapabilityState.DETECTED, CapabilityState.FAILED,
                     CapabilityState.READY, CapabilityState.DEGRADED,
                     CapabilityState.UPDATE_REQUIRED):
        cap.state = transition(cap.state, CapabilityState.VALIDATING)
    cap.self_test_result = {"evidence": evidence, "problems": problems}
    if ok:
        cap.state = transition(cap.state, CapabilityState.READY)
        cap.validated_at = utcnow()
    else:
        cap.state = transition(cap.state, CapabilityState.FAILED)
    store.save_capability(cap)
    audit(host.id, "self-test", "capability_" + ("ready" if ok else "failed"),
          {"capability": capability_name, "problems": problems},
          severity="info" if ok else "warning")

    # Host becomes ready when any capability is ready.  Agent restart always
    # re-runs self-tests; recover OFFLINE → VALIDATING first so a host that
    # was marked dead during a long job (or a coordinator rebuild) comes
    # back online without a human re-approving it.
    if ok and host.state == WorkerHostState.OFFLINE:
        host.state = transition(host.state, WorkerHostState.VALIDATING)
        store.save_worker_host(host)
    if ok and host.state == WorkerHostState.VALIDATING:
        host.state = transition(host.state, WorkerHostState.READY)
        store.save_worker_host(host)
    return cap


def artifact_staging_dir(attempt_id: str) -> Path:
    d = data_dir() / "staging" / attempt_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def upload_token_for(attempt_id: str, path: str, sha256hex: str,
                     ttl_s: int = 600) -> str:
    from forge_fabric.identity import make_upload_token
    import time
    return make_upload_token(artifact_secret(), attempt_id, path, sha256hex,
                             int(time.time()) + ttl_s)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
