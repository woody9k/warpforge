# SAGE runbook (v0.4)

Operations guide for the SAGE research-orchestration layer. Deployment truths
of the platform apply unchanged: authentication is required but is not TLS
(bind to localhost or front it with a proxy, limitations
#13), SQLite for dev / Postgres in compose, `FORGE_EAGER=1` for synchronous
no-broker runs.

## Enable / configure

SAGE is additive and always mounted; with no programs it does nothing.

| env | meaning |
|---|---|
| `FORGE_SAGE_PROVIDER` | *optional pin* on the model provider. Unset (the norm), the provider chosen on Admin → Providers wins; `mock` applies only when nobody has chosen |
| `FORGE_SAGE_MODEL` | hosted model id; default `claude-opus-5` |
| `ANTHROPIC_API_KEY` | credential for `anthropic`; read by the SDK only |
| `FORGE_SAGE_MOCK_SCRIPT` | JSON file scripting mock responses (tests/demos) |
| `FORGE_SAGE_LOCAL_PROVIDER` | provider spec backing the **local** tier; defaults to `FORGE_SAGE_PROVIDER` |
| `FORGE_SAGE_FRONTIER_PROVIDER` | provider spec backing the **frontier** tier; defaults to `FORGE_SAGE_PROVIDER` |
| `FORGE_SAGE_QUORUM_PROVIDERS` | comma-separated provider specs, one per quorum seat; **no default** |
| `FORGE_SAGE_EMBEDDER` | research-memory embedder: `local` (default, keyless) or `voyage` |
| `FORGE_SAGE_EMBED_MODEL` | embedding model id; **required** for `voyage`, no default |
| `VOYAGE_API_KEY` | credential for `voyage`; read by the SDK only |
| `FORGE_SAGE_CLAIM_LEASE_S` | how long a crashed holder blocks its idempotency key before takeover; default `900` |
| `FORGE_SAGE_CLAIM_WAIT_S` | how long a duplicate request waits for an in-flight one before returning 409; default `30` |
| `FORGE_SAGE_CLAIM_POLL_S` | poll interval while waiting; default `0.05` |

Raise `FORGE_SAGE_CLAIM_LEASE_S` if a single held operation can legitimately
run longer than 15 minutes (an eager geometry experiment on a warp metric,
for example). Lowering it only makes takeover of a crashed holder faster —
takeover never changes which object the key maps to, so an over-eager
takeover costs duplicated work, never a duplicated artifact.

The default deployment needs no credentials. Selecting `anthropic` requires
the optional extra (`pip install -e ".[llm]"`) **and** a credential; a missing
SDK, a missing credential, an unpriced `FORGE_SAGE_MODEL`, or an unknown
provider name all fail loud at first use — the gateway never falls back to the
mock. Credential values never appear in logs, ModelRun records, or API
responses (error text from the provider is scrubbed).

### Research-memory search

The default embedder (`local`) is deterministic, keyless and offline: hashed
word + character-4-gram vectors held in an in-process cache, no table and no
migration. It ranks by **lexical** similarity — it surfaces a rephrasing that
shares vocabulary with a falsified hypothesis, and misses a paraphrase that
does not (`limitations.md` S4). Nothing needs configuring to use it.

Selecting `voyage` requires the optional extra (`pip install -e ".[embeddings]"`),
a `VOYAGE_API_KEY`, **and** an explicit `FORGE_SAGE_EMBED_MODEL`. Any of those
missing fails loud at first use: the search never falls back to the local
embedder, because a silent switch would change what "similar" means without
anyone being told. Switching embedders invalidates nothing — the cache is
keyed by embedder name and the source records are untouched — but results will
differ, so change it deliberately, not mid-program.

To answer "why did/didn't that surface?", `apps.coordinator.sage_memory.debug_index(program_id, query)`
prints the per-record similarity, the negative-result flag, and the indexed
text. There is no cache-invalidation step to run: the index is derived, and
`sage_memory.clear_index()` is always safe.

Cost control before enabling a hosted provider: program budgets are enforced
by the coordinator (worst-case reservation before the call, actual usage
charged after), so set `Budget.limits` deliberately — pricing comes from the
`MODEL_PRICES_USD_PER_MTOK` table in `apps/coordinator/sage_gateway.py`, which
is hand-maintained and can drift from published prices. The hosted provider
has not been exercised against the live API (`limitations.md` S1a): run one
program at a small budget first and read the model-runs endpoint.

### Model routing (S-6, spec §11)

Which *tier* serves a role is scientific policy and lives on the program
(`ModelPolicy.local_roles` / `frontier_roles` / `quorum_roles`). Which
*provider and model* backs each tier is deployment config and lives in the
environment above. A **provider spec** is `<provider>[:<model>]` — e.g.
`anthropic:claude-haiku-4-5`, `mock:mock-a`.

Every role must be in exactly one of the three lists. An unassigned role, or a
role in two lists, fails loud at first use: there is no default tier, because a
wrong default silently picks who answers. The shipped default follows §11 —
manager/archivist local, planner/designer/analyst/skeptic frontier, quorum
empty.

To route the skeptic to a quorum, **move** it (do not copy it) and declare the
seats:

```bash
# ModelPolicy: frontier_roles=[planner, designer, analyst], quorum_roles=[skeptic]
export FORGE_SAGE_LOCAL_PROVIDER=anthropic:claude-haiku-4-5
export FORGE_SAGE_FRONTIER_PROVIDER=anthropic:claude-opus-5
export FORGE_SAGE_QUORUM_PROVIDERS=anthropic:claude-opus-5,anthropic:claude-sonnet-5
```

Quorum rules an operator has to know:

- **At least two distinct seats.** A repeated spec is refused — the same model
  asked twice is one opinion, not agreement.
- **A quorum costs N.** The gateway reserves the worst case for *every* seat
  before contacting *any* provider. If the budget cannot cover all N the
  quorum is refused (`BudgetExceeded`, one `rejected` ModelRun per planned
  seat, nothing spent) rather than run with fewer models. Size budgets for
  N × the single-call cost.
- **Only quorum-capable roles.** The archivist has no structured decision
  field, so configuring it for quorum fails loud.
- **Disagreement stops the loop.** A divided or incomplete quorum raises
  `QuorumUnresolved`; the run records a durable STOP and the REST proposal
  endpoint returns `409` with the full report. That is a result awaiting a
  director, not an error to retry.

Reading a routing decision: `GET /api/v1/sage/programs/{id}/model-runs` — each
run carries `routing` (tier, the rule that selected it, provider spec, and for
a quorum seat its `quorum_id`/`quorum_index`). The decision trail
(`…/decisions`) carries one `model_routing` record per invocation; for a quorum
it holds the whole report — every participant's projected answer and the
combination outcome.

**Honest status:** quorum has only ever been exercised with mock providers.
Nothing in this repo has run a multi-model quorum against a live API.

## Configuring a provider from the UI

Admin tab → **Providers**. Pick a provider, set its model
(and base URL for local servers), optionally paste an API key, save. **Test**
constructs the provider and reports what would go wrong — a missing SDK, an
unreadable key, an unreachable endpoint — without spending a model call.

The key is write-only: encrypted with a master key at
`$FORGE_DATA_DIR/provider-secret-key` (mode 600, generated on first use,
alongside the fabric CA key), and no endpoint ever returns it. The table shows
last-4 and a fingerprint so you can tell which key is stored and whether it
changed. Leaving the key field blank on save keeps the stored key; clearing it
is a separate explicit action.

Precedence: **the environment wins.** `ANTHROPIC_API_KEY` and
`FORGE_SAGE_MODEL` override anything stored, so adding this screen cannot
change how an env-configured deployment behaves.

> Back up `$FORGE_DATA_DIR/provider-secret-key` with the same care as the
> fabric CA key. Losing it makes stored credentials unrecoverable — they are
> re-enterable, but the service will not silently regenerate the key, because
> that would orphan every stored credential while appearing healthy.

> This does not make the service safe to expose. Authentication is required
> but the transport is plain HTTP
> (limitations #13): anyone who can reach the admin port can store a
> credential and cause it to be used. Bind to localhost.

## Disable procedure

1. Pause or stop every active program (each is immediate for its runs):

```bash
curl -X POST localhost:8000/api/v1/sage-admin/programs/<id>/pause \
  -H 'content-type: application/json' \
  -d '{"decision":"approve","decided_by":"director"}'
```

2. To hard-disable the surface entirely, remove the two `include_router`
   lines for `sage_router` / `sage_admin_router` in `apps/api/main.py` and
   restart. Persisted records remain intact and auditable; nothing else in
   the platform depends on them.

## Director workflow (the two human gates)

The web UI's **SAGE tab** covers this whole workflow as clicks (create →
activate → run → approve gates → inspect claims). The "director name" field
there is what lands in `decided_by` on every gate decision — it is
client-supplied and therefore only as meaningful as the deployment's trust
model (authentication is required, but the transport is plain HTTP —
localhost or a TLS proxy, limitations #13). The curl
equivalents:

```bash
# 1. create + activate a program (research surface + admin surface)
curl -X POST localhost:8000/api/v1/sage/programs -H 'x-idempotency-key: p1' \
  -H 'content-type: application/json' -d '{"name":"…","objective":"…",
  "autonomy_level":1,"allowed_matter_versions":["<config-id>"],
  "allowed_mutation_operators":["alter_separation"]}'
curl -X POST localhost:8000/api/v1/sage-admin/programs/<id>/activate \
  -H 'content-type: application/json' \
  -d '{"decision":"approve","decided_by":"director"}'

# 2. start an iteration and step it; it will block at each human gate
curl -X POST localhost:8000/api/v1/sage/programs/<id>/runs -H 'x-idempotency-key: r1'
curl -X POST localhost:8000/api/v1/sage/runs/<run-id>/step

# 3. gate 1 — hypothesis review
curl -X POST localhost:8000/api/v1/sage-admin/hypotheses/<hyp-id>/review …

# 4. gate 2 — plan approval (check the plan hash you are approving!)
curl localhost:8000/api/v1/sage-admin/approvals
curl -X POST localhost:8000/api/v1/sage-admin/approvals/<id>/decide …

# 5. optional — repeat the finished plan; promotes the claim 1 → 2 only if
#    the observables reproduce within the declared tolerance (decided in
#    code, no model involved).  Safe to re-issue: one repeat per plan.
curl -X POST localhost:8000/api/v1/sage/claims/<claim-id>/repeat \
  -H 'x-idempotency-key: rep1' -H 'content-type: application/json' \
  -d '{"relative_tolerance":1e-9,"absolute_tolerance":0.0}'
```

A repeat that returns `"promoted": false` is a result, not a failure: read
`repeat.failure` or `repeat.mismatches`, and expect the claim to be
`contested` with a reproducibility critique attached. Do not widen the
tolerance to make it pass — the tolerance you send is recorded in the
decision trail.

A 409 on decide means the plan changed after the approval was requested —
inspect the new plan and expect a fresh approval request. Never work around
it.

## Restart / recovery

On any restart, run one sweep (idempotent; also callable any time):

```bash
curl -X POST localhost:8000/api/v1/sage-admin/reconcile
```

It expires overdue approvals and re-drives every non-terminal run from its
persisted state. Duplicate submissions cannot occur (ledger-guarded); each
run reports `waiting_for` or its terminal `stop_reason`.

## Audit reads

Everything is inspectable per program under `/api/v1/sage/programs/<id>/…`:
`decisions` (content-hashed trail), `model-runs` (provider/version/prompt-
hash/tokens/cost), `tool-calls` (every attempt incl. denials), `plans`,
`claims` (+ `/api/v1/sage/claims/<id>` for verified evidence and unmet
promotion requirements), `critiques`, `approvals`, `budget`, `runs`.

The **SAGE tab covers all of these without curl.** Press *detail* on a
program and use the four sub-views under "Program views":

| sub-view | what it answers | endpoints it composes |
|---|---|---|
| Research graph | how the records link: program → hypotheses → plans → experiments → claims → critiques, with each evidence link drawn as a labelled edge; click a node for the raw record | `hypotheses`, `plans`, `claims`, `/claims/{id}`, `critiques` |
| Timeline | what happened when — model runs, decisions, tool calls (including denials), approvals, critiques, claims and run transitions in one chronological stream | `runs`, `hypotheses`, `plans`, `model-runs`, `tool-calls`, `approvals`, `critiques`, `claims`, `decisions` |
| Model runs | the provenance audit: provider, exact model version, prompt path + hash, tokens, cost, latency, status, and the stored structured output | `model-runs` |
| Budget & policy | limits vs. usage per dimension, autonomy level, which risk classes need a human, and every allowlist | `budget`, `policy` |

Two things the UI deliberately does not do: it never re-computes or asserts a
verdict (every number is a verbatim server read), and it renders all model-
authored text escaped — hostile planner output is stored verbatim by design
and stays inert in the browser. Contradiction records are the one persisted
entity the graph cannot draw; no read endpoint exposes them yet.

![SAGE research graph](screenshots/sage-graph.png)

## Demo

```bash
FORGE_EAGER=1 .venv/bin/python scripts/run_sage_demo.py
```

Runs the full vertical slice on the mock model against a temp database and
prints the audit trail (decisions, critiques, claim, evidence, bundles).

## Troubleshooting

| symptom | meaning / action |
|---|---|
| step returns `waiting_for: hypothesis_approval` | gate 1 — review the hypothesis |
| step returns `waiting_for: human_approval` | gate 2 — decide the pending approval |
| step returns `waiting_for: program_resumed` | program paused — resume via admin |
| run stops `policy denied …` | autonomy/allowlist refused an action; see `tool-calls` for the audited decision |
| run stops `evidence verification failed …` | a bundle failed re-verification — treat as an integrity incident, inspect the bundle on disk |
| 429 on propose | model-token budget exhausted; raise limits on a *new* program version or accept the stop |
| 503 `circuit open` | provider failing repeatedly; fix the provider, restart (or `reset_circuit()`), reconcile |
