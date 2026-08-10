"""Level-2 claim promotion — repeat-within-tolerance, decided in code.

The claim ladder (`forge_sage.claims`) has always been enforced; until now
nothing could climb it, because no mechanism produced the
``repeated_result_within_tolerance`` requirement key.  This module is that
mechanism, and *only* that mechanism: it re-runs an already-executed, approved
plan's two analyses a second time through the same ``analyze_and_bundle``
funnel path, re-verifies both the original and the repeat bundles in code, and
compares their observables against a declared tolerance.  Only if all of that
holds does a claim move level 1 → level 2 through ``assert_can_promote``.

What this proves — and what it does not
---------------------------------------

A repeat here is the *weakest* useful reproduction: same code, same host, same
container, same configuration, same plan-derived seed.  It demonstrates that
the recorded result is a deterministic property of the recorded inputs rather
than an artifact of one transient execution (uninitialised memory, a stale
cache, a bundle written from a different run).  It says **nothing** about
numerical convergence (level 3, needs a resolution study) or about
independence from this implementation and this machine (level 4, needs B-2's
independent solver and F-9's cross-architecture verification).  Those rungs
stay unreachable by construction: this module never satisfies their
requirement keys, so ``assert_can_promote`` rejects them.

Trust rules preserved
---------------------

* **No model in the loop.**  The tolerance decision is arithmetic in
  ``matter_runner.compare_within_tolerance``; no role is invoked, no model
  output is consulted, and nothing a model says can change the outcome.
* **Reserve-first.**  Every ledger key — the outcome decision, both repeat
  analyses, both evidence links, the failure critique — is written *before*
  its side effect and holds the id the artifact will get, so replaying the
  step finds prior work instead of duplicating it.
* **Evidence is re-verified in code.**  The repeat bundles go through
  ``sage_evidence`` (existence, ledger-proven ownership, funnel status,
  per-artifact checksums), and the claim's *existing* links are re-verified
  too — a tampered original cannot be promoted on the strength of a clean
  repeat.
* **Negative results are durable.**  An out-of-tolerance or unverifiable
  repeat records counterevidence links, a skeptic-grade critique, and a
  decision record, and moves the claim to ``contested``.  It is never
  discarded and never retried into silence.
"""

from __future__ import annotations

from apps.coordinator import sage_evidence, store
from apps.coordinator import sage_protocol
from apps.coordinator.sage_tools import call_tool
from forge_domain.entities import new_id
from forge_sage import (
    Claim,
    ClaimLevel,
    ClaimStatus,
    Critique,
    DecisionRecord,
    DecisionType,
    EvidenceRelationship,
    ExperimentPlan,
    ResearchProgram,
    Role,
    assert_can_promote,
    cumulative_requirements,
    transition,
)
from forge_sage.states import PlanStatus, ProgramStatus

#: The requirement key this module — and nothing else — can satisfy.
REQUIREMENT_KEY = "repeated_result_within_tolerance"

#: Discriminator stamped into the decision record so the outcome is findable.
DECISION_KIND = "repeat_within_tolerance"

#: v0.1 supports exactly one repeat per plan.  A second repeat of the same plan
#: replays the first outcome: repeating twice does not climb another rung (the
#: next rung is a convergence study), so more repeats would burn compute for no
#: epistemic gain.  Ledger keys are namespaced with this so a later
#: multi-repeat design is additive rather than a migration.
REPEAT_INDEX = 1


class RepeatNotPossible(RuntimeError):
    """The repeat cannot be attempted at all (bad state, missing prerequisite).

    Distinct from a repeat that *ran* and disagreed — that is a scientific
    result and is recorded, not raised.
    """


# ------------------------------------------------------------------ ledger keys

def _analysis_key(plan_id: str, step: str) -> str:
    # Deliberately shaped like the original ``plan:<id>:analysis:<step>`` key so
    # ``sage_evidence`` ownership checks (which look for ``plan:``…``:analysis:``)
    # apply unchanged to repeat artifacts.
    return f"plan:{plan_id}:analysis:repeat{REPEAT_INDEX}:{step}"


def _link_key(plan_id: str, step: str) -> str:
    return f"plan:{plan_id}:repeat{REPEAT_INDEX}:link:{step}"


def _outcome_key(plan_id: str) -> str:
    return f"plan:{plan_id}:repeat{REPEAT_INDEX}:decision"


def _critique_key(plan_id: str) -> str:
    return f"plan:{plan_id}:repeat{REPEAT_INDEX}:critique"


def _step_name(step: str) -> str:
    """The ``step`` argument ``sage_evidence`` uses for the repeat artifacts."""
    return f"repeat{REPEAT_INDEX}:{step}"


# --------------------------------------------------------------- plan resolution

def plan_for_claim(program_id: str, claim_id: str) -> str | None:
    """The plan that produced ``claim_id``, proven from the ledger.

    Ownership is re-derived, never taken from a payload field: a research run
    registered both ``run:<id>:plan`` and ``run:<id>:claim``, so the claim's
    plan is whichever run's claim pointer matches.
    """

    for run in store.research_runs_for_program(program_id):
        if store.idempotent_object_id(program_id, f"run:{run['id']}:claim") == claim_id:
            return store.idempotent_object_id(program_id, f"run:{run['id']}:plan")
    return None


def reserve_outcome(program_id: str, plan_id: str) -> str:
    """Reserve — before any side effect — the id the outcome decision will get.

    Every caller (API key, UI, reconciler) converges on this one id, so two
    different idempotency keys cannot produce two repeats of the same plan.
    """

    return store.record_idempotent(
        program_id, _outcome_key(plan_id), "decision", new_id())


def outcome_for_claim(program_id: str, claim_id: str) -> dict | None:
    """The persisted repeat outcome for a claim, or ``None`` if never repeated."""

    plan_id = plan_for_claim(program_id, claim_id)
    if plan_id is None:
        return None
    decision_id = store.idempotent_object_id(program_id, _outcome_key(plan_id))
    if decision_id is None:
        return None
    decision = store.load_decision(decision_id)
    if decision is None:
        return None  # reserved but never completed — no outcome yet
    return decision.get("policy_checks") or None


# ------------------------------------------------------------------- the repeat

def run_repeat(program: ResearchProgram, claim: Claim, plan: ExperimentPlan, *,
               decision_id: str, relative_tolerance: float,
               absolute_tolerance: float) -> dict:
    """Execute (or resume, or replay) the level-2 repeat for one claim.

    Returns a JSON-safe outcome dict.  Raises :class:`RepeatNotPossible` only
    for states in which the repeat is meaningless; a repeat that runs and
    disagrees returns ``promoted: False`` with its counterevidence recorded.
    """

    # 0. Replay: the outcome decision is the durable "this already happened"
    #    marker.  Its id was reserved before any side effect, so finding the
    #    record means the whole step completed.
    existing = store.load_decision(decision_id)
    if existing is not None:
        outcome = dict(existing.get("policy_checks") or {})
        outcome["replayed"] = True
        return outcome

    _check_preconditions(program, claim, plan)

    protocol = sage_protocol.resolve(sage_protocol.plan_domain(plan),
                                     plan.experiment_specs)
    arms = sage_protocol.arms_from_plan(plan)
    original = {
        sage_protocol.arm_step_name(arm):
            _require_pointer(program.id, sage_protocol.arm_key(plan.id, arm),
                             f"original {arm.kind} artifact")
        for arm in arms}

    # 1. The claim's *existing* evidence must still verify.  Promotion is not a
    #    fresh judgement on new work alone: level 2 accumulates level 1's
    #    requirement, so a tampered original invalidates the whole ladder
    #    position regardless of how clean the repeat is.
    failure: str | None = None
    try:
        _reverify_claim_evidence(program, claim)
    except sage_evidence.EvidenceError as exc:
        failure = f"original evidence failed re-verification: {exc}"

    repeat_ids: dict[str, str] = {}
    comparisons: dict[str, dict] = {}
    if failure is None:
        repeat_ids = _submit_repeat_analyses(program, plan, original)
        try:
            for step, aid in repeat_ids.items():
                protocol.verify(aid, program=program, plan_id=plan.id,
                                arm=_step_name(step))
            ctx = sage_protocol.Context(
                program=program, reserved_id="", seed=_plan_seed(plan),
                _reserve=lambda pid, k, t, load, work: work(k) or k,
                _call_tool=call_tool)
            comparisons = protocol.compare(
                ctx, {"original": original, "repeat": repeat_ids},
                mode="repeat",
                tolerances={"relative": relative_tolerance,
                            "absolute": absolute_tolerance})
        except sage_evidence.EvidenceError as exc:
            failure = f"repeat evidence failed re-verification: {exc}"
        except Exception as exc:  # a domain's comparison refusing to run
            failure = f"comparison could not be performed: {exc}"

    # An empty comparison set must not promote: ``all([])`` is True, so without
    # this guard a repeat that compared *no* observables would silently pass
    # the reproducibility gate (level 1 → 2) on zero evidence.
    if failure is None and not comparisons:
        failure = "comparison produced no observables to reproduce"
    agrees = (failure is None and bool(comparisons)
              and all(c["agrees"] for c in comparisons.values()))
    mismatches = sorted(
        f"{step}:{m}" for step, c in comparisons.items() for m in c["mismatches"])

    outcome: dict = {
        "kind": DECISION_KIND,
        "claim_id": claim.id,
        "plan_id": plan.id,
        "repeat_index": REPEAT_INDEX,
        "requirement_key": REQUIREMENT_KEY,
        "tolerance": {"relative": relative_tolerance,
                      "absolute": absolute_tolerance},
        "seed": _plan_seed(plan),
        "original_analysis_ids": original,
        "repeat_analysis_ids": repeat_ids,
        "comparisons": comparisons,
        "mismatches": mismatches,
        "agrees": agrees,
        "failure": failure,
        "evidence_link_ids": [],
        "critique_id": None,
        "promoted": False,
        "level_before": int(claim.level),
        "level_after": int(claim.level),
        "replayed": False,
    }

    if agrees:
        _record_success(program, claim, plan, repeat_ids, outcome)
    else:
        _record_failure(program, claim, plan, repeat_ids, outcome)

    # 2. The outcome decision is written LAST, under its reserved id — it is
    #    the commit marker.  A crash before this point resumes and re-derives
    #    the same conclusion from the same artifacts; a crash after it replays.
    store.save_decision(DecisionRecord(
        id=decision_id, program_id=program.id,
        decision_type=(DecisionType.PROMOTE_CLAIM if agrees else DecisionType.REJECT),
        summary=_summary(outcome),
        selected_action=claim.id,
        evidence_ids=outcome["evidence_link_ids"],
        policy_checks=outcome))
    return outcome


# ------------------------------------------------------------------- internals

def _plan_seed(plan: ExperimentPlan) -> int:
    from apps.coordinator.sage_runtime import _plan_seed as seed
    return seed(plan)


def _require_pointer(program_id: str, key: str, what: str) -> str:
    value = store.idempotent_object_id(program_id, key)
    if value is None:
        raise RepeatNotPossible(f"{what} pointer missing (ledger key {key!r})")
    return value


def _check_preconditions(program: ResearchProgram, claim: Claim,
                         plan: ExperimentPlan) -> None:
    if program.status != ProgramStatus.ACTIVE:
        raise RepeatNotPossible(
            f"program status {program.status.value!r} does not permit execution; "
            f"activate or resume it first")
    if plan.status != PlanStatus.COMPLETED:
        raise RepeatNotPossible(
            f"plan {plan.id!r} is {plan.status.value!r}, not 'completed' — only a "
            f"plan whose original execution finished can be repeated")
    if claim.level != ClaimLevel.OBSERVATION:
        raise RepeatNotPossible(
            f"claim {claim.id!r} is at level {int(claim.level)}; the repeat path "
            f"promotes level 1 → 2 only (level 3 needs a convergence study, "
            f"level 4 needs independent reproduction — neither exists yet)")
    if claim.status in (ClaimStatus.RETRACTED, ClaimStatus.SUPERSEDED):
        raise RepeatNotPossible(
            f"claim {claim.id!r} is {claim.status.value!r}; terminal claims are "
            f"not promotable")


def _reverify_claim_evidence(program: ResearchProgram, claim: Claim) -> None:
    """Re-derive every stored link of the claim from scratch."""
    from forge_sage import EvidenceLink

    links = [EvidenceLink.model_validate(p)
             for p in store.evidence_for_claim(claim.id)]
    supporting = [link for link in links
                  if link.relationship in (EvidenceRelationship.SUPPORTS,
                                           EvidenceRelationship.REPRODUCES)]
    if not supporting:
        raise sage_evidence.EvidenceError(
            f"claim {claim.id!r} has no supporting evidence link to re-verify")
    for link in links:
        sage_evidence.verify_evidence_link(program, link)


def _submit_repeat_analyses(program: ResearchProgram, plan: ExperimentPlan,
                            original: dict[str, str]) -> dict[str, str]:
    """Run the two analyses a second time under reserved ids.

    Same configurations, same max_gate, same plan-derived seed — the repeat is
    a re-execution of the recorded computation, not a new experiment.  The
    mutated child configuration is reused rather than re-derived: with the same
    seed the mutation operator is deterministic by construction, so re-running
    it would only add a duplicate lineage row (see docs/sage-design.md §5).
    """

    protocol = sage_protocol.resolve(sage_protocol.plan_domain(plan),
                                     plan.experiment_specs)
    arms = sage_protocol.arms_from_plan(plan)
    seed = _plan_seed(plan)

    ids: dict[str, str] = {}
    for arm in arms:
        step = sage_protocol.arm_step_name(arm)
        # Reserve-first: the key holds the id the artifact WILL get, so a
        # crash between reserving and submitting resumes by completing it
        # under the same id instead of submitting a second time.
        aid = store.record_idempotent(
            program.id, _analysis_key(plan.id, step), protocol.artifact_type,
            new_id())
        if not protocol.exists(aid):
            ctx = sage_protocol.Context(
                program=program, reserved_id=aid, seed=seed,
                _reserve=lambda pid, k, t, load, work: work(k) or k,
                _call_tool=call_tool)
            # repeat_of tells the domain this is a rerun of an existing
            # artifact: same inputs, fresh seed, no new derivation.
            protocol.submit(ctx, arm, repeat_of=original[step])
        ids[step] = aid
    return ids


def _build_links(program: ResearchProgram, claim: Claim, plan: ExperimentPlan,
                 repeat_ids: dict[str, str],
                 relationship: EvidenceRelationship) -> list[str]:
    """Persist one re-verified link per repeat artifact, reserve-first.

    One per *arm* the plan actually has — a two-arm assumption here would
    silently drop the evidence for a third arm's repeat.
    """
    protocol = sage_protocol.resolve(sage_protocol.plan_domain(plan),
                                     plan.experiment_specs)
    link_ids: list[str] = []
    for step, artifact_id in repeat_ids.items():
        reserved = store.record_idempotent(
            program.id, _link_key(plan.id, step), "evidence_link", new_id())
        if store.load_evidence_link(reserved) is None:
            link = sage_evidence.build_verified_link(
                program, claim.id, artifact_id, relationship,
                protocol=protocol, plan_id=plan.id, step=_step_name(step))
            link.id = reserved
            store.save_evidence_link(link)
        link_ids.append(reserved)
    return link_ids


def _record_success(program: ResearchProgram, claim: Claim, plan: ExperimentPlan,
                    repeat_ids: dict[str, str], outcome: dict) -> None:
    link_ids = _build_links(program, claim, plan, repeat_ids,
                            EvidenceRelationship.REPRODUCES)
    outcome["evidence_link_ids"] = link_ids

    if claim.level == ClaimLevel.REPRODUCIBLE_OBSERVATION:
        # Resume after a crash between promotion and the outcome decision.
        outcome.update(promoted=True, level_after=int(claim.level))
        return

    satisfied = set(cumulative_requirements(ClaimLevel.OBSERVATION)) | {REQUIREMENT_KEY}
    # The ladder decides, in code.  A PromotionError here is a bug in this
    # module's accounting, never something to route around.
    assert_can_promote(claim.level, ClaimLevel.REPRODUCIBLE_OBSERVATION,
                       satisfied, autonomous=True)
    claim.level = ClaimLevel.REPRODUCIBLE_OBSERVATION
    claim.statement = claim.statement.replace(
        "Observed (level 1):", "Reproduced (level 2):", 1)
    claim.supporting_evidence_ids = sorted(set(claim.supporting_evidence_ids)
                                           | set(link_ids))
    claim.limitations = [
        "repeat used the same code, host, and plan-derived seed — this is "
        "determinism, not independent reproduction",
        "no convergence study (level 3)",
        "no independent backend or architecture (level 4)",
    ]
    claim.required_next_validation = ["convergence study",
                                      "independent backend reproduction"]
    claim.version += 1
    store.save_claim(claim)
    outcome.update(promoted=True, level_after=int(claim.level))


def _record_failure(program: ResearchProgram, claim: Claim, plan: ExperimentPlan,
                    repeat_ids: dict[str, str], outcome: dict) -> None:
    """A failed repeat is a durable negative result, never a silent no-op."""

    # Counterevidence only when the repeat bundles themselves verify: an
    # unverifiable bundle cannot be linked (that is the whole point of
    # build_verified_link), so the critique carries the record instead.
    if repeat_ids and outcome["failure"] is None:
        outcome["evidence_link_ids"] = _build_links(
            program, claim, plan, repeat_ids,
            EvidenceRelationship.FAILS_TO_REPRODUCE)

    reserved = store.record_idempotent(
        program.id, _critique_key(plan.id), "critique", new_id())
    if store.load_critique(reserved) is None:
        detail = outcome["failure"] or (
            "observables outside declared tolerance "
            f"(rel={outcome['tolerance']['relative']}, "
            f"abs={outcome['tolerance']['absolute']}): "
            + ", ".join(outcome["mismatches"]))
        critique = Critique(
            id=reserved, program_id=program.id, target_type="claim",
            target_id=claim.id, critique_type="reproducibility",
            statement=f"repeat of plan {plan.id} did not reproduce the claim: "
                      f"{detail}"[:2000],
            severity="major",
            proposed_counter_test="investigate the source of divergence before "
                                  "any further promotion; a level-2 claim "
                                  "requires a clean repeat",
            evidence_ids=outcome["evidence_link_ids"])
        store.save_critique(critique)
    outcome["critique_id"] = reserved

    claim.counterevidence_ids = sorted(set(claim.counterevidence_ids)
                                       | set(outcome["evidence_link_ids"]))
    if claim.status not in (ClaimStatus.CONTESTED,):
        claim.status = transition(claim.status, ClaimStatus.CONTESTED)
    if "repeat within tolerance failed — see critique" not in claim.limitations:
        claim.limitations = claim.limitations + [
            "repeat within tolerance failed — see critique"]
    claim.version += 1
    store.save_claim(claim)
    outcome["promoted"] = False


def _summary(outcome: dict) -> str:
    if outcome["promoted"]:
        return (f"repeat within tolerance verified "
                f"(rel={outcome['tolerance']['relative']}, "
                f"abs={outcome['tolerance']['absolute']}); claim "
                f"{outcome['claim_id']} promoted level 1 → 2")
    if outcome["failure"]:
        return f"repeat did not promote: {outcome['failure']}"[:500]
    return (f"repeat out of tolerance; claim {outcome['claim_id']} contested "
            f"({len(outcome['mismatches'])} mismatched observables)")


__all__ = ["DECISION_KIND", "REPEAT_INDEX", "REQUIREMENT_KEY",
           "RepeatNotPossible", "outcome_for_claim", "plan_for_claim",
           "reserve_outcome", "run_repeat"]
