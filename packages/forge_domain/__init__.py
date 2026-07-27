from typing import Any

from forge_domain.entities import (
    ExperimentStatus,
    ResultQuality,
    UnitsMode,
    ValidationStatus,
)

# _compat_: names that moved to forge_geometry (platform-split Phase 2) but
# are still importable from forge_domain until the Phase 5 cleanup.  Lazy for
# the same circular-import reason as forge_domain.entities.__getattr__.
_GEOMETRY_COMPAT = {
    "CandidateScore",
    "ComputationResult",
    "DefaultGridSpec",
    "EnergyConditionConfig",
    "Experiment",
    "GridSpec",
    "MetricDefinition",
    "ObserverSpec",
    "ParameterSpec",
    "SolverBackend",
    "ValidationResult",
}

__all__ = [
    "CandidateScore",
    "ComputationResult",
    "DefaultGridSpec",
    "EnergyConditionConfig",
    "Experiment",
    "ExperimentStatus",
    "GridSpec",
    "MetricDefinition",
    "ObserverSpec",
    "ParameterSpec",
    "ResultQuality",
    "SolverBackend",
    "UnitsMode",
    "ValidationResult",
    "ValidationStatus",
]


def __getattr__(name: str) -> Any:
    if name in _GEOMETRY_COMPAT:
        import forge_geometry

        return getattr(forge_geometry, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
