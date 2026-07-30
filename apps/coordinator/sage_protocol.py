"""Resolving and driving a domain's experiment protocol (backlog P-4).

The run state machine used to contain matter's experimental method — mutate
a parent configuration, analyse both, compare child to parent.  That made
the governed loop matter-shaped: a plugin could contribute tools, tables and
UI and still be unable to run a research program.

Now the loop asks the domain.  This module is the seam: resolve the protocol
a plan names, and give its operations a context carrying only what they
need — a policy-checked tool caller, the reserved artifact id, the plan seed,
and the crash-safe reservation helper.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from forge_sage import Role


class NoExperimentProtocol(RuntimeError):
    """No installed plugin supplies the experiment protocol a plan needs."""


def resolve(domain: str | None, steps: list | None = None):
    """The protocol for ``domain``, or the only one installed if unnamed.

    When a plan names no domain and several protocols are installed, each is
    asked whether it recognises the steps as its own (``steps`` is passed
    only from that path).  Exactly one claimant resolves; none or several
    leaves it ambiguous, and ambiguity fails rather than guessing — running
    the wrong domain's experiment would be worse than not running one.

    Fails loudly and specifically: an operator seeing this needs to know
    whether the plugin is missing, disabled, or simply ambiguous.
    """
    from apps.plugins.registry import get_registry

    registry = get_registry()
    protocol = registry.experiment_protocol(domain)
    if protocol is not None:
        return protocol

    if domain is None and steps:
        claimants = [p for _pid, p in registry.experiment_protocols()
                     if p.claims_undomained_plan is not None
                     and p.claims_undomained_plan(steps)]
        if len(claimants) == 1:
            return claimants[0]
        if len(claimants) > 1:
            raise NoExperimentProtocol(
                "this plan names no domain and "
                + ", ".join(sorted(p.domain for p in claimants))
                + " each claim it; the plan must say which domain it "
                  "belongs to")

    available = [p.domain for _pid, p in registry.experiment_protocols()]
    if domain is None:
        raise NoExperimentProtocol(
            "this plan does not name a domain and "
            + (f"{len(available)} experiment protocols are installed "
               f"({', '.join(available)}) — the plan must say which domain "
               f"it belongs to"
               if available else
               "no experiment protocol is installed at all; install an "
               "experiment plugin (forge-experiments) to run research "
               "programs"))
    raise NoExperimentProtocol(
        f"no experiment protocol for domain {domain!r}; installed: "
        + (", ".join(available) or "none")
        + ". Is that plugin installed and active (see /api/v1/plugins)?")


def plan_domain(plan) -> str | None:
    """The domain a plan's steps belong to.

    Steps must agree: an experiment that spans domains is not something the
    platform can compare, and silently picking the first would be a lie.
    """
    domains = {step.get("domain") for step in plan.experiment_specs
               if step.get("domain")}
    if len(domains) > 1:
        raise NoExperimentProtocol(
            f"plan {plan.id} mixes domains {sorted(domains)}; one experiment "
            f"belongs to one domain")
    return domains.pop() if domains else None


@dataclass
class Context:
    """What a protocol operation is given.  See forge_sdk.protocols."""

    program: Any
    reserved_id: str
    seed: int
    _reserve: Callable[..., str]
    _call_tool: Callable[..., dict]

    def call_tool(self, tool_name: str, args: dict) -> dict:
        return self._call_tool(self.program, Role.DESIGNER, tool_name, args)

    def reserve(self, key: str, object_type: str, load, work) -> str:
        return self._reserve(self.program.id, key, object_type, load, work)


def arms_from_plan(plan) -> list:
    """The plan's steps as protocol arms, baseline first.

    ``kind`` is "baseline" or "candidate"; "mutation" is accepted as the
    pre-P-4 spelling of "candidate" so plans stored before the rename still
    execute.  A plan needs exactly one baseline and at least one candidate —
    a comparison needs something to compare against.
    """
    from forge_sdk import ExperimentArm

    arms = []
    for index, step in enumerate(plan.experiment_specs):
        kind = step.get("kind", "")
        if kind == "mutation":       # _compat_: pre-P-4 plans
            kind = "candidate"
        payload = step.get("payload")
        if not payload:
            # _compat_: pre-P-4 steps put domain fields at the top level.
            # An *empty* payload counts as absent, not as "no arguments":
            # PlanStepSpec dumps always carry payload={}, so testing for
            # None here silently dropped every legacy field.
            payload = {k: v for k, v in step.items()
                       if k not in ("kind", "domain", "payload")
                       and v not in (None, {}, [])}
        arms.append(ExperimentArm(kind=kind, index=index, payload=payload))

    baselines = [a for a in arms if a.kind == "baseline"]
    candidates = [a for a in arms if a.kind == "candidate"]
    if len(baselines) != 1:
        raise NoExperimentProtocol(
            f"a plan needs exactly one baseline arm, found {len(baselines)}")
    if not candidates:
        raise NoExperimentProtocol(
            "a plan needs at least one candidate arm to compare against its "
            "baseline")
    return baselines + candidates


def arm_step_name(arm) -> str:
    """The name one arm is filed under, in the ledger and in evidence.

    "baseline" and "mutation" keep the pre-P-4 spellings for the first two
    arms, so a plan mid-flight across the upgrade resumes onto its existing
    reservations instead of submitting again; further candidates are
    "arm2", "arm3", …
    """
    if arm.kind == "baseline":
        return "baseline"
    if arm.index == 1:
        return "mutation"
    return f"arm{arm.index}"


def arm_key(plan_id: str, arm) -> str:
    """Idempotency-ledger key for one arm's artifact.

    One shape for every arm — ``plan:<id>:analysis:<step>`` — because
    evidence verification proves ownership by rebuilding this key from the
    step name.  An arm filed under a different shape could not be proven to
    belong to its plan, which is how the third arm of a plan silently
    failed verification.
    """
    return f"plan:{plan_id}:analysis:{arm_step_name(arm)}"
