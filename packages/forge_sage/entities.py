"""SAGE domain entities — the canonical scientific-orchestration vocabulary.

Pure Pydantic models shared by the coordinator runtime, API, and MCP adapter.
Persistence (SQLAlchemy) mirrors these but lives in
``apps/coordinator/store.py``; this package imports no app or DB code.

Design rules encoded here (architecture spec §8, engineering prompt §1):

* Mutable scientific entities carry a ``version`` and are versioned rather than
  overwritten — history is never rewritten.
* Model runs, decisions, evidence links, and critiques are append-only
  evidence; their terminal states reject mutation (see ``statemachine``).
* Plans and decisions are content-hashed; a changed plan hash invalidates a
  prior approval.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from forge_domain.entities import content_hash, new_id, utcnow
from forge_sage.budgets import Budget
from forge_sage.claims import ClaimLevel, ClaimStatus
from forge_sage.decisions import DecisionType, decision_hash
from forge_sage.evidence import EvidenceRelationship
from forge_sage.policies import (
    AutonomyPolicy,
    ModelPolicy,
    RiskClass,
    Role,
)
from forge_sage.states import (
    ApprovalStatus,
    ContradictionStatus,
    CritiqueStatus,
    HypothesisStatus,
    ModelRunStatus,
    PlanStatus,
    ProgramStatus,
    ResearchRunState,
)


class ResearchProgram(BaseModel):
    id: str = Field(default_factory=new_id)
    name: str
    description: str = ""
    objective: str
    status: ProgramStatus = ProgramStatus.DRAFT
    owner: str = ""
    policy: AutonomyPolicy = Field(default_factory=AutonomyPolicy)
    model_policy: ModelPolicy = Field(default_factory=ModelPolicy)
    budget: Budget = Field(default_factory=Budget)
    stop_conditions: list[str] = Field(default_factory=list)
    success_conditions: list[str] = Field(default_factory=list)
    current_summary: str = ""
    summary_version: int = 0
    version: int = 1
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class Hypothesis(BaseModel):
    id: str = Field(default_factory=new_id)
    program_id: str
    statement: str
    rationale: str = ""
    predictions: list[str] = Field(default_factory=list)
    falsification_conditions: list[str] = Field(default_factory=list)
    observables: list[str] = Field(default_factory=list)
    required_validations: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    confidence: float = 0.0
    parent_id: str | None = None  # lineage for revisions/branches
    status: HypothesisStatus = HypothesisStatus.PROPOSED
    creator_model_run_id: str | None = None
    version: int = 1
    created_at: datetime = Field(default_factory=utcnow)


class ExperimentPlan(BaseModel):
    id: str = Field(default_factory=new_id)
    program_id: str
    hypothesis_id: str
    rationale: str = ""
    experiment_specs: list[dict[str, Any]] = Field(default_factory=list)
    baselines: list[str] = Field(default_factory=list)
    comparison_strategy: str = ""
    validations: list[str] = Field(default_factory=list)
    resource_estimate: dict[str, float] = Field(default_factory=dict)
    placement: dict[str, Any] = Field(default_factory=dict)
    cost_estimate_usd: float = 0.0
    risk_class: RiskClass = RiskClass.R2_BOUNDED_EXPERIMENT
    approval_required: bool = True
    status: PlanStatus = PlanStatus.DRAFT
    plan_hash: str = ""
    version: int = 1
    created_at: datetime = Field(default_factory=utcnow)

    def compute_hash(self) -> str:
        """Hash the immutable substance of the plan.

        Approval is bound to this hash; any change to specs, baselines,
        validations, comparison, or placement invalidates a prior approval
        (acceptance plan §2: "Changed plan hashes invalidate approval").
        """

        return content_hash(
            self.model_dump(
                include={
                    "program_id", "hypothesis_id", "experiment_specs",
                    "baselines", "comparison_strategy", "validations",
                    "resource_estimate", "placement", "risk_class",
                    "cost_estimate_usd", "approval_required",
                }
            )
        )

    def model_post_init(self, __context: Any) -> None:
        if not self.plan_hash:
            self.plan_hash = self.compute_hash()


class ResearchRun(BaseModel):
    """One persisted iteration of the autonomous-research loop (spec §7/§8)."""

    id: str = Field(default_factory=new_id)
    program_id: str
    iteration: int
    state: ResearchRunState = ResearchRunState.OBSERVE
    active_role: Role | None = None
    policy_version: int = 1
    budget_snapshot: dict[str, Any] = Field(default_factory=dict)
    stop_reason: str | None = None
    state_hash: str = ""
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class ModelRun(BaseModel):
    """Append-only record of one model invocation (spec §8, §17).

    Stores concise structured output, never hidden chain-of-thought.
    """

    id: str = Field(default_factory=new_id)
    program_id: str
    research_run_id: str | None = None
    role: Role
    provider: str
    model: str
    model_version: str
    prompt_path: str = ""
    prompt_hash: str = ""
    schema_version: str = ""
    input_refs: list[str] = Field(default_factory=list)
    #: Why this model served this call (spec §11, "persist every routing
    #: decision"): tier, the rule that selected it, the provider spec, and —
    #: for a quorum participant — the quorum id, size, and this run's index.
    #: Written when the run is created, because a terminal record is immutable.
    routing: dict[str, Any] = Field(default_factory=dict)
    structured_output: dict[str, Any] | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    status: ModelRunStatus = ModelRunStatus.PENDING
    error: str | None = None
    created_at: datetime = Field(default_factory=utcnow)


class DecisionRecord(BaseModel):
    """Append-only, content-hashed decision — the loop's audit spine (§7)."""

    id: str = Field(default_factory=new_id)
    program_id: str
    research_run_id: str | None = None
    decision_type: DecisionType
    summary: str
    alternatives: list[str] = Field(default_factory=list)
    selected_action: str = ""
    rationale: str = ""
    confidence: float = 0.0
    evidence_ids: list[str] = Field(default_factory=list)
    policy_checks: dict[str, Any] = Field(default_factory=dict)
    budget_effect: dict[str, Any] = Field(default_factory=dict)
    #: Model-routing provenance (spec §11).  For a ``model_routing`` decision
    #: this is the routing record itself, or the full quorum report — every
    #: participant's answer plus the code-derived combination outcome.
    routing: dict[str, Any] = Field(default_factory=dict)
    model_run_id: str | None = None
    hash: str = ""
    created_at: datetime = Field(default_factory=utcnow)

    def model_post_init(self, __context: Any) -> None:
        if not self.hash:
            self.hash = decision_hash(self.model_dump(mode="json"))


class EvidenceLink(BaseModel):
    id: str = Field(default_factory=new_id)
    program_id: str
    claim_id: str
    source_type: str  # "experiment" | "validation" | "result" | "bundle"
    source_id: str
    artifact_path: str | None = None
    artifact_checksum: str | None = None
    result_field: str | None = None
    validation_id: str | None = None
    relationship: EvidenceRelationship
    created_at: datetime = Field(default_factory=utcnow)


class Claim(BaseModel):
    id: str = Field(default_factory=new_id)
    program_id: str
    hypothesis_id: str | None = None
    statement: str
    level: ClaimLevel = ClaimLevel.OBSERVATION
    status: ClaimStatus = ClaimStatus.PROPOSED
    confidence: float = 0.0
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    counterevidence_ids: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    required_next_validation: list[str] = Field(default_factory=list)
    creator_model_run_id: str | None = None
    reviewer: str | None = None
    version: int = 1
    created_at: datetime = Field(default_factory=utcnow)


class Critique(BaseModel):
    """A skeptic's challenge — retained even when a human overrides it (§11)."""

    id: str = Field(default_factory=new_id)
    program_id: str
    target_type: str  # "plan" | "claim" | "result"
    target_id: str
    critique_type: str
    statement: str
    severity: str  # "veto" | "major" | "minor"
    proposed_counter_test: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    status: CritiqueStatus = CritiqueStatus.OPEN
    creator_model_run_id: str | None = None
    created_at: datetime = Field(default_factory=utcnow)


class ApprovalRequest(BaseModel):
    id: str = Field(default_factory=new_id)
    program_id: str
    action: str
    target_type: str
    target_id: str
    target_hash: str = ""  # e.g. plan_hash — approval binds to this
    reason: str = ""
    risk_class: RiskClass = RiskClass.R2_BOUNDED_EXPERIMENT
    estimated_cost_usd: float = 0.0
    requester_model_run_id: str | None = None
    decision_maker: str | None = None
    status: ApprovalStatus = ApprovalStatus.PENDING
    notes: str = ""
    expires_at: datetime | None = None
    created_at: datetime = Field(default_factory=utcnow)
    decided_at: datetime | None = None


class ContradictionRecord(BaseModel):
    id: str = Field(default_factory=new_id)
    program_id: str
    claim_a_id: str
    claim_b_id: str
    severity: str = "major"
    detected_evidence_ids: list[str] = Field(default_factory=list)
    status: ContradictionStatus = ContradictionStatus.OPEN
    skeptic_resolution: str = ""
    created_at: datetime = Field(default_factory=utcnow)
