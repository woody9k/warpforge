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


#: Requirements *introduced at* each rung.  Requirements accumulate up the
#: ladder: a claim at level N must satisfy the union of every rung's keys up to
#: and including N (see :func:`cumulative_requirements`).  These are the
#: requirement *keys* the coordinator must satisfy with real evidence before
#: promotion; the UI surfaces the unmet ones (acceptance plan §15).
INCREMENTAL_REQUIREMENTS: dict[ClaimLevel, tuple[str, ...]] = {
    ClaimLevel.OBSERVATION: ("valid_evidence_link",),
    ClaimLevel.REPRODUCIBLE_OBSERVATION: ("repeated_result_within_tolerance",),
    ClaimLevel.NUMERICALLY_CONVERGED: ("passing_convergence_study",),
    ClaimLevel.INDEPENDENTLY_REPRODUCED: (
        "independent_backend",
        "independent_host_or_architecture",
        "comparison_within_tolerance",
    ),
    ClaimLevel.PHYSICALLY_PLAUSIBLE_CANDIDATE: (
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

#: Back-compat alias — the requirements introduced at a level.  Prefer
#: :func:`cumulative_requirements` for "everything a claim at N must satisfy".
LEVEL_REQUIREMENTS = INCREMENTAL_REQUIREMENTS

#: Declared default tolerance for ``repeated_result_within_tolerance`` (level 2).
#:
#: A level-2 repeat re-runs the *same* deterministic computation (same code,
#: same configuration, same plan-derived seed, same host), so the expected
#: difference is not "small" — it is **zero**.  The tolerance exists only to
#: absorb floating-point non-determinism (summation order, library-internal
#: threading), not physical or numerical variance; a convergence study (level
#: 3) and independent reproduction (level 4) are what test those.  Keeping the
#: default this tight is deliberate: a loose tolerance would let a genuinely
#: different result pass as a reproduction.
#:
#: Semantics, applied per observable (see
#: ``apps.coordinator.matter_runner.compare_within_tolerance``):
#: two finite values agree when ``|a - b| <= rel * max(|a|, |b|) + abs``.
#: The mixed form means near-zero values are not held to an impossible
#: relative standard, while large values are not held to a meaningless
#: absolute one.  Non-finite values (NaN/±Inf) never "agree" — not even with
#: themselves — and a value present in one run but absent in the other is a
#: mismatch, never a skipped comparison.
DEFAULT_REPEAT_RELATIVE_TOLERANCE = 1e-9
DEFAULT_REPEAT_ABSOLUTE_TOLERANCE = 0.0


def cumulative_requirements(level: ClaimLevel) -> tuple[str, ...]:
    """Every requirement key a claim must satisfy to hold ``level`` (accumulated).

    A robust caller can pass the full satisfied-set and check against this; it
    never depends on lower rungs having been recorded separately.
    """

    keys: list[str] = []
    for rung in ClaimLevel:
        if rung <= level:
            keys.extend(INCREMENTAL_REQUIREMENTS[rung])
    return tuple(keys)


def requirements_for(level: ClaimLevel) -> tuple[str, ...]:
    return cumulative_requirements(level)


def missing_requirements(level: ClaimLevel, satisfied: set[str]) -> list[str]:
    """Accumulated requirement keys not present in ``satisfied`` for ``level``."""

    return [req for req in cumulative_requirements(level) if req not in satisfied]


def assert_can_promote(
    current: ClaimLevel | None,
    target: ClaimLevel,
    satisfied: set[str],
    *,
    autonomous: bool,
) -> None:
    """Raise :class:`PromotionError` unless promotion to ``target`` is allowed.

    Rules (acceptance plan §2/§10):

    * A brand-new claim (``current is None``) must start at ``OBSERVATION``.
    * Otherwise promotion moves exactly one rung up — no skipping, no demotion.
      To lower a claim, supersede or retract it and create a new one.
    * Level 6 (experimentally supported) is never assignable autonomously.
    * The accumulated requirements for ``target`` must all be satisfied.
    """

    if target == ClaimLevel.EXPERIMENTALLY_SUPPORTED and autonomous:
        raise PromotionError(
            "level 6 (experimentally_supported) cannot be assigned autonomously"
        )
    if current is None:
        if target != ClaimLevel.OBSERVATION:
            raise PromotionError(
                f"a new claim must start at observation (level 1), not "
                f"level {int(target)}"
            )
    elif target != current + 1:
        raise PromotionError(
            f"claims promote exactly one rung at a time (no skip, no demotion): "
            f"{int(current)} -> {int(target)}"
        )
    missing = missing_requirements(target, satisfied)
    if missing:
        raise PromotionError(
            f"unmet requirements for level {int(target)}: {', '.join(missing)}"
        )
