# Backlog — v0.2 and beyond

Ordered within each tier. IDs are stable for cross-referencing.

> **Matter Forge search gating.** Campaign execution
> (`/api/v1/matter/campaigns/{id}/start`) stays disabled until **B-2**
> (independent solver verification — *geometry path shipped in v0.4, matter
> path still open*), **B-5** (geodesic + tidal diagnostics — *numerics shipped
> 2026-08-01; not yet exposed or wired into scoring, so still a blocker*),
> **B-7**
> (quarantine/promotion workflow), **B-13** (worker capability enforcement),
> and **B-18** (proper-volume energy accounting) are complete. The API
> enforces this with 501 responses; see docs/matter-forge-design.md §9.

## Matter Forge tier (v0.2.x)

* **B-18 Proper energy-accounting conventions**: five-part account shipped
  in v0.2.0 (SI, flat background); remaining work is proper-volume
  integration on curved backgrounds and the ADM/Bondi question (U-4).
* **B-19 Gate 3 numerical field evaluation**: stress-energy grids for
  arbitrary component arrangements (reusing `forge_math.numeric`),
  weak-field metric perturbations, predicted instrument responses (§20
  instrument models), resolution studies → C3.
* **B-20 Electromagnetic path** (Milestone 3): analytical solenoid/toroid/
  plate models, Maxwell stress contributions, stored-energy and cooling
  estimates; numerical backend decision (UE-1/UE-2).
* **B-21 Casimir extended models**: finite conductivity (plasma/Drude),
  finite temperature, layered materials — each with its own
  literature-benchmark suite before exposure.
* **B-22 Campaign engine** (Milestones 5–6): grid/random strategies first,
  lineage-aware population management, Pareto fronts, motif tracking,
  human-guided branching. Blocked on the gating items above.
* **B-23 Geometry matching** (Milestone 7): target stress-energy import
  from Geometry Forge, weighted mismatch scoring.
* **B-24 3D configuration preview** in the web UI (component geometry,
  observation regions, gap structures).

## Tier 1 — trust and depth (next)

* **B-1 Numeric Kretschmann + curvature maps** for warp metrics (lambdify the
  unsimplified contraction; validates limitation #4) and invariant-based
  singularity classification near flagged regions.
* **B-2 Independent verification backend** — **shipped (v0.4)**, with one
  honest gap. `packages/forge_verify` is a second symbolic path derived
  independently of `forge_math.pipeline`: orthonormal tetrad → anholonomy
  coefficients → Ricci rotation coefficients → curvature, with no coordinate
  Christoffel symbols and no metric-matrix inverse. `forge_verify.compare`
  produces cross-backend comparison records (per-quantity verdict, the
  equivalence method that decided it, explicit epistemic status), and
  `forge_validation.cross_backend` turns them into `ValidationResult` rows,
  so `independently_verified` is now set from a real comparison instead of
  being permanently `False`. Runs by default for metrics inside the
  simplification budget; `FORGE_CROSS_VERIFY=1` forces it for warp metrics.
  **Remaining gap:** both backends use SymPy, so a bug *inside* SymPy is
  invisible to the pair — an actually-independent CAS (xAct/Cadabra) is
  still open. Knock-on effects:
  * **B-14 (quorum validation)** can now compare two *derivations*, not just
    two runs of the same code; what is still missing there is duplicate
    assignment to independent workers and reputation.
  * **SAGE claim level 4** (`INDEPENDENTLY_REPRODUCED`) has two of its three
    requirement keys satisfiable with real evidence — `independent_backend`
    and `comparison_within_tolerance`; `independent_host_or_architecture`
    still waits on F-9 (cross-architecture verification).
  * **Matter Forge C4** still needs the independent solver for the *matter*
    path (Casimir/classical models); B-2 covers the geometry path only.
  * **Campaign-engine gating**: B-2 is discharged as a blocker; execution
    stays 501 behind B-5, B-7, B-13 and B-18.
* **B-3 Automated cross-deployment reproducibility check**: rerun a bundle
  inside CI's Docker stack and diff artifact checksums automatically.
* **B-4 Assumption-aware simplification** (sympy `assuming` plumbing).
* **B-5 Geodesic tracing + tidal tensor** — *core shipped, not closed*
  (`forge_math/diagnostics.py` in forge-experiments, PR #10): `evaluate_tidal`
  / `evaluate_tidal_normalised` compute `E_μν = R_μανβ uᵃuᵝ` and its principal
  stretches, `trace_geodesic` integrates a worldline with `solve_ivp` and
  carries the norm drift as its own error estimate, and
  `schwarzschild_landmark_radii` gives the known-answer anchors.
  **The 4-velocity is validated** (`g(u,u) = -1`) rather than assumed — a
  5×-scaled observer silently returned a 20× tidal magnitude before that, and
  the vacuum trace check cannot catch it (`tr E = R_αβuᵃuᵝ` vanishes for *any*
  u in vacuum). Two independent adversarial reviews found twelve defects in
  the first cut; see the PR.
  Still open, and why the campaign gate stays shut: no API or UI surface, no
  Fermi-normal 1g-comfort figure, and nothing consumes it in scoring (B-16).
* **B-6 Natário component-table validation** via an orthonormal-frame
  conversion layer.

## Worker Fabric tier (v0.3.x) — the F-series

Shipped in v0.3.0: F-1 local worker normalization + placement, F-2
enrollment/identity/heartbeat, F-3 CPU capability self-tests + schedulability
gate, F-4 resource-aware scheduler + leases. Remaining:

* **F-5 Container runtime adapters** (docker-cpu, docker-cuda, signed images,
  digest pinning enforcement).
* **F-6 Full worker/job management UI** (fleet dashboard, telemetry streams,
  tag/role editors — v0.3.0 ships a functional minimal version).
* **F-7 Provisioning executors** (package install, NVIDIA Container Toolkit,
  reboot/rollback handling) — v0.3.0 is validation-only.
* **F-8 MinIO/S3 data plane** with retention (replaces the staging endpoint;
  identical credential contract).
* **F-9 Cross-architecture verification hosts** (ARM64) + comparison records
  + empirical GPU float64 tolerances (F-U4).
* ~~**F-10 Windows/WSL2 support.**~~ **Closed 2026-07-26** — native Windows agent confirmed end to end on physical hardware: enrollment, certificate issuance, self-tests, and a persistently daemonized agent sending steady heartbeats (limitations #26).
* **F-11 Signed agent updates** with staged activation and automatic rollback.
* **F-12 SLURM/BOINC/cloud gateways.**
* **F-13 Fabric metrics dashboards** (extends B-12).
* ~~**F-14 The coordinator's own local worker never becomes schedulable
  through `docker compose up` alone.**~~ **Fixed 2026-07-30.**
  `register_local_host()` self-enrolled the coordinator host (certificate
  issued, capabilities `DETECTED`) but nothing ever ran its self-tests —
  `apply_selftest_evidence` is only reachable from the remote-agent HTTP
  endpoint, and no process played that role. It sat at `state: validating`
  indefinitely (observed for hours across container restarts on 2026-07-26),
  so the default stack had **zero schedulable Worker Fabric capacity** while
  appearing to have some.

  Fixed by the first of the two candidate options, which is also what the
  fabric design already said: the coordinator host is "normalized into the
  same model, not special-cased" (worker-fabric-design §8), and
  self-enrollment was the special case. The compose stack now runs a
  `local-agent` service — an ordinary agent, same binary, same enrollment
  API, same self-test evidence — that gets its token from a single-use file
  the coordinator writes into `FORGE_DATA_DIR`
  (`FORGE_BOOTSTRAP_ENROLLMENT_TOKEN=1`, the compose default).
  Self-registration and `FORGE_DISABLE_LOCAL_WORKER` are gone with it.

  Verified live end to end on 2026-07-30: enrol → `pending_approval` →
  approve → `baseline_execution: ready` → `POST /api/v1/jobs` returns
  `scheduled`; a container restart resumes the same identity instead of
  re-enrolling against a consumed token. The host still requires **one human
  approval** on first boot — deliberately.

Unresolved: F-U1 mTLS termination (proxy vs in-process), F-U2 poll vs
LISTEN/NOTIFY offer delivery, F-U3 native-adapter sandboxing depth, F-U4 GPU
verification tolerances, F-U5 verification-host idle screening.

## SAGE tier (v0.4.x) — the S-series

SAGE (Scientific Agentic Guidance and Experimentation) is the autonomous
research-orchestration layer above Warp Forge. Governing rule: **SAGE chooses
what to investigate; Warp Forge decides what is valid.** Spec in
`docs/SAGEarchitecture/`.

Foundation shipped (this branch): pure `forge_sage` domain package (entities,
state machines, autonomy/risk policy, budgets, the 1–6 claim ladder, evidence
rules, tool allowlist, model-output schemas) + persistence + Alembic migration
`afd4a495a7c7` + `sage_idempotency` ledger. Remaining, in order:

* **S-1 Model gateway** — *shipped (mock + hosted Anthropic + local
  OpenAI-compatible providers)*:
  provider-neutral gateway with structured-output-or-failed-ModelRun, retries,
  timeout classification, circuit breaker, budget gating, token/cost/
  model-version provenance, and prompt hashes; deterministic mock is the
  default and the CI path. The `anthropic` provider (`FORGE_SAGE_PROVIDER=
  anthropic`, optional `[llm]` extra) adds structured output derived from the
  role's pydantic schema, refusal → rejected run, error classification, and
  priced usage. The `local` provider (`FORGE_SAGE_PROVIDER=local`,
  `FORGE_SAGE_LOCAL_BASE_URL` + `FORGE_SAGE_LOCAL_MODEL`, both required)
  closes the offline path: any OpenAI-compatible server (Ollama, LM Studio,
  llama.cpp, vLLM) over `httpx` — no vendor SDK, no new dependency — with
  a `json_schema` → `json_object` → unconstrained `response_format` ladder
  whose every demotion is *recorded* on the run, cost fixed at 0.0 while
  tokens are still charged to the budget, and the credential scrubbed from
  error text.
  **The local provider has now been run for real**, against LM Studio serving
  a 9B reasoning model, which is what found the ladder (it had sent
  `json_object` only — the one mode LM Studio always refuses) and the
  schema-reduction bug beneath it. **Remaining:** a live smoke run of the
  *hosted* provider, which has still never made a real request
  (limitations S1a), and a level-1 claim produced end to end by a local
  model — the loop reaches the skeptic and stops there for deployment
  reasons catalogued in limitations S1g. Multi-model routing/quorum landed
  separately as S-6.
* **S-2 Policy engine + read-only copilot** — *shipped*: coordinator-enforced
  autonomy (L0–L4), risk (R0–R5), role tool allowlists, program-status and
  loop-cap gates; 17 read tools + planner hypothesis proposal; `/api/v1/sage`
  with idempotent writes and the append-only `sage_tool_calls` audit
  (migration `e9d2b6f014c8`); prompt-injection fixtures.
* **S-3 Persisted research runtime** — *shipped*: `sage_runtime`/`sage_scheduler`/
  `sage_reconciler`; the full OBSERVE→…→PROMOTE/BRANCH/REJECT/PAUSE/STOP loop
  with a DecisionRecord per transition; the idempotency ledger doubles as the
  restart-safe resume map (no duplicate submissions); human gates for
  hypothesis review and plan approval (hash-bound — a changed plan hash
  invalidates approval, enforced in both the admin endpoint and the runtime);
  immediate pause; loop caps exhaust the program; admin surface
  (`/api/v1/sage-admin`) structurally separate from research identity.
* **S-4 Evidence/claim enforcement + vertical slice** — *shipped*: matter
  baseline + allowlisted mutation submitted as exactly two analyses through
  the real funnel/bundle path; coordinator re-verifies every artifact
  checksum, funnel status, and plan ownership (via the submission ledger)
  before any claim; evidence-linked level-1 claim with code-enforced ladder;
  full 15-step slice + restart/replay green in CI on the mock model.
  `submit_geometry_experiment` is now wired too: it runs through the same
  `runner.execute_experiment` path the human API uses, enforces the metric
  allowlist by content hash (fail-closed — an empty allowlist permits
  nothing), takes a caller-reserved experiment id so the reserve-first ledger
  holds it before the side effect, is audited through `call_tool`, and is
  re-verified by `sage_evidence.verify_geometry_experiment` (status, ledger
  ownership, every artifact checksum) before it can back a claim.
  **Remaining:** the runtime's `ExperimentPlan` shape is still
  baseline+mutation matter analyses, so the autonomous loop cannot yet *emit*
  a geometry step (a geometry plan kind is the follow-on);
  independent-verification request flow (needs B-2/F-9).
* **S-4b Level-2 claim promotion (repeat within tolerance)** — *shipped*:
  `apps/coordinator/sage_repeat.py` + `POST /api/v1/sage/claims/{id}/repeat`.
  Re-runs an approved, completed plan's two analyses through the same
  `analyze_and_bundle` path under a plan-derived seed, re-verifies the
  original *and* repeat bundles, and compares observables against a declared,
  recorded tolerance — arithmetically, with no model in the loop. Promotes
  level 1 → 2 through `assert_can_promote`; an out-of-tolerance or
  unverifiable repeat records counterevidence + critique + decision and
  contests the claim. Reserve-first and idempotent per plan.
  **Remaining:** level 3 needs a convergence study (a resolution-sweep plan
  kind plus a `passing_convergence_study` producer — depends on the numerical
  Gate 3 work); level 4 needs B-2 + F-9. Repeat-on-a-different-host would
  strengthen level 2 materially and is a natural F-series follow-on once the
  fabric can pin a job to a foreign architecture.
* **S-5 MCP adapter** — *shipped*: `apps/mcp/` serves the spec §13 surface —
  18 tools, 7 `warpforge://` resource templates, 6 versioned role prompts —
  over stdio behind the optional `mcp` extra (`pip install
  'metric-forge[mcp]'`), imported lazily so the package and the whole suite
  run without the SDK. Every tool is *statically* bound to one
  `(registry tool, role)` pair and dispatched through
  `sage_tools.call_tool`, so policy, the append-only audit, and the honest
  "not available in this phase" failure are identical to REST; the two
  operations with no registry tool (program creation, run step) call the
  same `apps/api/sage.py` handler objects. Writes reserve their id in the
  ledger before the side effect. **MCP is never admin identity**: no module
  in `apps/mcp` imports the admin surface, no tool name approves anything,
  and a test drives the whole surface with every admin entry point
  booby-trapped. **Remaining:** never exercised against a real MCP client
  (see limitations S5); spec tools bound to unimplemented registry entries
  (`matter.configurations.create`, `plans.create`, `claims.create`,
  `critiques.create`, `run.pause`) fail loud until their service impls land.
* **S-6 Multi-model routing + quorum** — *shipped*: `packages/forge_sage/
  routing.py` (pure) + the routing/quorum path in `apps/coordinator/
  sage_gateway.py`. `ModelPolicy.local_roles`/`frontier_roles`/`quorum_roles`
  now actually select the model — the fields were previously dead — with the
  provider/model behind each tier set by `FORGE_SAGE_LOCAL_PROVIDER` /
  `FORGE_SAGE_FRONTIER_PROVIDER` / `FORGE_SAGE_QUORUM_PROVIDERS` as
  `<provider>[:<model>]` specs. No default tier: an unassigned or
  doubly-assigned role fails loud. Spec §11's "persist every routing decision"
  is literal — routing (tier, the rule that chose it, provider spec, quorum
  id/index) is written on the `ModelRun` at creation, plus one `model_routing`
  `DecisionRecord` per invocation. A quorum asks N seats the identical prompt
  and combines **in code**: unanimity on a per-role *decision projection*
  (`QUORUM_RULE_ID = "unanimous-decision-projection/1"`), never a model
  adjudicating its own panel and never byte equality over prose. Three
  recorded outcomes — `consensus`, `divided` (every position preserved, no
  winner invented, raises so the loop stops for a human), `incomplete` (a
  failed seat is never combined away into a smaller quorum). N-way worst-case
  budget reservation before any provider is contacted; a quorum that cannot
  afford all N is refused rather than silently degraded. Tested entirely on
  mock providers (multiple `mock:<model>` seats scripted via the new
  model-qualified `"<role>@<model>"` script keys).
  **Remaining:** never run against live models (limitations S6) — in
  particular, whether two real frontier models agree on a projection often
  enough for unanimity to be practical is unmeasured; the projection field
  choices are hand-picked judgement (S6a); the archivist cannot participate
  (S6b); seats run sequentially and share a per-provider circuit breaker
  (S6c); reports live in DecisionRecord JSON with no indexed table or director
  UI for a divided panel (S6d) — a `sage_quorum_reports` migration is the
  obvious follow-on but was deliberately left out of this change. The runtime
  ships with `quorum_roles` empty, so no program is routed to a quorum until a
  director opts in.
* **S-7 Semantic research memory**: pgvector/embeddings over hypotheses,
  decisions, critiques, negative results (v0.1 uses Postgres text search).
* **S-8 SAGE UI** — *partially shipped*: the director tab covers programs,
  program creation, both human gates (approval queue + hypothesis review),
  run start/step with waiting/stop reasons, claim detail with verified
  evidence, the repeat → level-2 action with its reproduction report, and the
  decision trail. **Remaining:** research graph, timeline, dedicated
  model-runs/budget/policy views.
* **S-7 Semantic research memory** — *partially shipped*: similarity search
  over hypotheses, claims, critiques and decisions replaces the SQL `LIKE`
  scan, so a rephrased proposal surfaces the falsified work it duplicates
  (acceptance plan §12). A pluggable `Embedder` interface with a deterministic,
  keyless, numpy-only default (hashed word + character-4-gram vectors) and an
  opt-in hosted provider that fails loud rather than degrading; negative
  results weighted up explicitly; vectors held in a derived in-process cache
  so the source rows keep sole authority. **Remaining:** the default embedder
  is lexical, not meaning-aware — a paraphrase with disjoint vocabulary is
  missed (limitations S4); persistent vectors / pgvector and the schema for
  them (S4b); the hosted embedder unexercised against a live service (S4a);
  and spec §16's versioned program summary and contradiction detection.
* **S-8 SAGE UI** — *shipped*: the director tab covers programs, program
  creation, both human gates (approval queue + hypothesis review), run
  start/step with waiting/stop reasons, claim detail with verified evidence,
  the repeat → level-2 action with its reproduction report, and the decision
  trail; four per-program sub-views add the research graph (program →
  hypotheses → plans → experiments → claims → critiques with the evidence
  links as labelled edges), the chronological timeline (model runs, decisions,
  tool calls incl. denials, approvals, critiques, claims, run transitions),
  the model-run provenance table (provider, exact version, prompt path + hash,
  tokens, cost, latency, status, structured output), and budget/policy
  (limits vs. usage per dimension, autonomy level, risk policy, allowlists).
  **Remaining:** contradiction records are persisted but have no read
  endpoint, so they are the one graph node type that cannot be drawn — a
  `GET /programs/{id}/contradictions` read closes it.
* **S-9 Versioned scientific entities** — *shipped*: one append-only
  `sage_entity_versions` table (discriminated by `entity_type`, not four
  parallel `sage_*_versions` tables) records every substantive change to a
  program, hypothesis, plan, or claim, written inside `_sage_merge` so it
  cannot be forgotten and skipped for identical re-saves so replays do not
  inflate history. Read-only over `GET /api/v1/sage/history/…` and
  `GET /api/v1/sage/programs/{id}/history`. **Remaining:** database-level
  triggers (enforcement is application/ORM only — see limitations S2), a
  structured nested diff rather than top-level `changed_fields`, and
  versioning for critiques/approvals/contradictions if their payloads ever
  become mutable.

Not opened until scientific gates permit: campaign-scale autonomous search.

## Tier 2 — platform

* **B-7 Uploaded-metric quarantine workflow**: schema validation → symbolic
  sanity → numerical evaluation → convergence → independent rerun → human
  review gate → trusted library commit (the six-step promotion path from the
  spec, §15).
* **B-8 Parameter sweeps as first-class campaigns**: sweep spec → fan-out to
  N experiments → comparative dashboard (scoring components per point).
* **B-9 JAX numerical backend** with GPU workers (capability negotiation is
  already modeled); resolution studies on 3-D grids.
* **B-10 React/TypeScript UI** with Plotly: 3-D scalar fields, vector
  fields, geodesic paths, bubble-wall profiles, side-by-side experiment
  comparison.
* **B-11 MinIO/S3 object storage** for bundles; retention policy.
* **B-12 Observability**: Prometheus metrics (job duration, queue depth,
  cache hit rate, reproducibility rate), structured JSON logs with trace IDs
  end-to-end (partially present), Grafana dashboard in compose.
* **B-13 Worker capability enforcement** in the coordinator (reject jobs
  exceeding declared limits; limitation #15).
* ~~**B-25 Give Alembic sole ownership of the Postgres schema.**~~ **Done.**
  Reproduced against a real PostgreSQL first, which corrected the theory: the
  reported symptom (`DuplicateTable` on `sage_approvals` at `afd4a495a7c7`,
  `alembic_version` stranded at `c2608b583cd3`) is *not* what an unmigrated
  database produces — that collides on the very first migration
  (`candidate_scores`). It is what a database **already stamped at the
  pre-SAGE head** produces when a newer build opens it: `create_all` fills in
  only the missing tables, which are exactly the ones `afd4a495a7c7` was about
  to add. Both paths are now closed — `store.engine()` bootstraps SQLite only
  and raises `UnmanagedSchemaError` on a server database whose schema Alembic
  does not own. Regression cover in
  `tests/integration/test_schema_ownership.py`, marked `postgres` and run in
  CI against a service container (it fails rather than skips when
  `FORGE_TEST_POSTGRES_URL` is unset in CI).
  Follow-on, deliberately not done here: the app does not compare
  `alembic_version` to head at startup, so a database stamped at an older
  revision still starts against an incomplete schema.

## Tier 3 — distributed and search

* **B-14 Signed job manifests + quorum validation**: duplicate assignment to
  independent workers, artifact-checksum comparison, malicious-worker
  detection and reputation. (Bundle format already designed for this; since
  B-2 the quorum can be over two independent *derivations* rather than two
  runs of identical code, which is what makes a disagreement diagnostic.)
* **B-15 Search framework extension points**: random/grid → Bayesian
  (ask-tell interface), CMA-ES, novelty search; candidate generation strictly
  separated from validation (B-7 gate applies to every generated candidate).
* **B-16 Scoring v1** — *part 1 shipped 2026-08-01* (forge-experiments #17,
  `forge_math/energy.py`). **U-4 is answered: all three measures, stored side
  by side, no aggregate.** Coordinate, proper (`∫ρ√det ³g`, the measure
  Alcubierre/Pfenning–Ford/Bobrick–Martire quote) and ADM, because they
  disagree and the disagreement is a result — `chart_sensitivity()` reports
  the ratio, which measures how much of the answer is the chart.

  Two refusals are load-bearing: a **2-D slice integral is energy per unit
  length**, never promoted to an energy (it would be wrong by a dimension and
  look reasonable next to a published figure), and **ADM is gated rather than
  approximated** — the availability check is implemented, the surface
  integral is not, and no current run passes the 3-D-slice requirement anyway.

  ~~1. **Persist the metric on the grid.**~~ **Was never true — struck
  2026-08-01.** This item claimed runs stored the energy density but not
  `g_μν` on the sampled points, and it was recorded as blocking everything
  below it. `run_numerical_phase` has always written `metric` (and
  `inverse_metric`) into `arrays/grid.npz`; a stored Alcubierre bundle from
  the live stack yields `metric (4, 4, 32, 32)` and the proper integral
  computes from it directly. The likely origin of the error is looking at
  the *database*, where the `grid:` result rows are named for the stress
  energy and the density and no row is named for the metric — so the array
  looks absent while sitting in the file those rows already point at. The
  lesson is the one already in CLAUDE.md §7: load the artifact before
  believing a claim about it.

  ~~2. Wire the integrals into the runner and the bundle.~~ **Done
  2026-08-01** (forge-experiments #20). Every gridded run now writes
  `energy_integrals.json` (three measures, per-measure availability and
  reason, plus `chart_sensitivity`), checksums it into the manifest, adds a
  `grid:energy_integrals` computation result pointing at it, and tabulates
  it in `summary.md`. Before this, `forge_math/energy.py` was imported by
  nothing but its own unit test.

  Surfacing it in Compare Runs beside the scaling law is **still open** —
  the numbers are produced and stored, but no UI reads them yet.

  **Runs predating part 2 do not need re-running to be analysed.**
  `plugins/geometry/scripts/analyze_energy_integrals.py` computes all three
  measures from any stored bundle — the arrays were always there — and is
  deliberately **read-only**. It does not backfill `energy_integrals.json`
  into an existing bundle: a provenance bundle is checksummed and stamped
  with the code that produced it, so injecting a newer artifact would make
  the manifest describe a run that never happened and would invalidate every
  evidence link whose `manifest_checksum` predates the edit. Want genuine
  bundles carrying their own integrals? Re-run the experiments; the old ids
  stay as they were.

  Remaining, in order:

  1. Surface the integrals in Compare Runs (the UI half of the item above).
  2. **Decide what "per unit length" means in a curvilinear chart.** The 2-D
     label is exactly right in Cartesian — Alcubierre suppressing `z` really
     is per unit length of `z` — and loose in spherical, where Natário
     suppresses `φ` and the suppressed direction's length element is
     `r sin θ dφ`, not `dφ`. So the Natário number is per unit *coordinate*,
     not per unit length, and the two are not the same dimension. This is a
     labelling decision of the same kind as U-4 and wants the same treatment:
     an explicit answer, not a silent convention. Found while wiring item 2.
  3. The other score components: usefulness (transport efficiency proxy),
     curvature (B-1) and tidal penalties (B-5's diagnostics, which are
     computed but consumed by nothing).
  4. `CandidateScore` storage with per-component values and version bumps.
     Note the entity currently makes `aggregate` mandatory, which contradicts
     principle 7 — decide whether it becomes optional before writing rows
     against it.
  5. The ADM surface integral itself, once a 3-D spatial grid exists to run
     it on (and U-3 is settled: rest frame or declared exemption).
* **B-17 Subluminal positive-energy candidate family** (e.g. a
  Bobrick–Martire-class shell) with its own known-answer suite — the spec's
  deferred fifth family, blocked on B-5/B-16 for honest evaluation.

## Platform split tier — the P-series (Phase 3+, see docs/platform-split-plan.md)

* ~~**P-1 Repository extraction.**~~ **Done 2026-07-29** (PRs #62–#66,
  forge-experiments #1–#2). History-preserving extraction, two-dist
  packaging, entry-point discovery, and the cutover that removed the
  domains from the platform.
* ~~**P-2 Example plugin + conformance harness.**~~ **Done 2026-07-29.**
  `pendulum-lab` in forge-experiments — written against the published
  contract rather than extracted from here, which is what makes it evidence
  that the contract is writable-to — plus `python -m forge_sdk.testing --all`,
  which reports contract failures and warnings separately. All three plugins
  pass; pendulum-lab passes with zero warnings, and it is the worked example
  in that repo's `docs/plugin-authoring-guide.md`.
* ~~**P-3 Agent-side plugin distribution.**~~ **Done 2026-07-30.** Decided
  in favour of the first option — the installer installs plugin
  distributions (`agent-install.sh --plugin <spec>`, `$env:WARP_FORGE_PLUGINS`
  on Windows) — because installing a plugin is arbitrary code running as the
  agent user and should stay an operator act. Shipping plugin code in the job
  bundle would make the coordinator a code-distribution channel, which needs
  signing and staged rollback first (F-11); a container runtime per
  capability is F-5.

  The larger finding was that distribution was not actually the blocker. The
  agent named `forge_geometry` in two literal strings — one for self-test
  suites, one for the executor — so a newly installed plugin's suites were
  invisible to every agent and **every fabric job was assumed to be a
  geometry experiment**. Plugins now declare a worker-side entry point
  (`forge.worker` → `SUITES`, `JOB_EXECUTORS`; see `forge_sdk.worker`), the
  agent dispatches on the job's type, and coordinator-side bundle
  verification no longer reads geometry's manifest shape. `apps/agent/*` left
  the `RUNTIME_RESOLUTION_ALLOWED` ledger; only the MCP resource surface
  remains on it.

  Proved by running a **pendulum** job on the fabric end to end
  (forge-experiments `integration-tests/test_fabric_plugin_jobs.py`): enrol →
  approve → self-test on the plugin's own suite → lease → execute → upload →
  coordinator re-verification, in a domain the platform has never heard of.
* ~~**P-4 Observation envelope + schema generalization.**~~ **Done
  2026-07-29**, as the *experiment-protocol* contract rather than a full
  observation envelope (scope A of the design discussion): plugins declare
  submit/exists/verify/compare, the loop drives it, `PlanStepSpec` carries a
  domain-opaque payload, and TRACKED_DEBT is empty. The richer observation
  envelope (typed envelope + payload persisted per observation) was
  deliberately deferred — with three domains now driving the loop, we will
  have real examples to generalise from if it is ever needed.
  **Completed 2026-07-30**: evidence verification, the execution policy gate
  and the level-2 repeat path were still domain-shaped after the first pass
  (see limitations P2 for what each one was and how it survived a green
  suite). All three now go through the protocol, `domain_store.py` is
  deleted, and the platform drives the whole loop in its own tests against
  the synthetic widget plugin.
* ~~**P-9 An experiment protocol for the geometry domain.**~~ **Done
  2026-08-01** (forge-experiments #21). Geometry contributed tools, UI, queue
  task types and a SAGE pack but no `ExperimentProtocol`, so it could not be
  the subject of a governed research program and its experiments could not
  support a SAGE claim — the one domain with real physics in it was the one
  SAGE could not investigate.

  The item was parked on a physics question, not a plumbing one: what should
  `compare` *say* about two spacetimes? **B-16 answers it.** The verdict is
  the integrated energy in all three measures, side by side and never
  aggregated, plus `chart_sensitivity`. An arm is a metric at a parameter
  set; there is no mutation operator in this domain, so structurally the
  protocol is pendulum's shape rather than matter's.

  Three refusals in `compare` are load-bearing, each because the alternative
  is a plausible number rather than an error: arms integrating over
  **different numbers of dimensions** are never differenced (a slice
  integral is an energy per unit length, a volume integral is an energy);
  arms in **different charts** are reported side by side with **no delta**
  (limitations 9a — so an Alcubierre-vs-Natário hypothesis must be phrased
  about each metric's own behaviour along a parameter axis); and a measure
  that was not computed is `available: false` with its reason, never `0.0`.
  `verify` additionally rejects any experiment with a **failed known-answer
  validation**: a metric that does not reproduce its published values cannot
  support a claim about a novel one.

  `integration-tests/test_geometry_governed_loop.py` drives the whole loop —
  planner → human gate → designer → policy → approval → execute → verify →
  interpret → level-1 claim — with both refusals and the allowlist gate
  asserted.
* ~~**P-5 Per-plugin Alembic version tables.**~~ **Done 2026-07-30.**
  Plugins declare a branch (`registry.add_migrations(script_location)`), get
  their own version table (`alembic_version_<id>` by default), and
  `python -m apps.coordinator.migrate` runs core then each installed
  plugin's branch — the compose `migrate` service now calls it instead of
  bare `alembic upgrade head`. `forge_sdk.migrations.run_migrations` keeps a
  plugin's `env.py` to two lines and makes the one fatal mistake (writing the
  head into `alembic_version` instead of the assigned table) impossible to
  make by copying the stock template.

  No stamp-bootstrapping migration was needed after all: the pre-split
  revisions that create geometry's and matter's tables stay in the core
  chain, because migration history is append-only and rewriting it would
  strand every existing deployment. `tests/unit/test_plugin_schema.py`
  grandfathers those seven tables by name and fails on any new one.

  Found and fixed as a **live bug**: a plugin whose tables were in no
  migration had no schema on PostgreSQL at all (`relation "pendulum_runs"
  does not exist`), which SQLite's `create_all` path hid completely.
* ~~**P-6 Scoring contract.**~~ **Closed 2026-07-30 as premature — not
  built.** D4 split `forge_scoring` into a domain half (the warp scoring
  function, which left with the geometry plugin) and a core half: a
  score-vector storage contract plus a way for the platform to apply
  plugin-declared rules without interpreting them. The core half has no
  consumer. Geometry is the only domain that scores anything, it does so
  entirely inside its own plugin, and nothing in the platform reads a score.
  Designing the contract now would mean generalising from one example that
  does not need it — and a storage contract is expensive to change once
  something has written rows against it.

  What holds the line in the meantime is principle 7 (no aggregate-only
  scores): score vectors are stored in full, Pareto rather than a single
  fitness number, and that is enforced where scoring actually happens.
  Reopen this when a **second** domain wants to score, or when the platform
  itself needs to rank across domains — the campaign engine (B-22) is the
  likely trigger, and it is gated behind its own prerequisites anyway.
* **P-7 Plugin installation from the UI ("Science as Code").** Point Forge
  at a plugin repository or upload an archive and have it ingest the
  domain, with no pre-boot configuration. Design and staging in
  `docs/plugin-installation-design.md`. **Step 1 (the read-only Admin →
  Plugins page) landed 2026-07-29**; steps 2–3 (allowlisted sources, then
  gated upload) remain.

  **The blocker is gone**: authentication shipped 2026-07-30 and is required
  by default, with an `admin` role that already gates every non-`GET` on
  `/api/v1/plugins`. What has *not* changed is why this was gated in the
  first place — installing a plugin is executing arbitrary code as the Forge
  process. Being an authenticated administrator is now a prerequisite rather
  than the whole story; the remaining design questions are source
  allowlisting, signature verification (there is none today, even for the
  wheel drop in P-8), and what happens to a running stack when a plugin's
  schema arrives mid-flight. It stays deliberately unbuilt until those have
  answers, not merely until someone can log in. Those questions are written
  up as **warpforge issue #85**, which is where the design discussion lives.
* **P-11 CI for the plugin repository.** forge-experiments has no workflow,
  and the self-hosted runner is registered to `woody9k/warpforge` only (no
  organisation, so no shared runner), which means the cross-repository suite
  runs exactly as often as someone remembers to run it. That is how the auth
  gate silently failed 32 plugin tests for two days (limitations P11).
  The fix is host configuration rather than code — register the same box as a
  second runner and add a workflow mirroring `ci.yml` — so it needs the
  operator, not a PR here. Until then, running the other repository's suite is
  a **release step**, not an assumption.
* **P-10 `FORGE_PLUGINS_DISABLE` does not reach the worker side.**
  `forge_sdk.registry` honours the variable; `forge_sdk.worker`'s
  `discover_worker_contributions()` never reads it. So an operator who
  disables a plugin gets what they asked for on the API and coordinator while
  every **agent** keeps advertising that plugin's self-test suites and keeps
  accepting its job types — the fleet stays willing to run a domain the
  platform has been told to switch off. Small fix (share the disable set),
  but it needs a test on the agent side, and the interesting question is what
  should happen to a job already leased to a host when the plugin is disabled
  mid-flight. Found 2026-07-30 while closing P-3; not yet fixed.
* ~~**P-8 Plugin installation into the Docker image.**~~ **Done
  2026-07-29** via a wheel drop (`docker/plugins/`, staged by
  `scripts/forge-plugins.sh`). Remaining, smaller: no published index to
  install plugins from, no upgrade path short of an image rebuild, and no
  signature verification of the staged wheel.

## Unresolved decisions (need human/scientific input)

* **U-1** Sign-convention configurability: support (+,−,−,−) and
  East-coast/West-coast Riemann conventions, or keep MTW fixed and convert at
  import?
* **U-2** How should `no_violation_detected` be strengthened — interval
  arithmetic? SOS certificates on rational metric families? Denser adaptive
  sampling?
* **U-3** Natário far-field: the comoving form is non-flat at infinity by
  construction (boosted frame). Should asymptotic-flatness checks operate in
  the rest frame (frame transformation layer) or accept declared exemptions
  per metric?
* **U-4** Energy integrals: coordinate volume vs proper volume vs ADM/Bondi
  masses for the total-energy penalty — which is the scientifically
  defensible default for scoring?
* **U-5** Bundle retention and dedup: content-addressed store keyed by spec
  hash (reruns become pointers), or keep every run's bytes?
