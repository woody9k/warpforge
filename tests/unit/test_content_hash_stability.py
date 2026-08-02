"""Golden-hash regression for ``content_hash`` — the platform's half.

``content_hash`` is the root of provenance. Every metric hash, spec hash,
bundle checksum and idempotency key is derived from it, so a change to its
canonicalisation silently changes the meaning of **every stored artifact**:
identical specs stop hashing identically, reruns stop matching, and the
"same spec ⇒ byte-identical artifacts" guarantee (principle 4) quietly stops
being true without anything failing.

The golden below was computed against the pre-platform-split implementation.
**If this test fails, the change altered hash inputs — fix the change, do not
update the golden.**

History worth knowing: this test used to exist as
``test_entity_hash_stability.py`` and covered the geometry entity hashes too.
It was written for the forge_domain split, lived on the split branch, and
**never made it onto main** — so from the split until 2026-08-01 the guarantee
it protects was unguarded in both repositories while CLAUDE.md claimed
otherwise. It was found while pruning merged branches. The geometry half now
lives with the geometry plugin (`test_metric_hash_stability.py` in
forge-experiments); the compat-shim assertions were dropped because the shims
are gone by design. All goldens were re-verified as still holding when this
was restored, so the split did not in fact change any hash.
"""

from __future__ import annotations

from forge_domain.entities import content_hash

#: Computed with the pre-split ``entities.py`` (commit 868b516).
GOLDEN_CONTENT_HASH = (
    "582448869334635230491119cf0cf8fc98b51aafddb40fa068b06286fd0114cb")


def test_content_hash_is_stable_across_key_order_and_types():
    """The canonicalisation must be insensitive to input key order and exact
    about types — a payload that hashes differently after a dict reordering
    would make provenance depend on Python's iteration order."""
    payload = {"b": [1, 2.5, "x"], "a": {"nested": True}, "c": None}
    assert content_hash(payload) == GOLDEN_CONTENT_HASH

    reordered = {"c": None, "a": {"nested": True}, "b": [1, 2.5, "x"]}
    assert content_hash(reordered) == GOLDEN_CONTENT_HASH


def test_content_hash_distinguishes_values_that_look_similar():
    """A guard against a canonicalisation that stringifies too eagerly: 1 and
    1.0 and "1" must not collide, or two different specs share provenance."""
    assert content_hash({"v": 1}) != content_hash({"v": "1"})
    assert content_hash({"v": 1}) != content_hash({"v": True})
    assert content_hash({"v": None}) != content_hash({"v": ""})
