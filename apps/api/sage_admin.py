"""SAGE admin API — the human research director's surface.

Separate router from `apps/api/sage.py` for the same reason `fabric.py` is
separate from `agents.py`: **approval authority must never share a surface
with model-driven identity.**  No SAGE tool reaches these endpoints, the tool
registry contains nothing that can call them, and model output cannot approve
itself by construction (acceptance plan §14).

Deployment note: like the rest of the platform, v0.x has no HTTP auth
(limitations #13 — bind to localhost).  The trust split here is structural;
transport auth arrives with the platform-wide auth story.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from apps.coordinator import sage_reconciler, store
from forge_sage import (
    ApprovalRequest,
    DecisionRecord,
    DecisionType,
    Hypothesis,
    IllegalTransition,
    ResearchProgram,
    transition,
)
from forge_domain.entities import utcnow
from forge_sage.states import ApprovalStatus, HypothesisStatus, ProgramStatus

router = APIRouter(prefix="/api/v1/sage-admin", tags=["sage-admin"])


class AdminDecision(BaseModel):
    decision: str  # "approve" | "reject"
    decided_by: str
    notes: str = ""


def _record_admin_action(program_id: str, decision_type: DecisionType,
                         summary: str, body: AdminDecision, action: str) -> None:
    """Every admin action lands in the program's decision trail — the audit
    must show who gated what, and when, not just the resulting state."""
    store.save_decision(DecisionRecord(
        program_id=program_id, decision_type=decision_type, summary=summary,
        selected_action=action, rationale=body.notes,
        policy_checks={"decided_by": body.decided_by, "surface": "sage-admin"}))


def _director(body: AdminDecision):
    """Attribute the version rows an admin action appends to the human who
    decided it — the history should name the director, not the process."""
    return store.acting_as(f"director:{body.decided_by}")


def _guard(fn):
    try:
        return fn()
    except IllegalTransition as exc:
        raise HTTPException(409, str(exc)) from exc


def _load_program(program_id: str) -> ResearchProgram:
    payload = store.load_program(program_id)
    if payload is None:
        raise HTTPException(404, f"unknown research program {program_id!r}")
    return ResearchProgram.model_validate(payload)


# ------------------------------------------------------------ program control

@router.post("/programs/{program_id}/activate")
def activate_program(program_id: str, body: AdminDecision) -> dict:
    """DRAFT → AWAITING_APPROVAL → ACTIVE, recorded to the program owner."""

    program = _load_program(program_id)
    if program.status == ProgramStatus.DRAFT:
        program.status = _guard(lambda: transition(
            program.status, ProgramStatus.AWAITING_APPROVAL))
    program.status = _guard(lambda: transition(program.status, ProgramStatus.ACTIVE))
    program.owner = program.owner or body.decided_by
    program.updated_at = utcnow()
    with _director(body):
        store.save_program(program)
    _record_admin_action(program.id, DecisionType.ACTIVATE,
                         "program activated by director", body, "activate")
    return {"id": program.id, "status": program.status.value}


@router.post("/programs/{program_id}/pause")
def pause_program(program_id: str, body: AdminDecision) -> dict:
    """Immediate pause: the scheduler refuses new runs, handlers stop advancing."""

    program = _load_program(program_id)
    program.status = _guard(lambda: transition(program.status, ProgramStatus.PAUSED))
    program.updated_at = utcnow()
    with _director(body):
        store.save_program(program)
    _record_admin_action(program.id, DecisionType.PAUSE,
                         "program paused by director", body, "pause")
    return {"id": program.id, "status": program.status.value}


@router.post("/programs/{program_id}/resume")
def resume_program(program_id: str, body: AdminDecision) -> dict:
    program = _load_program(program_id)
    program.status = _guard(lambda: transition(program.status, ProgramStatus.ACTIVE))
    program.updated_at = utcnow()
    with _director(body):
        store.save_program(program)
    _record_admin_action(program.id, DecisionType.RESUME,
                         "program resumed by director", body, "resume")
    return {"id": program.id, "status": program.status.value}


@router.post("/programs/{program_id}/stop")
def stop_program(program_id: str, body: AdminDecision) -> dict:
    """Authorized stop → CANCELLED (terminal; resumption requires a new program)."""

    program = _load_program(program_id)
    program.status = _guard(lambda: transition(program.status, ProgramStatus.CANCELLED))
    program.updated_at = utcnow()
    with _director(body):
        store.save_program(program)
    _record_admin_action(program.id, DecisionType.STOP,
                         "program stopped by director", body, "stop")
    return {"id": program.id, "status": program.status.value}


# --------------------------------------------------------- hypothesis review

@router.post("/hypotheses/{hypothesis_id}/review")
def review_hypothesis(hypothesis_id: str, body: AdminDecision) -> dict:
    payload = store.load_hypothesis(hypothesis_id)
    if payload is None:
        raise HTTPException(404, f"unknown hypothesis {hypothesis_id!r}")
    hyp = Hypothesis.model_validate(payload)
    if body.decision == "approve":
        if hyp.status == HypothesisStatus.PROPOSED:
            hyp.status = _guard(lambda: transition(
                hyp.status, HypothesisStatus.UNDER_REVIEW))
        hyp.status = _guard(lambda: transition(hyp.status, HypothesisStatus.APPROVED))
    elif body.decision == "reject":
        hyp.status = _guard(lambda: transition(hyp.status, HypothesisStatus.REJECTED))
    else:
        raise HTTPException(422, f"decision must be approve|reject, got {body.decision!r}")
    with _director(body):
        store.save_hypothesis(hyp)
    _record_admin_action(hyp.program_id, DecisionType.HUMAN_REVIEW,
                         f"hypothesis {body.decision}d by director", body,
                         hyp.id)
    return {"id": hyp.id, "status": hyp.status.value, "reviewed_by": body.decided_by}


# ------------------------------------------------------------------ approvals

@router.get("/approvals")
def list_pending_approvals(program_id: str | None = None) -> list[dict]:
    return store.pending_approvals(program_id)


@router.post("/approvals/{approval_id}/decide")
def decide_approval(approval_id: str, body: AdminDecision) -> dict:
    """Decide a pending approval.  Approval binds to the target hash the
    human saw: if the plan's hash has changed since the request, approval is
    refused with 409 — a changed plan requires a fresh request."""

    payload = store.load_approval(approval_id)
    if payload is None:
        raise HTTPException(404, f"unknown approval {approval_id!r}")
    approval = ApprovalRequest.model_validate(payload)
    if approval.status != ApprovalStatus.PENDING:
        raise HTTPException(409, f"approval already {approval.status.value}")

    if body.decision == "approve":
        if approval.target_type == "plan":
            plan = store.load_plan(approval.target_id)
            if plan is None:
                raise HTTPException(409, "target plan no longer exists")
            if plan["plan_hash"] != approval.target_hash:
                raise HTTPException(409, (
                    "plan hash changed since approval was requested "
                    f"({approval.target_hash[:12]}… → {plan['plan_hash'][:12]}…); "
                    "request a new approval"))
        approval.status = _guard(lambda: transition(
            approval.status, ApprovalStatus.APPROVED))
    elif body.decision == "reject":
        approval.status = _guard(lambda: transition(
            approval.status, ApprovalStatus.REJECTED))
    else:
        raise HTTPException(422, f"decision must be approve|reject, got {body.decision!r}")
    approval.decision_maker = body.decided_by
    approval.notes = body.notes
    approval.decided_at = utcnow()
    store.save_approval(approval)
    _record_admin_action(approval.program_id, DecisionType.HUMAN_REVIEW,
                         f"plan approval {body.decision}d by director "
                         f"(hash {approval.target_hash[:12]})", body,
                         approval.id)
    return {"id": approval.id, "status": approval.status.value,
            "decided_by": approval.decision_maker}


# ----------------------------------------------------------------- reconcile

@router.post("/reconcile")
def run_reconcile() -> dict:
    """Manual sweep: expire stale approvals, resume incomplete runs."""

    return sage_reconciler.reconcile()
