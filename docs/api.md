# API — v1

Interactive OpenAPI documentation is auto-generated at
`http://localhost:8000/docs` (Swagger) and `/redoc` when the stack is
running; the JSON schema is at `/openapi.json`. For worked examples and how to
read what these endpoints return, see [user-guide.md](user-guide.md). Summary:

| method | path | purpose |
|---|---|---|
| GET | `/api/v1/metrics` | trusted metric library with parameter schemas and validation-suite availability |
| GET | `/api/v1/metrics/{name}` | full definition + parsed components |
| POST | `/api/v1/metrics/validate` | dry-run schema + restricted-parser validation of an uploaded definition (no persistence in v0.1) |
| POST | `/api/v1/experiments` | submit; returns 202 with id and spec hash; executes via worker queue |
| GET | `/api/v1/experiments` | recent experiments |
| GET | `/api/v1/experiments/{id}` | full spec + status + error |
| POST | `/api/v1/experiments/{id}/cancel` | cooperative cancel |
| POST | `/api/v1/experiments/{id}/rerun` | resubmit same spec; response says whether spec hashes match |
| GET | `/api/v1/experiments/{id}/results` | computation results with quality labels and checksums |
| GET | `/api/v1/experiments/{id}/validations` | known-answer validation records |
| GET | `/api/v1/experiments/{id}/visualizations` | heatmap-ready energy-density field + energy-condition report + warnings |
| GET | `/api/v1/experiments/{id}/export` | zip of the reproducible bundle |
| GET | `/api/v1/workers` | registered workers and advertised capabilities |
| GET | `/api/v1/health` | dependency checks; reports eager mode honestly |

Conventions: JSON only; long-running work is always asynchronous (202 +
poll); every response that carries numbers is traceable to a bundle;
`x-trace-id` response header on every request.

## Matter Forge endpoints (v0.2)

| method | path | purpose |
|---|---|---|
| GET | `/api/v1/matter/materials` | versioned, sourced material database |
| GET | `/api/v1/matter/instruments` | instrument models (all scheduled; honest about it) |
| GET | `/api/v1/matter/casimir/models` | registered vacuum models and availability |
| POST | `/api/v1/matter/casimir/analyze` | direct ideal-plate calculation with energy account |
| POST | `/api/v1/matter/configurations` | store a genome (draft/quarantined) |
| GET | `/api/v1/matter/configurations[/{id}]` | list / fetch |
| POST | `/api/v1/matter/configurations/{id}/validate` | Gate-0 static validation |
| POST | `/api/v1/matter/configurations/{id}/compile` | genome → phenotype (deterministic hash) |
| POST | `/api/v1/matter/configurations/{id}/simulate` | funnel Gates 0–2 inline; Gate 3+ rejected explicitly |
| GET | `/api/v1/matter/configurations/{id}/stress-energy` | component-level contributions + energy account |
| POST | `/api/v1/matter/configurations/{id}/mutate` | versioned operator, seeded, lineage-recorded |
| POST | `/api/v1/matter/configurations/{id}/branch` | clone as a new lineage node |
| GET | `/api/v1/matter/configurations/{id}/lineage` | ancestors, children, mutation history |
| GET | `/api/v1/matter/configurations/{id}/compare-parent` | effect/account deltas vs parent |
| POST | `/api/v1/matter/campaigns` | schema-validates, then 501: execution gated (B-2/B-5/B-7/B-13/B-18) |
| GET | `/api/v1/matter/campaigns` | empty list + gating status |

## Worker Fabric endpoints (v0.3)

Admin API (`/api/v1/workers`, `/jobs`) and the certificate-signed agent API
(`/api/v1/agents/*`) are separate routers; worker certificates carry no
admin authority. Full wire contract in docs/fabric-protocol.md.

| method | path | purpose |
|---|---|---|
| POST/GET/DELETE | `/api/v1/workers/enrollment-tokens[/{id}]` | one-time token lifecycle (shown once, stored hashed) |
| GET | `/api/v1/workers/fleet` | fleet dashboard summary |
| GET | `/api/v1/workers[/{id}]` | list / detail (inventory, capabilities, leases, events; sensitive ids masked) |
| POST | `/api/v1/workers/{id}/approve\|reject` | enrollment decision (issues per-host certificate) |
| POST | `/api/v1/workers/{id}/pause\|resume\|drain\|quarantine\|revoke` | lifecycle management |
| GET | `/api/v1/workers/{id}/events` | structured audit/telemetry |
| POST/GET | `/api/v1/jobs[/{id}]` | create fabric job / detail with attempt tree |
| POST | `/api/v1/jobs/{id}/cancel` | cancel |
| POST | `/api/v1/scheduler/dispatch` | run one scheduling + heartbeat sweep |
| GET | `/api/v1/runtime-profiles` | pinned runtime profiles |
| POST | `/api/v1/agents/enroll`, `/certificate` | agent bootstrap (token → certificate) |
| POST | `/api/v1/agents/heartbeat`, `/inventory`, `/events`, `/self-tests/{cap}` | signed agent lifecycle |
| GET/POST | `/api/v1/agents/offers`, `/leases/{id}/{accept\|reject\|renew}` | lease negotiation |
| POST | `/api/v1/agents/attempts/{id}/status`, `/artifacts/authorize`, PUT `/artifacts/...` | execution + scoped artifact upload |
| GET | `/install/agent.sh` | one-liner agent installer for Linux/macOS (coordinator URL pre-filled) |
| GET | `/install/agent.ps1` | one-liner agent installer for Windows (PowerShell; coordinator URL pre-filled) |
| GET | `/install/agent-bundle.tar.gz`, `/install/agent-bundle.sha256` | checksummed, byte-deterministic agent source bundle (allowlisted paths only — no service/DB/CA code) |

## SAGE endpoints (v0.4, copilot phase)

All writes require an `x-idempotency-key` header; a duplicate key replays the
original object without re-invoking the model. That holds under genuine
concurrency, not just on retry: the ledger row is a *claim*, so a simultaneous
duplicate waits for the in-flight request and replays its result. A duplicate
that is still waiting after `FORGE_SAGE_CLAIM_WAIT_S` (default 30 s) returns
**409** naming the reserved object id — retrying with the same key converges on
it. Policy denials return 403 with the full auditable decision. This surface
carries research identity only — no approval or admin action is reachable from
it.

| method | path | purpose |
|---|---|---|
| POST | `/api/v1/sage/programs` | create research program (idempotent) |
| GET | `/api/v1/sage/programs[/{id}]` | list / inspect programs |
| POST | `/api/v1/sage/programs/{id}/propose-hypothesis` | run the planner via the model gateway; persists Hypothesis + ModelRun + DecisionRecord (idempotent; 409 when an identical request is still in flight, 429 on budget exhaustion, 502 with the persisted run id on model failure) |
| GET | `/api/v1/sage/programs/{id}/hypotheses` | hypotheses for a program |
| GET | `/api/v1/sage/programs/{id}/model-runs` | model-invocation provenance (provider, model version, prompt hash, tokens, cost, latency, status) |
| GET | `/api/v1/sage/programs/{id}/decisions` | append-only, content-hashed decision trail |
| GET | `/api/v1/sage/programs/{id}/tool-calls` | append-only tool-call audit (allowed and denied) |
| GET | `/api/v1/sage/programs/{id}/budget` | budget limits + usage |
| GET | `/api/v1/sage/programs/{id}/policy` | autonomy + model policy |

### SAGE research runs (S-3)

| method | path | purpose |
|---|---|---|
| POST | `/api/v1/sage/programs/{id}/runs` | start the next loop iteration (idempotent; 409 when the program is not active or caps are reached) |
| POST | `/api/v1/sage/runs/{id}/step` | advance until blocked/terminal; returns the state trace and what the run is waiting for |
| GET | `/api/v1/sage/runs/{id}`, `…/programs/{id}/runs` | run inspection |
| GET | `…/programs/{id}/plans`, `/claims`, `/critiques`, `/approvals` | scientific records |
| GET | `/api/v1/sage/claims/{id}` | claim detail: verified evidence, critiques, satisfied + unmet ladder requirements, and the `reproduction` report (null until repeated) |
| POST | `/api/v1/sage/claims/{id}/repeat` | re-run the claim's plan and promote level 1 → 2 if it reproduces within tolerance (see below) |

#### Version history (S-9)

| method | path | purpose |
|---|---|---|
| GET | `/api/v1/sage/history/{entity_type}/{entity_id}` | every recorded version of one entity, oldest first (summaries: version, content hash, previous hash, changed fields, actor, timestamp); 404 when the entity has no history, 422 on an unversioned `entity_type` |
| GET | `/api/v1/sage/history/{entity_type}/{entity_id}/{version}` | that version's full payload snapshot; 404 when the version does not exist |
| GET | `/api/v1/sage/programs/{id}/history` | the program's whole scientific history in write order; optional `?entity_type=` filter |

`entity_type` is one of `program`, `hypothesis`, `plan`, `claim` — the four
entities whose substance is history. Every substantive change appends an
immutable row; identical re-saves (runtime replays) append nothing.

**GET only, by construction.** There is no write, edit, or delete route here
and there will not be one: the store has no update or delete path for version
rows, so nothing to expose. Any other verb returns 405. See
`docs/sage-design.md` §7.1 for the design and `docs/limitations.md` S2 for
what the guarantee does and does not cover (in short: it binds application
paths, not direct database access).

#### Repeat within tolerance (level-2 promotion)

```
POST /api/v1/sage/claims/{id}/repeat
x-idempotency-key: <key>
{"relative_tolerance": 1e-9, "absolute_tolerance": 0.0}   # both optional
```

Re-runs the claim's approved, completed plan a second time — same
configurations, same `max_gate`, same plan-hash-derived seed — through the
same `analyze_and_bundle` funnel path, re-verifies both the original and the
repeat bundles in code, and compares their observables. **No model is invoked
and no model opinion can affect the outcome**; the comparison is arithmetic
(`docs/sage-design.md` §5.1 for the exact semantics, including NaN/±Inf and
"not computable" handling).

Returns 200 with `{"repeat": {...}, "claim": {...}}`. `repeat.promoted` is
`true` only when the claim's existing links still verify, both repeat bundles
verify, and every observable agrees; the response carries the declared
tolerance, the seed, both analysis-id pairs, the full per-observable
comparison, and any mismatches. A repeat that runs and disagrees also returns
**200** with `promoted: false` — a negative result is an outcome, not an
error — and durably records `fails_to_reproduce` counterevidence, a
reproducibility critique, and a `reject` decision, moving the claim to
`contested`.

Idempotent **per plan**, not merely per request key: the outcome decision id
is reserved in the ledger before any side effect, so a replay (or a second
caller with a fresh key) returns the original outcome rather than executing
again. Errors: 409 when the program is not active, the plan is not
`completed`, the claim is not at level 1, or no ledger-proven plan produced
it; 403 on policy denial (an L0 program cannot submit); 422 without an
idempotency key.

This is the **only** rung the platform can climb. Level 3 needs a convergence
study and level 4 needs an independent backend/architecture (backlog B-2/F-9);
nothing produces those requirement keys, so `assert_can_promote` refuses them.

### SAGE admin (`/api/v1/sage-admin`) — human research director only

Structurally separate from the research surface; nothing in the SAGE tool
registry can reach these endpoints, so a model can never approve its own work.

| method | path | purpose |
|---|---|---|
| POST | `/programs/{id}/activate` \| `/pause` \| `/resume` \| `/stop` | program lifecycle (pause blocks runs immediately) |
| POST | `/hypotheses/{id}/review` | approve/reject a proposed hypothesis |
| GET | `/approvals` | pending approval queue |
| POST | `/approvals/{id}/decide` | approve/reject; approval binds to the plan hash the human saw — a changed hash returns 409 |
| POST | `/reconcile` | expire stale approvals + resume incomplete runs |

### SAGE MCP surface (S-5) — adapter over the same services

Not HTTP: `apps/mcp` speaks the Model Context Protocol over stdio. Install the
optional SDK and run it:

```bash
pip install 'metric-forge[mcp]'
DATABASE_URL=... python -m apps.mcp.server
```

Every tool is bound in server code to one `(registry tool, role)` pair and
dispatched through `sage_tools.call_tool`, so policy denials, the append-only
tool-call audit, and error semantics are identical to the REST surface. Writes
take an `idempotency_key` argument with the same reserve-first semantics as
the `x-idempotency-key` header. **Nothing on this surface reaches
`/api/v1/sage-admin`** — no approve, reject, activate, resume, stop,
hypothesis review, or reconcile.

| MCP tool | routes to | status |
|---|---|---|
| `warp_forge.metrics.list` \| `.get` | `list_metrics` \| `get_metric` | available |
| `warp_forge.experiments.get` \| `.results` \| `.validations` \| `.compare` | matching read tools | available |
| `warp_forge.experiments.create` | `submit_geometry_experiment` | available (reserve-first; metric allowlist by content hash, fails closed). Accepts `metric_hash` or `metric_name`, `parameters`/`parameter_values`, optional `grid`, `energy_conditions`, `seed`, `experiment_id`. The tool's own MCP *description* still says "not wired" — stale text, tracked in limitations S1c. |
| `warp_forge.matter.configurations.mutate` \| `.simulate` | `mutate_matter_configuration` \| `submit_matter_analysis` | available (reserve-first) |
| `warp_forge.matter.configurations.create` | `create_matter_configuration` | **fails loud** (not wired) |
| `warp_forge.workers.capabilities` | `list_worker_capabilities` | available |
| `warp_forge.research.programs.create` | `apps/api/sage.py::create_program` | available |
| `warp_forge.research.hypotheses.create` | `create_hypothesis` | available (reserve-first) |
| `warp_forge.research.run.step` | `apps/api/sage.py::step_run` | available |
| `warp_forge.research.plans.create` \| `.claims.create` \| `.critiques.create` \| `.run.pause` | matching registry tools | **fail loud** (not wired) |

Resources — `warpforge://metrics/{name}`, `…/experiments/{id}`,
`…/experiments/{id}/manifest`, `…/research-programs/{id}`,
`…/hypotheses/{id}`, `…/claims/{id}`, `…/policies/{id}` — mirror the REST GET
surface. Prompts — `sage-plan-research-program`, `sage-design-experiment`,
`sage-analyze-results`, `sage-criticize-plan`, `sage-challenge-claim`,
`sage-summarize-program` — return the versioned `prompts/sage/*.md` files with
their content hash; client-supplied arguments are fenced as untrusted data.

See `docs/sage-protocol.md` for the full client contract and
`docs/limitations.md` S5 for what is not yet verified.

### SAGE provider configuration (`/api/v1/sage-admin/providers`)

Credential management is on the **admin** surface, never the research one: a
model driving SAGE must not be able to read or rotate the keys it runs on.
Secrets are write-only — supplied in plaintext, encrypted before storage, and
never returned by any endpoint.

| method | path | purpose |
|---|---|---|
| GET | `/providers` | available providers (from the gateway registry), the active one, and stored config redacted to last-4 + fingerprint |
| PUT | `/providers/{provider}` | create/update model, base URL, credential, enabled. Omit `secret` to keep the stored key; pass `""` to clear it |
| DELETE | `/providers/{provider}` | forget the configuration including the credential |
| POST | `/providers/{provider}/test` | construct the provider with its stored config and report success/failure — surfaces a missing SDK, bad key, or unreachable base URL without spending a model call or writing a ModelRun |
