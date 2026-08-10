"""SQLAlchemy persistence for experiments, results, and validations.

DATABASE_URL selects the backend: PostgreSQL in Docker Compose, SQLite for
local development and tests (an explicit, documented substitution — the
schema is identical; Alembic migrations target PostgreSQL).
"""

from __future__ import annotations

import math
import os
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone

from sqlalchemy import (
    JSON, Column, DateTime, Float, Integer, String, Text, UniqueConstraint,
    create_engine, event, inspect,
)
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from forge_domain.entities import content_hash as _content_hash
from forge_domain.entities import utcnow


def database_url() -> str:
    return os.environ.get("DATABASE_URL", "sqlite:///./forge.db")


class Base(DeclarativeBase):
    pass


class WorkerRow(Base):
    __tablename__ = "workers"
    id = Column(String(128), primary_key=True)   # celery worker hostname
    kind = Column(String(32), nullable=False)    # symbolic | numerical
    capabilities = Column(JSON, nullable=False)
    last_seen = Column(DateTime, nullable=False)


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


class SageRow(Base):
    """Generic payload row for SAGE research-orchestration entities.

    Mirrors ``FabricRow``: the full Pydantic dump lives in ``payload``; each
    concrete table promotes a few indexed discriminator columns for querying.
    Append-only entities (model runs, decisions, evidence links, critiques) are
    written with ``s.add`` and never updated in place.
    """

    __abstract__ = True
    id = Column(String(64), primary_key=True)
    payload = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False)


class SageProgramRow(SageRow):
    __tablename__ = "sage_programs"
    name = Column(String(128), nullable=False, index=True)
    status = Column(String(24), nullable=False, index=True)
    version = Column(Integer, nullable=False, default=1)


class SageHypothesisRow(SageRow):
    __tablename__ = "sage_hypotheses"
    program_id = Column(String(64), nullable=False, index=True)
    status = Column(String(24), nullable=False, index=True)
    parent_id = Column(String(64), nullable=True, index=True)
    version = Column(Integer, nullable=False, default=1)


class SagePlanRow(SageRow):
    __tablename__ = "sage_plans"
    program_id = Column(String(64), nullable=False, index=True)
    hypothesis_id = Column(String(64), nullable=False, index=True)
    status = Column(String(24), nullable=False, index=True)
    plan_hash = Column(String(64), nullable=False, index=True)


class SageResearchRunRow(SageRow):
    __tablename__ = "sage_research_runs"
    program_id = Column(String(64), nullable=False, index=True)
    iteration = Column(Integer, nullable=False)
    state = Column(String(24), nullable=False, index=True)


class SageModelRunRow(SageRow):
    __tablename__ = "sage_model_runs"
    program_id = Column(String(64), nullable=False, index=True)
    role = Column(String(24), nullable=False, index=True)
    status = Column(String(16), nullable=False, index=True)


class SageDecisionRow(SageRow):
    __tablename__ = "sage_decisions"
    program_id = Column(String(64), nullable=False, index=True)
    decision_type = Column(String(32), nullable=False, index=True)
    hash = Column(String(64), nullable=False, index=True)


class SageClaimRow(SageRow):
    __tablename__ = "sage_claims"
    program_id = Column(String(64), nullable=False, index=True)
    level = Column(Integer, nullable=False, index=True)
    status = Column(String(16), nullable=False, index=True)


class SageCritiqueRow(SageRow):
    __tablename__ = "sage_critiques"
    program_id = Column(String(64), nullable=False, index=True)
    target_type = Column(String(16), nullable=False, index=True)
    target_id = Column(String(64), nullable=False, index=True)
    status = Column(String(16), nullable=False, index=True)


class SageEvidenceLinkRow(SageRow):
    __tablename__ = "sage_evidence_links"
    program_id = Column(String(64), nullable=False, index=True)
    claim_id = Column(String(64), nullable=False, index=True)
    relationship = Column(String(24), nullable=False, index=True)


class SageApprovalRow(SageRow):
    __tablename__ = "sage_approvals"
    program_id = Column(String(64), nullable=False, index=True)
    status = Column(String(16), nullable=False, index=True)
    target_hash = Column(String(64), nullable=True, index=True)


class SageContradictionRow(SageRow):
    __tablename__ = "sage_contradictions"
    program_id = Column(String(64), nullable=False, index=True)
    status = Column(String(24), nullable=False, index=True)


class SageToolCallRow(Base):
    """Append-only audit of every SAGE tool invocation (spec §6).

    One row per attempted call — allowed or denied — recording role, tool,
    policy decision, input/output references, and the model run it served.
    Never updated, never deleted.
    """

    __tablename__ = "sage_tool_calls"
    id = Column(String(64), primary_key=True)
    program_id = Column(String(64), nullable=False, index=True)
    role = Column(String(24), nullable=False, index=True)
    tool_name = Column(String(64), nullable=False, index=True)
    allowed = Column(Integer, nullable=False, index=True)
    model_run_id = Column(String(64), nullable=True, index=True)
    payload = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False)


class SageEntityVersionRow(Base):
    """Append-only version history for the versioned scientific entities (S-9).

    One table, discriminated by ``entity_type``, rather than four near-identical
    ``sage_*_versions`` tables: the write path is a *single* function that
    ``_sage_merge`` always calls, so the guarantee cannot be forgotten when a
    fifth versioned entity appears, and a program's whole scientific history
    reads back in one chronological query.  The payload is opaque JSON either
    way, so per-entity tables would buy no query power for four times the schema.

    Rows are written once and never updated or deleted — enforced below by ORM
    events on both the flush path and bulk UPDATE/DELETE.  ``previous_hash``
    chains each version to its predecessor, so a gap or an edit is detectable
    even by someone reading the table without the application.
    """

    __tablename__ = "sage_entity_versions"
    __table_args__ = (
        UniqueConstraint("entity_type", "entity_id", "version",
                         name="uq_sage_entity_version"),
    )
    id = Column(String(64), primary_key=True)
    entity_type = Column(String(24), nullable=False, index=True)
    entity_id = Column(String(64), nullable=False, index=True)
    program_id = Column(String(64), nullable=False, index=True)
    #: Store-assigned, monotonic from 1 per (entity_type, entity_id).  This is
    #: the history's own counter, independent of any ``version`` field the
    #: entity carries — the schema does not trust the caller to increment.
    version = Column(Integer, nullable=False)
    payload = Column(JSON, nullable=False)       # full snapshot at this version
    content_hash = Column(String(64), nullable=False, index=True)
    previous_hash = Column(String(64), nullable=True)
    changed_fields = Column(JSON, nullable=False)  # top-level keys that differ
    actor = Column(String(128), nullable=False)
    created_at = Column(DateTime, nullable=False)


class SageProviderConfigRow(Base):
    """Operator-supplied provider configuration, one row per provider name.

    ``secret_ciphertext`` is encrypted by ``sage_secrets`` before it reaches
    this table; the master key lives on disk under ``FORGE_DATA_DIR``, never
    here, so a database file or dump does not carry usable credentials.  The
    plaintext is *never* selected outside ``resolved_provider_credential``.
    """

    __tablename__ = "sage_provider_config"
    provider = Column(String(32), primary_key=True)     # "anthropic", "local", …
    model = Column(String(128), nullable=True)          # provider-specific id
    base_url = Column(String(512), nullable=True)       # local/self-hosted only
    secret_ciphertext = Column(Text, nullable=True)     # encrypted; may be absent
    secret_last4 = Column(String(8), nullable=True)     # display only
    secret_fingerprint = Column(String(80), nullable=True)  # display only
    enabled = Column(Integer, nullable=False, default=0)
    updated_by = Column(String(128), nullable=False, default="")
    updated_at = Column(DateTime, nullable=False)


class AuthUserRow(Base):
    """A local operator account.

    Only ever three roles: admin (approves, administers, will install
    plugins), member (runs work), viewer (reads). More would be a policy
    engine, and the platform already has one for what SAGE may do.
    """

    __tablename__ = "auth_users"
    id = Column(String(64), primary_key=True)
    username = Column(String(128), nullable=False, unique=True, index=True)
    role = Column(String(16), nullable=False, default="member")
    password_hash = Column(String(256), nullable=False)
    disabled = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, nullable=False)


class AuthSessionRow(Base):
    """A browser session, stored so it can be revoked before it expires.

    The id is the *digest* of the cookie value: a database dump does not
    hand anyone a working session.
    """

    __tablename__ = "auth_sessions"
    id = Column(String(64), primary_key=True)
    user_id = Column(String(64), nullable=False, index=True)
    created_at = Column(DateTime, nullable=False)
    expires_at = Column(DateTime, nullable=False, index=True)


class AuthTokenRow(Base):
    """A long-lived API token for scripts and CI. Stored as a digest."""

    __tablename__ = "auth_tokens"
    id = Column(String(64), primary_key=True)
    user_id = Column(String(64), nullable=False, index=True)
    name = Column(String(64), nullable=False, default="")
    token_hash = Column(String(64), nullable=False, unique=True, index=True)
    created_at = Column(DateTime, nullable=False)
    expires_at = Column(DateTime, nullable=True)
    last_used_at = Column(DateTime, nullable=True)
    revoked = Column(Integer, nullable=False, default=0)


class PlatformSettingRow(Base):
    """Operator settings that belong to the *deployment*, not to any entity.

    One row so far: which model provider is active.  That was environment-only
    (``FORGE_SAGE_PROVIDER``) because provider identity was treated as
    deployment configuration — a defensible call when the only way to enforce
    "an operator decided this" was requiring a file edit and a restart.  Once
    authentication shipped, the admin role enforces it directly, and the
    Providers screen could configure a provider completely and then not turn
    it on.

    Deliberately not a column on ``sage_provider_config``: "which provider is
    active" is a property of the deployment, not of a provider.
    """

    __tablename__ = "platform_settings"
    key = Column(String(64), primary_key=True)
    value = Column(Text, nullable=False, default="")
    updated_by = Column(String(128), nullable=False, default="")
    updated_at = Column(DateTime, nullable=False)


class SageIdempotencyRow(Base):
    """Idempotency-key ledger for SAGE writes (architecture spec §14).

    A first write records (program_id, idempotency_key) -> object_id; a
    duplicate write with the same key returns the original object instead of
    creating a second one.  Unique on (program_id, idempotency_key).

    The row also carries the *claim* that closes the concurrent-duplicate
    window (limitations S1d).  ``state`` records whether the operation behind
    the key ever finished (``reserved`` / ``completed``); ``holder`` +
    ``claimed_at`` are a lease naming the caller currently doing the work.  A
    second caller with the same key sees the live holder and waits for it
    instead of spending a second model call.  The ``object_id`` never changes
    once written — takeover transfers *who works*, never *which object*, so
    reserve-first still holds even if a takeover is wrong.
    """

    __tablename__ = "sage_idempotency"
    __table_args__ = (
        UniqueConstraint("program_id", "idempotency_key", name="uq_sage_idempotency_key"),
    )
    id = Column(String(64), primary_key=True)
    program_id = Column(String(64), nullable=False, index=True)
    idempotency_key = Column(String(128), nullable=False, index=True)
    object_type = Column(String(32), nullable=False)
    # Indexed: evidence verification does reverse ownership lookups by object.
    object_id = Column(String(64), nullable=False, index=True)
    #: "reserved" — the side effect behind this key has not been observed to
    #: finish; "completed" — it has.  Never a gate on replay (object existence
    #: is), only the recorded truth of the claim's lifecycle.
    state = Column(String(16), nullable=False, default="completed")
    #: Opaque per-attempt token; NULL means nobody is working the key.
    holder = Column(String(64), nullable=True)
    #: When ``holder`` took the lease.  NULL iff ``holder`` is NULL.
    claimed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False)


_engine = None
_SessionLocal = None


class UnmanagedSchemaError(RuntimeError):
    """A server database whose schema Alembic does not own.

    Raised instead of silently creating that schema — see :func:`_ensure_schema`.
    """


def all_metadata() -> list:
    """Core metadata plus every active plugin's contributed metadata.

    Platform-split ownership note: the *model classes* for geometry and
    matter tables live with their plugins (``store_geometry`` /
    ``store_matter``) and reach the platform only through
    ``registry.add_persistence_metadata``.  Since P-5 each plugin also owns
    its own Alembic branch and version table, run by
    ``apps.coordinator.migrate`` after the core chain; the pre-split
    revisions that create geometry's and matter's tables stay in the core
    chain because migration history is append-only.  Used by the SQLite
    bootstrap and by ``apps/migrations/env.py`` for autogenerate — where it
    is worth knowing that autogenerate only sees *installed* plugins, so
    running it without them proposes dropping their tables.
    """
    from apps.plugins.registry import get_registry

    return [Base.metadata] + [m for _pid, m in get_registry().persistence_metadata()]


def _ensure_schema(eng) -> None:
    """Create the schema on the SQLite dev path; elsewhere Alembic owns it.

    ``create_all`` writes no ``alembic_version`` row, so a table it creates is
    one Alembic cannot then manage: the next ``alembic upgrade head`` starts
    from whatever revision the database claims and dies on the first table that
    already exists, stranding ``alembic_version`` mid-chain.  Two ways in, both
    reproduced against a real PostgreSQL:

    * **Unmigrated database opened by an app process first.**  The whole schema
      is created unstamped, ``upgrade head`` runs from base and collides on the
      very first migration (``DuplicateTable`` on ``candidate_scores``).
    * **Database stamped at an older revision.**  ``create_all`` only fills in
      what is missing, so newer models quietly materialise the tables their
      migration was going to add, and *that* migration collides.  This is the
      ``relation "sage_approvals" already exists`` failure at ``afd4a495a7c7``
      observed on 2026-07-25: the database sat at ``c2608b583cd3`` (the
      pre-SAGE head) and stayed there, because Alembic aborts before stamping.

    Compose is not exposed — ``migrate`` gates ``api`` and the workers with
    ``service_completed_successfully``, and ``apps/migrations/env.py`` imports only
    ``Base`` — but any hand-rolled PostgreSQL deployment is.

    So on a server database we create nothing and fail loudly.  A schema
    silently created here is worse than an error: the operator only finds out
    at the *next* deploy, by which point the database holds data and the
    migration that would have adopted it can no longer run.
    """
    if eng.dialect.name == "sqlite":
        # Local dev and the whole test suite: a file-backed throwaway database
        # where bootstrapping beats a migration step.  Harmless on top of an
        # Alembic-managed SQLite file too — create_all skips existing tables.
        # Plugin tables (geometry, matter, …) are created from the metadata
        # their plugins contributed; a disabled plugin's tables are not made.
        for metadata in all_metadata():
            metadata.create_all(eng)
        return

    inspector = inspect(eng)
    if inspector.has_table("alembic_version"):
        return  # Alembic owns this schema; migrations are its only writer.

    where = eng.url.render_as_string(hide_password=True)
    if inspector.get_table_names():
        raise UnmanagedSchemaError(
            f"{eng.dialect.name} database {where} has tables but no "
            "alembic_version: its schema was created outside Alembic (most "
            "likely by an older build of this application) and Alembic cannot "
            "migrate it. Recreate the database and run 'alembic upgrade head', "
            "or, if you have verified the schema matches a known revision, "
            "adopt it with 'alembic stamp <revision>'."
        )
    raise UnmanagedSchemaError(
        f"{eng.dialect.name} database {where} has no schema. Run "
        "'alembic upgrade head' before starting the application (docker "
        "compose does this in the 'migrate' service). This process will not "
        "create the schema itself: an unstamped schema is one Alembic can "
        "never migrate."
    )


def engine():
    global _engine, _SessionLocal
    if _engine is None:
        eng = create_engine(database_url(), future=True)
        # Only publish the engine once the schema check has passed, so a
        # failure leaves the module uninitialised and the next call re-raises
        # rather than handing out a connection to a database we rejected.
        try:
            _ensure_schema(eng)
        except Exception:
            eng.dispose()
            raise
        _engine = eng
        _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False)
        # Bulk UPDATE/DELETE bypasses mapper events, so the append-only guard
        # for version history is installed on the sessionmaker itself (scoped
        # here rather than on the global Session class so a module reload does
        # not stack stale listeners).
        event.listen(_SessionLocal, "do_orm_execute", _block_bulk_version_writes)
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
    if isinstance(obj, float) and not math.isfinite(obj):
        return None
    if isinstance(obj, dict):
        return {k: _finite_json(v) for k, v in obj.items()}
    # tuples and sets serialize to JSON arrays too, so a NaN nested inside one
    # would otherwise slip past this guard and be rejected by PostgreSQL at
    # write time — the exact failure this function exists to prevent.
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [_finite_json(v) for v in obj]
    return obj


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


def attempts_for_host(host_id: str) -> list[dict]:
    with session() as s:
        return [r.payload for r in s.query(ExecutionAttemptRow)
                .filter_by(worker_host_id=host_id)
                .order_by(ExecutionAttemptRow.created_at).all()]


def delete_worker_host(host_id: str) -> dict[str, int]:
    """Delete a host and the rows it *owns*, returning what was removed.

    Owned rows are capabilities, leases and events: they describe the host
    itself and are meaningless without it. Execution **attempts are not
    owned** — they are evidence backing an experiment's provenance, so a host
    that has any must never reach this function. ``fabric.delete_worker``
    enforces that; this is the mechanical half.
    """
    with session() as s:
        counts = {
            "capabilities": s.query(RuntimeCapabilityRow)
                             .filter_by(host_id=host_id).delete(),
            "leases": s.query(JobLeaseRow)
                       .filter_by(worker_host_id=host_id).delete(),
            "events": s.query(AgentEventRow)
                       .filter_by(host_id=host_id).delete(),
            "hosts": s.query(WorkerHostRow).filter_by(id=host_id).delete(),
        }
    return counts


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


# ------------------------------------------------------------------- sage
#
# Persistence for the SAGE research-orchestration layer.  Two write semantics,
# chosen to agree with the domain state machines:
#
# * Entities with a lifecycle status (programs, hypotheses, plans, research
#   runs, model runs, claims, critiques, approvals, contradictions) upsert by
#   id via ``_sage_merge``, which enforces terminal-record immutability: once a
#   row reaches a terminal state its payload can never change.  This lets a
#   model run or critique progress through its state machine in place while
#   still guaranteeing terminal records are immutable (same contract the fabric
#   layer uses for attempts).  Substantive content changes are a new
#   version/id created by the runtime, never an in-place rewrite of history.
# * Immutable facts with no state machine (decisions, evidence links) are
#   inserted once via ``_sage_insert`` and fail loud on any duplicate id.
#
# On top of both, the four *versioned scientific entities* (programs,
# hypotheses, plans, claims) additionally append an immutable snapshot to
# ``sage_entity_versions`` on every substantive change (S-9).  The upsert row
# is the current state; the version table is the history, and it is written by
# ``_sage_merge`` itself so no caller can forget it.

from forge_sage.claims import ClaimStatus as _ClaimStatus  # noqa: E402
from forge_sage.statemachine import terminal_values as _terminal_values  # noqa: E402
from forge_sage.states import (  # noqa: E402
    ApprovalStatus as _ApprovalStatus,
    ContradictionStatus as _ContradictionStatus,
    CritiqueStatus as _CritiqueStatus,
    HypothesisStatus as _HypothesisStatus,
    ModelRunStatus as _ModelRunStatus,
    PlanStatus as _PlanStatus,
    ProgramStatus as _ProgramStatus,
    ResearchRunState as _ResearchRunState,
)


class TerminalRecordError(RuntimeError):
    """Raised on any attempt to mutate a record already in a terminal state."""


class VersionHistoryImmutable(RuntimeError):
    """Raised on any attempt to update or delete a recorded entity version."""


class UnknownVersionedEntity(ValueError):
    """Raised when a read asks for an entity type that carries no history."""


# ---------------------------------------------------- versioned entities (S-9)

#: The scientific entities whose substance is history: every change to one of
#: these is a fact about how the research evolved, so every change is kept.
#: Runtime bookkeeping (research runs, model runs, tool calls) is already
#: append-only or is a state machine over an immutable payload, so it is not
#: duplicated here.
SAGE_VERSIONED_ENTITY_TYPES = ("program", "hypothesis", "plan", "claim")

#: Best-effort attribution for the version row.  Set by ``acting_as`` at the
#: entry points that have an identity (HTTP handler, runtime state, admin
#: decision); a write from anywhere else is honestly labelled unattributed
#: rather than being guessed at.  Attribution is *metadata* — the history row
#: itself is written whether or not anyone set this.
_SAGE_ACTOR: ContextVar[str] = ContextVar("sage_actor", default="unattributed")

#: The *proven* identity for the current request, set by the authentication
#: middleware.  Handlers label the actor with what they are doing
#: ("api:create_program:…"); that describes the action, not the person, and
#: the person is the half that used to be a self-declared string in the
#: request body.  When both are known the version row records both.
_AUTHENTICATED: ContextVar[str] = ContextVar("authenticated_actor", default="")


@contextmanager
def authenticated_as(username: str):
    """Bind the proven identity for the duration of a request."""
    token = _AUTHENTICATED.set((username or "")[:64])
    try:
        yield
    finally:
        _AUTHENTICATED.reset(token)


@contextmanager
def acting_as(actor: str):
    """Label every version row written inside this block with ``actor``."""
    who = _AUTHENTICATED.get()
    if who:
        actor = f"{who} via {actor}"
    token = _SAGE_ACTOR.set(actor[:128])
    try:
        yield
    finally:
        _SAGE_ACTOR.reset(token)


def _changed_fields(before: dict | None, after: dict) -> list[str]:
    """Top-level keys that differ — enough to diff without a second fetch."""
    if before is None:
        return sorted(after)
    return sorted(k for k in set(before) | set(after)
                  if before.get(k) != after.get(k))


def _append_version(s: Session, entity_type: str, entity_id: str,
                    program_id: str, payload: dict,
                    previous_payload: dict | None) -> None:
    """Append one immutable snapshot, unless nothing substantive changed.

    A *substantive* change is a difference in the persisted payload.  An
    identical re-save — which the runtime does routinely when it replays a step
    after a restart — writes nothing, so resuming a run never inflates history.
    """

    import uuid

    if previous_payload is not None and previous_payload == payload:
        return
    last = (s.query(SageEntityVersionRow)
            .filter_by(entity_type=entity_type, entity_id=entity_id)
            .order_by(SageEntityVersionRow.version.desc()).first())
    if last is not None and last.content_hash == _content_hash(payload):
        # The row was rolled back to a state already on record (or the current
        # row was written before this table existed and matches the tip).  The
        # tip already describes this content; adding a duplicate would claim a
        # change that did not happen.
        return
    s.add(SageEntityVersionRow(
        id=uuid.uuid4().hex,
        entity_type=entity_type, entity_id=entity_id, program_id=program_id,
        version=(last.version + 1) if last is not None else 1,
        payload=payload,
        content_hash=_content_hash(payload),
        previous_hash=last.content_hash if last is not None else None,
        changed_fields=_changed_fields(
            previous_payload if last is not None else None, payload),
        actor=_SAGE_ACTOR.get() if _SAGE_ACTOR.get() != "unattributed"
              else (_AUTHENTICATED.get() or "unattributed"),
        created_at=datetime.now(timezone.utc).replace(tzinfo=None)))


# Append-only, enforced rather than promised.  The mapper events below cover
# the ORM flush path (``row.payload = ...; commit()``, ``s.delete(row)``);
# ``_block_bulk_version_writes`` — installed on the sessionmaker in
# ``engine()`` — covers bulk ``query.update()/delete()``, which bypasses
# mappers.  All three fail loud: history is never silently left intact.

@event.listens_for(SageEntityVersionRow, "before_update", propagate=True)
def _block_version_update(mapper, connection, target) -> None:
    raise VersionHistoryImmutable(
        f"sage_entity_versions {target.id} is append-only; cannot be updated")


@event.listens_for(SageEntityVersionRow, "before_delete", propagate=True)
def _block_version_delete(mapper, connection, target) -> None:
    raise VersionHistoryImmutable(
        f"sage_entity_versions {target.id} is append-only; cannot be deleted")


def _block_bulk_version_writes(orm_execute_state) -> None:
    if not (orm_execute_state.is_update or orm_execute_state.is_delete):
        return
    if any(m.class_ is SageEntityVersionRow
           for m in orm_execute_state.all_mappers):
        raise VersionHistoryImmutable(
            "sage_entity_versions is append-only; bulk update/delete refused")


def _sage_terminal_map():
    return {
        SageProgramRow: _terminal_values(_ProgramStatus),
        SageHypothesisRow: _terminal_values(_HypothesisStatus),
        SagePlanRow: _terminal_values(_PlanStatus),
        SageResearchRunRow: _terminal_values(_ResearchRunState),
        SageModelRunRow: _terminal_values(_ModelRunStatus),
        SageClaimRow: _terminal_values(_ClaimStatus),
        SageCritiqueRow: _terminal_values(_CritiqueStatus),
        SageApprovalRow: _terminal_values(_ApprovalStatus),
        SageContradictionRow: _terminal_values(_ContradictionStatus),
    }


_SAGE_TERMINAL = _sage_terminal_map()


def _sage_versioned_types() -> dict:
    return {
        SageProgramRow: "program",
        SageHypothesisRow: "hypothesis",
        SagePlanRow: "plan",
        SageClaimRow: "claim",
    }


_SAGE_VERSIONED = _sage_versioned_types()


def _sage_merge(row_cls, entity, **columns) -> None:
    """Upsert a stateful entity, refusing to mutate a terminal record.

    For the versioned scientific entities the prior payload is appended to
    ``sage_entity_versions`` in the *same transaction* as the upsert, so the
    current row and its history can never disagree: either both land or
    neither does.
    """
    terminal_vals = _SAGE_TERMINAL.get(row_cls, frozenset())
    new_status = columns.get("status") or columns.get("state")
    new_payload = _finite_json(entity.model_dump(mode="json"))
    entity_type = _SAGE_VERSIONED.get(row_cls)
    with session() as s:
        existing = s.get(row_cls, entity.id)
        if existing is not None and new_status is not None:
            prev = getattr(existing, "status", None) or getattr(existing, "state", None)
            if prev in terminal_vals:
                if existing.payload != new_payload:
                    raise TerminalRecordError(
                        f"{row_cls.__tablename__} {entity.id} is terminal "
                        f"({prev!r}); refusing to mutate")
                return  # identical terminal record — idempotent no-op
        if entity_type is not None:
            _append_version(
                s, entity_type, entity.id,
                getattr(entity, "program_id", None) or entity.id,
                new_payload,
                existing.payload if existing is not None else None)
        s.merge(row_cls(
            id=entity.id, payload=new_payload,
            created_at=entity.created_at.replace(tzinfo=None), **columns))


def _sage_insert(row_cls, entity, **columns) -> None:
    """Insert-only write for immutable facts (raises on duplicate id)."""
    with session() as s:
        s.add(row_cls(
            id=entity.id, payload=_finite_json(entity.model_dump(mode="json")),
            created_at=entity.created_at.replace(tzinfo=None), **columns))


def save_program(program) -> None:
    _sage_merge(SageProgramRow, program, name=program.name,
                status=program.status.value, version=program.version)


def load_program(program_id: str) -> dict | None:
    with session() as s:
        row = s.get(SageProgramRow, program_id)
        return row.payload if row else None


def list_programs(limit: int = 100) -> list[dict]:
    with session() as s:
        return [r.payload for r in s.query(SageProgramRow)
                .order_by(SageProgramRow.created_at.desc()).limit(limit).all()]


def save_hypothesis(hyp) -> None:
    _sage_merge(SageHypothesisRow, hyp, program_id=hyp.program_id,
                status=hyp.status.value, parent_id=hyp.parent_id,
                version=hyp.version)


def load_hypothesis(hyp_id: str) -> dict | None:
    with session() as s:
        row = s.get(SageHypothesisRow, hyp_id)
        return row.payload if row else None


def hypotheses_for_program(program_id: str) -> list[dict]:
    with session() as s:
        return [r.payload for r in s.query(SageHypothesisRow)
                .filter_by(program_id=program_id)
                .order_by(SageHypothesisRow.created_at).all()]


def save_plan(plan) -> None:
    _sage_merge(SagePlanRow, plan, program_id=plan.program_id,
                hypothesis_id=plan.hypothesis_id, status=plan.status.value,
                plan_hash=plan.plan_hash)


def load_plan(plan_id: str) -> dict | None:
    with session() as s:
        row = s.get(SagePlanRow, plan_id)
        return row.payload if row else None


def plans_for_program(program_id: str) -> list[dict]:
    with session() as s:
        return [r.payload for r in s.query(SagePlanRow)
                .filter_by(program_id=program_id)
                .order_by(SagePlanRow.created_at).all()]


def save_research_run(run) -> None:
    _sage_merge(SageResearchRunRow, run, program_id=run.program_id,
                iteration=run.iteration, state=run.state.value)


def load_research_run(run_id: str) -> dict | None:
    with session() as s:
        row = s.get(SageResearchRunRow, run_id)
        return row.payload if row else None


def research_runs_for_program(program_id: str) -> list[dict]:
    with session() as s:
        return [r.payload for r in s.query(SageResearchRunRow)
                .filter_by(program_id=program_id)
                .order_by(SageResearchRunRow.iteration).all()]


def save_model_run(model_run) -> None:
    # Merge, not insert: a run is created PENDING and advanced to a terminal
    # status once the provider replies; the terminal record is then immutable.
    _sage_merge(SageModelRunRow, model_run, program_id=model_run.program_id,
                role=model_run.role.value, status=model_run.status.value)


def model_runs_for_program(program_id: str, limit: int = 200) -> list[dict]:
    with session() as s:
        return [r.payload for r in s.query(SageModelRunRow)
                .filter_by(program_id=program_id)
                .order_by(SageModelRunRow.created_at.desc()).limit(limit).all()]


def save_decision(decision) -> None:
    _sage_insert(SageDecisionRow, decision, program_id=decision.program_id,
                 decision_type=decision.decision_type.value, hash=decision.hash)


def load_decision(decision_id: str) -> dict | None:
    """A single decision record — the durable "did this step already run?" probe
    for reserve-first steps whose outcome *is* a DecisionRecord."""
    with session() as s:
        row = s.get(SageDecisionRow, decision_id)
        return row.payload if row else None


def decisions_for_program(program_id: str, limit: int = 500) -> list[dict]:
    with session() as s:
        return [r.payload for r in s.query(SageDecisionRow)
                .filter_by(program_id=program_id)
                .order_by(SageDecisionRow.created_at).limit(limit).all()]


def save_claim(claim) -> None:
    _sage_merge(SageClaimRow, claim, program_id=claim.program_id,
                level=int(claim.level), status=claim.status.value)


def load_claim(claim_id: str) -> dict | None:
    with session() as s:
        row = s.get(SageClaimRow, claim_id)
        return row.payload if row else None


def claims_for_program(program_id: str) -> list[dict]:
    with session() as s:
        return [r.payload for r in s.query(SageClaimRow)
                .filter_by(program_id=program_id)
                .order_by(SageClaimRow.created_at).all()]


def save_critique(critique) -> None:
    # Merge, not insert: a critique's status progresses (open -> addressed ->
    # accepted/dismissed) but its content never changes and it is never
    # deleted; terminal (accepted/dismissed) critiques become immutable.
    _sage_merge(SageCritiqueRow, critique, program_id=critique.program_id,
                target_type=critique.target_type, target_id=critique.target_id,
                status=critique.status.value)


def critiques_for_target(target_id: str) -> list[dict]:
    with session() as s:
        return [r.payload for r in s.query(SageCritiqueRow)
                .filter_by(target_id=target_id)
                .order_by(SageCritiqueRow.created_at).all()]


def load_critique(critique_id: str) -> dict | None:
    with session() as s:
        row = s.get(SageCritiqueRow, critique_id)
        return row.payload if row else None


def critiques_for_program(program_id: str) -> list[dict]:
    with session() as s:
        return [r.payload for r in s.query(SageCritiqueRow)
                .filter_by(program_id=program_id)
                .order_by(SageCritiqueRow.created_at).all()]


def approvals_for_program(program_id: str) -> list[dict]:
    with session() as s:
        return [r.payload for r in s.query(SageApprovalRow)
                .filter_by(program_id=program_id)
                .order_by(SageApprovalRow.created_at).all()]


def save_evidence_link(link) -> None:
    _sage_insert(SageEvidenceLinkRow, link, program_id=link.program_id,
                 claim_id=link.claim_id, relationship=link.relationship.value)


def load_evidence_link(link_id: str) -> dict | None:
    with session() as s:
        row = s.get(SageEvidenceLinkRow, link_id)
        return row.payload if row else None


def evidence_for_claim(claim_id: str) -> list[dict]:
    with session() as s:
        return [r.payload for r in s.query(SageEvidenceLinkRow)
                .filter_by(claim_id=claim_id)
                .order_by(SageEvidenceLinkRow.created_at).all()]


def save_approval(approval) -> None:
    _sage_merge(SageApprovalRow, approval, program_id=approval.program_id,
                status=approval.status.value, target_hash=approval.target_hash or None)


def load_approval(approval_id: str) -> dict | None:
    with session() as s:
        row = s.get(SageApprovalRow, approval_id)
        return row.payload if row else None


def pending_approvals(program_id: str | None = None) -> list[dict]:
    with session() as s:
        q = s.query(SageApprovalRow).filter_by(status="pending")
        if program_id:
            q = q.filter_by(program_id=program_id)
        return [r.payload for r in q.order_by(SageApprovalRow.created_at).all()]


def save_contradiction(contradiction) -> None:
    _sage_merge(SageContradictionRow, contradiction,
                program_id=contradiction.program_id,
                status=contradiction.status.value)


def contradictions_for_program(program_id: str) -> list[dict]:
    with session() as s:
        return [r.payload for r in s.query(SageContradictionRow)
                .filter_by(program_id=program_id)
                .order_by(SageContradictionRow.created_at).all()]


def save_provider_config(*, provider: str, model: str | None = None,
                         base_url: str | None = None, secret: str | None = None,
                         enabled: bool | None = None,
                         updated_by: str = "") -> dict:
    """Upsert one provider's configuration.  Returns the *redacted* view.

    ``secret`` is plaintext on the way in and is encrypted here; it is the
    only entry point that accepts one.  Passing ``None`` leaves any stored
    secret untouched (so an operator can change the model without re-entering
    the key); passing ``""`` clears it.  Nothing in this function returns
    plaintext, and no other read path decrypts.
    """
    from apps.coordinator import sage_secrets

    with session() as s:
        row = s.get(SageProviderConfigRow, provider)
        if row is None:
            row = SageProviderConfigRow(provider=provider, enabled=0)
            s.add(row)
        if model is not None:
            row.model = model or None
        if base_url is not None:
            row.base_url = base_url or None
        if secret is not None:
            if secret == "":
                row.secret_ciphertext = row.secret_last4 = row.secret_fingerprint = None
            else:
                row.secret_ciphertext = sage_secrets.encrypt(secret)
                row.secret_last4 = sage_secrets.last4(secret)
                row.secret_fingerprint = sage_secrets.fingerprint(secret)
        if enabled is not None:
            row.enabled = int(enabled)
        row.updated_by = updated_by or row.updated_by or ""
        row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        return _redacted_provider_config(row)


def _redacted_provider_config(row: SageProviderConfigRow) -> dict:
    """The ONLY shape provider config may take in an API response."""
    return {
        "provider": row.provider,
        "model": row.model,
        "base_url": row.base_url,
        "enabled": bool(row.enabled),
        "secret": ({"stored": True, "last4": row.secret_last4,
                    "fingerprint": row.secret_fingerprint}
                   if row.secret_ciphertext else {"stored": False}),
        "updated_by": row.updated_by,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def list_provider_configs() -> list[dict]:
    """All stored provider configs, redacted.  Never returns a secret."""
    with session() as s:
        return [_redacted_provider_config(r) for r in
                s.query(SageProviderConfigRow)
                 .order_by(SageProviderConfigRow.provider).all()]


def provider_config(provider: str) -> dict | None:
    """One provider's config, redacted.  Never returns a secret."""
    with session() as s:
        row = s.get(SageProviderConfigRow, provider)
        return _redacted_provider_config(row) if row else None


def delete_provider_config(provider: str) -> bool:
    with session() as s:
        row = s.get(SageProviderConfigRow, provider)
        if row is None:
            return False
        s.delete(row)
        return True


def resolved_provider_credential(provider: str) -> str | None:
    """Decrypt a stored credential for provider construction.

    **The only path from ciphertext back to plaintext.**  Call sites are
    limited to provider construction in ``sage_gateway``; the result must
    never be logged, persisted, or returned by an endpoint.
    """
    from apps.coordinator import sage_secrets

    with session() as s:
        row = s.get(SageProviderConfigRow, provider)
        if row is None or not row.secret_ciphertext:
            return None
        return sage_secrets.decrypt(row.secret_ciphertext)


def resolved_provider_settings(provider: str) -> dict:
    """Non-secret stored settings (model, base_url) for a provider."""
    with session() as s:
        row = s.get(SageProviderConfigRow, provider)
        if row is None or not row.enabled:
            return {}
        return {k: v for k, v in
                (("model", row.model), ("base_url", row.base_url)) if v}


def save_tool_call(*, program_id: str, role: str, tool_name: str, allowed: bool,
                   model_run_id: str | None, payload: dict) -> str:
    """Append one tool-call audit row; returns its id.  Insert-only."""
    import uuid
    row_id = uuid.uuid4().hex
    with session() as s:
        s.add(SageToolCallRow(
            id=row_id, program_id=program_id, role=role, tool_name=tool_name,
            allowed=int(allowed), model_run_id=model_run_id,
            payload=_finite_json(payload),
            created_at=datetime.now(timezone.utc).replace(tzinfo=None)))
    return row_id


def tool_calls_for_program(program_id: str, limit: int = 500) -> list[dict]:
    with session() as s:
        return [{
            "id": r.id, "role": r.role, "tool": r.tool_name,
            "allowed": bool(r.allowed), "model_run_id": r.model_run_id,
            "detail": r.payload, "created_at": r.created_at.isoformat(),
        } for r in s.query(SageToolCallRow)
            .filter_by(program_id=program_id)
            .order_by(SageToolCallRow.created_at).limit(limit).all()]


# ------------------------------------------------- version history (read-only)
#
# There is deliberately no update or delete counterpart in this module: the
# only way history changes is by another version being appended.

def _version_summary(row: SageEntityVersionRow) -> dict:
    return {
        "id": row.id, "entity_type": row.entity_type, "entity_id": row.entity_id,
        "program_id": row.program_id, "version": row.version,
        "content_hash": row.content_hash, "previous_hash": row.previous_hash,
        "changed_fields": row.changed_fields, "actor": row.actor,
        "created_at": row.created_at.isoformat(),
    }


def _require_entity_type(entity_type: str) -> str:
    if entity_type not in SAGE_VERSIONED_ENTITY_TYPES:
        raise UnknownVersionedEntity(
            f"{entity_type!r} carries no version history; expected one of "
            f"{', '.join(SAGE_VERSIONED_ENTITY_TYPES)}")
    return entity_type


def entity_versions(entity_type: str, entity_id: str,
                    limit: int = 500) -> list[dict]:
    """Every recorded version of one entity, oldest first (payloads omitted)."""
    _require_entity_type(entity_type)
    with session() as s:
        return [_version_summary(r) for r in
                s.query(SageEntityVersionRow)
                .filter_by(entity_type=entity_type, entity_id=entity_id)
                .order_by(SageEntityVersionRow.version).limit(limit).all()]


def entity_version(entity_type: str, entity_id: str, version: int) -> dict | None:
    """One version, with the full payload snapshot as it was at that version."""
    _require_entity_type(entity_type)
    with session() as s:
        row = (s.query(SageEntityVersionRow)
               .filter_by(entity_type=entity_type, entity_id=entity_id,
                          version=version).one_or_none())
        if row is None:
            return None
        return {**_version_summary(row), "payload": row.payload}


def versions_for_program(program_id: str, entity_type: str | None = None,
                         limit: int = 1000) -> list[dict]:
    """The program's whole scientific history in the order it was written."""
    with session() as s:
        q = s.query(SageEntityVersionRow).filter_by(program_id=program_id)
        if entity_type is not None:
            q = q.filter_by(entity_type=_require_entity_type(entity_type))
        return [_version_summary(r) for r in
                q.order_by(SageEntityVersionRow.created_at,
                           SageEntityVersionRow.version).limit(limit).all()]


#: The four durable-memory entities (architecture spec §16).  One tuple, used
#: by both the raw reader and (through it) the similarity index, so the two can
#: never disagree about what "research memory" contains.
SAGE_MEMORY_ROWS: tuple[tuple[type, str], ...] = (
    (SageHypothesisRow, "hypothesis"),
    (SageClaimRow, "claim"),
    (SageCritiqueRow, "critique"),
    (SageDecisionRow, "decision"),
)


def sage_memory_records(program_id: str, limit: int = 5000) -> list[dict]:
    """Every durable-memory record for a program, newest first per kind.

    The authoritative source rows, unfiltered and unranked — including
    falsified hypotheses and other negative results, which must remain
    searchable (acceptance plan §12).  Ranking lives in
    ``apps.coordinator.sage_memory``; this function is deliberately dumb so
    that the search index stays a pure derivative of these rows and never
    becomes a second copy of them (spec §16: "Search indexes never override
    source records").
    """
    out: list[dict] = []
    with session() as s:
        for row_cls, kind in SAGE_MEMORY_ROWS:
            rows = (s.query(row_cls).filter_by(program_id=program_id)
                    .order_by(row_cls.created_at.desc()).limit(limit).all())
            out.extend({"kind": kind, "id": r.id, "record": r.payload}
                       for r in rows)
    return out


def search_sage_memory(program_id: str, query: str, limit: int = 20) -> list[dict]:
    """Similarity search over durable research memory (backlog S-7).

    Delegates to :mod:`apps.coordinator.sage_memory`, which ranks the records
    :func:`sage_memory_records` returns by embedding similarity — so a
    rephrased proposal surfaces the falsified work it duplicates, which the
    previous SQL ``LIKE`` scan (one contiguous substring) could not do.  The
    returned shape is unchanged (``kind``/``id``/``record``, with the source
    payload untouched) plus the additive ``score``/``negative_result`` fields
    that make the ranking auditable.

    Imported inside the function because ``sage_memory`` imports this module.
    """
    from apps.coordinator import sage_memory
    return sage_memory.search(program_id, query, limit=limit)


def ledger_keys_for_object(program_id: str, object_id: str) -> list[str]:
    """Every idempotency-ledger key that maps to ``object_id`` in a program.

    Used by evidence verification to re-prove that an artifact was produced by
    one of this program's own submissions (reverse ownership lookup).
    """
    with session() as s:
        return [r.idempotency_key for r in
                s.query(SageIdempotencyRow)
                .filter_by(program_id=program_id, object_id=object_id).all()]


def idempotent_object_id(program_id: str, key: str) -> str | None:
    """Return the object id a prior write recorded for ``key``, if any."""
    with session() as s:
        row = (s.query(SageIdempotencyRow)
               .filter_by(program_id=program_id, idempotency_key=key)
               .one_or_none())
        return row.object_id if row else None


def record_idempotent(program_id: str, key: str, object_type: str,
                      object_id: str) -> str:
    """Record (program, key) -> object_id, returning the effective id.

    If the key already exists, the existing object id is returned unchanged and
    no new mapping is written — a duplicate submission resolves to the original
    object (architecture spec §14; acceptance plan §7).  The insert is guarded
    against a check-then-insert race: if a concurrent writer wins, the unique
    constraint fires and we re-read the stored original rather than raising.

    This is the *unclaimed* mapping primitive: it writes a row nobody holds, so
    it neither excludes a concurrent caller nor is excluded by one.  Use it
    where the object already exists (or where the operation is cheap and
    self-idempotent).  Where a duplicate would spend a model call or re-run an
    experiment, use :func:`idempotent_claim` instead.
    """
    import uuid
    from sqlalchemy.exc import IntegrityError

    existing = idempotent_object_id(program_id, key)
    if existing is not None:
        return existing
    try:
        with session() as s:
            s.add(SageIdempotencyRow(
                id=uuid.uuid4().hex, program_id=program_id, idempotency_key=key,
                object_type=object_type, object_id=object_id,
                state=_CLAIM_COMPLETED, holder=None, claimed_at=None,
                created_at=datetime.now(timezone.utc).replace(tzinfo=None)))
        return object_id
    except IntegrityError:
        # A concurrent writer inserted the same key first; return their original.
        winner = idempotent_object_id(program_id, key)
        return winner if winner is not None else object_id


# --------------------------------------------------- stateful ledger claims
#
# limitations S1d.  The mapping ledger above makes the *object* unique, but two
# simultaneous requests with the same key could both pass the reservation and
# each spend a model call before either settled.  A claim closes that: the
# ledger row carries a lease, so the second caller sees an in-flight holder,
# waits for it, and then replays the first caller's result.
#
# Failure modes and the rules chosen for them:
#
# * **A crashed holder must not deadlock the key.**  The lease expires
#   (``FORGE_SAGE_CLAIM_LEASE_S``, default 6750 s) and the next caller *takes
#   over* by compare-and-swap.  A takeover never changes ``object_id``, so
#   preempting a holder that was merely slow (not dead) costs duplicated work
#   at worst and still yields exactly one object — the same outcome as before
#   this mechanism existed.  That asymmetry is why a generous-but-finite lease
#   is safe: the default is ~2.5x the worst-case legitimate hold (one model
#   call at ``ModelPolicy.request_timeout_s`` x (1 + ``max_retries``)) plus its
#   side effect.  **The two defaults are coupled and must move together.**
#   When ``request_timeout_s`` went 120 s -> 900 s for local reasoning models
#   (2026-08-02), the worst-case hold went 360 s -> 2700 s, which would have
#   made the old 900 s lease *shorter* than a legitimate hold: a slow-but-alive
#   holder would be preempted and its model call duplicated.  Not a correctness
#   bug — still exactly one object — but a wasted 13-minute call every time.
# * **A clean failure must not wait out the lease.**  Leaving the claim by
#   raising releases the holder immediately (state stays ``reserved``), so the
#   next attempt starts at once.  Only a hard crash falls back to the lease.
# * **A waiter must not spin forever.**  Waiting is bounded by
#   ``FORGE_SAGE_CLAIM_WAIT_S`` (default 30 s); after that the caller fails
#   loud with :class:`IdempotencyClaimBusy` rather than duplicating the work.
#
# Portability: acquisition is a single INSERT guarded by the unique constraint,
# and takeover is a single conditional UPDATE whose row count is the decision.
# Both are atomic statements on SQLite and PostgreSQL alike — nothing here
# depends on PostgreSQL-only locking.  What differs is contention *behaviour*,
# not correctness: SQLite serializes writers on the whole database file and can
# surface ``database is locked`` (loudly) under multi-process write pressure,
# which is why multi-worker deployments run PostgreSQL.

_CLAIM_RESERVED = "reserved"
_CLAIM_COMPLETED = "completed"


class IdempotencyClaimBusy(RuntimeError):
    """An identical write is in flight and did not settle within the wait budget.

    Never a duplicate spend and never a lost object: the reserved id is already
    in the ledger, so retrying with the same key converges on it.
    """

    def __init__(self, program_id: str, key: str, object_id: str,
                 holder: str | None, waited_s: float) -> None:
        super().__init__(
            f"idempotency key {key!r} in program {program_id!r} is held by "
            f"another in-flight request (holder {holder!r}, object "
            f"{object_id!r}); waited {waited_s:.1f}s. Retry with the same key.")
        self.program_id = program_id
        self.key = key
        self.object_id = object_id
        self.holder = holder
        self.waited_s = waited_s


def _claim_seconds(var: str, default: float) -> float:
    """Read a claim timing knob at call time (tests and ops tune by env)."""
    raw = os.environ.get(var)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError as exc:  # fail loud: a mistyped lease is not a default
        raise ValueError(f"{var}={raw!r} is not a number") from exc
    if value < 0:
        raise ValueError(f"{var}={raw!r} must be >= 0")
    return value


class IdempotencyClaim:
    """A held (program, key) claim: the reserved id plus how we got it."""

    __slots__ = ("program_id", "key", "object_id", "holder", "state",
                 "took_over", "created")

    def __init__(self, program_id: str, key: str, object_id: str, holder: str,
                 state: str, took_over: bool, created: bool) -> None:
        self.program_id = program_id
        self.key = key
        #: The id the artifact behind this key has, or will have.  Stable.
        self.object_id = object_id
        self.holder = holder
        #: Ledger state at acquisition — ``completed`` means a prior attempt
        #: finished (the caller still checks the object itself before replaying).
        self.state = state
        #: True when we preempted an expired lease rather than acquiring fresh.
        self.took_over = took_over
        #: True when this call created the ledger row (nothing ran before).
        self.created = created

    @property
    def completed(self) -> bool:
        return self.state == _CLAIM_COMPLETED

    def __repr__(self) -> str:  # pragma: no cover - diagnostics only
        return (f"IdempotencyClaim(key={self.key!r}, object={self.object_id!r}, "
                f"state={self.state!r}, took_over={self.took_over})")


def _read_claim_row(s, program_id: str, key: str):
    return (s.query(SageIdempotencyRow)
            .filter_by(program_id=program_id, idempotency_key=key)
            .one_or_none())


def _try_acquire(program_id: str, key: str, object_type: str, object_id: str,
                 holder: str, lease_s: float) -> IdempotencyClaim | None:
    """One attempt at acquiring the claim.  None means "someone else holds it"."""

    import uuid
    from sqlalchemy.exc import IntegrityError

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    # Each step below is its own short transaction: holding a read open across
    # the write would take a shared lock SQLite then has to upgrade, which is
    # exactly how "database is locked" storms start.
    with session() as s:
        row = _read_claim_row(s, program_id, key)
        observed = (None if row is None else
                    (row.holder, row.claimed_at, row.object_id, row.state))
    if observed is None:
        try:
            with session() as s:
                s.add(SageIdempotencyRow(
                    id=uuid.uuid4().hex, program_id=program_id,
                    idempotency_key=key, object_type=object_type,
                    object_id=object_id, state=_CLAIM_RESERVED,
                    holder=holder, claimed_at=now, created_at=now))
        except IntegrityError:
            return None  # lost the insert race; re-read on the next pass
        return IdempotencyClaim(program_id, key, object_id, holder,
                                _CLAIM_RESERVED, took_over=False, created=True)
    observed_holder, observed_at, effective_id, state = observed

    stale = (observed_holder is not None and
             (observed_at is None or
              (now - observed_at).total_seconds() >= lease_s))
    if observed_holder is not None and not stale:
        return None  # a live holder is doing this work

    # Compare-and-swap: only the caller that observed this exact (holder,
    # claimed_at) may take the lease.  Its row count is the whole decision, so
    # two racing takeovers cannot both succeed.
    with session() as s:
        q = s.query(SageIdempotencyRow).filter(
            SageIdempotencyRow.program_id == program_id,
            SageIdempotencyRow.idempotency_key == key)
        if observed_holder is None:
            q = q.filter(SageIdempotencyRow.holder.is_(None))
        else:
            q = q.filter(SageIdempotencyRow.holder == observed_holder,
                         SageIdempotencyRow.claimed_at == observed_at)
        won = q.update({"holder": holder, "claimed_at": now},
                       synchronize_session=False) == 1
    if not won:
        return None
    return IdempotencyClaim(program_id, key, effective_id, holder, state,
                            took_over=observed_holder is not None, created=False)


def acquire_idempotent(program_id: str, key: str, object_type: str,
                       object_id: str, *, lease_s: float | None = None,
                       wait_s: float | None = None,
                       poll_s: float | None = None) -> IdempotencyClaim:
    """Reserve (program, key) exclusively, waiting out any live holder.

    Returns the claim holding ``object_id`` — the id a *previous* caller
    reserved if the key already existed, otherwise the one passed in.  Raises
    :class:`IdempotencyClaimBusy` if a live holder outlasts the wait budget.
    """

    import time
    import uuid

    lease_s = _claim_seconds("FORGE_SAGE_CLAIM_LEASE_S", 6750.0) if lease_s is None else lease_s
    wait_s = _claim_seconds("FORGE_SAGE_CLAIM_WAIT_S", 30.0) if wait_s is None else wait_s
    poll_s = _claim_seconds("FORGE_SAGE_CLAIM_POLL_S", 0.05) if poll_s is None else poll_s
    holder = uuid.uuid4().hex
    deadline = time.monotonic() + wait_s
    while True:
        claim = _try_acquire(program_id, key, object_type, object_id,
                             holder, lease_s)
        if claim is not None:
            return claim
        if time.monotonic() >= deadline:
            break
        time.sleep(min(poll_s, max(0.0, deadline - time.monotonic())))
    # One last attempt so a holder that released on the final tick still wins
    # us the claim rather than a spurious 409.
    claim = _try_acquire(program_id, key, object_type, object_id, holder, lease_s)
    if claim is not None:
        return claim
    with session() as s:
        row = _read_claim_row(s, program_id, key)
        current_holder = row.holder if row else None
        current_object = row.object_id if row else object_id
    raise IdempotencyClaimBusy(program_id, key, current_object,
                               current_holder, wait_s)


def _finish_claim(claim: IdempotencyClaim, *, state: str | None) -> None:
    """Release ``claim``'s lease, optionally recording a new lifecycle state.

    Conditional on still holding it: a claim we were preempted from must not
    stamp its (identical) object id over the new holder's lease.
    """

    values: dict = {"holder": None, "claimed_at": None}
    if state is not None:
        values["state"] = state
    with session() as s:
        (s.query(SageIdempotencyRow)
         .filter(SageIdempotencyRow.program_id == claim.program_id,
                 SageIdempotencyRow.idempotency_key == claim.key,
                 SageIdempotencyRow.holder == claim.holder)
         .update(values, synchronize_session=False))


def complete_idempotent(claim: IdempotencyClaim) -> None:
    """Mark the work behind ``claim`` finished and release the lease."""
    _finish_claim(claim, state=_CLAIM_COMPLETED)


def release_idempotent(claim: IdempotencyClaim) -> None:
    """Release the lease without claiming completion (the attempt failed)."""
    _finish_claim(claim, state=None)


@contextmanager
def idempotent_claim(program_id: str, key: str, object_type: str,
                     object_id: str, **kw):
    """Hold (program, key) for the duration of a reserve-first side effect.

    ``with store.idempotent_claim(...) as claim:`` reserves the row *before*
    the body runs (so the id the artifact will get is durable first), excludes
    any concurrent caller with the same key, marks the key completed on a clean
    exit, and releases it immediately on failure so the next attempt need not
    wait out the lease.  The body must create its object under
    ``claim.object_id``.
    """

    claim = acquire_idempotent(program_id, key, object_type, object_id, **kw)
    try:
        yield claim
    except BaseException:
        release_idempotent(claim)
        raise
    complete_idempotent(claim)


def idempotency_claim_state(program_id: str, key: str) -> dict | None:
    """Ledger row for ``key`` as plain data (diagnostics, admin, tests)."""
    with session() as s:
        row = _read_claim_row(s, program_id, key)
        if row is None:
            return None
        return {"object_id": row.object_id, "object_type": row.object_type,
                "state": row.state, "holder": row.holder,
                "claimed_at": row.claimed_at.isoformat() if row.claimed_at else None}


# --------------------------------------------------------------------- auth

def _user_dict(row) -> dict:
    return {"id": row.id, "username": row.username, "role": row.role,
            "password_hash": row.password_hash, "disabled": row.disabled,
            "created_at": row.created_at}


def save_user(user: dict) -> None:
    with session() as s:
        row = s.get(AuthUserRow, user["id"]) or AuthUserRow(id=user["id"])
        row.username = user["username"]
        row.role = user["role"]
        row.password_hash = user["password_hash"]
        row.disabled = int(user.get("disabled", 0))
        row.created_at = user.get("created_at") or utcnow()
        s.merge(row)


def load_user(user_id: str) -> dict | None:
    with session() as s:
        row = s.get(AuthUserRow, user_id)
        return _user_dict(row) if row else None


def load_user_by_name(username: str) -> dict | None:
    with session() as s:
        row = s.query(AuthUserRow).filter_by(username=username).one_or_none()
        return _user_dict(row) if row else None


def list_users() -> list[dict]:
    with session() as s:
        return [{k: v for k, v in _user_dict(r).items() if k != "password_hash"}
                for r in s.query(AuthUserRow).order_by(AuthUserRow.username).all()]


def count_users() -> int:
    with session() as s:
        return s.query(AuthUserRow).count()


def delete_user(user_id: str) -> None:
    with session() as s:
        s.query(AuthSessionRow).filter_by(user_id=user_id).delete()
        s.query(AuthTokenRow).filter_by(user_id=user_id).delete()
        s.query(AuthUserRow).filter_by(id=user_id).delete()


def save_session(record: dict) -> None:
    with session() as s:
        s.merge(AuthSessionRow(**record))


def load_session(session_id: str) -> dict | None:
    with session() as s:
        row = s.get(AuthSessionRow, session_id)
        return None if row is None else {
            "id": row.id, "user_id": row.user_id,
            "created_at": row.created_at, "expires_at": row.expires_at}


def delete_session(session_id: str) -> None:
    with session() as s:
        s.query(AuthSessionRow).filter_by(id=session_id).delete()


def delete_sessions_for_user(user_id: str) -> None:
    with session() as s:
        s.query(AuthSessionRow).filter_by(user_id=user_id).delete()


def purge_expired_sessions() -> int:
    with session() as s:
        return s.query(AuthSessionRow).filter(
            AuthSessionRow.expires_at <= utcnow()).delete()


def save_api_token(record: dict) -> None:
    with session() as s:
        s.merge(AuthTokenRow(**record))


def load_api_token_by_hash(token_hash: str) -> dict | None:
    with session() as s:
        row = s.query(AuthTokenRow).filter_by(token_hash=token_hash).one_or_none()
        return None if row is None else {
            "id": row.id, "user_id": row.user_id, "name": row.name,
            "created_at": row.created_at, "expires_at": row.expires_at,
            "last_used_at": row.last_used_at, "revoked": row.revoked}


def list_api_tokens(user_id: str) -> list[dict]:
    with session() as s:
        return [{"id": r.id, "name": r.name, "created_at": r.created_at,
                 "expires_at": r.expires_at, "last_used_at": r.last_used_at,
                 "revoked": bool(r.revoked)}
                for r in s.query(AuthTokenRow).filter_by(user_id=user_id)
                .order_by(AuthTokenRow.created_at).all()]


def touch_api_token(token_id: str) -> None:
    with session() as s:
        row = s.get(AuthTokenRow, token_id)
        if row is not None:
            row.last_used_at = utcnow()


def revoke_api_token(token_id: str, user_id: str | None = None) -> bool:
    with session() as s:
        row = s.get(AuthTokenRow, token_id)
        if row is None or (user_id is not None and row.user_id != user_id):
            return False
        row.revoked = 1
        return True


def revoke_tokens_for_user(user_id: str) -> None:
    with session() as s:
        for row in s.query(AuthTokenRow).filter_by(user_id=user_id).all():
            row.revoked = 1


# ------------------------------------------------------- platform settings

def set_setting(key: str, value: str, *, updated_by: str = "") -> None:
    """Write a deployment setting.  Callers audit; this only persists."""
    with session() as s:
        row = s.get(PlatformSettingRow, key) or PlatformSettingRow(key=key)
        row.value = value or ""
        row.updated_by = (updated_by or "")[:128]
        row.updated_at = utcnow()
        s.merge(row)


def get_setting(key: str, default: str | None = None) -> str | None:
    with session() as s:
        row = s.get(PlatformSettingRow, key)
        return row.value if row is not None else default


def get_setting_row(key: str) -> dict | None:
    """The setting *with its provenance* — who set it and when.

    ``get_setting`` returns the value, which is what the hot path wants. This
    is what an audit read wants: a setting whose value is right and whose
    ``updated_by`` says ``admin`` when three accounts hold that role has
    recorded nothing useful.
    """
    with session() as s:
        row = s.get(PlatformSettingRow, key)
        if row is None:
            return None
        return {"key": row.key, "value": row.value,
                "updated_by": row.updated_by, "updated_at": row.updated_at}


def clear_setting(key: str) -> None:
    with session() as s:
        s.query(PlatformSettingRow).filter_by(key=key).delete()
