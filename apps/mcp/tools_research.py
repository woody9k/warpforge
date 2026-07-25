"""Research-orchestration MCP tools (architecture spec §13).

Two of these operations have no entry in the SAGE tool registry because they
are not agent *tools* — they are the research surface's own operations
(creating a program, stepping a run).  Rather than reimplement them, this
module calls the **same handler functions** ``apps/api/sage.py`` exposes: the
identical code object, so idempotency, policy pre-checks, and audit behaviour
cannot drift between REST and MCP.

Everything else binds to the closed registry.  ``plans.create``,
``claims.create``, ``critiques.create`` and ``run.pause`` name registry tools
this phase has not implemented; they fail loud through ``call_tool`` (with an
audit row) instead of stubbing something that pretends to work.

`run.pause` is the agent-initiated ``pause_research_program`` tool, *not* the
director's ``/api/v1/sage-admin/programs/{id}/pause`` endpoint.  Pausing is a
capability *reduction*; approving is not, and no approving action exists on
this surface at all.
"""

from __future__ import annotations

from apps.coordinator import store
from apps.mcp._core import (
    IDEMPOTENCY_PROPERTY,
    McpTool,
    McpToolError,
    Reservation,
    project,
    registry_tool,
    require_str,
    rest_handler_error,
)
from forge_sage import Role

_PROGRAM_CREATE_ARGUMENTS = {
    "name": {"type": "string", "description": "Program name."},
    "objective": {"type": "string", "description": "Research objective."},
    "description": {"type": "string", "description": "Longer description."},
    "owner": {"type": "string", "description": "Human owner."},
    "autonomy_level": {"type": "integer", "minimum": 0, "maximum": 4,
                       "description": ("Requested autonomy level L0–L4. The "
                                       "program still starts in DRAFT and only "
                                       "the human director can activate it.")},
    "max_loop_iterations": {"type": "integer", "minimum": 1,
                            "description": "Hard loop-iteration ceiling."},
    "budget_limits": {"type": "object",
                      "description": "Budget limits (tokens, cost, wall time)."},
    "allowed_metric_hashes": {"type": "array", "items": {"type": "string"},
                              "description": "Metric hashes this program may use."},
    "allowed_matter_versions": {"type": "array", "items": {"type": "string"},
                                "description": "Configuration ids this program may use."},
    "allowed_mutation_operators": {"type": "array", "items": {"type": "string"},
                                   "description": "Mutation operators this program may use."},
    "stop_conditions": {"type": "array", "items": {"type": "string"},
                        "description": "Explicit stop conditions."},
    "success_conditions": {"type": "array", "items": {"type": "string"},
                           "description": "Explicit success conditions."},
}


def _create_program(raw: dict) -> dict:
    """Create a research program through the REST handler itself."""

    from fastapi import HTTPException  # noqa: PLC0415 — service-layer dep

    from apps.api.sage import ProgramCreateRequest, create_program  # noqa: PLC0415

    key = require_str(raw, "idempotency_key")
    body = project(raw, _PROGRAM_CREATE_ARGUMENTS)
    try:
        request = ProgramCreateRequest.model_validate(body)
    except Exception as exc:  # pydantic validation — fail loud, never coerce
        raise McpToolError(f"invalid program request: {exc}") from exc
    try:
        return create_program(request, x_idempotency_key=key)
    except HTTPException as exc:
        raise rest_handler_error(exc) from exc


def _step_run(raw: dict) -> dict:
    """Advance a research run through the REST handler itself."""

    from fastapi import HTTPException  # noqa: PLC0415 — service-layer dep

    from apps.api.sage import step_run  # noqa: PLC0415

    run_id = require_str(raw, "run_id")
    try:
        return step_run(run_id)
    except HTTPException as exc:
        raise rest_handler_error(exc) from exc


RESEARCH_TOOLS: tuple[McpTool, ...] = (
    McpTool(
        name="warp_forge.research.programs.create",
        title="Create a research program",
        description=("Create a SAGE research program.  The program starts in "
                     "DRAFT: only the human research director can activate it, "
                     "and that endpoint is not on this surface."),
        properties={**_PROGRAM_CREATE_ARGUMENTS,
                    "idempotency_key": IDEMPOTENCY_PROPERTY},
        required=("name", "objective", "idempotency_key"),
        handler=_create_program,
    ),
    registry_tool(
        "warp_forge.research.hypotheses.create",
        tool_name="create_hypothesis", role=Role.PLANNER,
        title="Create a hypothesis",
        description=("Persist a falsifiable hypothesis from a planner output. "
                     "The payload is validated against the planner output "
                     "schema server-side; malformed prose is never salvaged. "
                     "Hypotheses created over MCP carry no ModelRun provenance "
                     "— the model that wrote them ran in the MCP client, "
                     "outside the SAGE gateway."),
        arguments={"planner_output": {
            "type": "object",
            "description": ("Planner output: statement, rationale, predictions, "
                            "observables, required_validations, assumptions, "
                            "confidence."),
        }},
        required=("planner_output",),
        reservation=Reservation(
            argument="hypothesis_id", object_type="hypothesis",
            result_key="hypothesis_id", loader=store.load_hypothesis),
    ),
    registry_tool(
        "warp_forge.research.plans.create",
        tool_name="create_experiment_plan", role=Role.DESIGNER,
        title="Create an experiment plan",
        description=("Create a valid experiment/matter plan.  NOT AVAILABLE in "
                     "this phase: plans are materialized by the persisted "
                     "research runtime, not by a directly callable tool, so "
                     "this call fails loud and is audited."),
        arguments={"designer_output": {"type": "object",
                                       "description": "Designer output payload."}},
    ),
    registry_tool(
        "warp_forge.research.claims.create",
        tool_name="create_claim", role=Role.ANALYST,
        title="Create an evidence-linked claim",
        description=("Create a claim whose level is enforced in code.  NOT "
                     "AVAILABLE in this phase: claims are created by the "
                     "runtime only after the coordinator re-verifies evidence, "
                     "so this call fails loud and is audited."),
        arguments={"analyst_output": {"type": "object",
                                      "description": "Analyst output payload."}},
    ),
    registry_tool(
        "warp_forge.research.critiques.create",
        tool_name="create_critique", role=Role.SKEPTIC,
        title="Record a critique or veto",
        description=("Record a critique or veto against a plan or claim.  NOT "
                     "AVAILABLE in this phase: critiques are recorded by the "
                     "runtime's skeptic step, so this call fails loud and is "
                     "audited."),
        arguments={"skeptic_output": {"type": "object",
                                      "description": "Skeptic output payload."}},
    ),
    McpTool(
        name="warp_forge.research.run.step",
        title="Advance a research run",
        description=("Advance a research run until it blocks or terminates. "
                     "Safe to repeat: every side effect inside the loop is "
                     "ledger-guarded.  Returns the state trace and what the run "
                     "is waiting for (including the human gates, which must be "
                     "cleared by the director elsewhere)."),
        properties={"run_id": {"type": "string", "description": "Research run id."}},
        required=("run_id",),
        handler=_step_run,
    ),
    registry_tool(
        "warp_forge.research.run.pause",
        tool_name="pause_research_program", role=Role.MANAGER,
        title="Pause the research program",
        description=("Agent-initiated pause: the program takes on no new work. "
                     "NOT AVAILABLE in this phase, so this call fails loud and "
                     "is audited.  This is not the director's admin pause, "
                     "which is not reachable from MCP."),
        arguments={"reason": {"type": "string", "description": "Why pause."}},
    ),
)
