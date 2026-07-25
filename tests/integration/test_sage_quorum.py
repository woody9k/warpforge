"""Multi-model routing and quorum, end to end through the gateway (S-6).

Everything here runs on **mock providers only** — no API key, no network, no
``anthropic`` SDK.  Several distinguishable mock seats are configured as
``mock:<model>`` provider specs and scripted independently via the
model-qualified ``"<role>@<model>"`` keys of ``FORGE_SAGE_MOCK_SCRIPT``, which
is what lets a *disagreeing* quorum be exercised deterministically.

Covered: role → provider routing recorded on the ModelRun and in the decision
trail; a quorum that agrees despite differing prose; a quorum that disagrees
and records it without inventing a winner; a quorum that cannot afford N seats
failing loud; and a participant failing mid-quorum.
"""

from __future__ import annotations

import json
import sys

import pytest


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/sage-quorum.db")
    monkeypatch.setenv("FORGE_SAGE_PROVIDER", "mock")
    for var in ("FORGE_SAGE_MOCK_SCRIPT", "FORGE_SAGE_LOCAL_PROVIDER",
                "FORGE_SAGE_FRONTIER_PROVIDER", "FORGE_SAGE_QUORUM_PROVIDERS"):
        monkeypatch.delenv(var, raising=False)
    for mod in [m for m in list(sys.modules) if m.startswith("apps.")]:
        del sys.modules[mod]
    from apps.coordinator import sage_gateway, store
    sage_gateway.reset_provider_cache()
    sage_gateway.reset_circuit()
    yield store, sage_gateway, tmp_path, monkeypatch
    sage_gateway.reset_provider_cache()
    sage_gateway.reset_circuit()


SEATS = "mock:mock-a,mock:mock-b,mock:mock-c"


def _program(**kw):
    """A program whose skeptic is routed to a quorum (spec §11: skeptic review
    of a consequential result is exactly a quorum trigger)."""
    from forge_sage import ModelPolicy, ResearchProgram, Role
    policy = kw.pop("model_policy", None) or ModelPolicy(
        frontier_roles=[Role.PLANNER, Role.DESIGNER, Role.ANALYST],
        quorum_roles=[Role.SKEPTIC])
    return ResearchProgram(name="p", objective="explore", model_policy=policy, **kw)


def _script(tmp_path, monkeypatch, gateway, content: dict) -> None:
    path = tmp_path / "quorum-script.json"
    path.write_text(json.dumps(content))
    monkeypatch.setenv("FORGE_SAGE_MOCK_SCRIPT", str(path))
    gateway.reset_provider_cache()


def _skeptic(verdict: str, statement: str, severity: str = "major") -> dict:
    """A schema-valid SkepticOutput; ``statement`` is the prose that varies."""
    return {"output": {"verdict": verdict, "findings": [
        {"category": "resolution", "statement": statement, "severity": severity,
         "proposed_counter_test": "repeat at doubled resolution"}]}}


def _quorum(gateway, monkeypatch, seats: str = SEATS) -> None:
    monkeypatch.setenv("FORGE_SAGE_QUORUM_PROVIDERS", seats)


# ------------------------------------------------------- role-based routing

def test_role_routes_to_its_tier_and_the_run_records_which_and_why(env):
    """The dead ``local_roles``/``frontier_roles`` fields now select the model,
    and the ModelRun says which one served and the rule that chose it."""
    store, gateway, _, monkeypatch = env
    from forge_sage import Role
    monkeypatch.setenv("FORGE_SAGE_LOCAL_PROVIDER", "mock:local-small")
    monkeypatch.setenv("FORGE_SAGE_FRONTIER_PROVIDER", "mock:frontier-large")
    gateway.reset_provider_cache()

    from forge_sage import ModelPolicy
    prog = _program(model_policy=ModelPolicy())  # default tiers, no quorum
    store.save_program(prog)

    manager_run, prog = gateway.invoke_role(prog, Role.MANAGER, {})   # local role
    planner_run, prog = gateway.invoke_role(prog, Role.PLANNER, {})   # frontier role

    assert manager_run.status.value == "succeeded"
    assert manager_run.model == "local-small"
    assert manager_run.routing["tier"] == "local"
    assert manager_run.routing["provider_spec"] == "mock:local-small"
    assert "local_roles" in manager_run.routing["reason"]
    assert "FORGE_SAGE_LOCAL_PROVIDER" in manager_run.routing["reason"]

    assert planner_run.model == "frontier-large"
    assert planner_run.routing["tier"] == "frontier"
    assert planner_run.routing["provider_spec"] == "mock:frontier-large"
    assert "frontier_roles" in planner_run.routing["reason"]

    # Routing survives the round trip to storage, per run.
    stored = {r["id"]: r for r in store.model_runs_for_program(prog.id)}
    assert stored[manager_run.id]["routing"]["tier"] == "local"
    assert stored[planner_run.id]["routing"]["tier"] == "frontier"


def test_routing_decision_is_in_the_decision_trail(env):
    """Spec §11: "Persist every routing decision"."""
    store, gateway, _, monkeypatch = env
    from forge_sage import ModelPolicy, Role
    prog = _program(model_policy=ModelPolicy())
    store.save_program(prog)
    run, prog = gateway.invoke_role(prog, Role.ANALYST, {"x": 1})

    routing = [d for d in store.decisions_for_program(prog.id)
               if d["decision_type"] == "model_routing"]
    assert len(routing) == 1
    assert routing[0]["model_run_id"] == run.id
    assert routing[0]["routing"]["tier"] == "frontier"
    assert routing[0]["routing"]["provider_spec"] == "mock"
    assert routing[0]["selected_action"] == "mock"
    assert routing[0]["hash"]  # content-hashed like every decision


def test_unassigned_or_ambiguous_routing_fails_loud(env):
    store, gateway, _, _ = env
    from forge_sage import ModelPolicy, Role
    orphan = _program(model_policy=ModelPolicy(local_roles=[], frontier_roles=[]))
    store.save_program(orphan)
    with pytest.raises(gateway.GatewayError, match="not assigned to any routing tier"):
        gateway.invoke_role(orphan, Role.PLANNER, {})

    ambiguous = _program(model_policy=ModelPolicy(quorum_roles=[Role.SKEPTIC]))
    store.save_program(ambiguous)
    with pytest.raises(gateway.GatewayError, match="remove it from frontier_roles"):
        gateway.invoke_role(ambiguous, Role.SKEPTIC, {})


# -------------------------------------------------------------------- quorum

def test_quorum_agrees_on_the_decision_despite_different_prose(env):
    """Three seats, three different write-ups, one decision — consensus.

    This is the whole reason the rule compares a *projection* instead of the
    output: byte equality would call this a disagreement forever.
    """
    store, gateway, tmp_path, monkeypatch = env
    from forge_sage import QuorumOutcome, Role
    _quorum(gateway, monkeypatch)
    _script(tmp_path, monkeypatch, gateway, {
        "skeptic@mock-a": [_skeptic("concerns", "only one resolution was run")],
        "skeptic@mock-b": [_skeptic("concerns", "no convergence study is present")],
        "skeptic@mock-c": [_skeptic("concerns", "grid refinement is unaddressed")],
    })
    prog = _program()
    store.save_program(prog)

    report, runs, prog = gateway.invoke_quorum(prog, Role.SKEPTIC, {"plan": "p"})

    assert report.outcome is QuorumOutcome.CONSENSUS
    assert report.size == 3 and len(report.participants) == 3
    assert {p.model for p in report.participants} == {"mock-a", "mock-b", "mock-c"}
    assert report.agreed_projection["verdict"] == "concerns"
    assert report.representative_model_run_id == runs[0].id

    # Each seat is a full, independently persisted run carrying its own prose…
    stored = {r["id"]: r for r in store.model_runs_for_program(prog.id)}
    assert len(stored) == 3
    statements = {stored[r.id]["structured_output"]["findings"][0]["statement"]
                  for r in runs}
    assert len(statements) == 3, "prose must be preserved per participant"
    # …and its own routing provenance naming the quorum it belonged to.
    for index, run in enumerate(runs):
        routing = stored[run.id]["routing"]
        assert routing["tier"] == "quorum"
        assert routing["quorum_id"] == report.quorum_id
        assert routing["quorum_size"] == 3 and routing["quorum_index"] == index
        assert routing["quorum_specs"] == SEATS.split(",")

    # Budget charged for all three calls, not one.
    assert prog.budget.usage.model_tokens > 0
    charged = store.load_program(prog.id)["budget"]["usage"]["model_tokens"]
    assert charged == prog.budget.usage.model_tokens


def test_quorum_disagreement_is_a_first_class_recorded_outcome(env):
    """A dissent is recorded in full and escalated — never voted away."""
    store, gateway, tmp_path, monkeypatch = env
    from forge_sage import QuorumOutcome, Role
    _quorum(gateway, monkeypatch)
    _script(tmp_path, monkeypatch, gateway, {
        "skeptic@mock-a": [_skeptic("concerns", "only one resolution")],
        "skeptic@mock-b": [_skeptic("concerns", "no convergence study")],
        "skeptic@mock-c": [_skeptic("veto", "proxy exploit", severity="veto")],
    })
    prog = _program()
    store.save_program(prog)

    report, runs, prog = gateway.invoke_quorum(prog, Role.SKEPTIC, {"plan": "p"})

    assert report.outcome is QuorumOutcome.DIVIDED
    # Majority (2 of 3) explicitly does NOT win.
    assert report.agreed_projection is None
    assert report.agreed_projection_hash == ""
    assert report.representative_model_run_id is None
    assert len(report.positions) == 2
    assert {p.projection["verdict"] for p in report.participants} == {"concerns", "veto"}

    # The full report — every participant's answer plus the outcome — is in
    # the decision trail, not merely in the exception text.
    routing = [d for d in store.decisions_for_program(prog.id)
               if d["decision_type"] == "model_routing"]
    assert len(routing) == 1
    persisted = routing[0]["routing"]["quorum_report"]
    assert persisted["outcome"] == "divided"
    assert persisted["rule"] == report.rule
    assert len(persisted["participants"]) == 3
    assert all(p["projection"] for p in persisted["participants"])
    assert routing[0]["selected_action"] == "divided"

    # And invoke_role refuses to hand a contested decision on as an answer.
    prog2 = _program()
    store.save_program(prog2)
    _script(tmp_path, monkeypatch, gateway, {
        "skeptic@mock-a": [_skeptic("clear", "fine")],
        "skeptic@mock-b": [_skeptic("veto", "not fine", severity="veto")],
        "skeptic@mock-c": [_skeptic("clear", "also fine")],
    })
    with pytest.raises(gateway.QuorumUnresolved) as excinfo:
        gateway.invoke_role(prog2, Role.SKEPTIC, {"plan": "p"})
    assert excinfo.value.report.outcome is QuorumOutcome.DIVIDED
    assert isinstance(excinfo.value, gateway.GatewayError)  # loop stops on it


def test_participant_failure_makes_the_quorum_incomplete(env):
    """A seat that fails is an explicit non-answer; the survivors are not
    silently combined into a smaller quorum."""
    store, gateway, tmp_path, monkeypatch = env
    from forge_sage import QuorumOutcome, Role
    _quorum(gateway, monkeypatch)
    _script(tmp_path, monkeypatch, gateway, {
        "skeptic@mock-a": [_skeptic("concerns", "only one resolution")],
        "skeptic@mock-b": [{"fail": "error"}],
        "skeptic@mock-c": [_skeptic("concerns", "no convergence study")],
    })
    prog = _program()
    store.save_program(prog)

    report, runs, prog = gateway.invoke_quorum(prog, Role.SKEPTIC, {"plan": "p"})

    assert report.outcome is QuorumOutcome.INCOMPLETE
    assert report.agreed_projection is None
    assert report.representative_model_run_id is None
    # The two that answered agreed — and that is deliberately not enough.
    answered = [p for p in report.participants if p.projection is not None]
    assert len(answered) == 2
    assert answered[0].projection == answered[1].projection
    failed = [p for p in report.participants if p.projection is None]
    assert len(failed) == 1 and failed[0].status == "failed"
    assert failed[0].model == "mock-b"

    # The failed seat still has its own persisted, terminal run.
    stored = {r["id"]: r for r in store.model_runs_for_program(prog.id)}
    assert len(stored) == 3
    assert stored[failed[0].model_run_id]["status"] == "failed"

    with pytest.raises(gateway.QuorumUnresolved, match="incomplete"):
        raise gateway.QuorumUnresolved(report)


def test_quorum_that_cannot_afford_every_seat_fails_loud(env):
    """Budgets are hard and a quorum costs N: if all N seats are not
    affordable the quorum is refused, never quietly run with fewer."""
    store, gateway, tmp_path, monkeypatch = env
    from forge_sage import BudgetExceeded, Role
    from forge_sage.budgets import Budget, BudgetLimits
    _quorum(gateway, monkeypatch)

    probe = _program()
    _, prompt, _ = gateway._compose_prompt(Role.SKEPTIC, {"plan": "p"})
    per_seat = gateway._worst_case_tokens(prompt, probe.model_policy)

    # Affordable for two seats, not for three.
    prog = _program(budget=Budget(limits=BudgetLimits(model_tokens=2 * per_seat)))
    store.save_program(prog)

    with pytest.raises(BudgetExceeded, match="3-way quorum"):
        gateway.invoke_quorum(prog, Role.SKEPTIC, {"plan": "p"})

    # Every planned seat is on the record as refused — and nothing was spent.
    runs = store.model_runs_for_program(prog.id)
    assert len(runs) == 3
    assert {r["status"] for r in runs} == {"rejected"}
    assert {r["error"] for r in runs} == {"budget_exhausted_quorum"}
    assert store.load_program(prog.id)["budget"]["usage"]["model_tokens"] == 0

    routing = [d for d in store.decisions_for_program(prog.id)
               if d["decision_type"] == "model_routing"]
    assert routing[0]["selected_action"] == "budget_rejected"
    assert routing[0]["routing"]["worst_case_tokens_total"] == 3 * per_seat

    # Not a hidden per-seat cap: two seats of the same budget do run.
    monkeypatch.setenv("FORGE_SAGE_QUORUM_PROVIDERS", "mock:mock-a,mock:mock-b")
    gateway.reset_provider_cache()
    prog2 = _program(budget=Budget(limits=BudgetLimits(model_tokens=2 * per_seat)))
    store.save_program(prog2)
    report, _, _ = gateway.invoke_quorum(prog2, Role.SKEPTIC, {"plan": "p"})
    assert report.outcome.value == "consensus" and report.size == 2


def test_quorum_membership_must_be_declared_and_distinct(env):
    """No default membership, no quorum of one, and no seat counted twice."""
    store, gateway, _, monkeypatch = env
    from forge_sage import Role
    prog = _program()
    store.save_program(prog)

    with pytest.raises(gateway.GatewayError, match="FORGE_SAGE_QUORUM_PROVIDERS is unset"):
        gateway.invoke_quorum(prog, Role.SKEPTIC, {})

    _quorum(gateway, monkeypatch, "mock:only-one")
    with pytest.raises(gateway.GatewayError, match="not a quorum"):
        gateway.invoke_quorum(prog, Role.SKEPTIC, {})

    # The same model asked twice is one opinion, not agreement.
    _quorum(gateway, monkeypatch, "mock:mock-a,mock:mock-a,mock:mock-b")
    with pytest.raises(gateway.GatewayError, match="repeats provider spec"):
        gateway.invoke_quorum(prog, Role.SKEPTIC, {})


def test_role_without_a_decision_projection_cannot_be_a_quorum_role(env):
    """The archivist's output is prose; there is no honest code-level test for
    agreement, and we will not ask a model to supply one."""
    store, gateway, _, monkeypatch = env
    from forge_sage import ModelPolicy, Role
    _quorum(gateway, monkeypatch)
    prog = _program(model_policy=ModelPolicy(
        local_roles=[Role.MANAGER], quorum_roles=[Role.ARCHIVIST]))
    store.save_program(prog)
    with pytest.raises(gateway.GatewayError, match="no decision projection"):
        gateway.invoke_role(prog, Role.ARCHIVIST, {})


def test_consensus_flows_through_invoke_role_transparently(env):
    """Callers do not choose the tier — policy does — so a quorum-routed role
    returns the representative run through the ordinary entry point."""
    store, gateway, tmp_path, monkeypatch = env
    from forge_sage import Role
    _quorum(gateway, monkeypatch)
    _script(tmp_path, monkeypatch, gateway, {
        "skeptic@mock-a": [_skeptic("concerns", "phrasing one")],
        "skeptic@mock-b": [_skeptic("concerns", "phrasing two")],
        "skeptic@mock-c": [_skeptic("concerns", "phrasing three")],
    })
    prog = _program()
    store.save_program(prog)

    run, prog = gateway.invoke_role(prog, Role.SKEPTIC, {"plan": "p"})
    assert run.status.value == "succeeded"
    assert run.structured_output["verdict"] == "concerns"
    assert run.routing["tier"] == "quorum" and run.routing["quorum_index"] == 0
    assert run.routing["quorum_rule"] == gateway.QUORUM_RULE_ID


def test_divided_quorum_stops_the_research_loop_durably(env):
    """The escalation path, through the real loop: a divided panel does not
    500 the step endpoint and does not quietly continue — it becomes a
    persisted STOP naming the quorum, i.e. a decision waiting on a human."""
    store, gateway, tmp_path, monkeypatch = env
    from apps.coordinator import sage_runtime
    from forge_sage import ModelPolicy, ResearchRun, Role
    from forge_sage.states import ProgramStatus, ResearchRunState

    _quorum(gateway, monkeypatch)
    _script(tmp_path, monkeypatch, gateway, {
        "planner@mock-a": [{"output": dict(gateway._CANNED["planner"],
                                           statement="separation down")}],
        "planner@mock-b": [{"output": dict(
            gateway._CANNED["planner"], statement="separation up",
            predictions=[dict(gateway._CANNED["planner"]["predictions"][0],
                              direction="increase")])}],
        "planner@mock-c": [{"output": dict(gateway._CANNED["planner"],
                                           statement="separation down again")}],
    })
    # Planner routed to the quorum (spec §11: scope expansion / novel design).
    prog = _program(model_policy=ModelPolicy(
        frontier_roles=[Role.DESIGNER, Role.ANALYST, Role.SKEPTIC],
        quorum_roles=[Role.PLANNER]))
    prog.status = ProgramStatus.ACTIVE
    store.save_program(prog)
    run = ResearchRun(program_id=prog.id, iteration=1,
                      state=ResearchRunState.HYPOTHESIZE)
    store.save_research_run(run)

    result = sage_runtime.advance(run)

    assert result["advanced"] is True
    assert result["run"].state is ResearchRunState.STOP
    assert "QuorumUnresolved" in result["run"].stop_reason
    assert "divided" in result["run"].stop_reason
    # No hypothesis was created from a contested planner decision.
    assert store.hypotheses_for_program(prog.id) == []
    # …and the panel's full disagreement is on the record for the director.
    routing = [d for d in store.decisions_for_program(prog.id)
               if d["decision_type"] == "model_routing"]
    assert routing[0]["routing"]["quorum_report"]["outcome"] == "divided"
    assert len(routing[0]["routing"]["quorum_report"]["positions"]) == 2


def test_no_provider_secret_reaches_a_quorum_record(env):
    """The existing secrets invariant holds across the multi-seat path too."""
    store, gateway, tmp_path, monkeypatch = env
    from forge_sage import Role
    secret = "sk-ant-quorum-secret-value"
    monkeypatch.setenv("ANTHROPIC_API_KEY", secret)
    _quorum(gateway, monkeypatch)
    _script(tmp_path, monkeypatch, gateway, {
        "skeptic@mock-a": [_skeptic("clear", "fine")],
        "skeptic@mock-b": [_skeptic("clear", "fine too")],
        "skeptic@mock-c": [_skeptic("clear", "fine as well")],
    })
    prog = _program()
    store.save_program(prog)
    gateway.invoke_quorum(prog, Role.SKEPTIC, {"plan": "p"})

    assert secret not in json.dumps(store.model_runs_for_program(prog.id))
    assert secret not in json.dumps(store.decisions_for_program(prog.id))
