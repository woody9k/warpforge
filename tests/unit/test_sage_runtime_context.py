"""The model context carries every allowlist the policy holds.

Written after a live geometry program stopped at `design` with a null
`metric_hash`. The cause was not the model: the planner and designer contexts
named `allowed_matter_versions` and `allowed_mutation_operators` and nothing
else, so `allowed_metric_hashes` was never shown to either role. The designer
refused rather than inventing a hash — the fail-closed behaviour working —
and the loop stopped with the model looking at fault.

Enumerating the policy rather than naming fields is what keeps a third
domain's allowlist from repeating this.
"""

from __future__ import annotations

from apps.coordinator.sage_runtime import policy_allowlists
from forge_sage import AutonomyPolicy, ResearchProgram


def _program(**policy_kwargs) -> ResearchProgram:
    return ResearchProgram(name="p", objective="o",
                           policy=AutonomyPolicy(**policy_kwargs))


def test_every_allowlist_reaches_the_model_context():
    program = _program(allowed_metric_hashes=["deadbeef"],
                       allowed_matter_versions=["cfg-1"],
                       allowed_mutation_operators=["alter_separation"])

    context = policy_allowlists(program)

    assert context["allowed_metric_hashes"] == ["deadbeef"]
    assert context["allowed_matter_versions"] == ["cfg-1"]
    assert context["allowed_mutation_operators"] == ["alter_separation"]


def test_it_enumerates_rather_than_naming_fields():
    """The regression guard: a policy that grows an allowlist must not need
    an edit here, because that edit is the one that got forgotten."""
    declared = {name for name in AutonomyPolicy.model_fields
                if name.startswith("allowed_")}

    assert set(policy_allowlists(_program())) == declared
    assert len(declared) >= 3


def test_an_empty_allowlist_is_still_reported():
    """Fail-closed means empty permits nothing, so the roles must see the
    empty list — omitting it reads as "no restriction"."""
    context = policy_allowlists(_program())

    assert context["allowed_metric_hashes"] == []
    assert "allowed_metric_hashes" in context
