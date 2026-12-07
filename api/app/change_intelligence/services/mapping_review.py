"""Phase 3 mapping-review workflow for unresolved and conflicting associations.

Human decisions are stored separately from provider source data. Reviewers never
overwrite Team 1 / Team 2 / GitHub records through this service.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from uuid import uuid4

from app.change_intelligence.core.errors import (
    ChangeIntelligenceConflictError,
    ChangeIntelligenceNotFoundError,
    ChangeIntelligenceValidationError,
)
from app.change_intelligence.providers.contracts import ChangeIntelligenceProviders
from app.change_intelligence.schemas.context import (
    AssignmentState,
    PullRequestBundle,
    ResolutionStatus,
    SourceSystem,
    TaskAssociationContext,
    TaskContext,
)
from app.change_intelligence.schemas.mapping_review import (
    ConfirmMappingRequest,
    CorrectMappingRequest,
    MappingCandidate,
    MappingDecision,
    MappingDecisionAction,
    MappingDecisionHistoryEntry,
    MappingDecisionHistoryResponse,
    MappingOriginalAssociation,
    MappingOverride,
    MappingRelationshipType,
    MappingReviewDetailResponse,
    MappingReviewItem,
    MappingReviewListResponse,
    MappingReviewStatus,
    MappingSourceProvenance,
    MappingSubjectReferences,
    MappingTargetEntityType,
    RejectMappingRequest,
    ReopenMappingRequest,
    ReviewerIdentity,
)
from app.change_intelligence.services.relationship_mapping import (
    RelationshipMappingService,
    TaskAssociationResult,
)
from app.change_intelligence.storage.mapping_review_store import (
    MappingReviewRecord,
    MappingReviewStoreProtocol,
)

_REVIEWABLE_ASSOCIATION_STATUSES = {
    ResolutionStatus.MISSING,
    ResolutionStatus.AMBIGUOUS,
    ResolutionStatus.CONFLICTING,
    ResolutionStatus.UNAVAILABLE,
}

_HUMAN_REVIEWED_STATUSES = {
    MappingReviewStatus.CONFIRMED_BY_REVIEWER,
    MappingReviewStatus.REJECTED_BY_REVIEWER,
}

_OPEN_REVIEW_STATUSES = {
    MappingReviewStatus.PENDING_REVIEW,
    MappingReviewStatus.CONFLICT_REQUIRING_REVIEW,
    MappingReviewStatus.UNRESOLVED,
}


class MappingReviewService:
    def __init__(
        self,
        providers: ChangeIntelligenceProviders,
        store: MappingReviewStoreProtocol,
        *,
        relationship_mapping: RelationshipMappingService | None = None,
    ) -> None:
        self.providers = providers
        self.store = store
        self.relationship_mapping = relationship_mapping or RelationshipMappingService()

    async def list_unresolved(
        self,
        *,
        status: MappingReviewStatus | None = None,
        relationship_type: MappingRelationshipType | None = None,
        include_automatic: bool = False,
        refresh: bool = True,
    ) -> MappingReviewListResponse:
        if refresh:
            await self.refresh_from_sources()
        items = [record.item for record in self.store.list_records()]
        if not include_automatic:
            items = [
                item
                for item in items
                if item.status != MappingReviewStatus.CONFIRMED_AUTOMATICALLY
            ]
        if status is not None:
            items = [item for item in items if item.status == status]
        if relationship_type is not None:
            items = [
                item for item in items if item.relationship_type == relationship_type
            ]
        items.sort(key=lambda item: (item.relationship_type.value, item.mapping_id))
        return MappingReviewListResponse(
            items=items,
            total=len(items),
            storage=self.store.backend_name,
        )

    async def get_mapping(
        self, mapping_id: str, *, refresh: bool = True
    ) -> MappingReviewDetailResponse:
        if refresh:
            await self.refresh_from_sources()
        record = self.store.get(mapping_id)
        if record is None:
            raise ChangeIntelligenceNotFoundError(
                "ci_mapping_not_found",
                f"Mapping review '{mapping_id}' was not found.",
            )
        return MappingReviewDetailResponse(
            item=record.item,
            history=list(record.history),
            storage=self.store.backend_name,
        )

    async def get_history(self, mapping_id: str) -> MappingDecisionHistoryResponse:
        record = self.store.get(mapping_id)
        if record is None:
            raise ChangeIntelligenceNotFoundError(
                "ci_mapping_not_found",
                f"Mapping review '{mapping_id}' was not found.",
            )
        return MappingDecisionHistoryResponse(
            mapping_id=mapping_id,
            entries=list(record.history),
            storage=self.store.backend_name,
        )

    async def confirm(
        self, mapping_id: str, request: ConfirmMappingRequest
    ) -> MappingReviewDetailResponse:
        self._assert_development_reviewer(request.reviewer)
        replay = self._idempotent_replay(
            mapping_id,
            request.idempotency_key,
            MappingDecisionAction.CONFIRM,
            request.rationale,
            selected_candidate_id=request.candidate_id,
        )
        if replay is not None:
            return replay
        record = await self._require_open_record(mapping_id)
        candidate = self._require_candidate(record.item, request.candidate_id)
        if candidate.target_entity_id is None:
            raise ChangeIntelligenceValidationError(
                "ci_mapping_invalid_candidate",
                "Cannot confirm a candidate without a concrete target entity ID.",
            )
        override = self._build_override(
            record.item,
            request.reviewer,
            candidate.target_entity_type,
            candidate.target_entity_id,
            request.rationale,
        )
        return self._apply_decision(
            record,
            action=MappingDecisionAction.CONFIRM,
            new_status=MappingReviewStatus.CONFIRMED_BY_REVIEWER,
            reviewer=request.reviewer,
            rationale=request.rationale,
            selected_candidate_id=candidate.candidate_id,
            override=override,
            expected_version=request.expected_version,
            idempotency_key=request.idempotency_key,
        )

    async def reject(
        self, mapping_id: str, request: RejectMappingRequest
    ) -> MappingReviewDetailResponse:
        self._assert_development_reviewer(request.reviewer)
        replay = self._idempotent_replay(
            mapping_id,
            request.idempotency_key,
            MappingDecisionAction.REJECT,
            request.rationale,
            selected_candidate_id=request.candidate_id,
        )
        if replay is not None:
            return replay
        record = await self._require_open_record(mapping_id)
        if request.candidate_id is not None:
            self._require_candidate(record.item, request.candidate_id)
        return self._apply_decision(
            record,
            action=MappingDecisionAction.REJECT,
            new_status=MappingReviewStatus.REJECTED_BY_REVIEWER,
            reviewer=request.reviewer,
            rationale=request.rationale,
            selected_candidate_id=request.candidate_id,
            override=None,
            clear_override=True,
            expected_version=request.expected_version,
            idempotency_key=request.idempotency_key,
        )

    async def correct(
        self, mapping_id: str, request: CorrectMappingRequest
    ) -> MappingReviewDetailResponse:
        self._assert_development_reviewer(request.reviewer)
        replay = self._idempotent_replay(
            mapping_id,
            request.idempotency_key,
            MappingDecisionAction.CORRECT,
            request.rationale,
            selected_candidate_id=request.candidate_id,
            corrected_target_entity_id=request.target_entity_id,
        )
        if replay is not None:
            return replay
        record = await self._require_open_or_reviewed_record(mapping_id)
        if request.candidate_id is not None:
            candidate = self._require_candidate(record.item, request.candidate_id)
            if (
                candidate.target_entity_id != request.target_entity_id
                or candidate.target_entity_type != request.target_entity_type
            ):
                raise ChangeIntelligenceValidationError(
                    "ci_mapping_candidate_mismatch",
                    "candidate_id does not match the supplied correction target.",
                )
        if (
            record.item.relationship_type == MappingRelationshipType.PULL_REQUEST_TASK
            and request.target_entity_type != MappingTargetEntityType.TASK
        ):
            raise ChangeIntelligenceValidationError(
                "ci_mapping_invalid_correction",
                "Pull-request-to-task mappings can only be corrected to a task target.",
            )
        override = self._build_override(
            record.item,
            request.reviewer,
            request.target_entity_type,
            request.target_entity_id,
            request.rationale,
        )
        return self._apply_decision(
            record,
            action=MappingDecisionAction.CORRECT,
            new_status=MappingReviewStatus.CONFIRMED_BY_REVIEWER,
            reviewer=request.reviewer,
            rationale=request.rationale,
            selected_candidate_id=request.candidate_id,
            corrected_target_entity_type=request.target_entity_type,
            corrected_target_entity_id=request.target_entity_id,
            override=override,
            expected_version=request.expected_version,
            idempotency_key=request.idempotency_key,
        )

    async def reopen(
        self, mapping_id: str, request: ReopenMappingRequest
    ) -> MappingReviewDetailResponse:
        self._assert_development_reviewer(request.reviewer)
        replay = self._idempotent_replay(
            mapping_id,
            request.idempotency_key,
            MappingDecisionAction.REOPEN,
            request.rationale,
        )
        if replay is not None:
            return replay
        await self.refresh_from_sources()
        record = self.store.get(mapping_id)
        if record is None:
            raise ChangeIntelligenceNotFoundError(
                "ci_mapping_not_found",
                f"Mapping review '{mapping_id}' was not found.",
            )
        if record.item.status not in _HUMAN_REVIEWED_STATUSES:
            raise ChangeIntelligenceConflictError(
                "ci_mapping_not_reviewed",
                "Only reviewer-confirmed or reviewer-rejected mappings can be reopened.",
            )
        if (
            not record.item.source_changed_since_review
            and record.item.status == MappingReviewStatus.CONFIRMED_BY_REVIEWER
        ):
            # Allow reopen for corrections/audit even without source change, but
            # require an explicit reopen_reason that acknowledges the action.
            pass
        original_status = record.item.original_association.status
        if original_status == ResolutionStatus.CONFLICTING.value:
            new_status = MappingReviewStatus.CONFLICT_REQUIRING_REVIEW
        elif original_status == ResolutionStatus.MISSING.value:
            new_status = MappingReviewStatus.UNRESOLVED
        else:
            new_status = MappingReviewStatus.PENDING_REVIEW
        return self._apply_decision(
            record,
            action=MappingDecisionAction.REOPEN,
            new_status=new_status,
            reviewer=request.reviewer,
            rationale=request.rationale,
            reopen_reason=request.reopen_reason,
            override=None,
            clear_override=True,
            expected_version=request.expected_version,
            idempotency_key=request.idempotency_key,
        )

    async def refresh_from_sources(self) -> None:
        """Discover current source associations and sync review records without overwriting history."""
        now = datetime.now(UTC)
        pull_requests = await self.providers.pull_request.list_pull_requests()
        for pull_request in pull_requests:
            bundle = await self.providers.pull_request.get_pull_request_bundle(
                pull_request.repository_id, pull_request.number
            )
            if bundle is None:
                continue
            association = await self.relationship_mapping.resolve_task_for_bundle(
                bundle, self.providers.project_task, requested_at=now
            )
            await self._sync_pull_request_task_mapping(bundle, association, now)
            await self._sync_pull_request_repository_mapping(bundle, association, now)
            await self._sync_pull_request_project_mapping(bundle, association, now)
            await self._sync_commit_task_mappings(bundle, association, now)
            if association.task is not None:
                await self._sync_employee_assignment_mappings(association.task, now)

    async def _sync_pull_request_task_mapping(
        self,
        bundle: PullRequestBundle,
        association: TaskAssociationResult,
        now: datetime,
    ) -> None:
        mapping_id = self._pr_task_mapping_id(
            bundle.repository.repository_id, bundle.pull_request.number
        )
        candidates = self._task_candidates(association.context)
        original = MappingOriginalAssociation(
            status=association.context.status.value,
            method=association.context.method.value,
            task_id=association.context.task_id,
            candidate_source_ids=list(association.context.candidate_task_ids),
            pull_request_references=list(association.context.pull_request_references),
            branch_references=list(association.context.branch_references),
            explanation=association.context.explanation,
            association=association.context,
        )
        fingerprint = self._fingerprint(
            {
                "type": MappingRelationshipType.PULL_REQUEST_TASK.value,
                "status": association.context.status.value,
                "task_id": association.context.task_id,
                "candidates": association.context.candidate_task_ids,
                "pr_refs": [ref.task_id for ref in association.context.pull_request_references],
                "branch_refs": [ref.task_id for ref in association.context.branch_references],
            }
        )
        subject = MappingSubjectReferences(
            repository_id=bundle.repository.repository_id,
            pull_request_id=bundle.pull_request.pull_request_id,
            pull_request_number=bundle.pull_request.number,
            task_id=association.context.task_id,
            project_id=association.task.project_id if association.task else None,
        )
        status = self._status_from_association(association.context.status)
        await self._upsert_discovered(
            mapping_id=mapping_id,
            relationship_type=MappingRelationshipType.PULL_REQUEST_TASK,
            status=status,
            subject=subject,
            original=original,
            candidates=candidates,
            fingerprint=fingerprint,
            automatic_confirmed=status == MappingReviewStatus.CONFIRMED_AUTOMATICALLY,
            now=now,
        )

    async def _sync_pull_request_repository_mapping(
        self,
        bundle: PullRequestBundle,
        association: TaskAssociationResult,
        now: datetime,
    ) -> None:
        mapping_id = (
            f"pr_repository:{bundle.repository.repository_id}:{bundle.pull_request.number}"
        )
        original = MappingOriginalAssociation(
            status=ResolutionStatus.RESOLVED.value,
            method="github_pull_request_repository",
            repository_id=bundle.repository.repository_id,
            task_id=association.context.task_id,
            candidate_source_ids=[bundle.repository.repository_id],
            explanation="Pull request belongs to its GitHub repository.",
        )
        fingerprint = self._fingerprint(
            {
                "type": MappingRelationshipType.PULL_REQUEST_REPOSITORY.value,
                "repository_id": bundle.repository.repository_id,
                "pull_request_id": bundle.pull_request.pull_request_id,
            }
        )
        candidates = [
            MappingCandidate(
                candidate_id=f"repository:{bundle.repository.repository_id}",
                target_entity_type=MappingTargetEntityType.REPOSITORY,
                target_entity_id=bundle.repository.repository_id,
                provenance=MappingSourceProvenance(
                    source_systems=[SourceSystem.GITHUB],
                    source_record_ids=[bundle.pull_request.pull_request_id],
                    method="github_pull_request_repository",
                ),
                explanation="Automatic GitHub repository association for the pull request.",
            )
        ]
        await self._upsert_discovered(
            mapping_id=mapping_id,
            relationship_type=MappingRelationshipType.PULL_REQUEST_REPOSITORY,
            status=MappingReviewStatus.CONFIRMED_AUTOMATICALLY,
            subject=MappingSubjectReferences(
                repository_id=bundle.repository.repository_id,
                pull_request_id=bundle.pull_request.pull_request_id,
                pull_request_number=bundle.pull_request.number,
            ),
            original=original,
            candidates=candidates,
            fingerprint=fingerprint,
            automatic_confirmed=True,
            now=now,
        )

    async def _sync_pull_request_project_mapping(
        self,
        bundle: PullRequestBundle,
        association: TaskAssociationResult,
        now: datetime,
    ) -> None:
        mapping_id = (
            f"pr_project:{bundle.repository.repository_id}:{bundle.pull_request.number}"
        )
        if association.task is not None and association.context.status == ResolutionStatus.RESOLVED:
            project_id = association.task.project_id
            status = MappingReviewStatus.CONFIRMED_AUTOMATICALLY
            explanation = "Project derived from the automatically resolved task association."
            original_status = ResolutionStatus.RESOLVED.value
            candidates = [
                MappingCandidate(
                    candidate_id=f"project:{project_id}",
                    target_entity_type=MappingTargetEntityType.PROJECT,
                    target_entity_id=project_id,
                    provenance=MappingSourceProvenance(
                        source_systems=[SourceSystem.TEAM2],
                        source_record_ids=[association.task.task_id],
                        method="task_project_id",
                    ),
                    explanation=explanation,
                )
            ]
        elif association.context.candidate_task_ids:
            status = (
                MappingReviewStatus.CONFLICT_REQUIRING_REVIEW
                if association.context.status == ResolutionStatus.CONFLICTING
                else MappingReviewStatus.PENDING_REVIEW
            )
            explanation = (
                "Project cannot be confirmed until the pull-request-to-task association is reviewed."
            )
            original_status = association.context.status.value
            project_id = None
            candidates = []
            for task_id in association.context.candidate_task_ids:
                task = await self.providers.project_task.get_task(task_id)
                if task is None:
                    continue
                candidates.append(
                    MappingCandidate(
                        candidate_id=f"project-via-task:{task.task_id}",
                        target_entity_type=MappingTargetEntityType.PROJECT,
                        target_entity_id=task.project_id,
                        provenance=MappingSourceProvenance(
                            source_systems=[SourceSystem.TEAM2],
                            source_record_ids=[task.task_id],
                            method="candidate_task_project_id",
                        ),
                        explanation=f"Project implied by candidate task {task.task_id}.",
                    )
                )
        else:
            status = MappingReviewStatus.UNRESOLVED
            explanation = "No task association is available to derive a project."
            original_status = ResolutionStatus.MISSING.value
            project_id = None
            candidates = []

        original = MappingOriginalAssociation(
            status=original_status,
            method="derived_from_task_association",
            project_id=project_id,
            task_id=association.context.task_id,
            candidate_source_ids=[c.target_entity_id for c in candidates if c.target_entity_id],
            explanation=explanation,
            association=association.context,
        )
        fingerprint = self._fingerprint(
            {
                "type": MappingRelationshipType.PULL_REQUEST_PROJECT.value,
                "status": original_status,
                "project_id": project_id,
                "task_id": association.context.task_id,
                "candidates": [c.target_entity_id for c in candidates],
            }
        )
        await self._upsert_discovered(
            mapping_id=mapping_id,
            relationship_type=MappingRelationshipType.PULL_REQUEST_PROJECT,
            status=status,
            subject=MappingSubjectReferences(
                repository_id=bundle.repository.repository_id,
                pull_request_id=bundle.pull_request.pull_request_id,
                pull_request_number=bundle.pull_request.number,
                project_id=project_id,
                task_id=association.context.task_id,
            ),
            original=original,
            candidates=candidates,
            fingerprint=fingerprint,
            automatic_confirmed=status == MappingReviewStatus.CONFIRMED_AUTOMATICALLY,
            now=now,
        )

    async def _sync_commit_task_mappings(
        self,
        bundle: PullRequestBundle,
        association: TaskAssociationResult,
        now: datetime,
    ) -> None:
        for commit in bundle.commits:
            mapping_id = (
                f"commit_task:{bundle.repository.repository_id}:"
                f"{bundle.pull_request.number}:{commit.commit_sha}"
            )
            if (
                association.task is not None
                and association.context.status == ResolutionStatus.RESOLVED
            ):
                status = MappingReviewStatus.CONFIRMED_AUTOMATICALLY
                explanation = "Commit inherits the automatically resolved pull-request-to-task link."
                task_id = association.task.task_id
                candidates = [
                    MappingCandidate(
                        candidate_id=f"task:{task_id}",
                        target_entity_type=MappingTargetEntityType.TASK,
                        target_entity_id=task_id,
                        provenance=MappingSourceProvenance(
                            source_systems=[SourceSystem.TEAM2, SourceSystem.GITHUB],
                            source_record_ids=[
                                bundle.pull_request.pull_request_id,
                                f"{commit.repository_id}:{commit.commit_sha}",
                            ],
                            method="inherited_from_pull_request_task",
                        ),
                        explanation=explanation,
                    )
                ]
                original_status = ResolutionStatus.RESOLVED.value
            elif association.context.candidate_task_ids:
                status = (
                    MappingReviewStatus.CONFLICT_REQUIRING_REVIEW
                    if association.context.status == ResolutionStatus.CONFLICTING
                    else MappingReviewStatus.PENDING_REVIEW
                )
                explanation = (
                    "Commit-to-task mapping depends on unresolved pull-request-to-task candidates."
                )
                task_id = None
                candidates = self._task_candidates(association.context)
                original_status = association.context.status.value
            else:
                status = MappingReviewStatus.UNRESOLVED
                explanation = "No task association is available for this commit."
                task_id = None
                candidates = []
                original_status = ResolutionStatus.MISSING.value

            original = MappingOriginalAssociation(
                status=original_status,
                method="inherited_from_pull_request_task",
                task_id=task_id,
                candidate_source_ids=list(association.context.candidate_task_ids),
                explanation=explanation,
                association=association.context,
            )
            fingerprint = self._fingerprint(
                {
                    "type": MappingRelationshipType.COMMIT_TASK.value,
                    "commit_sha": commit.commit_sha,
                    "status": original_status,
                    "task_id": task_id,
                    "candidates": association.context.candidate_task_ids,
                }
            )
            await self._upsert_discovered(
                mapping_id=mapping_id,
                relationship_type=MappingRelationshipType.COMMIT_TASK,
                status=status,
                subject=MappingSubjectReferences(
                    repository_id=bundle.repository.repository_id,
                    pull_request_id=bundle.pull_request.pull_request_id,
                    pull_request_number=bundle.pull_request.number,
                    commit_sha=commit.commit_sha,
                    task_id=task_id,
                ),
                original=original,
                candidates=candidates,
                fingerprint=fingerprint,
                automatic_confirmed=status == MappingReviewStatus.CONFIRMED_AUTOMATICALLY,
                now=now,
            )

    async def _sync_employee_assignment_mappings(
        self, task: TaskContext, now: datetime
    ) -> None:
        activities = await self.providers.project_task.list_task_activity(task.task_id)
        current, history, issues = self.relationship_mapping.assignment_history(
            task, activities
        )
        conflicting = [
            item for item in history if item.state == AssignmentState.CONFLICTING
        ] or (
            current
            if any(
                issue.code.value == "conflicting_assignment"
                for issue in issues
            )
            else []
        )
        if not conflicting and not any(
            issue.code.value == "conflicting_assignment" for issue in issues
        ):
            # Still expose current assignment as automatic when present.
            if task.assignee_employee_id:
                mapping_id = f"employee_task:{task.task_id}:{task.assignee_employee_id}"
                await self._upsert_discovered(
                    mapping_id=mapping_id,
                    relationship_type=MappingRelationshipType.EMPLOYEE_TASK_ASSIGNMENT,
                    status=MappingReviewStatus.CONFIRMED_AUTOMATICALLY,
                    subject=MappingSubjectReferences(
                        task_id=task.task_id,
                        project_id=task.project_id,
                        employee_id=task.assignee_employee_id,
                    ),
                    original=MappingOriginalAssociation(
                        status=ResolutionStatus.RESOLVED.value,
                        method="task_assignee",
                        task_id=task.task_id,
                        employee_id=task.assignee_employee_id,
                        candidate_source_ids=[task.assignee_employee_id],
                        explanation="Current Team 2 task assignee.",
                    ),
                    candidates=[
                        MappingCandidate(
                            candidate_id=f"employee:{task.assignee_employee_id}",
                            target_entity_type=MappingTargetEntityType.EMPLOYEE,
                            target_entity_id=task.assignee_employee_id,
                            provenance=MappingSourceProvenance(
                                source_systems=[SourceSystem.TEAM2],
                                source_record_ids=[task.task_id],
                                method="task_assignee",
                            ),
                            explanation="Current Team 2 task assignee.",
                        )
                    ],
                    fingerprint=self._fingerprint(
                        {
                            "type": MappingRelationshipType.EMPLOYEE_TASK_ASSIGNMENT.value,
                            "task_id": task.task_id,
                            "employee_id": task.assignee_employee_id,
                            "state": "current",
                        }
                    ),
                    automatic_confirmed=True,
                    now=now,
                )
            return

        candidate_ids = list(
            dict.fromkeys(
                [
                    *[item.employee_id for item in current],
                    *[item.employee_id for item in history],
                    *([task.assignee_employee_id] if task.assignee_employee_id else []),
                ]
            )
        )
        mapping_id = f"employee_task_conflict:{task.task_id}"
        candidates = [
            MappingCandidate(
                candidate_id=f"employee:{employee_id}",
                target_entity_type=MappingTargetEntityType.EMPLOYEE,
                target_entity_id=employee_id,
                provenance=MappingSourceProvenance(
                    source_systems=[SourceSystem.TEAM2],
                    source_record_ids=[task.task_id],
                    method="assignment_conflict",
                ),
                explanation="Employee involved in a conflicting Team 2 assignment snapshot.",
            )
            for employee_id in candidate_ids
        ]
        await self._upsert_discovered(
            mapping_id=mapping_id,
            relationship_type=MappingRelationshipType.EMPLOYEE_TASK_ASSIGNMENT,
            status=MappingReviewStatus.CONFLICT_REQUIRING_REVIEW,
            subject=MappingSubjectReferences(
                task_id=task.task_id,
                project_id=task.project_id,
                employee_id=task.assignee_employee_id,
            ),
            original=MappingOriginalAssociation(
                status=ResolutionStatus.CONFLICTING.value,
                method="assignment_history",
                task_id=task.task_id,
                employee_id=task.assignee_employee_id,
                candidate_source_ids=candidate_ids,
                explanation=(
                    "Current task assignee conflicts with assignment-history evidence; "
                    "source records were retained without modification."
                ),
            ),
            candidates=candidates,
            fingerprint=self._fingerprint(
                {
                    "type": MappingRelationshipType.EMPLOYEE_TASK_ASSIGNMENT.value,
                    "task_id": task.task_id,
                    "candidates": candidate_ids,
                    "assignee": task.assignee_employee_id,
                }
            ),
            automatic_confirmed=False,
            now=now,
        )

    async def _upsert_discovered(
        self,
        *,
        mapping_id: str,
        relationship_type: MappingRelationshipType,
        status: MappingReviewStatus,
        subject: MappingSubjectReferences,
        original: MappingOriginalAssociation,
        candidates: list[MappingCandidate],
        fingerprint: str,
        automatic_confirmed: bool,
        now: datetime,
    ) -> None:
        existing = self.store.get(mapping_id)
        if existing is None:
            item = MappingReviewItem(
                mapping_id=mapping_id,
                relationship_type=relationship_type,
                status=status,
                subject=subject,
                original_association=original,
                candidates=candidates,
                current_override=None,
                latest_decision_id=None,
                source_fingerprint=fingerprint,
                source_changed_since_review=False,
                automatic_confirmed=automatic_confirmed,
                created_at=now,
                updated_at=now,
            )
            decision = MappingDecision(
                decision_id=self._new_id("decision"),
                mapping_id=mapping_id,
                action=MappingDecisionAction.SYSTEM_SEED,
                previous_status=None,
                new_status=status,
                source_identifiers=self._source_identifiers(subject, original),
                source_fingerprint=fingerprint,
                decided_at=now,
                rationale="Discovered from current provider source associations.",
            )
            history = [
                MappingDecisionHistoryEntry(
                    decision=decision,
                    original_association_snapshot=original,
                )
            ]
            item = item.model_copy(update={"latest_decision_id": decision.decision_id})
            self.store.upsert(
                MappingReviewRecord(item=item, history=history, current_override=None)
            )
            return

        reviewed = existing.item.status in _HUMAN_REVIEWED_STATUSES
        source_changed = existing.item.source_fingerprint != fingerprint
        if reviewed:
            # Preserve human decision and override; refresh source snapshot only.
            updated_item = existing.item.model_copy(
                update={
                    "original_association": original,
                    "candidates": candidates,
                    "subject": subject.model_copy(
                        update={
                            **subject.model_dump(),
                            # Keep override target visible via current_override; subject may refresh.
                        }
                    ),
                    "source_changed_since_review": source_changed,
                    "updated_at": now,
                    "current_override": existing.current_override,
                }
            )
            self.store.upsert(
                MappingReviewRecord(
                    item=updated_item,
                    history=list(existing.history),
                    current_override=existing.current_override,
                )
            )
            return

        if existing.item.status == MappingReviewStatus.CONFIRMED_AUTOMATICALLY or (
            existing.item.status in _OPEN_REVIEW_STATUSES
            and existing.current_override is None
        ):
            updated_item = existing.item.model_copy(
                update={
                    "status": status,
                    "original_association": original,
                    "candidates": candidates,
                    "subject": subject,
                    "source_fingerprint": fingerprint,
                    "source_changed_since_review": False,
                    "automatic_confirmed": automatic_confirmed,
                    "updated_at": now,
                    "current_override": None,
                }
            )
            self.store.upsert(
                MappingReviewRecord(
                    item=updated_item,
                    history=list(existing.history),
                    current_override=None,
                )
            )

    def _apply_decision(
        self,
        record: MappingReviewRecord,
        *,
        action: MappingDecisionAction,
        new_status: MappingReviewStatus,
        reviewer: ReviewerIdentity,
        rationale: str,
        selected_candidate_id: str | None = None,
        corrected_target_entity_type: MappingTargetEntityType | None = None,
        corrected_target_entity_id: str | None = None,
        reopen_reason: str | None = None,
        override: MappingOverride | None = None,
        clear_override: bool = False,
        expected_version: int | None = None,
        idempotency_key: str | None = None,
    ) -> MappingReviewDetailResponse:
        now = datetime.now(UTC)
        previous_override = record.current_override
        decision_id = self._new_id("decision")
        new_override = None
        if not clear_override and override is not None:
            new_override = override.model_copy(update={"decision_id": decision_id})
        decision = MappingDecision(
            decision_id=decision_id,
            mapping_id=record.item.mapping_id,
            action=action,
            previous_status=record.item.status,
            new_status=new_status,
            previous_decision_id=record.item.latest_decision_id,
            selected_candidate_id=selected_candidate_id,
            corrected_target_entity_type=corrected_target_entity_type,
            corrected_target_entity_id=corrected_target_entity_id,
            reviewer=reviewer,
            rationale=rationale,
            reopen_reason=reopen_reason,
            source_identifiers=self._source_identifiers(
                record.item.subject, record.item.original_association
            ),
            source_fingerprint=record.item.source_fingerprint,
            decided_at=now,
        )
        history_entry = MappingDecisionHistoryEntry(
            decision=decision,
            original_association_snapshot=record.item.original_association,
            previous_override=previous_override,
            new_override=new_override,
        )
        updated_item = record.item.model_copy(
            update={
                "status": new_status,
                "current_override": new_override,
                "latest_decision_id": decision.decision_id,
                "automatic_confirmed": False,
                "source_changed_since_review": False
                if action == MappingDecisionAction.REOPEN
                else record.item.source_changed_since_review,
                "updated_at": now,
            }
        )
        stored = self.store.apply_decision(
            mapping_id=record.item.mapping_id,
            expected_version=expected_version,
            idempotency_key=idempotency_key,
            updated_item=updated_item,
            history_entry=history_entry,
            current_override=new_override,
        )
        return MappingReviewDetailResponse(
            item=stored.item,
            history=list(stored.history),
            storage=self.store.backend_name,
        )

    async def _require_open_record(self, mapping_id: str) -> MappingReviewRecord:
        await self.refresh_from_sources()
        record = self.store.get(mapping_id)
        if record is None:
            raise ChangeIntelligenceNotFoundError(
                "ci_mapping_not_found",
                f"Mapping review '{mapping_id}' was not found.",
            )
        if record.item.status == MappingReviewStatus.CONFIRMED_AUTOMATICALLY:
            raise ChangeIntelligenceConflictError(
                "ci_mapping_automatic",
                "Automatically confirmed associations cannot be rewritten by review actions. "
                "Source data remains unchanged; reopen is not applicable until the automatic "
                "association becomes unresolved or conflicting.",
            )
        if record.item.status in _HUMAN_REVIEWED_STATUSES:
            raise ChangeIntelligenceConflictError(
                "ci_mapping_already_reviewed",
                "Mapping was already reviewed. Reopen it before confirming, rejecting, or correcting.",
            )
        if record.item.status not in _OPEN_REVIEW_STATUSES:
            raise ChangeIntelligenceConflictError(
                "ci_mapping_not_reviewable",
                f"Mapping status '{record.item.status.value}' does not accept review decisions.",
            )
        return record

    async def _require_open_or_reviewed_record(
        self, mapping_id: str
    ) -> MappingReviewRecord:
        """Corrections may replace a previous human decision only after reopen.

        Direct correct is allowed on open items; reviewed items must be reopened first
        so history captures the reopen explicitly.
        """
        return await self._require_open_record(mapping_id)

    @staticmethod
    def _require_candidate(
        item: MappingReviewItem, candidate_id: str
    ) -> MappingCandidate:
        for candidate in item.candidates:
            if candidate.candidate_id == candidate_id:
                return candidate
        raise ChangeIntelligenceValidationError(
            "ci_mapping_unknown_candidate",
            f"Candidate '{candidate_id}' is not available for this mapping.",
        )

    def _idempotent_replay(
        self,
        mapping_id: str,
        idempotency_key: str | None,
        action: MappingDecisionAction,
        rationale: str,
        *,
        selected_candidate_id: str | None = None,
        corrected_target_entity_id: str | None = None,
    ) -> MappingReviewDetailResponse | None:
        """Return the prior result when the same idempotency key is replayed."""
        del action, rationale, selected_candidate_id, corrected_target_entity_id
        if not idempotency_key:
            return None
        record = self.store.find_by_idempotency_key(mapping_id, idempotency_key)
        if record is None:
            return None
        return MappingReviewDetailResponse(
            item=record.item,
            history=list(record.history),
            storage=self.store.backend_name,
        )

    @staticmethod
    def _assert_development_reviewer(reviewer: ReviewerIdentity) -> None:
        if reviewer.authenticity.value != "development_test":
            raise ChangeIntelligenceValidationError(
                "ci_reviewer_unsupported",
                "Only development_test reviewer identities are accepted until CI auth exists.",
            )
        if not reviewer.reviewer_id.strip() or not reviewer.display_name.strip():
            raise ChangeIntelligenceValidationError(
                "ci_reviewer_required",
                "reviewer_id and display_name are required.",
            )

    @staticmethod
    def _build_override(
        item: MappingReviewItem,
        reviewer: ReviewerIdentity,
        target_entity_type: MappingTargetEntityType,
        target_entity_id: str,
        rationale: str,
    ) -> MappingOverride:
        return MappingOverride(
            override_id=f"override:{uuid4().hex}",
            mapping_id=item.mapping_id,
            relationship_type=item.relationship_type,
            target_entity_type=target_entity_type,
            target_entity_id=target_entity_id,
            reviewer=reviewer,
            rationale=rationale,
            created_at=datetime.now(UTC),
            decision_id="pending",
        )

    @staticmethod
    def _task_candidates(association: TaskAssociationContext) -> list[MappingCandidate]:
        candidates: list[MappingCandidate] = []
        for task_id in association.candidate_task_ids:
            candidates.append(
                MappingCandidate(
                    candidate_id=f"task:{task_id}",
                    target_entity_type=MappingTargetEntityType.TASK,
                    target_entity_id=task_id,
                    provenance=MappingSourceProvenance(
                        source_systems=[SourceSystem.TEAM2, SourceSystem.GITHUB],
                        source_record_ids=[task_id],
                        method=association.method.value,
                        explanation=association.explanation,
                    ),
                    explanation=f"Candidate task from source association ({association.status.value}).",
                )
            )
        return candidates

    @staticmethod
    def _status_from_association(status: ResolutionStatus) -> MappingReviewStatus:
        if status == ResolutionStatus.RESOLVED:
            return MappingReviewStatus.CONFIRMED_AUTOMATICALLY
        if status == ResolutionStatus.CONFLICTING:
            return MappingReviewStatus.CONFLICT_REQUIRING_REVIEW
        if status in (ResolutionStatus.AMBIGUOUS, ResolutionStatus.UNAVAILABLE):
            return MappingReviewStatus.PENDING_REVIEW
        return MappingReviewStatus.UNRESOLVED

    @staticmethod
    def _pr_task_mapping_id(repository_id: str, number: int) -> str:
        return f"pr_task:{repository_id}:{number}"

    @staticmethod
    def _fingerprint(payload: dict[str, object]) -> str:
        encoded = json.dumps(payload, sort_keys=True, default=str)
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    @staticmethod
    def _source_identifiers(
        subject: MappingSubjectReferences,
        original: MappingOriginalAssociation,
    ) -> list[str]:
        values = [
            subject.repository_id,
            subject.pull_request_id,
            str(subject.pull_request_number) if subject.pull_request_number else None,
            subject.commit_sha,
            subject.project_id,
            subject.task_id,
            subject.employee_id,
            original.task_id,
            original.project_id,
            original.repository_id,
            original.employee_id,
            *original.candidate_source_ids,
        ]
        return list(dict.fromkeys(value for value in values if value))

    @staticmethod
    def _new_id(prefix: str) -> str:
        return f"{prefix}:{uuid4().hex}"
