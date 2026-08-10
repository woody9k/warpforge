"""Autonomy levels, risk classes, roles, and the policy entities.

Policy is enforced *outside* the model.  These pure structures and predicates
are the vocabulary the coordinator uses to decide what an agent may do; the
coordinator never asks the model whether an action is allowed.

Governing rules encoded here (architecture spec §10, engineering prompt §5):

* R4 and R5 always require human approval, regardless of autonomy level.
* A model can never approve its own work — approval authority is separate.
* Autonomy levels gate *what kind* of action an agent may take without a human.
"""

from __future__ import annotations

from enum import IntEnum, StrEnum

from pydantic import BaseModel, Field


class Role(StrEnum):
    PLANNER = "planner"
    DESIGNER = "designer"
    ANALYST = "analyst"
    SKEPTIC = "skeptic"
    MANAGER = "manager"
    ARCHIVIST = "archivist"


class AutonomyLevel(IntEnum):
    """How much an agent may do without a human in the loop (spec §10)."""

    L0_ADVISORY = 0  # inspect and propose only
    L1_APPROVED_PLAN = 1  # execute an immutable approved plan
    L2_BOUNDED_CAMPAIGN = 2  # branch/mutate/retry within explicit bounds
    L3_HYPOTHESIS = 3  # propose/test new hypotheses in an approved program
    L4_PROGRAM = 4  # allocate resources across hypotheses


class RiskClass(IntEnum):
    R0_READ_ONLY = 0
    R1_LOW_COST_BASELINE = 1
    R2_BOUNDED_EXPERIMENT = 2
    R3_LARGE_CAMPAIGN = 3
    R4_NEW_ASSET = 4  # new metric/model/solver/provisioning
    R5_PUBLIC_CLAIM = 5


#: Risk classes that always require a human, no matter the autonomy level.
ALWAYS_HUMAN_RISK = frozenset({RiskClass.R4_NEW_ASSET, RiskClass.R5_PUBLIC_CLAIM})


class ModelPolicy(BaseModel):
    """Which model tier a role may use and the routing rules (spec §11)."""

    local_roles: list[Role] = Field(
        default_factory=lambda: [Role.ARCHIVIST, Role.MANAGER]
    )
    frontier_roles: list[Role] = Field(
        default_factory=lambda: [Role.PLANNER, Role.DESIGNER, Role.ANALYST, Role.SKEPTIC]
    )
    quorum_roles: list[Role] = Field(default_factory=list)
    #: Ceiling on one call's output. Raised from 8192 on 2026-08-02 after a
    #: live local run: a skeptic call legitimately used 7,420 completion
    #: tokens, and 8192 truncated real work at ``finish_reason='length'`` —
    #: with **empty content**, because a reasoning model spends the same
    #: budget thinking and the answer only comes afterwards. This is a cap,
    #: not a target: usage is charged as ``min(completion, cap)``, so raising
    #: it does not raise spend. What it does raise is the *worst-case
    #: reservation* taken before each call, which only tightens a program
    #: that set a `model_tokens` budget — the conservative direction.
    max_output_tokens: int = Field(default=16384, gt=0)
    #: Raised from 120 s on the same evidence. Observed on a local reasoning
    #: model: planner 315 s, designer 761 s. 120 s timed out mid-loop and was
    #: classified transient, so the loop retried and stopped. Worst case is
    #: bounded at ``request_timeout_s * (1 + max_retries)`` and the loop is
    #: durable, so a wedged call costs wall-clock rather than work.
    #:
    #: Hosted models rarely need this much; the cost of the larger default is
    #: that a genuinely hung call takes longer to give up. That is the right
    #: trade against silently truncating real reasoning, which is what the
    #: old default did, twice.
    request_timeout_s: float = Field(default=900.0, gt=0.0)
    #: ``ge=0``: this is an API-settable field (``POST /sage/programs``).  A
    #: negative value makes the retry loop ``range(max_retries + 1)`` empty, so
    #: the provider is never called and the run is finalized ``TIMEOUT`` with
    #: ``error='unknown'`` — a fabricated terminal state, not a real timeout.
    max_retries: int = Field(default=2, ge=0)


class AutonomyPolicy(BaseModel):
    """The bounded envelope a research program operates within (spec §8, §10)."""

    level: AutonomyLevel = AutonomyLevel.L0_ADVISORY
    approval_required_risk: list[RiskClass] = Field(
        default_factory=lambda: [
            RiskClass.R3_LARGE_CAMPAIGN,
            RiskClass.R4_NEW_ASSET,
            RiskClass.R5_PUBLIC_CLAIM,
        ]
    )
    allowed_metric_hashes: list[str] = Field(default_factory=list)
    allowed_matter_versions: list[str] = Field(default_factory=list)
    allowed_mutation_operators: list[str] = Field(default_factory=list)
    allowed_worker_tags: list[str] = Field(default_factory=list)
    max_loop_iterations: int = 25
    version: int = 1


def requires_human_approval(policy: AutonomyPolicy, risk: RiskClass) -> bool:
    """True if an action of ``risk`` needs a human under ``policy``.

    R4/R5 always require a human; other classes only if the policy lists them.
    """

    if risk in ALWAYS_HUMAN_RISK:
        return True
    return risk in policy.approval_required_risk


def level_permits_submission(level: AutonomyLevel) -> bool:
    """L0 (advisory) may never submit work; L1+ may execute approved plans."""

    return level >= AutonomyLevel.L1_APPROVED_PLAN


def metric_allowed(policy: AutonomyPolicy, metric_hash: str) -> bool:
    """Empty allowlist means nothing is permitted — fail closed, not open."""

    return metric_hash in policy.allowed_metric_hashes


def mutation_allowed(policy: AutonomyPolicy, operator: str) -> bool:
    return operator in policy.allowed_mutation_operators
