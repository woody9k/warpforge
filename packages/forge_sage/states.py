"""Lifecycle state enumerations for SAGE scientific entities.

String values equal wire values (``StrEnum``).  Transition *legality* lives in
``forge_sage.statemachine``; this module only names the states.  Terminal
states are documented alongside each enum and enforced there.
"""

from __future__ import annotations

from enum import StrEnum


class ProgramStatus(StrEnum):
    DRAFT = "draft"
    AWAITING_APPROVAL = "awaiting_approval"
    ACTIVE = "active"
    PAUSED = "paused"
    BUDGET_EXHAUSTED = "budget_exhausted"
    COMPLETED = "completed"  # terminal
    CANCELLED = "cancelled"  # terminal
    QUARANTINED = "quarantined"  # terminal


class HypothesisStatus(StrEnum):
    PROPOSED = "proposed"
    UNDER_REVIEW = "under_review"
    APPROVED = "approved"
    TESTING = "testing"
    SUPPORTED = "supported"
    WEAKENED = "weakened"
    FALSIFIED = "falsified"  # terminal (resume requires a child/new version)
    INCONCLUSIVE = "inconclusive"
    SUPERSEDED = "superseded"  # terminal
    REJECTED = "rejected"  # terminal


class PlanStatus(StrEnum):
    DRAFT = "draft"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    EXECUTING = "executing"
    COMPLETED = "completed"  # terminal
    SUPERSEDED = "superseded"  # terminal (e.g. plan hash changed)
    REJECTED = "rejected"  # terminal
    CANCELLED = "cancelled"  # terminal


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"  # terminal
    REJECTED = "rejected"  # terminal
    EXPIRED = "expired"  # terminal


class CritiqueStatus(StrEnum):
    OPEN = "open"
    ADDRESSED = "addressed"
    ACCEPTED = "accepted"  # terminal — critique upheld; never deleted
    DISMISSED = "dismissed"  # terminal — human override; critique retained


class ModelRunStatus(StrEnum):
    PENDING = "pending"
    SUCCEEDED = "succeeded"  # terminal
    FAILED = "failed"  # terminal — includes schema/parse failure
    TIMEOUT = "timeout"  # terminal
    REJECTED = "rejected"  # terminal — output rejected by policy/oversize


class ContradictionStatus(StrEnum):
    OPEN = "open"
    ROUTED_TO_SKEPTIC = "routed_to_skeptic"
    RESOLVED = "resolved"  # terminal
    DISMISSED = "dismissed"  # terminal


class ResearchRunState(StrEnum):
    """The persisted autonomous-research loop (architecture spec §7)."""

    OBSERVE = "observe"
    HYPOTHESIZE = "hypothesize"
    DESIGN = "design"
    CRITIQUE_PLAN = "critique_plan"
    POLICY_CHECK = "policy_check"
    AWAIT_APPROVAL = "await_approval"
    EXECUTE = "execute"
    WAIT_FOR_RESULTS = "wait_for_results"
    VALIDATE = "validate"
    INTERPRET = "interpret"
    CHALLENGE_RESULT = "challenge_result"
    UPDATE_MEMORY = "update_memory"
    # terminal loop outcomes
    PROMOTE = "promote"
    BRANCH = "branch"
    REJECT = "reject"
    PAUSE = "pause"
    STOP = "stop"
