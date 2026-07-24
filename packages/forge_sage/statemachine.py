"""Enforced state machines for SAGE scientific and loop entities.

Every legal transition is enumerated; anything else raises
:class:`IllegalTransition`.  Callers record the transition as a DecisionRecord
or audit event — this module only guards legality (mirrors
``forge_fabric.statemachine``).  Terminal states map to ``set()`` and so reject
all mutation, which is how append-only evidence and immutable history are
enforced at the domain level.
"""

from __future__ import annotations

from forge_sage.claims import ClaimStatus
from forge_sage.states import (
    ApprovalStatus,
    ContradictionStatus,
    CritiqueStatus,
    HypothesisStatus,
    ModelRunStatus,
    PlanStatus,
    ProgramStatus,
    ResearchRunState,
)


class IllegalTransition(RuntimeError):
    pass


P = ProgramStatus
PROGRAM_TRANSITIONS: dict[ProgramStatus, set[ProgramStatus]] = {
    P.DRAFT: {P.AWAITING_APPROVAL, P.CANCELLED},
    P.AWAITING_APPROVAL: {P.ACTIVE, P.DRAFT, P.CANCELLED},
    P.ACTIVE: {P.PAUSED, P.BUDGET_EXHAUSTED, P.COMPLETED, P.CANCELLED, P.QUARANTINED},
    P.PAUSED: {P.ACTIVE, P.COMPLETED, P.CANCELLED, P.QUARANTINED},
    P.BUDGET_EXHAUSTED: {P.PAUSED, P.COMPLETED, P.CANCELLED},
    P.COMPLETED: set(),
    P.CANCELLED: set(),
    P.QUARANTINED: set(),
}

Y = HypothesisStatus
HYPOTHESIS_TRANSITIONS: dict[HypothesisStatus, set[HypothesisStatus]] = {
    Y.PROPOSED: {Y.UNDER_REVIEW, Y.REJECTED, Y.SUPERSEDED},
    Y.UNDER_REVIEW: {Y.APPROVED, Y.REJECTED, Y.PROPOSED},
    Y.APPROVED: {Y.TESTING, Y.SUPERSEDED, Y.REJECTED},
    Y.TESTING: {Y.SUPPORTED, Y.WEAKENED, Y.FALSIFIED, Y.INCONCLUSIVE, Y.SUPERSEDED},
    Y.SUPPORTED: {Y.WEAKENED, Y.TESTING, Y.SUPERSEDED},
    Y.WEAKENED: {Y.TESTING, Y.SUPPORTED, Y.FALSIFIED, Y.SUPERSEDED},
    Y.INCONCLUSIVE: {Y.TESTING, Y.REJECTED, Y.SUPERSEDED},
    Y.FALSIFIED: set(),  # resume requires a child/new version
    Y.SUPERSEDED: set(),
    Y.REJECTED: set(),
}

L = PlanStatus
PLAN_TRANSITIONS: dict[PlanStatus, set[PlanStatus]] = {
    L.DRAFT: {L.AWAITING_APPROVAL, L.SUPERSEDED, L.CANCELLED},
    L.AWAITING_APPROVAL: {L.APPROVED, L.REJECTED, L.SUPERSEDED, L.CANCELLED},
    L.APPROVED: {L.EXECUTING, L.SUPERSEDED, L.CANCELLED},
    L.EXECUTING: {L.COMPLETED, L.SUPERSEDED, L.CANCELLED},
    L.COMPLETED: set(),
    L.SUPERSEDED: set(),
    L.REJECTED: set(),
    L.CANCELLED: set(),
}

A = ApprovalStatus
APPROVAL_TRANSITIONS: dict[ApprovalStatus, set[ApprovalStatus]] = {
    A.PENDING: {A.APPROVED, A.REJECTED, A.EXPIRED},
    A.APPROVED: set(),
    A.REJECTED: set(),
    A.EXPIRED: set(),
}

Q = CritiqueStatus
CRITIQUE_TRANSITIONS: dict[CritiqueStatus, set[CritiqueStatus]] = {
    Q.OPEN: {Q.ADDRESSED, Q.ACCEPTED, Q.DISMISSED},
    Q.ADDRESSED: {Q.ACCEPTED, Q.DISMISSED, Q.OPEN},
    Q.ACCEPTED: set(),
    Q.DISMISSED: set(),
}

M = ModelRunStatus
MODEL_RUN_TRANSITIONS: dict[ModelRunStatus, set[ModelRunStatus]] = {
    M.PENDING: {M.SUCCEEDED, M.FAILED, M.TIMEOUT, M.REJECTED},
    M.SUCCEEDED: set(),
    M.FAILED: set(),
    M.TIMEOUT: set(),
    M.REJECTED: set(),
}

D = ContradictionStatus
CONTRADICTION_TRANSITIONS: dict[ContradictionStatus, set[ContradictionStatus]] = {
    D.OPEN: {D.ROUTED_TO_SKEPTIC, D.RESOLVED, D.DISMISSED},
    D.ROUTED_TO_SKEPTIC: {D.RESOLVED, D.DISMISSED},
    D.RESOLVED: set(),
    D.DISMISSED: set(),
}

C = ClaimStatus
CLAIM_TRANSITIONS: dict[ClaimStatus, set[ClaimStatus]] = {
    C.PROPOSED: {C.UNDER_REVIEW, C.SUPPORTED, C.CONTESTED, C.RETRACTED},
    C.UNDER_REVIEW: {C.SUPPORTED, C.CONTESTED, C.RETRACTED, C.PROPOSED},
    C.SUPPORTED: {C.CONTESTED, C.SUPERSEDED, C.RETRACTED},
    C.CONTESTED: {C.SUPPORTED, C.SUPERSEDED, C.RETRACTED},
    C.RETRACTED: set(),
    C.SUPERSEDED: set(),
}

R = ResearchRunState
# The autonomous-research loop (architecture spec §7).  Outcome states
# (PROMOTE/BRANCH/REJECT/PAUSE/STOP) are terminal for a single iteration; the
# next iteration is a new ResearchRun that starts again at OBSERVE.
_OUTCOMES = {R.PROMOTE, R.BRANCH, R.REJECT, R.PAUSE, R.STOP}
RESEARCH_RUN_TRANSITIONS: dict[ResearchRunState, set[ResearchRunState]] = {
    R.OBSERVE: {R.HYPOTHESIZE, R.PAUSE, R.STOP},
    R.HYPOTHESIZE: {R.DESIGN, R.PAUSE, R.STOP},
    R.DESIGN: {R.CRITIQUE_PLAN, R.PAUSE, R.STOP},
    R.CRITIQUE_PLAN: {R.POLICY_CHECK, R.DESIGN, R.PAUSE, R.STOP},
    R.POLICY_CHECK: {R.AWAIT_APPROVAL, R.EXECUTE, R.PAUSE, R.STOP},
    R.AWAIT_APPROVAL: {R.EXECUTE, R.REJECT, R.PAUSE, R.STOP},
    R.EXECUTE: {R.WAIT_FOR_RESULTS, R.PAUSE, R.STOP},
    R.WAIT_FOR_RESULTS: {R.VALIDATE, R.PAUSE, R.STOP},
    R.VALIDATE: {R.INTERPRET, R.REJECT, R.STOP},
    R.INTERPRET: {R.CHALLENGE_RESULT, R.PAUSE, R.STOP},
    R.CHALLENGE_RESULT: {R.UPDATE_MEMORY, R.DESIGN, R.PAUSE, R.STOP},
    R.UPDATE_MEMORY: set(_OUTCOMES),
    R.PROMOTE: set(),
    R.BRANCH: set(),
    R.REJECT: set(),
    R.PAUSE: set(),
    R.STOP: set(),
}

_TABLES = {
    ProgramStatus: PROGRAM_TRANSITIONS,
    HypothesisStatus: HYPOTHESIS_TRANSITIONS,
    PlanStatus: PLAN_TRANSITIONS,
    ApprovalStatus: APPROVAL_TRANSITIONS,
    CritiqueStatus: CRITIQUE_TRANSITIONS,
    ModelRunStatus: MODEL_RUN_TRANSITIONS,
    ContradictionStatus: CONTRADICTION_TRANSITIONS,
    ClaimStatus: CLAIM_TRANSITIONS,
    ResearchRunState: RESEARCH_RUN_TRANSITIONS,
}


def transition(current, new):
    """Validate and return the new state, or raise :class:`IllegalTransition`."""

    table = _TABLES[type(current)]
    if new not in table[current]:
        raise IllegalTransition(
            f"{type(current).__name__}: {current.value!r} → {new.value!r} "
            "is not a legal transition"
        )
    return new


def is_terminal(state) -> bool:
    """True if ``state`` permits no further transitions."""

    return not _TABLES[type(state)][state]


def terminal_values(enum_cls) -> frozenset[str]:
    """The string values of every terminal state of ``enum_cls``.

    Used by the persistence layer to enforce terminal-record immutability
    without importing every enum individually.
    """

    table = _TABLES[enum_cls]
    return frozenset(state.value for state, nxt in table.items() if not nxt)
