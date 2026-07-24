# Warp Forge SAGE — Architecture and Product Specification

**Version:** 0.1-draft  
**Target platform:** Warp Forge v0.3.x  
**Subsystem:** SAGE, Scientific Agentic Guidance and Experimentation

## 1. Purpose

SAGE is the autonomous scientific intelligence layer for Warp Forge. Warp Forge remains the deterministic computational laboratory: metrics, Matter Forge, validation, bundles, provenance, worker scheduling, capability enforcement, artifact verification, and distributed execution. SAGE performs the adaptive research work: forming hypotheses, designing experiments, requesting approvals, interpreting validated results, challenging conclusions, revising strategy, managing bounded budgets, and preserving an auditable scientific record.

The governing rule is:

> **SAGE chooses what to investigate. Warp Forge decides what is valid.**

## 2. Product goal

A human research director provides an objective such as:

> Search for spacetime or matter configurations that improve selected warp-related observables while reducing exotic-energy requirements and remaining within declared engineering constraints.

Within an approved envelope, SAGE should:

1. Inspect available metrics, matter models, instruments, worker capabilities, and prior results.
2. Propose falsifiable hypotheses.
3. Design experiments and counter-experiments.
4. Request approval where policy requires it.
5. Execute approved work through Warp Forge.
6. Interpret only validated results.
7. Promote, reject, branch, or quarantine candidates.
8. Maintain a persistent research graph.
9. Stop when budget, policy, scientific, or human-defined conditions are met.
10. Escalate anomalies and potentially important findings.

Support frontier hosted models and smaller local models.

## 3. Non-goals

SAGE v0.1 is not:

- a replacement for Warp Forge validation or solvers,
- a free-form shell or arbitrary-code agent,
- an internet-exposed autonomous service,
- a system that may rewrite scientific history,
- a system that may silently relax constraints,
- or a system that may declare discovery from model confidence alone.

## 4. Architectural position

```text
Human Research Director
  goals · budgets · approvals · stop conditions
                 │
                 ▼
Warp Forge SAGE
  programs · hypotheses · plans · claims · critiques
  planner · designer · analyst · skeptic · manager · archivist
                 │
       Native SAGE API + MCP
                 │
                 ▼
Warp Forge
  Geometry Forge · Matter Forge · Worker Fabric · Validation
                 │
                 ▼
CPU · GPU · verification hosts · storage
```

SAGE is additive. Existing Warp Forge APIs, queues, workers, bundles, and validation paths remain operational.

## 5. Major components

### 5.1 SAGE Core

Pure domain package:

```text
packages/forge_sage/
  entities.py
  states.py
  policies.py
  budgets.py
  claims.py
  evidence.py
  decisions.py
  tools.py
  prompts.py
  memory.py
  planner.py
  critic.py
  schemas.py
```

No application-layer imports.

### 5.2 Coordinator runtime

```text
apps/coordinator/sage_runtime.py
apps/coordinator/sage_scheduler.py
apps/coordinator/sage_reconciler.py
```

Responsibilities: invoke models, dispatch typed tools, enforce policy, pause for approval, reconcile asynchronous jobs, record decisions, and advance persisted state machines.

### 5.3 API

```text
apps/api/sage.py
```

Expose research programs, hypotheses, plans, decisions, claims, critiques, budgets, approvals, model runs, and activity.

### 5.4 MCP server

```text
apps/mcp/
  server.py
  tools_geometry.py
  tools_matter.py
  tools_fabric.py
  tools_research.py
  resources.py
```

MCP is an adapter, not the source of truth. MCP tools use the same services as the native API.

### 5.5 Model gateway

Provider-neutral abstraction supporting hosted models, local OpenAI-compatible models, and deterministic mocks. Require structured output, retries, timeouts, model routing, token/cost accounting, and exact model/version provenance. Provider-specific SDK types may not leak into SAGE Core.

## 6. Agent roles

Roles remain explicit even when one model performs several roles.

### Research Planner

Converts objectives into falsifiable hypotheses, measurable observables, constraints, required validation, and success/failure criteria.

### Experiment Designer

Creates valid Warp Forge experiment or Matter Forge specifications, selects grids, precision, placement, validation, and resource estimates. It cannot submit arbitrary code.

### Results Analyst

Summarizes validated results, compares baselines, identifies anomalies, distinguishes observation from interpretation, and links every claim to exact evidence.

### Skeptic

Attempts to falsify results. It checks coordinate artifacts, resolution, proxy exploitation, omitted energy or support terms, shared-backend dependence, physical constructibility, and alternative explanations.

### Campaign Manager

Allocates approved budgets, prioritizes work, manages retries and branches, pauses low-value avenues, and promotes promising candidates.

### Archivist

Maintains durable research memory, negative results, dead ends, contradictions, concise summaries, and evidence-linked decision history.

## 7. Autonomous research loop

Persist this state machine:

```text
OBSERVE
  → HYPOTHESIZE
  → DESIGN
  → CRITIQUE_PLAN
  → POLICY_CHECK
  → AWAIT_APPROVAL or EXECUTE
  → WAIT_FOR_RESULTS
  → VALIDATE
  → INTERPRET
  → CHALLENGE_RESULT
  → UPDATE_MEMORY
  → PROMOTE | BRANCH | REJECT | PAUSE | STOP
```

Every transition produces a DecisionRecord. No research loop may exist only in conversation history.

## 8. Core domain model

### ResearchProgram

Fields: id, name, description, objective, status, owner, policy profile, budget, model policy, allowed metric hashes, allowed matter versions, allowed mutation operators, allowed worker tags, stop conditions, success conditions, current summary, version, timestamps.

Statuses: draft, awaiting_approval, active, paused, budget_exhausted, completed, cancelled, quarantined.

### Hypothesis

Fields: statement, rationale, falsifiable predictions, falsification conditions, observables, required validations, assumptions, confidence, parent, status, creator ModelRun, version.

Statuses: proposed, under_review, approved, testing, supported, weakened, falsified, inconclusive, superseded, rejected.

### ExperimentPlan

Fields: hypothesis, rationale, experiment specs, baselines, comparison strategy, validations, resource estimate, placement, cost estimate, risk class, approval requirement, plan hash, status, version.

### ResearchRun

One persisted autonomous-loop iteration: program, iteration, state, active role, timestamps, stop reason, policy/budget snapshots, state hash.

### ModelRun

Record provider, model, exact version, role, prompt template and hash, input references, structured output, schema version, token usage, monetary cost, latency, status, and error. Store concise structured decisions, not hidden chain-of-thought.

### DecisionRecord

Record decision type, summary, alternatives, selected action, rationale, confidence, evidence, policy checks, budget effect, model run, and deterministic hash.

### Claim

Fields: statement, level, status, confidence, supporting evidence, counterevidence, limitations, required next validation, creator, reviewer, version.

Claim levels:

1. observation
2. reproducible_observation
3. numerically_converged
4. independently_reproduced
5. physically_plausible_candidate
6. experimentally_supported

SAGE may not assign level 6 autonomously. Promotion is enforced in code.

### Critique

Target, type, statement, severity, proposed counter-test, evidence, status, creator.

### EvidenceLink

Claim, source type/id, artifact path/checksum, result field, validation ID, and relationship: supports, contradicts, qualifies, reproduces, fails_to_reproduce, baseline_for.

### Budget

Track CPU core-hours, GPU-hours by class, wall time, storage, model tokens, model cost, experiment count, concurrency, maximum single-job cost, and maximum loop iterations. Budgets are hard constraints enforced by the coordinator.

### ApprovalRequest

Action, target, reason, risk class, estimated cost, expiration, requester, decision maker, status, notes, timestamps.

### ContradictionRecord

Link conflicting claims, severity, detected evidence, status, and skeptic resolution.

## 9. Scientific trust model

### Separation

SAGE may propose, select, compare, prioritize, interpret, and challenge. Warp Forge validates schemas, runs solvers, verifies checksums, determines convergence, enforces capabilities and confidence ceilings, and quarantines invalid artifacts.

### Evidence before claims

A result summary without immutable bundle and validation references cannot support promotion.

### Independent criticism

No candidate advances beyond reproducible observation without a skeptic pass. No candidate reaches independently reproduced without Warp Forge anti-affinity requirements.

### No silent relaxation

SAGE may not silently lower precision, reduce resolution, remove validations, weaken anti-affinity, change energy accounting, widen physical constraints, ignore failed gates, or substitute unsupported models. Any change creates a new versioned plan and decision.

### Durable negative results

Retain falsified hypotheses, failed plans, quarantined artifacts, abandoned branches, contradictory results, and stop reasons.

## 10. Policy and autonomy

### Autonomy levels

- Level 0, Advisory: inspect and propose only.
- Level 1, Approved-plan execution: execute an immutable approved plan.
- Level 2, Bounded campaign autonomy: branch, mutate, retry, and reprioritize within explicit bounds.
- Level 3, Hypothesis autonomy: propose/test new hypotheses inside an approved program; new families require approval.
- Level 4, Program autonomy: allocate resources across hypotheses; major claims and high-cost actions require approval.

v0.1 fully implements Levels 0 and 1 plus a constrained Level 2 vertical slice.

### Risk classes

- R0: read-only inspection
- R1: low-cost baseline
- R2: bounded trusted-model experiment
- R3: large campaign or expensive resource use
- R4: new metric/model/solver/provisioning action
- R5: public claim or publication

R4 and R5 always require human approval in v0.1.

## 11. Model routing

Local model: monitoring, structured summaries, retry classification, allowlisted mutations, routine archivist work.

Frontier model: hypothesis generation, novel design, anomaly interpretation, literature synthesis, skeptic review, strategy revision.

Multi-model quorum: major anomaly, high-level promotion, conflicting results, or scope expansion.

Persist every routing decision.

## 12. Tool surface

### Read tools

list_metrics, get_metric, list_matter_models, get_matter_configuration, get_material, list_instruments, list_worker_capabilities, get_worker_fleet_summary, get_experiment, get_experiment_results, get_experiment_validations, get_bundle_manifest, compare_experiments, list_prior_hypotheses, search_research_memory, get_budget, get_policy.

### Write tools

create_hypothesis, revise_hypothesis, create_experiment_plan, request_plan_approval, submit_geometry_experiment, create_matter_configuration, mutate_matter_configuration, submit_matter_analysis, request_independent_verification, create_claim, create_critique, update_research_summary, pause_research_program, stop_research_program.

### Prohibited

No arbitrary shell, SQL, unrestricted file writes, worker SSH, certificate administration, provisioning execution, arbitrary Python evaluation, or unrestricted network access.

## 13. MCP surface

Tools:

```text
warp_forge.metrics.list
warp_forge.metrics.get
warp_forge.experiments.create
warp_forge.experiments.get
warp_forge.experiments.results
warp_forge.experiments.validations
warp_forge.experiments.compare
warp_forge.matter.configurations.create
warp_forge.matter.configurations.mutate
warp_forge.matter.configurations.simulate
warp_forge.workers.capabilities
warp_forge.research.programs.create
warp_forge.research.hypotheses.create
warp_forge.research.plans.create
warp_forge.research.claims.create
warp_forge.research.critiques.create
warp_forge.research.run.step
warp_forge.research.run.pause
```

Resources:

```text
warpforge://metrics/{name}
warpforge://experiments/{id}
warpforge://experiments/{id}/manifest
warpforge://research-programs/{id}
warpforge://hypotheses/{id}
warpforge://claims/{id}
warpforge://policies/{id}
```

Prompts: sage-plan-research-program, sage-design-experiment, sage-analyze-results, sage-criticize-plan, sage-challenge-claim, sage-summarize-program.

## 14. Native API

Implement `/api/v1/sage` endpoints for programs, hypotheses, plans, approvals, claims, critiques, runs, decisions, model runs, budgets, policies, and the research graph. Long-running loops are asynchronous. Mutations require idempotency keys.

## 15. Structured model outputs

Every model output validates against Pydantic/JSON Schema. A schema failure creates a failed ModelRun. Never guess from malformed prose.

## 16. Research memory

PostgreSQL is authoritative. Add semantic search over hypotheses, rationales, decisions, critiques, claims, negative results, and summaries. Maintain a versioned concise program summary. Detect likely contradictions and route them to the skeptic. Search indexes never override source records.

## 17. Provenance

Record program/run IDs, provider/model/version, prompt path/hash, structured input references, structured output, policy version, budget snapshot, tool calls and object IDs, decision, evidence, timestamp, and software version. Prompts are versioned repository files.

## 18. Security

Threats include prompt injection, unauthorized tool attempts, malformed outputs, runaway loops, budget exhaustion, false promotion, fabricated evidence, privilege confusion, and contaminated memory.

Mitigate with untrusted-data treatment, role tool allowlists, schema validation, coordinator-enforced budgets, loop caps, exact evidence verification, code-based promotion rules, separate admin approval, append-only audits, and immediate pause/kill controls.

## 19. Reliability

Research loops survive restart; waiting jobs reconcile idempotently; duplicate responses do not duplicate experiments; terminal records remain immutable; provider outages pause/reroute per policy; partial iterations resume from persisted state.

## 20. UI

Add SAGE views for Research Programs, Research Graph, Approval Queue, Research Timeline, Claim Detail, Budget/Policy, and Model Runs. Prioritize auditability over spectacle.

## 21. Initial vertical slice

1. Create a program.
2. Planner proposes one hypothesis.
3. Human approves.
4. Designer creates one trusted baseline and one deterministic allowlisted mutation.
5. Skeptic critiques the plan.
6. Human approves execution.
7. SAGE submits both analyses.
8. Warp Forge validates both bundles.
9. Analyst compares them.
10. Skeptic checks confidence, convergence, energy accounting, and tolerance.
11. SAGE records a level-1 observation or an inconclusive/rejected result.
12. Archivist updates memory.
13. Full replay and audit are available.

Do not activate campaign-scale autonomous search in this slice.

## 22. Phases

0. Contracts, entities, policy, budgets, tools, prompts, persistence.
1. Read-only copilot.
2. Approved execution with analyst/skeptic and evidence-linked claims.
3. MCP adapter.
4. Bounded autonomy with hard budgets and deterministic loop runner.
5. Multi-model routing.
6. Research graph and campaign integration only after scientific gates permit it.

## 23. Definition of done

SAGE v0.1 is complete when it can create a program, generate a schema-valid hypothesis, obtain critique and approval, submit trusted Warp Forge work, reconcile results, create an evidence-linked claim with code-enforced level, survive restart, stop on hard budget, expose equivalent MCP/REST behavior, and do all of this without shell/SQL/SSH/provisioning/network escape. Existing Warp Forge v0.3 behavior must remain compatible.
