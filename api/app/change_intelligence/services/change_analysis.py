"""Orchestrate Task Understanding and Code Change Analysis using effective mappings."""

from __future__ import annotations

from datetime import UTC, datetime

from app.change_intelligence.core.errors import ChangeIntelligenceNotFoundError
from app.change_intelligence.providers.contracts import ChangeIntelligenceProviders
from app.change_intelligence.schemas.analysis import (
    AnalysisStatus,
    ChangeSummary,
    CodeChangeAnalysisResponse,
    CodeChangeAnalysisResult,
    DiffCompleteness,
    MappingAssociationSummary,
    OverallAnalysis,
    OverallScopeClassification,
    TaskUnderstandingResult,
)
from app.change_intelligence.schemas.context import AnalysisContext
from app.change_intelligence.schemas.mapping_projection import (
    EffectiveAvailability,
    ProjectedMappingRelationship,
)
from app.change_intelligence.schemas.mapping_review import MappingRelationshipType
from app.change_intelligence.services.code_change_analysis import CodeChangeAnalysisEngine
from app.change_intelligence.services.context_assembly import (
    ChangeIntelligenceService,
    ContextNotFoundError,
)
from app.change_intelligence.services.task_understanding import TaskUnderstandingService


class ChangeAnalysisService:
    """Read-only Phase 4 analysis facade over assembled context and projections."""

    def __init__(
        self,
        context_service: ChangeIntelligenceService,
        providers: ChangeIntelligenceProviders,
        *,
        task_understanding: TaskUnderstandingService | None = None,
        code_change_analysis: CodeChangeAnalysisEngine | None = None,
    ) -> None:
        self.context_service = context_service
        self.providers = providers
        self.task_understanding = task_understanding or TaskUnderstandingService()
        self.code_change_analysis = code_change_analysis or CodeChangeAnalysisEngine()

    async def get_task_understanding(self, task_id: str) -> TaskUnderstandingResult:
        task = await self.providers.project_task.get_task(task_id)
        if task is None:
            raise ChangeIntelligenceNotFoundError(
                "ci_task_not_found",
                f"Task '{task_id}' was not found.",
            )
        project = await self.providers.project_task.get_project(task.project_id)
        all_tasks = await self.providers.project_task.list_tasks(task.project_id)
        subtasks = [item for item in all_tasks if item.parent_task_id == task.task_id]
        return await self.task_understanding.understand(
            task, project=project, subtasks=subtasks
        )

    async def analyze_pull_request(
        self,
        repository_id: str,
        pull_request_number: int,
        *,
        task_id: str | None = None,
        context: AnalysisContext | None = None,
    ) -> CodeChangeAnalysisResponse:
        """``context`` reuses an already-assembled context for the same pull request."""
        if context is None or (
            context.repository.repository_id != repository_id
            or context.pull_request.number != pull_request_number
        ):
            try:
                context = await self.context_service.get_context(
                    repository_id, pull_request_number
                )
            except ContextNotFoundError as exc:
                raise ChangeIntelligenceNotFoundError(
                    "ci_context_not_found", str(exc)
                ) from exc

        now = datetime.now(UTC)
        task_mappings = [
            projection
            for projection in context.mapping_projections
            if projection.relationship_type == MappingRelationshipType.PULL_REQUEST_TASK
        ]
        usable = [
            projection
            for projection in task_mappings
            if self._mapping_usable(projection)
        ]
        unresolved = [
            self._mapping_summary(projection, usable=False)
            for projection in task_mappings
            if not self._mapping_usable(projection)
        ]

        if task_id is not None:
            usable = [
                projection
                for projection in usable
                if projection.effective
                and projection.effective.target_entity_id == task_id
            ]
            if not usable:
                # Explicit task requested but not effectively mapped.
                return CodeChangeAnalysisResponse(
                    repository_id=context.repository.repository_id,
                    pull_request_number=context.pull_request.number,
                    pull_request_id=context.pull_request.pull_request_id,
                    analyzed_at=now,
                    analyses=[],
                    unresolved_mappings=unresolved
                    or [
                        MappingAssociationSummary(
                            mapping_id=f"pr_task:{repository_id}:{pull_request_number}",
                            task_id=task_id,
                            effective_availability=EffectiveAvailability.UNAVAILABLE_UNRESOLVED,
                            provenance=None,
                            usable=False,
                            explanation=(
                                f"No usable effective PR→task mapping for task '{task_id}'."
                            ),
                        )
                    ],
                    status=AnalysisStatus.UNRESOLVED_MAPPING,
                    explanation=(
                        "The requested task is not linked through a usable effective mapping."
                    ),
                )

        if not usable:
            empty_summary = ChangeSummary(
                total_files_changed=len(context.changed_files),
                added_files=0,
                modified_files=0,
                removed_files=0,
                renamed_files=0,
                unknown_files=0,
                files_with_diff=sum(1 for item in context.changed_files if item.diff is not None),
                files_without_diff=sum(1 for item in context.changed_files if item.diff is None),
                diff_completeness=(
                    DiffCompleteness.EMPTY
                    if not context.changed_files
                    else DiffCompleteness.PARTIAL
                ),
                commit_count=len(context.commits),
                contributor_logins=[],
                summary="Analysis skipped because no usable PR→task mapping is available.",
            )
            return CodeChangeAnalysisResponse(
                repository_id=context.repository.repository_id,
                pull_request_number=context.pull_request.number,
                pull_request_id=context.pull_request.pull_request_id,
                analyzed_at=now,
                analyses=[
                    CodeChangeAnalysisResult(
                        analysis_id=TaskUnderstandingService.new_analysis_id(
                            "analysis",
                            context.repository.repository_id,
                            context.pull_request.pull_request_id,
                            context.pull_request.number,
                            None,
                            AnalysisStatus.UNRESOLVED_MAPPING.value,
                        ),
                        status=AnalysisStatus.UNRESOLVED_MAPPING,
                        analyzed_at=now,
                        repository_id=context.repository.repository_id,
                        pull_request_id=context.pull_request.pull_request_id,
                        pull_request_number=context.pull_request.number,
                        task_id=None,
                        mapping=None,
                        task_understanding=None,
                        change_summary=empty_summary,
                        file_analyses=[],
                        overall=OverallAnalysis(
                            overall_scope_classification=OverallScopeClassification.UNRESOLVED,
                            summary=(
                                "No reviewer-confirmed or valid automatically confirmed "
                                "PR→task relationship is available for analysis."
                            ),
                            limitations=[
                                "Rejected, stale, reopened, conflicting, pending, and "
                                "unresolved mappings are never guessed."
                            ],
                            missing_evidence=[
                                "Usable effective PR→task mapping is required."
                            ],
                        ),
                        source_references=[
                            context.pull_request.pull_request_id,
                            context.repository.repository_id,
                        ],
                    )
                ],
                unresolved_mappings=unresolved,
                status=AnalysisStatus.UNRESOLVED_MAPPING,
                explanation=(
                    "Code change analysis was not run against a task because no usable "
                    "effective mapping exists."
                ),
            )

        analyses: list[CodeChangeAnalysisResult] = []
        for projection in usable:
            assert projection.effective is not None
            mapped_task_id = projection.effective.target_entity_id
            understanding = await self._load_understanding(context, mapped_task_id)
            if understanding is None:
                analyses.append(
                    CodeChangeAnalysisResult(
                        analysis_id=TaskUnderstandingService.new_analysis_id(
                            "analysis",
                            context.repository.repository_id,
                            context.pull_request.pull_request_id,
                            context.pull_request.number,
                            mapped_task_id,
                            AnalysisStatus.INCOMPLETE_TASK_CONTEXT.value,
                        ),
                        status=AnalysisStatus.INCOMPLETE_TASK_CONTEXT,
                        analyzed_at=now,
                        repository_id=context.repository.repository_id,
                        pull_request_id=context.pull_request.pull_request_id,
                        pull_request_number=context.pull_request.number,
                        task_id=mapped_task_id,
                        mapping=self._mapping_summary(projection, usable=True),
                        task_understanding=None,
                        change_summary=ChangeSummary(
                            total_files_changed=len(context.changed_files),
                            added_files=0,
                            modified_files=0,
                            removed_files=0,
                            renamed_files=0,
                            unknown_files=0,
                            files_with_diff=0,
                            files_without_diff=0,
                            diff_completeness=DiffCompleteness.EMPTY,
                            commit_count=len(context.commits),
                            contributor_logins=[],
                            summary="Task record was unavailable.",
                        ),
                        file_analyses=[],
                        overall=OverallAnalysis(
                            overall_scope_classification=OverallScopeClassification.INCOMPLETE,
                            summary=f"Mapped task '{mapped_task_id}' could not be loaded.",
                            missing_evidence=[f"Task '{mapped_task_id}' missing from Team 2."],
                            limitations=["Analysis requires the mapped task record."],
                        ),
                        source_references=[
                            context.pull_request.pull_request_id,
                            mapped_task_id,
                        ],
                    )
                )
                continue

            summary, file_analyses, overall = await self.code_change_analysis.explain(
                context=context,
                understanding=understanding,
                analyzed_at=now,
            )
            status = self.code_change_analysis.analysis_status_for(understanding, overall)
            analyses.append(
                CodeChangeAnalysisResult(
                    analysis_id=TaskUnderstandingService.new_analysis_id(
                        "analysis",
                        context.repository.repository_id,
                        context.pull_request.pull_request_id,
                        context.pull_request.number,
                        mapped_task_id,
                        status.value,
                    ),
                    status=status,
                    analyzed_at=now,
                    repository_id=context.repository.repository_id,
                    pull_request_id=context.pull_request.pull_request_id,
                    pull_request_number=context.pull_request.number,
                    task_id=mapped_task_id,
                    mapping=self._mapping_summary(projection, usable=True),
                    task_understanding=understanding,
                    change_summary=summary,
                    file_analyses=file_analyses,
                    overall=overall,
                    source_references=[
                        context.pull_request.pull_request_id,
                        context.repository.repository_id,
                        mapped_task_id,
                        projection.mapping_id,
                    ],
                )
            )

        aggregate_status = analyses[0].status
        if any(item.status == AnalysisStatus.INCOMPLETE_TASK_CONTEXT for item in analyses):
            aggregate_status = AnalysisStatus.INCOMPLETE_TASK_CONTEXT
        elif any(item.status == AnalysisStatus.PARTIAL for item in analyses):
            aggregate_status = AnalysisStatus.PARTIAL
        elif all(item.status == AnalysisStatus.COMPLETE for item in analyses):
            aggregate_status = AnalysisStatus.COMPLETE

        return CodeChangeAnalysisResponse(
            repository_id=context.repository.repository_id,
            pull_request_number=context.pull_request.number,
            pull_request_id=context.pull_request.pull_request_id,
            analyzed_at=now,
            analyses=analyses,
            unresolved_mappings=unresolved,
            status=aggregate_status,
            explanation=(
                f"Analyzed {len(analyses)} usable PR→task relationship(s); "
                f"{len(unresolved)} non-usable mapping(s) retained for audit."
            ),
        )

    async def _load_understanding(
        self, context: AnalysisContext, task_id: str
    ) -> TaskUnderstandingResult | None:
        from_context = await self.task_understanding.understand_from_context(context, task_id)
        if from_context is not None:
            return from_context
        task = await self.providers.project_task.get_task(task_id)
        if task is None:
            return None
        project = await self.providers.project_task.get_project(task.project_id)
        all_tasks = await self.providers.project_task.list_tasks(task.project_id)
        subtasks = [item for item in all_tasks if item.parent_task_id == task.task_id]
        return await self.task_understanding.understand(
            task, project=project, subtasks=subtasks
        )

    @staticmethod
    def _mapping_usable(projection: ProjectedMappingRelationship) -> bool:
        return (
            projection.effective_availability == EffectiveAvailability.AVAILABLE
            and projection.effective is not None
            and projection.effective.target_entity_id
        )

    @staticmethod
    def _mapping_summary(
        projection: ProjectedMappingRelationship, *, usable: bool
    ) -> MappingAssociationSummary:
        return MappingAssociationSummary(
            mapping_id=projection.mapping_id,
            task_id=(
                projection.effective.target_entity_id
                if projection.effective is not None
                else projection.automatic_target_entity_id
            ),
            effective_availability=projection.effective_availability,
            provenance=(
                projection.effective.provenance if projection.effective is not None else None
            ),
            usable=usable,
            explanation=projection.explanation,
        )
