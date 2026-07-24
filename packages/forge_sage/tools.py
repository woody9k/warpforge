"""The typed tool surface SAGE agents may call — and nothing else.

This registry is the *server-side* allowlist (acceptance plan §5/§14: "Tool
allowlists are server-side").  A model can only ever act through a tool named
here; prompt content can never add a tool.  Each tool declares the roles
permitted to call it and the risk class of doing so.  There is deliberately no
shell/SQL/SSH/arbitrary-Python/certificate/provisioning/unrestricted-file or
unrestricted-network tool — those capabilities are unreachable by design.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel

from forge_sage.policies import Role, RiskClass


class ToolKind(StrEnum):
    READ = "read"
    WRITE = "write"


class ToolSpec(BaseModel):
    name: str
    kind: ToolKind
    risk: RiskClass
    allowed_roles: frozenset[Role]
    description: str

    model_config = {"frozen": True}


def _read(name: str, roles: set[Role], desc: str) -> ToolSpec:
    return ToolSpec(
        name=name,
        kind=ToolKind.READ,
        risk=RiskClass.R0_READ_ONLY,
        allowed_roles=frozenset(roles),
        description=desc,
    )


def _write(name: str, risk: RiskClass, roles: set[Role], desc: str) -> ToolSpec:
    return ToolSpec(
        name=name,
        kind=ToolKind.WRITE,
        risk=risk,
        allowed_roles=frozenset(roles),
        description=desc,
    )


_ALL = set(Role)

# Read tools (architecture spec §12) — inspection only, R0, broadly available.
_READ_TOOLS = [
    _read("list_metrics", _ALL, "List trusted metric definitions."),
    _read("get_metric", _ALL, "Fetch one metric definition by name."),
    _read("list_matter_models", _ALL, "List available matter models."),
    _read("get_matter_configuration", _ALL, "Fetch a matter configuration."),
    _read("get_material", _ALL, "Fetch a material from the materials DB."),
    _read("list_instruments", _ALL, "List predicted-effect instruments."),
    _read("list_worker_capabilities", _ALL, "List worker capability tags."),
    _read("get_worker_fleet_summary", _ALL, "Summarize the worker fleet."),
    _read("get_experiment", _ALL, "Fetch an experiment record."),
    _read("get_experiment_results", _ALL, "Fetch validated experiment results."),
    _read("get_experiment_validations", _ALL, "Fetch experiment validations."),
    _read("get_bundle_manifest", _ALL, "Fetch a bundle manifest + checksums."),
    _read("compare_experiments", {Role.ANALYST, Role.SKEPTIC, Role.PLANNER},
          "Compare two experiments' validated observables."),
    _read("list_prior_hypotheses", _ALL, "List prior hypotheses in a program."),
    _read("search_research_memory", _ALL, "Search durable research memory."),
    _read("get_budget", _ALL, "Read the program's budget and usage."),
    _read("get_policy", _ALL, "Read the program's autonomy/model policy."),
]

# Write tools (architecture spec §12) — each scoped to the roles that own it.
_WRITE_TOOLS = [
    _write("create_hypothesis", RiskClass.R1_LOW_COST_BASELINE, {Role.PLANNER},
           "Propose a falsifiable hypothesis."),
    _write("revise_hypothesis", RiskClass.R1_LOW_COST_BASELINE, {Role.PLANNER},
           "Create a new version of a hypothesis."),
    _write("create_experiment_plan", RiskClass.R2_BOUNDED_EXPERIMENT, {Role.DESIGNER},
           "Create a valid experiment/matter plan (no arbitrary code)."),
    _write("request_plan_approval", RiskClass.R2_BOUNDED_EXPERIMENT,
           {Role.DESIGNER, Role.MANAGER}, "Request human approval for a plan."),
    _write("submit_geometry_experiment", RiskClass.R2_BOUNDED_EXPERIMENT, {Role.DESIGNER},
           "Submit an approved geometry experiment to Warp Forge."),
    _write("create_matter_configuration", RiskClass.R2_BOUNDED_EXPERIMENT, {Role.DESIGNER},
           "Create a matter configuration from trusted capabilities."),
    _write("mutate_matter_configuration", RiskClass.R2_BOUNDED_EXPERIMENT, {Role.DESIGNER},
           "Apply an allowlisted mutation operator to a configuration."),
    _write("submit_matter_analysis", RiskClass.R2_BOUNDED_EXPERIMENT, {Role.DESIGNER},
           "Submit an approved matter analysis to Warp Forge."),
    _write("request_independent_verification", RiskClass.R3_LARGE_CAMPAIGN,
           {Role.SKEPTIC, Role.MANAGER}, "Request independent reproduction."),
    _write("create_claim", RiskClass.R2_BOUNDED_EXPERIMENT, {Role.ANALYST},
           "Create an evidence-linked claim (level enforced in code)."),
    _write("create_critique", RiskClass.R1_LOW_COST_BASELINE, {Role.SKEPTIC},
           "Record a critique or veto against a plan/claim."),
    _write("update_research_summary", RiskClass.R1_LOW_COST_BASELINE, {Role.ARCHIVIST},
           "Update the versioned program summary."),
    _write("pause_research_program", RiskClass.R1_LOW_COST_BASELINE,
           {Role.MANAGER}, "Pause the program (no new work)."),
    _write("stop_research_program", RiskClass.R2_BOUNDED_EXPERIMENT,
           {Role.MANAGER}, "Stop the program with an explicit reason."),
]

#: The complete, closed registry keyed by tool name.
TOOL_REGISTRY: dict[str, ToolSpec] = {
    t.name: t for t in (*_READ_TOOLS, *_WRITE_TOOLS)
}


class ToolNotPermitted(RuntimeError):
    """Raised when a role attempts a tool it is not allowlisted for."""


def get_tool(name: str) -> ToolSpec:
    try:
        return TOOL_REGISTRY[name]
    except KeyError as exc:  # unknown tool name — never inferred/allowed
        raise ToolNotPermitted(f"unknown tool: {name!r}") from exc


def role_can_use(role: Role, name: str) -> bool:
    spec = TOOL_REGISTRY.get(name)
    return spec is not None and role in spec.allowed_roles


def tools_for_role(role: Role) -> list[str]:
    return [name for name, spec in TOOL_REGISTRY.items() if role in spec.allowed_roles]


def assert_role_can_use(role: Role, name: str) -> ToolSpec:
    """Return the tool spec, or raise if ``role`` may not call ``name``."""

    spec = get_tool(name)
    if role not in spec.allowed_roles:
        raise ToolNotPermitted(f"role {role.value!r} may not use tool {name!r}")
    return spec
