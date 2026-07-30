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


# -------------------------------------------------------- local registration

def register_local_host() -> WorkerHost:
    """Idempotently register the coordinator host as a WorkerHost with
    control-plane reservations and self-issued identity."""
    _ensure_plugin_suites()  # capability rows record their suite names
    for payload in store.list_worker_hosts():
        host = WorkerHost.model_validate(payload)
        if "coordinator_host" in host.tags:
            return host

    inv = collect_inventory(scratch_path=os.environ.get("FORGE_SCRATCH", "/tmp"))
    host = WorkerHost(
        display_name=inv["hostname"] or "forge-local",
        state=WorkerHostState.PENDING_APPROVAL,
        architecture=inv["architecture"],
        operating_system=inv["operating_system"],
        agent_version=AGENT_VERSION,
        tags=["local", "coordinator_host"],
        roles=["worker", "coordinator"],
        inventory=inv,
        reservations=Reservations(control_plane_cpu_threads=4,
                                  control_plane_memory_gb=8.0),
    )
    # self-enrollment: locally generated keypair + immediate approval
    from forge_fabric.identity import generate_keypair
    priv, pub = generate_keypair()
    (data_dir() / f"agent-{host.id}.key").write_text(priv)
    (data_dir() / f"agent-{host.id}.key").chmod(0o600)
    host.public_key_pem = pub
    host.state = transition(host.state, WorkerHostState.APPROVED)
    cert = ca().issue_worker_certificate(host.id, pub)
    host.certificate_pem = cert
    host.cert_fingerprint = certificate_fingerprint(cert)
    host.certificate_issued = True
    host.approval_note = "auto-approved local coordinator host"
    host.state = transition(host.state, WorkerHostState.VALIDATING)
    store.save_worker_host(host)
    for cap_name in native_capabilities():
        store.save_capability(RuntimeCapability(
            host_id=host.id, name=cap_name, state=CapabilityState.DETECTED,
            runtime_profile_hash=NATIVE_PROFILE.hash,
            self_test_suite=CAPABILITY_SUITES.get(cap_name, ""),
        ))
    audit(host.id, "enrollment", "local_host_registered",
          {"tags": host.tags, "fingerprint": host.cert_fingerprint})
    return host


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
