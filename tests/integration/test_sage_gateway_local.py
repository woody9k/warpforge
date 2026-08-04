"""The local provider through the whole gateway (backlog S-1 remainder).

Same contract as any other provider — persisted ModelRun, schema validation,
retry/timeout classification, budget accounting — but served over
``httpx.MockTransport``: no server, no network, no key.  What these tests pin
down that the unit tests cannot: **free is not unbilled**.  Local inference
costs $0, and the token counts must still be charged, or `model_tokens` limits
and loop caps quietly stop working the moment an operator goes offline.
"""

from __future__ import annotations

import json
import sys

import httpx
import pytest


BASE_URL = "http://localhost:11434/v1"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/sage-local.db")
    monkeypatch.setenv("FORGE_SAGE_PROVIDER", "local")
    monkeypatch.setenv("FORGE_SAGE_LOCAL_BASE_URL", BASE_URL)
    monkeypatch.setenv("FORGE_SAGE_LOCAL_MODEL", "llama3.1:8b")
    monkeypatch.delenv("FORGE_SAGE_LOCAL_API_KEY", raising=False)
    monkeypatch.delenv("FORGE_SAGE_MOCK_SCRIPT", raising=False)
    for mod in [m for m in list(sys.modules) if m.startswith("apps.")]:
        del sys.modules[mod]
    from apps.coordinator import sage_gateway, store
    sage_gateway.reset_provider_cache()
    sage_gateway.reset_circuit()
    yield store, sage_gateway
    sage_gateway.reset_provider_cache()
    sage_gateway.reset_circuit()


def _program(**kw):
    from forge_sage import ResearchProgram
    return ResearchProgram(name="p", objective="explore", **kw)


def _planner_output() -> dict:
    """A schema-valid PlannerOutput, as a local model would have to produce."""

    return {
        "statement": "Reducing plate separation increases |negative energy|.",
        "rationale": "Casimir energy density scales as separation^-4.",
        "predictions": [{"observable": "casimir_energy_density",
                         "direction": "decrease",
                         "falsification_condition": "no increase in magnitude"}],
        "observables": ["casimir_energy_density"],
        "required_validations": ["known_answer:casimir_parallel_plate"],
        "assumptions": ["ideal-conductor parallel-plate model"],
        "confidence": 0.6,
    }


def _serve(gateway, *replies):
    """Point the process-wide 'local' provider at a scripted transport."""

    requests: list[httpx.Request] = []
    script = list(replies)

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        reply = script.pop(0) if len(script) > 1 else script[0]
        if isinstance(reply, Exception):
            raise reply
        return reply

    provider = gateway.get_provider("local")
    provider._client = httpx.Client(transport=httpx.MockTransport(handler))
    return provider, requests


def _completion(payload: dict, *, usage: dict | None = None) -> httpx.Response:
    body: dict = {
        "model": "llama3.1:8b",
        "choices": [{"index": 0, "finish_reason": "stop",
                     "message": {"role": "assistant",
                                 "content": json.dumps(payload)}}],
    }
    if usage is not None:
        body["usage"] = usage
    return httpx.Response(200, json=body)


def test_local_run_is_free_but_still_charged_to_the_budget(env):
    store, gateway = env
    from forge_sage import Role
    prog = _program()
    store.save_program(prog)
    _serve(gateway, _completion(_planner_output(),
                                usage={"prompt_tokens": 1200,
                                       "completion_tokens": 340}))

    run, updated = gateway.invoke_role(prog, Role.PLANNER, {"objective": "x"})

    assert run.status.value == "succeeded"
    assert run.structured_output["statement"]
    assert run.provider == "local" and run.model == "llama3.1:8b"
    assert run.cost_usd == 0.0                       # no per-token price
    assert run.prompt_tokens == 1200 and run.completion_tokens == 340
    # ... and the tokens are still spent: budgets are governance, not billing.
    assert updated.budget.usage.model_tokens == 1540
    assert updated.budget.usage.model_cost_usd == 0.0
    stored = store.model_runs_for_program(prog.id)[0]
    assert stored["status"] == "succeeded" and stored["provider"] == "local"


def test_budget_still_exhausts_on_a_free_provider(env):
    """A zero-cost provider must not become an infinite one."""

    store, gateway = env
    from forge_sage import BudgetExceeded, Role
    from forge_sage.budgets import Budget, BudgetLimits
    prog = _program(budget=Budget(limits=BudgetLimits(model_tokens=5)))
    store.save_program(prog)
    _, requests = _serve(gateway, _completion(_planner_output()))

    with pytest.raises(BudgetExceeded):
        gateway.invoke_role(prog, Role.PLANNER, {})
    assert requests == []                            # refused before the call
    assert store.model_runs_for_program(prog.id)[0]["status"] == "rejected"


def test_degradation_is_visible_on_the_persisted_run(env):
    store, gateway = env
    from forge_sage import Role
    prog = _program()
    store.save_program(prog)
    # Refuse both constrained modes, so the call lands on the last rung.
    _serve(gateway,
           httpx.Response(400, json={"error": "response_format unsupported"}),
           httpx.Response(400, json={"error": "response_format unsupported"}),
           _completion(_planner_output(), usage={"prompt_tokens": 10,
                                                 "completion_tokens": 5}))

    run, _ = gateway.invoke_role(prog, Role.PLANNER, {})

    assert run.status.value == "succeeded"
    stored = store.model_runs_for_program(prog.id)[0]
    # Degradation is recorded as structure on the run, and provenance
    # stays a clean version string (quorum records read model_version).
    assert stored["model_version"] == "llama3.1:8b"
    assert gateway.UNCONSTRAINED_NOTE in stored["routing"]["provider_notes"]


def test_a_server_that_only_refuses_json_schema_stays_constrained(env):
    """LM Studio's actual behaviour is the reverse — it accepts only
    json_schema — but a server that rejects it must still end up on
    json_object rather than dropping straight to unconstrained."""
    store, gateway = env
    from forge_sage import Role
    prog = _program()
    store.save_program(prog)
    _serve(gateway,
           httpx.Response(400, json={"error": "json_schema unsupported"}),
           _completion(_planner_output(), usage={"prompt_tokens": 10,
                                                 "completion_tokens": 5}))

    run, _ = gateway.invoke_role(prog, Role.PLANNER, {})

    assert run.status.value == "succeeded"
    notes = store.model_runs_for_program(prog.id)[0]["routing"]["provider_notes"]
    assert gateway.UNCONSTRAINED_NOTE not in notes
    assert any("json_object" in note for note in notes)


def test_unreachable_server_exhausts_retries_as_a_timeout(env):
    store, gateway = env
    from forge_sage import Role
    prog = _program()
    store.save_program(prog)
    _, requests = _serve(gateway, httpx.ConnectError("connection refused"))

    run, _ = gateway.invoke_role(prog, Role.PLANNER, {})

    assert run.status.value == "timeout"
    assert "transient" in run.error and "is it running" in run.error
    assert len(requests) == prog.model_policy.max_retries + 1


def test_unparseable_model_output_is_a_failed_run_not_salvaged(env):
    store, gateway = env
    from forge_sage import Role
    prog = _program()
    store.save_program(prog)
    _serve(gateway, httpx.Response(200, json={
        "model": "llama3.1:8b",
        "choices": [{"index": 0, "finish_reason": "stop", "message": {
            "role": "assistant",
            "content": "Sure! Here is my plan: reduce the separation."}}]}))

    run, _ = gateway.invoke_role(prog, Role.PLANNER, {})

    assert run.status.value == "failed"
    assert "schema validation failed" in run.error
    assert run.structured_output is None
