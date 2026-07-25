"""Model routing tiers and the quorum combination rule (spec §11).

Spec §11 assigns each agent role to a model tier — *local* for monitoring,
structured summaries, retry classification and routine archivist work;
*frontier* for hypothesis generation, novel design, anomaly interpretation,
skeptic review and strategy revision; and a *multi-model quorum* for the
consequential calls (major anomaly, high-level promotion, conflicting results,
scope expansion).  It closes with one sentence that shapes everything here:
**"Persist every routing decision."**

This module is pure.  It knows nothing about providers, SDKs, HTTP, or the
store: it decides *which tier a role belongs to* and *whether N independent
answers agree*, and it produces the records that the gateway persists.  No
provider type may cross into this package.

Two design commitments are worth stating plainly, because they are the whole
point of having a quorum at all.

**The combination rule is code, never a model.**  Asking a model to adjudicate
its own quorum reintroduces exactly the single point of failure the quorum
exists to remove — a model that is confidently wrong will also confidently
report that the panel agrees with it.  So agreement is decided by
:func:`combine_quorum`, an ordinary function over projected fields.

**Agreement is unanimity on a decision projection.**  Exact equality over whole
structured outputs is useless: two models will phrase a ``rationale`` or a
``summary`` differently every time, so byte equality would report permanent
disagreement.  Instead each role declares a *decision projection* — the small
canonical tuple of fields that actually carry the decision (the skeptic's
verdict and worst severity; the manager's action; the planner's predicted
directions per observable; whether the analyst reports an anomaly).  Free text
is deliberately excluded from the comparison but is preserved in full on each
participant's own ModelRun.  Two participants agree iff their *projections* are
identical after normalisation.

Unanimity, not majority, is required — see :data:`QUORUM_RULE_ID`.  A quorum is
only invoked for high-consequence decisions, and in that regime a 2-of-3 split
means one independent reviewer dissented on a call that matters.  Voting that
dissent away would be exactly the "silent relaxation" the platform forbids
elsewhere, and majority agreement between models drawn from the same training
distribution is a weak epistemic signal that manufactures false confidence.  So
divergence is a *first-class recorded outcome* (:attr:`QuorumOutcome.DIVIDED`)
that escalates to a human, and no winner is invented.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from forge_domain.entities import content_hash
from forge_sage.policies import ModelPolicy, Role

#: Identifier of the combination rule, recorded on every quorum report so a
#: stored outcome states which rule produced it (a future rule gets a new id
#: rather than silently changing the meaning of old records).
QUORUM_RULE_ID = "unanimous-decision-projection/1"

#: A quorum of one is not a quorum; two is the minimum that can disagree.
MIN_QUORUM_SIZE = 2


class RoutingError(ValueError):
    """A routing policy that cannot be honoured.

    Always raised, never repaired: an ambiguous or absent tier assignment is a
    configuration error, and guessing a tier would silently spend a different
    model's budget than the operator authorised.
    """


class RoutingTier(StrEnum):
    """Which model tier serves a role (spec §11)."""

    LOCAL = "local"
    FRONTIER = "frontier"
    QUORUM = "quorum"


class QuorumOutcome(StrEnum):
    """The terminal outcome of a quorum invocation.

    ``INCOMPLETE`` exists so that a quorum can never quietly shrink: if a
    participant fails, the combination is *not* attempted over the survivors,
    because "3 models agreed" and "the 2 models that answered agreed" are
    different claims and only one of them was authorised.
    """

    CONSENSUS = "consensus"    # every participant answered; projections identical
    DIVIDED = "divided"        # every participant answered; projections differ
    INCOMPLETE = "incomplete"  # a participant did not produce a usable answer


# ------------------------------------------------------------- tier assignment

def tier_for_role(policy: ModelPolicy, role: Role) -> RoutingTier:
    """Resolve the routing tier for ``role`` under ``policy``.

    ``quorum_roles`` is the strongest assignment, so a role listed there must
    not also appear in ``local_roles`` or ``frontier_roles``: the operator is
    made to *move* the role rather than leave two readings of the same config.
    A role assigned to no tier is equally an error — there is no default tier,
    because a wrong default silently picks who answers.
    """

    in_quorum = role in policy.quorum_roles
    in_local = role in policy.local_roles
    in_frontier = role in policy.frontier_roles

    if in_quorum and (in_local or in_frontier):
        also = "local_roles" if in_local else "frontier_roles"
        raise RoutingError(
            f"role {role.value!r} is in ModelPolicy.quorum_roles and also in "
            f"{also}; remove it from {also} — a quorum role is served by the "
            "quorum, not by a single tier")
    if in_quorum:
        return RoutingTier.QUORUM
    if in_local and in_frontier:
        raise RoutingError(
            f"role {role.value!r} is in both ModelPolicy.local_roles and "
            "frontier_roles; a role belongs to exactly one tier")
    if in_local:
        return RoutingTier.LOCAL
    if in_frontier:
        return RoutingTier.FRONTIER
    raise RoutingError(
        f"role {role.value!r} is not assigned to any routing tier; add it to "
        "exactly one of ModelPolicy.local_roles, frontier_roles, or "
        "quorum_roles (spec §11)")


def routing_reason(policy: ModelPolicy, role: Role, tier: RoutingTier) -> str:
    """Human-readable *why* this role was routed to this tier.

    Persisted verbatim on the ModelRun so an auditor reading a single record
    can see the rule that selected the model, not merely its name.
    """

    field = {
        RoutingTier.LOCAL: "local_roles",
        RoutingTier.FRONTIER: "frontier_roles",
        RoutingTier.QUORUM: "quorum_roles",
    }[tier]
    return (f"role {role.value!r} is listed in ModelPolicy.{field}; "
            f"routed to the {tier.value} tier (spec §11)")


# -------------------------------------------------------- decision projections
#
# Each projection reduces a role's structured output to the fields that carry
# the decision, canonicalised so that cosmetic differences (case, whitespace,
# ordering, float formatting) do not read as disagreement while substantive
# differences always do.

def _token(value: Any) -> str:
    """Canonicalise a categorical value / identifier for comparison."""

    return str(value or "").strip().casefold()


def _number(value: Any) -> str:
    """Canonicalise a float to 12 significant digits.

    Twelve digits is far beyond any physically meaningful difference in a plan
    parameter while absorbing the last-bit noise of independent serialisation.
    Non-finite values are kept as their literal spelling: a NaN parameter must
    never compare equal to anything, including another NaN.
    """

    try:
        number = float(value)
    except (TypeError, ValueError):
        return _token(value)
    if number != number or number in (float("inf"), float("-inf")):
        return repr(number)
    return format(number, ".12g")


def _sorted(items: list[Any]) -> list[Any]:
    """Order-insensitive canonical ordering for a list of JSON values."""

    return sorted(items, key=lambda item: json.dumps(item, sort_keys=True))


#: Skeptic severities, weakest first — the worst finding is what gates.
_SEVERITY_ORDER = ("none", "minor", "major", "veto")


def _project_planner(output: dict) -> dict:
    """Planner: *which observable moves which way*, plus what must be checked.

    ``statement``/``rationale``/``assumptions`` are prose and excluded;
    ``confidence`` is excluded because two models are never numerically equal
    on it and a bucketed comparison would be an arbitrary threshold posing as
    agreement.  Both are preserved on the participants' own runs.
    """

    return {
        "predictions": _sorted([
            [_token(p.get("observable")), _token(p.get("direction"))]
            for p in output.get("predictions") or []
        ]),
        "observables": _sorted(list({_token(o) for o in output.get("observables") or []})),
        "required_validations": _sorted(
            list({_token(v) for v in output.get("required_validations") or []})),
    }


def _project_designer(output: dict) -> dict:
    """Designer: the executable substance of the plan, not its prose."""

    steps = [{
        "kind": _token(step.get("kind")),
        "metric_hash": _token(step.get("metric_hash")),
        "configuration_id": _token(step.get("configuration_id")),
        "matter_version": _token(step.get("matter_version")),
        "mutation_operator": _token(step.get("mutation_operator")),
        "mutation_target": _token(step.get("mutation_target")),
        "parameters": _sorted([[_token(k), _number(v)] for k, v
                               in (step.get("parameters") or {}).items()]),
    } for step in output.get("steps") or []]
    return {
        "steps": _sorted(steps),
        "baselines": _sorted(list({_token(b) for b in output.get("baselines") or []})),
        "validations": _sorted(list({_token(v) for v in output.get("validations") or []})),
    }


def _project_analyst(output: dict) -> dict:
    """Analyst: whether an anomaly is reported, and the per-observable verdict.

    Anomaly presence is precisely one of the §11 quorum triggers, so it is the
    decision this projection compares.  ``interpretations`` are prose.
    """

    return {
        "anomaly_reported": bool(output.get("anomalies")),
        "anomalies": _sorted(list({_token(a) for a in output.get("anomalies") or []})),
        "comparisons": _sorted([
            [_token(c.get("observable")),
             "within_tolerance" if c.get("within_tolerance") else "outside_tolerance"]
            for c in output.get("comparisons") or []
        ]),
    }


def _project_skeptic(output: dict) -> dict:
    """Skeptic: the verdict is the authority, plus the worst severity raised."""

    severities = [_token(f.get("severity")) for f in output.get("findings") or []]
    worst = "none"
    for severity in severities:
        if severity in _SEVERITY_ORDER and \
                _SEVERITY_ORDER.index(severity) > _SEVERITY_ORDER.index(worst):
            worst = severity
    return {
        "verdict": _token(output.get("verdict")),
        "max_severity": worst,
        "categories": _sorted(
            list({_token(f.get("category")) for f in output.get("findings") or []})),
    }


def _project_manager(output: dict) -> dict:
    """Manager: the closed-vocabulary action; ``reason`` is prose."""

    return {
        "action": _token(output.get("action")),
        "reallocations": _sorted(
            list({_token(r) for r in output.get("reallocations") or []})),
    }


#: Role value → decision projection.  A role absent here **cannot** be a quorum
#: role: the archivist's output is entirely free prose, and there is no honest
#: code-level test for "two summaries say the same thing".  Rather than fake a
#: comparison (or hand the adjudication to a model), configuring the archivist
#: for quorum fails loud.
QUORUM_PROJECTIONS: dict[str, Callable[[dict], dict]] = {
    Role.PLANNER.value: _project_planner,
    Role.DESIGNER.value: _project_designer,
    Role.ANALYST.value: _project_analyst,
    Role.SKEPTIC.value: _project_skeptic,
    Role.MANAGER.value: _project_manager,
}

#: The roles a quorum can be configured for (see :data:`QUORUM_PROJECTIONS`).
QUORUM_CAPABLE_ROLES = frozenset(QUORUM_PROJECTIONS)


def project_decision(role: Role, output: dict) -> dict:
    """Reduce a role's structured output to its comparable decision."""

    try:
        projector = QUORUM_PROJECTIONS[role.value]
    except KeyError:
        raise RoutingError(
            f"role {role.value!r} has no decision projection and cannot take "
            "part in a quorum: its output carries no structured decision field "
            f"to compare in code. Quorum-capable roles: "
            f"{sorted(QUORUM_CAPABLE_ROLES)}") from None
    return projector(output or {})


def projection_hash(projection: dict) -> str:
    """Content hash of a projection — the equality key participants vote with."""

    return content_hash(projection)


# ------------------------------------------------------------ quorum records

class QuorumParticipant(BaseModel):
    """One model's independent answer, as recorded in the quorum report."""

    index: int
    model_run_id: str
    provider: str
    model: str
    model_version: str
    provider_spec: str
    status: str
    projection: dict[str, Any] | None = None
    projection_hash: str = ""
    error: str | None = None


class QuorumPosition(BaseModel):
    """A distinct answer and everyone who gave it (>1 position == divided)."""

    projection_hash: str
    projection: dict[str, Any]
    model_run_ids: list[str] = Field(default_factory=list)


class QuorumReport(BaseModel):
    """The persisted, code-derived outcome of one quorum invocation."""

    quorum_id: str
    program_id: str
    role: Role
    rule: str = QUORUM_RULE_ID
    outcome: QuorumOutcome
    size: int
    participants: list[QuorumParticipant] = Field(default_factory=list)
    positions: list[QuorumPosition] = Field(default_factory=list)
    agreed_projection: dict[str, Any] | None = None
    agreed_projection_hash: str = ""
    #: On CONSENSUS only: whose full output downstream code may use.  The
    #: quorum attests the *projection*, not this run's prose.
    representative_model_run_id: str | None = None
    detail: str = ""

    @property
    def agreed(self) -> bool:
        return self.outcome == QuorumOutcome.CONSENSUS


def combine_quorum(quorum_id: str, program_id: str, role: Role,
                   participants: list[QuorumParticipant]) -> QuorumReport:
    """Combine N independent answers into one outcome — in code, not by a model.

    The rule (:data:`QUORUM_RULE_ID`):

    1. fewer than :data:`MIN_QUORUM_SIZE` participants is a configuration
       error, not an outcome;
    2. any participant without a usable answer ⇒ ``INCOMPLETE`` — the survivors
       are *not* combined, because a shrunken quorum is a different claim;
    3. all projections identical ⇒ ``CONSENSUS``, and the first participant in
       configured order is the representative (deterministic, recorded);
    4. otherwise ⇒ ``DIVIDED``, carrying every distinct position and who held
       it.  No winner is chosen, no tie is broken, nothing is averaged.
    """

    if len(participants) < MIN_QUORUM_SIZE:
        raise RoutingError(
            f"a quorum needs at least {MIN_QUORUM_SIZE} participants; got "
            f"{len(participants)}")

    unusable = [p for p in participants if p.projection is None]
    if unusable:
        detail = "; ".join(
            f"participant {p.index} ({p.provider_spec}) {p.status}"
            f"{': ' + p.error if p.error else ''}" for p in unusable)
        return QuorumReport(
            quorum_id=quorum_id, program_id=program_id, role=role,
            outcome=QuorumOutcome.INCOMPLETE, size=len(participants),
            participants=participants,
            detail=f"{len(unusable)}/{len(participants)} participants produced "
                   f"no usable answer — {detail}")

    grouped: dict[str, QuorumPosition] = {}
    for participant in participants:
        position = grouped.get(participant.projection_hash)
        if position is None:
            position = QuorumPosition(
                projection_hash=participant.projection_hash,
                projection=participant.projection or {})
            grouped[participant.projection_hash] = position
        position.model_run_ids.append(participant.model_run_id)
    positions = [grouped[h] for h in sorted(grouped)]

    if len(positions) == 1:
        first = participants[0]
        return QuorumReport(
            quorum_id=quorum_id, program_id=program_id, role=role,
            outcome=QuorumOutcome.CONSENSUS, size=len(participants),
            participants=participants, positions=positions,
            agreed_projection=first.projection,
            agreed_projection_hash=first.projection_hash,
            representative_model_run_id=first.model_run_id,
            detail=f"all {len(participants)} participants agree on the "
                   f"{role.value} decision projection")

    return QuorumReport(
        quorum_id=quorum_id, program_id=program_id, role=role,
        outcome=QuorumOutcome.DIVIDED, size=len(participants),
        participants=participants, positions=positions,
        detail=f"{len(positions)} distinct positions among {len(participants)} "
               f"participants on the {role.value} decision projection; "
               "unresolved by rule — escalated for human review")
