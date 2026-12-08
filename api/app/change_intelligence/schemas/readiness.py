"""Module 11 — Readiness & Decision Engine contracts.

A deterministic, explainable readiness decision over existing Change
Intelligence outputs. Readiness is a decision based on the evidence available
— it is **not** a guarantee of production safety, a merge, an approval, or a
deployment. No action is ever executed.

Consumed contracts (reused verbatim, never re-derived):

* Modules 1–3: ``AnalysisContext`` (incl. Phase 3.2 ``mapping_projections``)
* Modules 4–6: ``CodeChangeAnalysisResponse``
* Module 7:   ``UnifiedImpactAnalysisResult``
* Module 8:   ``ChangeRiskAssessment``
* Module 9:   ``TestRecommendationPipelineResult``
* Module 10:  ``ValidationEvidenceResult``
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal, Protocol, runtime_checkable

from pydantic import Field

from app.change_intelligence.schemas.analysis import CodeChangeAnalysisResponse
from app.change_intelligence.schemas.context import (
    AnalysisContext,
    CanonicalContext,
    CompletenessStatus,
)
from app.change_intelligence.schemas.repository_impact import (
    UnifiedImpactAnalysisResult,
)
from app.change_intelligence.schemas.risk import (
    ChangeRiskAssessment,
    RiskConfidence,
    RiskLevel,
)
from app.change_intelligence.schemas.test_pipeline import (
    TestRecommendationPipelineResult,
)
from app.change_intelligence.schemas.test_recommendation import (
    TestRecommendationPriority,
)
from app.change_intelligence.schemas.validation_evidence import ValidationEvidenceResult

# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------


class ReadinessStatus(StrEnum):
    READY = "ready"
    CONDITIONALLY_READY = "conditionally_ready"
    NOT_READY = "not_ready"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class ReadinessDimension(StrEnum):
    MAPPING_CONTEXT = "mapping_context"
    SCOPE = "scope"
    IMPACT = "impact"
    RISK = "risk"
    TESTS = "tests"
    VALIDATION = "validation"


class DimensionReadinessStatus(StrEnum):
    READY = "ready"
    CONDITIONAL = "conditional"
    BLOCKED = "blocked"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class ReadinessSourceModule(StrEnum):
    CONTEXT_MAPPING = "context_mapping"  # Modules 1–3
    CODE_CHANGE_ANALYSIS = "code_change_analysis"  # Modules 4–6
    IMPACT_ANALYSIS = "impact_analysis"  # Module 7 (Phase 5.3/5.4)
    RISK_ASSESSMENT = "risk_assessment"  # Module 8 (Phase 5.5)
    TEST_RECOMMENDATION = "test_recommendation"  # Module 9 (Phase 5.6)
    VALIDATION_EVIDENCE = "validation_evidence"  # Module 10
    READINESS_REQUEST = "readiness_request"


class BlockerSeverity(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"


class MissingEvidenceKind(StrEnum):
    MISSING = "missing"
    UNAVAILABLE = "unavailable"
    UPSTREAM_FAILED = "upstream_failed"
    INCOMPLETE = "incomplete"
    IDENTITY_MISMATCH = "identity_mismatch"
    IDENTITY_UNVERIFIABLE = "identity_unverifiable"
    CONFLICTING = "conflicting"
    AMBIGUOUS = "ambiguous"
    EXECUTION_UNKNOWN = "execution_unknown"


class SourceIdentityStatus(StrEnum):
    MATCHED = "matched"
    REPOSITORY_MISMATCH = "repository_mismatch"
    PULL_REQUEST_MISMATCH = "pull_request_mismatch"
    REVISION_MISMATCH = "revision_mismatch"
    REVISION_UNVERIFIABLE = "revision_unverifiable"
    NOT_SUPPLIED = "not_supplied"


# ---------------------------------------------------------------------------
# Policy
# ---------------------------------------------------------------------------


class ReadinessPolicy(CanonicalContext):
    """Centralized, code-level readiness policy (no rules engine).

    These are Module 11 defaults — not upstream thresholds. Upstream risk
    weights/bands and test priorities are consumed, never changed.
    """

    policy_version: str = Field(default="11.0-default", min_length=1)
    # Risk (Module 8): which existing levels block / need review.
    risk_blocking_levels: list[RiskLevel] = Field(
        default_factory=lambda: [RiskLevel.CRITICAL]
    )
    # A blocking risk level only blocks when upstream confidence is at least
    # one of these; otherwise it becomes a human-review condition.
    risk_blocking_confidences: list[RiskConfidence] = Field(
        default_factory=lambda: [RiskConfidence.HIGH, RiskConfidence.MEDIUM]
    )
    risk_review_levels: list[RiskLevel] = Field(
        default_factory=lambda: [RiskLevel.HIGH]
    )
    risk_warning_levels: list[RiskLevel] = Field(
        default_factory=lambda: [RiskLevel.MEDIUM]
    )
    # Tests (Module 9/10): priorities whose recommendations need execution evidence.
    recommendation_priorities_requiring_evidence: list[TestRecommendationPriority] = (
        Field(
            default_factory=lambda: [
                TestRecommendationPriority.P0,
                TestRecommendationPriority.P1,
            ]
        )
    )
    # Mapping (Modules 1–3): a usable PR→task association is required.
    require_task_mapping: bool = True
    # Validation (Module 10): required-check configuration must be known.
    require_required_check_configuration: bool = True
    # Scope (Modules 4–6): an overall out-of-scope classification blocks.
    out_of_scope_blocks: bool = True
    # Phase 8.3: surface semantic contradiction / partial fulfilment as conditions
    # only. Missing semantic evidence never becomes a blocker or failure by itself.
    semantic_scope_conditions: bool = True


def default_readiness_policy() -> ReadinessPolicy:
    return ReadinessPolicy()


# ---------------------------------------------------------------------------
# Decision items
# ---------------------------------------------------------------------------


class ReadinessBlocker(CanonicalContext):
    blocker_id: str = Field(min_length=1)
    dimension: ReadinessDimension
    category: str = Field(min_length=1)
    severity: BlockerSeverity
    description: str = Field(min_length=1)
    blocking_reason: str = Field(min_length=1)
    source_module: ReadinessSourceModule
    source_result_id: str | None = None
    source_evidence_ids: list[str] = Field(default_factory=list)
    suggested_action: str = Field(min_length=1)


class ReadinessCondition(CanonicalContext):
    condition_id: str = Field(min_length=1)
    dimension: ReadinessDimension
    category: str = Field(min_length=1)
    description: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    requires_human_review: bool = False
    source_module: ReadinessSourceModule
    source_result_id: str | None = None
    source_evidence_ids: list[str] = Field(default_factory=list)
    recommended_action: str = Field(min_length=1)


class ReadinessWarning(CanonicalContext):
    warning_id: str = Field(min_length=1)
    dimension: ReadinessDimension
    category: str = Field(min_length=1)
    description: str = Field(min_length=1)
    source_module: ReadinessSourceModule
    source_result_id: str | None = None
    source_evidence_ids: list[str] = Field(default_factory=list)


class ReadinessMissingEvidence(CanonicalContext):
    """Evidence whose absence, failure, mismatch, or contradiction prevents a
    reliable determination. Never interpreted as a pass."""

    missing_id: str = Field(min_length=1)
    dimension: ReadinessDimension
    kind: MissingEvidenceKind
    category: str = Field(min_length=1)
    description: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    source_module: ReadinessSourceModule
    source_result_id: str | None = None
    source_evidence_ids: list[str] = Field(default_factory=list)
    suggested_action: str = Field(min_length=1)


class DimensionReadiness(CanonicalContext):
    dimension: ReadinessDimension
    status: DimensionReadinessStatus
    summary: str = Field(min_length=1)
    evidence_completeness: CompletenessStatus
    findings: list[str] = Field(default_factory=list)
    blocker_ids: list[str] = Field(default_factory=list)
    condition_ids: list[str] = Field(default_factory=list)
    warning_ids: list[str] = Field(default_factory=list)
    missing_evidence_ids: list[str] = Field(default_factory=list)
    source_module: ReadinessSourceModule
    source_result_ids: list[str] = Field(default_factory=list)
    source_evidence_ids: list[str] = Field(default_factory=list)


class SourceProvenance(CanonicalContext):
    source_module: ReadinessSourceModule
    supplied: bool
    generated_by_service: bool = False
    result_id: str | None = None
    schema_version: str | None = None
    repository_id: str | None = None
    pull_request_number: int | None = None
    base_revision: str | None = None
    revision: str | None = None
    identity_status: SourceIdentityStatus
    upstream_status: str | None = None
    explanation: str = Field(min_length=1)


# ---------------------------------------------------------------------------
# Request / result
# ---------------------------------------------------------------------------


class ReadinessDecisionRequest(CanonicalContext):
    repository_id: str = Field(min_length=1)
    base_revision: str = Field(min_length=1)
    head_revision: str = Field(min_length=1)
    pull_request_number: int | None = Field(default=None, ge=1)
    task_id: str | None = None
    # Precomputed upstream results (preferred; reused verbatim).
    context: AnalysisContext | None = None
    code_change: CodeChangeAnalysisResponse | None = None
    impact: UnifiedImpactAnalysisResult | None = None
    risk: ChangeRiskAssessment | None = None
    tests: TestRecommendationPipelineResult | None = None
    validation: ValidationEvidenceResult | None = None
    # When True, the service obtains missing results from existing upstream
    # services (never reimplementing them). Failures are recorded explicitly.
    run_missing_stages: bool = False
    policy: ReadinessPolicy | None = None


class ReadinessDecisionResult(CanonicalContext):
    schema_version: Literal["11.0"] = "11.0"
    decision_id: str = Field(min_length=1)
    repository_id: str = Field(min_length=1)
    pull_request_number: int | None = None
    base_revision: str = Field(min_length=1)
    head_revision: str = Field(min_length=1)
    task_id: str | None = None
    status: ReadinessStatus
    summary: str = Field(min_length=1)
    rationale: list[str] = Field(default_factory=list)
    dimensions: list[DimensionReadiness] = Field(default_factory=list)
    blockers: list[ReadinessBlocker] = Field(default_factory=list)
    conditions: list[ReadinessCondition] = Field(default_factory=list)
    warnings: list[ReadinessWarning] = Field(default_factory=list)
    missing_evidence: list[ReadinessMissingEvidence] = Field(default_factory=list)
    provenance: list[SourceProvenance] = Field(default_factory=list)
    # Upstream confidence / coverage passed through unchanged — kept separate
    # from the readiness status. No derived decision confidence is invented.
    upstream_confidence: dict[str, str] = Field(default_factory=dict)
    upstream_evidence_coverage: dict[str, str] = Field(default_factory=dict)
    policy: ReadinessPolicy
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)
    claims_production_safety: Literal[False] = False
    performs_automatic_actions: Literal[False] = False


@runtime_checkable
class ReadinessDecisionEngine(Protocol):
    async def decide(
        self, request: ReadinessDecisionRequest
    ) -> ReadinessDecisionResult: ...
