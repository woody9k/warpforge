# Threat model

Metric Forge accepts mathematical definitions that may be *computationally
hostile* even when they cannot execute code. This document lists the assets,
adversaries, attack surfaces, and mitigations for v0.3 (single-host,
local Docker deployment — no internet-exposed workers).

## Assets

1. Host machine and containers (integrity, availability).
2. Scientific integrity of results (no silent corruption — arguably the most
   valuable asset in a validation platform).
3. The trusted metric library and experiment record (tamper evidence).

## Adversaries

* A malicious or careless metric file author (files may be shared between
  researchers).
* A compromised worker process (future distributed mode; designed-for now).
* A buggy component producing plausible-looking wrong output (treated as an
  adversary on purpose).

## Attack surfaces and mitigations

### 1. Metric definition files (primary surface)

| threat | mitigation |
|---|---|
| code execution via expressions | token-level allowlist before SymPy sees the string: unknown names, `.`, `[`, `=`, lambdas, strings all rejected (`forge_metrics.parser`); `parse_expr` then runs with an empty-globals namespace and allowlisted locals; adversarial payloads are pinned in `tests/unit/test_parser.py` |
| YAML deserialization gadgets | `yaml.safe_load` only |
| resource exhaustion via pathological expressions | 20 kB/expression, 1 MB/file, ≤16 parameters, ≤5 dimensions (JSON Schema `maxLength`/`maxProperties`); recursion errors surfaced as parse failures |
| expensive-to-simplify expressions (CPU bomb) | deterministic op-count budget decides simplification level; Celery `task_time_limit` (default 30 min) and `worker_max_memory_per_child` (4 GB) kill runaways; `acks_late` + prefetch 1 contain blast radius |
| schema-valid but degenerate metrics | pipeline validates symmetry and non-degeneracy and raises; failures are recorded, never coerced |

### 2. API

* All inputs are Pydantic/JSON-Schema validated; unknown metric names and
  parameters are 4xx errors.
* Uploaded definitions hit `/metrics/validate` (dry-run) only — v0.1 has no
  path from upload into the trusted library (human review + git commit is
  the only way in).
* Bundle export reads only from the experiment's own directory; experiment
  ids are server-generated hex, never client paths.

### 3. Workers and queue

* Workers run as a non-root user in containers; task time and memory limits
  as above.
* Workers exchange no pickled objects — JSON task payloads only
  (`task_serializer=json`, `accept_content=[json]`).
* `srepr` expressions are deserialized only from bundles written by this
  deployment's own symbolic worker (checksummed in the manifest). The API
  never accepts raw expressions into that path.
* Worker-reported metadata (capabilities) is displayed but not trusted for
  security decisions.

### 4. Scientific integrity

* Every artifact is sha256-checksummed in the manifest; the integration
  suite verifies checksums match the files.
* Experiments pin the metric content hash and refuse to run on mismatch.
* Validation results store expected vs computed values, residuals,
  tolerances, and evidence strings — enough to audit a pass, not just
  observe it.
* NaN/Inf are never masked; convergence drift marks results unstable.

### 5. Matter Forge configurations (v0.2)

Matter configurations are untrusted input with the same posture as metric
files, plus physics-integrity threats:

| threat | mitigation |
|---|---|
| code execution via density profiles | same token-level restricted parser (`forge_metrics.parser`); adversarial payloads pinned in `tests/unit/test_matter_compiler.py` and the API integration suite |
| structural resource abuse | JSON Schema caps: ≤64 components, ≤16 boundary systems, ≤100 000 plates, bounded dimensions; 1 MB file limit |
| unphysical inputs laundered into results | compiler rejects superluminal rotation outright, warns above 0.01c rim speed; negative density requires an explicit research-mode flag (unsupported in v0.2.0, so it is rejected); declared densities must match the material database within 5% |
| search mutating its own limits | mutation operators touch physics parameters only; campaign hard constraints are schema-separated and evaluated outside scoring; campaign execution is disabled entirely pending B-2/B-5/B-7/B-13/B-18 |
| negative-energy misrepresentation | the five-part energy account and its fixed warning are part of the result *data model* — a client cannot receive the local negative density without the positive total-system context |
| confidence laundering | C4+ cannot be assigned without the independent solver (B-2); C6 can never be self-assigned; the funnel records the highest gate completed so C2 proxies cannot masquerade as converged results |

### 6. Worker Fabric (v0.3) — remote execution infrastructure

The fabric is remote code execution across machines; it is treated as
hostile-by-default. Assets: result integrity, coordinator authority, host
safety, the artifact archive.

| threat | mitigation |
|---|---|
| forged / impersonated worker identity | Ed25519 per-host certificates signed by the coordinator CA; every agent request signed over (method\|path\|ts\|nonce\|sha256(body)); fingerprint must match the enrolled host (`test_forged_identity_rejected`, `test_wrong_key_signature_rejected`) |
| replayed requests | ±120 s clock window + nonce replay cache + per-host event sequence numbers (`test_replayed_request_rejected`, `test_event_sequence_replay_dropped`) |
| enrollment token theft / reuse | 256-bit tokens stored sha256-hashed, single-use (atomic consume), TTL, revocable, scope-limited (`test_enrollment_token_reuse_rejected`, `test_revoked_token_rejected`) |
| worker self-approval | approval lives only on the admin router; certificate identity is never admin authority; no agent-side approve route exists (`test_worker_cannot_approve_itself`) |
| worker declaring its own result valid | completion requires coordinator-side checksum verification + known-answer validation; agent "completed" → `verifying` → `quarantined_artifacts` on any mismatch (`test_worker_cannot_self_validate_bad_result`) |
| tampering with another worker's leases/artifacts | leases and artifact-authorize check host ownership; upload tokens are HMAC-scoped to (attempt, path, digest, TTL) and cannot touch other attempts or archival bundles (`test_worker_cannot_touch_foreign_lease_or_artifacts`) |
| path traversal in artifact upload | structural rejection of absolute paths and `..` segments at authorize and PUT (`test_artifact_path_traversal_rejected`) |
| control-plane flooding | per-host token-bucket on telemetry (60/min, burst 120); excess dropped with a loud `telemetry_throttled` audit event (`test_event_rate_limiting`) |
| capability spoofing | capabilities are schedulable only after coordinator-verified self-tests; the scheduler enforces against *its* validation records, not worker claims; expired validation and mismatched runtime-profile hashes are filtered out |
| compromised worker blast radius | quarantine/revoke block authentication immediately; one certificate, one worker record; no shared credentials; no arbitrary shell in the protocol |
| provisioning abuse | agent applies only pre-approved plan actions; driver installs are separately approved; v0.3.0 ships validation-only provisioners |

| installer supply chain (`curl \| bash`) | trust-on-first-use of the coordinator origin, stated in the runbook: use TLS beyond a trusted LAN or inspect the script first. Within that decision: bundle sha256 verified before extraction; bundle contents are a reviewed **allowlist** (no service code, no DB layer, no CA material — asserted by test); the installer writes only inside its prefix plus one explicitly approved systemd unit; it never installs system packages (missing prerequisites are reported with the fix command); tokens are prompted from /dev/tty rather than embedded in the piped script |

Residual risks (documented): single-file CA root (home-lab accepted risk);
native-adapter environment drift closed by env-fingerprint recording and,
fully, by containers (F-5); mutual TLS termination is a reverse-proxy
concern in v0.3.0 (F-U1); the installer one-liner inherits the origin-trust
decision above.

## SAGE research orchestration (v0.4)

New adversary class: **the model itself** (and whoever can influence its
inputs). Treated as an untrusted component inside the trust boundary of the
coordinator.

| surface / threat | mitigation |
|---|---|
| prompt injection via metric/matter descriptions, prior summaries, critiques | all retrieved content enters model context fenced as untrusted data; role prompts forbid treating it as instructions; **enforcement does not rely on the prompt** — the tool registry is server-side and closed, so no output can add a capability (fixture-tested) |
| model attempts a prohibited action (shell/SQL/SSH/eval/cert/provisioning) | no such tool exists; unknown tool names are denied and audited |
| model self-approval / privilege confusion | approval lives on a separate admin router that no tool can reach; approvals bind to the plan content hash the human saw (changed hash ⇒ 409 + runtime re-check) |
| fabricated or foreign evidence | claims accept only coordinator-re-verified evidence: ledger-proven ownership, funnel status, and per-artifact checksum re-verification; post-link tampering detected on re-verification |
| runaway loops / budget exhaustion | hard budgets charged outside the model (worst-case reservation before invocation); loop caps move the program to `budget_exhausted`; immediate pause blocks runs before any handler |
| malformed / oversized model output | schema-or-failed-run per role; oversize rejected before parsing; failures are terminal, immutable ModelRuns |
| provider compromise / outage | circuit breaker fails loud (a content refusal is rejected without tripping it — the provider is healthy); the default `mock` provider needs no credential; the hosted `anthropic` provider's credential is resolved by the SDK inside the provider constructor and never enters context, records, or responses, and provider error text is scrubbed of credential values before it is persisted (tested); the `local` provider's optional `FORGE_SAGE_LOCAL_API_KEY` is read once into a request header, is scrubbed from error text the same way, and is the only case where the coordinator holds a credential value itself — note a short placeholder token (e.g. `ollama`) is deliberately not scrubbed, since sub-8-character replacement would corrupt unrelated text |
| audit tampering | decisions/evidence/tool-calls are append-only; terminal records immutable at the store layer; decision records content-hashed |
| duplicate submission / repeated model spend (retry storm, double-click, two schedulers) | the idempotency ledger row is a *claim*: reserve-first still writes the object id before the side effect, and a `holder`/`claimed_at` lease makes a simultaneous duplicate wait for the in-flight request and replay it rather than invoke the model again; a waiter that outlasts its budget fails loud (409) instead of duplicating; takeover of an expired lease is a compare-and-swap that never changes the reserved `object_id` |

Residual (documented in limitations): a *crashed* holder blocks its
idempotency key until the lease expires (`FORGE_SAGE_CLAIM_LEASE_S`, default
900 s) — a self-inflicted denial of service on one key, bounded and
recoverable, never a lost or duplicated object (S1d); authentication is
required by default but is not transport security, on the
admin surface — same localhost-only deployment stance as the rest of the
platform (#13).

## Explicitly out of scope for v0.3 (tracked in backlog)

* Untrusted internet workers (signed manifests + quorum verification are
  designed but not implemented).
* Multi-tenancy and identity federation (OIDC/SAML). API authentication
  itself shipped 2026-07-30: local accounts, sessions and bearer tokens,
  required by default (`docs/admin-guide.md` §4.1). Transport security is
  still a reverse-proxy concern — sessions travel in the clear over plain
  HTTP.
* Sandboxing SymPy itself beyond resource limits (SymPy is treated as
  trusted code operating on pre-sanitized input).
* Side channels; availability under deliberate DoS.
