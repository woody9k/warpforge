"""Placement filtering, deterministic ranking, and lease issuance.

Two phases (design §9): FILTER decides eligibility — capability readiness
under the pinned runtime-profile hash, architecture, capacity after
reserves and leases, placement constraints including verification
anti-affinity. RANK orders eligible workers per policy with a stable
tie-break. Anti-affinity is a filter, never a score: scientific placement
rules outrank throughput.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from forge_domain.entities import utcnow
from forge_fabric.entities import (
    AttemptState, CapabilityState, ExecutionAttempt, Job, JobLease, JobState,
    LeaseState, RuntimeCapability, WorkerHost, WorkerHostState,
)
from forge_fabric.resources import schedulable_capacity

OFFER_TTL_S = 120
SCHEDULABLE_HOST_STATES = {WorkerHostState.READY, WorkerHostState.BUSY}


class NoEligibleWorker(RuntimeError):
    def __init__(self, reasons: dict[str, str]):
        self.reasons = reasons
        super().__init__(f"no eligible worker: {reasons}")


def _capability_ready(caps: list[RuntimeCapability], name: str,
                      profile_hash: str, now: datetime) -> str | None:
    """Return a rejection reason or None if the capability is schedulable."""
    match = [c for c in caps if c.name == name]
    if not match:
        return f"capability {name!r} not present"
    cap = match[0]
    if cap.state != CapabilityState.READY:
        return f"capability {name!r} is {cap.state.value}"
    if profile_hash and cap.runtime_profile_hash != profile_hash:
        return (f"capability {name!r} validated for profile "
                f"{cap.runtime_profile_hash[:12]}, job pins {profile_hash[:12]}")
    if cap.validation_expired(now):
        return f"capability {name!r} validation expired"
    return None


def filter_workers(
    job: Job,
    hosts: list[WorkerHost],
    capabilities: dict[str, list[RuntimeCapability]],  # host_id -> caps
    active_leases: list[JobLease],
    prior_attempt_hosts: list[str],
    now: datetime | None = None,
) -> tuple[list[WorkerHost], dict[str, str]]:
    now = now or utcnow()
    eligible = []
    reasons: dict[str, str] = {}
    p = job.placement
    excluded = set(p.exclude_hosts) | (
        set(prior_attempt_hosts) if job.retry_policy.exclude_failed_hosts else set())

    for host in hosts:
        why = None
        if host.state not in SCHEDULABLE_HOST_STATES:
            why = f"host state {host.state.value}"
        elif host.scheduling_paused:
            why = "scheduling paused"
        elif host.id in excluded:
            why = "excluded by prior attempts or placement"
        elif p.strategy == "specific_host" and host.id != p.host_id:
            why = "placement pins a different host"
        elif p.strategy == "specific_tag" and (p.tag not in host.tags):
            why = f"missing required tag {p.tag!r}"
        elif p.strategy == "local_only" and "local" not in host.tags:
            why = "placement is local_only"
        elif p.strategy in ("different_host", "independent_verification") \
                and host.id in prior_attempt_hosts:
            why = "verification anti-affinity: same host as prior attempt"
        if why is None and job.requirements.architectures \
                and host.architecture not in job.requirements.architectures:
            why = f"architecture {host.architecture!r} not in {job.requirements.architectures}"
        if why is None:
            for cname in job.requirements.capabilities:
                cwhy = _capability_ready(capabilities.get(host.id, []), cname,
                                         job.runtime_profile_hash, now)
                if cwhy:
                    why = cwhy
                    break
        if why is None:
            cap = schedulable_capacity(host, active_leases)
            req = job.requirements
            if cap["concurrency_free"] < 1:
                why = "no free concurrency slot"
            elif cap["cpu_threads"] < req.minimum_cpu_threads:
                why = f"cpu {cap['cpu_threads']:.1f} < {req.minimum_cpu_threads}"
            elif cap["memory_gb"] < req.minimum_memory_gb:
                why = f"memory {cap['memory_gb']:.1f} GB < {req.minimum_memory_gb}"
            elif cap["vram_gb"] < req.minimum_vram_gb:
                why = f"vram {cap['vram_gb']:.1f} GB < {req.minimum_vram_gb}"
            elif cap["scratch_gb"] < req.minimum_scratch_gb:
                why = f"scratch {cap['scratch_gb']:.1f} GB < {req.minimum_scratch_gb}"
        if why is None:
            eligible.append(host)
        else:
            reasons[host.display_name] = why
    return eligible, reasons


def rank_workers(job: Job, eligible: list[WorkerHost],
                 active_leases: list[JobLease]) -> list[WorkerHost]:
    strategy = job.placement.strategy

    def key(host: WorkerHost):
        cap = schedulable_capacity(host, active_leases)
        local = "local" in host.tags
        lease_count = sum(1 for lease in active_leases
                          if lease.worker_host_id == host.id and
                          lease.status in (LeaseState.ACTIVE, LeaseState.ACCEPTED,
                                           LeaseState.OFFERED, LeaseState.RENEWING))
        score = 0.0
        if strategy in ("prefer_local", "local_only") and local:
            score += 1000
        if strategy == "prefer_remote" and not local:
            score += 1000
        if strategy == "lowest_queue_time":
            score -= 10 * lease_count
        if strategy == "highest_available_memory":
            score += cap["memory_gb"]
        if strategy == "highest_available_vram":
            score += 10 * cap["vram_gb"]
        score -= lease_count  # mild load balancing everywhere
        return (-score, host.id)  # deterministic tie-break

    return sorted(eligible, key=key)


def schedule_job(
    job: Job,
    hosts: list[WorkerHost],
    capabilities: dict[str, list[RuntimeCapability]],
    active_leases: list[JobLease],
    prior_attempt_hosts: list[str],
    now: datetime | None = None,
) -> tuple[ExecutionAttempt, JobLease, WorkerHost]:
    """Pick the best eligible worker; create an attempt + offered lease.
    Falls back to the placement fallback strategy before giving up."""
    now = now or utcnow()
    eligible, reasons = filter_workers(job, hosts, capabilities, active_leases,
                                       prior_attempt_hosts, now)
    if not eligible and job.placement.fallback \
            and job.placement.fallback != job.placement.strategy:
        fallback_job = job.model_copy(deep=True)
        fallback_job.placement.strategy = job.placement.fallback
        fallback_job.placement.fallback = None
        eligible, fb_reasons = filter_workers(
            fallback_job, hosts, capabilities, active_leases,
            prior_attempt_hosts, now)
        reasons = {**reasons, **{f"fallback:{k}": v for k, v in fb_reasons.items()}}
        job = fallback_job if eligible else job
    if not eligible:
        raise NoEligibleWorker(reasons)

    chosen = rank_workers(job, eligible, active_leases)[0]
    req = job.requirements
    attempt = ExecutionAttempt(
        job_id=job.id, worker_host_id=chosen.id,
        runtime_profile_hash=job.runtime_profile_hash,
        status=AttemptState.OFFERED,
        resource_request={
            "cpu_threads": req.minimum_cpu_threads,
            "memory_gb": req.minimum_memory_gb,
            "vram_gb": req.minimum_vram_gb,
            "scratch_gb": req.minimum_scratch_gb,
        },
    )
    lease = JobLease(
        job_id=job.id, attempt_id=attempt.id, worker_host_id=chosen.id,
        resources=dict(attempt.resource_request),
        status=LeaseState.OFFERED,
        expires_at=now + timedelta(seconds=OFFER_TTL_S),
    )
    attempt.lease_id = lease.id
    return attempt, lease, chosen


def sweep_expired_leases(leases: list[JobLease], now: datetime | None = None) -> list[JobLease]:
    """Return leases that have passed their expiry and should transition."""
    now = now or utcnow()
    return [lease for lease in leases
            if lease.status in (LeaseState.OFFERED, LeaseState.ACCEPTED,
                                LeaseState.ACTIVE, LeaseState.RENEWING)
            and lease.expires_at is not None and now > lease.expires_at]


def job_state_after_attempt(job: Job, attempts: list[ExecutionAttempt]) -> JobState:
    if any(a.status == AttemptState.COMPLETED for a in attempts):
        return JobState.COMPLETED
    terminal_failures = [a for a in attempts if a.status in
                         (AttemptState.FAILED, AttemptState.LEASE_EXPIRED,
                          AttemptState.QUARANTINED_ARTIFACTS)]
    if len(terminal_failures) >= job.retry_policy.max_attempts:
        return JobState.FAILED
    return job.status
