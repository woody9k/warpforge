"""The claim-promotion ladder — enforced in code, not by model confidence.

A claim's level is a scientific commitment.  SAGE may *propose* a level, but
promotion is gated by objective, code-checkable requirements (architecture
spec §8/§9, acceptance plan §10).  Two rules are inviolable:

* Level 6 (experimentally supported) is **never** assignable autonomously — it
  always requires human approval and an external-evidence record.
* Promotion is strictly one rung at a time along the ladder; a claim cannot
  skip levels.
"""

from __future__ import annotations

from enum import IntEnum, StrEnum


class ClaimLevel(IntEnum):
    OBSERVATION = 1
    REPRODUCIBLE_OBSERVATION = 2
    NUMERICALLY_CONVERGED = 3
    INDEPENDENTLY_REPRODUCED = 4
    PHYSICALLY_PLAUSIBLE_CANDIDATE = 5
    EXPERIMENTALLY_SUPPORTED = 6


class ClaimStatus(StrEnum):
    PROPOSED = "proposed"
    UNDER_REVIEW = "under_review"
    SUPPORTED = "supported"
    CONTESTED = "contested"
    RETRACTED = "retracted"  # terminal
    SUPERSEDED = "superseded"  # terminal


class PromotionError(RuntimeError):
    """Raised when a claim promotion fails its code-enforced requirements."""


#: Human-readable, code-checkable requirements for reaching each level.  These
#: strings are the requirement *keys* the coordinator must satisfy with real
#: evidence before promotion; UI surfaces the unmet ones (acceptance plan §15).
LEVEL_REQUIREMENTS: dict[ClaimLevel, tuple[str, ...]] = {
    ClaimLevel.OBSERVATION: ("valid_evidence_link",),
    ClaimLevel.REPRODUCIBLE_OBSERVATION: (
        "valid_evidence_link",
        "repeated_result_within_tolerance",
    ),
    ClaimLevel.NUMERICALLY_CONVERGED: (
        "valid_evidence_link",
        "repeated_result_within_tolerance",
        "passing_convergence_study",
    ),
    ClaimLevel.INDEPENDENTLY_REPRODUCED: (
        "passing_convergence_study",
        "independent_backend",
        "independent_host_or_architecture",
        "comparison_within_tolerance",
    ),
    ClaimLevel.PHYSICALLY_PLAUSIBLE_CANDIDATE: (
        "independent_reproduction",
        "engineering_gates_passed",
        "complete_energy_accounting",
        "geodesic_tidal_causality_checks",
        "explicit_limitations",
    ),
    ClaimLevel.EXPERIMENTALLY_SUPPORTED: (
        "human_approval",
        "external_evidence_record",
    ),
}


def requirements_for(level: ClaimLevel) -> tuple[str, ...]:
    return LEVEL_REQUIREMENTS[level]


def missing_requirements(level: ClaimLevel, satisfied: set[str]) -> list[str]:
    """Requirement keys not present in ``satisfied`` for reaching ``level``."""

    return [req for req in LEVEL_REQUIREMENTS[level] if req not in satisfied]


def assert_can_promote(
    current: ClaimLevel | None,
    target: ClaimLevel,
    satisfied: set[str],
    *,
    autonomous: bool,
) -> None:
    """Raise :class:`PromotionError` unless promotion to ``target`` is allowed.

    ``current`` is ``None`` for a brand-new claim (first assignment).  Rungs may
    not be skipped.  Level 6 may never be assigned by an autonomous actor.
    """

    if target == ClaimLevel.EXPERIMENTALLY_SUPPORTED and autonomous:
        raise PromotionError(
            "level 6 (experimentally_supported) cannot be assigned autonomously"
        )
    if current is not None and target > current + 1:
        raise PromotionError(
            f"cannot skip claim levels: {int(current)} -> {int(target)}"
        )
    missing = missing_requirements(target, satisfied)
    if missing:
        raise PromotionError(
            f"unmet requirements for level {int(target)}: {', '.join(missing)}"
        )
