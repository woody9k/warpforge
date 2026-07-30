# Warp Forge Worker Fabric — subsystem design (v0.3)

The managed worker-host and distributed job-execution subsystem: securely
discover, enroll, provision, validate, monitor, schedule, and manage
heterogeneous compute hosts **without weakening the mathematics, provenance,
or scientific caution of the platform**. This document is the §39
pre-implementation response; the v0.3.0 code implements the §35 vertical
slice (single-host-demonstrable) against these designs.

Companions: [ARCHITECTURE.md](../ARCHITECTURE.md) (platform),
[threat-model.md](threat-model.md) §6 (fabric threats),
[fabric-protocol.md](fabric-protocol.md) (wire-level agent protocol),
[backlog.md](backlog.md) (F-series items).

## 1. Revised architecture

```
┌─────────────────────────────────────────────────────────────┐
│  Web UI: Experiments | Matter | Workers | Jobs              │
└──────────────────────────┬──────────────────────────────────┘
                           │ admin API (/api/v1/workers, /jobs)
┌──────────────────────────▼──────────────────────────────────┐
│  API + Coordinator                                          │
│  experiments · matter · enrollment · scheduler · leases     │
│  certificate authority · artifact authorization             │
└───────┬──────────────────────────────────────┬──────────────┘
        │ agent API (/api/v1/agents/*,          │ scoped artifact
        │ certificate-signed, outbound-only)    │ staging (v0.3) /
┌───────▼────────────┐  ┌───────▼────────────┐  │ object storage (F-8)
│ Local WorkerAgent  │  │ Remote WorkerAgent │◀─┘
│ (coordinator host, │  │ enroll·inventory·  │
│ auto-registered)   │  │ heartbeat·leases·  │
│                    │  │ self-tests·events  │
└───────┬────────────┘  └───────┬────────────┘
        │ runtime adapters: native (v0.3) · docker-cpu ·
        │ docker-cuda · metal (interfaces defined, F-5)
┌───────▼─────────────────────────────────────┐
│ Worker instances: symbolic · numerical ·    │
│ matter · verification                       │
└─────────────────────────────────────────────┘
```

Non-negotiables carried over: the fabric **extends** the existing
experiment/queue/bundle/validation/provenance models (§2.1 of the spec);
Celery execution keeps working; a default install still runs on one machine
with the local host auto-registered.

New package: `packages/forge_fabric` (entities, state machines, enrollment
tokens, identity, resource accounting, placement, scheduler, self-test
definitions — pure, no app imports). App layer: `apps/api/fabric.py`
(admin + agent routers), `apps/coordinator/fabric_runtime.py` (CA, local
registration, dispatch glue), `apps/agent/` (the worker agent).

## 2. Domain model

```mermaid
erDiagram
    WorkerHost ||--o{ WorkerInstance : exposes
    WorkerHost ||--o{ RuntimeCapability : "validated abilities"
    WorkerHost ||--o{ AgentEvent : emits
    Job ||--o{ ExecutionAttempt : "1..n attempts"
    ExecutionAttempt ||--|| JobLease : "held under"
    WorkerHost ||--o{ JobLease : "resources reserved on"
    EnrollmentToken ||--o| WorkerHost : "consumed by"
    RuntimeProfile ||--o{ RuntimeCapability : "validated against"

    WorkerHost { string id; string display_name; string cert_fingerprint;
                 string state; json inventory; json reservations;
                 json tags; datetime last_heartbeat }
    RuntimeCapability { string name; string state; string runtime_profile_hash;
                        json self_test_result; datetime validated_at }
    Job { string id; string experiment_id; json requirements;
          json placement; int priority; json retry_policy; string status }
    ExecutionAttempt { string id; string job_id; string worker_host_id;
                       string status; json resource_request; json peak_usage;
                       string failure_category; json provenance }
    JobLease { string id; string attempt_id; json resources;
               datetime expires_at; string status }
```

Terminology follows the spec exactly: **WorkerHost** (machine) ≠
**WorkerAgent** (service) ≠ **WorkerInstance** (schedulable process) ≠
**RuntimeCapability** (validated, self-tested ability — a GPU is hardware,
`numerical_jax_cuda` is a capability and only exists after its self-test
passes).

## 3. Sequence diagrams

### 3.1 Enrollment

```mermaid
sequenceDiagram
    participant Admin
    participant C as Coordinator
    participant A as Agent (new host)
    Admin->>C: POST /workers/enrollment-tokens (scope, TTL)
    C-->>Admin: token (shown once; stored sha256-hashed)
    Admin->>A: install agent; give coordinator URL + token
    A->>A: generate Ed25519 host keypair
    A->>C: POST /workers/enroll {token, pubkey, inventory summary}
    C->>C: verify token (unused, unexpired) → consume it
    C-->>A: enrollment accepted; state=pending_approval
    Admin->>C: verify fingerprint out-of-band; POST /workers/{id}/approve
    C->>C: CA signs per-host certificate (identity ⇄ pubkey binding)
    A->>C: poll /agents/certificate → receives cert
    A->>C: signed heartbeat (cert + Ed25519 request signature)
    C-->>A: state=approved → validating (self-tests required)
```

### 3.2 Scheduling + lease

```mermaid
sequenceDiagram
    participant U as User
    participant C as Coordinator/Scheduler
    participant W as Worker agent
    U->>C: submit experiment (placement policy, requirements)
    C->>C: create Job → filter eligible workers → rank
    C->>C: create attempt + lease (offered, TTL)
    W->>C: poll /agents/offers (signed)
    C-->>W: lease offer {attempt, requirements, runtime profile hash}
    alt local conditions match
        W->>C: POST /leases/{id}/accept → lease active
    else conditions differ from last heartbeat
        W->>C: POST /leases/{id}/reject {structured reason}
        C->>C: re-rank; offer to next worker
    end
```

### 3.3 Job attempt execution

```mermaid
sequenceDiagram
    participant W as Worker agent
    participant C as Coordinator
    W->>C: attempt started (event)
    W->>W: verify runtime profile hash; run job in adapter
    W-->>C: job.progress events (rate-limited)
    W->>C: request artifact upload authorization
    C-->>W: scoped short-lived upload token (attempt-bound paths)
    W->>C: upload bundle artifacts + manifest
    C->>C: verify checksums against manifest; run known-answer validation
    alt verified
        C-->>W: attempt completed; lease released
    else mismatch / validation failure
        C->>C: attempt → quarantined_artifacts; retry per policy
    end
```

## 4. Control-plane protocol (summary; wire detail in fabric-protocol.md)

Agent-initiated HTTPS only — no inbound SSH, no listening management ports
on workers. Endpoints under `/api/v1/agents/*` are **certificate-signed**:
every request carries the worker certificate, a timestamp, a nonce, and an
Ed25519 signature over `(method | path | timestamp | nonce | sha256(body))`.
The coordinator verifies: CA chain, fingerprint ⇄ enrolled host, expiry,
revocation list, ±120 s clock window, nonce uniqueness (replay cache), and
per-host event sequence numbers. Admin endpoints (`/api/v1/workers/*`,
`/jobs/*`) are a separate router and never accept certificate identity as
admin authority.

Transport TLS: v0.3 ships app-level signatures (defense in depth,
verifiable in tests); production deployment terminates **mutual TLS** at a
reverse proxy in front of the agent API — documented in the deployment
profiles; the app-level signature layer stays either way. This is
unresolved decision F-U1 (move mTLS into uvicorn vs proxy).

Heartbeats (default 15 s): state, active attempts, lease renewals, live
resource usage, capability changes, warnings, agent version, clock-skew
estimate. Miss policy: `suspect` after 3 missed, no new offers; lease grace
period 1 lease-TTL; then lease `expired` → attempt `lease_expired` →
artifacts quarantined → retry per policy on a different worker. Event flood
control: token-bucket per host (default 60 events/min, burst 120); excess
events are dropped with a `telemetry_throttled` audit event — the control
plane sheds load loudly, never silently.

## 5. Data-plane protocol

Contract (identical now and after object storage lands): per-attempt,
path-scoped, short-lived, single-purpose credentials; workers compute in
local scratch and upload finished artifacts; the coordinator verifies every
checksum against the manifest before an attempt can complete; credentials
cannot touch other attempts or archival bundles.

v0.3.0 implementation: a dedicated artifact-staging endpoint on the
coordinator issuing HMAC-scoped upload tokens (attempt-bound path
allowlist, TTL, size caps) writing to a staging area; promotion to the
bundle store happens only after checksum verification. **Deviation from
the spec's object-storage preference, documented:** for the single-host
and small-lab slice the staging endpoint is operationally simpler and the
credential contract is identical; MinIO/S3 direct transfer is F-8
(Milestone 8) and slots behind the same authorization API.

## 6. Runtime-container strategy and provisioning boundaries

`RuntimeProfile` = versioned, content-hashed definition (image/native env,
solver versions, architectures, host prerequisites, resource defaults,
self-test suite id, precision support, security policy). Jobs pin the
profile hash; attempts record it; capability validation is per profile
hash — a new image digest invalidates `ready` states to `update_required`.

Adapters: `native` (v0.3.0 — runs the pinned Forge code in a subprocess
with resource limits; the only adapter the vertical slice needs),
`docker-cpu`, `docker-cuda` (interfaces defined; enforcement of digest
pinning, signature policy, allowlisted registries specified in
fabric-protocol.md §7; implementation F-5), `metal`/native-ARM for
verification hosts (F-9). A worker rejects mutable tags, unsigned images
under enforcement, wrong-architecture images.

Provisioning boundary: the agent may *propose* host changes (readiness
report → provisioning plan) but applies nothing without explicit per-plan
admin approval; GPU **driver** installation is always a separate,
individually approved workflow; no silent modification of drivers, kernel
modules, Docker config, or firewalls. v0.3.0 implements detect→report→
propose→approve plumbing with validation-only actions (no package
installation); package-installing provisioners are F-7.

## 7. Certificate and identity model

* Coordinator-internal CA: self-signed Ed25519 root created at first
  startup, key stored in the coordinator data directory (0600); rotation
  procedure in the runbook.
* Enrollment tokens: 256-bit random, stored **sha256-hashed**, single-use
  (atomic consume), TTL (default 1 h), scope-limited (roles/tags the host
  may claim), revocable, fully audited. Unusable after certificate issue.
* Per-host certificates: CA-signed X.509 binding the host's Ed25519 public
  key and worker id (SAN URI `forge-worker://<id>`), default 180-day
  validity, renewable via signed request, revocable by fingerprint
  (coordinator-side CRL; checked on every request).
* No permanent shared credentials anywhere; compromised host ⇒ revoke one
  certificate, quarantine one worker record.

## 8. Local-worker migration approach

The coordinator host is normalized into the same model, not special-cased.

The first implementation of that idea was not. First startup auto-registered
a `WorkerHost` with tags `local`, `coordinator_host`, a self-issued
certificate and real collected inventory — and then nothing ever ran its
self-tests, so it never became schedulable (F-14). Since 2026-07-30 the
coordinator's host is enrolled by an **ordinary agent process** (the compose
`local-agent` service) over the same API, with the same approval gate and the
same self-test evidence as a host on another continent. The only local
shortcut is how it obtains its enrollment token: a single-use file the
coordinator writes into `FORGE_DATA_DIR`, which already holds the CA private
key. Its schedulable capacity subtracts the OS reserve, the
control-plane reserve (API+DB+Redis), and the interactive reserve before
any lease is offered:

```
schedulable = detected − os_reserve − control_plane_reserve
              − interactive_reserve − Σ(active leases)
```

Existing execution paths are untouched: eager mode and the Celery queues
continue to work; fabric-scheduled jobs are an additive dispatch path that
records Jobs/Attempts/Leases even when execution lands on the local host.
`prefer_local` is the default placement, but locality is a ranking bonus,
never an eligibility bypass — the local worker must be `ready`, validated,
and have capacity like any other host.

## 9. Scheduling and ranking algorithm

Two phases, both deterministic (stable tie-break by worker id):

**Filter** — a worker is eligible iff: host state ∈ {ready, busy} with
free concurrency; every required capability is `ready` under the job's
pinned runtime-profile hash; architecture matches; schedulable capacity
(after reserves and active leases) covers cpu/memory/vram/scratch
requirements; placement constraints hold (tags, specific host/worker,
anti-affinity exclusions such as `different_host` from prior attempts or
the original result's host); the worker is not draining/paused/quarantined;
its capability validation is not expired.

**Rank** — policy-keyed scoring: `prefer_local` (+local bonus),
`prefer_remote` (−local bonus), `lowest_queue_time` (fewest active
leases), `highest_available_memory` / `highest_available_vram` (headroom),
affinity bonuses (cached runtime profile, same-campaign warm host).
Verification anti-affinity is a **filter**, not a score — scientific
placement rules override throughput optimization by construction.

Leases reserve cpu threads, memory, GPU + VRAM estimate, scratch, and a
concurrency slot before dispatch; workers re-check real local conditions on
offer and reject with structured reasons (`insufficient_current_vram`, …),
which re-ranks without penalty. Lease TTL default 120 s pre-accept, renewed
by heartbeat while active.

## 10. Worker-loss recovery model

Missed heartbeats → `suspect` (no new offers) → grace → lease `expired` →
attempt `lease_expired` (preserved forever — attempts are append-only) →
partial artifacts quarantined → retry per job policy (default: up to 3
attempts, previously failed hosts excluded) → worker returning from
`offline` must re-heartbeat and re-validate expired capabilities before
becoming schedulable. Agent restart is idempotent: it reloads its identity
and active-lease state and reconciles with the coordinator (`attempt
unknown to agent` ⇒ coordinator expires it cleanly).

## 11. Resource-accounting approach

Inventory via psutil + `/proc` + optional `nvidia-smi` (GPU UUID, VRAM,
driver); refreshed on interval and on demand. Reserves are explicit host
config (defaults: OS 2 threads/2 GB; control-plane 4 threads/8 GB on the
coordinator host; interactive reserve opt-in per host). Leased resources
are tracked coordinator-side per active lease; the agent independently
enforces limits on its subprocesses (rlimits for the native adapter,
container limits later) — the coordinator's ledger is authoritative for
scheduling, the agent's enforcement is authoritative for the host.

## 12. Security analysis (summary — full table in threat-model.md §6)

Assets: result integrity, coordinator authority, host safety, artifact
archive. Key properties enforced by construction: workers cannot approve
themselves (admin-only endpoints, separate router, certificate identity is
never admin authority); cannot validate their own results (validation runs
coordinator-side against known answers; worker-reported success is
evidence, not verdict); cannot touch other attempts' artifacts (path-scoped
upload tokens); cannot replay or impersonate (signatures + nonce cache +
sequence numbers + CRL); cannot flood the control plane (token-bucket with
loud shedding); cannot self-schedule (leases are coordinator-issued;
capability enforcement is coordinator-side against *its* validation
records, not worker-advertised claims). No arbitrary remote shell exists in
the protocol. Provisioning executes only pre-approved plan actions.

## 13. Scientific-integrity analysis

Every attempt records the full provenance block (host id, instance,
agent version, inventory snapshot, runtime profile hash, image digest or
native env fingerprint, solver versions, architecture, CPU/GPU model +
UUID, driver, precision, lease, peak usage, input/output hashes,
timestamps, self-test version + validation date). Bundles remain
self-describing without the live worker database. Completion requires:
artifacts exist + manifest exists + checksums verified coordinator-side +
required known-answer validation present. `different_host` /
`different_backend` / `different_architecture` verification policies are
placement filters; disagreement between attempts is preserved as evidence
(comparison record, both bundles kept) and never auto-labeled malicious —
it may be solver, hardware, or precision. Results from capabilities with
expired validation or mismatched runtime-profile hashes are rejected at
lease time, not discovered later.

## 14. Platform support matrix

| platform | role | v0.3.0 status |
|---|---|---|
| Linux x86_64 (Ubuntu/Debian) | full worker (symbolic, numerical, matter) | **implemented** (native adapter; docker adapter interface) |
| Linux + NVIDIA | GPU numerical | designed; self-test defined; blocked on docker-cuda adapter (F-5) + GPU host |
| Windows x86_64 | native CPU worker (symbolic, numerical) | **implemented and confirmed on physical hardware (F-10 closed 2026-07-26)** — PowerShell one-liner installer (`/install/agent.ps1`), Scheduled Task daemonization, `windows-x86_64` architecture in scheduling/anti-affinity; a bug found on the first physical run (daemonization silently failing) was fixed and verified with a second run showing steady heartbeats |
| macOS ARM64 | cross-platform verification worker | designed (native adapter is OS-agnostic Python); self-test tolerances defined; untested hardware (F-9) |
| storage node | object storage + bundle verification | F-8 (MinIO profile) |
| SLURM / BOINC / cloud | future gateways | interfaces sketched only (F-12) |

## 15. Phased backlog (F-series)

F-1 local worker normalization + placement (v0.3.0 ✓) · F-2 enrollment/
identity/heartbeat (v0.3.0 ✓) · F-3 capability self-tests + schedulability
gate (v0.3.0 ✓ CPU; GPU defined) · F-4 resource-aware scheduler + leases
(v0.3.0 ✓) · F-5 container runtime adapters (docker-cpu, docker-cuda,
signed images) · F-6 worker/job management UI (v0.3.0 minimal ✓; full
fleet dashboard iterating) · F-7 provisioning executors (package install,
NVIDIA toolkit, rollback) · F-8 MinIO data plane + retention · F-9
cross-architecture verification hosts (ARM64) + comparison records ·
F-11 signed agent updates with staged
activation/rollback · F-12 SLURM/BOINC/cloud gateways · F-13 fabric
metrics dashboards (extends B-12).

Interaction with existing gating: the Matter Forge campaign engine (B-22)
additionally requires F-4 + F-9 before `independent_verification`
placement can be enforced fleet-wide — added to the §9 gating list.

## 16. Unresolved decisions

* **F-U1** mTLS termination: reverse proxy (current design) vs in-process.
* **F-U2** Postgres LISTEN/NOTIFY vs long-poll for offer delivery at lab
  scale (v0.3.0 polls; fine to ~50 hosts).
* **F-U3** native-adapter sandboxing depth on untrusted-ish lab hosts:
  rlimits (current) vs cgroups vs mandatory containers.
* **F-U4** GPU float64 verification tolerances per device generation —
  needs empirical data from real hardware (ties to F-9 comparison records).
* **F-U5** whether verification workers may also run screening jobs when
  idle (throughput) or stay isolated (independence purity).

## 17. Risks that could invalidate reproducibility or trust

1. **Native adapter drift** (host Python differs from pinned profile) —
   mitigated: env fingerprint (interpreter + package versions hash) is part
   of the runtime profile validation and recorded per attempt; containers
   (F-5) close it fully.
2. **Clock skew breaking signatures/leases** — skew estimate in every
   heartbeat; window ±120 s; NTP guidance in runbook.
3. **Scheduler bugs silently starving verification anti-affinity** —
   anti-affinity is a hard filter with tests asserting infeasibility is
   reported (`no_eligible_worker`) rather than quietly relaxed.
4. **Artifact race between retry attempts** — attempt-scoped staging paths;
   promotion is atomic per attempt; archival bundles immutable.
5. **Local-first bias masking remote breakage** — fleet dashboard surfaces
   per-worker attempt/failure statistics; reliability fields are exposed
   individually (no opaque reputation score).
6. **CA key compromise** — single-file root in v0.3.0 (documented risk);
   HSM/offline-root is out of scope for a home lab, rotation runbook
   provided.
