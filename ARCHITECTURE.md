# Metric Forge — Architecture

Metric Forge is a computational general-relativity platform for defining,
analyzing, validating, and (eventually) searching candidate spacetime
metrics. Its first responsibility is to **reproduce established results
correctly**; everything else is built on that foundation.

This document describes v0.1. Forward-looking sections are marked as such.

## 1. System overview

```
┌─────────────────────────────────────────────────────────┐
│                Web UI (static SPA, served by API)       │
│   Home | Experiments ▾ | SAGE | Admin                   │
│   (the ▾ menu is built from installed plugins; one      │
│    page per experiment, each with its own tab strip)    │
└──────────────────────────┬──────────────────────────────┘
                           │ REST /api/v1 (JSON)
┌──────────────────────────▼──────────────────────────────┐
│                    API + Coordinator                    │
│  FastAPI (apps/api) — validation, persistence, enqueue  │
│  Runner (apps/coordinator) — experiment engine,         │
│  provenance, bundles, known-answer validation           │
└──────┬──────────────────────────────────┬───────────────┘
       │ Celery queue `symbolic`          │ Celery queue `numerical`
┌──────▼─────────────┐            ┌───────▼──────────────┐
│  Symbolic worker   │  bundle +  │  Numerical worker    │
│  SymPy tensor      │──chained──▶│  NumPy grid eval,    │
│  algebra, suites   │   task     │  energy conditions   │
└──────┬─────────────┘            └───────┬──────────────┘
       │                                  │
┌──────▼──────────────────────────────────▼───────────────┐
│  PostgreSQL (experiments, results, validations, workers)│
│  Shared volume /data/experiments (bundles = "object     │
│  storage" for v0.1; MinIO/S3 is a v0.2 candidate)       │
│  Redis (broker)                                         │
└─────────────────────────────────────────────────────────┘
```

All long-running computation goes through the queue. `FORGE_EAGER=1` runs
experiments synchronously in-process — an **explicit mode** used by tests and
broker-less development, never a silent fallback.

### Package layout (monorepo)

| path | role |
|---|---|
| `packages/forge_domain` | domain-neutral platform entities: `ResultQuality`, lifecycle enums, hashing. The geometry entities that lived here moved to `forge_geometry` (platform split); the transitional compatibility re-exports are gone |
| `packages/forge_sdk` | plugin SDK (platform split): `PluginManifest` + entry-point registry with per-plugin failure isolation, contribution points (API routers, SAGE tools, selftest suites, queue task types, persistence metadata, SAGE domain packs), the restricted expression parser (`expressions.py`, a security boundary shared by domains), and the instrument selftest contract |
| `packages/forge_fabric` | Worker Fabric (v0.3): entities + state machines, enrollment tokens, Ed25519 identity/CA, resource accounting, scheduler, self-tests, rate limiting (§13) |
| `packages/forge_sage` | SAGE (v0.4): research-orchestration domain — entities + state machines, autonomy/risk policy, hard budgets, 1–6 claim ladder, evidence rules, closed tool allowlist, model-output schemas. App-side: model gateway (deterministic mock + hosted Anthropic + local OpenAI-compatible providers; all SDK/HTTP I/O app-side), policy engine, tool dispatch + audit, evidence re-verification, append-only version history for the four versioned scientific entities (`sage_entity_versions`), research-memory similarity search over hypotheses/claims/critiques/decisions (`sage_memory.py`: pluggable embedder, deterministic keyless lexical default, derived index with no authority over the source rows), and the persisted research loop with human gates (`apps/coordinator/sage_*.py`, `apps/api/sage.py` + `sage_admin.py`). Two protocol surfaces — native REST and the MCP adapter (`apps/mcp/`) — share those services exactly. See `docs/sage-design.md`; the UI is backlog S-series, and no HTTP provider has yet made a live request (`docs/limitations.md` S1a, S1c) |
| `apps/api` | FastAPI service (`/api/v1` + fabric admin + `/agents` + `/auth` routers; plugin routers mounted through the registry) + static web UI. The **authentication gate is a middleware**, not a per-route dependency: a forgotten dependency is a silently public endpoint, whereas a new route is protected until someone adds it to the short exemption list in `apps/api/auth.py` |
| `apps/mcp` | SAGE MCP adapter (v0.4): tools/resources/prompts over stdio, dispatched through `sage_tools.call_tool` and structurally unable to reach the admin surface. The platform owns 8 tools (research + fabric); **installed plugins contribute the rest** and may extend the surface but never shadow a platform tool. Optional `mcp` SDK, imported lazily |
| `apps/coordinator` | experiment + fabric runtimes, CA, provenance, persistence, SAGE services, operator accounts/sessions/tokens (`auth.py`), and the migration-branch runner (`migrate.py` — core chain plus each installed plugin's own branch) |
| `apps/agent` | Warp Forge Worker Agent (outbound-only fabric client) |
| `apps/worker_symbolic`, `apps/worker_numerical` | generic Celery queue workers: identical bootstraps that install plugin-registered task types and differ only by subscribed queue |
| `apps/plugins` | process-wide plugin registry accessor (`get_registry()`): discovers `forge.plugins` entry points — there are no built-ins — and syncs SAGE tool specs + selftest suites into the policy/fabric registries |
| `apps/prompts/` | SAGE role prompts, shipped as package data |
| `tests/` | unit, integration, validation, convergence suites |

Dependencies flow strictly downward: `apps → packages`, never the reverse.
No package knows about persistence; `forge_domain` knows nothing about any
domain's representation.

Since the platform split completed (§14) the rules are simpler still, and
CI-enforced by `tests/unit/test_dependency_contracts.py`: **this repository
contains no domain package at all**. `forge_domain` imports nothing;
`forge_sdk` only `forge_domain`; `forge_sage` and `forge_fabric` only
`forge_domain` + `forge_sdk`. Where the platform must reach an installed
plugin it does so by *name at runtime* through one of three listed seams,
never by import.

## 2. Domain model

```mermaid
erDiagram
    MetricDefinition ||--o{ Experiment : "pinned by content hash"
    Experiment ||--o{ ComputationResult : produces
    Experiment ||--o{ ValidationResult : produces
    Experiment ||--o| CandidateScore : "scored (future)"
    Experiment ||--|| Bundle : "reproducible bundle on disk"

    MetricDefinition {
        string id
        string name
        string version
        string signature
        json   parameters
        json   metric_components
        string hash "sha256 of canonical content"
    }
    Experiment {
        string id
        string metric_hash "refuses to run on mismatch"
        json   parameter_values
        json   grid
        string solver_backend
        int    random_seed
        string status
        string spec_hash "identity for reproduction"
    }
    ComputationResult {
        string result_type
        string quality "exact_symbolic | numerical_approximation | ..."
        string array_location
        string checksum
    }
    ValidationResult {
        string validation_type
        string status "passed | failed | inconclusive | computation_failed"
        float  residual
        float  tolerance
        string evidence
    }
```

**Result quality is a first-class enum** (`ResultQuality`): exact symbolic,
numerical approximation, inferred, unresolved, solver failure,
coordinate-dependent, invariant. It is stored on every computation result and
never collapsed.

## 3. Experiment execution sequence

```mermaid
sequenceDiagram
    participant UI
    participant API
    participant DB as PostgreSQL
    participant SW as Symbolic worker
    participant NW as Numerical worker
    participant FS as Bundle volume

    UI->>API: POST /api/v1/experiments
    API->>API: validate metric + parameters, pin metric hash
    API->>DB: save experiment (queued)
    API->>SW: enqueue forge.run_experiment_symbolic
    API-->>UI: 202 {id, spec_hash}
    SW->>FS: write metric.json
    SW->>SW: tensor pipeline (Christoffel → … → T_μν)
    SW->>SW: known-answer validation suite
    SW->>FS: expressions.json, validations.json (checksummed)
    SW->>DB: results + validations + status
    alt grid requested
        SW->>NW: enqueue forge.run_experiment_numerical
        NW->>FS: read expressions.json (trusted, checksummed)
        NW->>NW: grid eval, NaN policy, energy conditions
        NW->>FS: arrays/*.npz, energy_conditions.json, manifest.json
        NW->>DB: results + status=completed
    else symbolic only
        SW->>FS: manifest.json, summary.md
        SW->>DB: status=completed
    end
    UI->>API: GET /experiments/{id}/validations, /visualizations, /export
```

## 4. Mathematical pipeline (geometry plugin)

> **These sections describe the experiment domains, which since the Phase 3
> cutover live in
> [forge-experiments](https://github.com/woody9k/forge-experiments), not in
> this repository.** They are kept here because they document how the
> platform's contracts are used in anger — pipeline stages, selftest suites,
> confidence ladders — and because the physics rationale predates the split.
> The authoritative, maintained versions belong with their plugins; when
> they diverge, the plugin repository wins.


Implemented in `forge_math.pipeline` with MTW sign conventions, documented in
the module docstring:

validate → inverse (adjugate + `cancel`; Gaussian elimination explodes on
warp-metric expressions) → determinant → Christoffel → Riemann → Ricci →
Ricci scalar → Einstein → `T_μν = G_μν/8π` (geometrized) → Kretschmann.

Simplification policy is deterministic and recorded in the manifest: metrics
under `SIMPLIFY_OP_BUDGET` SymPy ops get `simplify()` per component plus a
Kretschmann scalar; larger metrics run unsimplified (numeric spot-checks
validate them instead) with Kretschmann deferred and marked `unresolved`.

**Units.** All computation is geometrized (G = c = 1). SI conversion
(`c⁴/(8πG)` scale) happens only at presentation/export and is explicit in
metadata (`forge_math.units`).

**Fail-loud policy.** Degenerate or asymmetric metrics raise. NaN/Inf on a
grid marks the field failed with the offending fraction recorded; values are
never masked, clipped, or interpolated. `field_or_raise` refuses to serve
non-finite fields to downstream consumers.

## 5. Energy conditions and observers

`forge_validation.energy_conditions` evaluates NEC/WEC/SEC/DEC over:
an Eulerian observer field (full grid — also yields the heatmap energy
density), plus per-point sampled timelike and null observers built from a
Gram–Schmidt orthonormal tetrad with seeded random boosts (rapidity ≤ 2).

Because the conditions quantify over *all* observers, sampling can only
return: `confirmed_violation` (counterexample found), `no_violation_detected`
(explicitly **not** a proof), `inconclusive` (sparse/dirty sampling), or
`failed`. That four-way distinction is preserved through the API and UI.

## 6. Solver-backend interface

Backends behind stable seams:

* **Symbolic** — `compute_geometry(matrix, coords, simplify_level,
  compute_kretschmann) -> GeometryResult`. Any future backend (e.g. a
  Cadabra- or xAct-based worker) must return the same `GeometryResult`
  contract and pass the identical validation suites.
* **Symbolic, independent (v0.4, B-2)** — `compute_frame_geometry(...) ->
  FrameGeometry` in `packages/forge_verify`: the same physics by an
  independently derived orthonormal-frame route (tetrad → anholonomy
  coefficients → rotation coefficients → curvature), sharing no computation
  code with the pipeline above. It exists to be *compared*, not preferred:
  `forge_verify.compare` produces the cross-backend record, and
  `ValidationResult.independently_verified` is set only from a conclusive
  agreement. Same CAS on both sides — the honest scope of that independence
  is stated in docs/validation-report.md §9.1 and quoted into every record.
* **Numerical** — `evaluate_on_grid` / `evaluate_matrix` over a `GridSpec`.
  NumPy today; JAX is the intended GPU backend (workers already advertise
  `backends` capability, and `worker_numerical.capabilities()` detects JAX
  when present).

A result is not trusted because a solver completed: trust comes from the
validation suites (§8), the cross-backend comparison above, and — still
future work — quorum across independent *workers* (§9, B-14).

## 7. Persistence and provenance

Every experiment writes a self-contained bundle:

```
experiments/<id>/
  manifest.json    spec + spec_hash, source commit, image digest,
                   dependency versions, timings, warnings, artifact checksums
  metric.json      full metric definition (content-hashed)
  expressions.json symbolic results (sympy srepr)
  validations.json known-answer results with residuals and evidence
  cross_backend.json  independent-backend comparison record (B-2): per-quantity
                   verdict, the equivalence method that decided it, and the
                   honest statement of how independent the backends are
  energy_conditions.json, arrays/*.npz   (when a grid was requested)
  summary.md       human-readable report
```

Reproducibility contract: same spec hash ⇒ byte-identical
`expressions.json` (verified in the integration suite). The DB stores the
queryable projections; the bundle is the archival record. `metric_hash` is
pinned at submission — if the on-disk definition changes, the run refuses.

## 8. Validation strategy

Five test layers (all in CI scope):

1. **Unit** — parser security, loader schema, pipeline on analytic cases
   (2-sphere curvature, Rindler flatness — nonzero Christoffels with zero
   Riemann catches sign errors).
2. **Known-answer validation** (`tests/validation`) — per-family suites in
   `forge_validation.suites`:
   * Minkowski: all five tensors identically zero (exact, tolerance 0).
   * Schwarzschild: vacuum identities exact; Kretschmann ≡ 48M²/r⁶ exact.
   * Alcubierre: pipeline Eulerian energy density vs Alcubierre 1994 eq. 19
     at 64 seeded pseudo-random points, rtol 1e-8 (measured ~1e-13);
     negative-energy presence; NEC+WEC `confirmed_violation` on grid.
   * Natário: zero-expansion θ ≡ 0 proven symbolically (with sin/cos(θ)
     abstracted to avoid polar-axis Piecewise artifacts); WEC violation.
3. **Cross-backend** (`tests/validation/test_cross_backend.py`, v0.4) — the
   independent frame backend must first reproduce the same known answers
   standing alone (`test_independent_backend.py`), then agree with the
   coordinate pipeline on the trusted library. Negative controls are part of
   the suite: knowingly-different geometries, a one-character g_tt typo, and
   a near-tie that must come back `inconclusive` rather than `agree` — a
   referee that cannot fail proves nothing. Warp-metric comparisons are
   `slow`-marked (≈19 s Alcubierre, ≈50 s Natário).
4. **Integration** — full API path: submit → compute → persist → validate →
   export → rerun with checksum comparison; hostile-input rejection.
5. **Convergence** — resolution-doubling drift of the Alcubierre minimum
   energy density (<2% at finest level), plus a *negative control*: an
   under-resolved σ=40 wall must show detectable drift, guarding against
   convergence checks that always pass.

Tolerances are declared in code (`SYM_TOL = 0`, `NUM_RTOL = 1e-8`) and echoed
in every `ValidationResult`.

Matter Forge (v0.2) adds its own layers to the same structure: Casimir
literature benchmarks and consistency identities (`tests/unit/test_casimir.py`),
compiler determinism and physics rejection (`tests/unit/test_matter_compiler.py`),
seeded mutation/lineage reproducibility (`tests/unit/test_mutations.py`),
classical known-answer cases (`tests/validation/test_matter_classical.py`),
and the HTTP vertical path (`tests/integration/test_matter_api.py`) — results
summarized in docs/validation-report.md §5–6.

## 9. Distributed-computing preparation (design, not v0.1 scope)

Already in place: immutable specs with `spec_hash`, deterministic seeds,
artifact checksums, worker identity + capability advertisement, per-task time
and memory limits, `acks_late` retry semantics. Planned (v0.2+): signed job
manifests, duplicate assignment with quorum comparison of artifact
checksums, and reputation tracking for incorrect workers. The bundle format
was designed so two independent workers' outputs are directly comparable.

## 10. Security model (summary — see docs/threat-model.md)

Metric definitions are untrusted input. The restricted parser tokenizes
before SymPy ever sees a string and rejects any name outside the declared
symbol set, any attribute access, subscripts, assignments, lambdas, or string
literals; expression size and file size are capped; the JSON Schema bounds
structure. Workers run as non-root in containers with task time/memory
limits. `srepr` expressions are only ever loaded from bundles written by this
deployment's own symbolic worker.

**Operator authentication** (2026-07) covers the HTTP surface: local accounts
with `scrypt` passwords, database-backed sessions (revocable *now*, which a
signed cookie cannot be), bearer tokens for scripts, and three roles —
`admin` / `member` / `viewer`. Required unless `FORGE_AUTH=off`, and a
misconfigured value fails **closed**. Every version row records the proven
identity as `<username> via <action>`, so the self-declared `decided_by`
field is provenance beside authentication rather than instead of it. Worker
agents are unaffected: they authenticate with certificate-signed requests,
which is stronger, and their endpoints stay exempt.

What this is *not*: TLS. Sessions and tokens travel in the clear over plain
HTTP, and the compose stack still binds every interface by default — restrict
it or front it with a terminating proxy (`docs/limitations.md` #13).

## 11. Matter Forge (matter plugin — see the note at §4)

The physically parameterized configuration subsystem — full design in
[docs/matter-forge-design.md](docs/matter-forge-design.md). Summary of its
architectural position:

* `packages/forge_matter` (entities, materials DB, genome→phenotype
  compiler, ideal-plate Casimir module, Gate-2 classical models, staged
  solver funnel, versioned mutation operators) — pure, no `apps` imports.
* `apps/coordinator/matter_runner.py` — funnel execution + the same
  checksummed bundle contract as metric experiments (`matter-*` bundles).
* `apps/api/matter.py` — `/api/v1/matter/*` router; Gates 0–2 run inline
  (sub-second analytics), Gate 3+ and campaign execution return explicit
  `not_implemented`/501 responses gated on backlog items B-2, B-5, B-7,
  B-13, B-18.
* Persistence: `matter_configurations` + `matter_analyses` tables (Alembic
  revision `e31bc27bcb6c`), full lineage via `parent_ids` + mutation
  history.
* Confidence classification C0–C6 on every contribution and effect; the
  five-part energy account (local vacuum / integrated vacuum / rest /
  support / total) is embedded in every result that reports a negative
  local quantity.

## 12. Worker Fabric (v0.3)

Managed, heterogeneous, resource-aware distributed execution — full design
in [docs/worker-fabric-design.md](docs/worker-fabric-design.md), wire
protocol in [docs/fabric-protocol.md](docs/fabric-protocol.md), operations
in [docs/fabric-runbook.md](docs/fabric-runbook.md). Architectural summary:

* `packages/forge_fabric` is pure (entities, enforced state machines,
  Ed25519 CA/certs/signatures with replay protection, one-time hashed
  enrollment tokens, schedulable-capacity accounting, two-phase
  filter/rank scheduler, capability self-tests, telemetry rate limiting).
* Control plane vs data plane: agent API (`/api/v1/agents/*`,
  certificate-signed, outbound-only) is a separate router from the admin
  API (`/api/v1/workers`, `/jobs`); artifacts move via scoped short-lived
  upload tokens to a staging area (object storage is F-8).
* Local-first, not local-only: the coordinator host auto-registers as a
  WorkerHost with control-plane reserves and must pass self-tests like any
  other host before it is schedulable. Existing eager/Celery execution
  paths are untouched.
* Scientific integrity preserved: worker-reported completion is evidence,
  not verdict — the coordinator verifies checksums and re-runs known-answer
  validation before an attempt reaches `completed`; attempts are
  append-only; verification anti-affinity (`different_host`/`_backend`/
  `_architecture`) is a hard scheduling filter.
* Persistence: `fabric_worker_hosts`, `fabric_capabilities`, `fabric_jobs`,
  `fabric_attempts`, `fabric_leases`, `fabric_events`,
  `fabric_enrollment_tokens` (Alembic revision `c2608b583cd3`).

## 14. Plugin architecture (platform split, 2026-07)

Phase 2 of the platform split (`docs/platform-split-plan.md`, PRs #47–#60)
separated the platform from its experiment domains *in place*: Forge provides
the universal machinery for structured investigation, SAGE provides governed
planning and reasoning, and the geometry/matter domains are plugins that
contribute capabilities through `forge_sdk`.

**Registry.** `apps/plugins/registry.get_registry()` builds one process-wide
`PluginRegistry`: the two in-repo plugins register explicitly, external
plugins arrive via `forge.plugins` entry points. Every per-plugin step runs
under failure isolation — a broken manifest, incompatible version range,
raising register hook, or refused contribution disables that plugin (with
the error surfaced in `/api/v1/health` and Admin) and never blocks startup.
`FORGE_PLUGINS_DISABLE=<id,…>` is the operator override.

**Contribution points** (each collision-checked, withdrawn on disable):

| contribution | consumed by |
|---|---|
| `add_api_router` | API shell mounts active plugins' routers |
| `add_sage_tool` | SAGE dispatch; specs sync into the closed server-side allowlist before any policy decision (a plugin can add tools, never shadow a core tool or another plugin's) |
| `add_selftest_suite` | fabric worker validation; the core baseline suite (`baseline-cpu-v1`) keeps a pluginless fabric able to validate workers |
| `add_task_type` | generic Celery workers + registry-driven queue routing |
| `add_persistence_metadata` | SQLite dev bootstrap + Alembic autogenerate (table names and the unified migration history are unchanged) |
| `add_sage_pack` | role-prompt composition: domain expertise joins the instruction half, covered by the recorded prompt hash |
| `add_experiment_protocol` | the governed loop: how this domain submits an arm, checks it exists, verifies its evidence, and compares arms (backlog P-4) |

**The governed loop is domain-neutral.** `sage_runtime` drives the
protocol a plan's domain supplies: it owns the state machine, reserve-first
idempotency, human gates, decisions, budgets and audit; the plugin owns what
"run an arm" and "compare arms" mean. A plan is a baseline arm plus one or
more candidates, each carrying a payload the platform never reads inside. So
a domain that can express its experiment as *arms to compare* can run a
research program, with no platform change.

**Conformance.** `python -m forge_sdk.testing --all` checks installed
plugins against the contract: manifest validity, platform-range
compatibility, registration in isolation, well-formed contributions of every
kind, and — checked on a throwaway registry — that disabling the plugin
withdraws everything it added. Failures mean the platform will disable or
mis-handle the plugin; warnings are legal-but-suspect (no owner, an
unnamespaced queue name, a generic table name, a tool declared without a
handler). Exit status is non-zero only for failures unless `--strict`.

**UI.** The SPA is a shell (`js/shell.js` router + `ForgeUI` registration,
`js/views-core.js` Home/Admin/SAGE) plus plugin view modules
(`js/plugins/*.js`) that register sections, panes, and legacy hashes;
`ForgeUI.boot()` hides sections whose plugin is disabled.

**Behavioral requirement, tested end to end:** the platform starts and
serves its shell, health, fabric, SAGE, and persistence with *no* domain
plugin active, across API (`test_plugin_wiring.py`), fabric selftests, UI
(CDP scenarios), and the store bootstrap.

**Phase 3 (complete, 2026-07-29).** The domains live in
[forge-experiments](https://github.com/woody9k/forge-experiments) as the
`forge-experiments` distribution, which depends on `forge-platform` and
declares its plugins as `forge.plugins` entry points. This repository ships
no physics: no metric library, no tensor pipeline, no matter models. A
platform install with no plugin serves its shell, API, fabric, SAGE and
persistence; installing the plugins adds the domains with no platform
change.

One seam lets platform code reach an installed plugin *by name*, resolved at
runtime and failing loudly when the plugin is absent. Two others were
deleted, both because they turned out to be bugs rather than untidiness:
`apps/coordinator/domain_store.py` with P-4 (the governed loop and evidence
verification go through the plugin-supplied `ExperimentProtocol`), and
`apps/agent/{suites,main}.py` with P-3 — they named `forge_geometry` in two
literal strings, so a new plugin's self-test suites were invisible to every
agent and every fabric job was assumed to be a geometry experiment.

| seam | why it exists |
|---|---|
| `apps/mcp/resources.py` | the MCP resource surface reads geometry records through the plugin that owns them |

Everywhere else the platform meets a plugin through a *contract*: the
`forge.plugins` entry point for coordinator-side contributions, and
`forge.worker` for the two things a Worker Fabric agent needs — self-test
suites and job executors — which a host with no database can import.

Installing plugins is an operator act (`pip install`), on coordinators and
on worker hosts alike (`agent-install.sh --plugin <spec>`) — it is arbitrary
code running as the Forge process, so it is deliberately not something the
coordinator pushes to the fleet. Doing it from the UI is designed but still
unbuilt: authentication shipped in 2026-07 and removed the *stated* blocker,
but source allowlisting, signature verification and schema-arrival semantics
have no answers yet. See `docs/plugin-installation-design.md` and backlog P-7.

## 15. Substitution decisions (spec allows, rationale required)

| spec suggestion | v0.1 choice | rationale |
|---|---|---|
| Celery/Dramatiq/RQ | **Celery + Redis** | routing, retries, time limits, introspection out of the box |
| React + TypeScript UI | **static SPA (vanilla JS)** | v0.1 needs a restrained scientific UI; React build tooling deferred to v0.2 with the visualization expansion |
| Plotly/Three.js | **canvas heatmap** | one 2-D diverging heatmap with full metadata beats a chart library dependency for v0.1's single visualization |
| Object storage | **shared volume** | single-host deployment; the bundle layout is storage-agnostic, MinIO/S3 is a drop-in v0.2 change |
| JAX numerical backend | **NumPy now, JAX seam prepared** | grid sizes in v0.1 don't justify GPU; capability advertisement and backend enum already model it |
| PostgreSQL | **PostgreSQL in compose; SQLite for local dev/tests** | identical SQLAlchemy schema; explicit via DATABASE_URL, never automatic |
