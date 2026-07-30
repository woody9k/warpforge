"""Structured output schemas for model responses.

Every model output must validate against one of these before SAGE acts on it
(spec §15: "Never guess from malformed prose").  A schema failure produces a
failed ModelRun in the coordinator — the prose is never salvaged.  These are
deliberately minimal, structured, and free of any free-text "reasoning" field:
we persist concise decisions, not hidden chain-of-thought.
"""

from __future__ import annotations

from typing import Literal

from typing import Any

from pydantic import BaseModel, Field


class PredictionSpec(BaseModel):
    observable: str
    direction: str  # "increase" | "decrease" | "unchanged" | numeric relation
    falsification_condition: str


class PlannerOutput(BaseModel):
    """Planner → a falsifiable hypothesis (architecture spec §6, §8)."""

    statement: str
    rationale: str
    predictions: list[PredictionSpec] = Field(min_length=1)
    observables: list[str] = Field(min_length=1)
    required_validations: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)


class PlanStepSpec(BaseModel):
    """One arm of an experiment.

    The platform reads only ``kind`` and ``domain``; everything a domain
    needs to run the arm lives in ``payload``, which the platform never
    looks inside.  That is what lets a plan describe a pendulum release or
    a metric evaluation without the loop knowing either.
    """

    #: "baseline" | "candidate".  "mutation" is accepted as the pre-P-4
    #: spelling of "candidate" so stored plans keep executing.
    kind: str
    #: Plugin id supplying the experiment protocol.  Optional when exactly
    #: one is installed; required when several are.
    domain: str | None = None
    #: Domain-opaque arm content.
    payload: dict[str, Any] = Field(default_factory=dict)

    #: _compat_ (pre-P-4): domain fields that used to live at the top level.
    #: Populated plans still work — sage_protocol folds these into `payload`
    #: when it is absent.  Remove once no stored plan uses them.
    metric_hash: str | None = None
    configuration_id: str | None = None
    matter_version: str | None = None
    mutation_operator: str | None = None
    mutation_target: str | None = None
    parameters: dict[str, float] = Field(default_factory=dict)


class DesignerOutput(BaseModel):
    """Designer → a concrete, valid plan (no arbitrary code)."""

    rationale: str
    steps: list[PlanStepSpec] = Field(min_length=1)
    baselines: list[str] = Field(default_factory=list)
    comparison_strategy: str
    validations: list[str] = Field(min_length=1)
    estimated_cpu_core_hours: float = Field(ge=0.0)


class ComparisonRow(BaseModel):
    observable: str
    baseline_value: str
    candidate_value: str
    delta: str
    within_tolerance: bool


class AnalystOutput(BaseModel):
    """Analyst → observation vs interpretation, each linked to evidence."""

    summary: str
    comparisons: list[ComparisonRow] = Field(default_factory=list)
    observations: list[str] = Field(default_factory=list)
    interpretations: list[str] = Field(default_factory=list)
    anomalies: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)


class SkepticFinding(BaseModel):
    category: str  # coordinate_artifact, resolution, proxy_exploit, energy_account, ...
    statement: str
    severity: str  # "veto" | "major" | "minor"
    proposed_counter_test: str = ""


class SkepticOutput(BaseModel):
    """Skeptic → attempts to falsify; a veto blocks promotion."""

    verdict: str  # "veto" | "concerns" | "clear"
    findings: list[SkepticFinding] = Field(default_factory=list)


class ArchivistOutput(BaseModel):
    """Archivist → a concise, evidence-referencing program summary."""

    summary: str
    negative_results: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)


class ManagerOutput(BaseModel):
    """Manager → one bounded campaign-management decision.

    ``action`` is a closed vocabulary; anything else fails validation.  The
    manager recommends — enactment (and any approval) happens in the runtime.
    """

    action: Literal["continue", "pause", "stop", "reprioritize", "branch",
                    "retry"]
    reason: str
    reallocations: list[str] = Field(default_factory=list)


#: Role name → the schema its structured output must satisfy.  Every role is
#: schema-validated (spec §15); there is no free-form role.
ROLE_OUTPUT_SCHEMAS: dict[str, type[BaseModel]] = {
    "planner": PlannerOutput,
    "designer": DesignerOutput,
    "analyst": AnalystOutput,
    "skeptic": SkepticOutput,
    "archivist": ArchivistOutput,
    "manager": ManagerOutput,
}
