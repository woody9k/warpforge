"""Worker Fabric integration + security tests over the HTTP API.

Covers the §35 vertical slice (enroll → approve → self-test → dispatch →
execute → verify) plus the §33 security scenarios: token reuse, forged
identity, foreign lease/artifact access, replay, self-approval, and
worker-side result self-validation being impossible.
"""

import base64
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_EAGER", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/forge-test.db")
    monkeypatch.setenv("EXPERIMENTS_DIR", str(tmp_path / "experiments"))
    monkeypatch.setenv("FORGE_DATA_DIR", str(tmp_path / "data"))
    for mod in [m for m in list(sys.modules) if m.startswith("apps.")]:
        del sys.modules[mod]
    from fastapi.testclient import TestClient
    from apps.api.main import app
    from apps.agent.main import WorkerAgent
    with TestClient(app) as client:
        yield client, WorkerAgent, tmp_path


def enroll_ready_worker(client, WorkerAgent, tmp_path, name="forge-cpu-20"):
    tok = client.post("/api/v1/workers/enrollment-tokens", json={}).json()
    agent = WorkerAgent(client, tmp_path / f"agent-{name}", name)
    wid = agent.enroll(tok["token"])
    client.post(f"/api/v1/workers/{wid}/approve", json={})
    assert agent.fetch_certificate()
    agent.push_inventory()
    states = agent.run_selftests()
    assert set(states.values()) == {"ready"}
    return agent, wid


def minkowski_payload():
    from forge_domain.entities import Experiment, ExperimentStatus, GridSpec
    return Experiment(
        metric_name="minkowski", metric_version="1.0.0",
        grid=GridSpec(bounds={"x": (-1, 1)}, resolution={"x": 8},
                      slice_values={"t": 0, "y": 0, "z": 0}),
        status=ExperimentStatus.QUEUED,
    ).model_dump(mode="json")


# ------------------------------------------------------------ vertical slice

def test_fresh_stack_has_zero_schedulable_fabric_capacity(env):
    """Confirmed live on 2026-07-26 (F-14, limitations #28): a coordinator
    started with nothing but the compose default — no external agent
    enrolled — can never schedule a Worker Fabric job. register_local_host()
    self-registers the coordinator as a host, but nothing ever runs its
    self-tests: apply_selftest_evidence is only reachable from the
    remote-agent HTTP endpoint, and no process plays that role for the
    coordinator's own host. It sits at `validating` forever.

    /api/v1/experiments is unaffected by this — it always dispatches through
    the separate Celery queue regardless of Fabric fleet state — but
    POST /api/v1/jobs (the Fabric-native submission path) has nowhere to
    land. This locks the current, undesirable-but-real behavior in place so
    a fix doesn't silently regress or silently never happen unnoticed.
    """
    client, _WorkerAgent, _tmp_path = env

    local = client.get("/api/v1/workers").json()[0]
    assert "coordinator_host" in local["tags"]
    assert local["state"] == "validating"

    job = client.post("/api/v1/jobs", json={"experiment": minkowski_payload()}).json()
    dispatched = client.post("/api/v1/scheduler/dispatch").json()

    # Assert the substance, not the exact response shape: that this job was
    # refused, and that *every* reason given is the local host being stuck at
    # `validating`. Pinning the whole dict would also pin the default
    # placement policy's `fallback:` entry and any future diagnostic field,
    # breaking this test for reasons that have nothing to do with F-14.
    [result] = [r for r in dispatched if r["job"] == job["id"]]
    assert result["scheduled"] is False
    assert set(result["reasons"].values()) == {"host state validating"}
    assert local["display_name"] in result["reasons"]
    assert client.get(f"/api/v1/jobs/{job['id']}").json()["status"] == "pending"


def test_vertical_slice_remote_execution(env):
    client, WorkerAgent, tmp_path = env
    local = client.get("/api/v1/workers").json()[0]
    assert "coordinator_host" in local["tags"]
    assert local["state"] == "validating"  # not schedulable without self-tests
    assert local["hostname"] not in ("", "—", None)  # real hostname surfaced

    agent, wid = enroll_ready_worker(client, WorkerAgent, tmp_path)
    job = client.post("/api/v1/jobs", json={
        "experiment": minkowski_payload(),
        "placement": {"strategy": "prefer_local"},
    }).json()
    # Create runs a scheduling pass immediately — no separate dispatch needed.
    assert job["status"] == "scheduled"
    detail = client.get(f"/api/v1/jobs/{job['id']}").json()
    assert detail["attempts"] and detail["attempts"][0]["worker_host_id"] == wid

    agent.heartbeat()
    result = agent.poll_and_execute_once()
    assert result["verified"] is True

    detail = client.get(f"/api/v1/jobs/{job['id']}").json()
    assert detail["status"] == "completed"
    attempt = detail["attempts"][0]
    assert attempt["status"] == "completed"
    prov = attempt["provenance"]
    assert prov["agent_version"] and prov["runtime_profile_hash"]
    assert prov["validation_summary"]["failed"] == 0
    # bundle promoted into the experiment store, checksums verified upstream
    assert (tmp_path / "experiments" / prov["experiment_id"] / "manifest.json").exists()


def test_create_job_stays_pending_without_ready_worker(env):
    """Auto-dispatch on create must not invent capacity — F-14 still holds."""
    client, _WorkerAgent, _tmp_path = env
    job = client.post("/api/v1/jobs", json={
        "experiment": minkowski_payload(),
        "placement": {"strategy": "prefer_local"},
    }).json()
    assert job["status"] == "pending"


def test_heartbeat_recovers_offline_host(env):
    """A host calling home after being marked offline must become ready.

    Observed live 2026-07-27: process_missed_heartbeats pushed a working
    agent to offline (silence during job execution); subsequent heartbeats
    only healed SUSPECT→READY, so OFFLINE hosts with live heartbeats stayed
    unschedulable forever — and self-tests on restart only promoted
    VALIDATING→READY, never OFFLINE.
    """
    client, WorkerAgent, tmp_path = env
    agent, wid = enroll_ready_worker(client, WorkerAgent, tmp_path)
    from apps.coordinator import store
    from forge_fabric.entities import WorkerHost, WorkerHostState
    from forge_fabric.statemachine import transition

    host = WorkerHost.model_validate(store.load_worker_host(wid))
    host.state = transition(host.state, WorkerHostState.SUSPECT)
    host.state = transition(host.state, WorkerHostState.OFFLINE)
    store.save_worker_host(host)
    assert client.get(f"/api/v1/workers/{wid}").json()["state"] == "offline"

    agent.heartbeat()
    assert client.get(f"/api/v1/workers/{wid}").json()["state"] == "ready"

    # And a pending job created now must land on it without a manual sweep.
    job = client.post("/api/v1/jobs", json={
        "experiment": minkowski_payload(),
        "placement": {"strategy": "specific_host", "host_id": wid,
                      "fallback": None},
    }).json()
    assert job["status"] == "scheduled"


def test_selftest_recovers_offline_host(env):
    """Agent restart re-runs self-tests; that path must also leave OFFLINE."""
    client, WorkerAgent, tmp_path = env
    agent, wid = enroll_ready_worker(client, WorkerAgent, tmp_path)
    from apps.coordinator import store
    from forge_fabric.entities import WorkerHost, WorkerHostState
    from forge_fabric.statemachine import transition

    host = WorkerHost.model_validate(store.load_worker_host(wid))
    host.state = transition(host.state, WorkerHostState.SUSPECT)
    host.state = transition(host.state, WorkerHostState.OFFLINE)
    store.save_worker_host(host)

    states = agent.run_selftests()
    assert set(states.values()) == {"ready"}
    assert client.get(f"/api/v1/workers/{wid}").json()["state"] == "ready"


def test_missed_heartbeat_skips_hosts_with_active_leases(env):
    """Silence during an active lease is work in progress, not a dead host."""
    client, WorkerAgent, tmp_path = env
    agent, wid = enroll_ready_worker(client, WorkerAgent, tmp_path)
    job = client.post("/api/v1/jobs", json={
        "experiment": minkowski_payload(),
        "placement": {"strategy": "specific_host", "host_id": wid,
                      "fallback": None},
    }).json()
    assert job["status"] == "scheduled"
    agent.heartbeat()
    # Accept without completing — lease stays active.
    offers = agent._call("GET", "/api/v1/agents/offers")
    assert offers
    lease_id = offers[0]["lease"]["id"]
    agent._call("POST", f"/api/v1/agents/leases/{lease_id}/accept", {})

    from apps.coordinator import fabric_runtime as rt, store
    from datetime import timedelta
    from forge_domain.entities import utcnow
    from forge_fabric.entities import WorkerHost

    # Pretend the last heartbeat was long ago (would demote without the skip).
    host = WorkerHost.model_validate(store.load_worker_host(wid))
    host.last_heartbeat = utcnow() - timedelta(seconds=600)
    store.save_worker_host(host)

    actions = rt.process_missed_heartbeats()
    # Host must still be ready — not suspect/offline — and lease still active.
    assert client.get(f"/api/v1/workers/{wid}").json()["state"] == "ready"
    assert not any("suspect" in a or "offline" in a for a in actions)
    leases = store.open_leases(wid)
    assert any(l["status"] == "active" for l in leases)


def test_worker_lifecycle_actions(env):
    client, WorkerAgent, tmp_path = env
    agent, wid = enroll_ready_worker(client, WorkerAgent, tmp_path)
    assert client.post(f"/api/v1/workers/{wid}/drain").json()["state"] == "draining"
    assert client.post(f"/api/v1/workers/{wid}/pause").json()["state"] == "paused"
    assert client.post(f"/api/v1/workers/{wid}/resume").json()["state"] == "ready"
    assert client.post(f"/api/v1/workers/{wid}/quarantine",
                       json={"reason": "checksum anomaly"}).json()["state"] == "quarantined"
    # quarantined workers cannot even authenticate
    headers = agent._signed("POST", "/api/v1/agents/heartbeat", b"{}")
    headers["content-type"] = "application/json"
    r = client.request("POST", "/api/v1/agents/heartbeat",
                       content=b"{}", headers=headers)
    assert r.status_code == 403


def test_no_eligible_worker_is_explicit(env):
    client, WorkerAgent, tmp_path = env
    job = client.post("/api/v1/jobs", json={
        "experiment": minkowski_payload(),
        "placement": {"strategy": "prefer_local"},
    }).json()
    out = client.post("/api/v1/scheduler/dispatch").json()
    assert out[0]["scheduled"] is False
    assert "validating" in json.dumps(out[0]["reasons"])  # local host not ready


# ---------------------------------------------------------------- security

def test_enrollment_token_reuse_rejected(env):
    client, WorkerAgent, tmp_path = env
    tok = client.post("/api/v1/workers/enrollment-tokens", json={}).json()
    a1 = WorkerAgent(client, tmp_path / "a1", "host-1")
    a1.enroll(tok["token"])
    a2 = WorkerAgent(client, tmp_path / "a2", "host-2")
    with pytest.raises(Exception, match="already used"):
        a2.enroll(tok["token"])


def test_revoked_token_rejected(env):
    client, WorkerAgent, tmp_path = env
    tok = client.post("/api/v1/workers/enrollment-tokens", json={}).json()
    client.delete(f"/api/v1/workers/enrollment-tokens/{tok['id']}")
    a = WorkerAgent(client, tmp_path / "a", "host")
    with pytest.raises(Exception, match="revoked"):
        a.enroll(tok["token"])


def test_certificate_not_issued_before_approval_or_twice(env):
    client, WorkerAgent, tmp_path = env
    tok = client.post("/api/v1/workers/enrollment-tokens", json={}).json()
    a = WorkerAgent(client, tmp_path / "a", "host")
    wid = a.enroll(tok["token"])
    assert a.fetch_certificate() is False           # pending approval
    client.post(f"/api/v1/workers/{wid}/approve", json={})
    assert a.fetch_certificate() is True
    with pytest.raises(Exception, match="already issued"):
        a.fetch_certificate()                        # re-issue refused


def test_forged_identity_rejected(env):
    client, WorkerAgent, tmp_path = env
    agent, wid = enroll_ready_worker(client, WorkerAgent, tmp_path)
    from forge_fabric.identity import generate_keypair, sign_request
    fake_priv, _ = generate_keypair()
    body = b"{}"
    headers = sign_request(fake_priv, "POST", "/api/v1/agents/heartbeat", body)
    headers["X-Forge-Worker-Id"] = wid
    headers["X-Forge-Cert"] = base64.b64encode(
        agent.certificate_pem.encode()).decode()
    headers["content-type"] = "application/json"
    r = client.request("POST", "/api/v1/agents/heartbeat", content=body,
                       headers=headers)
    assert r.status_code == 401
    assert "signature" in r.json()["detail"]


def test_replayed_request_rejected(env):
    client, WorkerAgent, tmp_path = env
    agent, wid = enroll_ready_worker(client, WorkerAgent, tmp_path)
    body = b"{}"
    headers = agent._signed("POST", "/api/v1/agents/heartbeat", body)
    headers["content-type"] = "application/json"
    first = client.request("POST", "/api/v1/agents/heartbeat", content=body,
                           headers=headers)
    assert first.status_code == 200
    replay = client.request("POST", "/api/v1/agents/heartbeat", content=body,
                            headers=headers)
    assert replay.status_code == 401
    assert "replay" in replay.json()["detail"]


def test_worker_cannot_touch_foreign_lease_or_artifacts(env):
    client, WorkerAgent, tmp_path = env
    agent_a, wid_a = enroll_ready_worker(client, WorkerAgent, tmp_path, "host-a")
    agent_b, wid_b = enroll_ready_worker(client, WorkerAgent, tmp_path, "host-b")
    client.post("/api/v1/jobs", json={
        "experiment": minkowski_payload(),
        "placement": {"strategy": "specific_host", "host_id": wid_a,
                      "fallback": None},
    })
    client.post("/api/v1/scheduler/dispatch")
    offers = agent_a._call("GET", "/api/v1/agents/offers")
    lease_id = offers[0]["lease"]["id"]
    attempt_id = offers[0]["lease"]["attempt_id"]
    with pytest.raises(Exception, match="another worker"):
        agent_b._call("POST", f"/api/v1/agents/leases/{lease_id}/accept")
    with pytest.raises(Exception, match="not found for this worker"):
        agent_b._call("POST", "/api/v1/agents/artifacts/authorize",
                      {"attempt_id": attempt_id,
                       "files": [{"path": "manifest.json", "sha256": "0" * 64,
                                  "bytes": 1}]})


def test_artifact_path_traversal_rejected(env):
    client, WorkerAgent, tmp_path = env
    agent, wid = enroll_ready_worker(client, WorkerAgent, tmp_path)
    client.post("/api/v1/jobs", json={
        "experiment": minkowski_payload(),
        "placement": {"strategy": "any_eligible_worker"},
    })
    client.post("/api/v1/scheduler/dispatch")
    offers = agent._call("GET", "/api/v1/agents/offers")
    attempt_id = offers[0]["lease"]["attempt_id"]
    with pytest.raises(Exception, match="illegal artifact path"):
        agent._call("POST", "/api/v1/agents/artifacts/authorize",
                    {"attempt_id": attempt_id,
                     "files": [{"path": "../../../etc/cron.d/evil",
                                "sha256": "0" * 64, "bytes": 1}]})


def test_worker_cannot_self_validate_bad_result(env):
    """An agent claiming completion without a verifiable bundle must land in
    quarantined_artifacts — worker-reported success is never trusted."""
    client, WorkerAgent, tmp_path = env
    agent, wid = enroll_ready_worker(client, WorkerAgent, tmp_path)
    client.post("/api/v1/jobs", json={
        "experiment": minkowski_payload(),
        "placement": {"strategy": "any_eligible_worker"},
        "requirements": {},
    })
    client.post("/api/v1/scheduler/dispatch")
    offers = agent._call("GET", "/api/v1/agents/offers")
    lease_id = offers[0]["lease"]["id"]
    attempt_id = offers[0]["lease"]["attempt_id"]
    agent._call("POST", f"/api/v1/agents/leases/{lease_id}/accept")
    agent._call("POST", f"/api/v1/agents/attempts/{attempt_id}/status",
                {"status": "running"})
    agent._call("POST", f"/api/v1/agents/attempts/{attempt_id}/status",
                {"status": "uploading"})
    out = agent._call("POST", f"/api/v1/agents/attempts/{attempt_id}/status",
                      {"status": "completed", "provenance": {}})
    assert out["status"] == "quarantined_artifacts"
    assert "manifest missing" in json.dumps(out["problems"])


def test_worker_cannot_approve_itself(env):
    """Approval lives on the admin router; nothing certificate-signed can
    reach it as an agent capability — verified by the agent surface itself
    having no approve route."""
    client, WorkerAgent, tmp_path = env
    tok = client.post("/api/v1/workers/enrollment-tokens", json={}).json()
    a = WorkerAgent(client, tmp_path / "a", "host")
    wid = a.enroll(tok["token"])
    r = client.request("POST", f"/api/v1/agents/workers/{wid}/approve",
                       content=b"{}")
    assert r.status_code in (404, 405)  # no such agent-side route exists
    assert client.get(f"/api/v1/workers/{wid}").json()["state"] == "pending_approval"


def test_event_sequence_replay_dropped(env):
    client, WorkerAgent, tmp_path = env
    agent, wid = enroll_ready_worker(client, WorkerAgent, tmp_path)
    agent.emit_event("test", {"n": 1})
    seq = agent.sequence
    # re-send the same sequence number manually
    out = agent._call("POST", "/api/v1/agents/events", [
        {"event_type": "test", "category": "execution", "payload": {"n": 1},
         "sequence": seq}])
    assert out["accepted"] == 0


# ------------------------------------------------- deleting worker records

def test_deleting_a_host_that_ran_jobs_keeps_the_provenance(env):
    """Having executed jobs must NOT block deletion — and must not lose data.

    An earlier version of this endpoint refused, reasoning that the
    experiment -> attempt -> host chain would be orphaned. That was wrong, and
    this test pins down why: each attempt stores a *snapshot* of its execution
    environment rather than a pointer to be dereferenced later, results are
    pushed to the coordinator and re-verified there before the attempt can
    complete, and nothing joins an attempt back to the host row to interpret
    it. Deleting the host costs its inventory and event history — operational
    detail — not evidence.
    """
    from apps.coordinator import store
    client, WorkerAgent, tmp_path = env
    agent, wid = enroll_ready_worker(client, WorkerAgent, tmp_path)

    job = client.post("/api/v1/jobs", json={"experiment": minkowski_payload()}).json()
    client.post("/api/v1/scheduler/dispatch")
    agent.heartbeat()
    agent.poll_and_execute_once()

    before = client.get(f"/api/v1/jobs/{job['id']}").json()["attempts"]
    assert before and before[0]["provenance"]["validation_summary"]["failed"] == 0

    client.post(f"/api/v1/workers/{wid}/revoke", json={})
    r = client.delete(f"/api/v1/workers/{wid}")
    assert r.status_code == 200
    assert r.json()["attempts_retained"] == len(before)  # reported, not refused
    assert client.get(f"/api/v1/workers/{wid}").status_code == 404

    # the attempt, its provenance snapshot and the promoted bundle all survive
    after = client.get(f"/api/v1/jobs/{job['id']}").json()["attempts"]
    assert after == before
    prov = after[0]["provenance"]
    assert prov["agent_version"] and prov["runtime_profile_hash"]
    assert prov["architecture"] and prov["solver_versions"]
    assert prov["validation_summary"]["failed"] == 0
    assert (tmp_path / "experiments" / prov["experiment_id"]
            / "manifest.json").exists()
    assert store.attempts_for_host(wid), "attempts are not the host's to delete"


def test_worker_deletion_requires_taking_the_host_out_of_service(env):
    """Deletion must not yank a serving host out from under the scheduler."""
    from apps.coordinator import store
    client, WorkerAgent, tmp_path = env
    _agent, wid = enroll_ready_worker(client, WorkerAgent, tmp_path)

    r = client.delete(f"/api/v1/workers/{wid}")
    assert r.status_code == 409
    assert "still serving" in r.json()["detail"]

    client.post(f"/api/v1/workers/{wid}/revoke", json={})
    r = client.delete(f"/api/v1/workers/{wid}")
    assert r.status_code == 200
    assert client.get(f"/api/v1/workers/{wid}").status_code == 404
    # the rows it owned go with it; nothing an experiment references does
    assert store.capabilities_for_host(wid) == []
    assert store.events_for_host(wid) == []


def test_prune_clears_revoked_hosts_and_reports_what_it_skipped(env):
    """Bulk cleanup defaults to revoked hosts and explains every exclusion."""
    from apps.coordinator import store
    client, WorkerAgent, tmp_path = env
    _live, live_id = enroll_ready_worker(client, WorkerAgent, tmp_path, name="live")

    _dead, dead_id = enroll_ready_worker(client, WorkerAgent, tmp_path, name="dead")
    client.post(f"/api/v1/workers/{dead_id}/revoke", json={})

    worked, worked_id = enroll_ready_worker(client, WorkerAgent, tmp_path, name="worked")
    # pin the job to this host: with several ready workers the scheduler is
    # free to pick any of them, and the attempt has to land here specifically
    client.post("/api/v1/jobs", json={
        "experiment": minkowski_payload(),
        "placement": {"strategy": "specific_host", "host_id": worked_id,
                      "fallback": None},
    })
    client.post("/api/v1/scheduler/dispatch")
    worked.heartbeat()
    worked.poll_and_execute_once()
    assert store.attempts_for_host(worked_id), "job must have landed on this host"
    client.post(f"/api/v1/workers/{worked_id}/revoke", json={})

    out = client.post("/api/v1/workers/prune", json={}).json()

    # both revoked hosts go, including the one that ran a job; the serving
    # host is excluded by state before any per-host check runs
    assert sorted(d["id"] for d in out["deleted"]) == sorted([dead_id, worked_id])
    assert {d["id"]: d["attempts_retained"] for d in out["deleted"]}[worked_id] == 1
    skipped = {s["id"]: s["reason"] for s in out["skipped"]}
    assert "not selected" in skipped[live_id]

    assert client.get(f"/api/v1/workers/{dead_id}").status_code == 404
    assert client.get(f"/api/v1/workers/{worked_id}").status_code == 404
    assert client.get(f"/api/v1/workers/{live_id}").status_code == 200
