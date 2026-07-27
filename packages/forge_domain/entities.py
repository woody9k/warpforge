"""Core domain entities for Metric Forge.

These Pydantic models are the canonical vocabulary shared by the API,
coordinator, and workers.  Persistence models (SQLAlchemy) mirror these but
live in ``apps/coordinator/store.py``.

Design rules encoded here:

* Every result carries a ``ResultQuality`` — the platform must always
  distinguish exact symbolic results from numerical approximations, inferred
  quantities, unresolved calculations, and outright solver failures.
* Every entity that feeds a computation is content-hashed so experiments are
  reproducible and tamper-evident.
* Scores are never stored as an aggregate alone; component scores are
  mandatory.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return uuid4().hex


def content_hash(payload: Any) -> str:
    """Deterministic sha256 over a JSON-serializable payload."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ResultQuality(StrEnum):
    """Epistemic status of a computed quantity.  Never collapse these."""

    EXACT_SYMBOLIC = "exact_symbolic"
    NUMERICAL_APPROXIMATION = "numerical_approximation"
    INFERRED = "inferred"
    UNRESOLVED = "unresolved"
    SOLVER_FAILURE = "solver_failure"
    COORDINATE_DEPENDENT = "coordinate_dependent"
    INVARIANT = "invariant"


class ExperimentStatus(StrEnum):
    PENDING = "pending"
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ValidationStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    INCONCLUSIVE = "inconclusive"
    COMPUTATION_FAILED = "computation_failed"


class SolverBackend(StrEnum):
    SYMPY = "sympy"
    NUMPY = "numpy"
    JAX = "jax"  # reserved; not shipped in v0.1
    # Independent verification backend (B-2): same CAS, independently derived
    # orthonormal-frame route.  See forge_verify and docs/validation-report.md.
    SYMPY_TETRAD = "sympy_tetrad"


class UnitsMode(StrEnum):
    GEOMETRIZED = "geometrized"  # G = c = 1
    SI = "si"


class ParameterSpec(BaseModel):
    symbol: str
    default: float
    description: str = ""
    minimum: float | None = None
    maximum: float | None = None


class DefaultGridSpec(BaseModel):
    """Per-metric default sampling window for the experiment builder.

    ``vary`` maps coordinate name -> suggested (min, max) bounds; ``fix``
    maps every remaining coordinate to a slice value. Together they must
    cover the metric's coordinates exactly (enforced by the loader). This is
    guidance for choosing a physically sensible grid — e.g. the Schwarzschild
    exterior instead of a symmetric window straddling the horizon — not part
    of the metric's physical identity.
    """

    vary: dict[str, tuple[float, float]]
    fix: dict[str, float] = Field(default_factory=dict)


class MetricDefinition(BaseModel):
    id: str = Field(default_factory=new_id)
    name: str
    version: str
    description: str = ""
    coordinate_system: str = "cartesian"
    dimensions: int = 4
    signature: str = "-+++"
    units_mode: UnitsMode = UnitsMode.GEOMETRIZED
    parameters: dict[str, ParameterSpec] = Field(default_factory=dict)
    coordinates: list[str]
    metric_components: dict[str, str]  # e.g. {"g_00": "-(1 - 2*M/r)"}
    inverse_metric_components: dict[str, str] | None = None  # optional, verified if given
    assumptions: list[str] = Field(default_factory=list)
    # Sampling guidance only — deliberately excluded from compute_hash so
    # adding or tuning defaults never changes a metric's content hash.
    default_grid: DefaultGridSpec | None = None
    source_citation: str = ""
    author: str = ""
    created_at: datetime = Field(default_factory=utcnow)
    hash: str = ""

    @field_validator("signature")
    @classmethod
    def _check_signature(cls, v: str) -> str:
        if set(v) - {"-", "+"}:
            raise ValueError(f"signature must contain only '+' and '-', got {v!r}")
        return v

    def compute_hash(self) -> str:
        return content_hash(
            self.model_dump(
                include={
                    "name", "version", "coordinate_system", "dimensions",
                    "signature", "units_mode", "parameters", "coordinates",
                    "metric_components", "assumptions",
                }
            )
        )

    def model_post_init(self, __context: Any) -> None:
        if not self.hash:
            self.hash = self.compute_hash()


class GridSpec(BaseModel):
    """Coordinate bounds and resolution for numerical evaluation.

    ``bounds`` maps coordinate name -> (min, max). Coordinates absent from
    ``bounds`` are held fixed at ``slice_values[coord]``.
    """

    bounds: dict[str, tuple[float, float]]
    resolution: dict[str, int]
    slice_values: dict[str, float] = Field(default_factory=dict)


class ObserverSpec(BaseModel):
    """Observer families for energy-condition evaluation."""

    kind: str  # "eulerian" | "static" | "user_timelike" | "sampled_timelike" | "sampled_null"
    components: list[str] | None = None  # symbolic components for user_timelike
    samples: int = 16  # for sampled families
    seed: int = 0


class EnergyConditionConfig(BaseModel):
    conditions: list[str] = Field(default_factory=lambda: ["NEC", "WEC", "SEC", "DEC"])
    observers: list[ObserverSpec] = Field(
        default_factory=lambda: [
            ObserverSpec(kind="eulerian"),
            ObserverSpec(kind="sampled_null", samples=16),
            ObserverSpec(kind="sampled_timelike", samples=16),
        ]
    )
    tolerance: float = 1e-9
    sample_points: int = 512


class Experiment(BaseModel):
    id: str = Field(default_factory=new_id)
    metric_name: str
    metric_version: str
    metric_hash: str = ""
    parameter_values: dict[str, float] = Field(default_factory=dict)
    grid: GridSpec | None = None
    solver_backend: SolverBackend = SolverBackend.SYMPY
    precision: str = "float64"
    derivative_method: str = "symbolic"
    observers: list[ObserverSpec] = Field(default_factory=list)
    energy_conditions: EnergyConditionConfig | None = None
    requested_outputs: list[str] = Field(default_factory=list)
    software_version: str = "0.1.0"
    source_commit: str = ""
    container_image_digest: str = ""
    random_seed: int = 0
    status: ExperimentStatus = ExperimentStatus.PENDING
    created_at: datetime = Field(default_factory=utcnow)
    started_at: datetime | None = None
    completed_at: datetime | None = None
    error: str | None = None

    def spec_hash(self) -> str:
        return content_hash(
            self.model_dump(
                include={
                    "metric_name", "metric_version", "metric_hash",
                    "parameter_values", "grid", "solver_backend", "precision",
                    "derivative_method", "observers", "energy_conditions",
                    "requested_outputs", "random_seed",
                }
            )
        )


class ComputationResult(BaseModel):
    id: str = Field(default_factory=new_id)
    experiment_id: str
    result_type: str  # e.g. "christoffel", "ricci_scalar", "stress_energy", "grid:kretschmann"
    quality: ResultQuality
    tensor_rank: int = 0
    dimensions: list[int] = Field(default_factory=list)
    symbolic_expression: str | None = None  # sympy srepr/str for symbolic results
    array_location: str | None = None  # path inside the experiment bundle for arrays
    units: str = "geometrized"
    precision: str = "exact"
    convergence_status: str = "not_applicable"
    warnings: list[str] = Field(default_factory=list)
    error_estimate: float | None = None
    checksum: str = ""
    created_at: datetime = Field(default_factory=utcnow)


class ValidationResult(BaseModel):
    id: str = Field(default_factory=new_id)
    experiment_id: str
    validation_type: str
    expected: str
    computed: str
    tolerance: float
    status: ValidationStatus
    residual: float | None = None
    evidence: str = ""
    solver_backend: SolverBackend = SolverBackend.SYMPY
    independently_verified: bool = False
    created_at: datetime = Field(default_factory=utcnow)


class CandidateScore(BaseModel):
    """Future-facing scoring record.  Component scores are mandatory —
    an aggregate without its components is not storable."""

    id: str = Field(default_factory=new_id)
    experiment_id: str
    usefulness: float
    negative_energy_penalty: float
    total_energy_penalty: float
    curvature_penalty: float
    tidal_force_penalty: float
    causal_horizon_penalty: float
    instability_penalty: float
    singularity_penalty: float
    novelty: float
    aggregate: float
    scoring_function_version: str
    weights: dict[str, float] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utcnow)
