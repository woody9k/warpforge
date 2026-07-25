# SAGE runbook (v0.4)

Operations guide for the SAGE research-orchestration layer. Deployment truths
of the platform apply unchanged: no HTTP auth (bind to localhost, limitations
#13), SQLite for dev / Postgres in compose, `FORGE_EAGER=1` for synchronous
no-broker runs.

## Enable / configure

SAGE is additive and always mounted; with no programs it does nothing.

| env | meaning |
|---|---|
| `FORGE_SAGE_PROVIDER` | default model provider: `mock` (default, keyless), `anthropic` (hosted) or `local` (self-hosted, OpenAI-compatible) |
| `FORGE_SAGE_MODEL` | hosted model id; default `claude-opus-5` |
| `ANTHROPIC_API_KEY` | credential for `anthropic`; read by the SDK only |
| `FORGE_SAGE_LOCAL_BASE_URL` | OpenAI-compatible endpoint for `local`, **including** the `/v1` prefix; **required, no default** |
| `FORGE_SAGE_LOCAL_MODEL` | model id for `local` (e.g. `llama3.1:8b`); **required, no default** — or name it in the spec, `local:<model>` |
| `FORGE_SAGE_LOCAL_API_KEY` | optional bearer token for `local`; most servers ignore auth, some want a placeholder |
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

> **Two different "local"s.** `FORGE_SAGE_LOCAL_PROVIDER` names the provider
> spec backing the **local routing tier** (a policy concept, §11 — it can
> perfectly well point at a hosted model). `FORGE_SAGE_LOCAL_BASE_URL` /
> `_MODEL` / `_API_KEY` configure the **`local` provider** (a self-hosted
> server). To route the local tier at your own server:
> `FORGE_SAGE_LOCAL_PROVIDER=local:llama3.1:8b`.

### Running SAGE offline with Ollama

Zero marginal cost, no egress, works on a disconnected host. Any
OpenAI-compatible server does — LM Studio (`http://localhost:1234/v1`),
llama.cpp's server, vLLM (`http://localhost:8000/v1`); Ollama below because it
is the shortest path.

```bash
ollama serve &                       # exposes /v1 on port 11434
ollama pull llama3.1:8b
curl -s http://localhost:11434/v1/models   # sanity: the endpoint answers

export FORGE_SAGE_PROVIDER=local
export FORGE_SAGE_LOCAL_BASE_URL=http://localhost:11434/v1   # include /v1
export FORGE_SAGE_LOCAL_MODEL=llama3.1:8b
# export FORGE_SAGE_LOCAL_API_KEY=…    # only if a proxy in front demands one
FORGE_EAGER=1 .venv/bin/uvicorn apps.api.main:app --reload
```

Then create a program with a small `model_tokens` budget and step one
iteration, exactly as with any other provider. What to expect:

- **Both env vars are mandatory.** No base URL and no model id are guessed:
  either missing fails loud at first use naming the variable. A wrong port
  would otherwise surface as a connection error minutes later instead of the
  configuration error it is.
- **A stopped server is transient, not fatal.** Construction never contacts
  the server, so `ollama serve` being down means retries, then a `timeout`
  ModelRun, then the circuit breaker after three — restart the server and
  `sage_gateway.reset_circuit()` (or restart the API) to close it.
- **Cost is 0.0, tokens are not.** Every run charges the tokens the server
  reported, so `model_tokens` limits and loop caps still bind. A
  `model_cost_usd` limit does nothing here — bound offline programs by tokens
  and iterations.
- **Small models fail schema validation more often.** Structured output is
  requested as `response_format={"type":"json_object"}`; validation against
  the role's pydantic schema is unchanged, so a weak model yields more
  `failed` runs rather than lower-quality accepted science. If a role fails
  repeatedly, use a larger model for it — routing is per role
  (`FORGE_SAGE_FRONTIER_PROVIDER=anthropic:claude-opus-5` with
  `FORGE_SAGE_LOCAL_PROVIDER=local:llama3.1:8b` is a legitimate mixed
  deployment).
- **Degradation is visible, never silent.** If the server rejects
  `response_format`, the gateway retries the call once without it and records
  that on the run: `model_version` reads
  `llama3.1:8b [unconstrained: server rejected response_format=json_object]`,
  with a matching `WARNING` in the log. A server that reports no `usage` block
  is recorded the same way (`usage-not-reported: …`, zero tokens charged —
  never an invented estimate). Read both at
  `GET /api/v1/sage/programs/{id}/model-runs`.

**Honest status:** the `local` provider has never been run against a real
model server — every test drives an in-process fake transport
(`limitations.md` S1c). Treat your first offline program as an integration
test: one program, a small budget, and read the model runs.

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
model (no HTTP auth in v0.x; localhost only, limitations #13). The curl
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
| `cannot reach the local model server … (is it running?)` | `local` provider: server down or wrong port; runs land `timeout`, then the circuit opens |
| `requires FORGE_SAGE_LOCAL_BASE_URL` / `_MODEL` | `local` provider selected with nothing to talk to; both are mandatory, nothing is guessed, and it never falls back to the mock |
| `model_version` contains `unconstrained: …` | the local server rejected `response_format`; the call ran without the JSON constraint — expect more `failed` runs, and consider a server that supports JSON mode |
| `model_version` contains `usage-not-reported` | the local server sent no token counts; zero was charged, so that program's `model_tokens` ledger under-counts |
