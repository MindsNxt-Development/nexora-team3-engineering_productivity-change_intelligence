"""Phase 3.2 mapping projection unit tests (in-memory, no provider mutation)."""

from __future__ import annotations

from copy import deepcopy

import pytest

from app.change_intelligence.providers import create_mock_providers
from app.change_intelligence.providers.mock import (
    AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER,
    ASSIGNEE_EMPLOYEE_ID,
    CONFLICTING_ASSIGNMENT_PULL_REQUEST_NUMBER,
    CONFLICTING_REFERENCE_PULL_REQUEST_NUMBER,
    MISSING_REFERENCE_PULL_REQUEST_NUMBER,
    PROJECT_ID,
    PULL_REQUEST_NUMBER,
    REPOSITORY_ID,
    SECOND_REPOSITORY_ID,
    SUBTASK_ID,
    TASK_ID,
)
from app.change_intelligence.schemas.mapping_projection import (
    EffectiveAvailability,
    RelationshipProvenanceKind,
)
from app.change_intelligence.schemas.mapping_review import (
    ConfirmMappingRequest,
    CorrectMappingRequest,
    MappingRelationshipType,
    MappingReviewStatus,
    MappingTargetEntityType,
    RejectMappingRequest,
    ReopenMappingRequest,
    ReviewerAuthenticity,
    ReviewerIdentity,
)
from app.change_intelligence.services.context_assembly import ChangeIntelligenceService
from app.change_intelligence.services.mapping_projection import MappingProjectionService
from app.change_intelligence.services.mapping_review import MappingReviewService
from app.change_intelligence.storage.mapping_review_store import (
    create_in_memory_mapping_review_store,
)

REVIEWER = ReviewerIdentity(
    reviewer_id="dev:reviewer:phase32",
    display_name="Phase 3.2 Reviewer",
    authenticity=ReviewerAuthenticity.DEVELOPMENT_TEST,
)


@pytest.fixture
def store():
    return create_in_memory_mapping_review_store()


@pytest.fixture
def review_service(store) -> MappingReviewService:
    return MappingReviewService(create_mock_providers(), store)


@pytest.fixture
def context_service(store) -> ChangeIntelligenceService:
    return ChangeIntelligenceService(
        create_mock_providers(),
        mapping_review_store=store,
    )


def _by_type(projections, relationship_type: MappingRelationshipType):
    return [
        item
        for item in projections
        if item.relationship_type == relationship_type
    ]


def _pr_task(projections):
    items = _by_type(projections, MappingRelationshipType.PULL_REQUEST_TASK)
    assert items
    return items[0]


@pytest.mark.asyncio
async def test_automatically_confirmed_mapping_remains_effective(
    context_service: ChangeIntelligenceService,
) -> None:
    context = await context_service.get_context(REPOSITORY_ID, PULL_REQUEST_NUMBER)
    projection = _pr_task(context.mapping_projections)
    assert projection.automatic_resolution_status == MappingReviewStatus.CONFIRMED_AUTOMATICALLY
    assert projection.effective is not None
    assert projection.effective.target_entity_id == TASK_ID
    assert projection.effective.provenance == RelationshipProvenanceKind.AUTOMATIC_RESOLUTION
    assert projection.effective_availability == EffectiveAvailability.AVAILABLE


@pytest.mark.asyncio
async def test_pending_review_does_not_become_confirmed_effective(
    review_service: MappingReviewService,
    context_service: ChangeIntelligenceService,
) -> None:
    await review_service.refresh_from_sources()
    context = await context_service.get_context(
        REPOSITORY_ID, AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER
    )
    projection = _pr_task(context.mapping_projections)
    assert projection.automatic_resolution_status == MappingReviewStatus.PENDING_REVIEW
    assert projection.effective is None
    assert (
        projection.effective_availability
        == EffectiveAvailability.UNAVAILABLE_PENDING_REVIEW
    )
    assert projection.candidates


@pytest.mark.asyncio
async def test_unresolved_mapping_remains_unresolved(
    review_service: MappingReviewService,
    context_service: ChangeIntelligenceService,
) -> None:
    await review_service.refresh_from_sources()
    context = await context_service.get_context(
        REPOSITORY_ID, MISSING_REFERENCE_PULL_REQUEST_NUMBER
    )
    projection = _pr_task(context.mapping_projections)
    assert projection.automatic_resolution_status == MappingReviewStatus.UNRESOLVED
    assert projection.effective is None
    assert (
        projection.effective_availability == EffectiveAvailability.UNAVAILABLE_UNRESOLVED
    )


@pytest.mark.asyncio
async def test_conflicting_mapping_remains_review_required(
    review_service: MappingReviewService,
    context_service: ChangeIntelligenceService,
) -> None:
    await review_service.refresh_from_sources()
    context = await context_service.get_context(
        REPOSITORY_ID, CONFLICTING_REFERENCE_PULL_REQUEST_NUMBER
    )
    projection = _pr_task(context.mapping_projections)
    assert (
        projection.automatic_resolution_status
        == MappingReviewStatus.CONFLICT_REQUIRING_REVIEW
    )
    assert projection.effective is None
    assert projection.effective_availability == EffectiveAvailability.UNAVAILABLE_CONFLICT


@pytest.mark.asyncio
async def test_reviewer_confirmation_becomes_effective_relationship(
    review_service: MappingReviewService,
    context_service: ChangeIntelligenceService,
    store,
) -> None:
    await review_service.refresh_from_sources()
    mapping_id = f"pr_task:{REPOSITORY_ID}:{AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER}"
    await review_service.confirm(
        mapping_id,
        ConfirmMappingRequest(
            reviewer=REVIEWER,
            candidate_id=f"task:{TASK_ID}",
            rationale="Confirm primary task.",
        ),
    )
    before_history = deepcopy(store.get(mapping_id).history)
    context = await context_service.get_context(
        REPOSITORY_ID, AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER
    )
    projection = _pr_task(context.mapping_projections)
    assert projection.effective is not None
    assert projection.effective.target_entity_id == TASK_ID
    assert projection.effective.provenance == RelationshipProvenanceKind.REVIEW_DECISION
    assert projection.effective_availability == EffectiveAvailability.AVAILABLE
    assert projection.review_decision is not None
    assert projection.review_decision.status == MappingReviewStatus.CONFIRMED_BY_REVIEWER
    assert projection.review_decision.reviewer is not None
    assert projection.review_decision.reviewer.reviewer_id == REVIEWER.reviewer_id
    # History remains intact after read-only projection.
    after = store.get(mapping_id)
    assert len(after.history) == len(before_history)
    assert after.item.status == MappingReviewStatus.CONFIRMED_BY_REVIEWER


@pytest.mark.asyncio
async def test_reviewer_rejection_prevents_effective_use(
    review_service: MappingReviewService,
    context_service: ChangeIntelligenceService,
) -> None:
    await review_service.refresh_from_sources()
    mapping_id = f"pr_task:{REPOSITORY_ID}:{AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER}"
    await review_service.reject(
        mapping_id,
        RejectMappingRequest(
            reviewer=REVIEWER,
            rationale="Reject ambiguous candidates.",
        ),
    )
    context = await context_service.get_context(
        REPOSITORY_ID, AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER
    )
    projection = _pr_task(context.mapping_projections)
    assert projection.effective is None
    assert projection.effective_availability == EffectiveAvailability.UNAVAILABLE_REJECTED
    assert projection.review_decision is not None
    assert projection.review_decision.status == MappingReviewStatus.REJECTED_BY_REVIEWER


@pytest.mark.asyncio
async def test_corrected_mapping_projects_corrected_relationship(
    review_service: MappingReviewService,
    context_service: ChangeIntelligenceService,
) -> None:
    await review_service.refresh_from_sources()
    mapping_id = f"pr_task:{REPOSITORY_ID}:{CONFLICTING_REFERENCE_PULL_REQUEST_NUMBER}"
    await review_service.correct(
        mapping_id,
        CorrectMappingRequest(
            reviewer=REVIEWER,
            target_entity_type=MappingTargetEntityType.TASK,
            target_entity_id=SUBTASK_ID,
            rationale="Correct to subtask.",
        ),
    )
    context = await context_service.get_context(
        REPOSITORY_ID, CONFLICTING_REFERENCE_PULL_REQUEST_NUMBER
    )
    projection = _pr_task(context.mapping_projections)
    assert projection.effective is not None
    assert projection.effective.target_entity_id == SUBTASK_ID
    assert projection.effective.provenance == RelationshipProvenanceKind.REVIEW_DECISION
    # Automatic resolution from current context remains preserved separately.
    assert projection.automatic_resolution_status == (
        MappingReviewStatus.CONFLICT_REQUIRING_REVIEW
    )


@pytest.mark.asyncio
async def test_reopened_mapping_no_longer_uses_previous_confirmation(
    review_service: MappingReviewService,
    context_service: ChangeIntelligenceService,
    store,
) -> None:
    await review_service.refresh_from_sources()
    mapping_id = f"pr_task:{REPOSITORY_ID}:{AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER}"
    await review_service.confirm(
        mapping_id,
        ConfirmMappingRequest(
            reviewer=REVIEWER,
            candidate_id=f"task:{TASK_ID}",
            rationale="Confirm then reopen.",
        ),
    )
    await review_service.reopen(
        mapping_id,
        ReopenMappingRequest(
            reviewer=REVIEWER,
            rationale="Need another look.",
            reopen_reason="Evidence still ambiguous.",
        ),
    )
    record = store.get(mapping_id)
    assert any(
        entry.decision.action.value == "confirm" for entry in record.history
    )
    assert any(
        entry.decision.action.value == "reopen" for entry in record.history
    )
    context = await context_service.get_context(
        REPOSITORY_ID, AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER
    )
    projection = _pr_task(context.mapping_projections)
    assert projection.effective is None
    assert projection.review_decision is not None
    assert projection.review_decision.status != MappingReviewStatus.CONFIRMED_BY_REVIEWER
    assert projection.effective_availability in {
        EffectiveAvailability.UNAVAILABLE_PENDING_REVIEW,
        EffectiveAvailability.UNAVAILABLE_CONFLICT,
        EffectiveAvailability.UNAVAILABLE_UNRESOLVED,
    }


@pytest.mark.asyncio
async def test_changed_source_fingerprint_invalidates_review_decision(
    review_service: MappingReviewService,
    context_service: ChangeIntelligenceService,
    store,
) -> None:
    await review_service.refresh_from_sources()
    mapping_id = f"pr_task:{REPOSITORY_ID}:{AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER}"
    await review_service.confirm(
        mapping_id,
        ConfirmMappingRequest(
            reviewer=REVIEWER,
            candidate_id=f"task:{TASK_ID}",
            rationale="Confirm before source change.",
        ),
    )
    record = store.get(mapping_id)
    stale_item = record.item.model_copy(
        update={"source_changed_since_review": True}
    )
    store.upsert(
        record.__class__(
            item=stale_item,
            history=list(record.history),
            current_override=record.current_override,
        )
    )
    context = await context_service.get_context(
        REPOSITORY_ID, AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER
    )
    projection = _pr_task(context.mapping_projections)
    assert projection.effective is None
    assert (
        projection.effective_availability
        == EffectiveAvailability.UNAVAILABLE_STALE_REVIEW
    )
    assert projection.review_decision is not None
    assert projection.review_decision.override is not None
    assert projection.review_decision.source_changed_since_review is True


@pytest.mark.asyncio
async def test_unchanged_fingerprint_preserves_valid_reviewer_decision(
    review_service: MappingReviewService,
    context_service: ChangeIntelligenceService,
) -> None:
    await review_service.refresh_from_sources()
    mapping_id = f"pr_task:{REPOSITORY_ID}:{AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER}"
    await review_service.confirm(
        mapping_id,
        ConfirmMappingRequest(
            reviewer=REVIEWER,
            candidate_id=f"task:{TASK_ID}",
            rationale="Stable confirmation.",
        ),
    )
    # Refresh without changing ambiguous fixture evidence.
    await review_service.refresh_from_sources()
    context = await context_service.get_context(
        REPOSITORY_ID, AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER
    )
    projection = _pr_task(context.mapping_projections)
    assert projection.effective is not None
    assert projection.effective.target_entity_id == TASK_ID
    assert projection.review_decision is not None
    assert projection.review_decision.fingerprint_matches_current_source is True
    assert projection.review_decision.source_changed_since_review is False


@pytest.mark.asyncio
async def test_original_provider_evidence_remains_unchanged(
    review_service: MappingReviewService,
    context_service: ChangeIntelligenceService,
) -> None:
    await review_service.refresh_from_sources()
    mapping_id = f"pr_task:{REPOSITORY_ID}:{AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER}"
    await review_service.confirm(
        mapping_id,
        ConfirmMappingRequest(
            reviewer=REVIEWER,
            candidate_id=f"task:{TASK_ID}",
            rationale="Confirm without rewriting source.",
        ),
    )
    context = await context_service.get_context(
        REPOSITORY_ID, AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER
    )
    # Phase 2 association fields remain the automatic/source view.
    assert context.task_association.status.value == "ambiguous"
    assert context.task_association.task_id is None
    projection = _pr_task(context.mapping_projections)
    assert projection.effective is not None
    assert projection.effective.target_entity_id == TASK_ID
    assert projection.source_evidence.status == "ambiguous"


@pytest.mark.asyncio
async def test_relationship_types_and_derived_consistency(
    review_service: MappingReviewService,
    context_service: ChangeIntelligenceService,
) -> None:
    await review_service.refresh_from_sources()
    context = await context_service.get_context(REPOSITORY_ID, PULL_REQUEST_NUMBER)
    by_type = {item.relationship_type for item in context.mapping_projections}
    assert MappingRelationshipType.PULL_REQUEST_TASK in by_type
    assert MappingRelationshipType.PULL_REQUEST_PROJECT in by_type
    assert MappingRelationshipType.PULL_REQUEST_REPOSITORY in by_type
    assert MappingRelationshipType.COMMIT_TASK in by_type
    assert MappingRelationshipType.EMPLOYEE_TASK_ASSIGNMENT in by_type

    pr_task = _pr_task(context.mapping_projections)
    pr_project = _by_type(
        context.mapping_projections, MappingRelationshipType.PULL_REQUEST_PROJECT
    )[0]
    pr_repo = _by_type(
        context.mapping_projections, MappingRelationshipType.PULL_REQUEST_REPOSITORY
    )[0]
    commits = _by_type(context.mapping_projections, MappingRelationshipType.COMMIT_TASK)
    employees = _by_type(
        context.mapping_projections, MappingRelationshipType.EMPLOYEE_TASK_ASSIGNMENT
    )

    assert pr_task.effective is not None and pr_task.effective.target_entity_id == TASK_ID
    assert pr_project.effective is not None
    assert pr_project.effective.target_entity_id == PROJECT_ID
    assert pr_repo.effective is not None
    assert pr_repo.effective.target_entity_id == REPOSITORY_ID
    assert commits
    assert all(
        item.effective is not None and item.effective.target_entity_id == TASK_ID
        for item in commits
    )
    assert len(employees) == 1
    assert employees[0].effective is not None
    assert employees[0].effective.target_entity_id == ASSIGNEE_EMPLOYEE_ID
    assert employees[0].effective_availability == EffectiveAvailability.AVAILABLE


@pytest.mark.asyncio
async def test_multiple_mappings_for_one_pr_do_not_overwrite(
    context_service: ChangeIntelligenceService,
) -> None:
    context = await context_service.get_context(REPOSITORY_ID, PULL_REQUEST_NUMBER)
    ids = [item.mapping_id for item in context.mapping_projections]
    assert len(ids) == len(set(ids))
    assert f"pr_task:{REPOSITORY_ID}:{PULL_REQUEST_NUMBER}" in ids
    assert f"pr_project:{REPOSITORY_ID}:{PULL_REQUEST_NUMBER}" in ids
    assert f"pr_repository:{REPOSITORY_ID}:{PULL_REQUEST_NUMBER}" in ids


@pytest.mark.asyncio
async def test_missing_persisted_reviews_preserve_automatic_behavior(
    context_service: ChangeIntelligenceService,
) -> None:
    # No refresh → empty store; projection still uses automatic context.
    context = await context_service.get_context(REPOSITORY_ID, PULL_REQUEST_NUMBER)
    projection = _pr_task(context.mapping_projections)
    assert projection.review_decision is None
    assert projection.effective is not None
    assert projection.effective.provenance == RelationshipProvenanceKind.AUTOMATIC_RESOLUTION

    unresolved = await context_service.get_context(
        REPOSITORY_ID, MISSING_REFERENCE_PULL_REQUEST_NUMBER
    )
    unresolved_proj = _pr_task(unresolved.mapping_projections)
    assert unresolved_proj.review_decision is None
    assert unresolved_proj.effective is None


@pytest.mark.asyncio
async def test_employee_assignment_conflict_projection(
    review_service: MappingReviewService,
    context_service: ChangeIntelligenceService,
) -> None:
    await review_service.refresh_from_sources()
    context = await context_service.get_context(
        SECOND_REPOSITORY_ID, CONFLICTING_ASSIGNMENT_PULL_REQUEST_NUMBER
    )
    employees = _by_type(
        context.mapping_projections, MappingRelationshipType.EMPLOYEE_TASK_ASSIGNMENT
    )
    assert employees
    assert (
        employees[0].automatic_resolution_status
        == MappingReviewStatus.CONFLICT_REQUIRING_REVIEW
    )
    assert employees[0].effective is None
    assert employees[0].effective_availability == EffectiveAvailability.UNAVAILABLE_CONFLICT


@pytest.mark.asyncio
async def test_projection_service_is_independently_testable_without_store() -> None:
    service = ChangeIntelligenceService(create_mock_providers())
    context = await service.get_context(REPOSITORY_ID, PULL_REQUEST_NUMBER)
    projection = MappingProjectionService().project(context, reviews=[])
    assert projection
    assert all(item.review_decision is None for item in projection)


@pytest.mark.asyncio
async def test_context_api_includes_additive_mapping_projections(
    review_service: MappingReviewService,
    store,
) -> None:
    from fastapi.testclient import TestClient

    from app.change_intelligence.api.dependencies import (
        get_change_intelligence_providers,
        get_mapping_review_store,
        reset_mapping_review_store_for_tests,
    )
    from app.core.config import get_settings
    from app.main import app

    await review_service.refresh_from_sources()
    reset_mapping_review_store_for_tests(store)
    app.dependency_overrides[get_change_intelligence_providers] = create_mock_providers
    app.dependency_overrides[get_mapping_review_store] = lambda: store
    try:
        client = TestClient(app)
        response = client.get(
            f"/api/v1/change-intelligence/contexts/"
            f"{REPOSITORY_ID}/pull-requests/{PULL_REQUEST_NUMBER}"
        )
        assert response.status_code == 200
        body = response.json()
        assert "mapping_projections" in body
        assert isinstance(body["mapping_projections"], list)
        assert body["mapping_projections"]
        health = client.get("/api/v1/change-intelligence/health")
        assert str(health.json()["phase"]).startswith(("3.2", "4."))
        assert health.json()["mapping_projection"] == "enabled"
    finally:
        app.dependency_overrides.clear()
        reset_mapping_review_store_for_tests()
        get_settings.cache_clear()
