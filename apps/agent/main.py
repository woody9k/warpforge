"""Warp Forge Worker Agent.

Outbound-only client of the coordinator's agent API: enroll → pick up
certificate → run self-tests → heartbeat → poll offers → execute leased
jobs in the pinned runtime → upload checksummed bundles.

The transport is injectable (httpx client or FastAPI TestClient) so the
identical agent code runs in production, the fleet demo, and the test
suite. Run standalone:

    python -m apps.agent.main --coordinator http://host:8000 \
        --enroll-token <token> --name forge-cpu-20 --state-dir ~/.forge-agent
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import logging
import os
import tempfile
import time
from pathlib import Path

from forge_fabric.entities import WorkerHostState
from forge_fabric.identity import generate_keypair, sign_request
from forge_fabric.resources import collect_inventory
from apps.agent.suites import AGENT_SUITES, JOB_EXECUTORS, plugin_report

log = logging.getLogger("forge.agent")
AGENT_VERSION = "0.3.0"


class AgentError(RuntimeError):
    pass


class AgentRevoked(AgentError):
    """The coordinator has revoked this worker's identity.

    Terminal, and provably so: ``WorkerHostState.REVOKED`` has no outgoing
    transitions in ``forge_fabric.statemachine``, so no amount of retrying can
    ever succeed. Distinguished from the *recoverable* 403 the same endpoint
    returns for a QUARANTINED host, which can transition back to VALIDATING
    and therefore should keep retrying.
    """


class WorkerAgent:
    def __init__(self, transport, state_dir: Path, display_name: str,
                 scratch_dir: Path | None = None):
        """transport: object with .request(method, url, content=..., headers=...)
        returning an httpx-compatible response (httpx.Client or TestClient)."""
        self.t = transport
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.display_name = display_name
        self.scratch = Path(scratch_dir or self.state_dir / "scratch")
        self.scratch.mkdir(parents=True, exist_ok=True)
        self.worker_id: str | None = None
        self.private_key_pem: str | None = None
        self.certificate_pem: str | None = None
        self.sequence = 0
        self._load_state()

    # ------------------------------------------------------------- identity

    def _load_state(self) -> None:
        p = self.state_dir / "agent-state.json"
        if p.exists():
            s = json.loads(p.read_text())
            self.worker_id = s.get("worker_id")
            self.certificate_pem = s.get("certificate_pem")
            self.sequence = s.get("sequence", 0)
        kp = self.state_dir / "agent.key"
        if kp.exists():
            self.private_key_pem = kp.read_text()

    def _save_state(self) -> None:
        (self.state_dir / "agent-state.json").write_text(json.dumps({
            "worker_id": self.worker_id,
            "certificate_pem": self.certificate_pem,
            "sequence": self.sequence,
        }))

    def _signed(self, method: str, path: str, body: bytes = b"") -> dict:
        if not (self.certificate_pem and self.private_key_pem and self.worker_id):
            raise AgentError("agent has no identity; enroll first")
        headers = sign_request(self.private_key_pem, method, path, body)
        headers["X-Forge-Worker-Id"] = self.worker_id
        headers["X-Forge-Cert"] = base64.b64encode(self.certificate_pem.encode()).decode()
        return headers

    def _call(self, method: str, path: str, payload=None):
        body = json.dumps(payload).encode() if payload is not None else b""
        headers = self._signed(method, path, body)
        headers["content-type"] = "application/json"
        resp = self.t.request(method, path, content=body, headers=headers)
        if resp.status_code >= 400:
            detail = f"{method} {path} → {resp.status_code}: {resp.text}"
            # The agent API answers 403 for both REVOKED and QUARANTINED with
            # "worker is {state.value}". Only the former is terminal, so match
            # on the state value itself rather than a hand-copied string —
            # test_agent_stops_on_revocation locks this coupling so a change to
            # the server's wording fails a test instead of silently turning a
            # terminal condition back into an infinite retry.
            if (resp.status_code == 403
                    and WorkerHostState.REVOKED.value in resp.text):
                raise AgentRevoked(detail)
            raise AgentError(detail)
        return resp.json()

    # ----------------------------------------------------------- enrollment

    def enroll(self, token: str) -> str:
        if self.worker_id:
            return self.worker_id
        if not self.private_key_pem:
            self.private_key_pem, public_pem = generate_keypair()
            (self.state_dir / "agent.key").write_text(self.private_key_pem)
            (self.state_dir / "agent.key").chmod(0o600)
            (self.state_dir / "agent.pub").write_text(public_pem)
        public_pem = (self.state_dir / "agent.pub").read_text()
        inv = collect_inventory(str(self.scratch))
        resp = self.t.request("POST", "/api/v1/agents/enroll", content=json.dumps({
            "token": token, "public_key_pem": public_pem,
            "display_name": self.display_name,
            "agent_version": AGENT_VERSION,
            "inventory_summary": {k: inv[k] for k in
                                  ("architecture", "operating_system", "hostname")},
        }).encode(), headers={"content-type": "application/json"})
        if resp.status_code != 201:
            raise AgentError(f"enrollment failed: {resp.status_code} {resp.text}")
        self.worker_id = resp.json()["worker_id"]
        self._save_state()
        return self.worker_id

    def fetch_certificate(self) -> bool:
        public_pem = (self.state_dir / "agent.pub").read_text()
        resp = self.t.request("POST", "/api/v1/agents/certificate",
                              content=json.dumps({
                                  "worker_id": self.worker_id,
                                  "public_key_pem": public_pem,
                              }).encode(),
                              headers={"content-type": "application/json"})
        if resp.status_code != 200:
            raise AgentError(f"certificate fetch failed: {resp.text}")
        data = resp.json()
        if data.get("pending"):
            return False
        self.certificate_pem = data["certificate_pem"]
        (self.state_dir / "ca.pem").write_text(data["ca_pem"])
        self._save_state()
        return True

    # ------------------------------------------------------------ lifecycle

    def push_inventory(self) -> None:
        """Report hardware *and* which plugins this host actually carries.

        Without the second half, "why was this job never placed?" is only
        answerable by SSH-ing to each host: capabilities show what a host
        proved, but not which plugin distribution it has, nor that one
        failed to import (backlog P-3).
        """
        inv = collect_inventory(str(self.scratch))
        inv["plugins"] = plugin_report()
        self._call("POST", "/api/v1/agents/inventory", inv)

    def run_selftests(self) -> dict[str, str]:
        results = {}
        for suite in AGENT_SUITES:
            if suite.runner is None:
                continue  # e.g. CUDA suite without GPU hardware
            evidence = suite.runner()
            out = self._call("POST",
                             f"/api/v1/agents/self-tests/{suite.capability}",
                             evidence)
            results[suite.capability] = out["state"]
        return results

    def heartbeat(self, lease_renewals: list[str] | None = None) -> dict:
        inv = collect_inventory(str(self.scratch))
        return self._call("POST", "/api/v1/agents/heartbeat", {
            "state": "ready", "agent_version": AGENT_VERSION,
            "resources": {
                "cpu_percent": inv["cpu"]["utilization_percent"],
                "memory_available_gb": inv["memory"]["available_gb"],
                "scratch_available_gb": inv["storage"]["available_gb"],
            },
            "lease_renewals": lease_renewals or [],
            "clock_skew_estimate_s": 0.0,
        })

    def emit_event(self, event_type: str, payload: dict,
                   attempt_id: str | None = None, category: str = "execution") -> None:
        self.sequence += 1
        self._save_state()
        self._call("POST", "/api/v1/agents/events", [{
            "event_type": event_type, "category": category,
            "attempt_id": attempt_id, "payload": payload,
            "sequence": self.sequence,
        }])

    # ------------------------------------------------------------ execution

    def poll_and_execute_once(self) -> dict | None:
        """Fetch offers; execute the first acceptable one. Returns a summary
        or None when idle."""
        offers = self._call("GET", "/api/v1/agents/offers")
        if not offers:
            return None
        offer = offers[0]
        lease = offer["lease"]
        job = offer["job"]

        # re-validate real local resources before accepting
        inv = collect_inventory(str(self.scratch))
        need = lease["resources"]
        if inv["memory"]["available_gb"] < need.get("memory_gb", 0):
            self._call("POST", f"/api/v1/agents/leases/{lease['id']}/reject", {
                "reason": "insufficient_current_memory",
                "requested_memory_gb": need.get("memory_gb"),
                "available_memory_gb": inv["memory"]["available_gb"],
            })
            return {"rejected": lease["id"]}

        self._call("POST", f"/api/v1/agents/leases/{lease['id']}/accept")
        attempt_id = lease["attempt_id"]
        try:
            return self._execute_attempt(attempt_id, job)
        except Exception as exc:  # fail loudly with evidence, never silently
            log.exception("attempt %s failed", attempt_id)
            self._call("POST", f"/api/v1/agents/attempts/{attempt_id}/status", {
                "status": "failed", "failure_category": "solver_failed",
                "failure_evidence": {"error": str(exc)},
            })
            return {"failed": attempt_id, "error": str(exc)}

    def _execute_attempt(self, attempt_id: str, job: dict) -> dict:
        self._call("POST", f"/api/v1/agents/attempts/{attempt_id}/status",
                   {"status": "running"})
        self.emit_event("job.progress", {"phase": "starting",
                                         "progress_fraction": 0.0}, attempt_id)

        # The pipeline that executes this job belongs to a plugin.  Which
        # one is decided by the job's *type*, resolved against whatever is
        # installed on this host — the agent used to import
        # forge_geometry.app.runner unconditionally, so every fabric job was
        # assumed to be a geometry experiment and no other domain's work
        # could run on the fleet at all (backlog P-3).
        job_type = job.get("job_type", "")
        executor = JOB_EXECUTORS.get(job_type)
        if executor is None:
            raise RuntimeError(
                f"this host cannot run a {job_type!r} job: no installed "
                f"plugin provides an executor for it. Installed job types: "
                f"{sorted(JOB_EXECUTORS) or 'none'}. Install the plugin "
                f"distribution that owns this job type on this host.")

        with tempfile.TemporaryDirectory(dir=self.scratch) as tmp:
            # EXPERIMENTS_DIR is where a domain pipeline writes its bundle;
            # scope it to this attempt so concurrent work cannot collide,
            # and restore it whatever happens.
            previous = os.environ.get("EXPERIMENTS_DIR")
            os.environ["EXPERIMENTS_DIR"] = tmp
            try:
                outcome = executor(job["payload"], tmp)
            finally:
                if previous is None:
                    os.environ.pop("EXPERIMENTS_DIR", None)
                else:
                    os.environ["EXPERIMENTS_DIR"] = previous
            self.emit_event("job.progress", {"phase": "uploading",
                                             "progress_fraction": 0.8}, attempt_id)
            self._call("POST", f"/api/v1/agents/attempts/{attempt_id}/status",
                       {"status": "uploading"})

            bundle_dir = Path(outcome.bundle_dir)
            if not bundle_dir.is_dir():
                raise RuntimeError(
                    f"{job_type!r} executor reported a bundle at "
                    f"{bundle_dir}, which does not exist")
            files = sorted(p for p in bundle_dir.rglob("*") if p.is_file())
            file_specs = []
            for p in files:
                data = p.read_bytes()
                # as_posix: on Windows, str(relative_to) yields backslashes,
                # which would break both the URL and the path allowlist
                file_specs.append({"path": p.relative_to(bundle_dir).as_posix(),
                                   "sha256": hashlib.sha256(data).hexdigest(),
                                   "bytes": len(data)})
            auth = self._call("POST", "/api/v1/agents/artifacts/authorize",
                              {"attempt_id": attempt_id, "files": file_specs})
            for p, spec in zip(files, file_specs):
                token = auth["upload_tokens"][spec["path"]]
                resp = self.t.request(
                    "PUT",
                    f"/api/v1/agents/artifacts/{attempt_id}/{spec['path']}?token={token}",
                    content=p.read_bytes())
                if resp.status_code >= 400:
                    raise AgentError(f"upload {spec['path']} failed: {resp.text}")

            inv = collect_inventory(str(self.scratch))
            # An attempt carries a provenance *snapshot*, not a pointer:
            # what the host was, plus whatever the domain reported about the
            # run. The domain's half is passed through, not interpreted —
            # solver versions and validation summaries mean different things
            # in different domains, and the coordinator re-verifies the
            # bundle regardless of what is claimed here.
            result = self._call(
                "POST", f"/api/v1/agents/attempts/{attempt_id}/status", {
                    "status": "completed",
                    "provenance": {
                        "experiment_id": outcome.entity_id,
                        "job_type": job_type,
                        "worker_host_id": self.worker_id,
                        "agent_version": AGENT_VERSION,
                        "architecture": inv["architecture"],
                        "cpu_model": inv["cpu"]["model"],
                        "runtime_profile_hash": job["runtime_profile_hash"],
                        "precision": "float64",
                        **outcome.provenance,
                    },
                    "peak_usage": {"memory_gb": None},
                })
        return {"attempt": attempt_id, "verified": result["status"] == "completed",
                "status": result["status"], "problems": result.get("problems", [])}


def _read_token_file(path: Path, wait_s: float) -> str:
    """Read an enrollment token from a file, optionally waiting for it.

    The compose local agent and its coordinator start together, and the
    coordinator writes the bootstrap token during its own startup — so the
    file legitimately does not exist yet for the first few seconds.
    """
    deadline = time.monotonic() + max(wait_s, 0.0)
    while True:
        if path.is_file():
            token = path.read_text().strip()
            if token:
                return token
        if time.monotonic() >= deadline:
            raise AgentError(f"no enrollment token at {path}")
        time.sleep(1.0)


def _wait_for_coordinator(transport, wait_s: float) -> bool:
    """Poll the coordinator's health endpoint until it answers.

    Without this an agent started beside its coordinator dies on the first
    connection refusal and, under a restart policy, thrashes.  The daemon
    loop already tolerates a coordinator that goes away later; this is the
    same tolerance at startup.
    """
    deadline = time.monotonic() + max(wait_s, 0.0)
    while True:
        try:
            if transport.request("GET", "/api/v1/health").status_code < 500:
                return True
        except Exception:                      # not listening yet
            pass
        if time.monotonic() >= deadline:
            return False
        log.info("waiting for the coordinator to answer…")
        time.sleep(2.0)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--coordinator", required=True)
    ap.add_argument("--enroll-token")
    ap.add_argument("--enroll-token-file",
                    help="read the enrollment token from a file instead of the "
                         "command line (how the compose local agent gets its "
                         "bootstrap token off the shared data volume)")
    ap.add_argument("--connect-retry-s", type=float, default=0.0,
                    help="keep retrying a coordinator that is not answering "
                         "yet, for this many seconds, before enrolling. 0 "
                         "means fail immediately (the installer's behavior: a "
                         "human is watching). Set it when the agent may start "
                         "before its coordinator does.")
    ap.add_argument("--name", default=None)
    ap.add_argument("--state-dir", default="~/.forge-agent")
    ap.add_argument("--scratch-dir", default=None,
                    help="local scratch for job execution (default: <state-dir>/scratch)")
    ap.add_argument("--poll-interval", type=float, default=5.0)
    ap.add_argument("--setup-only", action="store_true",
                    help="enroll, wait for approval, fetch certificate, push "
                         "inventory, run self-tests, then exit (installer mode)")
    ap.add_argument("--approval-timeout", type=float, default=900.0,
                    help="seconds to wait for administrator approval in setup mode")
    args = ap.parse_args()

    import httpx
    logging.basicConfig(level=logging.INFO)
    transport = httpx.Client(base_url=args.coordinator, timeout=120)
    agent = WorkerAgent(transport, Path(args.state_dir).expanduser(),
                        args.name or collect_inventory()["hostname"],
                        scratch_dir=Path(args.scratch_dir).expanduser()
                        if args.scratch_dir else None)

    token = args.enroll_token
    if args.enroll_token_file and not token:
        token = _read_token_file(Path(args.enroll_token_file),
                                 args.connect_retry_s)

    if args.connect_retry_s and not _wait_for_coordinator(
            transport, args.connect_retry_s):
        print(f"coordinator at {args.coordinator} did not answer within "
              f"{args.connect_retry_s:.0f}s")
        return 6

    if token and not agent.worker_id:
        agent.enroll(token)
        print(f"enrolled as {agent.worker_id}")
        print("→ approve this host in the Warp Forge UI (Workers view) or:")
        print(f"  curl -sX POST {args.coordinator}/api/v1/workers/{agent.worker_id}/approve"
              " -H 'content-type: application/json' -d '{}'")
    deadline = time.monotonic() + args.approval_timeout
    while not agent.certificate_pem:
        if agent.fetch_certificate():
            print("certificate received")
            break
        if args.setup_only and time.monotonic() > deadline:
            print("timed out waiting for approval; run setup again after approving")
            return 4
        print("  waiting for administrator approval…")
        time.sleep(args.poll_interval)
    agent.push_inventory()
    states = agent.run_selftests()
    print("self-tests:", states)
    if args.setup_only:
        ready = [c for c, s in states.items() if s == "ready"]
        print(f"worker {agent.worker_id} has {len(ready)} ready capabilit"
              f"{'y' if len(ready) == 1 else 'ies'}: {', '.join(ready) or 'none'}")
        return 0 if ready else 5
    run_daemon(agent, args.poll_interval)


def run_daemon(agent: "WorkerAgent", poll_interval: float) -> None:
    """Persistent heartbeat + poll loop. Never exits on its own.

    A transient failure here -- the coordinator restarting for a routine
    redeploy, a momentary network blip -- must not kill the whole daemon.
    That defeated the entire point of registering it as a Scheduled Task:
    observed live on 2026-07-26, a ~90s coordinator rebuild silently killed
    two already-enrolled Windows agents (heartbeat() propagated an unhandled
    connection error straight out of this loop), and neither came back
    without a human re-running the start script. Log and keep trying at the
    normal cadence instead; the coordinator's own missed-heartbeat logic
    (apps/coordinator/fabric_runtime.py) is what marks a host that stays down
    as suspect -- this loop's job is only to make sure a host that comes back
    is heartbeating again, not to decide whether it's still alive.
    """
    while True:
        try:
            agent.heartbeat()
            result = agent.poll_and_execute_once()
            if result:
                print("job result:", result)
        except AgentRevoked as exc:
            # Terminal, unlike everything below: retrying can never succeed,
            # and a decommissioned host must stop calling home rather than
            # hammer the coordinator forever. Returning (rather than raising)
            # exits 0, which matters -- the systemd unit is Restart=on-failure,
            # so a non-zero exit would relaunch this every RestartSec and
            # recreate the loop we are escaping.
            log.error("coordinator has revoked this worker; stopping: %s", exc)
            return
        except Exception as exc:  # noqa: BLE001 -- see docstring
            log.warning("agent loop iteration failed, will retry: %s", exc)
        time.sleep(poll_interval)


if __name__ == "__main__":
    raise SystemExit(main())
