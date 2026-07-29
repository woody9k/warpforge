"""Domain-neutral platform entities.

These Pydantic-adjacent primitives are the canonical vocabulary shared by the
API, coordinator, and workers.  Persistence models (SQLAlchemy) mirror these
but live in ``apps/coordinator/store.py``.

Design rules encoded here:

* Every result carries a ``ResultQuality`` — the platform must always
  distinguish exact symbolic results from numerical approximations, inferred
  quantities, unresolved calculations, and outright solver failures.
* Every entity that feeds a computation is content-hashed so experiments are
  reproducible and tamper-evident.
* Scores are never stored as an aggregate alone; component scores are
  mandatory.

Platform-split note: the spacetime-geometry entities that used to live here
(``MetricDefinition``, ``GridSpec``, ``Experiment``, …) belong to the
geometry plugin and live in the forge-experiments repository.  This module
holds only domain-neutral primitives.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    from uuid import uuid4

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


class UnitsMode(StrEnum):
    GEOMETRIZED = "geometrized"  # G = c = 1
    SI = "si"
