"""Read-only view of Change Intelligence analysis for the POC screen.

These models copy fields from Modules 1–12. They do not score risk or readiness.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.change_intelligence.schemas.requirement_evidence import (
    RequirementInspectionDiagnostics,
)

ImpactStatus = Literal["complete", "partial", "insufficient_evidence", "unavailable"]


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


class PocChangedSymbol(BaseModel):
    name: str
    kind: str
    change: str


class PocRequirementMatch(BaseModel):
    statement: str
    shared_terms: list[str] = Field(default_factory=list)


class PocFileScope(BaseModel):
    """Module 5 classification of one changed file, with the evidence it used.

    ``matched_requirements`` are term overlaps between the file's path or diff and a
    requirement. They are not proof that the file implements the requirement.
    """

    path: str
    classification: str
    certainty: str
    explanation: str
    matched_requirements: list[PocRequirementMatch] = Field(default_factory=list)
    unmatched_requirements: list[str] = Field(default_factory=list)
    changed_symbols: list[PocChangedSymbol] = Field(default_factory=list)
    commit_messages: list[str] = Field(default_factory=list)
    uncertainty_reasons: list[str] = Field(default_factory=list)


class PocSemanticEvidenceItemView(BaseModel):
    """One presentation-ready evidence fragment for expandable Scope Validation details."""

    kind: str
    role: str  # direct | supporting
    path: str | None = None
    symbol: str | None = None
    excerpt: str | None = None
    novelty: str | None = None
    provenance: str | None = None
    evidence_id: str | None = None
    note: str | None = None


class PocSemanticRequirementView(BaseModel):
    """Human-readable Phase 8.2/8.3 requirement fulfilment row for the PR report."""

    statement: str
    classification: str
    certainty: str
    explanation: str
    source_kind: str | None = None
    # explicit_acceptance_criterion | inferred_from_task
    requirement_origin: str | None = None
    # B1.2: assessment observability (optional; absent on older/deterministic rows).
    # classification remains the final wire value shown to consumers.
    original_classification: str | None = None
    assessment_method: str | None = None
    resolution_reason: str | None = None
    supported_behaviours: list[str] = Field(default_factory=list)
    unsupported_behaviours: list[str] = Field(default_factory=list)
    files: list[str] = Field(default_factory=list)
    symbols: list[str] = Field(default_factory=list)
    direct_evidence: list[str] = Field(default_factory=list)
    indirect_evidence: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    # Stage 3: assertion lines associated with this AC (not test discovery alone).
    assertion_evidence: list[str] = Field(default_factory=list)
    # Stage 4: presentation fields derived from existing assessments/packages.
    expected_behaviour: str | None = None
    actual_behaviour: str | None = None
    pr_contribution: list[str] = Field(default_factory=list)
    preexisting_behaviour: list[str] = Field(default_factory=list)
    already_present_before_pr: list[str] = Field(default_factory=list)
    decision_explanation: str | None = None
    missing_behaviour: list[str] = Field(default_factory=list)
    # Informational judge notes; never block delivery.
    notes: list[str] = Field(default_factory=list)
    # Set when a deterministic consistency check changed the judge's label.
    label_normalisation: str | None = None
    limitations: list[str] = Field(default_factory=list)
    evidence_items: list[PocSemanticEvidenceItemView] = Field(default_factory=list)
    # D1.2: pass-through from RequirementEvidencePackage (None = no package).
    retrieval_complete: bool | None = None
    baseline_complete: bool | None = None
    # Independent inspection/proof states from the evidence package.
    pr_change_inspection_complete: bool | None = None
    baseline_candidate_inspection_complete: bool | None = None
    behavioural_covering_found: bool | None = None
    # None = legacy package / diagnostics not observed; zeros mean observed none.
    inspection_diagnostics: RequirementInspectionDiagnostics | None = None
    assessment_trace: dict | None = None


class PocSemanticScopeView(BaseModel):
    """Additive semantic fulfilment summary. Independent of lexical Module 5/6 labels."""

    available: bool = False
    overall: str | None = None
    summary: str | None = None
    requirements: list[PocSemanticRequirementView] = Field(default_factory=list)
    # Authoritative backend file groups from derive_semantic_file_scope_groups().
    # Frontend must present these; do not re-derive Module 5 lexical lists here.
    in_scope_files: list[str] = Field(default_factory=list)
    partially_in_scope_files: list[str] = Field(default_factory=list)
    out_of_scope_files: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    scope_decision: dict | None = None
    # From scope_decision.fulfilment_summary only (scope_decision.fulfilment_counters).
    fulfilment_counters: dict[str, int] | None = None


class PocScopeView(BaseModel):
    # Deprecated lexical Module 5 copy. Never used for scope decisions.
    within_scope: str | None = None
    scope_verdict: str | None = None
    summary: str | None = None
    task_requirements: list[str] = Field(default_factory=list)
    files: list[PocFileScope] = Field(default_factory=list)
    out_of_scope_paths: list[str] = Field(default_factory=list)
    in_scope_paths: list[str] = Field(default_factory=list)
    partially_related_paths: list[str] = Field(default_factory=list)
    uncertain_paths: list[str] = Field(default_factory=list)
    requirements_covered: list[str] = Field(default_factory=list)
    requirements_not_covered: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    other_tasks: list[str] = Field(default_factory=list)
    declared_task_dependencies: list[str] = Field(default_factory=list)
    # Phase 8.3 additive — requirement-level semantic fulfilment for the report UI.
    semantic: PocSemanticScopeView | None = None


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


class PocImpactGap(BaseModel):
    kind: str
    label: str
    items: list[str] = Field(default_factory=list)
    source_paths: list[str] = Field(default_factory=list)
    explanation: str


class PocImpactView(BaseModel):
    """``status`` comes from Module 7 status, coverage, and traversal.

    ``limitations`` are general method notes and do not by themselves mean
    coverage is partial.
    """

    available: bool = False
    status: ImpactStatus = "unavailable"
    status_explanation: str | None = None
    coverage_gaps: list[PocImpactGap] = Field(default_factory=list)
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
    unscored_reason: str | None = None


class PocRiskView(BaseModel):
    available: bool = False
    level: str | None = None
    score: float | None = None
    explanation: str | None = None
    coverage_ratio: float | None = None
    coverage_explanation: str | None = None
    meets_minimum_coverage: bool | None = None
    unscored_dimensions: list[str] = Field(default_factory=list)
    top_reasons: list[str] = Field(default_factory=list)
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
    last_run_at: datetime | None = Field(
        default=None, description="When Modules 1–12 last ran for this pull request"
    )
    report_generated_at: datetime | None = Field(
        default=None,
        description=(
            "When the Module 12 report snapshot was first generated. Unchanged content "
            "reuses the existing snapshot, so this can be earlier than last_run_at."
        ),
    )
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
    analysis_state: Literal["analysed", "not_analysed", "stale", "failed"] | None = Field(
        default=None,
        description=(
            "Whether Modules 1–12 output exists for this head revision. not_analysed "
            "rows carry PR metadata only and are not an insufficient-evidence verdict. "
            "Null for merged pull requests, which are not analysed."
        ),
    )
    analysed_head_revision: str | None = Field(
        default=None,
        description="Head commit the stored analysis used; differs from head_revision when stale.",
    )


class PocDataSourceProvenance(BaseModel):
    """Which systems back the POC dashboard provider bundle (Hybrid Phase 1)."""

    data_mode: Literal["mock", "hybrid"]
    team1: Literal["mock", "live"] = "mock"
    team2: Literal["mock", "live"] = "mock"
    github: Literal["mock", "live"] = "mock"
    github_live_ready: bool = False
    provider_world: Literal["unit", "poc"] = "poc"
    hybrid_repository: str | None = None
    summary: str = ""


class PocDashboardSelection(BaseModel):
    """Repository / pull-request selection shown on the POC dashboard."""

    repository: str | None = None
    pull_request_number: int | None = None
    available_repositories: list[str] = Field(default_factory=list)
    available_pull_request_numbers: list[int] = Field(default_factory=list)


class PocDashboardResponse(BaseModel):
    last_run_at: datetime | None = Field(
        default=None, description="Latest analysis run across the listed pull requests"
    )
    generated_at: datetime | None = Field(
        default=None, description="Latest report snapshot generation time"
    )
    data_source: str
    data_mode: Literal["mock", "hybrid"] = "mock"
    source_provenance: PocDataSourceProvenance | None = None
    selection: PocDashboardSelection | None = None
    evidence_limitations: list[str] = Field(
        default_factory=list,
        description="Per-source evidence limitations for the active data mode",
    )
    hierarchy_notes: list[str] = Field(default_factory=list)
    pull_requests: list[PocPullRequest] = Field(default_factory=list)
    latest_refresh_failed: bool = False
    latest_refresh_failure_reason: str | None = None
    showing_cached_result: bool = False
