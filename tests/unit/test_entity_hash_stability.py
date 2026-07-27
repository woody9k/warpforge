"""Golden-hash regression tests for the forge_domain split (platform-split R1).

The platform-split plan moves the geometry entities out of forge_domain into
forge_geometry behind compat shims.  Content hashes and spec hashes are
provenance-critical: identical specs must hash identically across the split,
or every stored bundle and idempotency check silently changes meaning.

The golden values below were computed with the PRE-split entities.py
(commit 868b516).  They must never change.  If a test here fails, the split
altered hash inputs — fix the split, do not update the goldens.
"""

from __future__ import annotations

from forge_domain.entities import (
    EnergyConditionConfig,
    Experiment,
    GridSpec,
    MetricDefinition,
    ObserverSpec,
    ParameterSpec,
    SolverBackend,
    content_hash,
)
from forge_metrics import builtin_metrics, load_metric_file

GOLDEN_CONTENT_HASH = "582448869334635230491119cf0cf8fc98b51aafddb40fa068b06286fd0114cb"
GOLDEN_METRIC_HASH = "7d2555b5b08428c79e7f00e03ab7363a34a13299bad7e564074cafed6d8bd338"
GOLDEN_SPEC_HASH = "37d91d43f11c428e3a8e5612bb4ef3541100ca54c734798a3e436b66f4ed9d1f"

GOLDEN_BUILTIN_HASHES = {
    "minkowski": "f6eab06920f59584b348c0c589bc32098bc260d29fd6d3cd51e9902a0eebc79e",
    "schwarzschild": "9180ae2a1f7f4785cc3a473abd8e88352d2c572e7c0c986462c2e0206796da3a",
    "alcubierre": "3a039e1556f10eeaec99402b7a15cedd364185af498d4e769832562264f39b32",
    "natario": "a6d48682ca5b04a106b881cc48aaa69fb72cdcb826a3374edb5a631bd95058f9",
}


def _golden_metric() -> MetricDefinition:
    return MetricDefinition(
        name="golden-test-metric",
        version="1.0",
        coordinate_system="spherical",
        dimensions=4,
        signature="-+++",
        parameters={
            "M": ParameterSpec(symbol="M", default=1.0, description="mass",
                               minimum=0.0, maximum=10.0)
        },
        coordinates=["t", "r", "theta", "phi"],
        metric_components={
            "g_00": "-(1 - 2*M/r)",
            "g_11": "1/(1 - 2*M/r)",
            "g_22": "r**2",
            "g_33": "r**2*sin(theta)**2",
        },
        assumptions=["r > 2*M"],
    )


def _golden_experiment(md: MetricDefinition) -> Experiment:
    return Experiment(
        metric_name="golden-test-metric",
        metric_version="1.0",
        metric_hash=md.hash,
        parameter_values={"M": 1.0},
        grid=GridSpec(
            bounds={"r": (3.0, 10.0), "theta": (0.1, 3.0)},
            resolution={"r": 16, "theta": 16},
            slice_values={"t": 0.0, "phi": 0.0},
        ),
        energy_conditions=EnergyConditionConfig(
            conditions=["NEC", "WEC"],
            observers=[
                ObserverSpec(kind="eulerian"),
                ObserverSpec(kind="sampled_null", samples=8, seed=3),
            ],
            tolerance=1e-9,
            sample_points=128,
        ),
        solver_backend=SolverBackend.SYMPY,
        random_seed=42,
    )


def test_content_hash_stable():
    payload = {"b": [1, 2.5, "x"], "a": {"nested": True}, "c": None}
    assert content_hash(payload) == GOLDEN_CONTENT_HASH


def test_metric_definition_hash_stable():
    md = _golden_metric()
    assert md.hash == GOLDEN_METRIC_HASH
    assert md.compute_hash() == GOLDEN_METRIC_HASH


def test_experiment_spec_hash_stable():
    exp = _golden_experiment(_golden_metric())
    assert exp.spec_hash() == GOLDEN_SPEC_HASH
    # spec_hash is id/timestamp/status independent by construction
    again = _golden_experiment(_golden_metric())
    assert again.id != exp.id
    assert again.spec_hash() == exp.spec_hash()


def test_compat_shim_reexports_identical_classes():
    """forge_domain must hand out the same class objects forge_geometry owns,
    or isinstance checks and pydantic validation would fork across the shim."""
    import forge_domain
    import forge_domain.entities as fde
    import forge_geometry
    import forge_geometry.entities as fge

    for name in ("MetricDefinition", "GridSpec", "ObserverSpec",
                 "EnergyConditionConfig", "Experiment", "ComputationResult",
                 "ValidationResult", "CandidateScore", "SolverBackend",
                 "ParameterSpec", "DefaultGridSpec"):
        assert getattr(fde, name) is getattr(fge, name)
        assert getattr(forge_domain, name) is getattr(forge_geometry, name)


def test_builtin_metric_hashes_stable():
    found = {name: load_metric_file(path).definition.hash
             for name, path in builtin_metrics().items()
             if name in GOLDEN_BUILTIN_HASHES}
    assert found == GOLDEN_BUILTIN_HASHES
