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
  sage_gateway.py        model gateway: mock provider, structured-output-or-
                         failed-run, oversize cap, retries, circuit breaker,
                         budget gating, full ModelRun provenance
  sage_policy.py         the authorization choke point (enforced outside the
                         model); explicit auditable decisions
  sage_tools.py          tool dispatch: authorize → execute → append-only
                         sage_tool_calls audit for every attempt
  sage_evidence.py       evidence re-verification (checksums, ownership,
                         status) — the S-4 trust core
  sage_runtime.py        the persisted research loop; DecisionRecord per
                         transition; ledger-backed resume map
  sage_scheduler.py      iteration start (loop caps) + advance-until-blocked
  sage_reconciler.py     restart recovery + approval expiry (idempotent)
apps/api/
  sage.py                research surface (/api/v1/sage) — model-adjacent
  sage_admin.py          director surface (/api/v1/sage-admin) — approvals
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

v0.1 ships the deterministic mock provider only. It is the CI spine: the
entire vertical slice runs without keys or network. Hosted/local providers
and multi-model routing/quorum are S-series follow-ons behind the same
interface; provider credentials, when they arrive, live only inside provider
constructors — never in model context, records, or API responses.

## 5. Evidence and the claim ladder

`sage_evidence` re-derives every assertion before a claim can cite it:

1. the analysis record exists and its funnel status is `completed`;
2. **ownership**: the submission ledger proves this program's plan submitted
   it (model output cannot claim foreign or fabricated work);
3. the bundle manifest exists and **every artifact checksum re-verifies
   against the bytes on disk**; a single mismatch fails the bundle;
4. links store the manifest checksum and are re-verified again on demand, so
   post-link tampering is detected.

Claim levels 1–6 are enforced by `forge_sage.claims`: a new claim starts at
level 1, promotion is exactly one rung with accumulated requirements, and
level 6 is never autonomous. v0.1 can produce **level 1 (observation) only**
— higher rungs require repeat-within-tolerance, convergence studies, and the
independent-verification path (B-2/F-9), none of which are wired yet.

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
`waiting_for`/`stop_reason` on every run. One residual, stated honestly: two
*truly concurrent* identical write requests can each spend one model call
before the ledger settles — the final object is still unique
(`limitations.md` S1d; threat model).

## 8. Deliberately absent in v0.1

- **MCP adapter (S-5)** — the native API is the only surface.
- **Hosted/local model providers and routing/quorum (S-1 rest, S-6).**
- **Semantic research memory (S-7)** — memory search is SQL text-match.
- **SAGE UI (S-8)** — API-only; audit reads exist for all records.
- **Geometry-experiment execution** — the slice runs the matter path.
- **Campaign-scale autonomy** — the platform's campaign gates (B-2, B-5,
  B-7, B-13, B-18) still stand; SAGE does not open them.

See `docs/limitations.md` (S-entries) for the candid list,
`docs/sage-protocol.md` for the wire contract (identity split, idempotency,
blocking, error semantics), and `docs/sage-runbook.md` for operations
including the disable procedure.
