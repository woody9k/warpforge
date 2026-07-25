"""Decision types and deterministic decision hashing.

Every loop transition and consequential choice produces a
:class:`~forge_sage.entities.DecisionRecord` (spec §7: "No research loop may
exist only in conversation history").  Records are append-only and
content-hashed so the decision trail is tamper-evident and replayable.  Only
concise *structured* decisions are stored — never hidden chain-of-thought.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from forge_domain.entities import content_hash


class DecisionType(StrEnum):
    # Human/admin actions (recorded so the trail shows who gated what, when).
    ACTIVATE = "activate"
    RESUME = "resume"
    HUMAN_REVIEW = "human_review"
    # Gateway decisions.
    #: Which model (or quorum) served a role invocation, and why (spec §11:
    #: "Persist every routing decision").  Carries the quorum report when the
    #: role was routed to a quorum.
    MODEL_ROUTING = "model_routing"
    # Loop decisions.
    OBSERVE = "observe"
    PROPOSE_HYPOTHESIS = "propose_hypothesis"
    REVISE_HYPOTHESIS = "revise_hypothesis"
    DESIGN_PLAN = "design_plan"
    CRITIQUE_PLAN = "critique_plan"
    POLICY_CHECK = "policy_check"
    REQUEST_APPROVAL = "request_approval"
    EXECUTE = "execute"
    INTERPRET_RESULT = "interpret_result"
    CHALLENGE_RESULT = "challenge_result"
    CREATE_CLAIM = "create_claim"
    PROMOTE_CLAIM = "promote_claim"
    UPDATE_MEMORY = "update_memory"
    PROMOTE = "promote"
    BRANCH = "branch"
    REJECT = "reject"
    PAUSE = "pause"
    STOP = "stop"


def decision_hash(payload: dict[str, Any]) -> str:
    """Deterministic hash over the salient fields of a decision.

    Excludes volatile fields (``id``, timestamps, the hash itself) so the same
    decision content hashes identically across runs — the basis for
    tamper-evidence and idempotent replay.
    """

    volatile = {"id", "created_at", "hash"}
    salient = {k: v for k, v in payload.items() if k not in volatile}
    return content_hash(salient)
