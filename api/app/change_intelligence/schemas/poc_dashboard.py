"""Read-only view of Change Intelligence analysis for the POC screen.

These models copy fields from Modules 1–12. They do not score risk or readiness.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class PocNamedRef(BaseModel):
    id: str
    name: str


class PocFileChange(BaseModel):
    path: str
    change_type: str
    additions: int
    deletions: int
    summary: str | None = None


class PocTaskView(BaseModel):
    task_id: str | None = None
    title: str | None = None
    description: str | None = None
    category: str | None = None
    mapping_status: str | None = None
    mapping_method: str | None = None
    mapping_explanation: str | None = None
    explicit_mapping: bool = False


class PocScopeView(BaseModel):
    within_scope: str | None = None
    summary: str | None = None
    out_of_scope_paths: list[str] = Field(default_factory=list)
    in_scope_paths: list[str] = Field(default_factory=list)
    partially_related_paths: list[str] = Field(default_factory=list)
    uncertain_paths: list[str] = Field(default_factory=list)
    requirements_covered: list[str] = Field(default_factory=list)
    requirements_not_covered: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    other_tasks: list[str] = Field(default_factory=list)
    declared_task_dependencies: list[str] = Field(default_factory=list)


class PocDependencyEdge(BaseModel):
    changed_path: str | None = None
    relationship: str
    impacted_path: str
    explanation: str


class PocUnresolvedDependency(BaseModel):
    label: str
    source_file_path: str | None = None
    resolution_status: str | None = None
    explanation: str


class PocImpactView(BaseModel):
    available: bool = False
    explanation: str | None = None
    edges: list[PocDependencyEdge] = Field(default_factory=list)
    unresolved: list[PocUnresolvedDependency] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class PocRiskDimension(BaseModel):
    dimension: str
    score: float | None = None
    scored: bool = False
    status: str
    explanation: str
    reasons: list[str] = Field(default_factory=list)


class PocRiskView(BaseModel):
    available: bool = False
    level: str | None = None
    score: float | None = None
    explanation: str | None = None
    coverage_ratio: float | None = None
    coverage_explanation: str | None = None
    meets_minimum_coverage: bool | None = None
    unscored_dimensions: list[str] = Field(default_factory=list)
    dimensions: list[PocRiskDimension] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class PocTestView(BaseModel):
    recommendation_id: str
    name: str
    priority: str | None = None
    reason: str
    related_files: list[str] = Field(default_factory=list)
    executed: bool | None = None
    execution_label: str
    observed_result: str | None = None
    traceability_status: str | None = None


class PocCheckView(BaseModel):
    name: str
    requirement: str
    execution_status: str
    observed_result: str
    identity_status: str
    workflow_name: str | None = None
    source_url: str | None = None
    run_id: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None


class PocValidationView(BaseModel):
    available: bool = False
    explanation: str | None = None
    checks: list[PocCheckView] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class PocReadinessItem(BaseModel):
    title: str
    detail: str


class PocReadinessView(BaseModel):
    available: bool = False
    status: str | None = None
    summary: str | None = None
    explanation: str | None = None
    blockers: list[PocReadinessItem] = Field(default_factory=list)
    conditions: list[PocReadinessItem] = Field(default_factory=list)
    missing_evidence: list[PocReadinessItem] = Field(default_factory=list)
    rationale: list[str] = Field(default_factory=list)


class PocReportFact(BaseModel):
    name: str
    value: str | None = None
    items: list[str] = Field(default_factory=list)


class PocReportSection(BaseModel):
    section_id: str
    title: str
    present: bool
    evidence_accepted: bool
    summary: str
    facts: list[PocReportFact] = Field(default_factory=list)


class PocModelItem(BaseModel):
    kind: str
    statement: str
    reference: str


class PocModelModule(BaseModel):
    module: str
    title: str
    status: str
    model_calls: int = 0
    items: list[PocModelItem] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class PocModelExplanations(BaseModel):
    """Grounded model explanations. Not decisions, and not part of the Module 12 report."""

    available: bool = False
    provider: str | None = None
    model: str | None = None
    model_calls: int = 0
    notice: str | None = None
    modules: list[PocModelModule] = Field(default_factory=list)
    error: str | None = None


class PocStageNote(BaseModel):
    name: str
    execution_status: str
    identity_status: str | None = None
    reason: str | None = None


class PocPullRequest(BaseModel):
    id: str
    pull_request_number: int
    title: str
    repository_name: str
    source_branch: str | None = None
    target_branch: str | None = None
    base_revision: str | None = None
    head_revision: str | None = None
    author: str | None = None
    created_at: datetime | None = None
    state: str | None = None
    organization_id: str | None = None
    organization_name: str | None = None
    team_id: str | None = None
    team_name: str | None = None
    project_id: str | None = None
    project_name: str | None = None
    employee_id: str | None = None
    employee_name: str | None = None
    task_id: str | None = None
    task_title: str | None = None
    files_changed: int = 0
    lines_added: int = 0
    lines_deleted: int = 0
    readiness_status: str | None = None
    risk_level: str | None = None
    risk_score: float | None = None
    analyzed_at: datetime | None = None
    files: list[PocFileChange] = Field(default_factory=list)
    task: PocTaskView = Field(default_factory=PocTaskView)
    scope: PocScopeView = Field(default_factory=PocScopeView)
    change_summary: str | None = None
    impact: PocImpactView = Field(default_factory=PocImpactView)
    risk: PocRiskView = Field(default_factory=PocRiskView)
    tests: list[PocTestView] = Field(default_factory=list)
    validation: PocValidationView = Field(default_factory=PocValidationView)
    readiness: PocReadinessView = Field(default_factory=PocReadinessView)
    report_sections: list[PocReportSection] = Field(default_factory=list)
    stages: list[PocStageNote] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    model_explanations: PocModelExplanations = Field(default_factory=PocModelExplanations)


class PocDashboardResponse(BaseModel):
    generated_at: datetime | None = None
    data_source: str
    hierarchy_notes: list[str] = Field(default_factory=list)
    pull_requests: list[PocPullRequest] = Field(default_factory=list)
