"""Assemble normalized source data without deriving scope, dependencies, or risk."""

from __future__ import annotations

from datetime import UTC, datetime

from app.change_intelligence.providers.contracts import (
    ChangeIntelligenceProviders,
    TeamDirectoryProvider,
)
from app.change_intelligence.providers.errors import ProviderError
from app.change_intelligence.schemas.context import (
    AnalysisContext,
    AssignmentState,
    CompletenessStatus,
    DataCompleteness,
    DataQualityCode,
    DataQualityIssue,
    EmployeeContext,
    EmployeeTaskRelationship,
    OrganizationContext,
    ProjectContext,
    ProviderMetadata,
    ProviderState,
    PullRequestBundle,
    PullRequestContext,
    RepositoryContext,
    ResolutionStatus,
    SourceSystem,
    TaskActivityContext,
    TaskAssignmentContext,
    TaskCommitRelationship,
    TaskContext,
    TaskPullRequestRelationship,
    TaskRepositoryRelationship,
    TeamContext,
    UnresolvedReference,
)
from app.change_intelligence.services.normalization import (
    normalize_source_records,
    stable_unique_ids,
)
from app.change_intelligence.services.mapping_projection import MappingProjectionService
from app.change_intelligence.services.relationship_mapping import (
    RelationshipMappingService,
    TaskAssociationResult,
)
from app.change_intelligence.storage.mapping_review_store import MappingReviewStoreProtocol


class ContextNotFoundError(Exception):
    """The requested GitHub pull request does not exist in its source."""


class ChangeIntelligenceService:
    def __init__(
        self,
        providers: ChangeIntelligenceProviders,
        *,
        relationship_mapping: RelationshipMappingService | None = None,
        mapping_review_store: MappingReviewStoreProtocol | None = None,
        mapping_projection: MappingProjectionService | None = None,
    ) -> None:
        self.providers = providers
        self.relationship_mapping = relationship_mapping or RelationshipMappingService()
        self.mapping_review_store = mapping_review_store
        self.mapping_projection = mapping_projection or MappingProjectionService()

    async def list_organizations(self) -> list[OrganizationContext]:
        return await self.providers.organization.list_organizations()

    async def get_organization(self, organization_id: str) -> OrganizationContext | None:
        return await self.providers.organization.get_organization(organization_id)

    async def list_employees(
        self, organization_id: str | None = None
    ) -> list[EmployeeContext]:
        return await self.providers.organization.list_employees(organization_id)

    async def list_projects(
        self, organization_id: str | None = None
    ) -> list[ProjectContext]:
        return await self.providers.project_task.list_projects(organization_id)

    async def list_tasks(self, project_id: str | None = None) -> list[TaskContext]:
        return await self.providers.project_task.list_tasks(project_id)

    async def list_repositories(self) -> list[RepositoryContext]:
        return await self.providers.pull_request.list_repositories()

    async def list_pull_requests(
        self, repository_id: str | None = None
    ) -> list[PullRequestContext]:
        return await self.providers.pull_request.list_pull_requests(repository_id)

    async def get_context(
        self,
        repository_id: str,
        pull_request_number: int,
        *,
        task_id: str | None = None,
    ) -> AnalysisContext:
        now = datetime.now(UTC)
        provider_events: dict[SourceSystem, tuple[ProviderState, str | None]] = {}
        unresolved: list[UnresolvedReference] = []
        quality_issues: list[DataQualityIssue] = []

        try:
            bundle = await self.providers.pull_request.get_pull_request_bundle(
                repository_id, pull_request_number
            )
        except ProviderError:
            raise
        if bundle is None:
            raise ContextNotFoundError(
                f"Pull request {pull_request_number} was not found in repository {repository_id}."
            )
        bundle = self._normalize_bundle_contributors(bundle, quality_issues)
        self._record_success(provider_events, SourceSystem.GITHUB)
        requested_task = (task_id or "").strip()
        if requested_task:
            from app.change_intelligence.schemas.context import TaskReferenceContext

            refs = list(bundle.pull_request.task_references)
            if not any(item.task_id == requested_task for item in refs):
                refs.append(TaskReferenceContext(task_id=requested_task))
            bundle = bundle.model_copy(
                update={
                    "pull_request": bundle.pull_request.model_copy(
                        update={"task_references": refs}
                    )
                }
            )

        association = await self.relationship_mapping.resolve_task_for_bundle(
            bundle,
            self.providers.project_task,
            requested_at=now,
        )
        quality_issues.extend(association.data_quality_issues)
        if association.provider_error is not None:
            self._record_failure(
                provider_events,
                association.provider_error.provider,
                association.provider_error.message,
            )
        if association.task is not None:
            self._record_success(provider_events, SourceSystem.TEAM2)
        elif association.provider_error is None:
            self._record_success(provider_events, SourceSystem.TEAM2)

        task = association.task
        if task is None:
            unresolved.append(
                UnresolvedReference(
                    entity_type="task_association",
                    source_id=bundle.pull_request.pull_request_id,
                    status=association.context.status,
                    message=association.context.explanation,
                    candidate_source_ids=association.context.candidate_task_ids,
                )
            )

        project: ProjectContext | None = None
        organization: OrganizationContext | None = None
        target_activity: list[TaskActivityContext] = []
        activities_by_task: dict[str, list[TaskActivityContext]] = {}
        source_tasks: list[TaskContext] = []
        conflicting_task_ids: set[str] = set()

        if task is not None:
            try:
                project = await self.providers.project_task.get_project(task.project_id)
                self._record_success(provider_events, SourceSystem.TEAM2)
                if project is None:
                    unresolved.append(
                        UnresolvedReference(
                            entity_type="project",
                            source_id=task.project_id,
                            status=ResolutionStatus.MISSING,
                            message="The Team 2 task references a project that was not found.",
                        )
                    )
            except ProviderError as exc:
                self._record_failure(provider_events, exc.provider, exc.message)
                unresolved.append(
                    UnresolvedReference(
                        entity_type="project",
                        source_id=task.project_id,
                        status=ResolutionStatus.UNAVAILABLE,
                        message=exc.message,
                    )
                )

            try:
                target_activity = await self.providers.project_task.list_task_activity(
                    task.task_id
                )
                target_activity, issues = normalize_source_records(
                    target_activity,
                    source_id=lambda item: item.activity_id,
                    entity_type="task_activity",
                    source=SourceSystem.TEAM2,
                )
                quality_issues.extend(issues)
                activities_by_task[task.task_id] = target_activity
                self._record_success(provider_events, SourceSystem.TEAM2)
            except ProviderError as exc:
                self._record_failure(provider_events, exc.provider, exc.message)
                unresolved.append(
                    UnresolvedReference(
                        entity_type="task_activity",
                        source_id=task.task_id,
                        status=ResolutionStatus.UNAVAILABLE,
                        message=exc.message,
                    )
                )

            try:
                source_tasks = await self.providers.project_task.list_tasks(task.project_id)
                source_tasks, issues = normalize_source_records(
                    source_tasks,
                    source_id=lambda item: item.task_id,
                    entity_type="task",
                    source=SourceSystem.TEAM2,
                )
                quality_issues.extend(issues)
                conflicting_task_ids = {
                    issue.source_id
                    for issue in issues
                    if issue.code == DataQualityCode.CONFLICTING_SOURCE_RECORD
                    and issue.source_id
                }
                self._record_success(provider_events, SourceSystem.TEAM2)
            except ProviderError as exc:
                source_tasks = [task]
                self._record_failure(provider_events, exc.provider, exc.message)
                unresolved.append(
                    UnresolvedReference(
                        entity_type="related_tasks",
                        source_id=task.project_id,
                        status=ResolutionStatus.UNAVAILABLE,
                        message=exc.message,
                    )
                )

            if project is not None:
                try:
                    organization = await self.providers.organization.get_organization(
                        project.organization_id
                    )
                    self._record_success(provider_events, SourceSystem.TEAM1)
                    if organization is None:
                        unresolved.append(
                            UnresolvedReference(
                                entity_type="organization",
                                source_id=project.organization_id,
                                status=ResolutionStatus.MISSING,
                                message="The Team 2 project references an unknown Team 1 organization.",
                            )
                        )
                except ProviderError as exc:
                    self._record_failure(provider_events, exc.provider, exc.message)
                    unresolved.append(
                        UnresolvedReference(
                            entity_type="organization",
                            source_id=project.organization_id,
                            status=ResolutionStatus.UNAVAILABLE,
                            message=exc.message,
                        )
                    )

        relevant_tasks = self._relevant_tasks(task, source_tasks, target_activity)
        relevant_task_ids = {item.task_id for item in relevant_tasks}
        quality_issues = [
            issue
            for issue in quality_issues
            if issue.entity_type != "task"
            or issue.source_id in relevant_task_ids
        ]
        for conflicting_task_id in sorted(conflicting_task_ids & relevant_task_ids):
            unresolved.append(
                UnresolvedReference(
                    entity_type="task",
                    source_id=conflicting_task_id,
                    status=ResolutionStatus.CONFLICTING,
                    message="Multiple non-identical Team 2 task records share this source ID.",
                    candidate_source_ids=[conflicting_task_id],
                )
            )
        if task is not None:
            for related_task in relevant_tasks:
                if related_task.task_id == task.task_id or related_task.task_id in conflicting_task_ids:
                    continue
                try:
                    activities = await self.providers.project_task.list_task_activity(
                        related_task.task_id
                    )
                    activities, issues = normalize_source_records(
                        activities,
                        source_id=lambda item: item.activity_id,
                        entity_type="task_activity",
                        source=SourceSystem.TEAM2,
                    )
                    quality_issues.extend(issues)
                    activities_by_task[related_task.task_id] = activities
                    self._record_success(provider_events, SourceSystem.TEAM2)
                except ProviderError as exc:
                    self._record_failure(provider_events, exc.provider, exc.message)
                    unresolved.append(
                        UnresolvedReference(
                            entity_type="task_activity",
                            source_id=related_task.task_id,
                            status=ResolutionStatus.UNAVAILABLE,
                            message=exc.message,
                        )
                    )

        current_assignments: list[TaskAssignmentContext] = []
        assignment_history: list[TaskAssignmentContext] = []
        employee_task_relationships: list[EmployeeTaskRelationship] = []
        employee_ids: set[str] = set()
        if task is not None:
            for related_task in relevant_tasks:
                if related_task is not task and related_task.task_id in conflicting_task_ids:
                    continue
                activities = activities_by_task.get(related_task.task_id, [])
                current, history, issues = self.relationship_mapping.assignment_history(
                    related_task, activities
                )
                quality_issues.extend(issues)
                if related_task.task_id == task.task_id:
                    current_assignments = current
                    assignment_history = history
                employee_task_relationships.extend(
                    self.relationship_mapping.employee_task_relationships(
                        related_task, activities, [*current, *history]
                    )
                )
                employee_ids.update(
                    value
                    for value in (
                        related_task.assignee_employee_id,
                        related_task.created_by_employee_id,
                    )
                    if value
                )
                employee_ids.update(item.employee_id for item in [*current, *history])
                employee_ids.update(
                    activity.actor_employee_id
                    for activity in activities
                    if activity.actor_employee_id
                )

        employees, employee_lookup, employee_unresolved, employee_issues = (
            await self._resolve_employees(
                employee_ids,
                organization.organization_id if organization else None,
                provider_events,
            )
        )
        unresolved.extend(employee_unresolved)
        quality_issues.extend(employee_issues)
        teams = await self._resolve_teams(
            employees,
            organization.organization_id if organization else None,
            provider_events,
            unresolved,
        )
        task_assignee = (
            employee_lookup.get(task.assignee_employee_id)
            if task is not None and task.assignee_employee_id
            else None
        )
        task_creator = (
            employee_lookup.get(task.created_by_employee_id)
            if task is not None and task.created_by_employee_id
            else None
        )

        if task is not None and task.assignee_employee_id and task_assignee is None:
            unresolved.append(
                UnresolvedReference(
                    entity_type="task_assignee",
                    source_id=task.assignee_employee_id,
                    status=ResolutionStatus.MISSING,
                    message="The current Team 2 assignee ID did not resolve to a Team 1 employee.",
                )
            )
        if task is not None and task.created_by_employee_id and task_creator is None:
            unresolved.append(
                UnresolvedReference(
                    entity_type="task_creator",
                    source_id=task.created_by_employee_id,
                    status=ResolutionStatus.MISSING,
                    message="The Team 2 task creator ID did not resolve to a Team 1 employee.",
                )
            )
        if task is not None and task.assignee_employee_id is None:
            quality_issues.append(
                DataQualityIssue(
                    code=DataQualityCode.MISSING_OPTIONAL_METADATA,
                    entity_type="task_assignee",
                    source_id=task.task_id,
                    message="The Team 2 task has no current assignee ID.",
                    source=SourceSystem.TEAM2,
                )
            )
        if task is not None and task.created_by_employee_id is None:
            quality_issues.append(
                DataQualityIssue(
                    code=DataQualityCode.MISSING_OPTIONAL_METADATA,
                    entity_type="task_creator",
                    source_id=task.task_id,
                    message="The Team 2 task has no creator employee ID.",
                    source=SourceSystem.TEAM2,
                )
            )

        discovery = await self._discover_task_pull_requests(
            task,
            bundle,
            association,
            provider_events,
            unresolved,
            quality_issues,
            now,
        )
        all_pr_bundles = [bundle, *discovery["related_bundles"]]

        commits, issues = normalize_source_records(
            [commit for pr_bundle in all_pr_bundles for commit in pr_bundle.commits],
            source_id=lambda item: f"{item.repository_id}:{item.commit_sha}",
            entity_type="commit",
            source=SourceSystem.GITHUB,
        )
        quality_issues.extend(issues)
        target_commits, issues = normalize_source_records(
            bundle.commits,
            source_id=lambda item: f"{item.repository_id}:{item.commit_sha}",
            entity_type="commit",
            source=SourceSystem.GITHUB,
        )
        quality_issues.extend(issues)
        changed_files, issues = normalize_source_records(
            bundle.changed_files,
            source_id=lambda item: f"{bundle.repository.repository_id}:{item.path}",
            entity_type="changed_file",
            source=SourceSystem.GITHUB,
        )
        quality_issues.extend(issues)

        for pr_bundle in all_pr_bundles:
            if pr_bundle.pull_request.creator is None:
                quality_issues.append(
                    DataQualityIssue(
                        code=DataQualityCode.MISSING_OPTIONAL_METADATA,
                        entity_type="pull_request_creator",
                        source_id=pr_bundle.pull_request.pull_request_id,
                        message="The source PR record has no creator metadata.",
                        source=SourceSystem.GITHUB,
                    )
                )
            if (
                pr_bundle.pull_request.created_at is None
                or pr_bundle.pull_request.updated_at is None
            ):
                quality_issues.append(
                    DataQualityIssue(
                        code=DataQualityCode.MISSING_OPTIONAL_METADATA,
                        entity_type="pull_request_timestamps",
                        source_id=pr_bundle.pull_request.pull_request_id,
                        message="The PR creation or update timestamp is missing.",
                        source=SourceSystem.GITHUB,
                    )
                )
            if not pr_bundle.pull_request.contributors:
                quality_issues.append(
                    DataQualityIssue(
                        code=DataQualityCode.MISSING_OPTIONAL_METADATA,
                        entity_type="pull_request_contributors",
                        source_id=pr_bundle.pull_request.pull_request_id,
                        message="The source PR record has no contributor metadata.",
                        source=SourceSystem.GITHUB,
                    )
                )
            for commit in pr_bundle.commits:
                if commit.author is None or commit.authored_at is None:
                    quality_issues.append(
                        DataQualityIssue(
                            code=DataQualityCode.MISSING_OPTIONAL_METADATA,
                            entity_type="commit_metadata",
                            source_id=commit.commit_sha,
                            message="Commit author or authored timestamp metadata is missing.",
                            source=SourceSystem.GITHUB,
                        )
                    )
            for changed_file in pr_bundle.changed_files:
                if changed_file.diff is None:
                    quality_issues.append(
                        DataQualityIssue(
                            code=DataQualityCode.MISSING_OPTIONAL_METADATA,
                            entity_type="changed_file_diff",
                            source_id=changed_file.path,
                            message="The provider did not supply a diff for this changed file.",
                            source=SourceSystem.GITHUB,
                        )
                    )

        task_commit_relationships = [
            TaskCommitRelationship(
                task_id=task.task_id,
                repository_id=commit.repository_id,
                pull_request_id=pr_bundle.pull_request.pull_request_id,
                commit_sha=commit.commit_sha,
            )
            for pr_bundle in all_pr_bundles
            for commit in pr_bundle.commits
        ] if task is not None else []
        task_commit_relationships = self._unique_relationships(
            task_commit_relationships,
            key=lambda item: (item.task_id, item.pull_request_id, item.commit_sha),
        )

        repositories, task_repository_relationships, repository_unresolved, repo_issues = (
            self._build_repository_relationships(
                task,
                bundle,
                discovery["related_bundles"],
                discovery["relationships"],
                discovery["repositories"],
            )
        )
        unresolved.extend(repository_unresolved)
        quality_issues.extend(repo_issues)

        primary_relationship = TaskPullRequestRelationship(
            task_id=task.task_id if task else None,
            repository_id=bundle.repository.repository_id,
            pull_request_id=bundle.pull_request.pull_request_id,
            pull_request_number=bundle.pull_request.number,
            status=association.context.status,
            method=association.context.method,
            candidate_task_ids=association.context.candidate_task_ids,
            provenance=[SourceSystem.GITHUB, SourceSystem.TEAM2],
            resolved_at=association.context.resolved_at,
        )
        pull_request_relationships = self._unique_relationships(
            [primary_relationship, *discovery["relationships"]],
            key=lambda item: (item.repository_id, item.pull_request_id, item.task_id),
        )
        related_commits = [
            commit
            for pr_bundle in discovery["related_bundles"]
            for commit in pr_bundle.commits
        ]
        related_commits, issues = normalize_source_records(
            related_commits,
            source_id=lambda item: f"{item.repository_id}:{item.commit_sha}",
            entity_type="related_commit",
            source=SourceSystem.GITHUB,
        )
        quality_issues.extend(issues)

        subtasks = [
            related_task
            for related_task in relevant_tasks
            if task is not None and related_task.parent_task_id == task.task_id
        ]
        related_tasks = [
            related_task
            for related_task in relevant_tasks
            if task is not None and related_task.task_id != task.task_id
        ]
        missing_components = self._missing_components(
            organization=organization,
            project=project,
            task=task,
            activity_available=(task is None or task.task_id in activities_by_task),
            task_assignee=task_assignee,
            task_creator=task_creator,
            repository_relations=task_repository_relationships if task else [],
        )
        self._deduplicate_unresolved(unresolved)
        quality_issues = self._unique_relationships(
            quality_issues,
            key=lambda item: (item.code, item.entity_type, item.source_id, item.message),
        )
        provider_metadata = [
            ProviderMetadata(
                provider=provider,
                state=state,
                retrieved_at=now,
                message=message,
            )
            for provider, (state, message) in sorted(
                provider_events.items(), key=lambda item: item[0].value
            )
        ]
        has_provider_gaps = any(
            state != ProviderState.AVAILABLE for state, _ in provider_events.values()
        )
        completeness_status = (
            CompletenessStatus.COMPLETE
            if not missing_components and not unresolved and not quality_issues and not has_provider_gaps
            else CompletenessStatus.PARTIAL
        )

        context = AnalysisContext(
            requested_at=now,
            organization=organization,
            project=project,
            task=task,
            subtasks=subtasks,
            related_tasks=related_tasks,
            task_activity=target_activity,
            employees=employees,
            task_assignee=task_assignee,
            task_creator=task_creator,
            teams=teams,
            repository=bundle.repository,
            repositories=repositories,
            pull_request=bundle.pull_request,
            related_pull_requests=discovery["related_pull_requests"],
            base_branch=bundle.base,
            head_branch=bundle.head,
            commits=target_commits,
            related_commits=related_commits,
            changed_files=changed_files,
            pull_request_reviews=list(bundle.reviews),
            task_association=association.context,
            current_assignments=current_assignments,
            assignment_history=assignment_history,
            task_pull_request_relationships=pull_request_relationships,
            task_repository_relationships=task_repository_relationships,
            task_commit_relationships=task_commit_relationships,
            employee_task_relationships=employee_task_relationships,
            data_quality_issues=quality_issues,
            providers=provider_metadata,
            completeness=DataCompleteness(
                status=completeness_status,
                missing_components=missing_components,
                unresolved_references=unresolved,
            ),
        )
        return self._attach_mapping_projections(context)

    def _attach_mapping_projections(self, context: AnalysisContext) -> AnalysisContext:
        """Read-only projection of review decisions; never mutates provider evidence."""
        reviews = []
        if self.mapping_review_store is not None:
            reviews = self.mapping_projection.load_reviews_for_context(
                context,
                get_record=self.mapping_review_store.get,
            )
        projections = self.mapping_projection.project(context, reviews)
        return context.model_copy(update={"mapping_projections": projections})

    async def _resolve_teams(
        self,
        employees: list[EmployeeContext],
        organization_id: str | None,
        provider_events: dict[SourceSystem, tuple[ProviderState, str | None]],
        unresolved: list[UnresolvedReference],
    ) -> list[TeamContext]:
        """Teams explicitly referenced by resolved employees; never inferred."""
        referenced = sorted({team_id for item in employees for team_id in item.team_ids})
        directory = self.providers.organization
        if not referenced or not isinstance(directory, TeamDirectoryProvider):
            return []
        try:
            listed = await directory.list_teams(organization_id)
            self._record_success(provider_events, SourceSystem.TEAM1)
        except ProviderError as exc:
            self._record_failure(provider_events, exc.provider, exc.message)
            unresolved.append(
                UnresolvedReference(
                    entity_type="teams",
                    source_id=organization_id,
                    status=ResolutionStatus.UNAVAILABLE,
                    message=exc.message,
                )
            )
            return []
        by_id = {team.team_id: team for team in listed}
        for team_id in referenced:
            if team_id not in by_id:
                unresolved.append(
                    UnresolvedReference(
                        entity_type="team",
                        source_id=team_id,
                        status=ResolutionStatus.MISSING,
                        message="A Team 1 employee references a team the directory did not return.",
                    )
                )
        return [by_id[team_id] for team_id in referenced if team_id in by_id]

    async def _resolve_employees(
        self,
        employee_ids: set[str],
        organization_id: str | None,
        provider_events: dict[SourceSystem, tuple[ProviderState, str | None]],
    ) -> tuple[
        list[EmployeeContext],
        dict[str, EmployeeContext],
        list[UnresolvedReference],
        list[DataQualityIssue],
    ]:
        if not employee_ids:
            return [], {}, [], []

        unresolved: list[UnresolvedReference] = []
        issues: list[DataQualityIssue] = []
        listed: list[EmployeeContext] = []
        try:
            listed = await self.providers.organization.list_employees(organization_id)
            listed, duplicate_issues = normalize_source_records(
                listed,
                source_id=lambda item: item.employee_id,
                entity_type="employee",
                source=SourceSystem.TEAM1,
            )
            issues.extend(duplicate_issues)
            self._record_success(provider_events, SourceSystem.TEAM1)
        except ProviderError as exc:
            self._record_failure(provider_events, exc.provider, exc.message)
            unresolved.append(
                UnresolvedReference(
                    entity_type="employees",
                    source_id=organization_id,
                    status=ResolutionStatus.UNAVAILABLE,
                    message=exc.message,
                )
            )

        records_by_id: dict[str, list[EmployeeContext]] = {}
        for employee in listed:
            records_by_id.setdefault(employee.employee_id, []).append(employee)

        selected: dict[str, EmployeeContext] = {}
        variants: list[EmployeeContext] = []
        queue = list(sorted(employee_ids))
        visited: set[str] = set()
        while queue:
            employee_id = queue.pop(0)
            if employee_id in visited:
                continue
            visited.add(employee_id)
            records = records_by_id.get(employee_id, [])
            if not records:
                try:
                    direct = await self.providers.organization.get_employee(employee_id)
                    self._record_success(provider_events, SourceSystem.TEAM1)
                    if direct is not None:
                        records = [direct]
                        records_by_id[employee_id] = records
                except ProviderError as exc:
                    self._record_failure(provider_events, exc.provider, exc.message)
                    unresolved.append(
                        UnresolvedReference(
                            entity_type="employee",
                            source_id=employee_id,
                            status=ResolutionStatus.UNAVAILABLE,
                            message=exc.message,
                        )
                    )

            if not records:
                if not any(
                    item.entity_type == "employee" and item.source_id == employee_id
                    for item in unresolved
                ):
                    unresolved.append(
                        UnresolvedReference(
                            entity_type="employee",
                            source_id=employee_id,
                            status=ResolutionStatus.MISSING,
                            message="A source employee reference did not resolve.",
                        )
                    )
                continue

            variants.extend(records)
            if len(records) > 1:
                unresolved.append(
                    UnresolvedReference(
                        entity_type="employee",
                        source_id=employee_id,
                        status=ResolutionStatus.AMBIGUOUS,
                        message="Multiple non-identical Team 1 records share this employee ID.",
                        candidate_source_ids=[employee_id],
                    )
                )
                continue

            if organization_id and records[0].organization_id != organization_id:
                unresolved.append(
                    UnresolvedReference(
                        entity_type="employee_organization",
                        source_id=employee_id,
                        status=ResolutionStatus.CONFLICTING,
                        message="The employee belongs to a different Team 1 organization.",
                        candidate_source_ids=[organization_id, records[0].organization_id],
                    )
                )
                issues.append(
                    DataQualityIssue(
                        code=DataQualityCode.CONFLICTING_SOURCE_RECORD,
                        entity_type="employee_organization",
                        source_id=employee_id,
                        message="The employee's organization ID conflicts with the project organization.",
                        candidate_source_ids=[organization_id, records[0].organization_id],
                        source=SourceSystem.TEAM1,
                    )
                )
                continue

            selected[employee_id] = records[0]
            manager_id = records[0].manager_employee_id
            if manager_id and manager_id not in visited:
                queue.append(manager_id)

        for employee_id, employee in selected.items():
            path: set[str] = set()
            cursor_id: str | None = employee_id
            while cursor_id and cursor_id in selected:
                if cursor_id in path:
                    issues.append(
                        DataQualityIssue(
                            code=DataQualityCode.REPORTING_CYCLE,
                            entity_type="employee_reporting_relationship",
                            source_id=employee_id,
                            message="A cycle was found in Team 1 employee reporting relationships.",
                            candidate_source_ids=sorted(path),
                            source=SourceSystem.TEAM1,
                        )
                    )
                    unresolved.append(
                        UnresolvedReference(
                            entity_type="employee_reporting_relationship",
                            source_id=employee_id,
                            status=ResolutionStatus.CONFLICTING,
                            message="The employee reporting chain contains a cycle.",
                            candidate_source_ids=sorted(path),
                        )
                    )
                    break
                path.add(cursor_id)
                cursor_id = selected[cursor_id].manager_employee_id

        variants, duplicate_issues = normalize_source_records(
            variants,
            source_id=lambda item: item.employee_id,
            entity_type="employee",
            source=SourceSystem.TEAM1,
        )
        issues.extend(duplicate_issues)
        # A cycle is preserved by the original manager IDs and does not recurse forever.
        return variants, selected, unresolved, issues

    async def _discover_task_pull_requests(
        self,
        task: TaskContext | None,
        target_bundle: PullRequestBundle,
        target_association: TaskAssociationResult,
        provider_events: dict[SourceSystem, tuple[ProviderState, str | None]],
        unresolved: list[UnresolvedReference],
        quality_issues: list[DataQualityIssue],
        requested_at: datetime,
    ) -> dict[str, list]:
        related_bundles: list[PullRequestBundle] = []
        related_pull_requests: list[PullRequestContext] = []
        relationships: list[TaskPullRequestRelationship] = []
        repositories: list[RepositoryContext] = [target_bundle.repository]
        if task is None:
            return {
                "related_bundles": related_bundles,
                "related_pull_requests": related_pull_requests,
                "relationships": relationships,
                "repositories": repositories,
            }

        repository_issues: list[DataQualityIssue] = []
        try:
            repositories = await self.providers.pull_request.list_repositories()
            repositories, repository_issues = normalize_source_records(
                repositories,
                source_id=lambda item: item.repository_id,
                entity_type="repository",
                source=SourceSystem.GITHUB,
            )
            self._record_success(provider_events, SourceSystem.GITHUB)
        except ProviderError as exc:
            repositories = [target_bundle.repository]
            self._record_failure(provider_events, exc.provider, exc.message)
            unresolved.append(
                UnresolvedReference(
                    entity_type="repositories",
                    status=ResolutionStatus.UNAVAILABLE,
                    message=exc.message,
                )
            )

        repository_ids = stable_unique_ids(
            [target_bundle.repository.repository_id, *task.repository_ids]
        )
        relevant_repository_ids = set(repository_ids)
        quality_issues.extend(
            issue
            for issue in repository_issues
            if issue.source_id in relevant_repository_ids
        )
        repository_lookup = {item.repository_id: item for item in repositories}
        repository_lookup.setdefault(
            target_bundle.repository.repository_id, target_bundle.repository
        )
        pull_requests: list[PullRequestContext] = []
        for related_repository_id in repository_ids:
            try:
                page = await self.providers.pull_request.list_pull_requests(
                    related_repository_id
                )
                pull_requests.extend(page)
                self._record_success(provider_events, SourceSystem.GITHUB)
            except ProviderError as exc:
                self._record_failure(provider_events, exc.provider, exc.message)
                unresolved.append(
                    UnresolvedReference(
                        entity_type="pull_requests",
                        source_id=related_repository_id,
                        status=ResolutionStatus.UNAVAILABLE,
                        message=exc.message,
                    )
                )

        if not any(
            item.pull_request_id == target_bundle.pull_request.pull_request_id
            for item in pull_requests
        ):
            pull_requests.append(target_bundle.pull_request)
        pull_requests, pull_request_issues = normalize_source_records(
            pull_requests,
            source_id=lambda item: item.pull_request_id,
            entity_type="pull_request",
            source=SourceSystem.GITHUB,
        )
        pull_request_issues_by_id: dict[str, list[DataQualityIssue]] = {}
        for issue in pull_request_issues:
            if issue.source_id:
                pull_request_issues_by_id.setdefault(issue.source_id, []).append(issue)

        task_id = task.task_id
        # Live GitHub providers enumerate every PR in the allowlisted repository.
        # Fetching a full bundle for each one hangs hybrid Modules 1–12. Pre-resolve
        # associations cheaply and only hydrate bundles for PRs linked to this task.
        # Mock providers keep the previous behaviour (branch-metadata discovery).
        from app.change_intelligence.providers.github_live import LivePullRequestProvider

        live_github = isinstance(self.providers.pull_request, LivePullRequestProvider)
        for pull_request in pull_requests:
            if pull_request.pull_request_id == target_bundle.pull_request.pull_request_id:
                quality_issues.extend(
                    pull_request_issues_by_id.get(pull_request.pull_request_id, [])
                )
                continue
            if live_github:
                prefilter = await self.relationship_mapping.resolve_task_for_pull_request(
                    pull_request,
                    self.providers.project_task,
                    requested_at=requested_at,
                )
                linked_to_task = (
                    (prefilter.task is not None and prefilter.task.task_id == task_id)
                    or task_id in prefilter.context.candidate_task_ids
                    or any(ref.task_id == task_id for ref in pull_request.task_references)
                )
                if not linked_to_task:
                    continue
            try:
                linked_bundle = await self.providers.pull_request.get_pull_request_bundle(
                    pull_request.repository_id, pull_request.number
                )
            except ProviderError as exc:
                self._record_failure(provider_events, exc.provider, exc.message)
                if any(
                    ref.task_id == task_id for ref in pull_request.task_references
                ):
                    quality_issues.extend(
                        pull_request_issues_by_id.get(pull_request.pull_request_id, [])
                    )
                    relationships.append(
                        TaskPullRequestRelationship(
                            task_id=task_id,
                            repository_id=pull_request.repository_id,
                            pull_request_id=pull_request.pull_request_id,
                            pull_request_number=pull_request.number,
                            status=ResolutionStatus.UNAVAILABLE,
                            method=target_association.context.method,
                            candidate_task_ids=[task_id],
                            provenance=[SourceSystem.GITHUB, SourceSystem.TEAM2],
                            resolved_at=requested_at,
                        )
                    )
                unresolved.append(
                    UnresolvedReference(
                        entity_type="related_pull_request_context",
                        source_id=pull_request.pull_request_id,
                        status=ResolutionStatus.UNAVAILABLE,
                        message=exc.message,
                    )
                )
                continue
            if linked_bundle is None:
                result = await self.relationship_mapping.resolve_task_for_pull_request(
                    pull_request,
                    self.providers.project_task,
                    requested_at=requested_at,
                )
                if result.provider_error is not None:
                    self._record_failure(
                        provider_events,
                        result.provider_error.provider,
                        result.provider_error.message,
                    )
                else:
                    self._record_success(provider_events, SourceSystem.TEAM2)
                candidate_matches = task_id in result.context.candidate_task_ids
                if result.task is not None and result.task.task_id == task_id:
                    quality_issues.extend(result.data_quality_issues)
                    quality_issues.extend(
                        pull_request_issues_by_id.get(pull_request.pull_request_id, [])
                    )
                    related_pull_requests.append(pull_request)
                    relationships.append(
                        TaskPullRequestRelationship(
                            task_id=task_id,
                            repository_id=pull_request.repository_id,
                            pull_request_id=pull_request.pull_request_id,
                            pull_request_number=pull_request.number,
                            status=ResolutionStatus.RESOLVED,
                            method=result.context.method,
                            candidate_task_ids=[task_id],
                            provenance=[SourceSystem.GITHUB, SourceSystem.TEAM2],
                            resolved_at=requested_at,
                        )
                    )
                    unresolved.append(
                        UnresolvedReference(
                            entity_type="related_pull_request_context",
                            source_id=pull_request.pull_request_id,
                            status=ResolutionStatus.MISSING,
                            message="The related PR is linked, but its branch, commit and diff bundle is missing.",
                            candidate_source_ids=[task_id],
                        )
                    )
                elif candidate_matches:
                    quality_issues.extend(result.data_quality_issues)
                    quality_issues.extend(
                        pull_request_issues_by_id.get(pull_request.pull_request_id, [])
                    )
                    relationships.append(
                        TaskPullRequestRelationship(
                            task_id=task_id,
                            repository_id=pull_request.repository_id,
                            pull_request_id=pull_request.pull_request_id,
                            pull_request_number=pull_request.number,
                            status=result.context.status,
                            method=result.context.method,
                            candidate_task_ids=result.context.candidate_task_ids,
                            provenance=[SourceSystem.GITHUB, SourceSystem.TEAM2],
                            resolved_at=requested_at,
                        )
                    )
                    unresolved.append(
                        UnresolvedReference(
                            entity_type="task_pull_request_relationship",
                            source_id=pull_request.pull_request_id,
                            status=result.context.status,
                            message=result.context.explanation,
                            candidate_source_ids=result.context.candidate_task_ids,
                        )
                    )
                elif result.context.status == ResolutionStatus.MISSING:
                    unresolved.append(
                        UnresolvedReference(
                            entity_type="related_pull_request_association",
                            source_id=pull_request.pull_request_id,
                            status=ResolutionStatus.UNAVAILABLE,
                            message=(
                                "The PR bundle is unavailable, so branch metadata could not be "
                                "checked for an explicit task reference."
                            ),
                        )
                    )
                continue

            linked_contributor_issues: list[DataQualityIssue] = []
            linked_bundle = self._normalize_bundle_contributors(
                linked_bundle, linked_contributor_issues
            )

            result = await self.relationship_mapping.resolve_task_for_bundle(
                linked_bundle,
                self.providers.project_task,
                requested_at=requested_at,
            )
            if result.provider_error is not None:
                self._record_failure(
                    provider_events,
                    result.provider_error.provider,
                    result.provider_error.message,
                )
            if result.task is not None or result.provider_error is None:
                self._record_success(provider_events, SourceSystem.TEAM2)
            candidate_matches = task_id in result.context.candidate_task_ids
            if result.task is not None and result.task.task_id == task_id:
                quality_issues.extend(result.data_quality_issues)
                quality_issues.extend(linked_contributor_issues)
                quality_issues.extend(
                    pull_request_issues_by_id.get(pull_request.pull_request_id, [])
                )
                related_bundles.append(linked_bundle)
                related_pull_requests.append(linked_bundle.pull_request)
                relationships.append(
                    TaskPullRequestRelationship(
                        task_id=task_id,
                        repository_id=linked_bundle.repository.repository_id,
                        pull_request_id=linked_bundle.pull_request.pull_request_id,
                        pull_request_number=linked_bundle.pull_request.number,
                        status=ResolutionStatus.RESOLVED,
                        method=result.context.method,
                        candidate_task_ids=[task_id],
                        provenance=[SourceSystem.GITHUB, SourceSystem.TEAM2],
                        resolved_at=requested_at,
                    )
                )
            elif candidate_matches or result.context.status == ResolutionStatus.CONFLICTING and any(
                ref.task_id == task_id
                for ref in [
                    *result.context.pull_request_references,
                    *result.context.branch_references,
                ]
            ):
                quality_issues.extend(result.data_quality_issues)
                quality_issues.extend(linked_contributor_issues)
                quality_issues.extend(
                    pull_request_issues_by_id.get(pull_request.pull_request_id, [])
                )
                relationships.append(
                    TaskPullRequestRelationship(
                        task_id=task_id,
                        repository_id=linked_bundle.repository.repository_id,
                        pull_request_id=linked_bundle.pull_request.pull_request_id,
                        pull_request_number=linked_bundle.pull_request.number,
                        status=result.context.status,
                        method=result.context.method,
                        candidate_task_ids=result.context.candidate_task_ids,
                        provenance=[SourceSystem.GITHUB, SourceSystem.TEAM2],
                        resolved_at=requested_at,
                    )
                )
                unresolved.append(
                    UnresolvedReference(
                        entity_type="task_pull_request_relationship",
                        source_id=linked_bundle.pull_request.pull_request_id,
                        status=result.context.status,
                        message=result.context.explanation,
                        candidate_source_ids=result.context.candidate_task_ids,
                    )
                )
            elif result.provider_error is not None:
                unresolved.append(
                    UnresolvedReference(
                        entity_type="task_pull_request_discovery",
                        source_id=pull_request.pull_request_id,
                        status=ResolutionStatus.UNAVAILABLE,
                        message=result.provider_error.message,
                    )
                )

        related_pull_requests = self._unique_relationships(
            related_pull_requests,
            key=lambda item: item.model_dump_json(),
        )
        related_bundles = self._unique_relationships(
            related_bundles,
            key=lambda item: item.model_dump_json(),
        )
        return {
            "related_bundles": related_bundles,
            "related_pull_requests": related_pull_requests,
            "relationships": self._unique_relationships(
                relationships,
                key=lambda item: (item.repository_id, item.pull_request_id, item.task_id),
            ),
            "repositories": repositories,
        }

    def _build_repository_relationships(
        self,
        task: TaskContext | None,
        target_bundle: PullRequestBundle,
        related_bundles: list[PullRequestBundle],
        pull_request_relationships: list[TaskPullRequestRelationship],
        source_repositories: list[RepositoryContext],
    ) -> tuple[
        list[RepositoryContext],
        list[TaskRepositoryRelationship],
        list[UnresolvedReference],
        list[DataQualityIssue],
    ]:
        if task is None:
            return [target_bundle.repository], [], [], []
        unresolved: list[UnresolvedReference] = []
        issues: list[DataQualityIssue] = []
        repositories, duplicate_issues = normalize_source_records(
            source_repositories,
            source_id=lambda item: item.repository_id,
            entity_type="repository",
            source=SourceSystem.GITHUB,
        )
        repository_lookup: dict[str, list[RepositoryContext]] = {}
        for repository in repositories:
            repository_lookup.setdefault(repository.repository_id, []).append(repository)
        for pr_bundle in [target_bundle, *related_bundles]:
            existing = repository_lookup.get(pr_bundle.repository.repository_id)
            if existing is None:
                repository_lookup[pr_bundle.repository.repository_id] = [
                    pr_bundle.repository
                ]
            elif not any(
                item.model_dump(mode="json")
                == pr_bundle.repository.model_dump(mode="json")
                for item in existing
            ):
                variants = [*existing, pr_bundle.repository]
                repository_lookup[pr_bundle.repository.repository_id] = variants
                issues.append(
                    DataQualityIssue(
                        code=DataQualityCode.CONFLICTING_SOURCE_RECORD,
                        entity_type="repository",
                        source_id=pr_bundle.repository.repository_id,
                        message="Repository list and PR bundle metadata disagree for one source ID.",
                        candidate_source_ids=[pr_bundle.repository.repository_id],
                        source_variants=[item.model_dump(mode="json") for item in variants],
                        source=SourceSystem.GITHUB,
                    )
                )

        pr_ids_by_repo: dict[str, list[str]] = {}
        for relationship in pull_request_relationships:
            if relationship.status == ResolutionStatus.RESOLVED:
                pr_ids_by_repo.setdefault(relationship.repository_id, []).append(
                    relationship.pull_request_id
                )

        linked_repo_ids = stable_unique_ids(
            [
                *task.repository_ids,
                *[
                    relationship.repository_id
                    for relationship in pull_request_relationships
                    if relationship.status == ResolutionStatus.RESOLVED
                ],
            ]
        )
        linked_repo_id_set = set(linked_repo_ids)
        issues.extend(
            issue
            for issue in duplicate_issues
            if issue.source_id in linked_repo_id_set
        )
        if len(task.repository_ids) != len(stable_unique_ids(task.repository_ids)):
            issues.append(
                DataQualityIssue(
                    code=DataQualityCode.DUPLICATE_SOURCE_RECORD,
                    entity_type="task_repository_reference",
                    source_id=task.task_id,
                    message="Repeated repository IDs in the Team 2 task record were collapsed.",
                    candidate_source_ids=stable_unique_ids(task.repository_ids),
                    source=SourceSystem.TEAM2,
                )
            )
        task_repository_relationships: list[TaskRepositoryRelationship] = []
        selected_repositories: list[RepositoryContext] = []
        for linked_repo_id in linked_repo_ids:
            records = repository_lookup.get(linked_repo_id, [])
            if not records:
                unresolved.append(
                    UnresolvedReference(
                        entity_type="repository",
                        source_id=linked_repo_id,
                        status=ResolutionStatus.MISSING,
                        message="A task repository reference did not resolve in GitHub.",
                    )
                )
            else:
                selected_repositories.extend(records)
                if len(records) > 1:
                    unresolved.append(
                        UnresolvedReference(
                            entity_type="repository",
                            source_id=linked_repo_id,
                            status=ResolutionStatus.AMBIGUOUS,
                            message="Multiple non-identical GitHub repository records share this ID.",
                            candidate_source_ids=[linked_repo_id],
                        )
                    )
            from_task_record = linked_repo_id in task.repository_ids
            task_repository_relationships.append(
                TaskRepositoryRelationship(
                    task_id=task.task_id,
                    repository_id=linked_repo_id,
                    provenance=(
                        [SourceSystem.TEAM2]
                        if from_task_record
                        else [SourceSystem.TEAM2, SourceSystem.GITHUB]
                    ),
                    method=("task_record" if from_task_record else "resolved_task_pull_request"),
                    pull_request_ids=stable_unique_ids(pr_ids_by_repo.get(linked_repo_id, [])),
                )
            )

        if target_bundle.repository.repository_id not in linked_repo_ids:
            selected_repositories.append(target_bundle.repository)
        selected_repositories, selected_issues = normalize_source_records(
            selected_repositories,
            source_id=lambda item: item.repository_id,
            entity_type="context_repository",
            source=SourceSystem.GITHUB,
        )
        issues.extend(selected_issues)
        return selected_repositories, task_repository_relationships, unresolved, issues

    @staticmethod
    def _normalize_bundle_contributors(
        bundle: PullRequestBundle,
        quality_issues: list[DataQualityIssue],
    ) -> PullRequestBundle:
        pull_request = bundle.pull_request
        identified = [
            actor
            for actor in pull_request.contributors
            if actor.source_id or actor.login
        ]
        unidentified = [
            actor
            for actor in pull_request.contributors
            if not actor.source_id and not actor.login
        ]
        normalized, issues = normalize_source_records(
            identified,
            source_id=lambda actor: actor.source_id or actor.login or "",
            entity_type="pull_request_contributor",
            source=SourceSystem.GITHUB,
        )
        quality_issues.extend(issues)
        for actor in unidentified:
            quality_issues.append(
                DataQualityIssue(
                    code=DataQualityCode.MISSING_OPTIONAL_METADATA,
                    entity_type="pull_request_contributor",
                    source_id=pull_request.pull_request_id,
                    message="A PR contributor record has neither a source ID nor a login.",
                    source=SourceSystem.GITHUB,
                )
            )
        normalized_pr = pull_request.model_copy(
            update={"contributors": [*normalized, *unidentified]}
        )
        return bundle.model_copy(update={"pull_request": normalized_pr})

    @staticmethod
    def _relevant_tasks(
        primary: TaskContext | None,
        source_tasks: list[TaskContext],
        primary_activities: list[TaskActivityContext],
    ) -> list[TaskContext]:
        if primary is None:
            return []
        primary_history_ids = {
            item
            for activity in primary_activities
            for item in (
                activity.previous_assignee_employee_id,
                activity.new_assignee_employee_id,
            )
            if item
        }
        related_employee_ids = primary_history_ids | {
            value for value in (primary.assignee_employee_id,) if value
        }
        relevant = [primary]
        for source_task in source_tasks:
            if source_task.task_id == primary.task_id:
                if source_task.model_dump(mode="json") != primary.model_dump(mode="json"):
                    relevant.append(source_task)
                continue
            if (
                source_task.parent_task_id == primary.task_id
                or primary.parent_task_id == source_task.task_id
                or source_task.assignee_employee_id in related_employee_ids
            ):
                relevant.append(source_task)
        return ChangeIntelligenceService._unique_relationships(
            relevant,
            key=lambda item: item.model_dump_json(),
        )

    @staticmethod
    def _missing_components(
        *,
        organization: OrganizationContext | None,
        project: ProjectContext | None,
        task: TaskContext | None,
        activity_available: bool,
        task_assignee: EmployeeContext | None,
        task_creator: EmployeeContext | None,
        repository_relations: list[TaskRepositoryRelationship],
    ) -> list[str]:
        missing = [
            label
            for label, value in (
                ("organization", organization),
                ("project", project),
                ("task", task),
                ("task_assignee", task_assignee),
                ("task_creator", task_creator),
            )
            if value is None
        ]
        if task is not None and not activity_available:
            missing.append("task_activity")
        if task is not None and not repository_relations:
            missing.append("task_repositories")
        return missing

    @staticmethod
    def _deduplicate_unresolved(unresolved: list[UnresolvedReference]) -> None:
        seen: set[tuple[str, str | None, ResolutionStatus, str]] = set()
        unique: list[UnresolvedReference] = []
        for item in unresolved:
            key = (item.entity_type, item.source_id, item.status, item.message)
            if key not in seen:
                unique.append(item)
                seen.add(key)
        unresolved[:] = unique

    @staticmethod
    def _unique_relationships(items: list, *, key):
        unique = []
        seen = set()
        for item in items:
            item_key = key(item)
            if item_key not in seen:
                unique.append(item)
                seen.add(item_key)
        return unique

    @staticmethod
    def _record_success(
        provider_events: dict[SourceSystem, tuple[ProviderState, str | None]],
        provider: SourceSystem,
    ) -> None:
        current = provider_events.get(provider)
        if current is None:
            provider_events[provider] = (ProviderState.AVAILABLE, None)
        elif current[0] == ProviderState.UNAVAILABLE:
            provider_events[provider] = (ProviderState.PARTIAL, current[1])

    @staticmethod
    def _record_failure(
        provider_events: dict[SourceSystem, tuple[ProviderState, str | None]],
        provider: SourceSystem,
        message: str,
    ) -> None:
        current = provider_events.get(provider)
        if current is None:
            provider_events[provider] = (ProviderState.UNAVAILABLE, message)
            return
        state = (
            ProviderState.PARTIAL
            if current[0] == ProviderState.AVAILABLE
            else current[0]
        )
        combined_message = "; ".join(part for part in (current[1], message) if part)
        provider_events[provider] = (state, combined_message)
