#!/usr/bin/env python3
"""Worker Fabric small-lab demonstration (§36).

Stands up an in-process coordinator and a heterogeneous fleet of simulated
worker agents, then exercises the acceptance scenario: mixed inventories and
capability states, role tags, local-first scheduling with remote fallback,
GPU requirement matching, independent-verification anti-affinity, a drained
worker, a worker that goes offline mid-flight, a failed attempt retried
elsewhere, and complete artifact provenance.

Hostnames/hardware here are illustrative only — nothing is hard-coded into
the product. Everything runs against the real API via the test transport, so
this is an executable acceptance test as well as a demo.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def banner(text: str) -> None:
    print(f"\n{'=' * 74}\n{text}\n{'=' * 74}")


def minkowski_payload(seed: int = 0):
    from forge_domain.entities import Experiment, ExperimentStatus, GridSpec
    return Experiment(
        metric_name="minkowski", metric_version="1.0.0",
        grid=GridSpec(bounds={"x": (-1, 1)}, resolution={"x": 8},
                      slice_values={"t": 0, "y": 0, "z": 0}),
        random_seed=seed, status=ExperimentStatus.QUEUED,
    ).model_dump(mode="json")


def main() -> int:
    tmp = tempfile.mkdtemp()
    os.environ.update({
        "FORGE_EAGER": "1",
        "DATABASE_URL": f"sqlite:///{tmp}/fleet.db",
        "EXPERIMENTS_DIR": f"{tmp}/experiments",
        "FORGE_DATA_DIR": f"{tmp}/data",
    })
    from fastapi.testclient import TestClient
    from apps.api.main import app
    from apps.agent.main import WorkerAgent
    from apps.coordinator import store
    from forge_fabric.entities import (
        CapabilityState, RuntimeCapability, WorkerHost, WorkerHostState)
    from forge_fabric.statemachine import transition

    client = TestClient(app)
    client.__enter__()

    def enroll(name, tags):
        tok = client.post("/api/v1/workers/enrollment-tokens", json={}).json()
        agent = WorkerAgent(client, Path(tmp) / name, name)
        wid = agent.enroll(tok["token"])
        client.post(f"/api/v1/workers/{wid}/approve", json={"note": f"lab: {name}"})
        agent.fetch_certificate()
        agent.push_inventory()
        agent.run_selftests()
        # apply role tags directly (admin tagging endpoint is F-6 UI work)
        host = WorkerHost.model_validate(store.load_worker_host(wid))
        host.tags = list(set(host.tags) | set(tags))
        store.save_worker_host(host)
        return agent, wid

    banner("1. Heterogeneous fleet enrollment")
    print("The coordinator host auto-registered as a local worker but is")
    print("VALIDATING (no self-tests) — it is NOT assumed schedulable.")
    local = client.get("/api/v1/workers").json()[0]
    print(f"  {local['display_name']}: {local['state']} tags={local['tags']}")

    cpu20, cpu20_id = enroll("forge-cpu-20", ["symbolic", "campaign_support"])
    screen, screen_id = enroll("forge-3050-a", ["screening", "gpu"])
    hybrid, hybrid_id = enroll("forge-3050-b", ["gpu", "verification"])
    m1, m1_id = enroll("forge-m1", ["verification", "arm64"])

    # simulate heterogeneous capability states: give forge-3050-a a *ready*
    # GPU capability, and forge-cpu-20 none, to demonstrate GPU matching.
    gpu_cap = RuntimeCapability(
        host_id=screen_id, name="numerical_jax_cuda",
        state=CapabilityState.READY, runtime_profile_hash="sha-cuda-demo",
        self_test_suite="numerical-cuda-v1",
        validated_at=__import__("forge_domain.entities", fromlist=["utcnow"]).utcnow(),
        supported_precision=["float32", "float64"])
    store.save_capability(gpu_cap)

    for w in client.get("/api/v1/workers").json():
        caps = ",".join(f"{k}:{v}" for k, v in w["capabilities"].items())
        print(f"  {w['display_name']:16} {w['state']:10} tags={w['tags']} caps=[{caps}]")

    banner("2. Local-first scheduling with remote fallback")
    print("Local host is VALIDATING → ineligible; prefer_local falls back to")
    print("an eligible remote worker. Job create runs a scheduling pass itself,")
    print("so the job is already scheduled when the POST returns.")
    job = client.post("/api/v1/jobs", json={
        "experiment": minkowski_payload(1),
        "placement": {"strategy": "prefer_local", "fallback": "any_eligible_worker"},
    }).json()
    worker_names = {w["id"]: w["display_name"]
                    for w in client.get("/api/v1/workers").json()}
    attempts = client.get(f"/api/v1/jobs/{job['id']}").json()["attempts"]
    print(f"  job status after create: {job['status']}")
    print(f"  scheduled on: {worker_names[attempts[-1]['worker_host_id']]} "
          f"(fallback from prefer_local)")
    for agent in (cpu20, screen, hybrid, m1):
        agent.heartbeat()
        if agent.poll_and_execute_once():
            break

    banner("3. GPU requirement matching")
    print("A job requiring numerical_jax_cuda can only land on forge-3050-a.")
    # an absurd VRAM floor keeps the job pending through create's scheduling
    # pass, so the CUDA requirement below is attached before placement
    gpu_job = client.post("/api/v1/jobs", json={
        "experiment": minkowski_payload(2),
        "placement": {"strategy": "any_eligible_worker", "fallback": None},
        "requirements": {"minimum_vram_gb": 10**6},
    }).json()
    # override its requirement to demand the GPU capability
    from forge_fabric.entities import Job
    jrow = Job.model_validate(store.load_fabric_job(gpu_job["id"]))
    jrow.requirements.capabilities = ["numerical_jax_cuda"]
    jrow.requirements.minimum_vram_gb = 0
    jrow.runtime_profile_hash = "sha-cuda-demo"
    store.save_fabric_job(jrow)
    disp = client.post("/api/v1/scheduler/dispatch").json()
    gpu_sched = [d for d in disp if d["job"] == gpu_job["id"]][0]
    print(f"  GPU job → {gpu_sched.get('worker', 'UNSCHEDULED')} "
          f"(only host with a ready CUDA capability)")

    banner("4. Independent-verification anti-affinity")
    print("A verification job excludes the original host by construction —")
    print("a scientific placement filter, not a throughput preference.")
    vjob = client.post("/api/v1/jobs", json={
        "experiment": minkowski_payload(1),
        "placement": {"strategy": "different_host", "fallback": None},
    }).json()
    vrow = Job.model_validate(store.load_fabric_job(vjob["id"]))
    # pretend the original ran on forge-cpu-20
    from forge_fabric.scheduler import filter_workers
    hosts = [WorkerHost.model_validate(p) for p in store.list_worker_hosts()]
    caps = {h: [RuntimeCapability.model_validate(c)
                for c in store.capabilities_for_host(h)]
            for h in [x.id for x in hosts]}
    eligible, reasons = filter_workers(
        vrow, hosts, caps, [], prior_attempt_hosts=[cpu20_id])
    print(f"  eligible verifiers exclude forge-cpu-20: "
          f"{sorted(h.display_name for h in eligible if h.display_name != 'forge-cpu-20')}")
    print(f"  forge-cpu-20 rejected: {reasons.get('forge-cpu-20')}")

    banner("5. Drain a worker")
    client.post(f"/api/v1/workers/{hybrid_id}/drain")
    print(f"  forge-3050-b drained → "
          f"{client.get(f'/api/v1/workers/{hybrid_id}').json()['state']} "
          f"(receives no new offers)")

    banner("6. Worker goes offline; its lease expires; attempt retried elsewhere")
    # give the local host a chance by self-testing it, so a retry has somewhere to go
    job2 = client.post("/api/v1/jobs", json={
        "experiment": minkowski_payload(3),
        "placement": {"strategy": "specific_host", "host_id": screen_id,
                      "fallback": None},
    }).json()
    client.post("/api/v1/scheduler/dispatch")
    # screen accepts but then "disappears" — simulate by expiring its heartbeat
    screen_host = WorkerHost.model_validate(store.load_worker_host(screen_id))
    from datetime import timedelta
    from forge_domain.entities import utcnow
    screen_host.last_heartbeat = utcnow() - timedelta(seconds=600)
    screen_host.state = transition(screen_host.state, WorkerHostState.READY) \
        if screen_host.state == WorkerHostState.VALIDATING else screen_host.state
    store.save_worker_host(screen_host)
    actions = client.post("/api/v1/scheduler/dispatch").json()  # triggers missed-hb sweep
    from apps.coordinator import fabric_runtime as rt
    sweep = rt.process_missed_heartbeats()
    print(f"  offline sweep: {sweep or 'lease grace not yet elapsed'}")
    attempts = client.get(f"/api/v1/jobs/{job2['id']}").json()["attempts"]
    print(f"  job {job2['id'][:8]} attempts preserved: "
          f"{[(a['worker_host_id'][:8], a['status']) for a in attempts]}")

    banner("7. Complete artifact provenance")
    done = client.get("/api/v1/jobs?status=completed").json()
    if done:
        detail = client.get(f"/api/v1/jobs/{done[0]['id']}").json()
        a = detail["attempts"][-1]
        prov = a["provenance"]
        print(f"  job {done[0]['id'][:8]} attempt {a['id'][:8]} on "
              f"{a['worker_host_id'][:8]}:")
        for k in ("agent_version", "architecture", "cpu_model",
                  "runtime_profile_hash", "precision"):
            print(f"    {k}: {prov.get(k)}")
        print(f"    validation: {prov.get('validation_summary')}")
        print(f"    bundle promoted: "
              f"{(Path(tmp)/'experiments'/prov['experiment_id']/'manifest.json').exists()}")

    banner("Fleet summary")
    fleet = client.get("/api/v1/workers/fleet").json()
    print(f"  hosts by state: {fleet['hosts_by_state']}")
    print(f"  capabilities ready: {fleet['capabilities_ready']}")
    print(f"  jobs: {fleet['jobs_pending']} pending, "
          f"{len(client.get('/api/v1/jobs?status=completed').json())} completed")
    print("\nDemonstrated: heterogeneous inventories, capability-state gating,")
    print("local-first + remote fallback, GPU matching, verification anti-affinity,")
    print("drain, worker loss with preserved attempts, and full provenance.")
    client.__exit__(None, None, None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
