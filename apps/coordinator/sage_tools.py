"""SAGE typed tool layer — the only way an agent role touches the platform.

``call_tool`` is the single dispatch choke point: every call — allowed or
denied — is policy-checked by ``sage_policy.authorize`` and recorded as an
append-only audit row (spec §6).  Implementations are thin adapters over the
same stores and services the human-facing API uses; there is no capability
here that the registry in ``forge_sage.tools`` does not declare, and the
dispatch table below refuses names outside that registry by construction.

Read tools return JSON-safe dicts of *references and validated records* — the
model sees record IDs and validated content, never filesystem paths it can
roam or secrets.  Write tools accept caller-reserved ids so the runtime's
ledger can be written *before* the side effect and crashed submissions
complete idempotently.

Platform-split (Phase 2): this module keeps the dispatch choke point and the
*core* tools (the governed loop + fleet inspection).  Domain tools live with
their plugins — ``sage_tools_geometry`` / ``sage_tools_matter`` — and reach
dispatch only through the plugin registry
(``apps/plugins/registry.get_registry``), which also syncs their specs into
the server-side allowlist before any policy decision.  A plugin can add
tools; it cannot shadow a core tool, replace another plugin's tool, or touch
policy, budgets, or audit.
"""

from __future__ import annotations

import re

from pydantic import ValidationError

from apps.coordinator import store
from apps.coordinator.sage_policy import PolicyDenied, authorize
from forge_sage import Hypothesis, ResearchProgram, Role
from forge_sage.schemas import PlannerOutput


class ToolExecutionError(RuntimeError):
    """A permitted tool failed while executing (bad reference, missing data)."""


#: Entity ids are uuid4 hex (see forge_domain.new_id); accept only that shape.
#: This is the first line of defense against path traversal via id arguments —
#: the same bug class the fabric artifact endpoints hit (CLAUDE.md §7).
_SAFE_ID = re.compile(r"^[a-f0-9]{32}$")


def _safe_id(value: object) -> str:
    """Return ``value`` as a validated entity id or fail loud."""

    text = str(value)
    if not _SAFE_ID.fullmatch(text):
        raise ToolExecutionError(f"invalid id {text!r}")
    return text


# ------------------------------------------------------------------ read impls

def _list_worker_capabilities(program, args):
    return {"capabilities_by_host": store.all_capabilities()}


def _get_worker_fleet_summary(program, args):
    hosts = store.list_worker_hosts()
    by_state: dict[str, int] = {}
    for h in hosts:
        by_state[h.get("state", "unknown")] = by_state.get(h.get("state", "unknown"), 0) + 1
    return {"host_count": len(hosts), "hosts_by_state": by_state}


def bundle_manifest(experiment_id: object) -> dict:
    """_compat_: moved to ``sage_tools_geometry`` (platform-split Phase 2).
    Lazy so the geometry module's import of this one stays acyclic; remove
    with the other shims in Phase 5."""

    from apps.coordinator.sage_tools_geometry import bundle_manifest as _bm
    return _bm(experiment_id)


def _list_prior_hypotheses(program, args):
    return {"hypotheses": store.hypotheses_for_program(program.id)}


def _search_research_memory(program, args):
    return {"matches": store.search_sage_memory(
        program.id, str(args["query"]), limit=int(args.get("limit", 20)))}


def _get_budget(program, args):
    return program.budget.model_dump(mode="json")


def _get_policy(program, args):
    return {"autonomy": program.policy.model_dump(mode="json"),
            "model_policy": program.model_policy.model_dump(mode="json")}


# ----------------------------------------------------------------- write impls

def _create_hypothesis(program, args):
    """Materialize a schema-valid PlannerOutput as a persisted Hypothesis.

    ``hypothesis_id``, when given, is an id the caller reserved in the
    idempotency ledger *before* invoking the model — creating under the
    reserved id is what makes crash recovery and duplicate submission
    converge on exactly one hypothesis.
    """
    try:
        output = PlannerOutput.model_validate(args["planner_output"])
    except ValidationError as exc:
        # A schema failure is a tool error, not an unhandled crash: it must
        # fail loud *and* leave an audit row like every other tool outcome.
        raise ToolExecutionError(f"planner_output failed schema validation: {exc}") from exc
    id_kwargs = (
        {"id": _safe_id(args["hypothesis_id"])} if args.get("hypothesis_id") else {}
    )
    hyp = Hypothesis(
        **id_kwargs,
        program_id=program.id,
        statement=output.statement,
        rationale=output.rationale,
        predictions=[f"{p.observable}: {p.direction}" for p in output.predictions],
        falsification_conditions=[p.falsification_condition
                                  for p in output.predictions],
        observables=output.observables,
        required_validations=output.required_validations,
        assumptions=output.assumptions,
        confidence=output.confidence,
        creator_model_run_id=args.get("model_run_id"),
    )
    store.save_hypothesis(hyp)
    return {"hypothesis_id": hyp.id}


#: Core tool implementations — the governed loop and fleet inspection.
#: Domain tools (metric library, experiments, matter) are contributed by
#: their plugins and resolved through the plugin registry at call time.
_CORE_IMPLS = {
    "list_worker_capabilities": _list_worker_capabilities,
    "get_worker_fleet_summary": _get_worker_fleet_summary,
    "list_prior_hypotheses": _list_prior_hypotheses,
    "search_research_memory": _search_research_memory,
    "get_budget": _get_budget,
    "get_policy": _get_policy,
    "create_hypothesis": _create_hypothesis,
}


def _plugin_tool_handlers() -> dict:
    """Handlers contributed by active plugins.

    Building the process-wide registry also syncs plugin ToolSpecs into
    ``forge_sage.tools.TOOL_REGISTRY`` — so this must run before
    ``authorize`` or a plugin tool would look unknown to policy.
    """

    from apps.plugins.registry import get_registry
    return get_registry().sage_tool_handlers()


def call_tool(program: ResearchProgram, role: Role, tool_name: str,
              args: dict | None = None, *, model_run_id: str | None = None,
              idempotency_key: str | None = None) -> dict:
    """Authorize, audit, and execute one tool call.

    Denied calls are recorded and raise :class:`PolicyDenied`; a tool the
    policy allows but this phase has not implemented fails loud rather than
    pretending.  Every path leaves an audit row.
    """

    args = args or {}
    plugin_impls = _plugin_tool_handlers()  # syncs plugin specs before policy
    decision = authorize(program, role, tool_name)
    audit_payload = {
        "policy": decision.to_payload(),
        "args_keys": sorted(args),
        "idempotency_key": idempotency_key,
    }

    if not decision.allowed or decision.requires_approval:
        # Distinct audit outcomes: a hard denial is not the same thing as an
        # action parked for human approval (S-3 consumes this distinction).
        audit_payload["outcome"] = (
            "awaiting_approval" if decision.allowed and decision.requires_approval
            else "denied")
        store.save_tool_call(
            program_id=program.id, role=role.value, tool_name=tool_name,
            allowed=False, model_run_id=model_run_id, payload=audit_payload)
        raise PolicyDenied(decision)

    impl = _CORE_IMPLS.get(tool_name) or plugin_impls.get(tool_name)
    if impl is None:
        # In the registry but not yet wired (later phase) — honest failure.
        audit_payload["outcome"] = "unavailable"
        audit_payload["error"] = "tool not implemented in this phase"
        store.save_tool_call(
            program_id=program.id, role=role.value, tool_name=tool_name,
            allowed=False, model_run_id=model_run_id, payload=audit_payload)
        raise ToolExecutionError(
            f"tool {tool_name!r} is not available in this phase (backlog S-3/S-4)")

    try:
        result = impl(program, args)
    except ToolExecutionError as exc:
        audit_payload["outcome"] = "error"
        audit_payload["error"] = str(exc)
        store.save_tool_call(
            program_id=program.id, role=role.value, tool_name=tool_name,
            allowed=True, model_run_id=model_run_id, payload=audit_payload)
        raise

    audit_payload["outcome"] = "ok"
    audit_payload["output_keys"] = sorted(result) if isinstance(result, dict) else []
    store.save_tool_call(
        program_id=program.id, role=role.value, tool_name=tool_name,
        allowed=True, model_run_id=model_run_id, payload=audit_payload)
    return result
