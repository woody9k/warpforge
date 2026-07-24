"""Scheduler: capability matching, resource accounting, placement, retries."""

from datetime import timedelta

import pytest

from forge_domain.entities import utcnow
from forge_fabric.entities import (
    CapabilityState, Job, JobLease, JobRequirements, LeaseState,
    PlacementPolicy, Reservations, RuntimeCapability, WorkerHost,
    WorkerHostState,
)
from forge_fabric.resources import schedulable_capacity
from forge_fabric.scheduler import (
    NoEligibleWorker, filter_workers, rank_workers, schedule_job,
    sweep_expired_leases,
)

PROFILE = "sha-profile-1"


def host(name, *, tags=(), threads=16, mem=32.0, state=WorkerHostState.READY,
         reservations=None, max_jobs=2):
    return WorkerHost(
        display_name=name, state=state, architecture="linux-x86_64",
        tags=list(tags), inventory={
            "cpu": {"logical_threads": threads},
            "memory": {"total_gb": mem},
            "storage": {"available_gb": 100.0},
            "gpu": [],
        },
        reservations=reservations or Reservations(),
        max_concurrent_jobs=max_jobs,
    )


def ready_cap(h, name="symbolic_sympy"):
    return RuntimeCapability(host_id=h.id, name=name,
                             state=CapabilityState.READY,
                             runtime_profile_hash=PROFILE,
                             validated_at=utcnow())


def make_job(**kw):
    defaults = dict(
        job_type="metric_experiment", runtime_profile_hash=PROFILE,
        requirements=JobRequirements(capabilities=["symbolic_sympy"],
                                     minimum_cpu_threads=2, minimum_memory_gb=4),
        placement=PlacementPolicy(strategy="prefer_local"),
    )
    defaults.update(kw)
    return Job(**defaults)


def caps_map(*pairs):
    out = {}
    for h, caps in pairs:
        out[h.id] = caps
    return out


def test_capacity_subtracts_reserves_and_leases():
    h = host("a", threads=20, mem=64,
             reservations=Reservations(os_cpu_threads=2, os_memory_gb=2,
                                       control_plane_cpu_threads=4,
                                       control_plane_memory_gb=8,
                                       interactive_cpu_threads=4,
                                       interactive_memory_gb=12))
    lease = JobLease(job_id="j", attempt_id="a", worker_host_id=h.id,
                     resources={"cpu_threads": 2, "memory_gb": 4},
                     status=LeaseState.ACTIVE)
    cap = schedulable_capacity(h, [lease])
    assert cap["cpu_threads"] == 20 - 2 - 4 - 4 - 2
    assert cap["memory_gb"] == 64 - 2 - 8 - 12 - 4
    assert cap["concurrency_free"] == 1


def test_capability_gates_are_enforced_not_displayed():
    h = host("a")
    job = make_job()
    # detected but not self-tested → ineligible
    cap = RuntimeCapability(host_id=h.id, name="symbolic_sympy",
                            state=CapabilityState.DETECTED,
                            runtime_profile_hash=PROFILE)
    eligible, reasons = filter_workers(job, [h], caps_map((h, [cap])), [], [])
    assert not eligible and "detected" in reasons["a"]
    # wrong profile hash → ineligible
    cap2 = ready_cap(h)
    cap2.runtime_profile_hash = "sha-other"
    eligible, reasons = filter_workers(job, [h], caps_map((h, [cap2])), [], [])
    assert not eligible and "pins" in reasons["a"]
    # expired validation → ineligible
    cap3 = ready_cap(h)
    cap3.validated_at = utcnow() - timedelta(hours=cap3.validation_ttl_hours + 1)
    eligible, reasons = filter_workers(job, [h], caps_map((h, [cap3])), [], [])
    assert not eligible and "expired" in reasons["a"]


def test_prefer_local_ranks_local_first_but_requires_eligibility():
    local = host("local", tags=["local"])
    remote = host("remote")
    caps = caps_map((local, [ready_cap(local)]), (remote, [ready_cap(remote)]))
    job = make_job()
    attempt, lease, chosen = schedule_job(job, [local, remote], caps, [], [])
    assert chosen.id == local.id
    # local ineligible (paused) → falls to remote under the fallback strategy
    local.scheduling_paused = True
    attempt, lease, chosen = schedule_job(job, [local, remote], caps, [], [])
    assert chosen.id == remote.id


def test_anti_affinity_is_a_filter_not_a_score():
    a, b = host("a"), host("b")
    caps = caps_map((a, [ready_cap(a)]), (b, [ready_cap(b)]))
    job = make_job(placement=PlacementPolicy(strategy="different_host", fallback=None))
    _, _, chosen = schedule_job(job, [a, b], caps, [], prior_attempt_hosts=[a.id])
    assert chosen.id == b.id
    with pytest.raises(NoEligibleWorker) as exc:
        schedule_job(job, [a, b], caps, [], prior_attempt_hosts=[a.id, b.id])
    assert any("anti-affinity" in r or "excluded" in r
               for r in exc.value.reasons.values())


def test_resource_starved_worker_filtered():
    h = host("tiny", threads=4, mem=6)  # after OS reserve: 2 threads, 4 GB
    job = make_job(requirements=JobRequirements(
        capabilities=["symbolic_sympy"], minimum_cpu_threads=4,
        minimum_memory_gb=16))
    eligible, reasons = filter_workers(job, [h], caps_map((h, [ready_cap(h)])), [], [])
    assert not eligible
    assert "cpu" in reasons["tiny"] or "memory" in reasons["tiny"]


def test_highest_available_memory_ranking():
    small = host("small", mem=16)
    big = host("big", mem=128)
    caps = caps_map((small, [ready_cap(small)]), (big, [ready_cap(big)]))
    job = make_job(placement=PlacementPolicy(strategy="highest_available_memory",
                                             fallback=None))
    ranked = rank_workers(job, [small, big], [])
    assert ranked[0].id == big.id


def test_specific_tag_placement():
    tagged = host("screening-box", tags=["screening"])
    other = host("other")
    caps = caps_map((tagged, [ready_cap(tagged)]), (other, [ready_cap(other)]))
    job = make_job(placement=PlacementPolicy(strategy="specific_tag",
                                             tag="screening", fallback=None))
    _, _, chosen = schedule_job(job, [tagged, other], caps, [], [])
    assert chosen.id == tagged.id


def test_concurrency_limit_blocks_offers():
    h = host("a", max_jobs=1)
    lease = JobLease(job_id="j0", attempt_id="a0", worker_host_id=h.id,
                     resources={"cpu_threads": 1, "memory_gb": 1},
                     status=LeaseState.ACTIVE)
    job = make_job()
    eligible, reasons = filter_workers(job, [h], caps_map((h, [ready_cap(h)])),
                                       [lease], [])
    assert not eligible and "concurrency" in reasons["a"]


def test_lease_expiry_sweep():
    fresh = JobLease(job_id="j", attempt_id="a", worker_host_id="w",
                     status=LeaseState.ACTIVE,
                     expires_at=utcnow() + timedelta(seconds=60))
    stale = JobLease(job_id="j2", attempt_id="a2", worker_host_id="w",
                     status=LeaseState.ACTIVE,
                     expires_at=utcnow() - timedelta(seconds=1))
    done = JobLease(job_id="j3", attempt_id="a3", worker_host_id="w",
                    status=LeaseState.RELEASED,
                    expires_at=utcnow() - timedelta(seconds=1))
    expired = sweep_expired_leases([fresh, stale, done])
    assert [lease.job_id for lease in expired] == ["j2"]


def test_deterministic_tie_break():
    a, b = host("a"), host("b")
    caps = caps_map((a, [ready_cap(a)]), (b, [ready_cap(b)]))
    job = make_job(placement=PlacementPolicy(strategy="any_eligible_worker"))
    first = rank_workers(job, [a, b], [])[0].id
    second = rank_workers(job, [b, a], [])[0].id
    assert first == second  # order of input must not matter
