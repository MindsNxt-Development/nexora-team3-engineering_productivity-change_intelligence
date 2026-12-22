"""Canonical, persistence-free schemas owned by Change Intelligence."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class SourceSystem(StrEnum):
    TEAM1 = "team1"
    TEAM2 = "team2"
    GITHUB = "github"


class ProviderState(StrEnum):
    AVAILABLE = "available"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"


class ResolutionStatus(StrEnum):
    RESOLVED = "resolved"
    MISSING = "missing"
    AMBIGUOUS = "ambiguous"
    CONFLICTING = "conflicting"
    UNAVAILABLE = "unavailable"


class CompletenessStatus(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"


class TaskReferenceLocation(StrEnum):
    PULL_REQUEST_METADATA = "pull_request_metadata"
    BRANCH_METADATA = "branch_metadata"


class TaskResolutionMethod(StrEnum):
    PULL_REQUEST_METADATA = "pull_request_metadata"
    BRANCH_METADATA = "branch_metadata"
    REQUESTED_TASK = "requested_task"
    TEAM2_PROVIDER = "team2_provider"
    NONE = "none"


class AssignmentState(StrEnum):
    CURRENT = "current"
    HISTORICAL = "historical"
    CONFLICTING = "conflicting"


class EmployeeTaskRole(StrEnum):
    CURRENT_ASSIGNEE = "current_assignee"
    HISTORICAL_ASSIGNEE = "historical_assignee"
    TASK_CREATOR = "task_creator"
    ACTIVITY_ACTOR = "activity_actor"


class DataQualityCode(StrEnum):
    DUPLICATE_SOURCE_RECORD = "duplicate_source_record"
    CONFLICTING_SOURCE_RECORD = "conflicting_source_record"
    CONFLICTING_TASK_REFERENCE = "conflicting_task_reference"
    CONFLICTING_ASSIGNMENT = "conflicting_assignment"
    REPORTING_CYCLE = "reporting_cycle"
    MISSING_OPTIONAL_METADATA = "missing_optional_metadata"
    MISSING_REFERENCE = "missing_reference"
    TIMESTAMP_NORMALIZED = "timestamp_normalized"


class CanonicalContext(BaseModel):
    """Base configuration shared by CI-owned wire schemas."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator("*", mode="after")
    @classmethod
    def normalize_datetimes_to_utc(cls, value):
        """Treat naïve source timestamps as UTC and normalize offsets to UTC."""
        if not isinstance(value, datetime):
            return value
        if value.tzinfo is None or value.utcoffset() is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class ProviderMetadata(CanonicalContext):
    provider: SourceSystem
    state: ProviderState
    retrieved_at: datetime
    message: str | None = None


class OrganizationContext(CanonicalContext):
    organization_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    domain: str | None = None
    created_at: datetime | None = None
    source: Literal[SourceSystem.TEAM1] = SourceSystem.TEAM1


class EmployeeContext(CanonicalContext):
    employee_id: str = Field(min_length=1)
    organization_id: str = Field(min_length=1)
    display_name: str = Field(min_length=1)
    email: str | None = None
    manager_employee_id: str | None = None
    active: bool = True
    created_at: datetime | None = None
    # Additive Team 1 employee-team relationships; empty means not supplied.
    team_ids: list[str] = Field(default_factory=list)
    source: Literal[SourceSystem.TEAM1] = SourceSystem.TEAM1


class TeamContext(CanonicalContext):
    team_id: str = Field(min_length=1)
    organization_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    lead_employee_id: str | None = None
    source: Literal[SourceSystem.TEAM1] = SourceSystem.TEAM1


class ProjectContext(CanonicalContext):
    project_id: str = Field(min_length=1)
    organization_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    status: str = Field(min_length=1)
    updated_at: datetime | None = None
    source: Literal[SourceSystem.TEAM2] = SourceSystem.TEAM2


class TaskContext(CanonicalContext):
    task_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    parent_task_id: str | None = None
    repository_ids: list[str] = Field(default_factory=list)
    title: str = Field(min_length=1)
    # Phase 4 additive optional Team 2 fields. Absent values are reported as missing
    # information by Task Understanding; analysis must not invent them.
    description: str | None = None
    acceptance_criteria: list[str] = Field(default_factory=list)
    allowed_paths: list[str] = Field(default_factory=list)
    dependency_task_ids: list[str] = Field(default_factory=list)
    # Pull requests named on the task record (link column or updates), as
    # ``owner/repo#number``. Empty when the source does not supply them.
    linked_pull_requests: list[str] = Field(default_factory=list)
    status: str = Field(min_length=1)
    assignee_employee_id: str | None = None
    created_by_employee_id: str | None = None
    updated_at: datetime | None = None
    source: Literal[SourceSystem.TEAM2] = SourceSystem.TEAM2


class TaskActivityContext(CanonicalContext):
    activity_id: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    activity_type: str = Field(min_length=1)
    occurred_at: datetime
    actor_employee_id: str | None = None
    previous_assignee_employee_id: str | None = None
    new_assignee_employee_id: str | None = None
    summary: str | None = None
    source: Literal[SourceSystem.TEAM2] = SourceSystem.TEAM2


class RepositoryContext(CanonicalContext):
    repository_id: str = Field(min_length=1)
    full_name: str = Field(min_length=1)
    default_branch: str = Field(min_length=1)
    updated_at: datetime | None = None
    source: Literal[SourceSystem.GITHUB] = SourceSystem.GITHUB


class BranchContext(CanonicalContext):
    repository_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    commit_sha: str = Field(min_length=1)
    task_references: list["TaskReferenceContext"] = Field(default_factory=list)
    source: Literal[SourceSystem.GITHUB] = SourceSystem.GITHUB


class GitHubActorContext(CanonicalContext):
    """GitHub identity kept distinct from Team 1 employees."""

    login: str | None = None
    name: str | None = None
    source_id: str | None = None


class TaskReferenceContext(CanonicalContext):
    """An explicit Team 2 identifier supplied by PR or branch metadata."""

    task_id: str = Field(min_length=1)
    source: Literal[SourceSystem.TEAM2] = SourceSystem.TEAM2
    location: TaskReferenceLocation = TaskReferenceLocation.PULL_REQUEST_METADATA


class PullRequestContext(CanonicalContext):
    pull_request_id: str = Field(min_length=1)
    repository_id: str = Field(min_length=1)
    number: int = Field(ge=1)
    title: str = Field(min_length=1)
    body: str | None = None
    state: str = Field(min_length=1)
    created_at: datetime | None = None
    updated_at: datetime | None = None
    merged_at: datetime | None = None
    creator: GitHubActorContext | None = None
    contributors: list[GitHubActorContext] = Field(default_factory=list)
    task_references: list[TaskReferenceContext] = Field(default_factory=list)
    base_branch: str = Field(min_length=1)
    head_branch: str = Field(min_length=1)
    source: Literal[SourceSystem.GITHUB] = SourceSystem.GITHUB


class CommitContext(CanonicalContext):
    commit_sha: str = Field(min_length=1)
    repository_id: str = Field(min_length=1)
    message: str
    authored_at: datetime | None = None
    author: GitHubActorContext | None = None
    source: Literal[SourceSystem.GITHUB] = SourceSystem.GITHUB


class ChangedFileContext(CanonicalContext):
    path: str = Field(min_length=1)
    status: str = Field(min_length=1)
    additions: int = Field(ge=0)
    deletions: int = Field(ge=0)
    diff: str | None = None
    source: Literal[SourceSystem.GITHUB] = SourceSystem.GITHUB


class PullRequestReviewContext(CanonicalContext):
    review_id: str = Field(min_length=1)
    repository_id: str = Field(min_length=1)
    pull_request_number: int = Field(ge=1)
    reviewer: GitHubActorContext | None = None
    state: str = Field(min_length=1)
    commit_sha: str | None = None
    submitted_at: datetime | None = None
    body: str | None = None
    source: Literal[SourceSystem.GITHUB] = SourceSystem.GITHUB


class PullRequestBundle(CanonicalContext):
    repository: RepositoryContext
    pull_request: PullRequestContext
    base: BranchContext
    head: BranchContext
    commits: list[CommitContext] = Field(default_factory=list)
    changed_files: list[ChangedFileContext] = Field(default_factory=list)
    reviews: list[PullRequestReviewContext] = Field(default_factory=list)


class TaskAssociationContext(CanonicalContext):
    task_id: str | None = None
    status: ResolutionStatus
    method: TaskResolutionMethod = TaskResolutionMethod.NONE
    candidate_task_ids: list[str] = Field(default_factory=list)
    pull_request_references: list[TaskReferenceContext] = Field(default_factory=list)
    branch_references: list[TaskReferenceContext] = Field(default_factory=list)
    explanation: str = Field(min_length=1)
    resolved_at: datetime


class TaskPullRequestRelationship(CanonicalContext):
    task_id: str | None = None
    repository_id: str
    pull_request_id: str
    pull_request_number: int = Field(ge=1)
    status: ResolutionStatus
    method: TaskResolutionMethod
    candidate_task_ids: list[str] = Field(default_factory=list)
    provenance: list[SourceSystem] = Field(default_factory=list)
    resolved_at: datetime


class TaskRepositoryRelationship(CanonicalContext):
    task_id: str
    repository_id: str
    provenance: list[SourceSystem] = Field(default_factory=lambda: [SourceSystem.TEAM2])
    method: str = "task_record"
    pull_request_ids: list[str] = Field(default_factory=list)


class TaskCommitRelationship(CanonicalContext):
    task_id: str
    repository_id: str
    pull_request_id: str
    commit_sha: str
    provenance: list[SourceSystem] = Field(
        default_factory=lambda: [SourceSystem.TEAM2, SourceSystem.GITHUB]
    )


class TaskAssignmentContext(CanonicalContext):
    task_id: str
    employee_id: str
    state: AssignmentState
    assigned_at: datetime | None = None
    unassigned_at: datetime | None = None
    source_record_id: str
    source: Literal[SourceSystem.TEAM2] = SourceSystem.TEAM2


class EmployeeTaskRelationship(CanonicalContext):
    employee_id: str
    task_id: str
    role: EmployeeTaskRole
    state: AssignmentState | None = None
    source_record_id: str
    source: Literal[SourceSystem.TEAM2] = SourceSystem.TEAM2


class DataQualityIssue(CanonicalContext):
    code: DataQualityCode
    entity_type: str
    source_id: str | None = None
    message: str = Field(min_length=1)
    candidate_source_ids: list[str] = Field(default_factory=list)
    source_variants: list[dict[str, object]] = Field(default_factory=list)
    source: SourceSystem | None = None


class UnresolvedReference(CanonicalContext):
    entity_type: str = Field(min_length=1)
    source_id: str | None = None
    status: ResolutionStatus
    message: str = Field(min_length=1)
    candidate_source_ids: list[str] = Field(default_factory=list)


class DataCompleteness(CanonicalContext):
    status: CompletenessStatus
    missing_components: list[str] = Field(default_factory=list)
    unresolved_references: list[UnresolvedReference] = Field(default_factory=list)


# Imported after CanonicalContext to avoid circular imports with mapping_projection schemas.
from app.change_intelligence.schemas.mapping_projection import (  # noqa: E402
    ProjectedMappingRelationship,
)


class AnalysisContext(CanonicalContext):
    """Source data envelope for future PR analysis; contains no analysis output."""

    schema_version: str = "1.0"
    requested_at: datetime
    organization: OrganizationContext | None = None
    project: ProjectContext | None = None
    task: TaskContext | None = None
    subtasks: list[TaskContext] = Field(default_factory=list)
    related_tasks: list[TaskContext] = Field(default_factory=list)
    task_activity: list[TaskActivityContext] = Field(default_factory=list)
    employees: list[EmployeeContext] = Field(default_factory=list)
    task_assignee: EmployeeContext | None = None
    task_creator: EmployeeContext | None = None
    teams: list[TeamContext] = Field(default_factory=list)
    repository: RepositoryContext
    repositories: list[RepositoryContext] = Field(default_factory=list)
    pull_request: PullRequestContext
    related_pull_requests: list[PullRequestContext] = Field(default_factory=list)
    base_branch: BranchContext
    head_branch: BranchContext
    commits: list[CommitContext] = Field(default_factory=list)
    related_commits: list[CommitContext] = Field(default_factory=list)
    changed_files: list[ChangedFileContext] = Field(default_factory=list)
    pull_request_reviews: list[PullRequestReviewContext] = Field(default_factory=list)
    task_association: TaskAssociationContext
    current_assignments: list[TaskAssignmentContext] = Field(default_factory=list)
    assignment_history: list[TaskAssignmentContext] = Field(default_factory=list)
    task_pull_request_relationships: list[TaskPullRequestRelationship] = Field(
        default_factory=list
    )
    task_repository_relationships: list[TaskRepositoryRelationship] = Field(
        default_factory=list
    )
    task_commit_relationships: list[TaskCommitRelationship] = Field(default_factory=list)
    employee_task_relationships: list[EmployeeTaskRelationship] = Field(default_factory=list)
    data_quality_issues: list[DataQualityIssue] = Field(default_factory=list)
    providers: list[ProviderMetadata] = Field(default_factory=list)
    completeness: DataCompleteness
    # Phase 3.2 additive: projected effective mappings (never mutates source fields above).
    mapping_projections: list[ProjectedMappingRelationship] = Field(default_factory=list)


# Phase 1 exposed this envelope as AnalysisContext. Keep it as the canonical class
# name in FastAPI while providing the Phase 2 domain name without a wire break.
ChangeIntelligenceContext = AnalysisContext
