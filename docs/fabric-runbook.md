# Worker Fabric operational runbook

Operational procedures for a small-lab Warp Forge fleet. Assumes the
single-host or small-lab deployment profile (docs/worker-fabric-design.md
§14, ARCHITECTURE §12).

## Enrolling a worker

1. On the coordinator (admin): generate a one-time token.
   ```bash
   curl -sX POST http://coordinator:8000/api/v1/workers/enrollment-tokens \
     -H 'content-type: application/json' -d '{"ttl_s": 3600}'
   ```
   The `token` is shown **once**; it is stored only as a sha256 hash.
2. On the new host: install the agent package and its dependencies, then
   start it pointed at the coordinator with the token.
   ```bash
   python -m apps.agent.main --coordinator https://coordinator:8000 \
     --enroll-token <token> --name forge-cpu-20 --state-dir ~/.forge-agent
   ```
   The agent generates its own Ed25519 keypair (private key never leaves the
   host), enrolls, and waits in `pending_approval`.
3. Verify the fingerprint out-of-band, then approve:
   ```bash
   curl -sX POST http://coordinator:8000/api/v1/workers/<id>/approve \
     -H 'content-type: application/json' -d '{"note": "lab bench 3"}'
   ```
4. The agent picks up its certificate, pushes inventory, runs self-tests,
   and becomes `ready` once a capability passes. The enrollment token is now
   permanently consumed.

## Capability self-tests

A capability is never schedulable on detection alone. The agent runs its
suite (`symbolic-cpu-v1`, `numerical-cpu-v1`, …) and submits evidence; the
coordinator re-checks assertions and residuals before flipping the
capability to `ready`. Re-run on demand:
`POST /api/v1/workers/<id>/validate` (F-6) or restart the agent.
Validation carries a TTL — expired capabilities are filtered out of
scheduling until re-validated.

## Day-to-day management

| goal | action |
|---|---|
| stop sending new work, finish current | `POST /workers/{id}/drain` |
| temporarily hold | `POST /workers/{id}/pause` → `/resume` |
| suspected compromise / bad results | `POST /workers/{id}/quarantine` (blocks auth immediately) |
| retire a host | `POST /workers/{id}/revoke` (terminal; certificate rejected henceforth) |
| force a scheduling pass | `POST /scheduler/dispatch` (also runs on interval) |
| inspect a worker | `GET /workers/{id}` (inventory, capabilities, leases, events) |
| trace a job | `GET /jobs/{id}` (full attempt tree) |

## Worker loss

Missed heartbeats (3 × 15 s) move a host to `suspect` (no new offers). After
the grace period its active leases expire, the attempt is recorded
`lease_expired` (never overwritten), partial artifacts are quarantined, and
the job is retried on a different host per its retry policy. A returning host
must re-heartbeat and re-validate expired capabilities before it is
schedulable again. Agent restart is idempotent — it reloads its identity and
reconciles active leases with the coordinator.

## Certificate authority

The fabric CA root key lives at `$FORGE_DATA_DIR/fabric-ca.key` (mode 0600).
Back it up with the same care as the database. Rotation (planned procedure):
issue a new root, cross-sign, re-issue worker certificates on next renewal,
retire the old root after all certificates roll over. For a home lab the
single-file root is an accepted risk (design risk #6); an HSM/offline root is
out of scope.

## Clock discipline

Request signatures and leases depend on a ±120 s clock window. Run NTP on
every host. Persistent `clock_skew_estimate_s` warnings in heartbeats
indicate drift; large skew will cause `timestamp outside window` auth
failures.

## Deployment profiles

* **Single-host**: API + coordinator + DB + Redis + local agent + local
  worker instances (the default `docker compose up`). The local worker still
  self-tests before it is schedulable.
* **Small lab**: coordinator host + enrolled workers over the outbound-only
  agent API. Put a reverse proxy in front terminating mutual TLS (design
  F-U1); the app-level signatures remain as defense in depth.
* **Storage node** (F-8): object storage + bundle verification, no compute
  role.
* **Verification host**: independent backend/architecture, restricted
  scheduling (design F-U5 decides whether it also screens when idle).

## What is NOT in v0.3.0

No container runtime adapters yet (native adapter only — F-5), no package-
installing provisioners (validation-only plans — F-7), no MinIO data plane
(staging endpoint — F-8), no signed agent updates (F-11), no Windows/ARM
agents in production (documented paths — F-9/F-10). Campaign-scale fabric
scheduling for Matter Forge search is gated with the other B-22 prerequisites.
The full limitation list is in docs/limitations.md.
