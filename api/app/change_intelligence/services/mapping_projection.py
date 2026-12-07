"""Phase 3.2 read-only projection of mapping reviews into analysis context.

Does not call providers, mutate review records, or rewrite source evidence.
"""

from __future__ import annotations

import hashlib
import json
from typing import Iterable

from app.change_intelligence.schemas.context import (
    AnalysisContext,
    AssignmentState,
    ResolutionStatus,
    SourceSystem,
)
from app.change_intelligence.schemas.mapping_projection import (
    EffectiveAvailability,
    EffectiveRelationship,
    ProjectedMappingRelationship,
    ProjectedReviewDecision,
    RelationshipProvenanceKind,
)
from app.change_intelligence.schemas.mapping_review import (
    MappingCandidate,
    MappingOriginalAssociation,
    MappingRelationshipType,
    MappingReviewStatus,
    MappingSourceProvenance,
    MappingSubjectReferences,
    MappingTargetEntityType,
)
from app.change_intelligence.services.mapping_review import MappingReviewService
from app.change_intelligence.storage.mapping_review_store import MappingReviewRecord


_HUMAN_REVIEWED = {
    MappingReviewStatus.CONFIRMED_BY_REVIEWER,
    MappingReviewStatus.REJECTED_BY_REVIEWER,
}


class MappingProjectionService:
    """Project automatic associations and persisted review decisions into effective views."""

    def project(
        self,
        context: AnalysisContext,
        reviews: Iterable[MappingReviewRecord] | None = None,
    ) -> list[ProjectedMappingRelationship]:
        reviews_by_id = {
            record.item.mapping_id: record for record in (reviews or [])
        }
        automatic = self._build_automatic_projections(context)
        projected: list[ProjectedMappingRelationship] = []
        seen: set[str] = set()

        for auto in automatic:
            seen.add(auto.mapping_id)
            review = reviews_by_id.get(auto.mapping_id)
            if review is None:
                projected.append(auto)
            else:
                projected.append(self._project_with_review(auto, review))

        for mapping_id, review in reviews_by_id.items():
            if mapping_id in seen:
                continue
            if not self._review_belongs_to_context(review, context):
                continue
            projected.append(self._project_review_only(review))

        return projected

    def load_reviews_for_context(
        self,
        context: AnalysisContext,
        *,
        get_record,
    ) -> list[MappingReviewRecord]:
        """Read-only load of persisted reviews for known mapping IDs (no refresh)."""
        records: list[MappingReviewRecord] = []
        for mapping_id in self.mapping_ids_for_context(context):
            record = get_record(mapping_id)
            if record is not None:
                records.append(record)
        return records

    def mapping_ids_for_context(self, context: AnalysisContext) -> list[str]:
        repository_id = context.repository.repository_id
        number = context.pull_request.number
        ids = [
            MappingReviewService._pr_task_mapping_id(repository_id, number),
            f"pr_project:{repository_id}:{number}",
            f"pr_repository:{repository_id}:{number}",
        ]
        for commit in context.commits:
            ids.append(
                f"commit_task:{repository_id}:{number}:{commit.commit_sha}"
            )
        if context.task is not None:
            task_id = context.task.task_id
            ids.append(f"employee_task_conflict:{task_id}")
            if context.task.assignee_employee_id:
                ids.append(
                    f"employee_task:{task_id}:{context.task.assignee_employee_id}"
                )
            for assignment in context.current_assignments:
                ids.append(f"employee_task:{task_id}:{assignment.employee_id}")
        return list(dict.fromkeys(ids))

    def _build_automatic_projections(
        self, context: AnalysisContext
    ) -> list[ProjectedMappingRelationship]:
        repository_id = context.repository.repository_id
        number = context.pull_request.number
        pull_request_id = context.pull_request.pull_request_id
        association = context.task_association
        auto_status = MappingReviewService._status_from_association(association.status)

        projections: list[ProjectedMappingRelationship] = []

        pr_task_id = MappingReviewService._pr_task_mapping_id(repository_id, number)
        pr_task_candidates = MappingReviewService._task_candidates(association)
        pr_task_source = MappingOriginalAssociation(
            status=association.status.value,
            method=association.method.value,
            task_id=association.task_id,
            candidate_source_ids=list(association.candidate_task_ids),
            pull_request_references=list(association.pull_request_references),
            branch_references=list(association.branch_references),
            explanation=association.explanation,
            association=association,
        )
        projections.append(
            self._automatic_projection(
                mapping_id=pr_task_id,
                relationship_type=MappingRelationshipType.PULL_REQUEST_TASK,
                subject=MappingSubjectReferences(
                    repository_id=repository_id,
                    pull_request_id=pull_request_id,
                    pull_request_number=number,
                    task_id=association.task_id,
                    project_id=context.project.project_id if context.project else None,
                ),
                source_evidence=pr_task_source,
                automatic_status=auto_status,
                automatic_target_type=(
                    MappingTargetEntityType.TASK
                    if association.task_id
                    and auto_status == MappingReviewStatus.CONFIRMED_AUTOMATICALLY
                    else None
                ),
                automatic_target_id=(
                    association.task_id
                    if auto_status == MappingReviewStatus.CONFIRMED_AUTOMATICALLY
                    else None
                ),
                candidates=pr_task_candidates,
            )
        )

        pr_repo_id = f"pr_repository:{repository_id}:{number}"
        projections.append(
            self._automatic_projection(
                mapping_id=pr_repo_id,
                relationship_type=MappingRelationshipType.PULL_REQUEST_REPOSITORY,
                subject=MappingSubjectReferences(
                    repository_id=repository_id,
                    pull_request_id=pull_request_id,
                    pull_request_number=number,
                ),
                source_evidence=MappingOriginalAssociation(
                    status=ResolutionStatus.RESOLVED.value,
                    method="github_pull_request_repository",
                    repository_id=repository_id,
                    task_id=association.task_id,
                    candidate_source_ids=[repository_id],
                    explanation="Pull request belongs to its GitHub repository.",
                ),
                automatic_status=MappingReviewStatus.CONFIRMED_AUTOMATICALLY,
                automatic_target_type=MappingTargetEntityType.REPOSITORY,
                automatic_target_id=repository_id,
                candidates=[
                    MappingCandidate(
                        candidate_id=f"repository:{repository_id}",
                        target_entity_type=MappingTargetEntityType.REPOSITORY,
                        target_entity_id=repository_id,
                        provenance=MappingSourceProvenance(
                            source_systems=[SourceSystem.GITHUB],
                            source_record_ids=[pull_request_id],
                            method="github_pull_request_repository",
                        ),
                        explanation=(
                            "Automatic GitHub repository association for the pull request."
                        ),
                    )
                ],
            )
        )

        pr_project_id = f"pr_project:{repository_id}:{number}"
        project_target = None
        project_status = MappingReviewStatus.UNRESOLVED
        project_explanation = "No task association is available to derive a project."
        project_original_status = ResolutionStatus.MISSING.value
        project_candidates: list[MappingCandidate] = []
        if (
            context.project is not None
            and association.status == ResolutionStatus.RESOLVED
            and association.task_id
        ):
            project_target = context.project.project_id
            project_status = MappingReviewStatus.CONFIRMED_AUTOMATICALLY
            project_explanation = (
                "Project derived from the automatically resolved task association."
            )
            project_original_status = ResolutionStatus.RESOLVED.value
            project_candidates = [
                MappingCandidate(
                    candidate_id=f"project:{project_target}",
                    target_entity_type=MappingTargetEntityType.PROJECT,
                    target_entity_id=project_target,
                    provenance=MappingSourceProvenance(
                        source_systems=[SourceSystem.TEAM2],
                        source_record_ids=[association.task_id],
                        method="task_project_id",
                    ),
                    explanation=project_explanation,
                )
            ]
        elif association.candidate_task_ids:
            project_status = (
                MappingReviewStatus.CONFLICT_REQUIRING_REVIEW
                if association.status == ResolutionStatus.CONFLICTING
                else MappingReviewStatus.PENDING_REVIEW
            )
            project_explanation = (
                "Project cannot be confirmed until the pull-request-to-task "
                "association is reviewed."
            )
            project_original_status = association.status.value
            if context.project is not None:
                project_candidates = [
                    MappingCandidate(
                        candidate_id=f"project:{context.project.project_id}",
                        target_entity_type=MappingTargetEntityType.PROJECT,
                        target_entity_id=context.project.project_id,
                        provenance=MappingSourceProvenance(
                            source_systems=[SourceSystem.TEAM2],
                            source_record_ids=list(association.candidate_task_ids),
                            method="candidate_task_project_id",
                        ),
                        explanation=project_explanation,
                    )
                ]

        projections.append(
            self._automatic_projection(
                mapping_id=pr_project_id,
                relationship_type=MappingRelationshipType.PULL_REQUEST_PROJECT,
                subject=MappingSubjectReferences(
                    repository_id=repository_id,
                    pull_request_id=pull_request_id,
                    pull_request_number=number,
                    project_id=project_target,
                    task_id=association.task_id,
                ),
                source_evidence=MappingOriginalAssociation(
                    status=project_original_status,
                    method="derived_from_task_association",
                    project_id=project_target,
                    task_id=association.task_id,
                    candidate_source_ids=[
                        c.target_entity_id
                        for c in project_candidates
                        if c.target_entity_id
                    ],
                    explanation=project_explanation,
                    association=association,
                ),
                automatic_status=project_status,
                automatic_target_type=(
                    MappingTargetEntityType.PROJECT if project_target else None
                ),
                automatic_target_id=project_target,
                candidates=project_candidates,
            )
        )

        for commit in context.commits:
            commit_mapping_id = (
                f"commit_task:{repository_id}:{number}:{commit.commit_sha}"
            )
            if association.task_id and association.status == ResolutionStatus.RESOLVED:
                commit_status = MappingReviewStatus.CONFIRMED_AUTOMATICALLY
                commit_task_id = association.task_id
                commit_explanation = (
                    "Commit inherits the automatically resolved pull-request-to-task link."
                )
                commit_original_status = ResolutionStatus.RESOLVED.value
                commit_candidates = [
                    MappingCandidate(
                        candidate_id=f"task:{commit_task_id}",
                        target_entity_type=MappingTargetEntityType.TASK,
                        target_entity_id=commit_task_id,
                        provenance=MappingSourceProvenance(
                            source_systems=[SourceSystem.TEAM2, SourceSystem.GITHUB],
                            source_record_ids=[
                                pull_request_id,
                                f"{commit.repository_id}:{commit.commit_sha}",
                            ],
                            method="inherited_from_pull_request_task",
                        ),
                        explanation=commit_explanation,
                    )
                ]
            elif association.candidate_task_ids:
                commit_status = (
                    MappingReviewStatus.CONFLICT_REQUIRING_REVIEW
                    if association.status == ResolutionStatus.CONFLICTING
                    else MappingReviewStatus.PENDING_REVIEW
                )
                commit_task_id = None
                commit_explanation = (
                    "Commit-to-task mapping depends on unresolved "
                    "pull-request-to-task candidates."
                )
                commit_original_status = association.status.value
                commit_candidates = MappingReviewService._task_candidates(association)
            else:
                commit_status = MappingReviewStatus.UNRESOLVED
                commit_task_id = None
                commit_explanation = "No task association is available for this commit."
                commit_original_status = ResolutionStatus.MISSING.value
                commit_candidates = []

            projections.append(
                self._automatic_projection(
                    mapping_id=commit_mapping_id,
                    relationship_type=MappingRelationshipType.COMMIT_TASK,
                    subject=MappingSubjectReferences(
                        repository_id=repository_id,
                        pull_request_id=pull_request_id,
                        pull_request_number=number,
                        commit_sha=commit.commit_sha,
                        task_id=commit_task_id,
                    ),
                    source_evidence=MappingOriginalAssociation(
                        status=commit_original_status,
                        method="inherited_from_pull_request_task",
                        task_id=commit_task_id,
                        candidate_source_ids=list(association.candidate_task_ids),
                        explanation=commit_explanation,
                        association=association,
                    ),
                    automatic_status=commit_status,
                    automatic_target_type=(
                        MappingTargetEntityType.TASK if commit_task_id else None
                    ),
                    automatic_target_id=commit_task_id,
                    candidates=commit_candidates,
                )
            )

        if context.task is not None:
            task = context.task
            # Match Phase 3 sync: only AssignmentState.CONFLICTING on assignment
            # history/current drives the conflict mapping id. Broader context
            # data_quality_issues may include softer assignee mismatches that
            # still seed an automatic employee_task mapping.
            conflicting = any(
                item.state == AssignmentState.CONFLICTING
                for item in [*context.current_assignments, *context.assignment_history]
            )
            if conflicting:
                candidate_ids = list(
                    dict.fromkeys(
                        [
                            *[item.employee_id for item in context.current_assignments],
                            *[item.employee_id for item in context.assignment_history],
                            *(
                                [task.assignee_employee_id]
                                if task.assignee_employee_id
                                else []
                            ),
                        ]
                    )
                )
                mapping_id = f"employee_task_conflict:{task.task_id}"
                emp_candidates = [
                    MappingCandidate(
                        candidate_id=f"employee:{employee_id}",
                        target_entity_type=MappingTargetEntityType.EMPLOYEE,
                        target_entity_id=employee_id,
                        provenance=MappingSourceProvenance(
                            source_systems=[SourceSystem.TEAM2],
                            source_record_ids=[task.task_id],
                            method="assignment_conflict",
                        ),
                        explanation=(
                            "Employee involved in a conflicting Team 2 assignment snapshot."
                        ),
                    )
                    for employee_id in candidate_ids
                ]
                projections.append(
                    self._automatic_projection(
                        mapping_id=mapping_id,
                        relationship_type=MappingRelationshipType.EMPLOYEE_TASK_ASSIGNMENT,
                        subject=MappingSubjectReferences(
                            task_id=task.task_id,
                            project_id=task.project_id,
                            employee_id=task.assignee_employee_id,
                        ),
                        source_evidence=MappingOriginalAssociation(
                            status=ResolutionStatus.CONFLICTING.value,
                            method="assignment_history",
                            task_id=task.task_id,
                            employee_id=task.assignee_employee_id,
                            candidate_source_ids=candidate_ids,
                            explanation=(
                                "Current task assignee conflicts with assignment-history "
                                "evidence; source records were retained without modification."
                            ),
                        ),
                        automatic_status=MappingReviewStatus.CONFLICT_REQUIRING_REVIEW,
                        automatic_target_type=None,
                        automatic_target_id=None,
                        candidates=emp_candidates,
                    )
                )
            elif task.assignee_employee_id:
                employee_id = task.assignee_employee_id
                mapping_id = f"employee_task:{task.task_id}:{employee_id}"
                projections.append(
                    self._automatic_projection(
                        mapping_id=mapping_id,
                        relationship_type=MappingRelationshipType.EMPLOYEE_TASK_ASSIGNMENT,
                        subject=MappingSubjectReferences(
                            task_id=task.task_id,
                            project_id=task.project_id,
                            employee_id=employee_id,
                        ),
                        source_evidence=MappingOriginalAssociation(
                            status=ResolutionStatus.RESOLVED.value,
                            method="task_assignee",
                            task_id=task.task_id,
                            employee_id=employee_id,
                            candidate_source_ids=[employee_id],
                            explanation="Current Team 2 task assignee.",
                        ),
                        automatic_status=MappingReviewStatus.CONFIRMED_AUTOMATICALLY,
                        automatic_target_type=MappingTargetEntityType.EMPLOYEE,
                        automatic_target_id=employee_id,
                        candidates=[
                            MappingCandidate(
                                candidate_id=f"employee:{employee_id}",
                                target_entity_type=MappingTargetEntityType.EMPLOYEE,
                                target_entity_id=employee_id,
                                provenance=MappingSourceProvenance(
                                    source_systems=[SourceSystem.TEAM2],
                                    source_record_ids=[task.task_id],
                                    method="task_assignee",
                                ),
                                explanation="Current Team 2 task assignee.",
                            )
                        ],
                    )
                )

        return projections

    def _automatic_projection(
        self,
        *,
        mapping_id: str,
        relationship_type: MappingRelationshipType,
        subject: MappingSubjectReferences,
        source_evidence: MappingOriginalAssociation,
        automatic_status: MappingReviewStatus,
        automatic_target_type: MappingTargetEntityType | None,
        automatic_target_id: str | None,
        candidates: list[MappingCandidate],
    ) -> ProjectedMappingRelationship:
        effective, availability, explanation = self._effective_from_status(
            mapping_id=mapping_id,
            status=automatic_status,
            target_type=automatic_target_type,
            target_id=automatic_target_id,
            provenance=RelationshipProvenanceKind.AUTOMATIC_RESOLUTION,
            source_changed=False,
        )
        return ProjectedMappingRelationship(
            mapping_id=mapping_id,
            relationship_type=relationship_type,
            subject=subject,
            source_evidence=source_evidence,
            automatic_resolution_status=automatic_status,
            automatic_target_entity_type=automatic_target_type,
            automatic_target_entity_id=automatic_target_id,
            candidates=candidates,
            review_decision=None,
            effective=effective,
            effective_availability=availability,
            explanation=explanation,
        )

    def _project_with_review(
        self,
        automatic: ProjectedMappingRelationship,
        record: MappingReviewRecord,
    ) -> ProjectedMappingRelationship:
        item = record.item
        fingerprint_matches = not item.source_changed_since_review
        source_evidence = item.original_association
        candidates = list(item.candidates) if item.candidates else list(automatic.candidates)

        automatic_status = automatic.automatic_resolution_status
        automatic_target_type = automatic.automatic_target_entity_type
        automatic_target_id = automatic.automatic_target_entity_id
        review_decision = self._review_decision_view(record, fingerprint_matches)
        status = item.status

        if status in _HUMAN_REVIEWED and not fingerprint_matches:
            return ProjectedMappingRelationship(
                mapping_id=automatic.mapping_id,
                relationship_type=automatic.relationship_type,
                subject=item.subject,
                source_evidence=source_evidence,
                automatic_resolution_status=automatic_status,
                automatic_target_entity_type=automatic_target_type,
                automatic_target_entity_id=automatic_target_id,
                candidates=candidates,
                review_decision=review_decision,
                effective=None,
                effective_availability=EffectiveAvailability.UNAVAILABLE_STALE_REVIEW,
                explanation=(
                    "Persisted review decision is stale because source evidence changed; "
                    "reopen and re-review before treating any relationship as effective."
                ),
            )

        if status == MappingReviewStatus.CONFIRMED_BY_REVIEWER:
            override = record.current_override or item.current_override
            if (
                override is None
                or not override.target_entity_id
                or override.target_entity_type == MappingTargetEntityType.NONE
            ):
                return ProjectedMappingRelationship(
                    mapping_id=automatic.mapping_id,
                    relationship_type=automatic.relationship_type,
                    subject=item.subject,
                    source_evidence=source_evidence,
                    automatic_resolution_status=automatic_status,
                    automatic_target_entity_type=automatic_target_type,
                    automatic_target_entity_id=automatic_target_id,
                    candidates=candidates,
                    review_decision=review_decision,
                    effective=None,
                    effective_availability=EffectiveAvailability.UNAVAILABLE_PENDING_REVIEW,
                    explanation=(
                        "Reviewer confirmation is recorded but no concrete override target "
                        "is available for downstream use."
                    ),
                )
            return ProjectedMappingRelationship(
                mapping_id=automatic.mapping_id,
                relationship_type=automatic.relationship_type,
                subject=item.subject,
                source_evidence=source_evidence,
                automatic_resolution_status=automatic_status,
                automatic_target_entity_type=automatic_target_type,
                automatic_target_entity_id=automatic_target_id,
                candidates=candidates,
                review_decision=review_decision,
                effective=EffectiveRelationship(
                    target_entity_type=override.target_entity_type,
                    target_entity_id=override.target_entity_id,
                    provenance=RelationshipProvenanceKind.REVIEW_DECISION,
                    mapping_id=automatic.mapping_id,
                ),
                effective_availability=EffectiveAvailability.AVAILABLE,
                explanation=(
                    "Effective relationship comes from the latest valid reviewer confirmation "
                    f"(decision {override.decision_id})."
                ),
            )

        if status == MappingReviewStatus.REJECTED_BY_REVIEWER:
            return ProjectedMappingRelationship(
                mapping_id=automatic.mapping_id,
                relationship_type=automatic.relationship_type,
                subject=item.subject,
                source_evidence=source_evidence,
                automatic_resolution_status=automatic_status,
                automatic_target_entity_type=automatic_target_type,
                automatic_target_entity_id=automatic_target_id,
                candidates=candidates,
                review_decision=review_decision,
                effective=None,
                effective_availability=EffectiveAvailability.UNAVAILABLE_REJECTED,
                explanation=(
                    "Reviewer rejected this mapping; the rejected relationship is not "
                    "exposed as an effective confirmed relationship."
                ),
            )

        if status == MappingReviewStatus.CONFIRMED_AUTOMATICALLY:
            target_type = automatic_target_type or self._target_type_from_source(
                source_evidence, automatic.relationship_type
            )
            target_id = automatic_target_id or self._target_id_from_source(
                source_evidence, automatic.relationship_type
            )
            effective, availability, explanation = self._effective_from_status(
                mapping_id=automatic.mapping_id,
                status=MappingReviewStatus.CONFIRMED_AUTOMATICALLY,
                target_type=target_type,
                target_id=target_id,
                provenance=RelationshipProvenanceKind.AUTOMATIC_RESOLUTION,
                source_changed=False,
            )
        else:
            effective, availability, explanation = self._effective_from_status(
                mapping_id=automatic.mapping_id,
                status=status,
                target_type=automatic_target_type,
                target_id=automatic_target_id,
                provenance=RelationshipProvenanceKind.AUTOMATIC_RESOLUTION,
                source_changed=item.source_changed_since_review,
            )

        return ProjectedMappingRelationship(
            mapping_id=automatic.mapping_id,
            relationship_type=automatic.relationship_type,
            subject=item.subject,
            source_evidence=source_evidence,
            automatic_resolution_status=automatic_status,
            automatic_target_entity_type=automatic_target_type,
            automatic_target_entity_id=automatic_target_id,
            candidates=candidates,
            review_decision=review_decision,
            effective=effective,
            effective_availability=availability,
            explanation=explanation,
        )

    def _project_review_only(
        self, record: MappingReviewRecord
    ) -> ProjectedMappingRelationship:
        item = record.item
        auto_target_type = self._target_type_from_source(
            item.original_association, item.relationship_type
        )
        auto_target_id = self._target_id_from_source(
            item.original_association, item.relationship_type
        )
        try:
            original_status = ResolutionStatus(item.original_association.status)
        except ValueError:
            original_status = ResolutionStatus.MISSING
        automatic = ProjectedMappingRelationship(
            mapping_id=item.mapping_id,
            relationship_type=item.relationship_type,
            subject=item.subject,
            source_evidence=item.original_association,
            automatic_resolution_status=(
                MappingReviewStatus.CONFIRMED_AUTOMATICALLY
                if item.automatic_confirmed
                else MappingReviewService._status_from_association(original_status)
            ),
            automatic_target_entity_type=auto_target_type,
            automatic_target_entity_id=auto_target_id,
            candidates=list(item.candidates),
            review_decision=None,
            effective=None,
            effective_availability=EffectiveAvailability.UNAVAILABLE_UNRESOLVED,
            explanation="Persisted mapping without a matching automatic context projection.",
        )
        return self._project_with_review(automatic, record)

    def _review_decision_view(
        self, record: MappingReviewRecord, fingerprint_matches: bool
    ) -> ProjectedReviewDecision:
        item = record.item
        latest = None
        for entry in reversed(record.history):
            if entry.decision.action.value != "system_seed":
                latest = entry.decision
                break
        if latest is None and record.history:
            latest = record.history[-1].decision
        return ProjectedReviewDecision(
            decision_id=latest.decision_id if latest else item.latest_decision_id,
            status=item.status,
            reviewer=latest.reviewer if latest else None,
            rationale=latest.rationale if latest else None,
            decided_at=latest.decided_at if latest else None,
            override=record.current_override or item.current_override,
            source_changed_since_review=item.source_changed_since_review,
            fingerprint_matches_current_source=fingerprint_matches,
        )

    def _effective_from_status(
        self,
        *,
        mapping_id: str,
        status: MappingReviewStatus,
        target_type: MappingTargetEntityType | None,
        target_id: str | None,
        provenance: RelationshipProvenanceKind,
        source_changed: bool,
    ) -> tuple[EffectiveRelationship | None, EffectiveAvailability, str]:
        if source_changed and status in _HUMAN_REVIEWED:
            return (
                None,
                EffectiveAvailability.UNAVAILABLE_STALE_REVIEW,
                "Source fingerprint changed since the human review decision.",
            )
        if status == MappingReviewStatus.CONFIRMED_AUTOMATICALLY:
            if target_type and target_id and target_type != MappingTargetEntityType.NONE:
                return (
                    EffectiveRelationship(
                        target_entity_type=target_type,
                        target_entity_id=target_id,
                        provenance=provenance,
                        mapping_id=mapping_id,
                    ),
                    EffectiveAvailability.AVAILABLE,
                    "Automatically confirmed relationship is available for downstream analysis.",
                )
            return (
                None,
                EffectiveAvailability.UNAVAILABLE_UNRESOLVED,
                "Automatic confirmation lacks a concrete target.",
            )
        if status == MappingReviewStatus.PENDING_REVIEW:
            return (
                None,
                EffectiveAvailability.UNAVAILABLE_PENDING_REVIEW,
                "Mapping is pending review and is not treated as human-confirmed.",
            )
        if status == MappingReviewStatus.CONFLICT_REQUIRING_REVIEW:
            return (
                None,
                EffectiveAvailability.UNAVAILABLE_CONFLICT,
                "Conflicting mapping requires review before it can be used.",
            )
        if status == MappingReviewStatus.UNRESOLVED:
            return (
                None,
                EffectiveAvailability.UNAVAILABLE_UNRESOLVED,
                "Mapping remains unresolved with no effective relationship.",
            )
        if status == MappingReviewStatus.REJECTED_BY_REVIEWER:
            return (
                None,
                EffectiveAvailability.UNAVAILABLE_REJECTED,
                "Mapping was rejected by a reviewer.",
            )
        if status == MappingReviewStatus.CONFIRMED_BY_REVIEWER:
            if target_type and target_id:
                return (
                    EffectiveRelationship(
                        target_entity_type=target_type,
                        target_entity_id=target_id,
                        provenance=RelationshipProvenanceKind.REVIEW_DECISION,
                        mapping_id=mapping_id,
                    ),
                    EffectiveAvailability.AVAILABLE,
                    "Reviewer-confirmed relationship is available.",
                )
            return (
                None,
                EffectiveAvailability.UNAVAILABLE_PENDING_REVIEW,
                "Reviewer confirmation lacks a concrete target.",
            )
        return (
            None,
            EffectiveAvailability.UNAVAILABLE_UNRESOLVED,
            f"No effective relationship for status {status.value}.",
        )

    @staticmethod
    def _target_type_from_source(
        source: MappingOriginalAssociation,
        relationship_type: MappingRelationshipType,
    ) -> MappingTargetEntityType | None:
        if relationship_type == MappingRelationshipType.PULL_REQUEST_TASK:
            return MappingTargetEntityType.TASK if source.task_id else None
        if relationship_type == MappingRelationshipType.PULL_REQUEST_PROJECT:
            return MappingTargetEntityType.PROJECT if source.project_id else None
        if relationship_type == MappingRelationshipType.PULL_REQUEST_REPOSITORY:
            return MappingTargetEntityType.REPOSITORY if source.repository_id else None
        if relationship_type == MappingRelationshipType.COMMIT_TASK:
            return MappingTargetEntityType.TASK if source.task_id else None
        if relationship_type == MappingRelationshipType.EMPLOYEE_TASK_ASSIGNMENT:
            return MappingTargetEntityType.EMPLOYEE if source.employee_id else None
        return None

    @staticmethod
    def _target_id_from_source(
        source: MappingOriginalAssociation,
        relationship_type: MappingRelationshipType,
    ) -> str | None:
        if relationship_type == MappingRelationshipType.PULL_REQUEST_TASK:
            return source.task_id
        if relationship_type == MappingRelationshipType.PULL_REQUEST_PROJECT:
            return source.project_id
        if relationship_type == MappingRelationshipType.PULL_REQUEST_REPOSITORY:
            return source.repository_id
        if relationship_type == MappingRelationshipType.COMMIT_TASK:
            return source.task_id
        if relationship_type == MappingRelationshipType.EMPLOYEE_TASK_ASSIGNMENT:
            return source.employee_id
        return None

    @staticmethod
    def _review_belongs_to_context(
        record: MappingReviewRecord, context: AnalysisContext
    ) -> bool:
        subject = record.item.subject
        if subject.pull_request_number is not None:
            return (
                subject.repository_id == context.repository.repository_id
                and subject.pull_request_number == context.pull_request.number
            )
        if subject.task_id and context.task is not None:
            return subject.task_id == context.task.task_id
        return False

    @staticmethod
    def _fingerprint(payload: dict[str, object]) -> str:
        encoded = json.dumps(payload, sort_keys=True, default=str)
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()
