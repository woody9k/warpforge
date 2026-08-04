# SAGE — Scientific Agentic Guidance and Experimentation (v0.4)

Subsystem design as built. The authoritative product/architecture spec lives
in `docs/SAGEarchitecture/`; this document records what v0.1 of SAGE actually
implements, the trust decisions behind it, and what is deliberately absent.

> **SAGE chooses what to investigate. Warp Forge decides what is valid.**

## 1. Why SAGE is separate from validation

SAGE is an orchestration layer that *proposes* — hypotheses, plans,
interpretations, critiques. It holds no scientific authority: solvers,
known-answer validation, funnel gates, bundle checksums, confidence ceilings,
and quarantine all remain in Warp Forge, unchanged and unbypassable. The
separation is structural, not behavioral:

- SAGE's only actions are the typed tools in `forge_sage.tools` — a closed,
  server-side registry with no shell, SQL, SSH, arbitrary-Python,
  certificate, provisioning, file, or network capability. Prompt content
  cannot add a tool.
- Submission tools call the **same** application services the human-facing
  API uses (`analyze_and_bundle`, the experiment engine). There is no
  SAGE-private execution path to weaken.
- A claim can only cite evidence the coordinator has re-verified in code
  (§5). A model summary is never evidence.

## 2. Layer map (as built)

```
packages/forge_sage      pure domain: entities, 9 state machines, policy
                         predicates (L0-L4, R0-R5), hard budgets, claim
                         ladder, evidence rules, tool registry, output schemas
apps/coordinator/
  sage_gateway.py        model gateway: mock + hosted Anthropic providers (all
                         SDK I/O confined here), structured-output-or-failed-
                         run, oversize cap, retries, circuit breaker, budget
                         gating, full ModelRun provenance
  sage_policy.py         the authorization choke point (enforced outside the
                         model); explicit auditable decisions
  sage_tools.py          tool dispatch: authorize → execute → append-only
                         sage_tool_calls audit for every attempt
  sage_evidence.py       evidence re-verification (checksums, ownership,
                         status) — the S-4 trust core
  sage_repeat.py         level-2 promotion: repeat-within-tolerance, decided
                         arithmetically with no model in the loop (§5.1)
  sage_runtime.py        the persisted research loop; DecisionRecord per
                         transition; ledger-backed resume map
  sage_scheduler.py      iteration start (loop caps) + advance-until-blocked
  sage_reconciler.py     restart recovery + approval expiry (idempotent)
apps/api/
  sage.py                research surface (/api/v1/sage) — model-adjacent
  sage_admin.py          director surface (/api/v1/sage-admin) — approvals
apps/mcp/                MCP adapter (S-5): server + tools_{geometry,matter,
                         fabric,research} + resources; optional `mcp` SDK
prompts/sage/*.md        versioned role prompts, content-hashed per ModelRun
```

Dependency rule preserved: `apps → packages`, never reverse; `forge_sage`
imports only pydantic + `forge_domain` + stdlib.

## 3. The research loop

One `ResearchRun` per iteration, driven through the spec §7 state machine.
Design invariants:

- **Durable by construction.** Each `advance()` does one state's work,
  persists results, emits a content-hashed `DecisionRecord`, and moves the
  state machine (illegal moves raise). Nothing lives only in memory.
- **The idempotency ledger is the resume map.** Everything an iteration
  creates is registered under a deterministic key
  (`run:<id>:hypothesis`, `plan:<id>:analysis:baseline`, …) so a crash at any
  point resumes by *finding* prior work, never repeating it. Replay of a
  finished run is a no-op.
- **Two human gates in v0.1**: hypothesis review, and plan approval bound to
  the plan's content hash. A changed plan invalidates its approval at both
  the admin endpoint (409) and the runtime re-check.
- **The skeptic has real authority.** A plan veto supersedes the plan and
  ends the iteration as a durable negative result; a result veto records the
  hypothesis inconclusive. Critiques are never deleted; the persisted
  critique record *is* the veto authority.

## 4. Model gateway and decision provenance

Every model invocation is a persisted `ModelRun`: provider, model, exact
version, prompt path + content hash, token/cost/latency, terminal status.
Outputs must validate against the role's schema or the run fails — malformed
prose is never salvaged, and there is no free-form role. What is persisted is
the concise structured decision, **never hidden chain-of-thought**; the audit
trail's claim is "this recorded decision was made with this recorded input
and output", not "this is what the model was thinking".

Three providers ship. Which one is active is a **stored decision** made by an
administrator on Admin → Providers; `FORGE_SAGE_PROVIDER` is an optional pin
that overrides it, and the screen says so rather than offering a control the
environment would silently beat. With nothing chosen and nothing pinned the
answer is `mock`. **A failure to read the stored choice raises** — it must
never resolve to the mock by accident, because canned text that looks like
reasoning is the one output this subsystem cannot be allowed to produce
silently.

- **`mock` (default)** — deterministic canned/scriptable outputs. It is the CI
  spine: the entire vertical slice runs without keys or network. The canned
  designer adapts to the calling program: it adopts the first entry of the
  `allowed_matter_versions` / `allowed_mutation_operators` allowlists from
  the prompt context, so a default (unscripted) stack drives a
  materializable plan out of the box; with no allowlist it names no
  configuration and plan materialization rejects it (fail closed).
- **`anthropic`** — hosted, behind the same `ModelProvider` interface. The SDK
  is an optional dependency (`pip install 'metric-forge[llm]'`) imported
  inside the constructor, so the module imports fine without it. The role
  prompt becomes the system prompt and the fenced untrusted context becomes
  the user message — the trust boundary the prompt already states, now
  structural. Structured output is requested via `output_config` with a
  schema derived from the role's pydantic model and reduced to the API's
  supported subset; a schema the subset cannot express (an open mapping) is
  omitted rather than silently distorted. Post-validation against the
  pydantic model remains the only gate. Usage is priced from one visible
  per-model constant — an unpriced model is refused at construction, because
  a silently free model would bypass the program budget.
- **`local`** — a self-hosted OpenAI-compatible server (Ollama, LM Studio,
  llama.cpp, vLLM) over plain `httpx`: `POST {base_url}/chat/completions`, no
  vendor SDK and no new dependency. `FORGE_SAGE_LOCAL_BASE_URL` and
  `FORGE_SAGE_LOCAL_MODEL` are both **required with no default** — a guessed
  port or model id would fail minutes later as a connection or 404 error
  instead of immediately as the configuration error it is.
  `FORGE_SAGE_LOCAL_API_KEY` is optional (most local servers ignore auth) and,
  when set, is scrubbed from provider error text like any other credential.
  Same system/user split, same trust boundary, same taxonomy. **Cost is
  always 0.0** — local inference has no per-token price — but reported tokens
  are still charged, because `model_tokens` limits and loop caps are
  governance controls, not billing estimates; free must not mean unbounded.

  Structured output walks a ladder of `response_format` modes, strongest
  first: the role's **full pydantic schema** as `json_schema`, then bare
  `json_object`, then unconstrained. A server that rejects a mode is demoted
  one rung, once, and the rung is remembered for the life of the provider so
  a doomed mode is attempted once rather than on every call. Every demotion
  is *recorded, never silent*: affected runs carry a note, and a warning is
  logged. Post-validation against the role's pydantic model is unchanged, so
  a demotion loses steering, never enforcement.

  It used to send `json_object` only, on the reasoning that `json_schema`
  support is inconsistent across local servers. That was true in general and
  wrong in practice for the one server this codebase has ever been driven
  against: **LM Studio answers `'response_format.type' must be 'json_schema'
  or 'text'`**, so `json_object` is precisely the mode it always refuses and
  every call there ran unconstrained. Two consequences worth keeping in mind
  when adding a provider:

  - a fallback that is never exercised in the deployment you actually run is
    indistinguishable from a fallback that is always exercised, unless the
    degradation is visible — which is why the note exists, and how this was
    found;
  - the `json_schema` rung sends the **full** schema, not the reduction
    `to_api_schema()` produces for the hosted API's subset. That reduction
    strips `minItems` among others, and a constrained local decoder given the
    reduced schema emitted valid JSON with **empty required lists** that then
    failed post-validation — the model obeyed the schema it was handed, and
    the constraint it broke had been removed on the way out.

  A server that
  reports no `usage` block is recorded the same way (`usage-not-reported:` in
  `model_version`, zero charged) rather than billed a fabricated estimate.
  `model_version` carries these notes because a terminal `ModelRun` is
  immutable and has no free-form field; recording them nowhere was the only
  alternative.

Failure mapping is explicit: timeout/connection/rate-limit/5xx are transient
(gateway retries, then `TIMEOUT`) — for `local` that includes a server that is
simply not running, which is a call-time transient, not a construction error;
other 4xx are terminal `FAILED`; a
content-policy refusal is a terminal `REJECTED` run carrying the refusal
category and, deliberately, does **not** trip the circuit breaker — the
provider is healthy, it declined. An unknown provider name, a missing SDK, or
a missing credential fails loud; nothing ever falls back to the mock.

Provider credentials are read from the environment by the SDK inside the
provider constructor only — never in model context, records, or API
responses. Error text crossing the provider boundary is scrubbed of any
configured credential value before it can reach a persisted ModelRun.

Neither the hosted nor the local provider has ever made a real HTTP request:
both are tested against fakes (a fake SDK object, an `httpx.MockTransport`),
because CI has no key, no network, and no model server (`limitations.md` S1a,
S1c).

### 4.1 Routing: tiers are policy, providers are deployment (S-6)

Spec §11 assigns each role to a model tier. `ModelPolicy.local_roles` /
`frontier_roles` / `quorum_roles` say *which tier* (scientific policy, versioned
with the program); `FORGE_SAGE_LOCAL_PROVIDER` / `FORGE_SAGE_FRONTIER_PROVIDER`
/ `FORGE_SAGE_QUORUM_PROVIDERS` say *which provider and model* back each tier
(deployment config). A provider spec is `<provider>[:<model>]`, so two seats of
one provider on different models are distinguishable.

There is **no default tier**. A role in no list, or in two, fails loud —
guessing would silently spend a different model's budget than the operator
authorised. A quorum role must be *moved* out of its single-model list, not
copied, so the configuration has exactly one reading.

Spec §11 ends "Persist every routing decision", and both halves of that are
literal. Each `ModelRun` carries a `routing` block — tier, the rule that
selected it (naming the policy field), the provider spec, and for a quorum seat
the `quorum_id`, size, and index. It is written **when the run is created**,
because a terminal ModelRun is immutable in the store and provenance cannot be
back-filled. Separately, every invocation emits a `model_routing`
`DecisionRecord`, so the decision trail answers "who decided this, and why
them?" without a join.

### 4.2 Quorum: agreement is a code rule over a decision projection

`quorum_roles` sends one invocation to N independently configured models with
the byte-identical prompt. Each seat is an ordinary run — same schema
validation, oversize cap, retry/circuit-breaker classification, budget
accounting, own persisted record — and the answers are combined by
`forge_sage.routing.combine_quorum`.

**The combination rule is code, never a model.** A model adjudicating its own
quorum reintroduces exactly the single point of failure the quorum removes: a
model that is confidently wrong will also confidently report that the panel
agrees with it.

**Agreement means unanimity on a decision projection**
(`QUORUM_RULE_ID = "unanimous-decision-projection/1"`). Byte equality over
whole outputs is useless — two models phrase a `rationale` differently every
time, so it would report permanent disagreement. So each role declares the
small canonical tuple of fields that actually carry the decision, and only
those are compared:

| role | projected decision |
|---|---|
| planner | predicted (observable, direction) pairs; observables; required validations |
| designer | plan steps (kind, configuration, operator, target, parameters) ; baselines; validations |
| analyst | whether an anomaly is reported; per-observable within/outside tolerance |
| skeptic | verdict; worst finding severity; finding categories |
| manager | the closed-vocabulary action; reallocations |
| archivist | **none — cannot take part in a quorum** |

Values are normalised (case, whitespace, ordering, 12-significant-digit floats)
so cosmetic differences do not read as dissent, while substantive ones always
do. Free text is excluded from the comparison but preserved in full on each
participant's own run. The archivist's output is entirely prose: there is no
honest code-level test for "two summaries say the same thing", so rather than
fake a similarity heuristic — or hand the adjudication to a model — configuring
it for quorum fails loud.

Three outcomes, all first-class and recorded:

- **`consensus`** — every seat answered and all projections are identical. The
  first seat in configured order is the representative whose full output flows
  downstream; the quorum attests the *projection*, not that seat's prose.
- **`divided`** — every seat answered and the projections differ. Every
  distinct position and who held it is recorded, no winner is chosen, nothing
  is averaged, and `QuorumUnresolved` is raised so no caller can proceed.
- **`incomplete`** — a seat produced no usable answer. The survivors are
  deliberately **not** combined: "3 models agreed" and "the 2 that answered
  agreed" are different claims and only one was authorised.

Unanimity rather than majority is a deliberate choice. A quorum is only invoked
for the consequential calls (§11: major anomaly, high-level promotion,
conflicting results, scope expansion), and in that regime a 2-of-3 split means
one independent reviewer dissented on a decision that matters. Voting that away
is the "silent relaxation" the platform forbids elsewhere, and majority
agreement between models from a similar training distribution is a weak
epistemic signal that manufactures confidence rather than evidence. A dissent
therefore escalates to a human — `advance()` already classifies `GatewayError`,
so a divided quorum becomes a durable STOP with the report in the decision
trail; the REST proposal endpoint returns 409 with the same report.

**Budgets are hard and a quorum multiplies cost by N.** The worst case for
*every* seat is reserved before *any* provider is contacted. A quorum that
cannot afford all N is refused — `BudgetExceeded`, one `rejected` ModelRun per
planned seat (providers never constructed, let alone called), nothing charged.
Quietly dropping to the seats it could afford would make the recorded outcome a
lie.

Quorum has only ever been run against **mock** providers (several
distinguishable `mock:<model>` seats, scripted independently through the
model-qualified `"<role>@<model>"` keys of `FORGE_SAGE_MOCK_SCRIPT`). No
multi-model quorum in this repo has ever contacted a live API — see
`limitations.md` S6.

## 5. Evidence and the claim ladder

`sage_evidence` re-derives every assertion before a claim can cite it:

1. the analysis record exists and its funnel status is `completed`;
2. **ownership**: the submission ledger proves this program's plan submitted
   it (model output cannot claim foreign or fabricated work);
3. the bundle manifest exists and **every artifact checksum re-verifies
   against the bytes on disk**; a single mismatch fails the bundle;
4. links store the manifest checksum and are re-verified again on demand, so
   post-link tampering is detected.

Steps 1 and part of 3 are the **domain's** to answer — what "completed"
means, where its bundles live, which manifest field names the artifact — and
they used to be answered here, by two hardcoded verifiers in a `_SOURCES`
table. A claim in any third domain could not be built at all. Since P-4 the
domain's `ExperimentProtocol.verify` answers them, running coordinator-side
so the submitter still never certifies its own output, and returning the two
fields the platform refuses to invent on its behalf: `manifest_checksum` and
`artifact_path`. The platform supplies what every domain needs —
`sage_evidence.verify_bundle` (re-read the manifest, re-derive every
checksum) and `sage_evidence.assert_owned` (prove the ledger).

Every arm's artifact is filed under one ledger-key shape,
`plan:<plan_id>:analysis:<arm>`, which is what lets ownership be proven in
both directions: forward from (plan, arm) when a link is built, and in
reverse from the artifact when a stored link is re-verified. An evidence
link's `source_type` is the protocol's `artifact_type`, so a stored claim
finds the protocol that can re-verify it — and says so plainly when that
plugin is not installed.

`submit_geometry_experiment` submits through the same
`runner.execute_experiment` path the human API uses — SAGE cannot skip a
validation, and the tool's own return value is derived from the manifest
re-read off disk rather than from anything the pipeline reported in memory.
Its metric allowlist is by **content hash** and fails closed
(`forge_sage.policies.metric_allowed`): an empty `allowed_metric_hashes`
permits nothing.

Claim levels 1–6 are enforced by `forge_sage.claims`: a new claim starts at
level 1, promotion is exactly one rung with accumulated requirements, and
level 6 is never autonomous. SAGE reaches **level 2 (reproducible
observation)** and stops there.

### 5.1 Level 2 — repeat within tolerance (`sage_repeat`)

`POST /api/v1/sage/claims/{id}/repeat` re-runs the claim's already-approved,
already-executed plan a second time — same configurations, same `max_gate`,
same plan-hash-derived seed — through the *same* `analyze_and_bundle` funnel
path, producing a second independent bundle per step. The mutated child
configuration is reused rather than re-derived: the mutation operator is
deterministic under the same seed, so re-running it would add a duplicate
lineage row without adding evidence.

**The tolerance decision is arithmetic, not editorial.** No model role is
invoked anywhere in the repeat; `matter_runner.compare_within_tolerance`
decides, and the declared tolerance is an explicit request parameter recorded
in the decision trail (defaults `DEFAULT_REPEAT_RELATIVE_TOLERANCE = 1e-9`,
`DEFAULT_REPEAT_ABSOLUTE_TOLERANCE = 0.0`, declared in `forge_sage.claims`
beside the requirement key). Semantics, per observable:

| case | verdict |
|---|---|
| both finite | agree iff `abs(a−b) ≤ rel·max(abs(a),abs(b)) + abs_tol` |
| NaN or ±Inf on either side | **mismatch** — never coerced, never equal to itself |
| `None` ("not computable") on both sides | agree |
| `None` vs a number | mismatch |
| key present in one run only | mismatch (never a skipped comparison) |
| `status`, `highest_gate_completed`, `phenotype_hash` differ | mismatch |
| zero comparable observables | error — a vacuous comparison is not a pass |

Non-finite values are persisted as `"nan"`/`"inf"`/`"-inf"` strings, because
`store._finite_json` (the Postgres JSON transport guard) would otherwise null
exactly the fact the report exists to record.

Promotion happens only when **all** of the following hold, all re-derived in
code: the claim's *existing* links still verify (`sage_evidence.verify_evidence_link`
— level 2 accumulates level 1's requirement, so a tampered original blocks
promotion however clean the repeat is); both repeat bundles verify (existence,
ledger-proven ownership, funnel status `completed`, per-artifact checksums);
and both comparisons agree. Then `assert_can_promote(1 → 2, …)` runs and the
claim gains two `reproduces` evidence links.

A repeat that runs and **disagrees** — or whose bundles fail verification — is
a durable negative result, never a retry into silence: `fails_to_reproduce`
counterevidence links (when the bundles at least verify), a persisted
reproducibility `Critique`, a `reject` DecisionRecord carrying the full
per-observable report, and the claim moved to `contested` through the domain
`transition()` guard. The endpoint returns 200: a negative result is an
outcome, not an error.

Restart safety follows the same reserve-first discipline as the loop. The
outcome DecisionRecord id is reserved under `plan:<id>:repeat1:decision`
*before* any side effect and written *last*, so it is the commit marker; the
two repeat analyses, the two evidence links, and the failure critique each
hold a reserved id too. The caller's `x-idempotency-key` is mapped onto the
same reserved decision id, which makes the repeat idempotent **per plan**, not
merely per request key — a second caller with a fresh key replays the first
outcome instead of burning a second execution.

### 5.2 Why level 3+ is still unreachable

A repeat here is the weakest useful reproduction: same code, same host, same
container, same seed. It shows the recorded result is a deterministic property
of the recorded inputs rather than an artifact of one transient execution. It
demonstrates **nothing** about numerical convergence (level 3 needs a
resolution study) or independence from this implementation and machine (level
4 needs B-2's independent solver and F-9's cross-architecture verification).
Neither requirement key has a producer anywhere in the platform, so
`assert_can_promote` refuses those rungs by construction — not by convention.
`sage_repeat` satisfies exactly one key, `repeated_result_within_tolerance`,
and refuses to act on a claim that is not at level 1.

### 5.3 Research memory search (S-7)

Durable memory is the four record types the archivist reads back —
hypotheses, claims, critiques, decisions — and the criterion that matters
(acceptance plan §12) is that **a similar future proposal surfaces the
falsified work it duplicates**. The previous search was `LIKE '%query%'`: one
contiguous substring of the serialized payload, so a rephrased duplicate of an
already-falsified hypothesis was invisible — precisely the failure the
archivist exists to prevent.

`apps/coordinator/sage_memory.py` ranks the same source rows by vector
similarity instead. The shape mirrors the model gateway: a pluggable
`Embedder` interface, a deterministic keyless default, hosted implementations
opt-in behind the same interface and never substituted silently.

- **Default embedder (`local`)** — hashed word unigrams plus in-word character
  4-grams, sublinear term weighting, L2-normalized, over the numpy the
  platform already depends on. No network, no key, no model download. Buckets
  come from `blake2b`, not `hash()`, because Python's string hash is salted
  per process and a `hash()`-based index would silently disagree with itself
  after a restart (there is a cross-process test for exactly this).
- **What it is not.** It measures shared vocabulary and shared morphology, not
  meaning. It matches "reducing the plate separation deepens the negative
  energy density" against "narrowing the gap between the Casimir plates
  increases the magnitude of the negative energy density" (four content words
  in common, plus inflections), and it will *not* match a true paraphrase with
  disjoint vocabulary. That limitation is asserted by a test, not just written
  down. Calling this "semantic search" without the caveat would overstate it;
  `limitations.md` S4 states it in the same terms.
- **Hosted (`voyage`)** — `FORGE_SAGE_EMBEDDER=voyage` plus the optional
  `embeddings` extra, a `VOYAGE_API_KEY`, and an explicit
  `FORGE_SAGE_EMBED_MODEL` (no default model id: the model *is* the definition
  of "similar", so it is the operator's choice). A missing SDK, credential, or
  model name raises with an install/config hint. It never degrades to the
  local embedder — silently changing what "similar" means would corrupt the
  archivist's judgement invisibly, and unlike a wrong answer it would leave no
  trace.
- **Negative results are weighted up, visibly.** A falsified hypothesis, a
  retracted or contested claim, an upheld or vetoing critique, and a
  rejecting/pausing decision each carry an explicit `NEGATIVE_RESULT_WEIGHT`
  multiplier applied *after* the relevance floor — so the weight reorders
  records that already matched and can never inject an irrelevant one. Every
  result carries its `score` and a `negative_result` flag, so the ranking is
  auditable rather than a hidden thumb on the scale.
- **The index has no authority.** Vectors are an in-process cache keyed by
  `(embedder, kind, sha256(text))` — no schema change, no migration, nothing
  persisted. Clearing it loses nothing and the next query rebuilds from the
  source rows; a cached vector that fails its invariants (wrong dimension,
  non-finite) is discarded with a WARNING and recomputed. A non-finite vector
  from an embedder is refused outright rather than cached, because a NaN in
  the index poisons every comparison against it silently. Spec §16: *search
  indexes never override source records*.

The tool contract is unchanged: `search_research_memory` still returns
`{"kind", "id", "record"}` with the source payload byte-for-byte, now ordered
by similarity and with `score`/`negative_result` added.

## 6. Budgets and policy

Enforced by the coordinator, outside the model, at three points: worst-case
reservation before any provider call; actual usage charged after; loop
iterations charged at run start with hard caps that move the program to
`budget_exhausted`. Policy checks (registry, role allowlist, program status,
autonomy level, risk class) produce explicit auditable decisions; every tool
attempt — allowed, denied, awaiting approval, errored — is one append-only
`sage_tool_calls` row. R4/R5 always require a human. Models cannot approve
themselves: the admin surface is a separate router that no tool can reach.

## 7. Restart and recovery

`sage_reconciler.reconcile()` expires stale approvals and re-drives every
non-terminal run through the same `advance()` as the live path. Because side
effects are ledger-guarded (reserve-first: every key is written before its
side effect) and state moves go through the domain state machine, recovery is
idempotent: no duplicate submissions or objects, and explicit
`waiting_for`/`stop_reason` on every run.

### The ledger claim (S1d)

Reserve-first made the *object* unique. It did not stop two simultaneous
requests with the same key from each invoking the model before either settled.
The ledger row therefore carries a claim as well as a mapping:

| column | meaning |
|---|---|
| `object_id` | the id the artifact has or will have — **never changes** |
| `state` | `reserved` while the work is unfinished, `completed` once observed done |
| `holder` / `claimed_at` | the lease: who is doing the work, and since when |

`store.idempotent_claim(...)` writes the row *before* the side effect (the
reserve-first rule is unchanged) and holds it for the duration. A second caller
with the same key sees the live holder and waits; when the holder finishes it
finds the object and replays it, so exactly one model call is spent. Three
failure modes, three explicit rules:

- **The holder crashed.** The lease expires (`FORGE_SAGE_CLAIM_LEASE_S`,
  default 900 s) and the next caller takes it over by compare-and-swap. 900 s
  is roughly 2.5x the longest legitimate hold — one model call at
  `ModelPolicy.request_timeout_s` (900 s) times `1 + max_retries`, plus the
  submission it guards. The choice is safe to be generous because a *wrong*
  takeover cannot corrupt anything: the `object_id` is untouched, so preempting
  a slow-but-alive holder costs duplicated work and still yields one object —
  exactly the behaviour that existed before claims.
- **The attempt failed cleanly.** Leaving the claim by raising releases the
  lease immediately and leaves `state='reserved'`, so the retry starts at once
  rather than waiting out the lease. Only a hard crash falls back to the lease.
- **The waiter is starved.** Waiting is bounded by `FORGE_SAGE_CLAIM_WAIT_S`
  (default 30 s); past that the caller fails loud — 409 on the API,
  `waiting_for="concurrent_step"` in the runtime (contention is not a
  scientific failure, so the run blocks rather than stopping).

Acquisition is one unique-constrained INSERT; takeover is one conditional
UPDATE whose row count decides the winner. Both are atomic statements on
SQLite and PostgreSQL alike, so the guarantee does not depend on
PostgreSQL-only locking — see `limitations.md` S1d for the contention
differences that remain.

## 7.1 Never rewriting history (S-9)

The principle is that scientific history is append-only. Making that true
required schema, not discipline.

`sage_entity_versions` is one append-only table, discriminated by
`entity_type`, holding every substantive version of the four entities whose
*substance* is history: `ResearchProgram`, `Hypothesis`, `ExperimentPlan`,
`Claim`. Each row carries the entity id, a store-assigned monotonic `version`
(starting at 1; the schema does not trust the entity's own `version` field),
the full payload snapshot, its `content_hash`, the `previous_hash` it chains
to, the top-level `changed_fields`, the `actor`, and the timestamp.

One table rather than four `sage_*_versions` tables, deliberately:

- **The write path is one function.** `_sage_merge` calls `_append_version`
  for every versioned row class, in the *same transaction* as the upsert, so
  current state and history can never disagree and a fifth versioned entity
  is a dict entry rather than a migration plus a forgotten call site. A
  guarantee that each caller must remember is not a guarantee.
- **History reads chronologically across entities.** "What happened in this
  program, in order" is one indexed query on `program_id`; with per-entity
  tables it is a four-way union.
- **The payload is opaque JSON either way**, so splitting the table would buy
  no query power for four times the schema.

A change is *substantive* when the persisted payload differs. The runtime
replays steps idempotently on resume and re-saves entities unchanged; those
re-saves append nothing, so a restart never inflates history (asserted
end-to-end in `test_sage_slice.py`: the recorded history is identical before
and after a replay).

Append-only is enforced, not promised: the store exposes no update or delete
for version rows, ORM `before_update`/`before_delete` events reject the flush
path, and a session-level `do_orm_execute` guard rejects bulk
`UPDATE`/`DELETE`. Terminal-record immutability is unchanged and still fires
first — a refused mutation of a terminal record leaves no version row, because
a rejected write is not history. What this does *not* stop is direct database
access; see `limitations.md` S2 for that and the rest of the honest boundary.

Reads are GET-only by construction:
`GET /api/v1/sage/history/{entity_type}/{entity_id}` (summaries, oldest
first), `…/{version}` (the full snapshot at that version), and
`GET /api/v1/sage/programs/{id}/history` (the whole program, optionally
filtered by `entity_type`).

## 8. Protocol surfaces: REST and MCP

Two surfaces, one set of services. `apps/mcp/` (S-5) serves the architecture
spec §13 surface — 18 tools, 7 `warpforge://` resource templates, 6 versioned
prompts — over stdio, behind the optional `mcp` extra (`pip install
'metric-forge[mcp]'`) imported lazily exactly like the gateway's Anthropic
SDK, so the package and the whole test suite run without it.

The adapter adds no authority and holds no logic of its own:

- **Static binding.** Each MCP tool name is bound *in server code* to one
  `(registry tool, role)` pair. A client cannot name a role, so the registry's
  per-role allowlist keeps its meaning; a binding naming an unknown tool or a
  role that tool forbids fails at import.
- **One choke point.** Tool calls go through `sage_tools.call_tool` —
  identical policy decisions, identical `sage_tool_calls` audit rows,
  identical honest failure for registry tools this phase has not implemented
  (six of the spec's names, which say so rather than stubbing). The two
  operations with no registry tool — program creation and run step — call the
  same `apps/api/sage.py` handler objects the REST routes expose, so drift
  between surfaces is impossible.
- **Reserve-first writes.** MCP writes take an `idempotency_key` argument and
  reserve the artifact's id via the same `store.record_idempotent` ledger
  before the side effect.
- **Untrusted input stays inert.** Undeclared tool arguments are refused
  loudly (`additionalProperties: false`) *and* projected out before dispatch;
  prompt arguments are fenced by the gateway's own untrusted-context builder.
  Nothing arriving over MCP can add a tool or widen a permission.
- **MCP identity is never admin identity.** `apps/mcp` does not import
  `sage_admin` or the reconciler, no tool name approves anything, and the
  suite drives the entire surface with every admin entry point booby-trapped
  to prove it. A model driving MCP cannot approve its own work.

Resource reads mirror the REST GET endpoints and are therefore unaudited R0
reads (`limitations.md` S5a), and the adapter has not yet been exercised
against a real MCP client (S5).

## 9. Deliberately absent in v0.1

- **A real MCP client session (S-5 remainder)** — the adapter ships (§8) but
  has only ever been driven by its own handlers, never by an MCP client.
- **A live model call of any kind (S-1 remainder)** — three providers ship
  (mock, hosted `anthropic`, local OpenAI-compatible `local`, §4) and routing
  and quorum ship on top of them (S-6, §4.1–4.2), but only the mock has ever
  actually run. Neither HTTP provider has made a real request, and no quorum
  has ever been served by a live model (`limitations.md` S1a, S1c).
- **Meaning-aware research memory (S-7 remainder)** — memory search is now
  vector similarity (§5.3), but the default embedder is lexical: it catches
  rephrasings that share vocabulary, not paraphrases that do not. Persistent
  vectors (pgvector), a program summary, and contradiction detection from
  spec §16 are still absent.
- **Contradiction records in the UI (S-8 remainder)** — the director tab
  ships the research graph, timeline, model-run provenance and
  budget/policy views, but contradictions are persisted with no read
  endpoint, so the graph cannot draw them.
- **Geometry-experiment execution** — the slice runs the matter path.
- **Campaign-scale autonomy** — the platform's campaign gates (B-2, B-5,
  B-7, B-13, B-18) still stand; SAGE does not open them.

See `docs/limitations.md` (S-entries) for the candid list,
`docs/sage-protocol.md` for the wire contract (identity split, idempotency,
blocking, error semantics), and `docs/sage-runbook.md` for operations
including the disable procedure.
