"""Gateway + policy-engine tests (PR 3 / backlog S-1, S-2).

Exercises the model gateway's full contract on the deterministic mock —
structured-output-or-failed-run, oversize rejection, retry/timeout
classification, circuit breaking, budget gating — and the policy engine's
denial paths, all against a temp SQLite store.
"""

from __future__ import annotations

import json
import sys

import pytest


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/sage-gw.db")
    monkeypatch.setenv("FORGE_SAGE_PROVIDER", "mock")
    monkeypatch.delenv("FORGE_SAGE_MOCK_SCRIPT", raising=False)
    for mod in [m for m in list(sys.modules) if m.startswith("apps.")]:
        del sys.modules[mod]
    from apps.coordinator import sage_gateway, sage_policy, sage_tools, store
    yield store, sage_gateway, sage_policy, sage_tools, tmp_path


def _program(**kw):
    from forge_sage import ResearchProgram
    return ResearchProgram(name="p", objective="explore", **kw)


def _script(tmp_path, monkeypatch, gateway, content: dict) -> None:
    path = tmp_path / "mock-script.json"
    path.write_text(json.dumps(content))
    monkeypatch.setenv("FORGE_SAGE_MOCK_SCRIPT", str(path))
    gateway.reset_provider_cache()


# ------------------------------------------------------------------- gateway

def test_successful_run_persists_provenance_and_charges_budget(env):
    store, gateway, _, _, _ = env
    from forge_sage import Role
    prog = _program()
    store.save_program(prog)
    run, updated = gateway.invoke_role(prog, Role.PLANNER, {"objective": "x"})
    assert run.status.value == "succeeded"
    assert run.structured_output["statement"]
    assert run.prompt_hash and run.prompt_path == "prompts/sage/planner.md"
    assert run.provider == "mock" and run.model_version == "1"
    # Budget charged and persisted.
    assert updated.budget.usage.model_tokens > 0
    stored = store.load_program(prog.id)
    assert stored["budget"]["usage"]["model_tokens"] == updated.budget.usage.model_tokens
    # Run persisted terminal.
    runs = store.model_runs_for_program(prog.id)
    assert runs[0]["id"] == run.id and runs[0]["status"] == "succeeded"


def test_malformed_output_creates_failed_run(env, tmp_path, monkeypatch):
    store, gateway, _, _, _ = env
    from forge_sage import Role
    _script(tmp_path, monkeypatch, gateway,
            {"planner": [{"raw": "I think the hypothesis should be..."}]})
    prog = _program()
    store.save_program(prog)
    run, _ = gateway.invoke_role(prog, Role.PLANNER, {})
    assert run.status.value == "failed"
    assert "schema validation failed" in run.error
    assert run.structured_output is None


def test_schema_mismatch_is_failed_not_salvaged(env, tmp_path, monkeypatch):
    store, gateway, _, _, _ = env
    from forge_sage import Role
    # Valid JSON, wrong shape for PlannerOutput (missing predictions).
    _script(tmp_path, monkeypatch, gateway,
            {"planner": [{"output": {"statement": "x", "rationale": "y",
                                     "observables": ["z"], "confidence": 0.5}}]})
    prog = _program()
    store.save_program(prog)
    run, _ = gateway.invoke_role(prog, Role.PLANNER, {})
    assert run.status.value == "failed"


def test_oversized_output_rejected_before_parsing(env, tmp_path, monkeypatch):
    store, gateway, _, _, _ = env
    from forge_sage import Role
    prog = _program()
    prog.model_policy.max_output_tokens = 10  # cap: 40 chars
    _script(tmp_path, monkeypatch, gateway,
            {"planner": [{"raw": "x" * 500}]})
    store.save_program(prog)
    run, _ = gateway.invoke_role(prog, Role.PLANNER, {})
    assert run.status.value == "rejected"
    assert "exceeds cap" in run.error


def test_timeouts_exhaust_retries_and_classify(env, tmp_path, monkeypatch):
    store, gateway, _, _, _ = env
    from forge_sage import Role
    prog = _program()
    retries = prog.model_policy.max_retries
    _script(tmp_path, monkeypatch, gateway,
            {"planner": [{"fail": "timeout"}] * (retries + 1)})
    store.save_program(prog)
    run, _ = gateway.invoke_role(prog, Role.PLANNER, {})
    assert run.status.value == "timeout"
    assert "transient" in run.error


def test_circuit_breaker_opens_after_consecutive_failures(env, tmp_path, monkeypatch):
    store, gateway, _, _, _ = env
    from forge_sage import Role
    prog = _program()
    n = gateway.CIRCUIT_THRESHOLD
    retries = prog.model_policy.max_retries
    _script(tmp_path, monkeypatch, gateway,
            {"planner": [{"fail": "timeout"}] * ((retries + 1) * n)})
    store.save_program(prog)
    for _ in range(n):
        run, _ = gateway.invoke_role(prog, Role.PLANNER, {})
        assert run.status.value == "timeout"
    with pytest.raises(gateway.ProviderUnavailable):
        gateway.invoke_role(prog, Role.PLANNER, {})
    gateway.reset_circuit()  # ops hook closes it again
    # Script exhausted -> canned output serves fine now.
    run, _ = gateway.invoke_role(prog, Role.PLANNER, {})
    assert run.status.value == "succeeded"


def test_budget_gate_rejects_before_invoking(env):
    store, gateway, _, _, _ = env
    from forge_sage import BudgetExceeded, Role
    from forge_sage.budgets import Budget, BudgetLimits
    prog = _program(budget=Budget(limits=BudgetLimits(model_tokens=5)))
    store.save_program(prog)
    with pytest.raises(BudgetExceeded):
        gateway.invoke_role(prog, Role.PLANNER, {})
    runs = store.model_runs_for_program(prog.id)
    assert runs[0]["status"] == "rejected"
    assert runs[0]["error"] == "budget_exhausted"
    # Nothing was charged.
    assert store.load_program(prog.id)["budget"]["usage"]["model_tokens"] == 0


def test_unknown_provider_fails_loud(env, monkeypatch):
    _, gateway, _, _, _ = env
    from forge_sage import Role
    monkeypatch.setenv("FORGE_SAGE_PROVIDER", "gpt-9000")
    gateway.reset_provider_cache()
    with pytest.raises(gateway.GatewayError, match="unknown model provider"):
        gateway.invoke_role(_program(), Role.PLANNER, {})


# -------------------------------------------------------------------- policy

def test_unknown_tool_denied(env):
    _, _, policy, _, _ = env
    from forge_sage import Role
    d = policy.authorize(_program(), Role.PLANNER, "run_shell")
    assert not d.allowed and "not in the registry" in d.reason


def test_role_allowlist_denied(env):
    _, _, policy, _, _ = env
    from forge_sage import Role
    d = policy.authorize(_program(), Role.SKEPTIC, "create_claim")
    assert not d.allowed and "not allowlisted" in d.reason


def test_level_0_cannot_submit(env):
    _, _, policy, _, _ = env
    from forge_sage import Role
    prog = _program()  # default L0 advisory
    d = policy.authorize(prog, Role.DESIGNER, "submit_geometry_experiment")
    assert not d.allowed and "cannot submit" in d.reason


def test_level_1_may_submit(env):
    _, _, policy, _, _ = env
    from forge_sage import AutonomyLevel, AutonomyPolicy, Role
    prog = _program(policy=AutonomyPolicy(level=AutonomyLevel.L1_APPROVED_PLAN))
    d = policy.authorize(prog, Role.DESIGNER, "submit_geometry_experiment")
    assert d.allowed


def test_terminal_program_permits_nothing(env):
    _, _, policy, _, _ = env
    from forge_sage import ProgramStatus, Role
    prog = _program()
    prog.status = ProgramStatus.CANCELLED
    assert not policy.authorize(prog, Role.PLANNER, "list_metrics").allowed
    assert not policy.authorize(prog, Role.PLANNER, "create_hypothesis").allowed


def test_r4_r5_class_tools_would_require_approval(env):
    # No R4/R5 tool exists in the registry today; verify the rule at the
    # policy-predicate level so the invariant is pinned regardless.
    from forge_sage import AutonomyPolicy, RiskClass, requires_human_approval
    lax = AutonomyPolicy(approval_required_risk=[])
    assert requires_human_approval(lax, RiskClass.R4_NEW_ASSET)
    assert requires_human_approval(lax, RiskClass.R5_PUBLIC_CLAIM)


def test_denied_tool_call_is_audited(env):
    store, _, policy, tools, _ = env
    from forge_sage import Role
    prog = _program()
    store.save_program(prog)
    with pytest.raises(policy.PolicyDenied):
        tools.call_tool(prog, Role.DESIGNER, "submit_geometry_experiment", {})
    calls = store.tool_calls_for_program(prog.id)
    assert len(calls) == 1
    assert calls[0]["tool"] == "submit_geometry_experiment"
    assert calls[0]["allowed"] is False
    assert calls[0]["detail"]["policy"]["reason"]


def test_registry_tool_without_impl_fails_honest(env):
    store, _, _, tools, _ = env
    from forge_sage import AutonomyLevel, AutonomyPolicy, Role
    prog = _program(policy=AutonomyPolicy(level=AutonomyLevel.L1_APPROVED_PLAN))
    prog.status = prog.status.__class__.ACTIVE
    store.save_program(prog)
    with pytest.raises(tools.ToolExecutionError, match="not available in this phase"):
        tools.call_tool(prog, Role.DESIGNER, "submit_geometry_experiment", {})
    # The attempt is still audited.
    assert store.tool_calls_for_program(prog.id)[0]["allowed"] is False


def test_bundle_manifest_rejects_path_traversal(env, monkeypatch):
    """Regression: experiment_id must not escape the experiment store."""
    store, _, _, tools, tmp_path = env
    from forge_sage import Role
    # A manifest OUTSIDE the store that traversal previously reached.
    exp_root = tmp_path / "experiments"
    exp_root.mkdir()
    (tmp_path / "manifest.json").write_text('{"secret": "outside"}')
    monkeypatch.setenv("EXPERIMENTS_DIR", str(exp_root))
    prog = _program()
    store.save_program(prog)
    for hostile in ("..", "../", "a/../..", "../../etc", "x" * 64 + "/..",
                    "ABCDEF"):  # last: wrong shape (uppercase)
        with pytest.raises(tools.ToolExecutionError, match="invalid id|no bundle"):
            tools.call_tool(prog, Role.ANALYST, "get_bundle_manifest",
                            {"experiment_id": hostile})
    # A well-formed id inside the store still works.
    good_id = "a" * 32
    (exp_root / good_id).mkdir()
    (exp_root / good_id / "manifest.json").write_text('{"ok": true}')
    out = tools.call_tool(prog, Role.ANALYST, "get_bundle_manifest",
                          {"experiment_id": good_id})
    assert out == {"ok": True}


def test_manager_output_is_schema_validated(env, tmp_path, monkeypatch):
    store, gateway, _, _, _ = env
    from forge_sage import Role
    prog = _program()
    store.save_program(prog)
    # Canned manager output validates against ManagerOutput.
    run, _ = gateway.invoke_role(prog, Role.MANAGER, {})
    assert run.status.value == "succeeded"
    assert run.structured_output["action"] == "continue"
    # An out-of-vocabulary action fails, not free-form "is a dict".
    _script(tmp_path, monkeypatch, gateway,
            {"manager": [{"output": {"action": "escalate_to_admin",
                                     "reason": "x"}}]})
    run, _ = gateway.invoke_role(prog, Role.MANAGER, {})
    assert run.status.value == "failed"


def test_read_tools_execute_and_audit(env):
    store, _, _, tools, _ = env
    from forge_sage import Role
    prog = _program()
    store.save_program(prog)
    out = tools.call_tool(prog, Role.PLANNER, "list_metrics", {})
    assert {m["name"] for m in out["metrics"]} >= {"minkowski", "schwarzschild"}
    out = tools.call_tool(prog, Role.PLANNER, "get_policy", {})
    assert out["autonomy"]["level"] == 0
    calls = store.tool_calls_for_program(prog.id)
    assert [c["allowed"] for c in calls] == [True, True]
