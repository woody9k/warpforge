"""forge_sage — pure domain layer for SAGE (Scientific Agentic Guidance and
Experimentation), the v0.4 autonomous-research orchestration layer.

SAGE chooses what to investigate; Warp Forge decides what is valid.  This
package holds only pure entities, state machines, policy predicates, and the
tool/prompt/schema vocabulary — no application, DB, network, or model-provider
code (those live under ``apps/`` and are wired in later phases).
"""

from forge_sage.budgets import (
    Budget,
    BudgetExceeded,
    BudgetLimits,
    BudgetUsage,
    can_afford,
    charge,
    exceeded,
    within_concurrency,
)
from forge_sage.claims import (
    ClaimLevel,
    ClaimStatus,
    DEFAULT_REPEAT_ABSOLUTE_TOLERANCE,
    DEFAULT_REPEAT_RELATIVE_TOLERANCE,
    INCREMENTAL_REQUIREMENTS,
    LEVEL_REQUIREMENTS,
    PromotionError,
    assert_can_promote,
    cumulative_requirements,
    missing_requirements,
    requirements_for,
)
from forge_sage.decisions import DecisionType, decision_hash
from forge_sage.entities import (
    ApprovalRequest,
    Claim,
    ContradictionRecord,
    Critique,
    DecisionRecord,
    EvidenceLink,
    ExperimentPlan,
    Hypothesis,
    ModelRun,
    ResearchProgram,
    ResearchRun,
)
from forge_sage.evidence import (
    EvidenceRelationship,
    has_supporting_evidence,
    is_counter,
    is_supporting,
)
from forge_sage.policies import (
    ALWAYS_HUMAN_RISK,
    AutonomyLevel,
    AutonomyPolicy,
    ModelPolicy,
    RiskClass,
    Role,
    level_permits_submission,
    metric_allowed,
    mutation_allowed,
    requires_human_approval,
)
from forge_sage.prompts import ROLE_PROMPT_PATHS, PromptTemplate, build_prompt_template
from forge_sage.routing import (
    MIN_QUORUM_SIZE,
    QUORUM_CAPABLE_ROLES,
    QUORUM_PROJECTIONS,
    QUORUM_RULE_ID,
    QuorumOutcome,
    QuorumParticipant,
    QuorumPosition,
    QuorumReport,
    RoutingError,
    RoutingTier,
    combine_quorum,
    project_decision,
    projection_hash,
    routing_reason,
    tier_for_role,
)
from forge_sage.schemas import (
    AnalystOutput,
    ArchivistOutput,
    DesignerOutput,
    ManagerOutput,
    PlannerOutput,
    ROLE_OUTPUT_SCHEMAS,
    SkepticOutput,
)
from forge_sage.statemachine import (
    IllegalTransition,
    is_terminal,
    terminal_values,
    transition,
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
from forge_sage.tools import (
    TOOL_REGISTRY,
    ToolKind,
    ToolNotPermitted,
    ToolSpec,
    assert_role_can_use,
    get_tool,
    role_can_use,
    tools_for_role,
)

__all__ = [
    # budgets
    "Budget", "BudgetExceeded", "BudgetLimits", "BudgetUsage",
    "can_afford", "charge", "exceeded", "within_concurrency",
    # claims
    "ClaimLevel", "ClaimStatus", "DEFAULT_REPEAT_ABSOLUTE_TOLERANCE",
    "DEFAULT_REPEAT_RELATIVE_TOLERANCE",
    "INCREMENTAL_REQUIREMENTS", "LEVEL_REQUIREMENTS",
    "PromotionError", "assert_can_promote", "cumulative_requirements",
    "missing_requirements", "requirements_for",
    # decisions
    "DecisionType", "decision_hash",
    # entities
    "ApprovalRequest", "Claim", "ContradictionRecord", "Critique",
    "DecisionRecord", "EvidenceLink", "ExperimentPlan", "Hypothesis",
    "ModelRun", "ResearchProgram", "ResearchRun",
    # evidence
    "EvidenceRelationship", "has_supporting_evidence", "is_counter", "is_supporting",
    # policies
    "ALWAYS_HUMAN_RISK", "AutonomyLevel", "AutonomyPolicy", "ModelPolicy",
    "RiskClass", "Role", "level_permits_submission", "metric_allowed",
    "mutation_allowed", "requires_human_approval",
    # prompts
    "ROLE_PROMPT_PATHS", "PromptTemplate", "build_prompt_template",
    # routing
    "MIN_QUORUM_SIZE", "QUORUM_CAPABLE_ROLES", "QUORUM_PROJECTIONS",
    "QUORUM_RULE_ID", "QuorumOutcome", "QuorumParticipant", "QuorumPosition",
    "QuorumReport", "RoutingError", "RoutingTier", "combine_quorum",
    "project_decision", "projection_hash", "routing_reason", "tier_for_role",
    # schemas
    "AnalystOutput", "ArchivistOutput", "DesignerOutput", "ManagerOutput",
    "PlannerOutput", "ROLE_OUTPUT_SCHEMAS", "SkepticOutput",
    # statemachine
    "IllegalTransition", "is_terminal", "terminal_values", "transition",
    # states
    "ApprovalStatus", "ContradictionStatus", "CritiqueStatus",
    "HypothesisStatus", "ModelRunStatus", "PlanStatus", "ProgramStatus",
    "ResearchRunState",
    # tools
    "TOOL_REGISTRY", "ToolKind", "ToolNotPermitted", "ToolSpec",
    "assert_role_can_use", "get_tool", "role_can_use", "tools_for_role",
]
