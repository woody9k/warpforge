# Worker Fabric agent protocol (v1)

Wire-level specification for coordinator ⇄ agent communication. All calls
are agent-initiated HTTPS JSON. Admin APIs are out of scope here (see
docs/api.md).

## 1. Authentication envelope

Every request to `/api/v1/agents/*` (except `enroll` and the one-time
`certificate` fetch) carries:

| header | content |
|---|---|
| `X-Forge-Worker-Id` | worker host id |
| `X-Forge-Cert` | base64(PEM certificate) |
| `X-Forge-Timestamp` | unix seconds, ±120 s of coordinator clock |
| `X-Forge-Nonce` | 128-bit random hex, single use within the replay window |
| `X-Forge-Signature` | base64(Ed25519 signature) |

Signature payload: `METHOD|PATH|timestamp|nonce|sha256hex(body)` (empty
body hashes the empty string). Coordinator verification order: certificate
parses → signed by fabric CA → not expired → fingerprint matches the
enrolled host's recorded fingerprint → host not revoked/quarantined →
timestamp in window → nonce unseen → signature valid. Any failure is a 401
with a structured reason and an audit event; there is no fallback
authentication.

Events additionally carry a per-host monotonic `sequence` number;
regressions are rejected (replay defense) and gaps are recorded as
warnings (loss visibility).

## 2. Enrollment

```
POST /api/v1/agents/enroll
{ "token": "<one-time token>",
  "public_key_pem": "...",           # agent-generated Ed25519
  "display_name": "forge-3050-a",
  "inventory_summary": { ... §4 subset ... } }
→ 201 { "worker_id": "...", "state": "pending_approval" }
```

Token rules: 256-bit random; stored sha256-hashed; TTL (default 3600 s);
single-use — consumption is atomic and happens on *acceptance* of the
enrollment request; scope limits the roles/tags the host may be granted;
revocable; every lifecycle transition audited. A second use, an expired
token, or a revoked token is a 403 with distinct reasons.

After admin approval:

```
POST /api/v1/agents/certificate   { "worker_id": ..., "public_key_pem": ... }
→ 200 { "certificate_pem": ..., "ca_pem": ..., "expires_at": ... }
```

The certificate binds worker id (SAN URI `forge-worker://<id>`) to the
enrolled public key; issued exactly once per approval (re-issue requires
admin renewal).

## 3. Heartbeat

```
POST /api/v1/agents/heartbeat        (signed)
{ "state": "ready", "agent_version": "0.3.0",
  "resources": { "cpu_percent": ..., "memory_available_gb": ...,
                 "scratch_available_gb": ..., "gpu": [...] },
  "active_attempts": ["A-..."],
  "lease_renewals": ["L-..."],
  "capability_changes": [...], "warnings": [...],
  "clock_skew_estimate_s": 0.2 }
→ 200 { "acknowledged": true, "commands": ["drain" | "pause" | ...] }
```

Default interval 15 s. 3 missed → host `suspect` (no offers); grace of one
lease TTL; then leases expire (→ §6). Heartbeat responses piggyback
pending management commands so workers need no inbound port.

## 4. Inventory

`POST /api/v1/agents/inventory` (signed) — full refresh of the §10
(build-spec) inventory: host identity (hostname, OS, kernel, arch, boot
id, machine id, agent version), CPU (model, cores, threads, utilization,
load), memory (total/available/swap), GPU (vendor, model, UUID, VRAM,
driver, utilization) via `nvidia-smi` when present, storage (scratch path,
capacity, free), network (coordinator latency), runtime inventory
(profiles validated, env fingerprints). Sensitive identifiers (machine id,
device UUIDs) are stored but masked by default in UI/exports.

## 5. Offers and leases

```
GET  /api/v1/agents/offers            (signed) → [ lease offers ]
POST /api/v1/agents/leases/{id}/accept   (signed)
POST /api/v1/agents/leases/{id}/reject   (signed)
     { "reason": "insufficient_current_vram",
       "requested_vram_gb": 12, "available_vram_gb": 9.4 }
```

**Renew and release have no routes of their own in v0.3.** Renewal is the
`lease_renewals` field on the heartbeat (§3): the coordinator drives
`active → renewing → active` and extends the expiry for each lease the host
still owns. Release is driven by the attempt-status transition (§6) rather
than by the agent asking for it. Both were specified as endpoints in the
design and implemented as fields; the state machine below is unchanged.

An offer contains: attempt id, job type, experiment payload reference,
requirements, runtime profile (hash + definition), lease TTL, artifact
contract. Lease state machine: `offered → accepted → active → (renewing ⇄
active) → released | expired | revoked`; `offered → rejected` with
structured reason. Offers expire unanswered after the offer TTL and are
re-ranked. The agent re-validates *current* local resources before
accepting — the coordinator's ledger may be one heartbeat stale.

## 6. Attempts, events, progress

```
POST /api/v1/agents/attempts/{id}/status   (signed)
     { "status": "running" | "uploading" | "completed" | "failed",
       "failure_category": "solver_failed" | null,
       "provenance": { ...full §27 block... },
       "peak_usage": {...} }
POST /api/v1/agents/events                 (signed, batched, sequenced)
     [ { "event_type": "job.progress", "attempt_id": ..., "phase": ...,
         "progress_fraction": 0.42, "metrics": {...},
         "sequence": 1042, "timestamp": ... } ]
```

Rate limits: token bucket per host (60/min, burst 120) on events; excess
dropped with a `telemetry_throttled` audit record. An attempt reported
`completed` by the agent enters `verifying` — only coordinator-side
checksum verification + known-answer validation moves it to `completed`;
failures move it to `quarantined_artifacts` with everything preserved.

## 7. Artifacts

```
POST /api/v1/agents/artifacts/authorize    (signed)
     { "attempt_id": ..., "files": [{"path": "manifest.json", "sha256": ..., "bytes": ...}] }
→ 200 { "upload_token": ..., "expires_at": ..., "max_bytes": ... }
PUT  /api/v1/agents/artifacts/{attempt_id}/{path}?token=...   (body = file)
```

Upload tokens are HMAC-scoped to (attempt id, exact path allowlist,
per-file digests, total byte cap) with a short TTL; they cannot list,
read, overwrite other attempts, or touch archival bundles. Path traversal
is rejected structurally (single normalized relative segment). The
declared sha256 must match the received bytes or the file is discarded.
When the object-storage backend (F-8) lands, `authorize` returns
pre-signed storage URLs with the identical scoping contract.

Runtime-image policy (adapters, F-5): reject mutable tags without digest,
unsigned images under enforcement, non-allowlisted registries,
wrong-architecture images — enforced agent-side and re-checked
coordinator-side from the attempt provenance.

## 8. Self-tests

`POST /api/v1/agents/self-tests/{capability}` (signed) submits the
evidence bundle: suite id + version, per-check results with residuals,
runtime, peak memory, environment fingerprint. The coordinator re-checks
the assertions (expected values, tolerance conformance) before flipping
the capability to `ready` — a worker cannot self-declare readiness. Suites
v1: `symbolic-cpu-v1` (Minkowski exact zeros + parser-security smoke),
`numerical-cpu-v1` (known-field evaluation, residual < 1e-12,
finite-value policy), `numerical-cuda-v1` (defined: device UUID check,
controlled VRAM allocation, CPU-reference comparison, float32/float64
behavior; requires GPU hardware — F-5/F-9), `verification-arm64-v1`
(defined; cross-platform tolerance recording).
