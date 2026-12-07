"""Provider contracts; implementations may be mocks or future integrations."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from app.change_intelligence.schemas.context import (
    EmployeeContext,
    OrganizationContext,
    ProjectContext,
    PullRequestBundle,
    PullRequestContext,
    RepositoryContext,
    ResolutionStatus,
    TaskActivityContext,
    TaskContext,
    TeamContext,
)
from app.change_intelligence.schemas.ci_validation import ContinuousIntegrationProvider
from app.change_intelligence.schemas.historical_reliability import (
    HistoricalReliabilityProvider,
)
from app.change_intelligence.schemas.repository_snapshot import (
    RepositoryPathInventoryRequest,
    RepositoryPathInventoryResult,
    RepositorySnapshotRequest,
    RepositorySnapshotResult,
)
from app.change_intelligence.schemas.test_recommendation import TestDiscoveryProvider
from app.change_intelligence.schemas.validation_evidence import (
    ValidationEvidenceSourceProvider,
)

@dataclass(frozen=True)
class ReferenceResolution[T]:
    """Provider-owned result for resolving a cross-source reference."""

    status: ResolutionStatus
    source_id: str | None = None
    value: T | None = None
    candidate_source_ids: tuple[str, ...] = ()
    message: str | None = None


@runtime_checkable
class OrganizationProvider(Protocol):
    """Team 1 owns organization and employee identities."""

    async def list_organizations(self) -> list[OrganizationContext]: ...

    async def get_organization(self, organization_id: str) -> OrganizationContext | None: ...

    async def list_employees(
        self, organization_id: str | None = None
    ) -> list[EmployeeContext]: ...

    async def get_employee(self, employee_id: str) -> EmployeeContext | None: ...


@runtime_checkable
class TeamDirectoryProvider(Protocol):
    """Optional Team 1 capability: teams within an organization.

    Kept separate from ``OrganizationProvider`` so providers without team data
    remain valid; callers must treat a missing capability as "not supplied".
    """

    async def list_teams(self, organization_id: str | None = None) -> list[TeamContext]: ...


@runtime_checkable
class ProjectTaskProvider(Protocol):
    """Team 2 owns project, task, and task-to-PR association data."""

    async def list_projects(
        self, organization_id: str | None = None
    ) -> list[ProjectContext]: ...

    async def get_project(self, project_id: str) -> ProjectContext | None: ...

    async def list_tasks(self, project_id: str | None = None) -> list[TaskContext]: ...

    async def get_task(self, task_id: str) -> TaskContext | None: ...

    async def list_task_activity(self, task_id: str) -> list[TaskActivityContext]: ...

    async def resolve_task_for_pull_request(
        self, repository_id: str, pull_request_number: int
    ) -> ReferenceResolution[TaskContext]: ...


@runtime_checkable
class PullRequestProvider(Protocol):
    """GitHub owns repository, branch, PR, commit, file, and diff data."""

    async def list_repositories(self) -> list[RepositoryContext]: ...

    async def list_pull_requests(
        self, repository_id: str | None = None
    ) -> list[PullRequestContext]: ...

    async def get_pull_request_bundle(
        self, repository_id: str, pull_request_number: int
    ) -> PullRequestBundle | None: ...


@runtime_checkable
class RepositorySnapshotProvider(Protocol):
    """Repository file contents at a revision for future impact analysis.

    CI-owned boundary. Live GitHub Contents/Trees adapters may implement this
    later without changing analysis services. Does not perform AST extraction
    or dependency resolution.
    """

    async def get_snapshot(
        self, request: RepositorySnapshotRequest
    ) -> RepositorySnapshotResult: ...

    async def list_paths(
        self, request: RepositoryPathInventoryRequest
    ) -> RepositoryPathInventoryResult: ...


@dataclass(frozen=True)
class ChangeIntelligenceProviders:
    """Injectable source providers used by the CI API and service layer."""

    organization: OrganizationProvider
    project_task: ProjectTaskProvider
    pull_request: PullRequestProvider
    repository_snapshot: RepositorySnapshotProvider
    # Phase 5.5.3 — optional CI validation provider (mock or future live adapter).
    continuous_integration: ContinuousIntegrationProvider | None = None
    # Phase 5.5.4 — optional historical reliability provider (mock only for now).
    historical_reliability: HistoricalReliabilityProvider | None = None
    # Phase 5.6.2 — optional test discovery provider (AST-only; mock/snapshot-backed).
    test_discovery: TestDiscoveryProvider | None = None
    # Optional CI test-report source (explicit test execution records only).
    validation_evidence: ValidationEvidenceSourceProvider | None = None
