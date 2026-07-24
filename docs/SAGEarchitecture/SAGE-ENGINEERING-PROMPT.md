# Engineering Build Prompt — Warp Forge SAGE

You are implementing **Warp Forge SAGE**, the Scientific Agentic Guidance and Experimentation subsystem for Warp Forge.

Treat `SAGE-ARCHITECTURE-SPEC.md` as authoritative and `SAGE-ACCEPTANCE-AND-TEST-PLAN.md` as the release gate.

## Mission

Build an autonomous scientific orchestration layer that can form falsifiable hypotheses, design valid Warp Forge experiments, request approvals, execute approved work, inspect validated results, compare evidence, challenge its own conclusions, revise research direction, and preserve a complete scientific and operational audit trail.

Support frontier hosted models and smaller local models.

> **SAGE chooses what to investigate. Warp Forge decides what is valid.**

Never allow a model to bypass Warp Forge validation, scheduling, provenance, capability enforcement, confidence ceilings, or artifact verification.

## Existing platform assumptions

Warp Forge v0.3.x already provides Geometry Forge, Matter Forge, known-answer validation, experiment bundles/checksums, result-quality and confidence taxonomies, Worker Fabric jobs/attempts/leases/capabilities/placement/artifact quarantine, FastAPI, PostgreSQL, Redis/Celery, and a web UI. Preserve all existing paths. SAGE is additive.

## Required implementation

### 1. Domain package

Create `packages/forge_sage` with entities, states, policies, budgets, claims, evidence, decisions, tools, prompts, memory, planner, critic, and schemas. Use Pydantic and explicit state machines for ResearchProgram, Hypothesis, ExperimentPlan, ResearchRun, ModelRun, DecisionRecord, Claim, Critique, EvidenceLink, Budget, ApprovalRequest, ContradictionRecord, ModelPolicy, and AutonomyPolicy. Terminal states reject illegal transitions.

### 2. Persistence

Create SQLAlchemy models and Alembic migrations. Model runs, decisions, evidence links, critiques, approval decisions, and run transitions are append-only. Version mutable scientific entities rather than overwriting history. Link to existing experiment, validation, result, bundle, job, and attempt records.

### 3. Model gateway

Implement provider-neutral hosted, local OpenAI-compatible, and deterministic mock providers. Require structured schemas, timeouts, retries, role-based routing, token/cost accounting, model/version provenance, prompt hashes, error classification, and circuit breaking. Schema failures create failed ModelRuns. No provider SDK types in the domain package.

### 4. Versioned role prompts

Store repository prompt files for planner, designer, analyst, skeptic, campaign manager, and archivist. Prompts define role boundaries, prohibit unsupported claims, require exact evidence references, treat retrieved text as untrusted data, and require structured output. Persist path and content hash.

### 5. Policy engine

Enforce outside the model: autonomy Levels 0–4, risk R0–R5, role action allowlists, approval requirements, budgets, loop caps, experiment/concurrency/single-job limits, metric/model/mutation allowlists, parameter bounds, placement, and stop conditions. R4/R5 always require human approval. Models cannot approve themselves.

### 6. Typed tool registry

Implement the read/write tools in the architecture spec using existing application services. Every tool call records role, model run, input, output IDs, policy decision, timestamp, and idempotency key. Expose no shell, SQL, arbitrary Python, SSH, certificate, provisioning, unrestricted file, or unrestricted network tools.

### 7. Persisted research runtime

Create `sage_runtime.py`, `sage_scheduler.py`, and `sage_reconciler.py`. Implement:

```text
OBSERVE → HYPOTHESIZE → DESIGN → CRITIQUE_PLAN → POLICY_CHECK
→ AWAIT_APPROVAL/EXECUTE → WAIT_FOR_RESULTS → VALIDATE → INTERPRET
→ CHALLENGE_RESULT → UPDATE_MEMORY → PROMOTE/BRANCH/REJECT/PAUSE/STOP
```

Require persisted state, idempotent restart, asynchronous reconciliation, no duplicate submissions, explicit stop reasons, budget reconciliation, and pause/kill controls.

### 8. Evidence and claim enforcement

Verify evidence existence, program ownership, manifest path/checksum, validation ownership, non-quarantine status, result quality, independent verification, and skeptic requirements. Enforce claim levels in code. Level 6 cannot be autonomous.

### 9. Research memory

PostgreSQL is authoritative. Add search over hypotheses, plans, decisions, critiques, claims, negative results, and summaries. Maintain versioned program summaries and contradiction records. Search indexes never override source data.

### 10. API

Add `/api/v1/sage` for programs, hypotheses, plans, approvals, claims, critiques, runs, decisions, model runs, budgets, policies, and graph. Use Pydantic, trace IDs, idempotency keys, pagination, structured errors, and async semantics.

### 11. MCP

Add `apps/mcp` and expose the tools/resources/prompts in the spec. MCP and REST call the same services. MCP model identity is never admin identity.

### 12. UI

Add Research Programs, Research Graph, Approval Queue, Timeline, Claim Detail, Budget/Policy, and Model Runs. Show exact evidence, counterevidence, skeptic critiques, limitations, and missing promotion requirements.

### 13. First vertical slice

Build the exact baseline-plus-mutation scenario from the architecture spec. Use only trusted current Matter Forge capabilities. Require planner, human approval, designer, skeptic, execution, validation, analyst, skeptic challenge, evidence-linked conclusion, archivist update, and restart-safe replay. Do not activate full autonomous campaigns.

### 14. Security and observability

Implement role-scoped tools, policy checks, exact evidence validation, loop/cost limits, provider timeout, output caps, prompt-injection fixtures, immediate pause, admin-only approval, and denied-action audits. Emit model latency/tokens/cost, tools, denials, approvals, loop duration, jobs, promotions, vetoes, budgets, and provider failures. Extend health reporting.

## Engineering standards

Use strict typing, Pydantic, explicit state machines, deterministic hashes, UTC, idempotency keys, fail-loud behavior, immutable terminal records, persistent source-of-truth state, and migrations. Preserve all existing tests. Add unit, integration, security, restart-recovery, and end-to-end tests.

## Deliverables

- source implementation,
- migrations,
- role prompts,
- MCP server,
- API routes,
- UI views,
- tests,
- updated architecture/API/threat/limitations/backlog/validation docs,
- new SAGE design/protocol/runbook/validation docs,
- demo seed program,
- and an end-to-end evidence bundle.

Document why SAGE is separate from validation, why MCP is an adapter, local/frontier routing, decision provenance without hidden chain-of-thought claims, claim enforcement, budgets, prompt versioning, restart recovery, and unavailable v0.1 capabilities.

The implementation is not complete until every requirement in `SAGE-ACCEPTANCE-AND-TEST-PLAN.md` passes. Do not weaken acceptance criteria. If something cannot be implemented, fail loudly, document it, add backlog, and leave it unavailable.

> Build the scientist. Preserve the skeptic. Trust the evidence.
