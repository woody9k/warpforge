"""Evidence relationships and the rules that bind claims to real artifacts.

An :class:`~forge_sage.entities.EvidenceLink` is the only thing that can
support a claim (spec §9: "evidence before claims").  The *verification* of a
link against a bundle manifest and checksum is an I/O concern that lives in the
coordinator; this module holds the pure, testable rules: which relationships
exist, which support versus undermine a claim, and structural sanity.
"""

from __future__ import annotations

from enum import StrEnum


class EvidenceRelationship(StrEnum):
    SUPPORTS = "supports"
    CONTRADICTS = "contradicts"
    QUALIFIES = "qualifies"
    REPRODUCES = "reproduces"
    FAILS_TO_REPRODUCE = "fails_to_reproduce"
    BASELINE_FOR = "baseline_for"


#: Relationships that provide positive support for a claim's assertion.
SUPPORTING = frozenset(
    {EvidenceRelationship.SUPPORTS, EvidenceRelationship.REPRODUCES}
)
#: Relationships that count as counterevidence and must survive promotion.
COUNTER = frozenset(
    {EvidenceRelationship.CONTRADICTS, EvidenceRelationship.FAILS_TO_REPRODUCE}
)


def is_supporting(rel: EvidenceRelationship) -> bool:
    return rel in SUPPORTING


def is_counter(rel: EvidenceRelationship) -> bool:
    return rel in COUNTER


def has_supporting_evidence(relationships: list[EvidenceRelationship]) -> bool:
    """A claim needs at least one genuinely supporting link to stand."""

    return any(is_supporting(r) for r in relationships)
