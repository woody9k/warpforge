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


def job_payload():
    """A job body the fabric treats as opaque.

    Fabric schedules, leases, verifies and audits work; what the work *is*
    belongs to whichever plugin contributed the task.  These tests therefore
    use a synthetic payload rather than a geometry experiment — the platform
    no longer contains one, and fabric never needed to know.
    """
    from forge_domain.entities import new_id

    return {"id": new_id(), "kind": "widget_assembly_run",
            "parameters": {"label": "sample"}}


# ------------------------------------------------------------ vertical slice

def test_a_fresh_stack_has_no_hosts_at_all(env):
    """F-14, fixed: a coordinator with no agent enrolled has *no* fleet.

    It used to have one — itself, self-enrolled by ``register_local_host()``
    with a self-issued certificate and stuck at ``validating`` forever,
    because nothing ever ran its self-tests (confirmed live 2026-07-26).
    A host that looks half-ready and never becomes ready is worse than no
    host: it answers "why can't this stack run a job?" with a lie.

    Now the coordinator mints a bootstrap enrollment token instead and a real
    agent enrols the host over the ordinary API. Until that happens the fleet
    is honestly empty. ``/api/v1/experiments`` is unaffected either way — it
    always dispatches through the separate Celery queue.
    """
    client, _WorkerAgent, _tmp_path = env

    assert client.get("/api/v1/workers").json() == []

    job = client.post("/api/v1/jobs", json={"experiment": job_payload()}).json()
    dispatched = client.post("/api/v1/scheduler/dispatch").json()

    # Refused, and refused for the honest reason: there is nobody to ask.
    [result] = [r for r in dispatched if r["job"] == job["id"]]
    assert result["scheduled"] is False
    assert client.get(f"/api/v1/jobs/{job['id']}").json()["status"] == "pending"


def test_the_bootstrap_token_enrols_a_local_agent_end_to_end(env, monkeypatch):
    """The replacement path, whole: the coordinator writes a single-use token
    into its data directory, an agent that can read it enrols over the
    ordinary API, a human approves, self-tests run, and a job lands.

    Every step is one that every remote host takes. Nothing here is
    coordinator-specific except who reads the token off the shared volume.
    """
    from pathlib import Path as _Path

    client, WorkerAgent, tmp_path = env
    from apps.coordinator import fabric_runtime

    monkeypatch.setenv("FORGE_BOOTSTRAP_ENROLLMENT_TOKEN", "1")
    path = fabric_runtime.ensure_bootstrap_enrollment_token()
    assert path and _Path(path).is_file()
    # idempotent: a restart must not mint a second token
    assert fabric_runtime.ensure_bootstrap_enrollment_token() == path
    token = _Path(path).read_text().strip()

    agent = WorkerAgent(client, tmp_path / "local-agent", "forge-local")
    worker_id = agent.enroll(token)
    # a human still approves what joins the fleet — including this one
    assert client.get("/api/v1/workers").json()[0]["state"] == "pending_approval"
    client.post(f"/api/v1/workers/{worker_id}/approve", json={})
    assert agent.fetch_certificate()
    agent.push_inventory()
    assert set(agent.run_selftests().values()) == {"ready"}

    # With capacity present, create-time auto-dispatch places it immediately.
    job = client.post("/api/v1/jobs", json={"experiment": job_payload()}).json()
    assert job["status"] != "pending", job


def test_the_bootstrap_token_is_opt_in(env, monkeypatch):
    """No deployment starts handing out enrollment tokens because it
    upgraded: the token exists only where an operator asked for it."""
    from apps.coordinator import fabric_runtime

    monkeypatch.delenv("FORGE_BOOTSTRAP_ENROLLMENT_TOKEN", raising=False)
    assert fabric_runtime.ensure_bootstrap_enrollment_token() is None


def test_create_job_stays_pending_without_ready_worker(env):
    """Auto-dispatch on create must not invent capacity — F-14 still holds."""
    client, _WorkerAgent, _tmp_path = env
    job = client.post("/api/v1/jobs", json={
        "experiment": job_payload(),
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
        "experiment": job_payload(),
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
        "experiment": job_payload(),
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
        "experiment": job_payload(),
        "placement": {"strategy": "prefer_local"},
    }).json()
    out = client.post("/api/v1/scheduler/dispatch").json()
    assert out[0]["scheduled"] is False
    # Refused because the fleet is empty — not because of a phantom host.
    assert not out[0]["reasons"] or "no " in json.dumps(out[0]["reasons"])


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
        "experiment": job_payload(),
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
        "experiment": job_payload(),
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
        "experiment": job_payload(),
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
        "experiment": job_payload(),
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
