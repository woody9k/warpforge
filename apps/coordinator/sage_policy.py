"""SAGE policy engine — every agent action passes through here, outside the model.

This is the single authorization choke point for SAGE tool calls (engineering
prompt §5).  A model never decides what it may do; the coordinator evaluates
the program's policy and either allows the call, denies it, or requires human
approval.  Every denial is auditable: callers persist the returned decision as
a DecisionRecord and a tool-call audit row.

Rules enforced here:

* The tool must exist in the closed server-side registry, and the calling role
  must be on its allowlist.  Prompt content can never add a tool.
* Program status gates: no writes on paused/exhausted programs; nothing at all
  on terminal (completed/cancelled/quarantined) programs.
* Autonomy level gates: submission-class tools require Level 1+; Level 0 is
  advisory (inspect and propose only).
* Risk gates: R4/R5 always require a human; other classes per program policy.
* Loop cap: the program's max_loop_iterations is a hard ceiling.

Approval itself is *not* granted here — ``requires_approval`` means the action
must stop and wait for a human decision recorded through the admin surface.
A model identity has no path to that surface (acceptance plan §14).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from forge_sage import (
    ResearchProgram,
    RiskClass,
    Role,
    ToolNotPermitted,
    ToolSpec,
    get_tool,
    level_permits_submission,
    requires_human_approval,
)
from forge_sage.states import ProgramStatus
from forge_sage.tools import ToolKind

#: Tools that act on the platform (submit work / create derived configurations)
#: — gated on autonomy Level 1+.  Level 0 proposes only.
SUBMISSION_TOOLS = frozenset({
    "submit_geometry_experiment",
    "submit_matter_analysis",
    "mutate_matter_configuration",
    "request_independent_verification",
})

#: Program statuses in which read tools may run.
_READABLE = frozenset({
    ProgramStatus.DRAFT, ProgramStatus.AWAITING_APPROVAL, ProgramStatus.ACTIVE,
    ProgramStatus.PAUSED, ProgramStatus.BUDGET_EXHAUSTED,
})

#: Program statuses in which *proposal* write tools may run.  Draft is included
#: because Level-0 advisory proposals (hypotheses, critiques) are legitimate
#: before a program is activated.
_WRITABLE = frozenset({ProgramStatus.DRAFT, ProgramStatus.ACTIVE})

#: Program statuses in which *submission* tools may run — ACTIVE only.
#:
#: A program's ``autonomy_level`` is declared by whoever created it, so on its
#: own it is a self-assertion, not a governance control.  Requiring ACTIVE
#: means a director must explicitly activate the program (admin surface)
#: before anything it declares about itself can touch the platform: a caller
#: can self-grant Level 1, but not the activation that makes Level 1 mean
#: anything.  Draft-stage programs keep proposing (above) and reading.
_SUBMITTABLE = frozenset({ProgramStatus.ACTIVE})


class PolicyDenied(RuntimeError):
    """Raised by callers when a denied action must abort loudly."""

    def __init__(self, decision: "PolicyDecision") -> None:
        super().__init__(decision.reason)
        self.decision = decision


@dataclass(frozen=True)
class PolicyDecision:
    """The auditable outcome of one authorization check."""

    allowed: bool
    requires_approval: bool
    reason: str
    tool_name: str
    role: str
    risk: int
    checks: dict[str, str] = field(default_factory=dict)

    def to_payload(self) -> dict:
        return {
            "allowed": self.allowed,
            "requires_approval": self.requires_approval,
            "reason": self.reason,
            "tool": self.tool_name,
            "role": self.role,
            "risk": self.risk,
            "checks": dict(self.checks),
        }


def _deny(spec_name: str, role: Role, risk: int, reason: str,
          checks: dict[str, str]) -> PolicyDecision:
    checks["result"] = "denied"
    return PolicyDecision(allowed=False, requires_approval=False, reason=reason,
                          tool_name=spec_name, role=role.value, risk=risk,
                          checks=checks)


def authorize(program: ResearchProgram, role: Role, tool_name: str) -> PolicyDecision:
    """Evaluate whether ``role`` may call ``tool_name`` under ``program``'s policy.

    Never raises for a policy outcome — it returns an explicit decision either
    way so the caller can audit denials.  (Only truly malformed input, e.g. a
    non-Role, would raise.)
    """

    checks: dict[str, str] = {}

    # 0. Plugin-contributed ToolSpecs sync into the registry when the
    # process-wide plugin registry is built; every policy decision must see
    # a current registry no matter which entry path got here first.
    from apps.plugins.registry import get_registry
    get_registry()

    # 1. Closed registry + role allowlist (server-side; prompt text is inert).
    try:
        spec: ToolSpec = get_tool(tool_name)
    except ToolNotPermitted:
        return _deny(tool_name, role, -1,
                     f"unknown tool {tool_name!r} — not in the registry",
                     {"registry": "unknown tool"})
    checks["registry"] = "known tool"
    if role not in spec.allowed_roles:
        return _deny(tool_name, role, int(spec.risk),
                     f"role {role.value!r} is not allowlisted for {tool_name!r}",
                     checks | {"role_allowlist": "denied"})
    checks["role_allowlist"] = "allowed"

    # 2. Program status gates.
    status = program.status
    if spec.kind == ToolKind.READ:
        if status not in _READABLE:
            return _deny(tool_name, role, int(spec.risk),
                         f"program status {status.value!r} does not permit reads",
                         checks | {"program_status": status.value})
    elif tool_name in SUBMISSION_TOOLS:
        # Submission needs an activated program: a self-declared autonomy level
        # must not be able to touch the platform without a director's
        # activation (see _SUBMITTABLE).
        if status not in _SUBMITTABLE:
            return _deny(tool_name, role, int(spec.risk),
                         f"program status {status.value!r} does not permit "
                         f"submission — a director must activate the program "
                         f"first",
                         checks | {"program_status": status.value})
    else:
        if status not in _WRITABLE:
            return _deny(tool_name, role, int(spec.risk),
                         f"program status {status.value!r} does not permit writes",
                         checks | {"program_status": status.value})
    checks["program_status"] = status.value

    # 3. Autonomy level: submission requires Level 1+.
    if tool_name in SUBMISSION_TOOLS and not level_permits_submission(program.policy.level):
        return _deny(tool_name, role, int(spec.risk),
                     f"autonomy level {int(program.policy.level)} (advisory) "
                     f"cannot submit work",
                     checks | {"autonomy_level": str(int(program.policy.level))})
    checks["autonomy_level"] = str(int(program.policy.level))

    # 4. Loop cap is a hard ceiling.
    limit = program.policy.max_loop_iterations
    if program.budget.usage.loop_iterations >= limit > 0 and spec.kind == ToolKind.WRITE:
        return _deny(tool_name, role, int(spec.risk),
                     f"loop-iteration cap reached ({limit})",
                     checks | {"loop_cap": "reached"})
    checks["loop_cap"] = "ok"

    # 5. Risk class: R4/R5 always human; others per policy.
    needs_human = requires_human_approval(program.policy, RiskClass(spec.risk))
    checks["risk"] = f"R{int(spec.risk)}" + (" -> approval" if needs_human else "")
    checks["result"] = "approval_required" if needs_human else "allowed"

    return PolicyDecision(
        allowed=True, requires_approval=needs_human,
        reason="approval required by risk policy" if needs_human else "allowed",
        tool_name=tool_name, role=role.value, risk=int(spec.risk), checks=checks)
