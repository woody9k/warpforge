# SAGE protocol (v0.4)

The wire-level contract for the SAGE surfaces, in the spirit of
`fabric-protocol.md`. Endpoint-by-endpoint reference lives in
[`docs/api.md`](api.md) (§SAGE); this note pins the cross-cutting rules a
client must honor. SAGE v0.1 has exactly one protocol surface — native REST
over `/api/v1` JSON; MCP (S-5) will adapt these same services, never bypass
them.

## Identity split (structural, not configurational)

| surface | prefix | who | may |
|---|---|---|---|
| research | `/api/v1/sage` | model-adjacent / operators | create programs, propose hypotheses, start/step runs, read every record |
| admin | `/api/v1/sage-admin` | human research director | activate/pause/resume/stop programs, review hypotheses, decide approvals, reconcile |

No SAGE tool can reach the admin surface; approval authority never shares a
router with model-driven identity. Transport auth is the platform-wide story
(none in v0.x — localhost only, limitations #13).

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
