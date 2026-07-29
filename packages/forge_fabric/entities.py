"""Worker Fabric domain entities.

Design contract (docs/worker-fabric-design.md §2): WorkerHost (machine) ≠
WorkerAgent (service) ≠ WorkerInstance (schedulable process) ≠
RuntimeCapability (validated ability — schedulable only after its
self-test passes coordinator-side verification). Attempts are append-only;
leases are time-limited; every state model is explicit and transitions are
enforced by forge_fabric.statemachine.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from forge_domain.entities import content_hash, new_id, utcnow


class WorkerHostState(StrEnum):
    PENDING_ENROLLMENT = "pending_enrollment"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    PROVISIONING = "provisioning"
    VALIDATING = "validating"
    READY = "ready"
    BUSY = "busy"
    DRAINING = "draining"
    PAUSED = "paused"
    DEGRADED = "degraded"
    SUSPECT = "suspect"
    OFFLINE = "offline"
    QUARANTINED = "quarantined"
    REVOKED = "revoked"
    UPDATE_REQUIRED = "update_required"


class CapabilityState(StrEnum):
    DETECTED = "detected"
    PROVISIONING = "provisioning"
    VALIDATING = "validating"
    READY = "ready"
    DEGRADED = "degraded"
    FAILED = "failed"
    UNSUPPORTED = "unsupported"
    UPDATE_REQUIRED = "update_required"
    DISABLED = "disabled"


class LeaseState(StrEnum):
    OFFERED = "offered"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    ACTIVE = "active"
    RENEWING = "renewing"
    EXPIRED = "expired"
    RELEASED = "released"
    REVOKED = "revoked"


class AttemptState(StrEnum):
    CREATED = "created"
    OFFERED = "offered"
    STARTING = "starting"
    RUNNING = "running"
    UPLOADING = "uploading"
    VERIFYING = "verifying"
    COMPLETED = "completed"
    FAILED = "failed"
    LEASE_EXPIRED = "lease_expired"
    QUARANTINED_ARTIFACTS = "quarantined_artifacts"
    CANCELLED = "cancelled"


class JobState(StrEnum):
    PENDING = "pending"
    SCHEDULED = "scheduled"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    NO_ELIGIBLE_WORKER = "no_eligible_worker"


class Reservations(BaseModel):
    """Resources withheld from scheduling on a host."""

    os_cpu_threads: int = 2
    os_memory_gb: float = 2.0
    control_plane_cpu_threads: int = 0   # >0 on the coordinator host
    control_plane_memory_gb: float = 0.0
    interactive_cpu_threads: int = 0
    interactive_memory_gb: float = 0.0
    interactive_vram_gb: float = 0.0
    scratch_reserve_gb: float = 5.0


class WorkerHost(BaseModel):
    id: str = Field(default_factory=new_id)
    display_name: str
    state: WorkerHostState = WorkerHostState.PENDING_APPROVAL
    cert_fingerprint: str | None = None
    public_key_pem: str | None = None
    certificate_pem: str | None = None
    certificate_issued: bool = False
    architecture: str = ""
    operating_system: str = ""
    agent_version: str = ""
    tags: list[str] = Field(default_factory=list)
    roles: list[str] = Field(default_factory=list)
    inventory: dict[str, Any] = Field(default_factory=dict)
    reservations: Reservations = Field(default_factory=Reservations)
    max_concurrent_jobs: int = 2
    scheduling_paused: bool = False
    last_heartbeat: datetime | None = None
    missed_heartbeats: int = 0
    enrollment_token_id: str | None = None
    approval_note: str = ""
    quarantine_reason: str = ""
    event_sequence: int = 0              # last accepted event sequence number
    created_at: datetime = Field(default_factory=utcnow)


class WorkerInstance(BaseModel):
    id: str = Field(default_factory=new_id)
    host_id: str
    worker_type: str                     # symbolic | numerical | matter | verification
    queue_names: list[str] = Field(default_factory=list)
    concurrency: int = 1
    state: str = "ready"
    supported_runtime_profiles: list[str] = Field(default_factory=list)


class RuntimeProfile(BaseModel):
    """Versioned, content-hashed execution environment definition."""

    name: str
    version: str
    runtime_type: str                    # native | container
    image: str | None = None
    image_digest: str | None = None
    architectures: list[str]
    capabilities: list[str]
    self_test_suite: str
    resource_defaults: dict[str, float] = Field(default_factory=dict)
    precision: dict[str, str] = Field(default_factory=dict)
    hash: str = ""

    def compute_hash(self) -> str:
        return content_hash(self.model_dump(exclude={"hash"}))

    def model_post_init(self, __context: Any) -> None:
        if not self.hash:
            self.hash = self.compute_hash()


class RuntimeCapability(BaseModel):
    id: str = Field(default_factory=new_id)
    host_id: str
    name: str                            # e.g. symbolic_sympy, numerical_numpy
    state: CapabilityState = CapabilityState.DETECTED
    runtime_profile_hash: str = ""
    self_test_suite: str = ""
    self_test_result: dict[str, Any] = Field(default_factory=dict)
    validated_at: datetime | None = None
    validation_ttl_hours: int = 24 * 14
    supported_precision: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    def validation_expired(self, now: datetime) -> bool:
        if self.validated_at is None:
            return True
        return (now - self.validated_at).total_seconds() > self.validation_ttl_hours * 3600


class JobRequirements(BaseModel):
    #: Capability tags a host must have validated to run this job.  Empty
    #: means "any validated host" — the platform does not invent a
    #: requirement for work whose domain it does not know.
    capabilities: list[str] = Field(default_factory=list)
    minimum_cpu_threads: int = 1
    minimum_memory_gb: float = 1.0
    minimum_vram_gb: float = 0.0
    minimum_scratch_gb: float = 1.0
    architectures: list[str] = Field(default_factory=list)  # empty = any
    precision: str = "float64"


class PlacementPolicy(BaseModel):
    strategy: str = "prefer_local"
    fallback: str | None = "any_eligible_worker"
    tag: str | None = None
    host_id: str | None = None
    worker_instance_id: str | None = None
    exclude_hosts: list[str] = Field(default_factory=list)
    exclude_original_host: bool = False


class RetryPolicy(BaseModel):
    max_attempts: int = 3
    exclude_failed_hosts: bool = True


class Job(BaseModel):
    id: str = Field(default_factory=new_id)
    experiment_id: str | None = None
    campaign_id: str | None = None
    job_type: str                        # e.g. metric_experiment
    payload: dict[str, Any] = Field(default_factory=dict)
    runtime_profile_hash: str = ""
    requirements: JobRequirements
    placement: PlacementPolicy = Field(default_factory=PlacementPolicy)
    priority: int = 0
    retry_policy: RetryPolicy = Field(default_factory=RetryPolicy)
    verification_of_job_id: str | None = None   # anti-affinity source
    status: JobState = JobState.PENDING
    created_at: datetime = Field(default_factory=utcnow)


class ExecutionAttempt(BaseModel):
    id: str = Field(default_factory=new_id)
    job_id: str
    worker_host_id: str
    worker_instance_id: str | None = None
    lease_id: str = ""
    runtime_profile_hash: str = ""
    status: AttemptState = AttemptState.CREATED
    started_at: datetime | None = None
    ended_at: datetime | None = None
    resource_request: dict[str, float] = Field(default_factory=dict)
    peak_usage: dict[str, float] = Field(default_factory=dict)
    bundle_ref: str | None = None
    failure_category: str | None = None
    failure_evidence: dict[str, Any] = Field(default_factory=dict)
    provenance: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utcnow)


class JobLease(BaseModel):
    id: str = Field(default_factory=new_id)
    job_id: str
    attempt_id: str
    worker_host_id: str
    resources: dict[str, float] = Field(default_factory=dict)
    status: LeaseState = LeaseState.OFFERED
    issued_at: datetime = Field(default_factory=utcnow)
    expires_at: datetime | None = None
    renewed_at: datetime | None = None
    rejection_reason: dict[str, Any] | None = None


class AgentEvent(BaseModel):
    id: str = Field(default_factory=new_id)
    host_id: str
    attempt_id: str | None = None
    category: str                        # enrollment|lease|execution|security|...
    event_type: str
    severity: str = "info"
    payload: dict[str, Any] = Field(default_factory=dict)
    sequence: int = 0
    timestamp: datetime = Field(default_factory=utcnow)


class EnrollmentToken(BaseModel):
    id: str = Field(default_factory=new_id)
    token_hash: str                      # sha256; plaintext never stored
    scopes: list[str] = Field(default_factory=lambda: ["worker"])
    created_at: datetime = Field(default_factory=utcnow)
    expires_at: datetime
    used_at: datetime | None = None
    used_by_host_id: str | None = None
    revoked: bool = False
