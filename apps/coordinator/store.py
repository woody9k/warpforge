"""SQLAlchemy persistence for experiments, results, and validations.

DATABASE_URL selects the backend: PostgreSQL in Docker Compose, SQLite for
local development and tests (an explicit, documented substitution — the
schema is identical; Alembic migrations target PostgreSQL).
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from datetime import datetime

from sqlalchemy import JSON, Column, DateTime, Float, Integer, String, Text, create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from forge_domain.entities import (
    ComputationResult, Experiment, ExperimentStatus, ValidationResult,
)


def database_url() -> str:
    return os.environ.get("DATABASE_URL", "sqlite:///./forge.db")


class Base(DeclarativeBase):
    pass


class MetricRow(Base):
    __tablename__ = "metrics"
    id = Column(String(64), primary_key=True)
    name = Column(String(64), nullable=False, index=True)
    version = Column(String(32), nullable=False)
    hash = Column(String(64), nullable=False, unique=True, index=True)
    definition = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False)


class ExperimentRow(Base):
    __tablename__ = "experiments"
    id = Column(String(64), primary_key=True)
    metric_name = Column(String(64), nullable=False, index=True)
    metric_version = Column(String(32), nullable=False)
    metric_hash = Column(String(64), nullable=False)
    status = Column(String(16), nullable=False, index=True)
    spec = Column(JSON, nullable=False)          # full Experiment dump
    spec_hash = Column(String(64), nullable=False, index=True)
    error = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)


class ComputationResultRow(Base):
    __tablename__ = "computation_results"
    id = Column(String(64), primary_key=True)
    experiment_id = Column(String(64), nullable=False, index=True)
    result_type = Column(String(64), nullable=False)
    quality = Column(String(32), nullable=False)
    payload = Column(JSON, nullable=False)       # full ComputationResult dump
    created_at = Column(DateTime, nullable=False)


class ValidationResultRow(Base):
    __tablename__ = "validation_results"
    id = Column(String(64), primary_key=True)
    experiment_id = Column(String(64), nullable=False, index=True)
    validation_type = Column(String(96), nullable=False)
    status = Column(String(32), nullable=False, index=True)
    residual = Column(Float, nullable=True)
    payload = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False)


class CandidateScoreRow(Base):
    __tablename__ = "candidate_scores"
    id = Column(String(64), primary_key=True)
    experiment_id = Column(String(64), nullable=False, index=True)
    aggregate = Column(Float, nullable=False)
    scoring_function_version = Column(String(32), nullable=False)
    payload = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False)


class WorkerRow(Base):
    __tablename__ = "workers"
    id = Column(String(128), primary_key=True)   # celery worker hostname
    kind = Column(String(32), nullable=False)    # symbolic | numerical
    capabilities = Column(JSON, nullable=False)
    last_seen = Column(DateTime, nullable=False)


class MatterConfigurationRow(Base):
    __tablename__ = "matter_configurations"
    id = Column(String(64), primary_key=True)
    name = Column(String(64), nullable=False, index=True)
    genome_hash = Column(String(64), nullable=False, index=True)
    phenotype_hash = Column(String(64), nullable=True)
    generation = Column(Integer, nullable=False, default=0)
    parent_ids = Column(JSON, nullable=False, default=list)
    validation_state = Column(String(16), nullable=False, index=True)
    payload = Column(JSON, nullable=False)       # full MatterConfiguration dump
    created_at = Column(DateTime, nullable=False)


class MatterAnalysisRow(Base):
    __tablename__ = "matter_analyses"
    id = Column(String(64), primary_key=True)
    configuration_id = Column(String(64), nullable=False, index=True)
    status = Column(String(32), nullable=False, index=True)
    highest_gate_completed = Column(Integer, nullable=False, default=-1)
    payload = Column(JSON, nullable=False)       # full MatterAnalysis dump
    created_at = Column(DateTime, nullable=False)


_engine = None
_SessionLocal = None


def engine():
    global _engine, _SessionLocal
    if _engine is None:
        _engine = create_engine(database_url(), future=True)
        _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False)
        Base.metadata.create_all(_engine)
    return _engine


@contextmanager
def session() -> Session:
    engine()
    s = _SessionLocal()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


# ------------------------------------------------------------- persistence

def _finite_json(obj):
    """Replace non-finite floats (NaN/±Inf) with None for JSON columns.

    PostgreSQL's json type rejects them. This is a *transport* concern only:
    bundles preserve the raw values, and invalid numbers are already flagged
    semantically (C0 confidence, warnings) before they reach persistence.
    """
    if isinstance(obj, float) and (obj != obj or obj in (float("inf"), float("-inf"))):
        return None
    if isinstance(obj, dict):
        return {k: _finite_json(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_finite_json(v) for v in obj]
    return obj


def save_experiment(exp: Experiment) -> None:
    with session() as s:
        row = s.get(ExperimentRow, exp.id)
        dump = exp.model_dump(mode="json")
        if row is None:
            row = ExperimentRow(id=exp.id, created_at=exp.created_at.replace(tzinfo=None))
            s.add(row)
        row.metric_name = exp.metric_name
        row.metric_version = exp.metric_version
        row.metric_hash = exp.metric_hash
        row.status = exp.status.value
        row.spec = _finite_json(dump)
        row.spec_hash = exp.spec_hash()
        row.error = exp.error
        row.started_at = exp.started_at.replace(tzinfo=None) if exp.started_at else None
        row.completed_at = exp.completed_at.replace(tzinfo=None) if exp.completed_at else None


def save_results(results: list[ComputationResult], validations: list[ValidationResult]) -> None:
    with session() as s:
        for r in results:
            s.merge(ComputationResultRow(
                id=r.id, experiment_id=r.experiment_id, result_type=r.result_type,
                quality=r.quality.value, payload=_finite_json(r.model_dump(mode="json")),
                created_at=r.created_at.replace(tzinfo=None),
            ))
        for v in validations:
            s.merge(ValidationResultRow(
                id=v.id, experiment_id=v.experiment_id,
                validation_type=v.validation_type, status=v.status.value,
                residual=None if v.residual is None or v.residual != v.residual else v.residual,
                payload=_finite_json(v.model_dump(mode="json")),
                created_at=v.created_at.replace(tzinfo=None),
            ))


def load_experiment(experiment_id: str) -> Experiment | None:
    with session() as s:
        row = s.get(ExperimentRow, experiment_id)
        return Experiment.model_validate(row.spec) if row else None


def list_experiments(limit: int = 100) -> list[dict]:
    with session() as s:
        rows = (s.query(ExperimentRow)
                .order_by(ExperimentRow.created_at.desc()).limit(limit).all())
        return [{
            "id": r.id, "metric_name": r.metric_name, "status": r.status,
            "created_at": r.created_at.isoformat(), "error": r.error,
        } for r in rows]


def experiment_validations(experiment_id: str) -> list[dict]:
    with session() as s:
        rows = (s.query(ValidationResultRow)
                .filter_by(experiment_id=experiment_id).all())
        return [r.payload for r in rows]


def experiment_results(experiment_id: str) -> list[dict]:
    with session() as s:
        rows = (s.query(ComputationResultRow)
                .filter_by(experiment_id=experiment_id).all())
        return [r.payload for r in rows]


def update_status(experiment_id: str, status: ExperimentStatus, error: str | None = None) -> None:
    with session() as s:
        row = s.get(ExperimentRow, experiment_id)
        if row:
            row.status = status.value
            if error:
                row.error = error
            spec = dict(row.spec)
            spec["status"] = status.value
            if error:
                spec["error"] = error
            row.spec = spec


# ------------------------------------------------------------ matter forge

def save_matter_configuration(config) -> None:
    """Persist a forge_matter MatterConfiguration (pydantic model)."""
    with session() as s:
        s.merge(MatterConfigurationRow(
            id=config.id, name=config.name, genome_hash=config.genome_hash,
            phenotype_hash=config.phenotype_hash or None,
            generation=config.generation, parent_ids=config.parent_ids,
            validation_state=config.validation_state.value,
            payload=_finite_json(config.model_dump(mode="json")),
            created_at=config.created_at.replace(tzinfo=None),
        ))


def load_matter_configuration(config_id: str) -> dict | None:
    with session() as s:
        row = s.get(MatterConfigurationRow, config_id)
        return row.payload if row else None


def list_matter_configurations(limit: int = 100) -> list[dict]:
    with session() as s:
        rows = (s.query(MatterConfigurationRow)
                .order_by(MatterConfigurationRow.created_at.desc())
                .limit(limit).all())
        return [{
            "id": r.id, "name": r.name, "genome_hash": r.genome_hash,
            "generation": r.generation, "parent_ids": r.parent_ids,
            "validation_state": r.validation_state,
            "created_at": r.created_at.isoformat(),
        } for r in rows]


def matter_children(config_id: str) -> list[dict]:
    with session() as s:
        rows = s.query(MatterConfigurationRow).all()
        return [{"id": r.id, "generation": r.generation,
                 "mutations": [m.get("operator") for m in
                               r.payload.get("mutation_history", [])]}
                for r in rows if config_id in (r.parent_ids or [])]


def save_matter_analysis(analysis) -> None:
    with session() as s:
        s.merge(MatterAnalysisRow(
            id=analysis.id, configuration_id=analysis.configuration_id,
            status=analysis.status,
            highest_gate_completed=analysis.highest_gate_completed,
            payload=_finite_json(analysis.model_dump(mode="json")),
            created_at=analysis.created_at.replace(tzinfo=None),
        ))


def matter_analyses_for(config_id: str) -> list[dict]:
    with session() as s:
        rows = (s.query(MatterAnalysisRow)
                .filter_by(configuration_id=config_id)
                .order_by(MatterAnalysisRow.created_at.desc()).all())
        return [r.payload for r in rows]


def heartbeat_worker(worker_id: str, kind: str, capabilities: dict) -> None:
    with session() as s:
        s.merge(WorkerRow(id=worker_id, kind=kind, capabilities=capabilities,
                          last_seen=datetime.utcnow()))


def list_workers() -> list[dict]:
    with session() as s:
        return [{
            "id": w.id, "kind": w.kind, "capabilities": w.capabilities,
            "last_seen": w.last_seen.isoformat(),
        } for w in s.query(WorkerRow).all()]
