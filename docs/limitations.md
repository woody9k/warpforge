# Known limitations and unresolved issues — v0.4

Items 1–15 date from v0.1 and remain accurate; items 16–20 are Matter Forge;
the numbered fabric items are v0.3; the S-entries are SAGE (v0.4).

Stated plainly, because the platform's value depends on knowing exactly what
it does not yet do.

## Mathematical / scientific

1. **Two independent implementations, one CAS.** Exact results are now
   computed twice by independently derived code — the coordinate
   Christoffel/Riemann pipeline (`forge_math.pipeline`) and an
   orthonormal-frame Cartan route (`forge_verify`, B-2) that builds a tetrad,
   derives Ricci rotation coefficients from anholonomy coefficients, and never
   forms a coordinate Christoffel symbol or inverts the metric matrix — and
   the two are compared quantity by quantity (`forge_verify.compare`).
   **Both run on SymPy.** So the pair catches index, sign, convention,
   algebra and transcription errors in either implementation; it does *not*
   catch a bug inside SymPy, which both paths would inherit. A genuinely
   independent CAS (xAct/Cadabra) remains future work, as does running the
   second backend on independent hardware (fabric item F-9). Three further
   caveats, all recorded in each comparison record rather than assumed away:
   * agreement is only ever claimed for the quantities actually compared —
     inverse metric, Ricci, Ricci scalar, Einstein, stress-energy, and
     Kretschmann where both backends computed it. Riemann is compared only in
     the frame basis by the backend's own tests, not in the cross-check.
   * `independently_verified` is withheld unless *every* compared quantity
     agreed conclusively; an inconclusive comparison is recorded as
     `inconclusive`, never as verification.
   * where symbolic reduction does not terminate, agreement rests on seeded
     numeric sampling inside a fixed positive coordinate box (default
     (0.31, 1.73) per free symbol, overridable). Sampling can miss a
     disagreement confined to a region it never visits; declared metric
     assumptions are not yet used to choose the box (B-4).
   Quorum validation across independent *workers* (B-14) is still designed,
   not built.
2. **"No violation detected" is not "condition satisfied."** Energy
   conditions are quantified over all observers; we sample. Confirmed
   violations are rigorous (counterexamples); absences are only evidence.
3. **Simplification is heuristic.** Large metrics run unsimplified; a
   `simplify()` failure to reach zero would report a false FAILED for exact
   checks (we mitigate with targeted rewriting — e.g. trig abstraction for
   Natário — but the general problem is undecidable).
4. **Kretschmann for warp metrics is deferred** (marked `unresolved` in
   results) — the unsimplified 4-index contraction is expression-swell
   prohibitive. Numeric Kretschmann on grids is backlog.
5. **Declared `assumptions` are not fed to the simplifier.** They are
   validated, recorded, and displayed, but simplification does not condition
   on them (e.g. `r > 2M`). Doing this soundly needs sympy assumptions
   plumbing.
6. **No geodesic tracing, tidal tensor, horizon finding, or causality
   diagnostics yet** — the diagnostics framework (NaN policy, signature and
   flatness checks, convergence studies) is in place; these specific
   diagnostics are v0.2 items with the scoring components that depend on
   them currently defaulting to 0 (visibly, in the score record).
7. **Natário validation depth.** Zero expansion and WEC violation are
   reproduced; published component-level tensor tables are not (the paper
   works in an orthonormal frame; a frame-conversion layer is needed).
8. **Coordinate artifacts are flagged, not resolved.** The r = 2M grid
   warning correctly refuses to call it a curvature singularity, but v0.1
   has no invariant-based singularity classifier (needs numeric Kretschmann
   near the region, item 4).
9. **The subluminal positive-energy candidate metric** from the spec's
   wishlist did not make v0.1 — no honest configurable family was ready;
   adding one without a validation suite would violate the platform's own
   trust rules.
9a. **"Energy per unit length" is loose in a curvilinear chart.** B-16's
   energy integrals refuse to promote a 2-D slice integral to an energy, and
   label it `energy_per_unit_length` instead — which is exactly right for a
   Cartesian run suppressing `z` (Alcubierre) and *not* right for a spherical
   one suppressing `φ` (Natário), where the suppressed direction's length
   element is `r sin θ dφ` rather than `dφ`. The Natário number is therefore
   per unit **coordinate**, and coordinate and length are not the same
   dimension. Both numbers are internally consistent and comparable to
   themselves across a parameter sweep, so chart sensitivity and scaling
   studies within one metric are unaffected; what is not yet safe is reading
   a Natário 2-D total as if it had the same units as an Alcubierre one.
   Deliberately left as a labelling decision rather than patched with a
   convention — backlog B-16 remainder item 2, and it wants the same explicit
   treatment U-4 got.
9b. **ADM is unavailable on every run the platform has ever produced.** The
   availability gate is implemented and honest (`available=False` with a
   specific reason, never `0.0`), but the surface integral is not, and no
   bundled metric's default grid is a 3-D spatial slice, so the check has
   never had occasion to pass. The third measure is a declared shape in the
   output, not a computed one.

## Matter Forge (v0.2.0)

16. **Casimir is ideal-conductor T=0 only.** Finite conductivity (5–15%
    corrections at sub-µm gaps), finite temperature, roughness, and every
    cavity geometry return `model_unavailable` rather than numbers.
    Sub-10 nm separations are classified `speculative`.
17. **Gate 2 classical models are analytic proxies (C2 ceiling)**:
    mean-density dust, thin-ring hoop stress, Lense–Thirring dipole/shell
    formulas. Off-axis near-field torus gravity is *omitted and flagged*
    (value reported as not computable, confidence C0) rather than approximated. Full T^0_i momentum-density grids,
    geodesics, and tidal tensors arrive with Gate 3 (B-19/B-5).
18. **No EM path yet** — electromagnetic systems are schema-reserved and
    rejected by the compiler (B-20).
19. **Search does not run.** Mutation, lineage, and comparison are
    implemented and tested; campaign execution is disabled behind the
    gating items (B-2, B-5, B-7, B-13, B-18) and returns 501.
20. **Graded densities use a spherically symmetric volume-weighted mean**
    for mass/inertia — recorded in every phenotype's approximations list;
    per-point density fields arrive with Gate 3 grids.

## Worker Fabric (v0.3.0)

21. **Native runtime adapter only.** Jobs execute the pinned Forge code in a
    subprocess with an environment fingerprint recorded per attempt;
    container adapters (docker-cpu, docker-cuda, signed images) are F-5.
    Until then, host Python drift is *detected* (fingerprint mismatch) but
    not *prevented*.
22. **GPU path is defined, not exercised.** The `numerical-cuda-v1` self-test
    and `numerical_jax_cuda` capability are specified and schedulable in the
    model, but no GPU hardware ran them here; real-device float64 tolerances
    are F-U4/F-9.
23. **Provisioning is validation-only.** Detect→report→propose→approve
    plumbing exists; package/driver installers with rollback are F-7. No
    silent host modification either way.
24. **Artifact staging, not object storage.** Scoped short-lived upload
    tokens write to a coordinator staging area with the identical credential
    contract MinIO/S3 will use (F-8).
25. **mTLS is a proxy concern in v0.3.0.** App-level Ed25519 request
    signatures are enforced and tested; transport mutual TLS is terminated
    at a reverse proxy in the small-lab profile (F-U1), not yet in-process.
26. **No signed agent updates** (F-11); **ARM agents designed but untested
    on hardware** (F-9); **scheduler offer delivery is poll-based** (fine to
    ~50 hosts; F-U2). **Windows agents are implemented and now confirmed on
    physical hardware — F-10 closed 2026-07-26.** The first run (same day)
    enrolled cleanly — certificate issuance and both self-tests passed — but
    found a real bug: Scheduled Task registration failed (`schtasks`
    quoting) while the installer reported success anyway, so the agent never
    actually ran persistently. Fixed, and confirmed on the same host: a
    second run daemonized correctly, with steady 15 s heartbeats and zero
    missed beats observed across three consecutive checks. The agent's
    persistent loop distinguishes **terminal** failures from transient ones:
    it retries indefinitely through coordinator restarts, network blips and
    *quarantine* (recoverable — QUARANTINED can transition back to
    VALIDATING), but stops on **revocation**, which is terminal by the state
    machine (REVOKED has no outgoing transitions). It exits 0 there
    deliberately, because the systemd unit is `Restart=on-failure` and a
    non-zero exit would relaunch the agent every `RestartSec` forever.
27. **Fabric scheduling does not yet drive Matter Forge campaigns.** The
    campaign engine (B-22) additionally requires F-4 + F-9 before
    fleet-wide `independent_verification` placement — added to the search
    gating list.
28. ~~**The default `docker compose up` stack has zero schedulable Worker
    Fabric capacity.**~~ **Resolved 2026-07-30 (F-14).** The compose stack
    runs a real `local-agent` service that enrolls over the ordinary agent
    API using a single-use bootstrap token, and the coordinator no longer
    self-registers a host nothing validates. Verified live: enrol → approve →
    `baseline_execution: ready` → a submitted job comes back `scheduled`, and
    a container restart resumes the same identity rather than re-enrolling.

    What remains, by design rather than by accident: **the host arrives
    `pending_approval` and a human must approve it once.** Until then the
    fleet is honestly empty. A stack that auto-approved its own worker would
    be a stack where nothing decides what may join the fleet.

## Engineering

10. **SQLite for local dev vs PostgreSQL in Docker** — schema is identical
    (same SQLAlchemy metadata) but JSON-query behavior differs; production
    analytics should use the compose stack.
11. **`create_all` runs on SQLite only; Alembic owns every server database.**
    `store.engine()` bootstraps the schema on the SQLite dev path, where a
    migration step buys nothing. On PostgreSQL it creates nothing: if
    `alembic_version` is absent it raises `UnmanagedSchemaError` naming the
    fix. This closed B-25 — `create_all` writes no version row, so a table it
    created was one Alembic could never manage. What remains:
    * schema drift, if someone edits models without generating a migration
      (CI check is still backlog). On SQLite this works locally and diverges
      from PostgreSQL; on PostgreSQL the missing table is now simply missing,
      and surfaces as a query error rather than a silent bootstrap.
    * a database stamped at an *older* revision is accepted and left alone —
      correct, since the pending migration is what should add the missing
      tables, but the app runs against an incomplete schema until it does.
      The version is not checked against head at startup; `alembic current`
      versus `alembic heads` is still the operator's check (admin guide §5.1).
12. **Cancel is cooperative.** Cancelling marks the DB row; a task already
    executing finishes its phase (Celery time limits still bound it).
13. ~~**No auth.**~~ **Partly resolved 2026-07-30.** HTTP authentication
    exists and is **required by default**: local accounts, database-backed
    sessions, bearer tokens for scripts, and three roles. Every version row
    now records the identity that was proven rather than a name the caller
    typed. See `docs/admin-guide.md` §4.1.

    What remains, and matters: **there is still no in-process TLS**, so
    sessions and tokens travel in the clear. The compose stack publishes on
    every interface by default (`FORGE_BIND=0.0.0.0`), which now costs an
    attacker a credential rather than nothing at all — but on any untrusted
    network, restrict it with `FORGE_BIND=127.0.0.1` plus an SSH tunnel, or
    front it with a TLS-terminating proxy. Identity federation (OIDC/SAML)
    and multi-tenancy are also still absent; a proxy can supply the first.
14. **UI is minimal by design** — one heatmap visualization; no 3-D fields,
    vector fields, or geodesic views yet.
15. **Worker capability matching is advisory** — workers advertise
    capabilities and honor queue routing, but the coordinator does not yet
    reject jobs exceeding declared limits (enforced only by task limits).

## SAGE orchestration (v0.4, foundation)

S1. **Human-gated loop; claims cap at level 2.** The persisted research loop
    (S-3) and evidence/claim enforcement (S-4) exist: SAGE can run the full
    hypothesis → plan → skeptic → approval → execute → verify → claim
    iteration, but every iteration passes two human gates (hypothesis review,
    plan approval). The loop itself produces level-1 (observation) claims;
    a director-triggered repeat (S-4b, `POST /api/v1/sage/claims/{id}/repeat`)
    can promote one rung to level 2 (reproducible observation). **Levels 3+
    are unreachable and will stay so** until a convergence study (level 3) and
    the independent-verification path (B-2/F-9, level 4) exist — nothing
    produces those requirement keys, so `assert_can_promote` refuses them.
    Two protocol surfaces reach this loop — native REST and the MCP
    adapter (S-5, see S5 below) — and neither carries approval authority.
    The UI ships a director tab (programs, both gates, runs, claims +
    repeat, decision trail) plus the research graph, timeline, model-run
    provenance and budget/policy sub-views. The graph cannot show
    **contradiction records**: they are persisted but no read endpoint
    exposes them yet (S-8 remainder).
S1e. **A level-2 repeat is weak evidence, deliberately.** The repeat re-runs
    the same code on the same host in the same container with the same
    plan-derived seed, so it can only show that a result is a deterministic
    property of its recorded inputs — not that it is numerically converged,
    nor that it survives a different implementation or machine. It also
    re-runs only the *analysis* path: the mutated child configuration is
    reused rather than re-derived, so a non-determinism bug in a mutation
    operator would not be caught by it. The tolerance defaults are
    correspondingly tight (relative 1e-9, absolute 0), which absorbs
    floating-point ordering noise and nothing else; a caller may widen them,
    and the widened value is recorded in the decision trail so a loose
    tolerance is visible rather than hidden.
S1c. **The autonomous *plan* still executes the matter path only.**
    `submit_geometry_experiment` is now wired: a designer at L1+ in an
    activated program can submit a geometry experiment, it runs through the
    same `runner.execute_experiment` path as `POST /api/v1/experiments`, the
    metric allowlist is enforced by content hash and fails closed (an empty
    allowlist permits nothing), the call is audited through `call_tool` like
    every other tool, a caller-reserved id is honoured so the reserve-first
    ledger can hold the experiment id before the side effect, and the bundle
    is re-verified from disk by `sage_evidence.verify_geometry_experiment`
    (existence, `completed` status, ledger-proven ownership, every artifact
    checksum) before it can back a claim. What is **not** done: the runtime's
    `ExperimentPlan` shape is still exactly baseline+mutation *matter*
    analyses, so the autonomous loop never emits a geometry step on its own —
    the tool is reachable from the API/MCP tool surface, not from a plan.
    Multi-step campaigns, branching, and concurrent plans per program remain
    S-series follow-ons behind the campaign gates.
S1d. **Concurrent duplicate keys no longer double-spend the model.** The
    ledger row now carries a claim — `state` (`reserved`/`completed`) plus a
    `holder`/`claimed_at` lease. A second request with the same key sees the
    live holder, waits for it, and replays its result rather than invoking the
    model again; if it outlasts the wait budget (`FORGE_SAGE_CLAIM_WAIT_S`,
    default 30 s) it fails loud with 409 instead of duplicating. Acquisition
    is a single unique-constrained INSERT and takeover a single conditional
    UPDATE whose row count decides the winner, so **the guarantee is the same
    on SQLite and PostgreSQL** — nothing here relies on PostgreSQL-only
    locking. What differs is contention behaviour, not correctness: SQLite
    serializes writers on the whole database file and can surface `database is
    locked` under multi-process write pressure (loudly, never silently), which
    is why multi-worker deployments run PostgreSQL. Honest edges: (a) a
    *crashed* holder blocks its key until the lease expires
    (`FORGE_SAGE_CLAIM_LEASE_S`, default 6750 s — ~2.5x the worst-case
    legitimate hold of one model call at `request_timeout_s` 900 s x 3
    retries plus its side effect); a clean failure releases immediately and
    does not wait. (b) Preempting a slow-but-alive holder is possible and
    costs duplicated *work*, never a duplicated object: takeover transfers who
    works, never which `object_id`, so the worst case degrades to the old
    behaviour. (c) Claims are held by `propose_hypothesis` and by the runtime
    steps that spend a model call or submit an analysis; `create_program`,
    `start_run`, and the plan-scoped repeat still use the plain unclaimed
    mapping, which was already safe because their side effects are cheap and
    self-idempotent. (d) A single eager geometry experiment on a warp metric
    can exceed the default lease; raise `FORGE_SAGE_CLAIM_LEASE_S` for such
    deployments.
S1a. **Hosted provider is wired but unexercised against the live API.** The
    gateway ships two providers: the deterministic `mock` (the default, and
    the only one CI uses — everything a model "decides" in tests is scripted
    or canned) and `anthropic`, a hosted provider behind the same interface.
    What is verified: request construction (system/user split, structured-
    output schema, no rejected sampling params), refusal handling, error
    classification, usage/cost mapping, secret scrubbing, and fail-loud
    selection — all against a **fake SDK object**, since the `anthropic`
    package is an optional dependency (`pip install 'forge-platform[llm]'`)
    that CI does not install. What is **not** verified: a single real HTTP
    call. Nobody has run this provider against the live Anthropic API, so
    wire-level details (structured-output schema acceptance, exact error
    shapes, field names on the usage object) are unconfirmed, and the
    per-model price table is a hand-maintained constant that will drift.
    Treat the first live run as an integration test, not a regression.
    Two known functional gaps: role schemas containing an open mapping
    (`DesignerOutput.steps[].parameters`) cannot be expressed in the API's
    structured-output subset, so those calls send no schema and rely on the
    role prompt plus post-validation.

    **The `local` provider is the exception, and it has been run for real.**
    An OpenAI-compatible client (Ollama, LM Studio, llama.cpp, vLLM) shipped
    and has been driven against a live LM Studio instance — the first real
    HTTP request this codebase has ever made, so there *is* an offline
    inference path now. Its own tests still use `httpx.MockTransport`, so the
    suite passes with no server running, and a single live session is not
    coverage: what is confirmed is that the wire format works at all, not
    that error shapes, streaming, timeouts or usage accounting are right.
S1g. **A small local model has never completed the governed loop, and the
    reasons are the deployment's, not the platform's.** Driving a geometry
    research program against a live LM Studio serving `qwen/qwen3.5-9b`
    reached planner → hypothesis → human gate → designer → a well-formed
    four-arm plan (correct metric hash, correct parameter names, grids on
    every arm) → skeptic, and stopped there every time. Three separate
    causes, all found live and all worth knowing before blaming a model:

    - **Reasoning models spend the output budget thinking.** Thinking tokens
      count against `max_tokens`, and the answer only arrives afterwards, so
      an exhausted budget yields `finish_reason='length'` with **empty
      content** — reported as a failed run with that exact message rather
      than as bad output.
    - **`loaded_context_length` is not `max_context_length`.** The model
      above supports 262144 tokens and was *loaded* at 8192, which caps
      prompt + reasoning + answer together and makes any larger
      `max_output_tokens` meaningless. The skeptic's prompt (role prompt +
      domain pack + the full plan) plus several thousand reasoning tokens
      does not fit. Check the served context, not the model card.
    - **`request_timeout_s` defaults to 120 s.** A designer call on this
      model took 577 s of thinking; the skeptic then timed out mid-loop.

    The platform's own conduct here was correct throughout — the timeout was
    classified transient, the empty completion failed loud, and the earlier
    plan defects were caught by `validate_arm` and by a skeptic veto, both
    before a human was asked to approve anything. What is unproven is a
    level-1 claim produced end to end by a local model.
S1f. **Provider credentials can now be stored, and that is a deliberate
    weakening.** The original stance was that credentials are never
    persisted — read from the environment inside a provider constructor and
    nowhere else. The admin provider screen relaxes that so an operator can
    configure a model without restarting the process. What protects it: the
    secret is encrypted (Fernet) before it reaches the database, the master
    key lives under `FORGE_DATA_DIR` mode 600 and never in the database, no
    endpoint returns a stored secret (reads expose only last-4 and a
    fingerprint), decryption happens in exactly one function, the
    credential-scrubber that guards ModelRuns and error text covers
    stored credentials as well as environment ones, and the
    environment still wins so existing deployments are unaffected. What it
    does **not** protect: an authenticated administrator can still read what
    the API exposes about it (#13 covers what authentication does and does
    not buy), so anyone who
    can reach the admin port can write a credential and cause it to be used,
    and can delete one. Encryption at rest protects the artifact — the
    database file, a backup, a `pg_dump` — not the endpoint. Bind to
    localhost. Losing the master-key file makes stored credentials
    unrecoverable by design; they are re-enterable, and the code refuses to
    regenerate the key rather than silently orphaning them.

S1b. **Single-process gateway state.** The circuit breaker and provider cache
    are per-process; multi-worker deployments each track failures
    independently until the runtime phase centralizes reconciliation.
S2. **Scientific history is schema, not convention — against application
    paths only.** (S-9, shipped.) Every substantive change to a research
    program, hypothesis, plan, or claim appends an immutable snapshot to
    `sage_entity_versions` in the *same transaction* as the upsert: the
    current row is the state, the version table is the history. The write
    happens inside `_sage_merge`, so no caller can forget it; identical
    re-saves (the runtime replays steps on resume) append nothing; version
    rows have no update or delete path in the store, and both the ORM flush
    path and bulk `UPDATE`/`DELETE` raise `VersionHistoryImmutable`. Each row
    carries a content hash chained to its predecessor's, so an excision or an
    edit is detectable by reading the table alone.
    What this does **not** guarantee: (a) the enforcement is at the
    application/ORM layer — there are no database triggers, so anyone with
    direct `psql`/`sqlite3` access can still `UPDATE` or `DELETE` version rows
    (the hash chain makes that *detectable*, not *impossible*; tamper-evident
    is not tamper-proof, and nothing is signed or externally witnessed);
    (b) `changed_fields` compares only top-level payload keys, so a nested
    change reports the containing key and a real diff needs both snapshots;
    (c) only those four entities are versioned — critiques, approvals, and
    contradictions remain state machines over an immutable payload, and
    research/model runs, decisions, evidence links, and tool calls are already
    append-only tables; (d) rows written before this revision were backfilled
    as "version 1" describing their state at migration time, which is an
    honest starting point, not recovered history; (e) two writers racing on
    one entity collide on the `(entity_type, entity_id, version)` unique
    constraint and one write fails loudly rather than serializing.
S2b. **Version attribution is best-effort.** The `actor` column is set from a
    context variable at the entry points that have an identity (HTTP handler,
    loop state, admin decision). A write from anywhere else is recorded as
    `unattributed`. The *row* is always written; only the label degrades. This
    is provenance about *intent*, beside authentication rather than instead of
    it: since 2026-07-30 the proven identity is recorded independently on
    every version row (#13). The self-declared field is still free text, so
    `director:<name>` records the name the caller supplied.
S3. **Spec modules `planner.py` / `critic.py` / `memory.py` are deferred.**
    Their logic depends on the model gateway and runtime and lands with
    S-1…S-4; the architecture file list (§5.1) names them ahead of code.
S4. **Memory search is lexical similarity, not semantic.** Search over
    hypotheses/claims/critiques/decisions ranks by vector similarity (S-7,
    `apps/coordinator/sage_memory.py`), which does surface a rephrased
    duplicate of a falsified hypothesis that the previous SQL `LIKE` scan
    missed. But the default embedder is a hashing-trick vector over word
    unigrams and in-word character 4-grams: it measures **shared vocabulary
    and shared morphology, not meaning**. A genuine paraphrase with disjoint
    vocabulary ("shrinking the void between the mirrors" vs "narrowing the gap
    between the Casimir plates") scores ~0 and will not surface — there is a
    test asserting exactly that, so the limitation is measured rather than
    assumed. Treat the result as a strictly better substring search, not as
    recall over meaning. A hosted embedder that *is* semantic is opt-in
    (`FORGE_SAGE_EMBEDDER=voyage`).
S4a. **The hosted embedder has never been run.** `VoyageEmbedder` exists so
    the pluggable interface has a second implementation, and its failure paths
    (missing SDK, missing credential, missing model id, non-finite output) are
    tested — but no request has ever been made against the live service, for
    the same reason as S1a: CI has no key and no network. The SDK call shape
    (`Client().embed(texts, model=…, input_type=…).embeddings`) is unverified.
    Treat the first hosted run as an integration test.
S4b. **Vectors are an in-process cache, not an index.** No table, no
    migration, nothing persisted: every query scans all of a program's memory
    rows and embeds the misses, and a process restart re-embeds from scratch.
    That is correct (the source records are authoritative and the cache is
    pure derivative) and cheap at the scale a research program reaches, but it
    is O(records) per query and does not share work between API processes.
    pgvector, and the schema question of where a vector lives, are deliberately
    a later step.
S5. **MCP adapter has never been run against a real MCP client.** `apps/mcp/`
    implements the spec §13 tool/resource/prompt surface and is tested by
    driving its handlers directly, because the `mcp` SDK is an optional
    dependency (`pip install 'metric-forge[mcp]'`) that CI does not install.
    What is verified: the tool table matches the spec, reads agree with their
    REST equivalents, writes route through `call_tool` into the audit,
    denials surface with the full decision, undeclared arguments are refused,
    unimplemented tools fail loud, and no admin action is reachable. What is
    **not** verified: a single real MCP session. Nothing above the SDK
    boundary has been exercised — transport framing, the SDK's decorator
    names and type constructors (`ResourceTemplate`, `PromptArgument`,
    `GetPromptResult`), and how a client renders a raised tool error are all
    unconfirmed. Treat the first run against a real client as an integration
    test, not a regression.
S5a. **Resource reads are not in the tool-call audit.** A `warpforge://` URI
    carries no research-program context, so resource reads call the same
    service functions as the REST GET endpoints rather than passing through
    `sage_tools.call_tool`; like those GETs they are unaudited R0 reads. Every
    *write*, and every read a program performs as an agent, goes through the
    audited tool surface.
S5b. **Program creation declares its own autonomy level and allowlists.** On
    both REST and MCP the caller supplies `autonomy_level`, allowed metric
    hashes, matter configurations, and mutation operators when creating a
    program, and a DRAFT program is already write-eligible. The gate that
    matters is structural — the *approval* surface is a separate router that
    neither protocol surface can reach — but a caller-declared allowlist is a
    weaker constraint than it looks. Narrowing this (director-owned
    allowlists, or DRAFT programs refusing submission tools) is future work
    and would change REST semantics too, so it is not an MCP-only fix.
S6. **Multi-model quorum has only ever run on mock providers.** (S-6,
    shipped.) Role→tier routing and the N-way quorum are wired end to end and
    tested — role routing recorded on the ModelRun and in the decision trail,
    a quorum that agrees despite differing prose, one that disagrees and
    records every position without inventing a winner, one that cannot afford
    N seats failing loud, a participant failing mid-quorum — but **every one
    of those runs is several `mock:<model>` seats in one process**. No quorum
    in this repo has ever contacted a live API, so the multi-provider path
    inherits all of S1a's unknowns and adds its own: no real two-provider
    deployment has been observed, and whether two genuinely different frontier
    models converge on the same *decision projection* often enough for
    unanimity to be workable in practice is unmeasured. It could turn out that
    the honest answer is "they rarely agree", which would be a real finding
    about the rule, not a bug — but it is currently untested either way.
S6a. **The decision projection is a judgement call, not a derivation.** Which
    fields "carry the decision" for each role
    (`forge_sage.routing.QUORUM_PROJECTIONS`) was chosen by hand. A projection
    that is too narrow declares consensus over a genuine disagreement in an
    unprojected field; too wide and prose noise reads as dissent. The current
    choices exclude `confidence` (never numerically equal between models) and
    all free text. The rule is versioned (`QUORUM_RULE_ID`) and recorded on
    every report so a stored outcome names the rule that produced it, but
    there is no evidence yet that these are the *right* fields — only that
    they are explicit, in code, and reviewable.
S6b. **The archivist cannot participate in a quorum.** Its output is entirely
    free prose with no structured decision field, and there is no honest
    code-level test for "two summaries say the same thing". Configuring it as
    a quorum role fails loud rather than falling back to a similarity
    heuristic or a model adjudicator. Spec §11 lists archivist work as local
    anyway, so this costs nothing today, but a role whose value *is* its prose
    is simply outside what this rule can decide.
S6c. **Circuit breaker and pricing are per provider name, not per seat.** Two
    quorum seats on the same provider with different models
    (`anthropic:claude-opus-5`, `anthropic:claude-sonnet-5`) share one circuit
    breaker, so one model's ill-health can open the circuit for its sibling
    seat. Combined with S1b (per-process gateway state) this means quorum
    availability is coarser than quorum membership. Seats also run
    **sequentially**, so an N-way quorum takes roughly N × the latency of a
    single call; there is no concurrency in the gateway.
S6d. **A quorum decision has no dedicated storage or UI.** The report is
    persisted inside the `routing` field of a `model_routing` DecisionRecord
    (JSON), reusing existing tables rather than adding a migration. That is
    queryable and auditable but not indexed: "show me every divided quorum"
    is a JSON scan, not a query. A `sage_quorum_reports` table with indexed
    `outcome`/`role` columns, and a director-facing view of a divided panel,
    are the natural follow-ons.

## Platform split (Phases 2–3, 2026-07)

P10. **The Plugins admin page is read-only, and deliberately.** Admin →
Plugins shows what is installed, what each plugin contributed, and why
anything is disabled. There are no install/enable/disable controls: see P0
and `docs/plugin-installation-design.md`. Enabling and disabling still
happens through `FORGE_PLUGINS_DISABLE` and a restart.

P0. **Installing a plugin means trusting its author with the platform.**
Plugins are ordinary Python distributions: a `register()` hook runs at
startup and pipeline stages run with the coordinator's database
credentials, fabric CA key, and provider secrets in reach. There is no
sandbox. The restricted expression parser protects *metric files*, not
Python packages. This is why plugin installation is an operator act
(`pip install`) and not a UI action or a SAGE tool — see
`docs/plugin-installation-design.md` for the design that would change that
and the authentication work it depends on.

P9. **The Docker image contains only the plugins you bundle into it.**
Resolved 2026-07-29 by a wheel drop: `scripts/forge-plugins.sh
../forge-experiments` stages a plugin wheel into `docker/plugins/`, and the
image installs whatever it finds there (with dependencies, so a plugin
brings its own science stack). An empty directory is a valid platform-only
build and the build log says so. What is *not* solved: plugin wheels are
build inputs an operator produces, so there is no published index to
install from and no upgrade path short of a rebuild; and the wheel is not
signature-verified (same trust position as P0).

P1. ~~The SAGE output schemas are still domain-shaped.~~ **Resolved
2026-07-29 (P-4).** `PlanStepSpec` carries `kind` (`baseline` |
`candidate`), an optional `domain`, and a domain-opaque `payload` the
platform never reads inside. The old top-level fields remain as accepted
`_compat_` input so plans stored before the change still execute; they can
go once no stored plan uses them.

P2. ~~The run state machine executes the matter path directly.~~
**Resolved 2026-07-29, completed 2026-07-30 (P-4).** The loop drives a
plugin-supplied `ExperimentProtocol` (submit / exists / verify / compare),
so no platform module is typed against a domain — the TRACKED_DEBT ledger is
empty and `apps/coordinator/domain_store.py` is deleted.

The first pass claimed this too early, and it is worth recording why: the
*state machine* was domain-neutral while three things around it were not —
the evidence layer held matter's and geometry's verifiers in a `_SOURCES`
table, the policy gate authorized the literal tool name
`submit_matter_analysis`, and the level-2 repeat path iterated a hardcoded
`(baseline, mutation)` pair. All three passed this repository's tests,
because until 2026-07-30 nothing here drove the loop past `validate`; they
surfaced when a *second* domain ran a *three-arm* program. Evidence
verification, the policy gate and the repeat path are now protocol-driven,
and `tests/integration/test_governed_loop.py` drives the whole loop against
the synthetic widget plugin so the platform tests its own machinery.

What remains true, and is a *property* rather than a limitation: a research
program needs an installed plugin that supplies a protocol, and says so
loudly when none is installed.

P3. ~~**Worker agents have no way to obtain plugin code.**~~ **Resolved
2026-07-30 (P-3), by deciding rather than by automating.** Plugin code
reaches a host the same way it reaches a coordinator: an operator installs
the distribution. `agent-install.sh --plugin <spec>` (repeatable, anything
pip accepts) and `$env:WARP_FORGE_PLUGINS` on Windows do it during install.
The alternatives were rejected on purpose — shipping plugin code inside the
job bundle makes the coordinator a code-distribution channel and needs
signing and staged rollback to be safe (F-11), and a container runtime per
capability is F-5's job, not a stopgap.

What *is* now automatic is everything downstream of that choice: an agent
discovers suites and job executors from the `forge.worker` entry point of
whatever is installed, reports which distributions it carries (including one
that failed to import) in its inventory, and refuses a job type no installed
plugin owns with a message naming the type and what the host can run.

What remains true: a host with no plugin installed validates on the baseline
suite and takes core work only. That is a property, not a gap — and the
compose `local-agent` sidesteps it entirely by running the same image as the
API, so it always has exactly the same plugins.

P4. ~~Plugin UI section markup lives in `index.html`.~~ **Closed
2026-07-29.** Plugin UI modules are served from their own distribution and
inject their own markup; `index.html` carries no plugin script tags and no
plugin elements.

P5. ~~**The Alembic history is deliberately unified.**~~ **Resolved
2026-07-30 (P-5).** A plugin that persists anything ships its own migration
branch with its own version table (`registry.add_migrations`), and
`python -m apps.coordinator.migrate` runs core first, then each installed
plugin's branch. Upgrading Forge never runs a plugin's migrations; upgrading
a plugin never touches core schema.

This was a live bug, not a tidiness item: a plugin whose tables were in no
migration had **no schema at all** on a server database. Confirmed against a
real PostgreSQL as `relation "pendulum_runs" does not exist` — invisible on
SQLite, where `create_all` runs.

What is still true, and is history rather than debt: the platform's chain
still creates geometry's and matter's tables, because those domains lived
here when those revisions were written and **migration history is
append-only** — rewriting them would strand every deployment that has run
them. `tests/unit/test_plugin_schema.py` grandfathers exactly those seven
tables by name and fails on any new one.

Fixing this exposed a second packaging fault of the family that has now bitten
four times (SAGE prompts, the SPA, plugin subpackages, and this): the platform
wheel shipped **no core migrations at all**, because `migrations/` sat at the
repo root where package data cannot reach it. It lives under `apps/` now, like
the prompts, and an installed platform can migrate its own database.

P6. **The MCP *resource* surface is still hardcoded to two plugins.** The
*tool* surface was opened up on 2026-07-31: the platform owns eight tools and
any installed plugin contributes its own, so a new domain's tools appear
without editing the platform. Resources did not follow. `apps/mcp/resources.py`
holds a literal `{"geometry": …, "matter": …}` map and a fixed list of
`warpforge://metrics/{name}`-style templates, so a third plugin can serve MCP
tools but cannot expose a single resource, and the platform's resource surface
still names two domains it is supposed to know nothing about.

No longer a correctness bug — the readers resolve through the plugin's own
module and a missing plugin gives an explicit resource error rather than an
import crash — but it is the last place where adding a domain means editing
the platform. What it needs is a resource contribution point on
`PluginRegistry` (template + reader), which is the same shape the tool
contribution point already has.

P11. **No CI runs the cross-repository suite, and it broke without anyone
noticing.** This repository's CI is green on its own 510 tests; the plugin
suite in forge-experiments runs only when a person runs it, because the
self-hosted runner is registered to `woody9k/warpforge` alone and there is no
organisation to share it with.

Authentication (#82, 2026-07-30) is what this cost. It is required by
default, and the platform turned it off for its *own* suite in
`tests/conftest.py`; forge-experiments had no equivalent, so every test there
that touches an authenticated route started returning `401` — 32 failures
across matter, pendulum and the whole SAGE vertical slice. Both repositories'
docs claimed the cross-repo suite passed throughout. Found on 2026-08-01 only
because a documentation pass tried to cite the test count and ran it.

Fixed in forge-experiments with a root `conftest.py`. The structural hole is
open: **a platform change is unverified against the plugins until a human runs
the other repository's suite.** Registering the same host as a second runner
would close it.

P7. ~~External plugins are honored but unproven.~~ **Closed 2026-07-29.**
Both domains install from a separate distribution and are discovered purely
through entry points; the full cross-repository suite, including the §21
governed loop, passes that way. A third plugin (pendulum-lab) written to the
published contract rather than extracted from this codebase also passes,
including through the browser. What is still untested is a plugin written by
someone outside this project — which is a documentation question now, not an
architectural one.
