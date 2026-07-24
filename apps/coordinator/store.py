"""SQLAlchemy persistence for experiments, results, and validations.

DATABASE_URL selects the backend: PostgreSQL in Docker Compose, SQLite for
local development and tests (an explicit, documented substitution — the
schema is identical; Alembic migrations target PostgreSQL).
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from datetime import datetime, timezone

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


class FabricRow(Base):
    """Generic payload row for Worker Fabric entities.

    One table per entity kind keeps queries simple while the fabric domain
    iterates; `kind` discriminates within the shared audit/event table only.
    """

    __abstract__ = True
    id = Column(String(64), primary_key=True)
    payload = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False)


class WorkerHostRow(FabricRow):
    __tablename__ = "fabric_worker_hosts"
    state = Column(String(24), nullable=False, index=True)
    display_name = Column(String(128), nullable=False)
    cert_fingerprint = Column(String(64), nullable=True, index=True)


class RuntimeCapabilityRow(FabricRow):
    __tablename__ = "fabric_capabilities"
    host_id = Column(String(64), nullable=False, index=True)
    name = Column(String(64), nullable=False)
    state = Column(String(24), nullable=False)


class FabricJobRow(FabricRow):
    __tablename__ = "fabric_jobs"
    status = Column(String(24), nullable=False, index=True)
    experiment_id = Column(String(64), nullable=True, index=True)


class ExecutionAttemptRow(FabricRow):
    __tablename__ = "fabric_attempts"
    job_id = Column(String(64), nullable=False, index=True)
    worker_host_id = Column(String(64), nullable=False, index=True)
    status = Column(String(24), nullable=False, index=True)


class JobLeaseRow(FabricRow):
    __tablename__ = "fabric_leases"
    job_id = Column(String(64), nullable=False, index=True)
    worker_host_id = Column(String(64), nullable=False, index=True)
    status = Column(String(16), nullable=False, index=True)


class AgentEventRow(FabricRow):
    __tablename__ = "fabric_events"
    host_id = Column(String(64), nullable=False, index=True)
    category = Column(String(32), nullable=False, index=True)
    severity = Column(String(16), nullable=False)


class EnrollmentTokenRow(FabricRow):
    __tablename__ = "fabric_enrollment_tokens"
    token_hash = Column(String(64), nullable=False, unique=True, index=True)
    revoked = Column(Integer, nullable=False, default=0)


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


# ------------------------------------------------------------ worker fabric

def _fabric_save(row_cls, entity, **columns) -> None:
    with session() as s:
        s.merge(row_cls(
            id=entity.id, payload=_finite_json(entity.model_dump(mode="json")),
            created_at=entity.created_at.replace(tzinfo=None), **columns))


def save_worker_host(host) -> None:
    _fabric_save(WorkerHostRow, host, state=host.state.value,
                 display_name=host.display_name,
                 cert_fingerprint=host.cert_fingerprint)


def load_worker_host(host_id: str) -> dict | None:
    with session() as s:
        row = s.get(WorkerHostRow, host_id)
        return row.payload if row else None


def worker_host_by_fingerprint(fingerprint: str) -> dict | None:
    with session() as s:
        row = (s.query(WorkerHostRow)
               .filter_by(cert_fingerprint=fingerprint).one_or_none())
        return row.payload if row else None


def list_worker_hosts() -> list[dict]:
    with session() as s:
        return [r.payload for r in s.query(WorkerHostRow)
                .order_by(WorkerHostRow.created_at).all()]


def save_capability(cap) -> None:
    with session() as s:
        s.merge(RuntimeCapabilityRow(
            id=cap.id, payload=_finite_json(cap.model_dump(mode="json")),
            created_at=datetime.now(timezone.utc).replace(tzinfo=None),
            host_id=cap.host_id, name=cap.name, state=cap.state.value))


def capabilities_for_host(host_id: str) -> list[dict]:
    with session() as s:
        return [r.payload for r in s.query(RuntimeCapabilityRow)
                .filter_by(host_id=host_id).all()]


def all_capabilities() -> dict[str, list[dict]]:
    with session() as s:
        out: dict[str, list[dict]] = {}
        for r in s.query(RuntimeCapabilityRow).all():
            out.setdefault(r.host_id, []).append(r.payload)
        return out


def save_fabric_job(job) -> None:
    _fabric_save(FabricJobRow, job, status=job.status.value,
                 experiment_id=job.experiment_id)


def load_fabric_job(job_id: str) -> dict | None:
    with session() as s:
        row = s.get(FabricJobRow, job_id)
        return row.payload if row else None


def list_fabric_jobs(status: str | None = None, limit: int = 200) -> list[dict]:
    with session() as s:
        q = s.query(FabricJobRow)
        if status:
            q = q.filter_by(status=status)
        return [r.payload for r in
                q.order_by(FabricJobRow.created_at.desc()).limit(limit).all()]


def save_attempt(attempt) -> None:
    _fabric_save(ExecutionAttemptRow, attempt, job_id=attempt.job_id,
                 worker_host_id=attempt.worker_host_id,
                 status=attempt.status.value)


def load_attempt(attempt_id: str) -> dict | None:
    with session() as s:
        row = s.get(ExecutionAttemptRow, attempt_id)
        return row.payload if row else None


def attempts_for_job(job_id: str) -> list[dict]:
    with session() as s:
        return [r.payload for r in s.query(ExecutionAttemptRow)
                .filter_by(job_id=job_id)
                .order_by(ExecutionAttemptRow.created_at).all()]


def save_lease(lease) -> None:
    with session() as s:
        s.merge(JobLeaseRow(
            id=lease.id, payload=_finite_json(lease.model_dump(mode="json")),
            created_at=lease.issued_at.replace(tzinfo=None),
            job_id=lease.job_id, worker_host_id=lease.worker_host_id,
            status=lease.status.value))


def load_lease(lease_id: str) -> dict | None:
    with session() as s:
        row = s.get(JobLeaseRow, lease_id)
        return row.payload if row else None


def open_leases(worker_host_id: str | None = None) -> list[dict]:
    with session() as s:
        q = s.query(JobLeaseRow).filter(JobLeaseRow.status.in_(
            ["offered", "accepted", "active", "renewing"]))
        if worker_host_id:
            q = q.filter_by(worker_host_id=worker_host_id)
        return [r.payload for r in q.all()]


def save_agent_event(event) -> None:
    with session() as s:
        s.add(AgentEventRow(
            id=event.id, payload=_finite_json(event.model_dump(mode="json")),
            created_at=event.timestamp.replace(tzinfo=None),
            host_id=event.host_id, category=event.category,
            severity=event.severity))


def events_for_host(host_id: str, limit: int = 200) -> list[dict]:
    with session() as s:
        return [r.payload for r in s.query(AgentEventRow)
                .filter_by(host_id=host_id)
                .order_by(AgentEventRow.created_at.desc()).limit(limit).all()]


def save_enrollment_token(token) -> None:
    with session() as s:
        s.merge(EnrollmentTokenRow(
            id=token.id, payload=_finite_json(token.model_dump(mode="json")),
            created_at=token.created_at.replace(tzinfo=None),
            token_hash=token.token_hash, revoked=int(token.revoked)))


def enrollment_token_by_hash(token_hash: str) -> dict | None:
    with session() as s:
        row = (s.query(EnrollmentTokenRow)
               .filter_by(token_hash=token_hash).one_or_none())
        return row.payload if row else None


def list_enrollment_tokens() -> list[dict]:
    with session() as s:
        return [r.payload for r in s.query(EnrollmentTokenRow)
                .order_by(EnrollmentTokenRow.created_at.desc()).all()]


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
