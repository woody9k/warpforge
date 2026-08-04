"""SAGE research API (v0.1 read-only copilot phase).

`/api/v1/sage` — programs, hypotheses, model runs, decisions, tool-call audit,
budget, and policy.  The only mutations in this phase are program creation and
planner hypothesis proposal; both require an ``x-idempotency-key`` header and
a duplicate key returns the original object (spec §14).

Trust boundaries (mirrors the fabric/agents router split):

* This router carries **research** identity only.  It exposes no approval
  decisions, no admin actions, and no path by which model output can widen its
  own permissions — approval endpoints arrive on a separate admin surface in
  the runtime phase (S-3), exactly as fabric admin lives apart from agents.
* Policy denials return 403 with the full auditable decision; every attempt is
  already recorded server-side before the response leaves.
"""

from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from apps.coordinator import sage_gateway, store
from apps.coordinator.sage_policy import PolicyDenied, authorize
from apps.coordinator.sage_tools import ToolExecutionError, call_tool
from forge_domain.entities import new_id
from forge_sage import (
    AutonomyLevel,
    AutonomyPolicy,
    Budget,
    BudgetExceeded,
    BudgetLimits,
    Claim,
    DecisionRecord,
    DecisionType,
    DEFAULT_REPEAT_ABSOLUTE_TOLERANCE,
    DEFAULT_REPEAT_RELATIVE_TOLERANCE,
    ExperimentPlan,
    ModelPolicy,
    ResearchProgram,
    Role,
)
from forge_sage.states import ModelRunStatus

router = APIRouter(prefix="/api/v1/sage", tags=["sage"])

#: Idempotency scope for program creation (no program id exists yet).
_GLOBAL_SCOPE = "_global"


def _require_key(key: str | None) -> str:
    if not key:
        raise HTTPException(422, "x-idempotency-key header is required for writes")
    return key


def _load_program(program_id: str) -> ResearchProgram:
    payload = store.load_program(program_id)
    if payload is None:
        raise HTTPException(404, f"unknown research program {program_id!r}")
    return ResearchProgram.model_validate(payload)


# ------------------------------------------------------------------- programs

class ProgramCreateRequest(BaseModel):
    name: str
    objective: str
    description: str = ""
    owner: str = ""
    autonomy_level: int = Field(default=0, ge=0, le=4)
    max_loop_iterations: int = Field(default=25, ge=1)
    budget_limits: BudgetLimits = Field(default_factory=BudgetLimits)
    #: Output cap, per-call timeout, retries and tier routing.  Exposed
    #: because the defaults are tuned for a fast hosted model and are wrong
    #: for a local reasoning one — which is a supported deployment — and
    #: until now the only way to change them was to build the program in
    #: Python.  Omit it and the defaults apply unchanged.
    model_policy: ModelPolicy = Field(default_factory=ModelPolicy)
    allowed_metric_hashes: list[str] = Field(default_factory=list)
    allowed_matter_versions: list[str] = Field(default_factory=list)
    allowed_mutation_operators: list[str] = Field(default_factory=list)
    stop_conditions: list[str] = Field(default_factory=list)
    success_conditions: list[str] = Field(default_factory=list)


@router.post("/programs", status_code=201)
def create_program(req: ProgramCreateRequest,
                   x_idempotency_key: str | None = Header(default=None)) -> dict:
    key = _require_key(x_idempotency_key)
    existing = store.idempotent_object_id(_GLOBAL_SCOPE, key)
    if existing is not None:
        original = store.load_program(existing)
        if original is None:  # ledger points at a vanished object — fail loud
            raise HTTPException(500, "idempotency ledger references missing program")
        return {"program": original, "replayed": True}

    program = ResearchProgram(
        name=req.name, objective=req.objective, description=req.description,
        owner=req.owner,
        policy=AutonomyPolicy(
            level=AutonomyLevel(req.autonomy_level),
            allowed_metric_hashes=req.allowed_metric_hashes,
            allowed_matter_versions=req.allowed_matter_versions,
            allowed_mutation_operators=req.allowed_mutation_operators,
            max_loop_iterations=req.max_loop_iterations,
        ),
        model_policy=req.model_policy,
        budget=Budget(limits=req.budget_limits),
        stop_conditions=req.stop_conditions,
        success_conditions=req.success_conditions,
    )
    with store.acting_as(f"api:create_program:{req.owner or 'anonymous'}"):
        store.save_program(program)
    store.record_idempotent(_GLOBAL_SCOPE, key, "program", program.id)
    return {"program": program.model_dump(mode="json"), "replayed": False}


@router.get("/programs")
def list_programs(limit: int = 100) -> list[dict]:
    return store.list_programs(limit=min(limit, 500))


@router.get("/programs/{program_id}")
def get_program(program_id: str) -> dict:
    return _load_program(program_id).model_dump(mode="json")


# ----------------------------------------------------------------- hypotheses

@router.post("/programs/{program_id}/propose-hypothesis", status_code=201)
def propose_hypothesis(program_id: str,
                       x_idempotency_key: str | None = Header(default=None)) -> dict:
    """Run the planner (through the gateway) and persist its hypothesis.

    Policy is checked *before* any model budget is spent; a failed or rejected
    model run is returned as a structured 502 with its persisted run id.
    """

    key = _require_key(x_idempotency_key)
    program = _load_program(program_id)

    # Reserve the idempotency key *before* any model budget is spent, and hold
    # the reservation for the whole request.  The ledger maps the key to the
    # hypothesis id this request will create; a duplicate key either replays
    # the finished hypothesis or — if a prior attempt crashed between reserving
    # and creating — completes it under the same reserved id.  Holding the
    # claim is what stops two *simultaneous* duplicates from each invoking the
    # model (limitations S1d): the second waits for the first and replays it.
    try:
        with store.idempotent_claim(program.id, key, "hypothesis", new_id()) as claim:
            return _propose_hypothesis_held(program, key, claim.object_id)
    except store.IdempotencyClaimBusy as exc:
        # Fail loud rather than duplicate the spend; the id is already reserved,
        # so retrying with the same key converges on the same hypothesis.
        raise HTTPException(409, str(exc)) from exc


def _propose_hypothesis_held(program: ResearchProgram, key: str,
                             reserved_id: str) -> dict:
    """The body of ``propose_hypothesis``, run while holding the ledger claim."""

    finished = store.load_hypothesis(reserved_id)
    if finished is not None:
        return {"hypothesis": finished, "replayed": True}

    # Authorize the eventual write before invoking the model at all.
    decision = authorize(program, Role.PLANNER, "create_hypothesis")
    if not decision.allowed or decision.requires_approval:
        store.save_tool_call(
            program_id=program.id, role=Role.PLANNER.value,
            tool_name="create_hypothesis", allowed=False, model_run_id=None,
            payload={"policy": decision.to_payload(), "stage": "pre-model"})
        raise HTTPException(403, decision.to_payload())

    context = {
        "objective": program.objective,
        "prior_hypotheses": store.hypotheses_for_program(program.id),
        "allowed_metric_hashes": program.policy.allowed_metric_hashes,
        "allowed_matter_versions": program.policy.allowed_matter_versions,
        "allowed_mutation_operators": program.policy.allowed_mutation_operators,
    }
    try:
        run, program = sage_gateway.invoke_role(program, Role.PLANNER, context)
    except BudgetExceeded as exc:
        raise HTTPException(429, f"budget exhausted: {exc}") from exc
    except sage_gateway.QuorumUnresolved as exc:
        # A divided or incomplete quorum has no answer to return.  409, not
        # 502: nothing malfunctioned — the panel did not agree, which is a
        # recorded scientific outcome awaiting a human (spec §11).
        raise HTTPException(409, {"error": "quorum_unresolved",
                                  "quorum": exc.report.model_dump(mode="json")}) from exc
    except sage_gateway.ProviderUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc

    if run.status != ModelRunStatus.SUCCEEDED:
        raise HTTPException(502, {
            "model_run_id": run.id, "status": run.status.value, "error": run.error})

    try:
        with store.acting_as(f"api:propose_hypothesis:{Role.PLANNER.value}"):
            result = call_tool(program, Role.PLANNER, "create_hypothesis",
                               {"planner_output": run.structured_output,
                                "model_run_id": run.id,
                                "hypothesis_id": reserved_id},
                               model_run_id=run.id, idempotency_key=key)
    except PolicyDenied as exc:
        raise HTTPException(403, exc.decision.to_payload()) from exc
    except ToolExecutionError as exc:
        raise HTTPException(502, str(exc)) from exc

    hyp_id = result["hypothesis_id"]

    decision_record = DecisionRecord(
        program_id=program.id,
        decision_type=DecisionType.PROPOSE_HYPOTHESIS,
        summary="planner proposed a hypothesis",
        selected_action="create_hypothesis",
        model_run_id=run.id,
        evidence_ids=[],
        policy_checks=decision.to_payload(),
        budget_effect={"model_tokens": run.prompt_tokens + run.completion_tokens,
                       "model_cost_usd": run.cost_usd},
    )
    store.save_decision(decision_record)

    return {"hypothesis": store.load_hypothesis(hyp_id), "model_run_id": run.id,
            "decision_id": decision_record.id, "replayed": False}


@router.get("/programs/{program_id}/hypotheses")
def list_hypotheses(program_id: str) -> list[dict]:
    _load_program(program_id)
    return store.hypotheses_for_program(program_id)


# ----------------------------------------------------------------- audit reads

@router.get("/programs/{program_id}/model-runs")
def list_model_runs(program_id: str, limit: int = 200) -> list[dict]:
    _load_program(program_id)
    return store.model_runs_for_program(program_id, limit=min(limit, 500))


@router.get("/programs/{program_id}/decisions")
def list_decisions(program_id: str, limit: int = 500) -> list[dict]:
    _load_program(program_id)
    return store.decisions_for_program(program_id, limit=min(limit, 1000))


@router.get("/programs/{program_id}/tool-calls")
def list_tool_calls(program_id: str, limit: int = 500) -> list[dict]:
    _load_program(program_id)
    return store.tool_calls_for_program(program_id, limit=min(limit, 1000))


@router.get("/programs/{program_id}/budget")
def get_budget(program_id: str) -> dict:
    return _load_program(program_id).budget.model_dump(mode="json")


@router.get("/programs/{program_id}/policy")
def get_policy(program_id: str) -> dict:
    program = _load_program(program_id)
    return {"autonomy": program.policy.model_dump(mode="json"),
            "model_policy": program.model_policy.model_dump(mode="json")}


# -------------------------------------------------------------- research runs

@router.post("/programs/{program_id}/runs", status_code=201)
def start_run(program_id: str,
              x_idempotency_key: str | None = Header(default=None)) -> dict:
    """Start (or resume-find) the next loop iteration for an active program."""

    from apps.coordinator import sage_scheduler
    _require_key(x_idempotency_key)
    _load_program(program_id)
    existing = store.idempotent_object_id(program_id, x_idempotency_key)
    if existing is not None:
        return {"run": store.load_research_run(existing), "replayed": True}
    try:
        run = sage_scheduler.start_research_run(program_id)
    except sage_scheduler.RunNotStartable as exc:
        raise HTTPException(409, str(exc)) from exc
    store.record_idempotent(program_id, x_idempotency_key, "research_run", run.id)
    return {"run": run.model_dump(mode="json"), "replayed": False}


@router.post("/runs/{run_id}/step")
def step_run(run_id: str) -> dict:
    """Advance a run until it blocks or terminates.  Idempotent: every side
    effect inside the loop is guarded by the ledger, so stepping an already-
    blocked or finished run repeats nothing."""

    from apps.coordinator import sage_scheduler
    from forge_sage import ResearchRun
    payload = store.load_research_run(run_id)
    if payload is None:
        raise HTTPException(404, f"unknown research run {run_id!r}")
    run = ResearchRun.model_validate(payload)
    result = sage_scheduler.advance_until_blocked(run)
    return {"run": result["run"].model_dump(mode="json"),
            "trace": result["trace"], "waiting_for": result["waiting_for"]}


@router.get("/runs/{run_id}")
def get_run(run_id: str) -> dict:
    payload = store.load_research_run(run_id)
    if payload is None:
        raise HTTPException(404, f"unknown research run {run_id!r}")
    return payload


@router.get("/programs/{program_id}/runs")
def list_runs(program_id: str) -> list[dict]:
    _load_program(program_id)
    return store.research_runs_for_program(program_id)


@router.get("/programs/{program_id}/plans")
def list_plans(program_id: str) -> list[dict]:
    _load_program(program_id)
    return store.plans_for_program(program_id)


@router.get("/programs/{program_id}/claims")
def list_claims(program_id: str) -> list[dict]:
    _load_program(program_id)
    return store.claims_for_program(program_id)


@router.get("/claims/{claim_id}")
def get_claim(claim_id: str) -> dict:
    """Claim detail: level, evidence (verified fields), counterevidence,
    critiques, limitations, the repeat outcome, and what promotion requires."""

    from apps.coordinator import sage_repeat

    payload = store.load_claim(claim_id)
    if payload is None:
        raise HTTPException(404, f"unknown claim {claim_id!r}")
    from forge_sage import ClaimLevel, cumulative_requirements, missing_requirements
    level = ClaimLevel(payload["level"])
    next_level = (ClaimLevel(int(level) + 1)
                  if int(level) < int(ClaimLevel.EXPERIMENTALLY_SUPPORTED) else None)
    evidence = store.evidence_for_claim(claim_id)
    # Critiques attach to the claim itself AND to the artifacts its evidence
    # cites (plan/result critiques) — the skeptic's record travels with the
    # claim, not just with the object it originally targeted.
    critique_targets = [claim_id] + sorted({e["source_id"] for e in evidence})
    critiques = [c for target in critique_targets
                 for c in store.critiques_for_target(target)]
    # What the claim's *current* level already proves is the accumulated
    # requirement set for that level — deriving it from the level (rather than
    # assuming level 1) is what makes the level-2 answer honest.
    satisfied = set(cumulative_requirements(level))
    return {
        "claim": payload,
        "evidence": evidence,
        "critiques": critiques,
        "satisfied_requirements": sorted(satisfied),
        "next_level": int(next_level) if next_level else None,
        "missing_for_next_level": (
            missing_requirements(next_level, satisfied) if next_level else []),
        # None until a repeat has been run; the full comparison report
        # (tolerance, per-observable deltas, mismatches) once it has.
        "reproduction": sage_repeat.outcome_for_claim(
            payload["program_id"], claim_id),
    }


class RepeatRequest(BaseModel):
    """Declared tolerance for the level-2 repeat.

    Both bounds are explicit and recorded in the decision trail; the defaults
    come from ``forge_sage.claims`` rather than from a constant buried here.
    """

    relative_tolerance: float = Field(
        default=DEFAULT_REPEAT_RELATIVE_TOLERANCE, ge=0.0)
    absolute_tolerance: float = Field(
        default=DEFAULT_REPEAT_ABSOLUTE_TOLERANCE, ge=0.0)


@router.post("/claims/{claim_id}/repeat")
def repeat_claim(claim_id: str, req: RepeatRequest | None = None,
                 x_idempotency_key: str | None = Header(default=None)) -> dict:
    """Re-run this claim's plan and, if it reproduces, promote level 1 → 2.

    The comparison is arithmetic in the coordinator — no model is invoked and
    no model opinion can affect the result.  A repeat that runs but disagrees
    returns 200 with ``promoted: false``, counterevidence links and a persisted
    critique: a negative result is an outcome, not an error.

    Idempotent, and idempotent per *plan* as well as per key: the outcome
    decision id is reserved in the ledger before any side effect, so a replay
    (or a second key) returns the original outcome instead of re-running.
    """

    from apps.coordinator import sage_repeat

    key = _require_key(x_idempotency_key)
    req = req or RepeatRequest()
    payload = store.load_claim(claim_id)
    if payload is None:
        raise HTTPException(404, f"unknown claim {claim_id!r}")
    claim = Claim.model_validate(payload)
    program = _load_program(claim.program_id)

    plan_id = sage_repeat.plan_for_claim(program.id, claim_id)
    if plan_id is None:
        raise HTTPException(409, (
            f"no ledger-proven plan produced claim {claim_id!r}; only claims "
            f"created by this program's own research runs can be repeated"))
    plan_payload = store.load_plan(plan_id)
    if plan_payload is None:  # ledger points at a vanished object — fail loud
        raise HTTPException(500, f"plan {plan_id!r} referenced by the ledger is gone")
    plan = ExperimentPlan.model_validate(plan_payload)

    # Reserve-first, twice over: the plan-scoped key holds the id the outcome
    # decision will get, and the caller's idempotency key is then mapped onto
    # that same id, so every caller converges on one repeat per plan.
    outcome_id = sage_repeat.reserve_outcome(program.id, plan_id)
    mapped = store.record_idempotent(program.id, key, "decision", outcome_id)
    if mapped != outcome_id:
        raise HTTPException(409, (
            f"idempotency key {key!r} was already used for a different "
            f"operation in this program"))

    try:
        with store.acting_as("api:repeat_claim"):
            outcome = sage_repeat.run_repeat(
                program, claim, plan, decision_id=outcome_id,
                relative_tolerance=req.relative_tolerance,
                absolute_tolerance=req.absolute_tolerance)
    except sage_repeat.RepeatNotPossible as exc:
        raise HTTPException(409, str(exc)) from exc
    except PolicyDenied as exc:
        raise HTTPException(403, exc.decision.to_payload()) from exc
    except ToolExecutionError as exc:
        raise HTTPException(502, str(exc)) from exc

    return {"repeat": outcome, "claim": store.load_claim(claim_id)}


# ------------------------------------------------------------ version history
#
# GET only, by construction: history is append-only in the store (there is no
# update or delete path to expose), so there is nothing here but reads.

@router.get("/programs/{program_id}/history")
def program_history(program_id: str, entity_type: str | None = None,
                    limit: int = 1000) -> list[dict]:
    """Every recorded version of this program's scientific entities, in order."""
    _load_program(program_id)
    try:
        return store.versions_for_program(program_id, entity_type=entity_type,
                                          limit=min(limit, 2000))
    except store.UnknownVersionedEntity as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/history/{entity_type}/{entity_id}")
def entity_history(entity_type: str, entity_id: str, limit: int = 500) -> list[dict]:
    """Version history of one entity (program | hypothesis | plan | claim)."""
    try:
        versions = store.entity_versions(entity_type, entity_id,
                                         limit=min(limit, 2000))
    except store.UnknownVersionedEntity as exc:
        raise HTTPException(422, str(exc)) from exc
    if not versions:
        raise HTTPException(404, f"no version history for {entity_type} {entity_id!r}")
    return versions


@router.get("/history/{entity_type}/{entity_id}/{version}")
def entity_history_version(entity_type: str, entity_id: str, version: int) -> dict:
    """The full snapshot of one entity as it was at ``version``."""
    try:
        snapshot = store.entity_version(entity_type, entity_id, version)
    except store.UnknownVersionedEntity as exc:
        raise HTTPException(422, str(exc)) from exc
    if snapshot is None:
        raise HTTPException(
            404, f"{entity_type} {entity_id!r} has no version {version}")
    return snapshot


@router.get("/programs/{program_id}/critiques")
def list_critiques(program_id: str) -> list[dict]:
    _load_program(program_id)
    return store.critiques_for_program(program_id)


@router.get("/programs/{program_id}/approvals")
def list_approvals(program_id: str) -> list[dict]:
    _load_program(program_id)
    return store.approvals_for_program(program_id)
