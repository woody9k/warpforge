# Platform split plan: Forge Platform / Forge Experiments

Status: **Phases 1–3 complete (Phase 3 landed 2026-07-29, PRs #62–#66 and
forge-experiments #1–#2). Phases 4–5 (conformance hardening, compat-shim
cleanup) remain — tracked as the P-series in docs/backlog.md.**

Originally the Phase 1 deliverable — architecture assessment,
migration map, dependency rules, plugin contract proposal, and risk register
for separating the platform (Forge Core + SAGE + SDK) from the experiment
domains (Geometry, Matter), grounded in an import-level inventory as of
2026-07-27 (v0.4, 509 tests; 590 after Phase 2). §6 records per-phase
outcomes and deviations; the P-series in docs/backlog.md tracks Phase 3+
work.

Guiding rule for every classification below:

> Forge provides the universal machinery for structured investigation. SAGE
> provides agentic planning and reasoning. Experiment plugins provide
> domain-specific expertise, instruments, processing, workflows, and
> visualizations. Forge must remain operational with no plugin installed and
> with SAGE disabled.

---

## 1. Architecture assessment

### 1.1 Current shape *(as surveyed in Phase 1, 2026-07-27 — historical)*

Monorepo, single distribution (`metric-forge`), strict `apps → packages`
dependency direction (verified — no package imports an app). Nine packages,
seven apps, one vanilla-JS SPA, one SQLAlchemy store with a single Alembic
history, and a data tier of bundled metric YAML (`metrics/`), JSON Schemas
(`schemas/`), and SAGE role prompts (`prompts/sage/`).

Measured inter-package import graph (grep over `packages/`):

```
forge_domain      → (nothing)
forge_math        → forge_domain
forge_metrics     → forge_domain
forge_validation  → forge_domain, forge_math, forge_metrics, forge_verify
forge_verify      → (nothing; deliberately independent of forge_math)
forge_matter      → forge_domain, forge_metrics (restricted parser only)
forge_scoring     → forge_domain
forge_fabric      → forge_domain, forge_math, forge_metrics (selftests.py only)
forge_sage        → forge_domain
```

### 1.2 What is already clean (preserve, do not churn)

- **`forge_sage` imports only `forge_domain`.** SAGE core already does not
  import geometry or matter packages. The prompt's required direction — SAGE
  depends on Forge contracts, never on domain plugins — is 90% true at the
  package level today.
- **`forge_fabric` is domain-clean except one file** (`selftests.py`, §1.3.4).
  Worker/job/lease state machines, CA, enrollment, scheduling, rate limiting
  are all domain-neutral.
- **`forge_verify` imports nothing** — its independence from `forge_math` is a
  scientific-integrity feature (B-2 geometry path) and must survive the move
  intact: both packages land in the geometry plugin, still not importing each
  other.
- **`apps → packages` direction holds everywhere.**
- **The no-key / no-network / no-MCP-SDK test posture** (mock provider as the
  CI spine) is exactly the "Forge runs without SAGE providers" property the
  target architecture wants. Keep it in both repos.
- **The deliberate gates** (matter campaign execution returns 501 behind
  B-2/B-5/B-7/B-13/B-18; no autonomous search path into trusted storage) are
  policy, not accident. They move *with* the matter plugin and stay closed.

### 1.3 Misplaced responsibilities (the real work)

These are the coupling points, in decreasing order of structural importance.

1. **`forge_domain/entities.py` is not domain-neutral — it is mostly the
   geometry domain.** `MetricDefinition`, `GridSpec`, `ObserverSpec`,
   `EnergyConditionConfig`, `Experiment` (metric-shaped), `ComputationResult`,
   `ValidationResult`, `CandidateScore` are spacetime-geometry concepts living
   in the package everything else treats as "core." Genuinely neutral content:
   `ResultQuality`, `ExperimentStatus`, `ValidationStatus`, `UnitsMode`,
   hashing helpers. This single file is why every package "depends on core"
   while actually depending on the geometry domain. Splitting it is the
   highest-risk change in the plan (hashing and bundle formats derive from
   these models — see risk R1).

2. **`forge_sage/tools.py` hardcodes the domain tool registry.** SAGE core
   ships `list_metrics`, `get_matter_configuration`,
   `submit_geometry_experiment`, `create_matter_configuration`,
   `mutate_matter_configuration`, `submit_matter_analysis` as static
   allowlist entries. The *mechanism* (ToolSpec, RiskClass, role scoping,
   allowlist-before-model) is core; the *entries* are plugin contributions.

3. **`apps/coordinator/sage_tools.py` imports `forge_matter` and
   `forge_metrics` directly** (materials DB, mutation operators, builtin
   metrics). SAGE tool *implementations* are welded to the two domains.
   `sage_runtime.py:490` also imports `MatterAnalysis`.

4. **`forge_fabric/selftests.py` imports `forge_math` + `forge_metrics`.**
   Worker validation is defined as "can you reproduce geometry known-answer
   results" — core infrastructure depending on a domain. With no plugin
   installed, no worker could ever leave `validating` (this generalizes the
   already-known F-14). Core needs a domain-neutral selftest contract plus a
   built-in baseline suite; plugins register capability-specific known-answer
   suites.

5. **`apps/api/main.py` owns geometry endpoints.** `/api/v1/metrics*` and
   `/api/v1/experiments*` live in the core app module while matter/fabric/sage
   are routers. Geometry should be a mounted router like everything else —
   then a plugin-contributed router.

6. **`apps/coordinator/runner.py` *is* the geometry pipeline** (symbolic
   pipeline orchestration, `SIMPLIFY_OP_BUDGET`, energy-condition validation),
   and `matter_runner.py` is the matter pipeline. Both are domain pipeline
   stages executing on core orchestration (Celery/eager plumbing, bundles,
   provenance — which are core).

7. **`apps/mcp/tools_geometry.py` and `tools_matter.py`** are domain modules
   inside the core MCP adapter (`server.py`, `resources.py`, `_core.py`,
   `tools_fabric.py`, `tools_research.py` are platform).

8. **All six SAGE role prompts (`prompts/sage/*.md`) contain domain
   vocabulary** (warp/metric/matter/energy-condition terms). Role identity
   (planner, skeptic, …) is SAGE core; domain expertise belongs in a
   plugin-supplied SAGE domain pack that core composes into the prompt.

9. **`forge_scoring` claims to be a framework but is warp-domain.** The score
   vector components (`negative_energy`, `causal_horizon`, `singularity`,
   `tidal_force`) and weights are warp-candidate-specific. Split: the
   *invariant* (full score vectors stored, Pareto not scalar fitness, scoring
   never gates validation) is a core principle + storage concern; the scoring
   *function* is geometry-plugin content.

10. **`apps/web/static/app.js` is a 1,757-line monolith** mixing shell
    (hash router, nav, API client, polling), core views (Home, Admin, SAGE),
    and domain views (geometry experiment builder/heatmap, matter tables).

11. **`apps/coordinator/store.py` mixes core and domain tables on one
    `DeclarativeBase` and one Alembic history.** Core: `fabric_*`, `sage_*`,
    `workers`. Domain: `metrics`, `experiments`, `computation_results`,
    `validation_results`, `candidate_scores`, `matter_configurations`,
    `matter_analyses`.

12. **Data/config tiers are domain-owned but repo-rooted:** `metrics/` YAML
    and per-metric default grids → geometry plugin; `schemas/metric-definition`
    → geometry; `schemas/matter-*` → matter; `docker/app.Dockerfile` COPY list
    hardcodes them (known gotcha).

### 1.4 Concept mapping — the prompt's primitives vs. what exists

The target vocabulary largely already exists under v0.4 names. **Per the
"no broad renaming" constraint, we map rather than rename**; the SDK contracts
use the neutral names, existing entities keep theirs, and
`docs/canonical-model.md` records the correspondence.

| Forge primitive | Exists today as | Notes |
|---|---|---|
| Project / Investigation | `SageProgram` | today SAGE-owned; becomes Forge-core-owned state SAGE reads/writes through services |
| Question / Hypothesis | `SageHypothesis` | same |
| Experiment | `Experiment` (geometry), `MatterAnalysis` | envelope is core; payload is domain |
| Run | `ExecutionAttempt`, SAGE research/model runs | attempt provenance snapshot is core (keep the no-join-back property) |
| Instrument | worker host + `RuntimeCapability` | fabric = instrument registry/lifecycle |
| Action | SAGE tool invocation (allowlist, risk class) | core mechanism, plugin entries |
| Observation | `ComputationResult`, `ValidationResult` | needs the envelope/payload split (§5.3) |
| Artifact | experiment bundles + fabric artifacts | checksummed, provenance-carrying — already core-shaped |
| Evidence / Finding / Decision | `SageEvidence`, `SageClaim` (1–6 ladder), `SageDecision` | already neutral |
| Knowledge | `sage_memory` | core |
| Provenance | `provenance.py`, bundle checksums, audit events | core |
| Agent | SAGE roles (planner/skeptic/…) | core |

Items from the generic brief with **no corresponding code**: radar, antennas,
RF waveforms, Vision. Nothing to do; recorded here so their absence is a
documented fact, not an oversight.

---

## 2. Proposed split — target repository trees

Adapted to this codebase's existing conventions (flat `packages/` + `apps/`,
not the brief's illustrative `core/…` layout — architectural ownership over
directory spelling).

### 2.1 Forge Platform (this repository, refocused)

```
forge/                          # current WarpForge repo; dist names: forge-platform, forge-sdk
├── packages/
│   ├── forge_domain/           # SLIMMED: neutral enums (ResultQuality, statuses),
│   │                           # hashing, envelope models (Observation, Artifact,
│   │                           # Run, provenance records)
│   ├── forge_sdk/              # NEW: plugin contract — manifest model, registry,
│   │   │                       # extension-point protocols, conformance harness
│   │   ├── manifest.py         # PluginManifest (pydantic), compatibility rules
│   │   ├── registry.py         # entry-point discovery, failure isolation
│   │   ├── observations.py     # envelope + payload-schema registration
│   │   ├── artifacts.py        # artifact-type registration
│   │   ├── instruments.py      # capability + selftest-suite registration
│   │   ├── pipelines.py        # pipeline-stage / runner registration
│   │   ├── actions.py          # SAGE ToolSpec contribution (risk class, roles)
│   │   ├── ui.py               # nav entry + static-mount + view registration
│   │   ├── sage_packs.py       # domain knowledge pack contract
│   │   ├── expressions.py      # restricted expression parser (from forge_metrics.parser;
│   │   │                       # security boundary → platform review; see D3)
│   │   └── testing/            # conformance test harness for plugin authors
│   ├── forge_fabric/           # unchanged minus selftests.py (becomes contract +
│   │                           # built-in baseline suite; domain suites register)
│   ├── forge_sage/             # unchanged minus static domain tool entries;
│   │                           # + pack composition for role prompts
│   └── forge_scoring/          # score-vector storage invariants only (see D4)
├── apps/
│   ├── api/                    # main.py (app shell, health, plugin router mounting),
│   │                           # fabric.py, agents.py, install.py, sage*.py
│   ├── coordinator/            # store.py (core tables), provenance.py,
│   │                           # fabric_runtime.py, sage_* services,
│   │                           # pipeline orchestration (extracted from runner.py)
│   ├── agent/  worker_*/  queue_app.py  mcp/   # mcp: server, resources, core tools
│   └── web/static/             # shell: router, nav, API client, Home/Admin/SAGE views,
│                               # plugin view registration
├── prompts/sage/               # role prompts, de-domained; packs supply domain text
├── docs/                       # platform docs + canonical-model.md, plugin-contracts.md,
│                               # sage-architecture.md, migration-guide.md
├── scripts/                    # forge-*.sh, gh-runner, agent installers
└── tests/                      # core unit/integration incl. "no plugins" and
                                # "example plugin only" end-to-end loops
```

### 2.2 Forge Experiments (new repository)

```
forge-experiments/              # dist: forge-experiments (extras per plugin)
├── docs/                       # plugin-authoring guide + per-topic docs (brief §16)
├── plugins/
│   ├── geometry/               # capability plugin; Matter depends on its public API
│   │   ├── forge_geometry/     # NEW package: geometry entities extracted from
│   │   │   │                   # forge_domain (MetricDefinition, GridSpec, …)
│   │   │   ├── capability.py   # the explicit Geometry Capability API surface
│   │   │   └── plugin.py       # manifest + registrations
│   │   ├── forge_math/         # moved verbatim
│   │   ├── forge_metrics/      # moved (parser relocated to SDK, see D3)
│   │   ├── forge_validation/   # moved verbatim
│   │   ├── forge_verify/       # moved verbatim (still never imports forge_math)
│   │   ├── runner/             # geometry pipeline stage (from apps/coordinator/runner.py)
│   │   ├── api/                # /api/v1/metrics*, /api/v1/experiments* router
│   │   ├── ui/                 # builder, heatmap, results views
│   │   ├── sage/               # geometry SAGE tools + domain pack + MCP tools_geometry
│   │   ├── metrics/            # bundled YAML definitions
│   │   ├── schemas/            # metric-definition.schema.json
│   │   └── scoring.py          # warp candidate scoring fn (from forge_scoring)
│   ├── matter/
│   │   ├── forge_matter/       # moved verbatim
│   │   ├── runner/  api/  ui/  sage/  schemas/
│   │   └── plugin.py           # manifest; campaign endpoint keeps its 501 gate
│   └── example/                # pendulum-lab: small, complete reference plugin
├── templates/                  # minimal-plugin/, simulation-plugin/, full-domain-plugin/
├── shared/                     # (initially empty — see D3; nothing pre-promoted)
├── integration-tests/          # matter/geometry API tests, SAGE §21 loop via plugins,
│                               # cross-plugin capability test (matter→geometry)
└── tools/                      # dev-loop helpers (editable install against local forge)
```

---

## 3. Repository migration map

Format: current path → repo :: destination — reason / notes.
"Refactor-first" = must change before moving; plain "move" = relocate as-is.

| Current path | Repo | Destination | Reason / migration notes |
|---|---|---|---|
| `packages/forge_domain/entities.py` (neutral parts) | platform | `packages/forge_domain/` | **Refactor-first (split file).** Keep `ResultQuality`, statuses, `UnitsMode`, hashing; add envelope models. Risk R1. |
| `packages/forge_domain/entities.py` (`MetricDefinition`, `GridSpec`, `ObserverSpec`, `EnergyConditionConfig`, `Experiment`, `ComputationResult`, `ValidationResult`, `CandidateScore`) | experiments | `plugins/geometry/forge_geometry/` | Geometry vocabulary. Preserve field names/hash inputs byte-for-byte (R1). |
| `packages/forge_math/` | experiments | `plugins/geometry/forge_math/` | Symbolic tensor pipeline. Move verbatim; carries the adjugate-inverse and `SIMPLIFY_OP_BUDGET` gotchas. |
| `packages/forge_metrics/` (loader, builtins) | experiments | `plugins/geometry/forge_metrics/` | Metric YAML loading is geometry. |
| `packages/forge_metrics/parser.py` | platform | `packages/forge_sdk/expressions.py` | **Decision D3.** Security boundary shared by two domains already; platform review. Geometry+matter import it from the SDK. |
| `packages/forge_validation/` | experiments | `plugins/geometry/forge_validation/` | Energy conditions, known-answer suites, cross-backend records. |
| `packages/forge_verify/` | experiments | `plugins/geometry/forge_verify/` | Independent verification backend. Invariant: still never imports `forge_math`. |
| `packages/forge_matter/` | experiments | `plugins/matter/forge_matter/` | Whole package is matter-domain. Its `forge_metrics.parser` import becomes an SDK import (D3) — no geometry dependency needed for parsing. |
| `packages/forge_scoring/` | split → **moved whole** | scoring fn → `plugins/geometry/scoring.py`; the planned core "invariants" half was never built | **Decision D4**, revised: the core half (backlog P-6) had no consumer and was closed unbuilt on 2026-07-30. |
| `packages/forge_fabric/` (all but selftests) | platform | unchanged | Domain-clean infra. |
| `packages/forge_fabric/selftests.py` | split | contract + baseline → platform; geometry suites → geometry plugin | **Refactor-first.** Risk R4; fixes the F-14 generalization. |
| `packages/forge_sage/` (all but static tool entries) | platform | unchanged | Already imports only `forge_domain`. |
| `packages/forge_sage/tools.py` domain entries | experiments | plugin `sage/` modules | Mechanism (ToolSpec/RiskClass/roles) stays core; entries registered via manifest. Risk R3. |
| `apps/api/main.py` geometry endpoints (`/metrics*`, `/experiments*`) | experiments | `plugins/geometry/api/` | **Refactor-first:** extract to router in-place, then move. Routes unchanged. |
| `apps/api/matter.py` | experiments | `plugins/matter/api/` | Router moves whole; 501 campaign gate preserved. |
| `apps/api/{fabric,agents,install,sage,sage_admin}.py`, `main.py` shell | platform | unchanged | Core API. |
| `apps/coordinator/runner.py` | experiments | `plugins/geometry/runner/` | **Refactor-first:** split generic orchestration (bundle writing, provenance, dispatch) from geometry stages. |
| `apps/coordinator/matter_runner.py` | experiments | `plugins/matter/runner/` | Same treatment. |
| `apps/coordinator/{store,provenance,fabric_runtime}.py`, `sage_*.py` | platform | unchanged | Core services. `store.py` sheds domain tables (R2); `sage_tools.py` becomes a dispatch layer over registered tools (R3). |
| `apps/coordinator/sage_tools.py` domain implementations | experiments | plugin `sage/` modules | The `forge_matter`/`forge_metrics` imports go with them. |
| `apps/{agent,worker_numerical,worker_symbolic}/`, `queue_app.py` | platform | unchanged | Execution infra; workers execute *registered* task types (geometry task impls move with the plugin). |
| `apps/mcp/{server,resources,_core,tools_fabric,tools_research}.py` | platform | unchanged | MCP scaffold + platform tools. |
| `apps/mcp/tools_geometry.py`, `tools_matter.py` | experiments | plugin `sage/mcp_tools.py` | Registered via manifest SAGE-extension hooks. |
| `apps/web/static/` shell + Home/Admin/SAGE views | platform | unchanged path | **Refactor-first:** carve app.js into shell + registered views. Keep `LEGACY_ROUTES`, hash router, `no-cache` mount. Risk R5. |
| `apps/web/static/` geometry + matter views | experiments | plugin `ui/` | Served via plugin static mounts + nav registration. |
| `metrics/*/` | experiments | `plugins/geometry/metrics/` | Bundled definitions incl. per-metric default grids (#43). |
| `schemas/metric-definition.schema.json` | experiments | `plugins/geometry/schemas/` | |
| `schemas/matter-*.schema.json` | experiments | `plugins/matter/schemas/` | |
| `prompts/sage/*.md` | split | de-domained role prompts → platform; domain text → plugin SAGE packs | **Refactor-first.** Risk R6 (mock-loop behavior). Docker COPY list must track (known gotcha). |
| `scripts/run_experiment.py`, `run_matter_demo.py` | experiments | respective plugins (console scripts) | Preserve CLI workflow via entry points. |
| `scripts/run_fabric_demo.py`, `run_sage_demo.py`, `forge-*.sh`, installers, gh-runner | platform | unchanged | `run_sage_demo.py` reworked to run against the example plugin. |
| `tests/unit/test_{pipeline,numeric,parser*,loader,energy_conditions,equivalence,frame_curvature}*` | experiments | geometry plugin tests | Parser tests follow the parser to SDK (platform). |
| `tests/unit/test_{casimir,matter_compiler,mutations}.py` | experiments | matter plugin tests | |
| `tests/unit/test_{fabric_*,sage_*,scoring}.py` | platform | unchanged | Scoring-fn tests move with the fn (D4). |
| `tests/validation/`, `tests/convergence/` | experiments | geometry plugin | Published-value known-answer suites are domain. |
| `tests/integration/test_{fabric_api,sage_api,sage_gateway*,sage_store,sage_memory,sage_quorum,sage_repeat,sage_idempotency*,schema_ownership,agent_installer,sage_mcp}.py` | platform | unchanged | Core loops re-pointed at the example plugin where they currently use matter. |
| `tests/integration/test_{matter_api,sage_slice,sage_geometry_tool,sage_evidence,end_to_end}.py` | experiments | `integration-tests/` | The §21 governed-loop slice becomes the flagship cross-repo integration test. |
| `docker/`, `alembic/` | platform | unchanged | Alembic splits version tables (R2); experiments repo owns plugin migration branches. |
| `docs/` design docs | split | platform docs stay; `matter-forge-design.md` + geometry content → experiments `docs/` | `ARCHITECTURE.md`, `limitations.md`, `backlog.md` updated in both. |

---

## 4. Dependency rules

| From \ To | forge_domain | forge_sdk | forge_fabric | forge_sage | apps (core) | geometry plugin | matter plugin | example plugin |
|---|---|---|---|---|---|---|---|---|
| **forge_domain** | — | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ |
| **forge_sdk** | ✓ | — | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ |
| **forge_fabric** | ✓ | ✓ (selftest contract) | — | ✗ | ✗ | ✗ | ✗ | ✗ |
| **forge_sage** | ✓ | ✓ (tool/pack contracts) | ✗ | — | ✗ | ✗ | ✗ | ✗ |
| **apps (core)** | ✓ | ✓ | ✓ | ✓ | — | ✗ (registry only) | ✗ (registry only) | ✗ |
| **geometry plugin** | ✓ | ✓ | ✗ | ✗ | ✗ | — | ✗ | ✗ |
| **matter plugin** | ✓ | ✓ | ✗ | ✗ | ✗ | ✓ **capability API only** | — | ✗ |
| **example plugin** | ✓ | ✓ | ✗ | ✗ | ✗ | ✗ | ✗ | — |

Prose form:

- **Allowed:** plugins → `forge_sdk` + `forge_domain`; SAGE → Forge contracts;
  core apps → core packages; matter → `forge_geometry.capability` (the one
  sanctioned cross-plugin edge, explicit and versioned).
- **Prohibited:** anything in the platform repo importing anything in the
  experiments repo; `forge_sage` importing any plugin; plugins importing
  `apps.*`, `forge_fabric`, or another plugin's internals (matter importing
  `forge_math`/`forge_verify` directly is a build error — only the capability
  API); `forge_domain` importing anything.
- **Enforcement:** an import-linter–style contract test in each repo's CI
  (platform: "no module imports forge_matter/forge_math/forge_metrics/
  forge_validation/forge_verify/forge_geometry"; experiments: "plugins import
  only forge_domain, forge_sdk, and declared capability APIs"). Added in
  Phase 2 so violations fail *before* the physical split.

---

## 5. Plugin contract specification (proposed)

Principles: small explicit contracts; registration + schemas over subclass
hierarchies; entry-point discovery, no dynamic-loading cleverness; the
manifest is data (pydantic model), validated at startup.

### 5.1 Discovery and lifecycle

- Plugins are ordinary installed distributions exposing a
  `[project.entry-points."forge.plugins"]` entry that returns a
  `PluginManifest`.
- Startup sequence per plugin, each step inside failure isolation
  (exception ⇒ plugin marked `disabled`, error recorded, platform continues;
  surfaced in `/api/v1/health` and the Admin UI): load manifest → validate
  (schema + Forge version-range compatibility) → register schemas → register
  extensions (tools, stages, routers, UI, selftests, packs) → health check.
- `FORGE_PLUGINS_DISABLE=<id,…>` env flag for operator override.
- Every experiment/run/attempt records the contributing plugin id **and
  version** in its provenance snapshot (extends the existing
  snapshot-not-pointer design).

### 5.2 Manifest fields

`identity` (id, display name, version, description, owner) · `compatibility`
(Forge version range, SDK contract version) · `dependencies` / optional
dependencies (incl. capability APIs consumed, e.g. `geometry-capability>=1`) ·
`permissions` required · `capabilities` provided · `observation_schemas` ·
`artifact_types` · `instrument_selftests` · `actions` (SAGE ToolSpecs with
declared RiskClass + roles) · `pipeline_stages` · `experiment_templates` ·
`ui` (nav entries, static mount, views) · `sage_packs` · `safety_policies`
(e.g. matter's campaign 501 gate) · `config_schema` · `migration_hooks`
(Alembic branch) · `health_check`.

### 5.3 Extension boundaries (ownership split)

- **Observations** — Forge owns the envelope (id, timestamps, source,
  program/experiment/run linkage, units mode, uncertainty, quality
  (`ResultQuality`), provenance, payload type + payload schema version);
  plugins own the payload and register its JSON Schema. Existing
  `ComputationResult`/`ValidationResult` become geometry payload types under
  the envelope — stored rows unchanged, envelope introduced additively (R1).
- **Artifacts** — Forge owns identity, checksum, storage ref, lineage,
  access, provenance (today's bundle machinery, unchanged); plugins register
  artifact types + metadata schemas.
- **Instruments** — Forge (fabric) owns registration, identity, lifecycle,
  health, leases, permissions, audit — all already true. New: the selftest
  contract. Core ships a baseline suite (environment/determinism probes) so a
  pluginless deployment can move a worker past `validating`; plugins register
  known-answer suites per capability; capability enforcement ties into B-13.
- **Pipeline stages** — Forge owns orchestration, I/O contracts, config,
  execution state, retries, lineage, reproducibility (bundles); plugins
  implement stages (geometry runner, matter runner). Coordinator re-verification
  of worker results (principle 6) is core and applies to every stage.
- **UI** — Forge owns the shell (router incl. `LEGACY_ROUTES`, nav, API
  client, caching behavior); plugins contribute nav entries + views via a
  registration endpoint (`/api/v1/ui/plugins` returning mounts) — no imports
  into shell internals.
- **SAGE extensions** — plugins contribute ToolSpecs (name, risk class,
  roles, JSON I/O schemas, handler) and **domain packs** (terminology,
  approved procedures, safety constraints, interpretation guidance, known
  failure modes, report templates) that SAGE core composes into role prompts.
  A pack is data loaded into SAGE Core, not an agent platform. **Security
  invariant (R3):** plugin-declared tools still pass through the core
  allowlist, risk-class policy, role scoping, budget, and audit trail —
  policy stays outside the model *and* outside the plugin; a plugin can add
  tools but cannot loosen gates, and installing a plugin is itself an
  audited, operator-approved act.

### 5.4 Testing requirements + conformance harness

`forge_sdk.testing` ships a harness a plugin author runs as one command
(`pytest --forge-conformance` or `python -m forge_sdk.testing <plugin-id>`):
manifest validation, schema validation, registration round-trip, lifecycle
(load/disable/reload), version-compatibility, pipeline contract (stage I/O +
reproducibility), tool contract (schemas + risk-class declared), permission
and safety-policy checks, UI registration, plus one end-to-end investigation
against an eager in-process Forge. The example plugin is the harness's
reference consumer and its own CI proof.

---

## 6. Migration phases

Matches the project's stacked-PR convention: each numbered item is one
reviewable PR (or a small stack), tests green at every merge, repo runnable
after every phase. Temporary adapters are named `_compat_*` and tracked in
`docs/backlog.md` for Phase 5 removal.

**Phase 1 — Discovery and classification** (this document). No code moves.

**Phase 2 — Boundaries in place — COMPLETE (2026-07-27, PRs #47–#60):**
plan+decisions #47; steps 1–10 below landed as #48 (geometry router), #49
(domain-entity split), #50 (forge_sdk + parser), #52 (plugin wiring), #53
(SAGE tools), #54 (fabric selftests), #55 (pipeline/task types), #56 (UI
shell), #58 (persistence ownership), #59 (SAGE packs), #60 (dependency
contracts); #51 was a stacked-PR merge recovery. Suite grew 509 → 590
not-slow, all boundaries live-verified (compose queue path, CDP UI
scenarios, real PostgreSQL, governed-loop demos).**
1. Extract geometry endpoints from `apps/api/main.py` into a router (pure
   mechanical move; routes unchanged).
2. Split `forge_domain.entities`: introduce `forge_geometry` package in-repo;
   re-export from `forge_domain` (`_compat_` shims) so imports keep working;
   byte-determinism + bundle tests prove hashes unchanged (R1).
3. Introduce `forge_sdk`: manifest model, registry, extension protocols;
   move the restricted parser to `forge_sdk.expressions` with a re-export shim.
4. Convert SAGE tool registry to core-mechanism + registered entries; wrap
   existing geometry/matter tools as the first registered plugins (in-repo).
   Policy tests prove the allowlist/risk gates are unchanged (R3).
5. Fabric selftest contract + core baseline suite; geometry suites become a
   registration (R4). Re-examine F-14 with the baseline suite in hand.
6. Pipeline-stage contract; `runner.py`/`matter_runner.py` re-homed behind it.
7. UI shell/view split of `app.js`; geometry+matter views registered. CDP
   click-through of all four tabs + the §21 loop (R5).
8. Store/Alembic ownership split — **implemented as metadata/code ownership
   only, deviating from the original "separate version tables" wording.**
   Model classes and accessors for plugin tables move to plugin-owned
   modules and reach the platform via `add_persistence_metadata`; table
   names, data, and the *unified* Alembic history are untouched. Rationale:
   every existing deployment's `alembic_version` already owns all tables,
   so splitting version tables now would require a stamp-bootstrapping
   migration with no Phase 2 payoff. The version-table split moves to
   Phase 3 (when plugin migrations physically leave the repo), where the
   bootstrap migration is unavoidable anyway. `postgres`-marked tests
   extended and re-verified against a live server (R2).
9. SAGE prompt de-domaining + first domain packs; mock-script goldens updated
   deliberately (R6).
10. Dependency contract tests (§4) turned on in CI.

**Phase 3 — Extract Forge Experiments — COMPLETE (2026-07-29).** Done as
history-preserving `git filter-repo` extraction into
`woody9k/forge-experiments`, two-dist packaging, `forge.plugins` entry
points, and a platform cutover that deleted 12,631 lines of domain code.
Deviations worth noting *at the time*: the platform still reached installed
plugins through three named runtime seams (domain_store, MCP resources,
agent suites) rather than being fully domain-blind, and per-plugin Alembic
version tables were deferred again.

**Both closed 2026-07-30.** P-4 deleted `domain_store` (the governed loop
and evidence verification drive a plugin-supplied `ExperimentProtocol`);
P-3 deleted the agent's pair (it named `forge_geometry` in two literal
strings, so every fabric job was assumed to be a geometry experiment); and
P-5 gave each plugin its own Alembic branch and version table. Only the MCP
resource surface still resolves a domain by name. Original plan text
follows.

**Phase 3 — Extract Forge Experiments.** Create `forge-experiments` repo
(history-preserving `git filter-repo` extraction of moved paths so blame and
identifiers survive); move geometry, matter, their tests, templates, example
plugin, authoring docs; platform repo drops them and the `_compat_` re-export
shims gain deprecation warnings; experiments CI installs `forge-platform`
(editable against a local checkout for dev — documented workflow, no publish
per change).

**Phase 4 — Harden.** Conformance harness finalized; compatibility checks
(Forge version range enforcement); failure-isolation tests (broken manifest,
raising register hook, incompatible version ⇒ platform still boots and
reports); example-plugin tutorial docs; cross-repo integration workflow on
the self-hosted runner; final validation report (§9 checklist).

**Phase 5 — Cleanup.** Remove `_compat_` shims and dead imports; final
`docs/limitations.md` / `backlog.md` / `ARCHITECTURE.md` / CLAUDE.md updates
in both repos; compatibility report.

---

## 7. Risk register

| # | Risk | Impact | Mitigation |
|---|---|---|---|
| R1 | **`forge_domain` split changes hashes/bundle formats.** Spec hashes and byte-identical symbolic artifacts derive from these models; existing bundles must stay readable and same-spec hashing stable. | Provenance integrity — the project's core promise | Split by re-homing classes without changing field names, ordering, or hash inputs; golden-bundle regression test (hash a stored sample bundle pre/post); shims keep old import paths through Phase 4. |
| R2 | **DB ownership split on Postgres.** SQLite suite can't see Postgres-only faults; `UnmanagedSchemaError` machinery and the `create_all`-vs-Alembic history are known traps; per-plugin version tables are new ground. | Data loss / stuck deployments | No table renames or data movement — only metadata ownership; extend `postgres`-marked tests to the split-version-table paths; verify against live compose stack per project convention. |
| R3 | **SAGE tool registration weakens the security posture.** Today's allowlist is static and reviewed; plugin-contributed tools could smuggle risk-class downgrades or bypass gates. | Governance regression — "policy outside the model" | Core policy validates and *caps* plugin declarations; gate approvals record tool provenance (plugin id+version); adversarial tests: plugin attempts to register an R0-classed write tool ⇒ rejected; mock §21 loop re-run unchanged. |
| R4 | **Worker validation without geometry.** Selftest contract must keep principle 6 (workers are evidence, not verdict) while allowing a pluginless fabric to validate workers. | Fabric unusable or over-trusting | Baseline suite is deterministic and coordinator-verified like any other; capability-scoped suites gate capability grants (B-13 alignment); F-14 re-tested both with and without plugins. |
| R5 | **UI regression from the app.js split.** Hash router, `LEGACY_ROUTES`, cache behavior, `loadSage()`/`sgDetail()` repaint coupling are all known foot-guns. | Shipped-but-invisible UI breakage | CDP click-throughs of every view and the browser-driven §21 loop before merge (project convention); `no-cache` mount and legacy-hash tests kept. |
| R6 | **Prompt de-domaining changes mock-loop behavior.** The §21 vertical slice is the CI spine; role-prompt edits shift model I/O and scripted mock expectations. | CI spine breakage / silent behavior drift | Treat prompt changes as behavioral: update `FORGE_SAGE_MOCK_SCRIPT` goldens in the same PR with explicit before/after notes; keep composed (role+pack) prompt snapshots under test. |
| R7 | **Two-repo development friction.** Editable-install dev loop, self-hosted CI for both repos, version compatibility matrix. | Velocity loss, drift | Documented local workflow (experiments repo `pip install -e ../forge`); compatibility range enforced by manifest checks; single runner serves both repos. |
| R8 | **Losing the no-key/no-network/no-MCP test posture** in either repo during moves. | Untestable-without-secrets CI | Posture tests (`test_sage_mcp.py`-style asserts) duplicated in both repos' CI from Phase 3 day one. |
| R9 | **Deliberate gates accidentally opened in transit** (matter campaign 501; promotion path). | Scientific-integrity regression | Gate behavior pinned by tests that travel with the matter plugin; manifest `safety_policies` makes the gate declarative and visible. |

Data-migration risk is deliberately low: no identifiers, table names, bundle
formats, or artifact paths change; "migration" is code ownership, not data.

---

## 8. Compatibility commitments

Preserved: all `/api/v1/*` routes (routers re-homed, paths identical); DB
table names and rows; bundle format, hashes, and existing `experiments/`
sample bundles; env flags (`FORGE_EAGER`, `FORGE_SAGE_*`, `FORGE_DATA_DIR`,
…); `forge-*.sh` operator scripts; UI hashes incl. legacy rewrites; the mock
provider CI spine; the 501 gates; agent enrollment/protocol (fabric untouched
at the wire level).

Changed (documented, migration path provided): installation becomes two
distributions (`forge-platform` + `forge-experiments`) — compose images
install both, so operators of the Docker stack see no difference;
`run_experiment.py`/`run_matter_demo.py` become plugin console scripts (same
CLI args); Python import paths for moved packages change after Phase 5 shim
removal (shims + deprecation warnings in between).

---

## 9. Decisions (confirmed 2026-07-27)

All six resolved with the owner; these are now plan commitments.

- **D1 — Distribution naming: RESOLVED.** Platform dists `forge-platform` +
  `forge-sdk`; experiments dist `forge-experiments`. The "Metric Forge"
  display name is inherited by the geometry plugin's UI contribution.
- **D2 — Repo mechanics: RESOLVED.** This repo stays the platform repo
  (history, CI runner, issues); experiments extracted via `git filter-repo`
  so moved files keep blame.
- **D3 — Restricted parser: RESOLVED.** Moves to `forge_sdk.expressions`
  under platform review; both domains consume it from the SDK.
- **D4 — Scoring: RESOLVED, generalized.** Each experiment plugin defines its
  own weights and measures of success or failure; the platform does not own
  any scoring semantics. Core keeps only the storage contract and invariants
  (full score vectors, Pareto not scalar fitness, scoring never gates
  validation) and may *apply* rules a plugin brings — declared via the
  manifest — without interpreting them. The warp scoring function and weights
  move to the geometry plugin as the first instance of that pattern.
- **D5 — Program/hypothesis ownership: RESOLVED.** No renames; tables and
  entity names stay. Service ownership moves under Forge core with SAGE as a
  client; mapping recorded in `canonical-model.md`. Renaming revisited only
  if S-9 forces a schema change anyway.
- **D6 — Celery workers: RESOLVED.** `worker_symbolic`/`worker_numerical`
  become generic task executors; plugins register task types.
  `/api/v1/experiments` behavior unchanged.
- **N/A noted:** the brief's radar/RF/antenna/Vision items have no
  corresponding code in this repository; nothing was classified for them.

## 10. Final validation checklist (gates the end of Phase 4)

1. Platform boots and serves shell/API/health with **zero plugins installed**;
   fabric validates a worker via the baseline suite.
2. Platform full loop with **only the example plugin**: create program →
   hypothesis → gated plan → run → observation → evidence → claim → report.
3. Platform runs with **SAGE absent/disabled** (no provider configured):
   experiments, fabric, artifacts, provenance all function.
4. `forge_sage` imports audited: contracts only.
5. Matter and geometry load as plugins; matter reaches geometry only via the
   capability API (import-contract test).
6. A deliberately broken plugin (bad manifest / raising hook / incompatible
   version) leaves the platform running with a clear diagnostic.
7. Pre-split sample bundles and a pre-split database open unchanged.
8. §21 governed loop passes in the experiments repo against installed
   platform dists.
9. Dependency contract tests green in both CIs; both suites keep the
   no-key/no-network posture.
