# SAGE protocol (v0.4)

The wire-level contract for the SAGE surfaces, in the spirit of
`fabric-protocol.md`. Endpoint-by-endpoint reference lives in
[`docs/api.md`](api.md) (§SAGE); this note pins the cross-cutting rules a
client must honor. SAGE has **two protocol surfaces** — native REST over
`/api/v1` JSON, and the MCP adapter (S-5) — but only one set of services:
MCP adapts them, never bypasses them.

## Identity split (structural, not configurational)

| surface | prefix / transport | who | may |
|---|---|---|---|
| research | `/api/v1/sage` | model-adjacent / operators | create programs, propose hypotheses, start/step runs, read every record |
| research (MCP) | `apps/mcp` over stdio | MCP-speaking clients | the spec §13 tool/resource/prompt surface — a strict subset of research identity |
| admin | `/api/v1/sage-admin` | human research director | activate/pause/resume/stop programs, review hypotheses, decide approvals, reconcile |

No SAGE tool can reach the admin surface; approval authority never shares a
router with model-driven identity. Transport auth is the platform-wide story
(none in v0.x — localhost only, limitations #13).

## MCP surface (adapter, never a second source of truth)

Run it with `pip install 'metric-forge[mcp]'` then `python -m apps.mcp.server`
(stdio). Without the SDK the package still imports and starting fails loud
with the install hint.

Rules a client must expect:

- **Tools are statically bound, and the table is not fixed.** Each tool name
  maps to exactly one `(registry tool, role)` pair, declared in code rather
  than assembled at runtime; a client never supplies a role, so the registry's
  per-role allowlist keeps its meaning here. The *set* of names, though,
  depends on what is installed: the platform owns 8 (research + fabric) and
  each plugin contributes its own. A plugin may extend the surface but never
  rebind a platform tool, and a plugin whose tools fail to load is skipped
  rather than taking the surface down with it. Enumerate with `tools/list`;
  do not hardcode the table below.
- **Everything routes through the same choke point.** Tool calls go to
  `sage_tools.call_tool` — same policy evaluation, same append-only
  `sage_tool_calls` row, same errors. The two operations with no registry
  tool (`research.programs.create`, `research.run.step`) call the same
  `apps/api/sage.py` handler objects the REST routes expose.
- **Writes require `idempotency_key`** as a tool argument, with identical
  reserve-first semantics to the REST header (duplicates replay; a crashed
  attempt completes under its reserved id).
- **`additionalProperties: false` is enforced.** An undeclared argument is
  refused with an error naming the accepted keys, and handlers additionally
  project arguments down to what they declared.
- **Unimplemented spec tools fail loud.** `matter.configurations.create`,
  `plans.create`, `claims.create`, `critiques.create`, and `run.pause` name
  registry tools this phase has not wired; they error with "not available in
  this phase" and leave an audit row with outcome `unavailable`. Nothing is
  stubbed. `experiments.create` **is** wired now (S-4 remainder): it takes the
  `metric_hash`, `parameters`, `grid`, `energy_conditions`, and `seed` this
  surface declares, enforces the program's metric allowlist fail-closed, and
  runs the real pipeline. It is a write, so it reserves the experiment id
  first and requires an `idempotency_key` like the matter writes.
- **Errors carry the same detail as REST.** A policy denial surfaces as a tool
  error whose payload is the full auditable decision (the 403 body).
- **Resources** (`warpforge://metrics/{name}`, `…/experiments/{id}`,
  `…/experiments/{id}/manifest`, `…/research-programs/{id}`,
  `…/hypotheses/{id}`, `…/claims/{id}`, `…/policies/{id}`) mirror the REST GET
  surface and are unaudited R0 reads (limitations S5a).
- **Prompts** (`sage-plan-research-program`, `sage-design-experiment`,
  `sage-analyze-results`, `sage-criticize-plan`, `sage-challenge-claim`,
  `sage-summarize-program`) return the versioned `prompts/sage/*.md` files
  with their content hash. Client-supplied prompt arguments are embedded as
  **fenced untrusted data**, never as instructions.
- **No admin action exists on this surface.** No approve, reject, activate,
  resume, stop, hypothesis review, or reconcile — `apps/mcp` does not import
  the admin modules at all.

Not yet verified: a real MCP client session (limitations S5).

## Idempotency

Every research-surface write requires an `x-idempotency-key` header (422
without). Semantics: the key is bound to the object the request *will*
create, **before** side effects (including model spend). A duplicate key
replays the original object (`"replayed": true`) and burns no model budget; a
key from a crashed attempt is *completed* under its reserved id. Keys are
scoped per program (program creation uses the global scope).

One write is idempotent by *subject* as well as by key:
`POST /claims/{id}/repeat` reserves its outcome id under a plan-scoped ledger
key and maps the caller's key onto it, so a second caller with a fresh key
replays the first repeat rather than executing another one. Reusing one key
for a different operation in the same program is a 409, not a silent
cross-wire.

## Blocking and resumption

`POST /runs/{id}/step` is safe to call at any time. It returns:

- `waiting_for` — `hypothesis_approval` | `human_approval` |
  `program_resumed` | `results` — the run is blocked on something external;
  repeat the step after the gate clears.
- terminal `state` (`promote`/`branch`/`reject`/`pause`/`stop`) with
  `stop_reason` — stepping again is a no-op.

Restart recovery is the same operation (`POST /sage-admin/reconcile` sweeps
every non-terminal run); no client-side state is ever required.

## Error semantics

| code | meaning |
|---|---|
| 403 | policy denial — body carries the full auditable decision |
| 404 | unknown object |
| 409 | conflict: illegal state transition, already-decided approval, **or plan hash changed since approval was requested** (request a fresh approval; never bypass) |
| 422 | validation / missing idempotency key |
| 429 | budget exhausted (nothing was charged) |
| 502 | model run failed — body carries the persisted `model_run_id` to audit |
| 503 | provider circuit open |

## Versioning

Prompts, plans, decisions, and policies are content-hashed; approvals bind to
the hash the human saw. The API surface itself is versioned with the platform
(`/api/v1`, app version 0.4.0). Payload schemas are the Pydantic entities in
`packages/forge_sage` — the domain package is the schema authority.
