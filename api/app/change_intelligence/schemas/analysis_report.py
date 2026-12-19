"""Module 12 analysis-report contracts. Internal only; no HTTP route."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import Field

from app.change_intelligence.schemas.analysis import CodeChangeAnalysisResponse
from app.change_intelligence.schemas.context import AnalysisContext, CanonicalContext
from app.change_intelligence.schemas.readiness import ReadinessDecisionResult
from app.change_intelligence.schemas.repository_impact import UnifiedImpactAnalysisResult
from app.change_intelligence.schemas.risk import ChangeRiskAssessment
from app.change_intelligence.schemas.semantic_scope import ScopeAssessmentTrace
from app.change_intelligence.schemas.test_pipeline import TestRecommendationPipelineResult
from app.change_intelligence.schemas.validation_evidence import ValidationEvidenceResult

PAGE_LIMIT_DEFAULT = 20
PAGE_LIMIT_MAX = 100


class StageExecutionStatus(StrEnum):
    """How a stage was executed. Distinct from identity acceptance."""

    COMPLETED = "completed"
    FAILED = "failed"
    BLOCKED = "blocked"
    NOT_EXECUTED = "not_executed"
    NOT_SUPPLIED = "not_supplied"


class StageExecutionRecord(CanonicalContext):
    """Persisted execution outcome for one stage.

    ``identity_status`` still uses the Module 12 identity vocabulary.
    A failed or blocked stage is not represented by an identity status.
    """

    name: str = Field(min_length=1)
    execution_status: StageExecutionStatus
    identity_status: str = Field(min_length=1)
    reason: str | None = None
    blocked_by: str | None = None


class ReportFact(CanonicalContext):
    """One fact copied from an upstream result."""

    name: str = Field(min_length=1)
    value: str | None = None
    items: list[str] = Field(default_factory=list)


class ReportSection(CanonicalContext):
    """Structured report section. Summaries are copied from upstream fields."""

    section_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    source_stage: str = Field(min_length=1)
    present: bool
    evidence_accepted: bool
    summary: str = Field(min_length=1)
    facts: list[ReportFact] = Field(default_factory=list)


class ReportStageRecord(CanonicalContext):
    module: str = Field(min_length=1)
    name: str = Field(min_length=1)
    present: bool
    result_id: str | None = None
    schema_version: str | None = None
    status: str | None = None
    identity_status: str = Field(min_length=1)
    section_status: str = Field(min_length=1)
    evidence_accepted: bool = False
    evidence_digest: str | None = None


class AnalysisReportRequest(CanonicalContext):
    """Precomputed Module 1–11 results. There is no switch that runs them."""

    repository_id: str = Field(min_length=1)
    base_revision: str = Field(min_length=1)
    head_revision: str = Field(min_length=1)
    pull_request_id: str | None = None
    pull_request_number: int | None = Field(default=None, ge=1)
    task_id: str | None = None
    generated_at: datetime | None = None
    context: AnalysisContext | None = None
    code_change: CodeChangeAnalysisResponse | None = None
    impact: UnifiedImpactAnalysisResult | None = None
    risk: ChangeRiskAssessment | None = None
    tests: TestRecommendationPipelineResult | None = None
    validation: ValidationEvidenceResult | None = None
    readiness: ReadinessDecisionResult | None = None
    # None means the service derives sections from the supplied results.
    report_sections: list[ReportSection] | None = None
    stage_executions: list[StageExecutionRecord] | None = None


class AnalysisReportSnapshot(CanonicalContext):
    schema_version: str = "12.0"
    snapshot_id: str = Field(min_length=1)
    analysis_id: str = Field(min_length=1)
    content_hash: str = Field(min_length=64, max_length=64)
    generated_at: datetime
    repository_id: str = Field(min_length=1)
    pull_request_id: str | None = None
    pull_request_number: int | None = None
    base_revision: str = Field(min_length=1)
    head_revision: str = Field(min_length=1)
    task_id: str | None = None
    stages: list[ReportStageRecord]
    readiness_status: str | None = None
    completeness: str = Field(min_length=1)
    limitations: list[str] = Field(default_factory=list)
    report_sections: list[ReportSection] = Field(default_factory=list)
    stage_executions: list[StageExecutionRecord] = Field(default_factory=list)
    # Per-AC scope decision trail copied from Module 6 semantic assessments.
    scope_assessment_traces: list[ScopeAssessmentTrace] = Field(default_factory=list)


class AnalysisReportPage(CanonicalContext):
    repository_id: str = Field(min_length=1)
    pull_request_number: int | None = None
    limit: int = Field(ge=1, le=PAGE_LIMIT_MAX)
    offset: int = Field(ge=0)
    total: int = Field(ge=0)
    snapshots: list[AnalysisReportSnapshot]


class ReportComparison(CanonicalContext):
    left_snapshot_id: str
    right_snapshot_id: str
    repository_id: str
    pull_request_id: str | None = None
    pull_request_number: int | None = None
    task_id: str | None = None
    revision_changed: bool
    analysis_changed: bool
    content_differs: bool
    unchanged: bool
    evidence_changed: bool
    readiness_changed: bool
    risk_changed: bool
    left_base_revision: str
    right_base_revision: str
    left_head_revision: str
    right_head_revision: str
    changed_stages: list[str] = Field(default_factory=list)
    summary: str = Field(min_length=1)
