"""Administrator-facing Worker Fabric API.

Separate router from the agent API — worker certificates carry no
authority here. (Admin authentication itself is the platform's existing
localhost-only posture; see threat model.)
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from apps.coordinator import fabric_runtime as rt
from apps.coordinator import store
from forge_domain.entities import utcnow
from forge_fabric.entities import (
    EnrollmentToken, Job, JobState, WorkerHost, WorkerHostState,
)
from forge_fabric.statemachine import IllegalTransition, transition
from forge_fabric.tokens import create_token

router = APIRouter(prefix="/api/v1", tags=["fabric-admin"])


# ----------------------------------------------------------------- tokens

@router.post("/workers/enrollment-tokens", status_code=201)
def create_enrollment_token(body: dict | None = None) -> dict:
    ttl = int((body or {}).get("ttl_s", 3600))
    plaintext, record = create_token(ttl_s=ttl)
    store.save_enrollment_token(record)
    rt.audit("admin", "enrollment", "token_created", {"token_id": record.id, "ttl_s": ttl})
    return {"id": record.id, "token": plaintext,
            "expires_at": record.expires_at.isoformat(),
            "note": "token is shown once and stored hashed"}


@router.get("/workers/enrollment-tokens")
def list_enrollment_tokens() -> list[dict]:
    out = []
    for t in store.list_enrollment_tokens():
        t = dict(t)
        t.pop("token_hash", None)  # hash is not secret but has no admin value
        out.append(t)
    return out


@router.delete("/workers/enrollment-tokens/{token_id}")
def revoke_enrollment_token(token_id: str) -> dict:
    for payload in store.list_enrollment_tokens():
        if payload["id"] == token_id:
            record = EnrollmentToken.model_validate(payload)
            record.revoked = True
            store.save_enrollment_token(record)
            rt.audit("admin", "enrollment", "token_revoked", {"token_id": token_id})
            return {"revoked": True}
    raise HTTPException(404, "token not found")


# ---------------------------------------------------------------- workers

def _host(worker_id: str) -> WorkerHost:
    payload = store.load_worker_host(worker_id)
    if payload is None:
        raise HTTPException(404, "worker not found")
    return WorkerHost.model_validate(payload)


@router.get("/workers/fleet")
def fleet() -> dict:
    hosts = [WorkerHost.model_validate(p) for p in store.list_worker_hosts()]
    caps = store.all_capabilities()
    leases = store.open_leases()
    by_state: dict[str, int] = {}
    for h in hosts:
        by_state[h.state.value] = by_state.get(h.state.value, 0) + 1
    return {
        "hosts_total": len(hosts),
        "hosts_by_state": by_state,
        "active_leases": len(leases),
        "jobs_pending": len(store.list_fabric_jobs(status="pending")),
        "jobs_running": len(store.list_fabric_jobs(status="running")),
        "capabilities_ready": sum(
            1 for cl in caps.values() for c in cl if c["state"] == "ready"),
        "agent_versions": sorted({h.agent_version for h in hosts if h.agent_version}),
    }


@router.get("/workers")
def list_workers() -> list[dict]:
    out = []
    caps = store.all_capabilities()
    for payload in store.list_worker_hosts():
        h = WorkerHost.model_validate(payload)
        inv = h.inventory
        out.append({
            "id": h.id, "display_name": h.display_name,
            "hostname": inv.get("hostname") or "—",
            "state": h.state.value,
            "tags": h.tags, "architecture": h.architecture,
            "operating_system": h.operating_system,
            "cpu_threads": inv.get("cpu", {}).get("logical_threads"),
            "memory_gb": inv.get("memory", {}).get("total_gb"),
            "gpus": [g.get("model") for g in inv.get("gpu", [])],
            "capabilities": {c["name"]: c["state"] for c in caps.get(h.id, [])},
            "last_heartbeat": h.last_heartbeat.isoformat() if h.last_heartbeat else None,
            "agent_version": h.agent_version,
            "cert_fingerprint": (h.cert_fingerprint or "")[:16],
        })
    return out


@router.get("/workers/{worker_id}")
def worker_detail(worker_id: str) -> dict:
    h = _host(worker_id)
    d = h.model_dump(mode="json")
    d["inventory"].pop("machine_id", None)  # sensitive identifier masked
    d["capabilities"] = store.capabilities_for_host(worker_id)
    d["open_leases"] = store.open_leases(worker_id)
    d["recent_events"] = store.events_for_host(worker_id, limit=50)
    return d


@router.post("/workers/{worker_id}/approve")
def approve_worker(worker_id: str, body: dict | None = None) -> dict:
    h = _host(worker_id)
    try:
        h.state = transition(h.state, WorkerHostState.APPROVED)
    except IllegalTransition as exc:
        raise HTTPException(409, str(exc)) from exc
    h.approval_note = (body or {}).get("note", "")
    store.save_worker_host(h)
    rt.audit(h.id, "enrollment", "worker_approved", {"note": h.approval_note})
    return {"state": h.state.value}


@router.post("/workers/{worker_id}/reject")
def reject_worker(worker_id: str) -> dict:
    h = _host(worker_id)
    try:
        h.state = transition(h.state, WorkerHostState.REVOKED)
    except IllegalTransition as exc:
        raise HTTPException(409, str(exc)) from exc
    store.save_worker_host(h)
    rt.audit(h.id, "enrollment", "worker_rejected", severity="warning")
    return {"state": h.state.value}


def _admin_transition(worker_id: str, target: WorkerHostState, event: str) -> dict:
    h = _host(worker_id)
    try:
        h.state = transition(h.state, target)
    except IllegalTransition as exc:
        raise HTTPException(409, str(exc)) from exc
    store.save_worker_host(h)
    rt.audit(h.id, "management", event, severity="info")
    return {"state": h.state.value}


@router.post("/workers/{worker_id}/pause")
def pause_worker(worker_id: str) -> dict:
    return _admin_transition(worker_id, WorkerHostState.PAUSED, "worker_paused")


@router.post("/workers/{worker_id}/resume")
def resume_worker(worker_id: str) -> dict:
    return _admin_transition(worker_id, WorkerHostState.READY, "worker_resumed")


@router.post("/workers/{worker_id}/drain")
def drain_worker(worker_id: str) -> dict:
    return _admin_transition(worker_id, WorkerHostState.DRAINING, "worker_draining")


@router.post("/workers/{worker_id}/quarantine")
def quarantine_worker(worker_id: str, body: dict | None = None) -> dict:
    h = _host(worker_id)
    try:
        h.state = transition(h.state, WorkerHostState.QUARANTINED)
    except IllegalTransition as exc:
        raise HTTPException(409, str(exc)) from exc
    h.quarantine_reason = (body or {}).get("reason", "administrative")
    store.save_worker_host(h)
    rt.audit(h.id, "security", "worker_quarantined",
             {"reason": h.quarantine_reason}, severity="warning")
    return {"state": h.state.value}


@router.post("/workers/{worker_id}/revoke")
def revoke_worker(worker_id: str) -> dict:
    """Certificate revocation: terminal. The fingerprint joins the CRL by
    virtue of the state check in agent authentication."""
    return _admin_transition(worker_id, WorkerHostState.REVOKED, "worker_revoked")


#: A host in one of these states is actively serving and must be taken out of
#: rotation (drain/pause/quarantine/revoke) before it can be deleted, so that
#: removal is never a way to yank a working host out from under the scheduler.
_SERVING_STATES = frozenset({WorkerHostState.READY, WorkerHostState.BUSY})


def _deletion_blocker(host: WorkerHost) -> str | None:
    """Why this host may not be deleted, or None if it may be.

    Deletion is a *records* operation, not a lifecycle one: it clears
    decommissioned and test hosts out of the fleet view.

    Note what is deliberately **not** a blocker: having executed jobs. An
    earlier version refused that, on the theory that deleting the host would
    orphan experiment provenance. That was wrong. Each attempt records a
    *snapshot* of its execution environment — architecture, CPU model, agent
    version, runtime profile hash, solver versions, precision and the
    validation summary (see the provenance payload in ``apps/agent/main.py``)
    — and results are pushed to the coordinator, which re-verifies them before
    the attempt can complete. Nothing joins an attempt back to the host row to
    interpret it: the scheduler uses the bare id for retry anti-affinity and
    the UI prints it unresolved. So the provenance chain survives the host
    record; what is lost is the host's own inventory and event history, which
    is operational detail rather than evidence.
    """
    if host.state in _SERVING_STATES:
        return (f"host is {host.state.value} and still serving; drain, pause "
                f"or revoke it first")
    if store.open_leases(host.id):
        return "host holds open leases; wait for them to expire or be released"
    return None


@router.delete("/workers/{worker_id}")
def delete_worker(worker_id: str) -> dict:
    """Permanently remove a host and the records it owns.

    Refused only while the host is still serving or holds open leases — see
    :func:`_deletion_blocker`. Capabilities, leases and events go with it;
    execution attempts do not, and are reported as ``attempts_retained``.
    """
    host = _host(worker_id)
    blocker = _deletion_blocker(host)
    if blocker:
        raise HTTPException(409, blocker)
    # Reported, not refused: these attempts keep their own provenance snapshot
    # and stay readable through the job/experiment they belong to. Surfacing
    # the count makes clear what the host record was still being referenced by.
    retained = len(store.attempts_for_host(worker_id))
    removed = store.delete_worker_host(worker_id)
    return {"deleted": worker_id, "display_name": host.display_name,
            "removed": removed, "attempts_retained": retained}


@router.post("/workers/prune")
def prune_workers(body: dict | None = None) -> dict:
    """Delete every host that is safe to delete; report what was skipped.

    Defaults to hosts in terminal/decommissioned states so a bulk call cannot
    quietly remove a host that is merely offline and expected back. Pass
    ``{"states": [...]}`` to widen it, or ``{"states": []}`` for every state
    that passes the per-host safety checks.
    """
    body = body or {}
    if "states" in body:
        wanted = {str(s) for s in body["states"]}
    else:
        wanted = {WorkerHostState.REVOKED.value}

    deleted, skipped = [], []
    for payload in store.list_worker_hosts():
        host = WorkerHost.model_validate(payload)
        if wanted and host.state.value not in wanted:
            skipped.append({"id": host.id, "display_name": host.display_name,
                            "reason": f"state {host.state.value} not selected"})
            continue
        blocker = _deletion_blocker(host)
        if blocker:
            skipped.append({"id": host.id, "display_name": host.display_name,
                            "reason": blocker})
            continue
        retained = len(store.attempts_for_host(host.id))
        removed = store.delete_worker_host(host.id)
        deleted.append({"id": host.id, "display_name": host.display_name,
                        "removed": removed, "attempts_retained": retained})
    return {"deleted": deleted, "skipped": skipped}


@router.get("/workers/{worker_id}/events")
def worker_events(worker_id: str, limit: int = 100) -> list[dict]:
    _host(worker_id)
    return store.events_for_host(worker_id, limit=min(limit, 500))


# ------------------------------------------------------------------- jobs

@router.post("/jobs", status_code=201)
def create_job(body: dict) -> dict:
    """Create a fabric job for an experiment payload.

    Immediately runs one scheduling pass so a ready worker can pick the job
    up on its next offer poll — without requiring a separate
    ``POST /scheduler/dispatch``.  If no host is eligible the job stays
    ``pending`` and the background sweep (or a later manual dispatch) retries.
    """
    experiment = body.get("experiment")
    if not experiment:
        raise HTTPException(422, "experiment payload required")
    job = rt.create_experiment_job(
        experiment, placement=body.get("placement"),
        requirements=body.get("requirements"),
        # Which plugin's executor runs this is decided by the job type, on
        # whichever host takes the lease (backlog P-3).
        job_type=body.get("job_type"))
    # Schedule now; do *not* run the missed-heartbeat sweep here — a create
    # must not side-effect unrelated hosts.  Reload so the response reflects
    # scheduled-vs-pending after the pass.
    rt.dispatch_pending_jobs()
    payload = store.load_fabric_job(job.id) or {}
    return {"id": job.id,
            "status": payload.get("status", job.status.value),
            "runtime_profile_hash": job.runtime_profile_hash}


@router.get("/jobs")
def list_jobs(status: str | None = None) -> list[dict]:
    return [{
        "id": j["id"], "job_type": j["job_type"], "status": j["status"],
        "experiment_id": j.get("experiment_id"),
        "placement": j["placement"]["strategy"],
        "attempts": len(store.attempts_for_job(j["id"])),
    } for j in store.list_fabric_jobs(status=status)]


@router.get("/jobs/{job_id}")
def job_detail(job_id: str) -> dict:
    payload = store.load_fabric_job(job_id)
    if payload is None:
        raise HTTPException(404, "job not found")
    payload = dict(payload)
    payload["attempts"] = store.attempts_for_job(job_id)
    return payload


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> dict:
    payload = store.load_fabric_job(job_id)
    if payload is None:
        raise HTTPException(404, "job not found")
    job = Job.model_validate(payload)
    if job.status in (JobState.COMPLETED, JobState.FAILED):
        raise HTTPException(409, f"job already {job.status.value}")
    job.status = JobState.CANCELLED
    store.save_fabric_job(job)
    return {"status": job.status.value}


@router.post("/scheduler/dispatch")
def dispatch() -> list[dict]:
    """Run one scheduling sweep (heartbeat timeouts + pending-job offers).

    Also runs on a background interval in the API process (see
    ``apps/api/main.py`` lifespan) unless ``FORGE_EAGER=1`` or
    ``FORGE_DISABLE_FABRIC_SWEEP=1``.  Job create triggers a scheduling pass
    on its own; this endpoint remains for operators and the Admin UI button.
    """
    rt.process_missed_heartbeats()
    return rt.dispatch_pending_jobs()


@router.get("/runtime-profiles")
def runtime_profiles() -> list[dict]:
    return [rt.NATIVE_PROFILE.model_dump()]
