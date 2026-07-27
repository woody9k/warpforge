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


def read_tool(name: str, roles: set[Role], desc: str) -> ToolSpec:
    return ToolSpec(
        name=name,
        kind=ToolKind.READ,
        risk=RiskClass.R0_READ_ONLY,
        allowed_roles=frozenset(roles),
        description=desc,
    )


def write_tool(name: str, risk: RiskClass, roles: set[Role], desc: str) -> ToolSpec:
    return ToolSpec(
        name=name,
        kind=ToolKind.WRITE,
        risk=risk,
        allowed_roles=frozenset(roles),
        description=desc,
    )


# _compat_ aliases (platform-split Phase 2): the factories went public so
# plugin tool modules can build specs.  Remove in Phase 5.
_read = read_tool
_write = write_tool

_ALL = set(Role)

# Core read tools (architecture spec §12) — platform-neutral inspection only.
# Domain read tools (metric library, matter models, experiment records) are
# contributed by their plugins and synced via register_plugin_tool below.
_READ_TOOLS = [
    read_tool("list_worker_capabilities", _ALL, "List worker capability tags."),
    read_tool("get_worker_fleet_summary", _ALL, "Summarize the worker fleet."),
    read_tool("list_prior_hypotheses", _ALL, "List prior hypotheses in a program."),
    read_tool("search_research_memory", _ALL, "Search durable research memory."),
    read_tool("get_budget", _ALL, "Read the program's budget and usage."),
    read_tool("get_policy", _ALL, "Read the program's autonomy/model policy."),
]

# Core write tools — the governed research loop itself, no domain vocabulary.
_WRITE_TOOLS = [
    write_tool("create_hypothesis", RiskClass.R1_LOW_COST_BASELINE, {Role.PLANNER},
               "Propose a falsifiable hypothesis."),
    write_tool("revise_hypothesis", RiskClass.R1_LOW_COST_BASELINE, {Role.PLANNER},
               "Create a new version of a hypothesis."),
    write_tool("create_experiment_plan", RiskClass.R2_BOUNDED_EXPERIMENT, {Role.DESIGNER},
               "Create a valid experiment/matter plan (no arbitrary code)."),
    write_tool("request_plan_approval", RiskClass.R2_BOUNDED_EXPERIMENT,
               {Role.DESIGNER, Role.MANAGER}, "Request human approval for a plan."),
    write_tool("request_independent_verification", RiskClass.R3_LARGE_CAMPAIGN,
               {Role.SKEPTIC, Role.MANAGER}, "Request independent reproduction."),
    write_tool("create_claim", RiskClass.R2_BOUNDED_EXPERIMENT, {Role.ANALYST},
               "Create an evidence-linked claim (level enforced in code)."),
    write_tool("create_critique", RiskClass.R1_LOW_COST_BASELINE, {Role.SKEPTIC},
               "Record a critique or veto against a plan/claim."),
    write_tool("update_research_summary", RiskClass.R1_LOW_COST_BASELINE, {Role.ARCHIVIST},
               "Update the versioned program summary."),
    write_tool("pause_research_program", RiskClass.R1_LOW_COST_BASELINE,
               {Role.MANAGER}, "Pause the program (no new work)."),
    write_tool("stop_research_program", RiskClass.R2_BOUNDED_EXPERIMENT,
               {Role.MANAGER}, "Stop the program with an explicit reason."),
]

#: The immutable core: platform tools that exist regardless of plugins.
#: A plugin can never redefine one of these names (enforced below).
CORE_TOOLS: dict[str, ToolSpec] = {
    t.name: t for t in (*_READ_TOOLS, *_WRITE_TOOLS)
}

#: The complete, closed registry keyed by tool name: core tools plus the
#: plugin-contributed tools currently synced.  Still the server-side
#: allowlist — a model can only ever act through a name present here, and
#: prompt content can never add one.  Plugins extend it only through
#: ``register_plugin_tool`` (collision-rejecting, core-protected); the
#: sync layer in ``apps/plugins/registry.py`` is its single writer.
TOOL_REGISTRY: dict[str, ToolSpec] = dict(CORE_TOOLS)


class ToolRegistrationError(ValueError):
    """A plugin tried to register a tool the policy layer must refuse."""


def register_plugin_tool(spec: ToolSpec) -> None:
    """Add a plugin-contributed tool to the live registry.

    Refuses to shadow a core tool under any circumstances, and refuses a
    name already contributed with a *different* spec.  Re-registering an
    identical spec is a no-op so process-wide re-syncs stay idempotent.
    """

    if not isinstance(spec, ToolSpec):
        raise ToolRegistrationError(
            f"plugin tool must be a ToolSpec, got {type(spec).__name__}")
    if spec.name in CORE_TOOLS:
        raise ToolRegistrationError(
            f"plugin tool {spec.name!r} may not shadow a core SAGE tool")
    existing = TOOL_REGISTRY.get(spec.name)
    if existing is not None and existing != spec:
        raise ToolRegistrationError(
            f"plugin tool {spec.name!r} is already registered with a "
            f"different spec")
    TOOL_REGISTRY[spec.name] = spec


def clear_plugin_tools() -> None:
    """Reset the registry to core tools only (used before a re-sync)."""

    TOOL_REGISTRY.clear()
    TOOL_REGISTRY.update(CORE_TOOLS)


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
