"""Pure routing-tier and quorum-combination tests (backlog S-6).

These pin the *rule*, with no providers, no store, and no I/O: which tier a
role belongs to, what "agreement" means for a structured output, and that a
divided panel stays divided.  The gateway-level behaviour (persistence,
budgets, failures) lives in ``tests/integration/test_sage_quorum.py``.
"""

from __future__ import annotations

import pytest

from forge_sage import (
    MIN_QUORUM_SIZE,
    ModelPolicy,
    QUORUM_CAPABLE_ROLES,
    QUORUM_RULE_ID,
    QuorumOutcome,
    QuorumParticipant,
    Role,
    RoutingError,
    RoutingTier,
    combine_quorum,
    project_decision,
    projection_hash,
    tier_for_role,
)


# --------------------------------------------------------------- tier mapping

def test_default_policy_matches_spec_11_tiers():
    """Spec §11: routine/monitoring work local, scientific judgement frontier."""
    policy = ModelPolicy()
    assert tier_for_role(policy, Role.MANAGER) is RoutingTier.LOCAL
    assert tier_for_role(policy, Role.ARCHIVIST) is RoutingTier.LOCAL
    for role in (Role.PLANNER, Role.DESIGNER, Role.ANALYST, Role.SKEPTIC):
        assert tier_for_role(policy, role) is RoutingTier.FRONTIER


def test_quorum_role_must_not_also_be_a_single_tier_role():
    """Ambiguous config is refused, not silently resolved by precedence."""
    policy = ModelPolicy(quorum_roles=[Role.SKEPTIC])  # skeptic is frontier by default
    with pytest.raises(RoutingError, match="remove it from frontier_roles"):
        tier_for_role(policy, Role.SKEPTIC)


def test_role_in_both_single_tiers_is_ambiguous():
    policy = ModelPolicy(local_roles=[Role.MANAGER], frontier_roles=[Role.MANAGER])
    with pytest.raises(RoutingError, match="exactly one tier"):
        tier_for_role(policy, Role.MANAGER)


def test_unassigned_role_has_no_default_tier():
    """No default: a wrong default silently picks who answers."""
    policy = ModelPolicy(local_roles=[], frontier_roles=[], quorum_roles=[])
    with pytest.raises(RoutingError, match="not assigned to any routing tier"):
        tier_for_role(policy, Role.PLANNER)


def test_quorum_tier_when_role_moved_into_quorum_roles():
    policy = ModelPolicy(
        frontier_roles=[Role.PLANNER, Role.DESIGNER, Role.ANALYST],
        quorum_roles=[Role.SKEPTIC])
    assert tier_for_role(policy, Role.SKEPTIC) is RoutingTier.QUORUM


# ---------------------------------------------------------------- projections

def _skeptic(verdict: str, *, statement: str, severity: str = "major",
             category: str = "resolution") -> dict:
    return {"verdict": verdict, "findings": [
        {"category": category, "statement": statement, "severity": severity,
         "proposed_counter_test": statement + " counter-test"}]}


def test_projection_ignores_prose_but_not_the_decision():
    """The crux: byte equality is too strict, so we compare the *decision*.

    Two skeptics that reach the same verdict with different words agree; the
    same words with a different verdict do not.
    """
    a = project_decision(Role.SKEPTIC, _skeptic("concerns", statement="only one resolution"))
    b = project_decision(Role.SKEPTIC, _skeptic("concerns", statement="no convergence study"))
    assert projection_hash(a) == projection_hash(b)

    c = project_decision(Role.SKEPTIC, _skeptic("veto", statement="only one resolution"))
    assert projection_hash(a) != projection_hash(c)


def test_projection_normalises_case_and_order_but_keeps_severity():
    a = project_decision(Role.SKEPTIC, {
        "verdict": "Concerns",
        "findings": [{"category": "Resolution", "statement": "s", "severity": "minor"},
                     {"category": "proxy_exploit", "statement": "t", "severity": "major"}]})
    b = project_decision(Role.SKEPTIC, {
        "verdict": "concerns  ",
        "findings": [{"category": "PROXY_EXPLOIT", "statement": "u", "severity": "major"},
                     {"category": "resolution", "statement": "v", "severity": "minor"}]})
    assert a == b
    assert a["max_severity"] == "major"  # the worst finding is what gates

    # A quieter panel is a different decision, even with the same categories.
    c = project_decision(Role.SKEPTIC, {
        "verdict": "concerns",
        "findings": [{"category": "resolution", "statement": "s", "severity": "minor"},
                     {"category": "proxy_exploit", "statement": "t", "severity": "minor"}]})
    assert c != a


def test_planner_projection_compares_predicted_directions_not_confidence():
    base = {"statement": "s", "rationale": "r", "observables": ["e"],
            "predictions": [{"observable": "casimir_energy_density",
                             "direction": "decrease",
                             "falsification_condition": "f"}],
            "confidence": 0.6}
    other = dict(base, statement="phrased differently", rationale="also different",
                 confidence=0.9)
    assert project_decision(Role.PLANNER, base) == project_decision(Role.PLANNER, other)

    flipped = dict(base, predictions=[dict(base["predictions"][0],
                                           direction="increase")])
    assert project_decision(Role.PLANNER, base) != project_decision(Role.PLANNER, flipped)


def test_analyst_projection_surfaces_anomaly_disagreement():
    quiet = {"summary": "s", "anomalies": [], "comparisons": [
        {"observable": "x", "baseline_value": "1", "candidate_value": "2",
         "delta": "1", "within_tolerance": True}]}
    alarmed = dict(quiet, anomalies=["energy density sign flip"])
    assert project_decision(Role.ANALYST, quiet)["anomaly_reported"] is False
    assert project_decision(Role.ANALYST, alarmed)["anomaly_reported"] is True
    assert project_decision(Role.ANALYST, quiet) != project_decision(Role.ANALYST, alarmed)


def test_designer_projection_compares_steps_not_rationale():
    step = {"kind": "mutation", "configuration_id": "cfg-1",
            "mutation_operator": "alter_separation", "parameters": {"scale": 0.5}}
    a = {"rationale": "one phrasing", "steps": [step], "baselines": ["baseline"],
         "comparison_strategy": "paired", "validations": ["known_answer:x"],
         "estimated_cpu_core_hours": 0.1}
    b = dict(a, rationale="another phrasing", estimated_cpu_core_hours=0.2)
    assert project_decision(Role.DESIGNER, a) == project_decision(Role.DESIGNER, b)

    c = dict(a, steps=[dict(step, parameters={"scale": 0.25})])
    assert project_decision(Role.DESIGNER, a) != project_decision(Role.DESIGNER, c)


def test_archivist_cannot_be_projected():
    """Free prose has no code-checkable decision, so it is refused outright
    rather than compared by a model or by a fake similarity heuristic."""
    assert Role.ARCHIVIST.value not in QUORUM_CAPABLE_ROLES
    with pytest.raises(RoutingError, match="no decision projection"):
        project_decision(Role.ARCHIVIST, {"summary": "s"})


# ------------------------------------------------------------ combination rule

def _participant(index: int, projection: dict | None, *, status: str = "succeeded",
                 error: str | None = None) -> QuorumParticipant:
    return QuorumParticipant(
        index=index, model_run_id=f"run-{index}", provider="mock",
        model=f"mock-{index}", model_version="1", provider_spec=f"mock:mock-{index}",
        status=status, projection=projection,
        projection_hash=projection_hash(projection) if projection else "",
        error=error)


def test_unanimous_projections_are_consensus():
    proj = {"verdict": "concerns", "max_severity": "major", "categories": ["resolution"]}
    report = combine_quorum("q1", "prog", Role.SKEPTIC,
                            [_participant(i, dict(proj)) for i in range(3)])
    assert report.outcome is QuorumOutcome.CONSENSUS
    assert report.agreed is True and report.rule == QUORUM_RULE_ID
    assert report.agreed_projection == proj
    assert report.representative_model_run_id == "run-0"  # first seat, deterministic
    assert len(report.positions) == 1


def test_a_single_dissenter_divides_the_quorum_and_no_winner_is_chosen():
    """Majority is deliberately *not* the rule: 2-of-3 is still a dissent on a
    decision consequential enough to warrant a quorum."""
    agree = {"verdict": "concerns", "max_severity": "major", "categories": ["resolution"]}
    dissent = {"verdict": "veto", "max_severity": "veto", "categories": ["resolution"]}
    report = combine_quorum("q1", "prog", Role.SKEPTIC, [
        _participant(0, dict(agree)), _participant(1, dict(agree)),
        _participant(2, dict(dissent))])

    assert report.outcome is QuorumOutcome.DIVIDED
    assert report.agreed is False
    # No winner is invented anywhere in the record.
    assert report.agreed_projection is None
    assert report.agreed_projection_hash == ""
    assert report.representative_model_run_id is None
    # Every position and who held it is preserved.
    assert len(report.positions) == 2
    assert sorted(len(p.model_run_ids) for p in report.positions) == [1, 2]
    assert {r for p in report.positions for r in p.model_run_ids} == {
        "run-0", "run-1", "run-2"}
    assert "human review" in report.detail


def test_a_failed_participant_makes_the_quorum_incomplete_not_smaller():
    """'The 2 models that answered agreed' is a different claim from
    '3 models agreed', so the survivors are never combined."""
    proj = {"verdict": "clear", "max_severity": "none", "categories": []}
    report = combine_quorum("q1", "prog", Role.SKEPTIC, [
        _participant(0, dict(proj)), _participant(1, dict(proj)),
        _participant(2, None, status="failed", error="provider exploded")])

    assert report.outcome is QuorumOutcome.INCOMPLETE
    assert report.agreed_projection is None
    assert report.representative_model_run_id is None
    assert "provider exploded" in report.detail
    # The answers that did arrive are still on the record.
    assert [p.projection for p in report.participants[:2]] == [proj, proj]


def test_quorum_of_one_is_not_a_quorum():
    proj = {"verdict": "clear", "max_severity": "none", "categories": []}
    with pytest.raises(RoutingError, match=f"at least {MIN_QUORUM_SIZE}"):
        combine_quorum("q1", "prog", Role.SKEPTIC, [_participant(0, proj)])


def test_report_round_trips_through_json():
    """The report is persisted as JSON on a DecisionRecord — it must survive."""
    proj = {"verdict": "concerns", "max_severity": "minor", "categories": ["x"]}
    report = combine_quorum("q1", "prog", Role.SKEPTIC,
                            [_participant(i, dict(proj)) for i in range(2)])
    from forge_sage import QuorumReport
    assert QuorumReport.model_validate(report.model_dump(mode="json")) == report
