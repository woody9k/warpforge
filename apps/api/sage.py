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
    DecisionRecord,
    DecisionType,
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
        budget=Budget(limits=req.budget_limits),
        stop_conditions=req.stop_conditions,
        success_conditions=req.success_conditions,
    )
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

    # Reserve the idempotency key *before* any model budget is spent.  The
    # ledger maps the key to the hypothesis id that this request will create;
    # a duplicate key either replays the finished hypothesis or — if a prior
    # attempt crashed between reserving and creating — completes it under the
    # same reserved id, so duplicates can never double-spend into two objects.
    reserved_id = new_id()
    effective_id = store.record_idempotent(program.id, key, "hypothesis", reserved_id)
    if effective_id != reserved_id:
        finished = store.load_hypothesis(effective_id)
        if finished is not None:
            return {"hypothesis": finished, "replayed": True}
        reserved_id = effective_id  # crashed attempt — complete it idempotently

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
    except sage_gateway.ProviderUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc

    if run.status != ModelRunStatus.SUCCEEDED:
        raise HTTPException(502, {
            "model_run_id": run.id, "status": run.status.value, "error": run.error})

    try:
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
    critiques, limitations, and what promotion still requires."""

    payload = store.load_claim(claim_id)
    if payload is None:
        raise HTTPException(404, f"unknown claim {claim_id!r}")
    from forge_sage import ClaimLevel, missing_requirements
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
    return {
        "claim": payload,
        "evidence": evidence,
        "critiques": critiques,
        "next_level": int(next_level) if next_level else None,
        "missing_for_next_level": (
            missing_requirements(next_level, {"valid_evidence_link"})
            if next_level else []),
    }


@router.get("/programs/{program_id}/critiques")
def list_critiques(program_id: str) -> list[dict]:
    _load_program(program_id)
    return store.critiques_for_program(program_id)


@router.get("/programs/{program_id}/approvals")
def list_approvals(program_id: str) -> list[dict]:
    _load_program(program_id)
    return store.approvals_for_program(program_id)
