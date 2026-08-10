"""SAGE persisted research runtime — the autonomous loop, one durable step at a time.

Implements the state machine from the architecture spec §7:

    OBSERVE → HYPOTHESIZE → DESIGN → CRITIQUE_PLAN → POLICY_CHECK
    → AWAIT_APPROVAL/EXECUTE → WAIT_FOR_RESULTS → VALIDATE → INTERPRET
    → CHALLENGE_RESULT → UPDATE_MEMORY → PROMOTE/BRANCH/REJECT/PAUSE/STOP

Design rules:

* **Everything lives in the store.**  ``advance()`` loads what it needs, does
  one state's work, persists the results, and records a DecisionRecord for the
  transition.  No loop state exists only in memory — a restart resumes from
  the persisted ResearchRun (spec §7: "No research loop may exist only in
  conversation history").
* **The idempotency ledger is the resume map.**  Every object an iteration
  creates is registered under a deterministic key (``run:<id>:hypothesis``,
  ``plan:<id>:analysis:baseline`` …) *before* use where possible, so a re-run
  of any step finds its prior work instead of duplicating it — the same
  mechanism that already backs API idempotency.
* **Humans gate through records, not calls.**  The run blocks (returns
  ``waiting_for``) until the hypothesis is approved and until the plan's
  ApprovalRequest is decided; an approval is bound to the plan hash it was
  requested for, and a changed hash invalidates it (acceptance plan §2).
* **Evidence is re-verified in code** (``sage_evidence``) before any claim is
  created; the claim ladder is enforced by ``forge_sage.claims``.
"""

from __future__ import annotations

from dataclasses import replace

import json
from contextlib import contextmanager

from apps.coordinator import sage_evidence, sage_gateway, sage_protocol, store
from apps.coordinator.sage_policy import PolicyDenied, authorize
from apps.coordinator.sage_tools import ToolExecutionError, call_tool
from forge_domain.entities import content_hash, new_id, utcnow
from forge_sage import (
    ApprovalRequest,
    BudgetExceeded,
    Claim,
    ClaimLevel,
    Critique,
    DecisionRecord,
    DecisionType,
    EvidenceRelationship,
    ExperimentPlan,
    Hypothesis,
    IllegalTransition,
    ResearchProgram,
    ResearchRun,
    Role,
    assert_can_promote,
    transition,
)
from forge_sage.schemas import DesignerOutput, PlanStepSpec
from forge_sage.states import (
    ApprovalStatus,
    HypothesisStatus,
    PlanStatus,
    ResearchRunState,
)

R = ResearchRunState


class RuntimeError_(RuntimeError):
    """Unrecoverable runtime inconsistency (never a normal science outcome)."""


# ------------------------------------------------------------------ utilities

#: Skeptic severities, worst last.  The veto gate keys off "veto".
_SEVERITY_RANK = {"minor": 1, "major": 2, "veto": 3}
_RANK_SEVERITY = {0: "none", 1: "minor", 2: "major", 3: "veto"}


def _skeptic_critique_fields(out: dict) -> dict:
    """Critique fields derived from a skeptic output, ranking severity over
    *every* finding and the verdict — not just the first finding.

    Reading only ``findings[0]`` let a ``veto`` finding that a model listed
    second slip past the veto gate while ``routing._project_skeptic`` (the
    quorum path) correctly took the max over all findings — the two paths
    disagreed about the same output.  Casefolded so an unconstrained local
    model answering ``"Veto"`` still vetoes.  The representative finding (the
    worst-severity one) names the recorded critique and its STOP message, so
    the reason the loop stopped is the finding that actually mattered.
    """
    findings = out.get("findings") or []

    def rank(finding: dict) -> int:
        return _SEVERITY_RANK.get(str(finding.get("severity", "")).casefold(), 0)

    worst = max(findings, key=rank, default=None)
    worst_rank = max(
        rank(worst) if worst else 0,
        _SEVERITY_RANK["veto"] if str(out.get("verdict", "")).casefold() == "veto"
        else 0)
    return {
        "critique_type": worst["category"] if worst else "none",
        "statement": worst["statement"] if worst else "no findings",
        "severity": _RANK_SEVERITY[worst_rank],
        "proposed_counter_test": worst.get("proposed_counter_test", "") if worst else "",
    }

def policy_allowlists(program: ResearchProgram) -> dict:
    """Every allowlist the program's policy carries, for the model context.

    Built by *enumerating the policy* rather than by naming fields, because
    the hand-written version named matter's two and nothing else. Geometry's
    ``allowed_metric_hashes`` was therefore never shown to the planner or the
    designer: the designer could not name a metric it was never told it was
    permitted to use, and — correctly, and to its credit — refused rather than
    inventing one, so a geometry program produced a plan with a null
    ``metric_hash`` and stopped. A domain-shaped remnant of exactly the kind
    P-4 was meant to clear, found by running the loop against a live model.

    Enumerating means a policy that grows a third domain's allowlist reaches
    the roles without anyone remembering to edit this.
    """
    return {name: value for name, value in program.policy
            if name.startswith("allowed_")}


def _pointer(run: ResearchRun, name: str) -> str | None:
    """Read a durable pointer this run registered in the idempotency ledger."""
    return store.idempotent_object_id(run.program_id, f"run:{run.id}:{name}")


def _set_pointer(run: ResearchRun, name: str, object_type: str, object_id: str) -> str:
    return store.record_idempotent(
        run.program_id, f"run:{run.id}:{name}", object_type, object_id)


@contextmanager
def _claimed(program_id: str, key: str, object_type: str, load):
    """Reserve ``key`` exclusively while its side effect runs.

    Reserve-first is unchanged — the ledger row (and the id the artifact will
    get) is written before the body runs.  What the claim adds is exclusion:
    a second stepper of the same run waits for this one instead of spending the
    model call again (limitations S1d).  The key is marked *completed* only if
    the object actually exists at exit, so a stopped or crashed step leaves an
    honest ``reserved`` row that the next attempt takes over.
    """

    claim = store.acquire_idempotent(program_id, key, object_type, new_id())
    try:
        yield claim
    except BaseException:
        store.release_idempotent(claim)
        raise
    if load(claim.object_id) is not None:
        store.complete_idempotent(claim)
    else:
        store.release_idempotent(claim)


def _submit_once(program_id: str, key: str, object_type: str, load, work) -> str:
    """Run ``work(object_id)`` at most once for ``key``, under a held claim."""

    with _claimed(program_id, key, object_type, load) as claim:
        if load(claim.object_id) is None:
            work(claim.object_id)
        return claim.object_id


def _decide(run: ResearchRun, decision_type: DecisionType, summary: str,
            *, model_run_id: str | None = None, evidence_ids: list[str] | None = None,
            policy_checks: dict | None = None, action: str = "") -> DecisionRecord:
    record = DecisionRecord(
        program_id=run.program_id, research_run_id=run.id,
        decision_type=decision_type, summary=summary, selected_action=action,
        model_run_id=model_run_id, evidence_ids=evidence_ids or [],
        policy_checks=policy_checks or {})
    store.save_decision(record)
    return record


def _move(run: ResearchRun, new_state: ResearchRunState,
          stop_reason: str | None = None) -> ResearchRun:
    run.state = transition(run.state, new_state)
    if stop_reason is not None:
        run.stop_reason = stop_reason
    run.updated_at = utcnow()
    run.state_hash = content_hash(
        {"run": run.id, "iteration": run.iteration, "state": run.state.value})
    store.save_research_run(run)
    return run


def _load_program(run: ResearchRun) -> ResearchProgram:
    payload = store.load_program(run.program_id)
    if payload is None:
        raise RuntimeError_(f"program {run.program_id!r} vanished")
    return ResearchProgram.model_validate(payload)


def _load_hypothesis(run: ResearchRun) -> Hypothesis | None:
    hyp_id = _pointer(run, "hypothesis")
    if hyp_id is None:
        return None
    payload = store.load_hypothesis(hyp_id)
    return Hypothesis.model_validate(payload) if payload else None


def _load_plan(run: ResearchRun) -> ExperimentPlan | None:
    plan_id = _pointer(run, "plan")
    if plan_id is None:
        return None
    payload = store.load_plan(plan_id)
    return ExperimentPlan.model_validate(payload) if payload else None


def _plan_seed(plan: ExperimentPlan) -> int:
    """Deterministic per-plan seed — reproducible mutations and analyses."""
    return int(plan.plan_hash[:8], 16) % (2**31)


# -------------------------------------------------------------- state handlers
#
# Each handler returns (next_state, summary) to advance, or a string
# `waiting_for` reason to block without transitioning.

def _h_observe(run: ResearchRun, program: ResearchProgram):
    prior = store.hypotheses_for_program(program.id)
    memory = store.search_sage_memory(program.id, program.objective, limit=5)
    _decide(run, DecisionType.OBSERVE,
            f"observed {len(prior)} prior hypotheses, "
            f"{len(memory)} memory matches", action="observe")
    return R.HYPOTHESIZE, "context gathered"


def _h_hypothesize(run: ResearchRun, program: ResearchProgram):
    # Reserve the hypothesis id in the ledger BEFORE any model budget is
    # spent, and hold the reservation for the whole step: a crash between the
    # model call and creation resumes by completing under the same reserved id,
    # and a concurrent stepper waits instead of spending a second model call.
    with _claimed(run.program_id, f"run:{run.id}:hypothesis", "hypothesis",
                  store.load_hypothesis) as claim:
        hyp_id = claim.object_id
        if store.load_hypothesis(hyp_id) is None:
            decision = authorize(program, Role.PLANNER, "create_hypothesis")
            if not decision.allowed:
                return R.STOP, f"policy denied hypothesis creation: {decision.reason}"
            context = {
                "objective": program.objective,
                "prior_hypotheses": [h["statement"] for h in
                                     store.hypotheses_for_program(program.id)],
                **policy_allowlists(program),
            }
            model_run, program = sage_gateway.invoke_role(
                program, Role.PLANNER, context, research_run_id=run.id)
            if model_run.status.value != "succeeded":
                return R.STOP, (f"planner model run {model_run.status.value}: "
                                f"{model_run.error}")
            result = call_tool(program, Role.PLANNER, "create_hypothesis",
                               {"planner_output": model_run.structured_output,
                                "model_run_id": model_run.id,
                                "hypothesis_id": hyp_id},
                               model_run_id=model_run.id)
            _decide(run, DecisionType.PROPOSE_HYPOTHESIS,
                    "planner proposed hypothesis", model_run_id=model_run.id,
                    action=result["hypothesis_id"])
    return R.DESIGN, "hypothesis proposed; awaiting human review before design"


def _h_design(run: ResearchRun, program: ResearchProgram):
    hyp = _load_hypothesis(run)
    if hyp is None:
        return R.STOP, "hypothesis pointer lost"
    if hyp.status in (HypothesisStatus.PROPOSED, HypothesisStatus.UNDER_REVIEW):
        return "hypothesis_approval"  # blocked on the human gate
    if hyp.status != HypothesisStatus.APPROVED and hyp.status != HypothesisStatus.TESTING:
        return R.STOP, f"hypothesis is {hyp.status.value}; cannot design"

    if _pointer(run, "plan") is None:
        context = {
            "hypothesis": hyp.statement,
            "observables": hyp.observables,
            **policy_allowlists(program),
        }
        model_run, program = sage_gateway.invoke_role(
            program, Role.DESIGNER, context, research_run_id=run.id)
        if model_run.status.value != "succeeded":
            return R.STOP, f"designer model run {model_run.status.value}: {model_run.error}"
        output = DesignerOutput.model_validate(model_run.structured_output)
        plan = _materialize_plan(program, hyp, output)
        _set_pointer(run, "plan", "plan", plan.id)
        _decide(run, DecisionType.DESIGN_PLAN,
                f"designer created plan {plan.id} (hash {plan.plan_hash[:12]})",
                model_run_id=model_run.id, action=plan.id)
    return R.CRITIQUE_PLAN, "plan designed"


def _materialize_plan(program: ResearchProgram, hyp: Hypothesis,
                      output: DesignerOutput) -> ExperimentPlan:
    """Validate the designer's output and persist the plan.

    The platform checks the *shape* of an experiment — one baseline, at
    least one candidate, a single resolvable domain with a protocol
    installed — and hands each arm to that domain to check against the
    program's policy.  Domain vocabulary (which configurations, which
    operators, which metrics) belongs to the domain; the platform never
    learned to read it.

    Fail-early, not fail-only: an arm that slips past design-time
    validation still meets the allowlists at submission, because submission
    goes through the SAGE tool layer.  Violations here are runtime
    failures, not negotiations.
    """

    steps = [PlanStepSpec.model_validate(s) for s in
             [s.model_dump() if hasattr(s, "model_dump") else s for s in output.steps]]
    draft = ExperimentPlan(
        program_id=program.id, hypothesis_id=hyp.id,
        rationale=output.rationale,
        experiment_specs=[s.model_dump(mode="json") for s in steps],
        baselines=output.baselines,
        comparison_strategy=output.comparison_strategy,
        validations=output.validations,
        resource_estimate={"cpu_core_hours": output.estimated_cpu_core_hours},
        status=PlanStatus.DRAFT,
    )
    try:
        protocol = sage_protocol.resolve(sage_protocol.plan_domain(draft),
                                         draft.experiment_specs)
        arms = sage_protocol.arms_from_plan(draft)
    except sage_protocol.NoExperimentProtocol as exc:
        raise ToolExecutionError(str(exc)) from exc

    if protocol.validate_arm is not None:
        for arm in arms:
            try:
                protocol.validate_arm(program, arm)
            except Exception as exc:
                raise ToolExecutionError(
                    f"{protocol.domain} rejected the {arm.kind} arm: {exc}"
                ) from exc

    plan = ExperimentPlan(
        program_id=program.id, hypothesis_id=hyp.id,
        rationale=output.rationale,
        experiment_specs=[s.model_dump(mode="json") for s in steps],
        baselines=output.baselines,
        comparison_strategy=output.comparison_strategy,
        validations=output.validations,
        resource_estimate={"cpu_core_hours": output.estimated_cpu_core_hours},
        status=PlanStatus.DRAFT,
    )
    store.save_plan(plan)
    return plan


def _h_critique_plan(run: ResearchRun, program: ResearchProgram):
    plan = _load_plan(run)
    if plan is None:
        return R.STOP, "plan pointer lost"
    critique_id = _pointer(run, "critique:plan")
    if critique_id is None:
        model_run, program = sage_gateway.invoke_role(
            program, Role.SKEPTIC,
            {"plan_rationale": plan.rationale,
             "steps": plan.experiment_specs,
             "validations": plan.validations},
            research_run_id=run.id)
        if model_run.status.value != "succeeded":
            return R.STOP, f"skeptic model run {model_run.status.value}: {model_run.error}"
        out = model_run.structured_output
        critique = Critique(
            program_id=program.id, target_type="plan", target_id=plan.id,
            **_skeptic_critique_fields(out),
            creator_model_run_id=model_run.id)
        store.save_critique(critique)
        critique_id = _set_pointer(run, "critique:plan", "critique", critique.id)
        _decide(run, DecisionType.CRITIQUE_PLAN,
                f"skeptic verdict: {out['verdict']}", model_run_id=model_run.id,
                action=critique.id)

    # The veto check runs on BOTH the fresh and the crash-resume path: the
    # persisted critique is the authority, so a restart after the critique was
    # recorded (but before the state moved) cannot skip a veto.
    critique_payload = store.load_critique(critique_id)
    if critique_payload is None:
        return R.STOP, "plan critique pointer lost"
    if critique_payload["severity"] == "veto":
        # A vetoed plan is superseded; the loop ends this iteration as a
        # durable negative result rather than silently redesigning.  The
        # transition is guarded for resume (the plan may already be superseded).
        if plan.status == PlanStatus.DRAFT:
            plan.status = transition(plan.status, PlanStatus.SUPERSEDED)
            store.save_plan(plan)
        return R.STOP, f"skeptic vetoed plan: {critique_payload['statement']}"
    return R.POLICY_CHECK, "plan critiqued"


def _h_policy_check(run: ResearchRun, program: ResearchProgram):
    plan = _load_plan(run)
    if plan is None:
        return R.STOP, "plan pointer lost"
    # Authorize the tools *this domain's protocol* will call, not a tool name
    # the platform happens to know: asking about "submit_matter_analysis"
    # here meant a program in any other domain was refused before it began.
    protocol = sage_protocol.resolve(sage_protocol.plan_domain(plan),
                                     plan.experiment_specs)
    decisions = [authorize(program, Role.DESIGNER, tool)
                 for tool in getattr(protocol, "required_tools", ()) or ()]
    checks = {"domain": protocol.domain,
              "tools": [d.to_payload() for d in decisions]}
    denied = next((d for d in decisions if not d.allowed), None)
    if denied is not None:
        _decide(run, DecisionType.POLICY_CHECK, f"denied: {denied.reason}",
                policy_checks=checks, action="deny")
        return R.STOP, f"policy denied execution: {denied.reason}"
    _decide(run, DecisionType.POLICY_CHECK, "execution permitted by policy",
            policy_checks=checks, action="allow")

    if plan.approval_required or any(d.requires_approval for d in decisions):
        if _pointer(run, "approval") is None:
            approval = ApprovalRequest(
                program_id=program.id, action="execute_plan",
                target_type="plan", target_id=plan.id,
                target_hash=plan.plan_hash,
                reason=plan.rationale[:500],
                risk_class=plan.risk_class,
                estimated_cost_usd=plan.cost_estimate_usd)
            store.save_approval(approval)
            _set_pointer(run, "approval", "approval", approval.id)
            plan.status = transition(plan.status, PlanStatus.AWAITING_APPROVAL)
            store.save_plan(plan)
            _decide(run, DecisionType.REQUEST_APPROVAL,
                    f"requested human approval for plan {plan.id} "
                    f"(hash {plan.plan_hash[:12]})", action=approval.id)
        return R.AWAIT_APPROVAL, "approval requested"
    return R.EXECUTE, "no approval required"


def _h_await_approval(run: ResearchRun, program: ResearchProgram):
    approval_id = _pointer(run, "approval")
    payload = store.load_approval(approval_id) if approval_id else None
    if payload is None:
        return R.STOP, "approval pointer lost"
    approval = ApprovalRequest.model_validate(payload)
    if approval.status == ApprovalStatus.PENDING:
        return "human_approval"  # blocked
    if approval.status in (ApprovalStatus.REJECTED, ApprovalStatus.EXPIRED):
        return R.REJECT, f"plan approval {approval.status.value}"
    # Approved — but the approval binds to the plan hash the human saw.
    plan = _load_plan(run)
    if plan is None or plan.plan_hash != approval.target_hash:
        return R.REJECT, "approval invalidated: plan hash changed after approval"
    if plan.status == PlanStatus.AWAITING_APPROVAL:
        plan.status = transition(plan.status, PlanStatus.APPROVED)
        store.save_plan(plan)
    return R.EXECUTE, "plan approved by human with matching hash"


def _h_execute(run: ResearchRun, program: ResearchProgram):
    plan = _load_plan(run)
    if plan is None or plan.status not in (PlanStatus.APPROVED, PlanStatus.EXECUTING):
        return R.STOP, "no approved plan to execute"
    if plan.status == PlanStatus.APPROVED:
        plan.status = transition(plan.status, PlanStatus.EXECUTING)
        store.save_plan(plan)

    hyp = _load_hypothesis(run)
    if hyp.status == HypothesisStatus.APPROVED:
        hyp.status = transition(hyp.status, HypothesisStatus.TESTING)
        store.save_hypothesis(hyp)

    protocol = sage_protocol.resolve(sage_protocol.plan_domain(plan),
                                     plan.experiment_specs)
    arms = sage_protocol.arms_from_plan(plan)
    seed = _plan_seed(plan)

    # Reserve-first execution: every ledger key is written BEFORE its side
    # effect, holding the id the artifact WILL get, and the reservation is
    # held for the duration of that side effect.  A crash at any point
    # resumes by re-checking whether the reserved artifact exists and, if
    # not, completing it under the same id — a submission can never
    # duplicate, and a concurrent stepper of the same plan waits rather than
    # submitting a second time.  The platform owns all of that; the protocol
    # only knows how to make one arm's artifact.
    artifact_ids: dict[str, str] = {}
    baseline_id: str | None = None
    for arm in arms:
        key = sage_protocol.arm_key(plan.id, arm)

        def _work(object_id: str, arm=arm) -> None:
            ctx = sage_protocol.Context(
                program=program, reserved_id=object_id, seed=seed,
                _reserve=_submit_once, _call_tool=call_tool)
            protocol.submit(
                ctx,
                arm if arm.baseline_artifact_id or arm.kind == "baseline"
                else replace(arm, baseline_artifact_id=baseline_id))

        artifact_id = _submit_once(program.id, key, protocol.artifact_type,
                                   lambda oid: protocol.exists(oid) or None,
                                   _work)
        artifact_ids[f"{arm.kind}:{arm.index}"] = artifact_id
        if arm.kind == "baseline":
            baseline_id = artifact_id

    _decide(run, DecisionType.EXECUTE,
            f"submitted {len(arms)} arm(s) through the {protocol.domain!r} "
            f"experiment protocol",
            evidence_ids=list(artifact_ids.values()), action=plan.id)
    return R.WAIT_FOR_RESULTS, f"{len(arms)} arm(s) submitted"


def _arm_artifact_ids(run: ResearchRun, plan: ExperimentPlan) -> dict[str, str]:
    """The artifact each arm produced, keyed "<kind>:<index>"."""
    ids = {}
    for arm in sage_protocol.arms_from_plan(plan):
        key = sage_protocol.arm_key(plan.id, arm)
        aid = store.idempotent_object_id(run.program_id, key)
        if aid is None:
            raise RuntimeError_(
                f"artifact pointer for arm {arm.kind}:{arm.index} lost")
        ids[f"{arm.kind}:{arm.index}"] = aid
    return ids


def _h_wait_for_results(run: ResearchRun, program: ResearchProgram):
    plan = _load_plan(run)
    protocol = sage_protocol.resolve(sage_protocol.plan_domain(plan),
                                     plan.experiment_specs)
    ids = _arm_artifact_ids(run, plan)
    for aid in ids.values():
        if not protocol.exists(aid):
            return "results"  # still pending (non-eager path)
    return R.VALIDATE, f"all {len(ids)} arm artifact(s) present"


def _h_validate(run: ResearchRun, program: ResearchProgram):
    plan = _load_plan(run)
    protocol = sage_protocol.resolve(sage_protocol.plan_domain(plan),
                                     plan.experiment_specs)
    ids = _arm_artifact_ids(run, plan)
    try:
        arm_steps = {f"{a.kind}:{a.index}": sage_protocol.arm_step_name(a)
                     for a in sage_protocol.arms_from_plan(plan)}
        for arm_label, aid in ids.items():
            # The submitter never certifies its own output: the domain
            # re-derives the artifact's evidence and may reject it.  The
            # step name is the one the artifact was filed under, so
            # ownership can be proven from the ledger.
            protocol.verify(aid, program=program, plan_id=plan.id,
                            arm=arm_steps[arm_label])
    except Exception as exc:
        _decide(run, DecisionType.POLICY_CHECK, f"validation failed: {exc}",
                action="reject")
        return R.REJECT, f"evidence verification failed: {exc}"
    _decide(run, DecisionType.POLICY_CHECK,
            f"all {len(ids)} arm artifact(s) re-verified "
            f"(checksums, status, ownership)",
            evidence_ids=list(ids.values()), action="validate")
    return R.INTERPRET, "evidence verified"


def _h_interpret(run: ResearchRun, program: ResearchProgram):
    plan = _load_plan(run)
    protocol = sage_protocol.resolve(sage_protocol.plan_domain(plan),
                                     plan.experiment_specs)
    ids = _arm_artifact_ids(run, plan)
    if _pointer(run, "analysis_model_run") is None:
        ctx = sage_protocol.Context(
            program=program, reserved_id="", seed=_plan_seed(plan),
            _reserve=_submit_once, _call_tool=call_tool)
        comparison = protocol.compare(ctx, ids, mode="arms", tolerances=None)
        # Arm ids are keyed by spec *position* (``kind:index``), and a plan may
        # list its candidate before its baseline, so ``baseline:0`` is not a
        # safe assumption — a candidate-first plan would KeyError here and wedge
        # the run with an unclassified 500.  Find the baseline by its label.
        baseline_id = next(aid for label, aid in ids.items()
                           if label.startswith("baseline"))
        model_run, program = sage_gateway.invoke_role(
            program, Role.ANALYST,
            {"comparison": json.loads(json.dumps(comparison, default=str)),
             "baseline_artifact_id": baseline_id,
             "arm_artifact_ids": ids,
             "hypothesis": _load_hypothesis(run).statement},
            research_run_id=run.id)
        if model_run.status.value != "succeeded":
            return R.STOP, f"analyst model run {model_run.status.value}: {model_run.error}"
        _set_pointer(run, "analysis_model_run", "model_run", model_run.id)
        _decide(run, DecisionType.INTERPRET_RESULT,
                model_run.structured_output.get("summary", "")[:300],
                model_run_id=model_run.id, evidence_ids=list(ids.values()),
                action="interpret")
    return R.CHALLENGE_RESULT, "results interpreted"


def _h_challenge_result(run: ResearchRun, program: ResearchProgram):
    if _pointer(run, "critique:result") is None:
        plan = _load_plan(run)
        ids = _arm_artifact_ids(run, plan)
        model_run, program = sage_gateway.invoke_role(
            program, Role.SKEPTIC,
            {"target": "result",
             "arm_artifact_ids": ids,
             "hypothesis": _load_hypothesis(run).statement},
            research_run_id=run.id)
        if model_run.status.value != "succeeded":
            return R.STOP, f"skeptic model run {model_run.status.value}: {model_run.error}"
        out = model_run.structured_output
        critique = Critique(
            program_id=program.id, target_type="result",
            # A critique targets one artifact; the first candidate is the
            # result under challenge (the skeptic is shown every arm).
            target_id=next(aid for label, aid in ids.items()
                           if not label.startswith("baseline")),
            **_skeptic_critique_fields(out),
            creator_model_run_id=model_run.id)
        store.save_critique(critique)
        _set_pointer(run, "critique:result", "critique", critique.id)
        _decide(run, DecisionType.CHALLENGE_RESULT,
                f"skeptic verdict on result: {out['verdict']}",
                model_run_id=model_run.id, action=critique.id)
    return R.UPDATE_MEMORY, "result challenged"


def _result_vetoed(run: ResearchRun) -> bool:
    """The persisted skeptic critique is the veto authority — no side channel."""
    critique_id = _pointer(run, "critique:result")
    if critique_id is None:
        raise RuntimeError_("result critique pointer lost")
    payload = store.load_critique(critique_id)
    if payload is None:
        raise RuntimeError_(f"critique {critique_id!r} not found")
    return payload["severity"] == "veto"


def _h_update_memory(run: ResearchRun, program: ResearchProgram):
    plan = _load_plan(run)
    hyp = _load_hypothesis(run)
    vetoed = _result_vetoed(run)

    if not vetoed and _pointer(run, "claim") is None:
        protocol = sage_protocol.resolve(sage_protocol.plan_domain(plan),
                                         plan.experiment_specs)
        ids = _arm_artifact_ids(run, plan)
        arm_steps = {f"{a.kind}:{a.index}": sage_protocol.arm_step_name(a)
                     for a in sage_protocol.arms_from_plan(plan)}
        # Build links whose every field was just re-verified in code: the
        # baseline is what the candidates are measured against, and each
        # candidate is what the claim rests on.
        claim_id = new_id()
        claim_id = _set_pointer(run, "claim", "claim", claim_id)
        links = [
            sage_evidence.build_verified_link(
                program, claim_id, artifact_id,
                EvidenceRelationship.BASELINE_FOR if label.startswith("baseline")
                else EvidenceRelationship.SUPPORTS,
                protocol=protocol, plan_id=plan.id, step=arm_steps[label])
            for label, artifact_id in ids.items()
        ]
        supporting = [link.id for link, label in zip(links, ids)
                      if not label.startswith("baseline")]
        # The ladder is enforced in code: a new claim starts at OBSERVATION
        # and only with a verified supporting link.
        assert_can_promote(None, ClaimLevel.OBSERVATION,
                           {"valid_evidence_link"}, autonomous=True)
        claim = Claim(
            id=claim_id, program_id=program.id, hypothesis_id=hyp.id,
            statement=f"Observed (level 1): {hyp.statement}",
            level=ClaimLevel.OBSERVATION,
            supporting_evidence_ids=supporting,
            counterevidence_ids=[],
            limitations=["single run", "no convergence study",
                         "no independent reproduction"],
            required_next_validation=["repeat within tolerance",
                                      "convergence study"])
        store.save_claim(claim)
        for link in links:
            store.save_evidence_link(link)
        _decide(run, DecisionType.CREATE_CLAIM,
                f"level-1 observation claim {claim.id}",
                evidence_ids=[link.id for link in links], action=claim.id)

    # Archivist updates the versioned program summary either way — negative
    # results are memory too.
    if _pointer(run, "archivist_model_run") is None:
        model_run, program = sage_gateway.invoke_role(
            program, Role.ARCHIVIST,
            {"iteration": run.iteration, "vetoed": vetoed,
             "hypothesis": hyp.statement},
            research_run_id=run.id)
        if model_run.status.value == "succeeded":
            program = program.model_copy(update={
                "current_summary": model_run.structured_output["summary"],
                "summary_version": program.summary_version + 1,
                "updated_at": utcnow()})
            store.save_program(program)
            _set_pointer(run, "archivist_model_run", "model_run", model_run.id)
            _decide(run, DecisionType.UPDATE_MEMORY, "program summary updated",
                    model_run_id=model_run.id, action="archive")

    # Status moves are guarded so a crash-resume re-entering this handler
    # after the hypothesis already moved does not raise IllegalTransition.
    if vetoed:
        if hyp.status == HypothesisStatus.TESTING:
            hyp.status = transition(hyp.status, HypothesisStatus.INCONCLUSIVE)
            store.save_hypothesis(hyp)
        return R.REJECT, "skeptic vetoed the result; recorded as negative memory"
    if hyp.status == HypothesisStatus.TESTING:
        hyp.status = transition(hyp.status, HypothesisStatus.SUPPORTED)
        store.save_hypothesis(hyp)
    if plan.status == PlanStatus.EXECUTING:
        plan.status = transition(plan.status, PlanStatus.COMPLETED)
        store.save_plan(plan)
    return R.PROMOTE, "level-1 observation recorded with verified evidence"


_HANDLERS = {
    R.OBSERVE: _h_observe,
    R.HYPOTHESIZE: _h_hypothesize,
    R.DESIGN: _h_design,
    R.CRITIQUE_PLAN: _h_critique_plan,
    R.POLICY_CHECK: _h_policy_check,
    R.AWAIT_APPROVAL: _h_await_approval,
    R.EXECUTE: _h_execute,
    R.WAIT_FOR_RESULTS: _h_wait_for_results,
    R.VALIDATE: _h_validate,
    R.INTERPRET: _h_interpret,
    R.CHALLENGE_RESULT: _h_challenge_result,
    R.UPDATE_MEMORY: _h_update_memory,
}

_OUTCOME_DECISIONS = {
    R.PROMOTE: DecisionType.PROMOTE,
    R.BRANCH: DecisionType.BRANCH,
    R.REJECT: DecisionType.REJECT,
    R.PAUSE: DecisionType.PAUSE,
    R.STOP: DecisionType.STOP,
}


def advance(run: ResearchRun) -> dict:
    """Perform one state's work.  Returns {run, advanced, waiting_for}.

    Idempotent: every side effect is guarded by a ledger pointer, so calling
    advance() again after a crash re-finds prior work instead of repeating it.
    """

    if run.state in _OUTCOME_DECISIONS:  # terminal
        return {"run": run, "advanced": False, "waiting_for": None}
    program = _load_program(run)

    # Immediate pause/kill controls (acceptance plan §14): a paused program
    # blocks its runs before any handler executes; a terminated or exhausted
    # program stops them with an explicit reason.
    from forge_sage.states import ProgramStatus as _PS
    if program.status == _PS.PAUSED:
        return {"run": run, "advanced": False, "waiting_for": "program_resumed"}
    if program.status != _PS.ACTIVE:
        run = _move(run, R.STOP,
                    f"program status {program.status.value!r} halts the run")
        _decide(run, DecisionType.STOP, run.stop_reason, action="stop")
        return {"run": run, "advanced": True, "waiting_for": None}

    handler = _HANDLERS[run.state]
    # Every entity version this step appends is attributed to the loop state
    # that caused it, so the history reads as "who changed this, and why now".
    with store.acting_as(f"runtime:{run.state.value}"):
        try:
            result = handler(run, program)
        except store.IdempotencyClaimBusy:
            # Another stepper holds this step's reservation.  That is not a
            # failure of the science — it is contention — so the run blocks
            # instead of stopping, and the holder's work stands.
            return {"run": run, "advanced": False,
                    "waiting_for": "concurrent_step"}
        except (PolicyDenied, ToolExecutionError, sage_evidence.EvidenceError,
                IllegalTransition, RuntimeError_, BudgetExceeded,
                sage_gateway.GatewayError) as exc:
            # Every classified failure becomes an explicit, persisted STOP with
            # a reason — a domain/state inconsistency must never 500 the step
            # endpoint or be swallowed by the reconciler.
            result = (R.STOP, f"{type(exc).__name__}: {exc}")
        if isinstance(result, str):  # blocked, waiting on something external
            return {"run": run, "advanced": False, "waiting_for": result}
        new_state, summary = result
        stop_reason = summary if new_state in _OUTCOME_DECISIONS else None
        run = _move(run, new_state, stop_reason)
        if new_state in _OUTCOME_DECISIONS:
            _decide(run, _OUTCOME_DECISIONS[new_state], summary,
                    action=new_state.value)
    return {"run": run, "advanced": True, "waiting_for": None}
