"""Unit tests for the pure forge_sage domain layer (PR 1).

No DB, no network, no model provider — these exercise entities, state
machines, policy predicates, budgets, the claim ladder, evidence rules, the
tool allowlist, and deterministic hashing.
"""

from __future__ import annotations

import pytest

from forge_sage import (
    AutonomyLevel,
    AutonomyPolicy,
    Budget,
    BudgetExceeded,
    BudgetLimits,
    ClaimLevel,
    ClaimStatus,
    DecisionType,
    EvidenceRelationship,
    ExperimentPlan,
    HypothesisStatus,
    IllegalTransition,
    PlanStatus,
    ProgramStatus,
    PromotionError,
    ResearchProgram,
    ResearchRunState,
    RiskClass,
    Role,
    ToolNotPermitted,
    assert_can_promote,
    assert_role_can_use,
    can_afford,
    charge,
    cumulative_requirements,
    decision_hash,
    exceeded,
    has_supporting_evidence,
    is_terminal,
    missing_requirements,
    requires_human_approval,
    role_can_use,
    transition,
)
from forge_sage.decisions import decision_hash as _dh
from forge_sage.statemachine import RESEARCH_RUN_TRANSITIONS


# --------------------------------------------------------------------------- #
# State machines
# --------------------------------------------------------------------------- #

def test_legal_program_transition():
    assert transition(ProgramStatus.DRAFT, ProgramStatus.AWAITING_APPROVAL) == (
        ProgramStatus.AWAITING_APPROVAL
    )


def test_illegal_program_transition_raises():
    with pytest.raises(IllegalTransition):
        transition(ProgramStatus.DRAFT, ProgramStatus.ACTIVE)


def test_terminal_program_states_reject_all():
    for terminal in (ProgramStatus.COMPLETED, ProgramStatus.CANCELLED,
                     ProgramStatus.QUARANTINED):
        assert is_terminal(terminal)
        with pytest.raises(IllegalTransition):
            transition(terminal, ProgramStatus.ACTIVE)


def test_falsified_hypothesis_is_terminal():
    # Acceptance plan §2: falsified hypotheses require a child/new version.
    assert is_terminal(HypothesisStatus.FALSIFIED)
    with pytest.raises(IllegalTransition):
        transition(HypothesisStatus.FALSIFIED, HypothesisStatus.TESTING)


def test_plan_lifecycle_happy_path():
    s = PlanStatus.DRAFT
    for nxt in (PlanStatus.AWAITING_APPROVAL, PlanStatus.APPROVED,
                PlanStatus.EXECUTING, PlanStatus.COMPLETED):
        s = transition(s, nxt)
    assert is_terminal(s)


def test_research_loop_reaches_only_outcome_terminals():
    outcomes = {ResearchRunState.PROMOTE, ResearchRunState.BRANCH,
                ResearchRunState.REJECT, ResearchRunState.PAUSE,
                ResearchRunState.STOP}
    terminal = {s for s in ResearchRunState if is_terminal(s)}
    assert terminal == outcomes
    # UPDATE_MEMORY is the only gate into a (non-pause/stop) outcome.
    assert RESEARCH_RUN_TRANSITIONS[ResearchRunState.UPDATE_MEMORY] == outcomes


def test_research_loop_can_revise_after_critique():
    assert ResearchRunState.DESIGN in RESEARCH_RUN_TRANSITIONS[
        ResearchRunState.CHALLENGE_RESULT
    ]


# --------------------------------------------------------------------------- #
# Policy
# --------------------------------------------------------------------------- #

def test_r4_r5_always_require_human_even_with_empty_policy():
    policy = AutonomyPolicy(approval_required_risk=[])  # nothing configured
    assert requires_human_approval(policy, RiskClass.R4_NEW_ASSET)
    assert requires_human_approval(policy, RiskClass.R5_PUBLIC_CLAIM)


def test_low_risk_needs_approval_only_when_configured():
    lax = AutonomyPolicy(approval_required_risk=[])
    strict = AutonomyPolicy(approval_required_risk=[RiskClass.R2_BOUNDED_EXPERIMENT])
    assert not requires_human_approval(lax, RiskClass.R2_BOUNDED_EXPERIMENT)
    assert requires_human_approval(strict, RiskClass.R2_BOUNDED_EXPERIMENT)


def test_advisory_level_cannot_submit():
    from forge_sage import level_permits_submission
    assert not level_permits_submission(AutonomyLevel.L0_ADVISORY)
    assert level_permits_submission(AutonomyLevel.L1_APPROVED_PLAN)


# --------------------------------------------------------------------------- #
# Tool allowlist
# --------------------------------------------------------------------------- #

def test_planner_can_create_hypothesis_but_not_submit():
    assert role_can_use(Role.PLANNER, "create_hypothesis")
    assert not role_can_use(Role.PLANNER, "submit_geometry_experiment")


def test_skeptic_cannot_create_claims():
    # Only the analyst creates claims; the skeptic challenges them.
    assert not role_can_use(Role.SKEPTIC, "create_claim")
    assert role_can_use(Role.ANALYST, "create_claim")
    with pytest.raises(ToolNotPermitted):
        assert_role_can_use(Role.SKEPTIC, "create_claim")


def test_unknown_tool_is_never_permitted():
    with pytest.raises(ToolNotPermitted):
        assert_role_can_use(Role.DESIGNER, "run_shell")
    assert not role_can_use(Role.DESIGNER, "exec_python")


def test_no_dangerous_tools_exist():
    from forge_sage import TOOL_REGISTRY
    forbidden = {"shell", "sql", "ssh", "python", "eval", "exec",
                 "certificate", "provision", "file_write", "http"}
    for name in TOOL_REGISTRY:
        assert not any(bad in name.lower() for bad in forbidden), name


# --------------------------------------------------------------------------- #
# Budgets
# --------------------------------------------------------------------------- #

def test_budget_charge_accumulates_and_is_immutable():
    b = Budget(limits=BudgetLimits(model_tokens=1000))
    b2 = charge(b, model_tokens=400)
    assert b.usage.model_tokens == 0  # original untouched
    assert b2.usage.model_tokens == 400
    assert not exceeded(b2)


def test_budget_charge_over_limit_fails_loud():
    b = Budget(limits=BudgetLimits(model_tokens=500))
    assert not can_afford(b, model_tokens=600)
    with pytest.raises(BudgetExceeded):
        charge(b, model_tokens=600)


def test_single_job_cost_ceiling_blocks_affordability():
    b = Budget(limits=BudgetLimits(max_single_job_cost_usd=10.0))
    assert can_afford(b, single_job_cost_usd=9.0)
    assert not can_afford(b, single_job_cost_usd=11.0)


def test_gpu_hours_breach_reported_by_class():
    b = Budget(limits=BudgetLimits(gpu_hours={"a100": 1.0}))
    b.usage.gpu_hours["a100"] = 2.0
    assert "gpu_hours[a100]" in exceeded(b)


def test_loop_iteration_budget_is_hard_on_charge():
    # Must-fix: max_loop_iterations must block at can_afford/charge time, not
    # only be noticed afterwards by exceeded().
    b = Budget(limits=BudgetLimits(max_loop_iterations=2))
    assert not can_afford(b, loop_iterations=3)
    with pytest.raises(BudgetExceeded):
        charge(b, loop_iterations=3)
    assert charge(b, loop_iterations=2).usage.loop_iterations == 2


def test_wall_time_and_storage_are_enforced():
    b = Budget(limits=BudgetLimits(wall_time_s=100.0, storage_bytes=1000))
    assert not can_afford(b, wall_time_s=150.0)
    assert not can_afford(b, storage_bytes=2000)
    with pytest.raises(BudgetExceeded):
        charge(b, storage_bytes=2000)


def test_gpu_hours_charged_and_enforced_by_class():
    b = Budget(limits=BudgetLimits(gpu_hours={"a100": 5.0}))
    b2 = charge(b, gpu_hours={"a100": 3.0})
    assert b2.usage.gpu_hours["a100"] == 3.0
    with pytest.raises(BudgetExceeded):
        charge(b2, gpu_hours={"a100": 3.0})  # 3 + 3 > 5


def test_concurrency_cap_is_point_in_time():
    from forge_sage import within_concurrency
    b = Budget(limits=BudgetLimits(max_concurrency=2))
    assert within_concurrency(b, 2)
    assert not within_concurrency(b, 3)


# --------------------------------------------------------------------------- #
# Claim ladder
# --------------------------------------------------------------------------- #

def test_observation_requires_evidence():
    with pytest.raises(PromotionError):
        assert_can_promote(None, ClaimLevel.OBSERVATION, set(), autonomous=True)
    assert_can_promote(None, ClaimLevel.OBSERVATION,
                       {"valid_evidence_link"}, autonomous=True)


def test_new_claim_must_start_at_observation():
    # A brand-new claim cannot be created directly at a high level, even with
    # every accumulated requirement satisfied (must-fix: first-assignment skip).
    full = set(cumulative_requirements(ClaimLevel.INDEPENDENTLY_REPRODUCED))
    with pytest.raises(PromotionError):
        assert_can_promote(None, ClaimLevel.INDEPENDENTLY_REPRODUCED, full,
                           autonomous=True)


def test_cannot_skip_claim_levels():
    full = set(cumulative_requirements(ClaimLevel.NUMERICALLY_CONVERGED))
    with pytest.raises(PromotionError):
        assert_can_promote(ClaimLevel.OBSERVATION, ClaimLevel.NUMERICALLY_CONVERGED,
                           full, autonomous=True)


def test_demotion_is_rejected():
    full = set(cumulative_requirements(ClaimLevel.NUMERICALLY_CONVERGED))
    with pytest.raises(PromotionError):
        assert_can_promote(ClaimLevel.NUMERICALLY_CONVERGED, ClaimLevel.OBSERVATION,
                           full, autonomous=True)


def test_one_rung_promotion_succeeds():
    full = set(cumulative_requirements(ClaimLevel.REPRODUCIBLE_OBSERVATION))
    assert_can_promote(ClaimLevel.OBSERVATION, ClaimLevel.REPRODUCIBLE_OBSERVATION,
                       full, autonomous=True)


def test_level_6_never_autonomous():
    # Level 6 requires the *full accumulated* requirement set (not just its own).
    full = set(cumulative_requirements(ClaimLevel.EXPERIMENTALLY_SUPPORTED))
    with pytest.raises(PromotionError):
        assert_can_promote(ClaimLevel.PHYSICALLY_PLAUSIBLE_CANDIDATE,
                           ClaimLevel.EXPERIMENTALLY_SUPPORTED,
                           full, autonomous=True)
    # A human actor with every requirement met may assign it.
    assert_can_promote(ClaimLevel.PHYSICALLY_PLAUSIBLE_CANDIDATE,
                       ClaimLevel.EXPERIMENTALLY_SUPPORTED,
                       full, autonomous=False)


def test_requirements_accumulate_up_the_ladder():
    # A high level carries every lower rung's key, so a caller passing only the
    # target rung's own keys still sees the lower ones as missing.
    missing = missing_requirements(ClaimLevel.INDEPENDENTLY_REPRODUCED,
                                   {"independent_backend",
                                    "independent_host_or_architecture",
                                    "comparison_within_tolerance"})
    assert "valid_evidence_link" in missing          # from level 1
    assert "passing_convergence_study" in missing    # from level 3


def test_missing_requirements_lists_gaps():
    missing = missing_requirements(ClaimLevel.NUMERICALLY_CONVERGED,
                                   {"valid_evidence_link"})
    assert "passing_convergence_study" in missing
    assert "repeated_result_within_tolerance" in missing


# --------------------------------------------------------------------------- #
# Evidence
# --------------------------------------------------------------------------- #

def test_supporting_vs_counter_relationships():
    assert has_supporting_evidence([EvidenceRelationship.SUPPORTS])
    assert not has_supporting_evidence([EvidenceRelationship.CONTRADICTS])
    assert not has_supporting_evidence([EvidenceRelationship.QUALIFIES])


# --------------------------------------------------------------------------- #
# Hashing / provenance
# --------------------------------------------------------------------------- #

def test_plan_hash_is_deterministic_and_binds_substance():
    p1 = ExperimentPlan(program_id="pg", hypothesis_id="hy",
                        experiment_specs=[{"kind": "baseline"}])
    p2 = ExperimentPlan(program_id="pg", hypothesis_id="hy",
                        experiment_specs=[{"kind": "baseline"}])
    assert p1.plan_hash == p2.plan_hash  # same substance → same hash
    p3 = ExperimentPlan(program_id="pg", hypothesis_id="hy",
                        experiment_specs=[{"kind": "mutation"}])
    assert p3.plan_hash != p1.plan_hash  # changed substance invalidates approval


def test_decision_hash_ignores_volatile_fields():
    base = {"id": "a", "created_at": "t0", "hash": "",
            "decision_type": DecisionType.EXECUTE.value, "summary": "go"}
    other = {"id": "b", "created_at": "t1", "hash": "x",
             "decision_type": DecisionType.EXECUTE.value, "summary": "go"}
    assert decision_hash(base) == _dh(other)


def test_program_defaults_are_sane():
    prog = ResearchProgram(name="p", objective="explore")
    assert prog.status == ProgramStatus.DRAFT
    assert prog.policy.level == AutonomyLevel.L0_ADVISORY  # advisory by default
    assert prog.budget.usage.model_tokens == 0
