"""Deterministic, local-only source fixtures for CI development and tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.change_intelligence.providers.contracts import (
    ChangeIntelligenceProviders,
    ReferenceResolution,
)
from app.change_intelligence.providers.mock_historical_reliability import (
    MockHistoricalReliabilityProvider,
)
from app.change_intelligence.providers.mock_continuous_integration import (
    MockContinuousIntegrationProvider,
)
from app.change_intelligence.providers.mock_repository_snapshot import (
    MockRepositorySnapshotProvider,
)
from app.change_intelligence.schemas.context import (
    BranchContext,
    ChangedFileContext,
    CommitContext,
    EmployeeContext,
    GitHubActorContext,
    OrganizationContext,
    ProjectContext,
    PullRequestBundle,
    PullRequestContext,
    RepositoryContext,
    ResolutionStatus,
    SourceSystem,
    TaskActivityContext,
    TaskContext,
    TaskReferenceContext,
    TaskReferenceLocation,
)

FIXTURE_TIME = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
ORGANIZATION_ID = "team1:org:ci-fixture"
ASSIGNEE_EMPLOYEE_ID = "team1:employee:ci-fixture-assignee"
CREATOR_EMPLOYEE_ID = "team1:employee:ci-fixture-creator"
HISTORICAL_EMPLOYEE_ID = "team1:employee:ci-fixture-historical-assignee"
MANAGER_EMPLOYEE_ID = "team1:employee:ci-fixture-manager"
MISSING_EMPLOYEE_ID = "team1:employee:ci-fixture-not-present"
PROJECT_ID = "team2:project:ci-fixture"
TASK_ID = "team2:task:ci-fixture"
SUBTASK_ID = "team2:task:ci-fixture-subtask"
MISSING_EMPLOYEE_TASK_ID = "team2:task:ci-fixture-missing-employee"
CONFLICTING_ASSIGNMENT_TASK_ID = "team2:task:ci-fixture-assignment-conflict"
REPOSITORY_ID = "github:repository:ci-fixture"
SECOND_REPOSITORY_ID = "github:repository:ci-fixture-second"
PULL_REQUEST_NUMBER = 42
SECOND_PULL_REQUEST_NUMBER = 43
SECOND_REPOSITORY_PULL_REQUEST_NUMBER = 7
MISSING_REFERENCE_PULL_REQUEST_NUMBER = 44
CONFLICTING_REFERENCE_PULL_REQUEST_NUMBER = 45
MISSING_EMPLOYEE_PULL_REQUEST_NUMBER = 46
CONFLICTING_ASSIGNMENT_PULL_REQUEST_NUMBER = 47
AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER = 48

# Phase 4 analysis scenario identifiers (additive; do not reuse Phase 1–3 numbers).
PHASE4_RICH_TASK_ID = "team2:task:ci-fixture-phase4-rich"
PHASE4_INCOMPLETE_TASK_ID = "team2:task:ci-fixture-phase4-incomplete"
PHASE4_MULTI_A_TASK_ID = "team2:task:ci-fixture-phase4-multi-a"
PHASE4_MULTI_B_TASK_ID = "team2:task:ci-fixture-phase4-multi-b"
PHASE4_IN_SCOPE_PR = 101
PHASE4_INFRA_SUPPORT_PR = 102
PHASE4_UNRELATED_PR = 103
PHASE4_MIXED_PR = 104
PHASE4_MISSING_DIFF_PR = 105
PHASE4_INCOMPLETE_TASK_PR = 106
PHASE4_MULTI_TASK_PR = 107
PHASE4_MULTI_COMMIT_PR = 108


class MockOrganizationProvider:
    """Team 1 fixture provider. IDs belong to this mock source contract."""

    def __init__(self) -> None:
        self._organizations = {
            ORGANIZATION_ID: OrganizationContext(
                organization_id=ORGANIZATION_ID,
                name="Nexora CI Fixture Organization",
                domain="example.invalid",
                created_at=FIXTURE_TIME,
            )
        }
        self._employees = {
            ASSIGNEE_EMPLOYEE_ID: EmployeeContext(
                employee_id=ASSIGNEE_EMPLOYEE_ID,
                organization_id=ORGANIZATION_ID,
                display_name="Fixture Current Assignee",
                email="assignee@example.invalid",
                manager_employee_id=MANAGER_EMPLOYEE_ID,
                created_at=FIXTURE_TIME,
            ),
            CREATOR_EMPLOYEE_ID: EmployeeContext(
                employee_id=CREATOR_EMPLOYEE_ID,
                organization_id=ORGANIZATION_ID,
                display_name="Fixture Task Creator",
                email="creator@example.invalid",
                manager_employee_id=MANAGER_EMPLOYEE_ID,
                created_at=FIXTURE_TIME,
            ),
            HISTORICAL_EMPLOYEE_ID: EmployeeContext(
                employee_id=HISTORICAL_EMPLOYEE_ID,
                organization_id=ORGANIZATION_ID,
                display_name="Fixture Historical Assignee",
                email="historical@example.invalid",
                manager_employee_id=MANAGER_EMPLOYEE_ID,
                created_at=FIXTURE_TIME,
            ),
            MANAGER_EMPLOYEE_ID: EmployeeContext(
                employee_id=MANAGER_EMPLOYEE_ID,
                organization_id=ORGANIZATION_ID,
                display_name="Fixture Manager",
                email="manager@example.invalid",
                created_at=FIXTURE_TIME,
            ),
        }

    async def list_organizations(self) -> list[OrganizationContext]:
        return [item.model_copy(deep=True) for item in self._organizations.values()]

    async def get_organization(self, organization_id: str) -> OrganizationContext | None:
        item = self._organizations.get(organization_id)
        return item.model_copy(deep=True) if item else None

    async def list_employees(
        self, organization_id: str | None = None
    ) -> list[EmployeeContext]:
        return [
            item.model_copy(deep=True)
            for item in self._employees.values()
            if organization_id is None or item.organization_id == organization_id
        ]

    async def get_employee(self, employee_id: str) -> EmployeeContext | None:
        item = self._employees.get(employee_id)
        return item.model_copy(deep=True) if item else None


class MockProjectTaskProvider:
    """Team 2 fixtures with explicit task, repository and PR references."""

    def __init__(
        self,
        *,
        resolution_overrides: dict[
            tuple[str, int], ReferenceResolution[TaskContext]
        ]
        | None = None,
    ) -> None:
        self._projects = {
            PROJECT_ID: ProjectContext(
                project_id=PROJECT_ID,
                organization_id=ORGANIZATION_ID,
                name="Change Intelligence Fixture Project",
                status="active",
                updated_at=FIXTURE_TIME,
            )
        }
        self._tasks = {
            TASK_ID: TaskContext(
                task_id=TASK_ID,
                project_id=PROJECT_ID,
                title="Add a normalized CI context",
                description=(
                    "Assemble a normalized Change Intelligence context for pull requests "
                    "using provider-owned Team 1, Team 2, and GitHub records."
                ),
                acceptance_criteria=[
                    "Context includes repository, pull request, commits, and changed files.",
                    "Task association provenance is retained without inventing links.",
                ],
                status="in_progress",
                assignee_employee_id=ASSIGNEE_EMPLOYEE_ID,
                created_by_employee_id=CREATOR_EMPLOYEE_ID,
                repository_ids=[REPOSITORY_ID, SECOND_REPOSITORY_ID],
                updated_at=FIXTURE_TIME,
            ),
            SUBTASK_ID: TaskContext(
                task_id=SUBTASK_ID,
                project_id=PROJECT_ID,
                parent_task_id=TASK_ID,
                title="Add the CI context fixture",
                description="Provide deterministic fixture data for the CI context assembly tests.",
                acceptance_criteria=[
                    "Fixture exposes stable repository and pull-request identifiers.",
                ],
                status="in_progress",
                assignee_employee_id=ASSIGNEE_EMPLOYEE_ID,
                created_by_employee_id=CREATOR_EMPLOYEE_ID,
                repository_ids=[REPOSITORY_ID],
                updated_at=FIXTURE_TIME,
            ),
            PHASE4_RICH_TASK_ID: TaskContext(
                task_id=PHASE4_RICH_TASK_ID,
                project_id=PROJECT_ID,
                title="Implement normalized context assembly service",
                description=(
                    "Implement the Change Intelligence context assembly service under "
                    "api/app/change_intelligence/services/context_assembly.py and expose "
                    "changed-file diffs for pull-request analysis."
                ),
                acceptance_criteria=[
                    "Add context_assembly.py service that returns AnalysisContext.",
                    "Preserve changed file paths and diffs from the GitHub provider.",
                    "Keep Team 1 employees distinct from GitHub actors.",
                ],
                dependency_task_ids=[SUBTASK_ID],
                status="in_progress",
                assignee_employee_id=ASSIGNEE_EMPLOYEE_ID,
                created_by_employee_id=CREATOR_EMPLOYEE_ID,
                repository_ids=[REPOSITORY_ID],
                updated_at=FIXTURE_TIME,
            ),
            PHASE4_INCOMPLETE_TASK_ID: TaskContext(
                task_id=PHASE4_INCOMPLETE_TASK_ID,
                project_id=PROJECT_ID,
                title="Improve something",
                status="open",
                assignee_employee_id=ASSIGNEE_EMPLOYEE_ID,
                created_by_employee_id=CREATOR_EMPLOYEE_ID,
                repository_ids=[REPOSITORY_ID],
                updated_at=FIXTURE_TIME,
            ),
            PHASE4_MULTI_A_TASK_ID: TaskContext(
                task_id=PHASE4_MULTI_A_TASK_ID,
                project_id=PROJECT_ID,
                title="Add authentication middleware",
                description="Add authentication middleware in api/app/auth/middleware.py.",
                acceptance_criteria=[
                    "Create api/app/auth/middleware.py with request authentication helpers.",
                ],
                status="in_progress",
                assignee_employee_id=ASSIGNEE_EMPLOYEE_ID,
                created_by_employee_id=CREATOR_EMPLOYEE_ID,
                repository_ids=[REPOSITORY_ID],
                updated_at=FIXTURE_TIME,
            ),
            PHASE4_MULTI_B_TASK_ID: TaskContext(
                task_id=PHASE4_MULTI_B_TASK_ID,
                project_id=PROJECT_ID,
                title="Add login page styles",
                description="Add login page styles under ui/src/styles/login.css.",
                acceptance_criteria=[
                    "Ship ui/src/styles/login.css for the login page.",
                ],
                status="in_progress",
                assignee_employee_id=ASSIGNEE_EMPLOYEE_ID,
                created_by_employee_id=CREATOR_EMPLOYEE_ID,
                repository_ids=[REPOSITORY_ID],
                updated_at=FIXTURE_TIME,
            ),
            MISSING_EMPLOYEE_TASK_ID: TaskContext(
                task_id=MISSING_EMPLOYEE_TASK_ID,
                project_id=PROJECT_ID,
                title="Exercise a missing employee reference",
                status="open",
                assignee_employee_id=MISSING_EMPLOYEE_ID,
                created_by_employee_id=CREATOR_EMPLOYEE_ID,
                repository_ids=[REPOSITORY_ID],
                updated_at=FIXTURE_TIME,
            ),
            CONFLICTING_ASSIGNMENT_TASK_ID: TaskContext(
                task_id=CONFLICTING_ASSIGNMENT_TASK_ID,
                project_id=PROJECT_ID,
                title="Exercise conflicting assignment history",
                status="in_progress",
                assignee_employee_id=ASSIGNEE_EMPLOYEE_ID,
                created_by_employee_id=CREATOR_EMPLOYEE_ID,
                repository_ids=[SECOND_REPOSITORY_ID],
                updated_at=FIXTURE_TIME,
            ),
        }
        first_assignment = FIXTURE_TIME - timedelta(days=5)
        reassignment = FIXTURE_TIME - timedelta(days=2)
        self._task_activity = {
            TASK_ID: [
                TaskActivityContext(
                    activity_id="team2:task-activity:ci-fixture:created",
                    task_id=TASK_ID,
                    activity_type="created",
                    occurred_at=first_assignment - timedelta(days=1),
                    actor_employee_id=CREATOR_EMPLOYEE_ID,
                    summary="Fixture task created.",
                ),
                TaskActivityContext(
                    activity_id="team2:task-activity:ci-fixture:assigned-1",
                    task_id=TASK_ID,
                    activity_type="assigned",
                    occurred_at=first_assignment,
                    actor_employee_id=CREATOR_EMPLOYEE_ID,
                    new_assignee_employee_id=HISTORICAL_EMPLOYEE_ID,
                    summary="Task assigned to its first owner.",
                ),
                TaskActivityContext(
                    activity_id="team2:task-activity:ci-fixture:reassigned-2",
                    task_id=TASK_ID,
                    activity_type="reassigned",
                    occurred_at=reassignment,
                    actor_employee_id=CREATOR_EMPLOYEE_ID,
                    previous_assignee_employee_id=HISTORICAL_EMPLOYEE_ID,
                    new_assignee_employee_id=ASSIGNEE_EMPLOYEE_ID,
                    summary="Task reassigned to its current owner.",
                ),
            ],
            CONFLICTING_ASSIGNMENT_TASK_ID: [
                TaskActivityContext(
                    activity_id="team2:task-activity:assignment-conflict:assigned",
                    task_id=CONFLICTING_ASSIGNMENT_TASK_ID,
                    activity_type="assigned",
                    occurred_at=first_assignment,
                    new_assignee_employee_id=HISTORICAL_EMPLOYEE_ID,
                    summary="History ends with a different employee than task state.",
                )
            ],
        }
        self._pull_request_references = {
            (REPOSITORY_ID, PULL_REQUEST_NUMBER): TASK_ID,
            (REPOSITORY_ID, SECOND_PULL_REQUEST_NUMBER): TASK_ID,
            (SECOND_REPOSITORY_ID, SECOND_REPOSITORY_PULL_REQUEST_NUMBER): TASK_ID,
            (REPOSITORY_ID, CONFLICTING_REFERENCE_PULL_REQUEST_NUMBER): TASK_ID,
            (REPOSITORY_ID, MISSING_EMPLOYEE_PULL_REQUEST_NUMBER): MISSING_EMPLOYEE_TASK_ID,
            (SECOND_REPOSITORY_ID, CONFLICTING_ASSIGNMENT_PULL_REQUEST_NUMBER): (
                CONFLICTING_ASSIGNMENT_TASK_ID
            ),
            (REPOSITORY_ID, PHASE4_IN_SCOPE_PR): PHASE4_RICH_TASK_ID,
            (REPOSITORY_ID, PHASE4_INFRA_SUPPORT_PR): PHASE4_RICH_TASK_ID,
            (REPOSITORY_ID, PHASE4_UNRELATED_PR): PHASE4_RICH_TASK_ID,
            (REPOSITORY_ID, PHASE4_MIXED_PR): PHASE4_RICH_TASK_ID,
            (REPOSITORY_ID, PHASE4_MISSING_DIFF_PR): PHASE4_RICH_TASK_ID,
            (REPOSITORY_ID, PHASE4_INCOMPLETE_TASK_PR): PHASE4_INCOMPLETE_TASK_ID,
            (REPOSITORY_ID, PHASE4_MULTI_TASK_PR): PHASE4_MULTI_A_TASK_ID,
            (REPOSITORY_ID, PHASE4_MULTI_COMMIT_PR): PHASE4_RICH_TASK_ID,
        }
        self._resolution_overrides = resolution_overrides or {}

    async def list_projects(
        self, organization_id: str | None = None
    ) -> list[ProjectContext]:
        return [
            item.model_copy(deep=True)
            for item in self._projects.values()
            if organization_id is None or item.organization_id == organization_id
        ]

    async def get_project(self, project_id: str) -> ProjectContext | None:
        item = self._projects.get(project_id)
        return item.model_copy(deep=True) if item else None

    async def list_tasks(self, project_id: str | None = None) -> list[TaskContext]:
        return [
            item.model_copy(deep=True)
            for item in self._tasks.values()
            if project_id is None or item.project_id == project_id
        ]

    async def get_task(self, task_id: str) -> TaskContext | None:
        item = self._tasks.get(task_id)
        return item.model_copy(deep=True) if item else None

    async def list_task_activity(self, task_id: str) -> list[TaskActivityContext]:
        return [
            item.model_copy(deep=True)
            for item in self._task_activity.get(task_id, [])
        ]

    async def resolve_task_for_pull_request(
        self, repository_id: str, pull_request_number: int
    ) -> ReferenceResolution[TaskContext]:
        key = (repository_id, pull_request_number)
        if key in self._resolution_overrides:
            return self._resolution_overrides[key]
        if pull_request_number == AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER:
            return ReferenceResolution(
                status=ResolutionStatus.AMBIGUOUS,
                candidate_source_ids=(TASK_ID, SUBTASK_ID),
                message="Team 2 returned two candidate tasks.",
            )

        task_id = self._pull_request_references.get(key)
        if task_id is None:
            return ReferenceResolution(
                status=ResolutionStatus.MISSING,
                message="Team 2 has no task association for this pull request.",
            )
        task = self._tasks.get(task_id)
        if task is None:
            return ReferenceResolution(
                status=ResolutionStatus.MISSING,
                source_id=task_id,
                message="The referenced Team 2 task does not exist.",
            )
        return ReferenceResolution(
            status=ResolutionStatus.RESOLVED,
            source_id=task_id,
            value=task.model_copy(deep=True),
        )


class MockPullRequestProvider:
    """GitHub fixture provider; it never constructs an HTTP client."""

    def __init__(self) -> None:
        self._repositories = {
            REPOSITORY_ID: RepositoryContext(
                repository_id=REPOSITORY_ID,
                full_name="nexora/change-intelligence-fixture",
                default_branch="main",
                updated_at=FIXTURE_TIME,
            ),
            SECOND_REPOSITORY_ID: RepositoryContext(
                repository_id=SECOND_REPOSITORY_ID,
                full_name="nexora/change-intelligence-fixture-secondary",
                default_branch="main",
                updated_at=FIXTURE_TIME,
            ),
        }
        self._bundles = {
            (REPOSITORY_ID, PULL_REQUEST_NUMBER): self._make_bundle(
                REPOSITORY_ID,
                PULL_REQUEST_NUMBER,
                title="Normalize CI context from explicit metadata",
                pr_task_ids=[TASK_ID],
                contributors=["pr-author", "contributor-one", "contributor-two"],
                commit_count=2,
            ),
            (REPOSITORY_ID, SECOND_PULL_REQUEST_NUMBER): self._make_bundle(
                REPOSITORY_ID,
                SECOND_PULL_REQUEST_NUMBER,
                title="Second PR for the same task",
                pr_task_ids=[TASK_ID],
                contributors=["pr-author-two", "contributor-one"],
                commit_count=2,
            ),
            (SECOND_REPOSITORY_ID, SECOND_REPOSITORY_PULL_REQUEST_NUMBER): self._make_bundle(
                SECOND_REPOSITORY_ID,
                SECOND_REPOSITORY_PULL_REQUEST_NUMBER,
                title="Related PR in a second repository",
                branch_task_ids=[TASK_ID],
                contributors=["second-repo-author", "contributor-two"],
                commit_count=1,
            ),
            (REPOSITORY_ID, MISSING_REFERENCE_PULL_REQUEST_NUMBER): self._make_bundle(
                REPOSITORY_ID,
                MISSING_REFERENCE_PULL_REQUEST_NUMBER,
                title="PR without a task reference",
                contributors=["unlinked-author"],
                commit_count=0,
            ),
            (REPOSITORY_ID, CONFLICTING_REFERENCE_PULL_REQUEST_NUMBER): self._make_bundle(
                REPOSITORY_ID,
                CONFLICTING_REFERENCE_PULL_REQUEST_NUMBER,
                title="Conflicting PR and branch task references",
                pr_task_ids=[TASK_ID],
                branch_task_ids=[SUBTASK_ID],
                contributors=["conflicting-author"],
                commit_count=1,
            ),
            (REPOSITORY_ID, MISSING_EMPLOYEE_PULL_REQUEST_NUMBER): self._make_bundle(
                REPOSITORY_ID,
                MISSING_EMPLOYEE_PULL_REQUEST_NUMBER,
                title="PR whose task has an unresolved employee",
                pr_task_ids=[MISSING_EMPLOYEE_TASK_ID],
                contributors=["missing-employee-author"],
                commit_count=1,
            ),
            (SECOND_REPOSITORY_ID, CONFLICTING_ASSIGNMENT_PULL_REQUEST_NUMBER): self._make_bundle(
                SECOND_REPOSITORY_ID,
                CONFLICTING_ASSIGNMENT_PULL_REQUEST_NUMBER,
                title="PR whose task has conflicting assignment history",
                contributors=["assignment-author"],
                commit_count=1,
            ),
            (REPOSITORY_ID, AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER): self._make_bundle(
                REPOSITORY_ID,
                AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER,
                title="PR with ambiguous task association",
                contributors=["ambiguous-author"],
                commit_count=1,
            ),
            (REPOSITORY_ID, PHASE4_IN_SCOPE_PR): self._make_bundle(
                REPOSITORY_ID,
                PHASE4_IN_SCOPE_PR,
                title="Implement context assembly service",
                body="Implements AnalysisContext assembly and changed-file diffs.",
                pr_task_ids=[PHASE4_RICH_TASK_ID],
                contributors=["phase4-author", "phase4-contributor"],
                commit_count=2,
                commit_messages=[
                    "Add context_assembly service for AnalysisContext",
                    "Preserve changed file diffs in assembly",
                ],
                changed_files=[
                    ChangedFileContext(
                        path="api/app/change_intelligence/services/context_assembly.py",
                        status="added",
                        additions=40,
                        deletions=0,
                        diff=(
                            "+class ChangeIntelligenceService:\n"
                            "+    async def get_context(self):\n"
                            "+        return AnalysisContext(...)\n"
                        ),
                    ),
                    ChangedFileContext(
                        path="api/app/change_intelligence/schemas/context.py",
                        status="modified",
                        additions=8,
                        deletions=1,
                        diff=(
                            "+class AnalysisContext:\n"
                            "+    changed_files: list[ChangedFileContext]\n"
                        ),
                    ),
                ],
            ),
            (REPOSITORY_ID, PHASE4_INFRA_SUPPORT_PR): self._make_bundle(
                REPOSITORY_ID,
                PHASE4_INFRA_SUPPORT_PR,
                title="Context assembly with CI workflow support",
                pr_task_ids=[PHASE4_RICH_TASK_ID],
                contributors=["phase4-infra-author"],
                commit_count=2,
                changed_files=[
                    ChangedFileContext(
                        path="api/app/change_intelligence/services/context_assembly.py",
                        status="added",
                        additions=20,
                        deletions=0,
                        diff="+async def get_context():\n+    return AnalysisContext()\n",
                    ),
                    ChangedFileContext(
                        path=".github/workflows/ci.yml",
                        status="modified",
                        additions=5,
                        deletions=1,
                        diff="+- name: change intelligence tests\n+  run: pytest\n",
                    ),
                ],
            ),
            (REPOSITORY_ID, PHASE4_UNRELATED_PR): self._make_bundle(
                REPOSITORY_ID,
                PHASE4_UNRELATED_PR,
                title="Unrelated marketing copy update",
                pr_task_ids=[PHASE4_RICH_TASK_ID],
                contributors=["marketing-author"],
                commit_count=1,
                changed_files=[
                    ChangedFileContext(
                        path="docs/marketing/landing.md",
                        status="modified",
                        additions=12,
                        deletions=2,
                        diff="+# Launch party\n+Celebrate the release with snacks.\n",
                    )
                ],
            ),
            (REPOSITORY_ID, PHASE4_MIXED_PR): self._make_bundle(
                REPOSITORY_ID,
                PHASE4_MIXED_PR,
                title="Mixed in-scope and unrelated changes",
                pr_task_ids=[PHASE4_RICH_TASK_ID],
                contributors=["mixed-author", "extra-contributor"],
                commit_count=2,
                changed_files=[
                    ChangedFileContext(
                        path="api/app/change_intelligence/services/context_assembly.py",
                        status="added",
                        additions=15,
                        deletions=0,
                        diff="+def assemble_context():\n+    return AnalysisContext()\n",
                    ),
                    ChangedFileContext(
                        path="docs/marketing/landing.md",
                        status="modified",
                        additions=4,
                        deletions=0,
                        diff="+Random banner copy about snacks and launch parties.\n",
                    ),
                ],
            ),
            (REPOSITORY_ID, PHASE4_MISSING_DIFF_PR): self._make_bundle(
                REPOSITORY_ID,
                PHASE4_MISSING_DIFF_PR,
                title="Context assembly without diffs",
                pr_task_ids=[PHASE4_RICH_TASK_ID],
                contributors=["nodiff-author"],
                commit_count=1,
                changed_files=[
                    ChangedFileContext(
                        path="api/app/change_intelligence/services/context_assembly.py",
                        status="modified",
                        additions=10,
                        deletions=2,
                        diff=None,
                    )
                ],
            ),
            (REPOSITORY_ID, PHASE4_INCOMPLETE_TASK_PR): self._make_bundle(
                REPOSITORY_ID,
                PHASE4_INCOMPLETE_TASK_PR,
                title="Improve something implementation",
                pr_task_ids=[PHASE4_INCOMPLETE_TASK_ID],
                contributors=["incomplete-author"],
                commit_count=1,
                changed_files=[
                    ChangedFileContext(
                        path="src/misc/helper.py",
                        status="added",
                        additions=6,
                        deletions=0,
                        diff="+def helper():\n+    return True\n",
                    )
                ],
            ),
            (REPOSITORY_ID, PHASE4_MULTI_TASK_PR): self._make_bundle(
                REPOSITORY_ID,
                PHASE4_MULTI_TASK_PR,
                title="Auth middleware and login styles",
                pr_task_ids=[PHASE4_MULTI_A_TASK_ID, PHASE4_MULTI_B_TASK_ID],
                contributors=["multi-author"],
                commit_count=2,
                changed_files=[
                    ChangedFileContext(
                        path="api/app/auth/middleware.py",
                        status="added",
                        additions=18,
                        deletions=0,
                        diff="+def authenticate_request():\n+    return True\n",
                    ),
                    ChangedFileContext(
                        path="ui/src/styles/login.css",
                        status="added",
                        additions=10,
                        deletions=0,
                        diff="+.login-page { color: navy; }\n",
                    ),
                ],
            ),
            (REPOSITORY_ID, PHASE4_MULTI_COMMIT_PR): self._make_bundle(
                REPOSITORY_ID,
                PHASE4_MULTI_COMMIT_PR,
                title="Multi-commit context assembly",
                pr_task_ids=[PHASE4_RICH_TASK_ID],
                contributors=["commit-one", "commit-two", "commit-three"],
                commit_count=3,
                commit_messages=[
                    "Scaffold context_assembly module",
                    "Wire AnalysisContext changed files",
                    "Document GitHub actor separation",
                ],
                changed_files=[
                    ChangedFileContext(
                        path="api/app/change_intelligence/services/context_assembly.py",
                        status="added",
                        additions=25,
                        deletions=0,
                        diff="+class ChangeIntelligenceService:\n+    pass\n",
                    ),
                    ChangedFileContext(
                        path="api/app/change_intelligence/schemas/context.py",
                        status="modified",
                        additions=4,
                        deletions=0,
                        diff="+# AnalysisContext and GitHubActorContext remain distinct from employees\n",
                    ),
                ],
            ),
        }

    @staticmethod
    def _make_bundle(
        repository_id: str,
        number: int,
        *,
        title: str,
        contributors: list[str],
        commit_count: int,
        pr_task_ids: list[str] | None = None,
        branch_task_ids: list[str] | None = None,
        body: str | None = None,
        changed_files: list[ChangedFileContext] | None = None,
        commit_messages: list[str] | None = None,
    ) -> PullRequestBundle:
        repo_suffix = "second" if repository_id == SECOND_REPOSITORY_ID else "main"
        commits = [
            CommitContext(
                commit_sha=f"{number * 100 + index:040x}",
                repository_id=repository_id,
                message=(
                    commit_messages[index]
                    if commit_messages and index < len(commit_messages)
                    else f"Fixture commit {index + 1} for PR {number}"
                ),
                authored_at=FIXTURE_TIME - timedelta(minutes=index),
                author=GitHubActorContext(
                    login=f"commit-author-{number}-{index + 1}",
                    source_id=f"github:user:commit-author:{number}:{index + 1}",
                ),
            )
            for index in range(commit_count)
        ]
        head_sha = commits[-1].commit_sha if commits else f"{number:040x}"
        pull_request = PullRequestContext(
            pull_request_id=f"github:pull-request:{repo_suffix}:{number}",
            repository_id=repository_id,
            number=number,
            title=title,
            body=body,
            state="open",
            created_at=FIXTURE_TIME - timedelta(days=number % 4),
            updated_at=FIXTURE_TIME,
            creator=GitHubActorContext(
                login=f"pr-author-{number}",
                source_id=f"github:user:pr-author:{number}",
            ),
            contributors=[
                GitHubActorContext(
                    login=login,
                    source_id=f"github:user:{login}",
                )
                for login in contributors
            ],
            task_references=[
                TaskReferenceContext(
                    task_id=task_id,
                    location=TaskReferenceLocation.PULL_REQUEST_METADATA,
                )
                for task_id in (pr_task_ids or [])
            ],
            base_branch="main",
            head_branch=f"feature/ci-{repo_suffix}-{number}",
        )
        base = BranchContext(
            repository_id=repository_id,
            name="main",
            commit_sha="a" * 40,
        )
        head = BranchContext(
            repository_id=repository_id,
            name=pull_request.head_branch,
            commit_sha=head_sha,
            task_references=[
                TaskReferenceContext(
                    task_id=task_id,
                    location=TaskReferenceLocation.BRANCH_METADATA,
                )
                for task_id in (branch_task_ids or [])
            ],
        )
        files = changed_files or [
            ChangedFileContext(
                path=f"src/fixture_{number}_{index + 1}.py",
                status="added",
                additions=3,
                deletions=0,
                diff=f"+def fixture_{number}_{index + 1}():\n+    return {number}\n",
            )
            for index in range(max(commit_count, 1))
        ]
        return PullRequestBundle(
            repository=RepositoryContext(
                repository_id=repository_id,
                full_name=(
                    "nexora/change-intelligence-fixture-secondary"
                    if repository_id == SECOND_REPOSITORY_ID
                    else "nexora/change-intelligence-fixture"
                ),
                default_branch="main",
                updated_at=FIXTURE_TIME,
            ),
            pull_request=pull_request,
            base=base,
            head=head,
            commits=commits,
            changed_files=files,
        )

    async def list_repositories(self) -> list[RepositoryContext]:
        return [item.model_copy(deep=True) for item in self._repositories.values()]

    async def list_pull_requests(
        self, repository_id: str | None = None
    ) -> list[PullRequestContext]:
        return [
            bundle.pull_request.model_copy(deep=True)
            for (repo_id, _), bundle in self._bundles.items()
            if repository_id is None or repository_id == repo_id
        ]

    async def get_pull_request_bundle(
        self, repository_id: str, pull_request_number: int
    ) -> PullRequestBundle | None:
        bundle = self._bundles.get((repository_id, pull_request_number))
        return bundle.model_copy(deep=True) if bundle else None


def create_mock_providers() -> ChangeIntelligenceProviders:
    """Return fresh local providers with deterministic fixture IDs and relationships."""
    from app.change_intelligence.analysis.test_discovery import (
        SnapshotBackedTestDiscoveryProvider,
    )

    snapshot = MockRepositorySnapshotProvider()
    return ChangeIntelligenceProviders(
        organization=MockOrganizationProvider(),
        project_task=MockProjectTaskProvider(),
        pull_request=MockPullRequestProvider(),
        repository_snapshot=snapshot,
        continuous_integration=MockContinuousIntegrationProvider(),
        historical_reliability=MockHistoricalReliabilityProvider(),
        test_discovery=SnapshotBackedTestDiscoveryProvider(snapshot),
    )
