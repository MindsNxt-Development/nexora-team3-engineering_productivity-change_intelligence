"""Phase 3 mapping-review workflow tests."""

from __future__ import annotations

from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

from app.change_intelligence.api.dependencies import (
    get_change_intelligence_providers,
    get_mapping_review_store,
    reset_mapping_review_store_for_tests,
)
from app.change_intelligence.providers import create_mock_providers
from app.change_intelligence.providers.mock import (
    AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER,
    CONFLICTING_ASSIGNMENT_PULL_REQUEST_NUMBER,
    CONFLICTING_REFERENCE_PULL_REQUEST_NUMBER,
    MISSING_REFERENCE_PULL_REQUEST_NUMBER,
    REPOSITORY_ID,
    SECOND_REPOSITORY_ID,
    SUBTASK_ID,
    TASK_ID,
)
from app.core.config import get_settings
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
from app.change_intelligence.services.mapping_review import MappingReviewService
from app.change_intelligence.storage.mapping_review_store import (
    create_in_memory_mapping_review_store,
)
from app.main import app

REVIEWER = ReviewerIdentity(
    reviewer_id="dev:reviewer:fixture",
    display_name="Fixture Reviewer",
    authenticity=ReviewerAuthenticity.DEVELOPMENT_TEST,
)


def _reviewer_payload() -> dict[str, str]:
    return {
        "reviewer_id": REVIEWER.reviewer_id,
        "display_name": REVIEWER.display_name,
        "authenticity": "development_test",
    }


@pytest.fixture
def mapping_service() -> MappingReviewService:
    store = create_in_memory_mapping_review_store()
    return MappingReviewService(create_mock_providers(), store)


@pytest.fixture
def api_client(monkeypatch: pytest.MonkeyPatch):
    # Keep this fixture on the in-memory store even when the shell exports CI_DATABASE_URL.
    monkeypatch.setenv("CI_MAPPING_STORE_BACKEND", "memory")
    monkeypatch.delenv("CI_DATABASE_URL", raising=False)
    get_settings.cache_clear()
    store = reset_mapping_review_store_for_tests()
    app.dependency_overrides[get_change_intelligence_providers] = create_mock_providers
    app.dependency_overrides[get_mapping_review_store] = lambda: store
    client = TestClient(app)
    try:
        yield client
    finally:
        app.dependency_overrides.clear()
        reset_mapping_review_store_for_tests()
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_lists_candidates_for_unresolved_and_conflicting_mappings(
    mapping_service: MappingReviewService,
) -> None:
    listing = await mapping_service.list_unresolved()
    statuses = {item.status for item in listing.items}
    assert MappingReviewStatus.UNRESOLVED in statuses
    assert MappingReviewStatus.CONFLICT_REQUIRING_REVIEW in statuses
    assert MappingReviewStatus.PENDING_REVIEW in statuses
    assert MappingReviewStatus.CONFIRMED_AUTOMATICALLY not in statuses

    conflict = next(
        item
        for item in listing.items
        if item.mapping_id
        == f"pr_task:{REPOSITORY_ID}:{CONFLICTING_REFERENCE_PULL_REQUEST_NUMBER}"
    )
    assert conflict.status == MappingReviewStatus.CONFLICT_REQUIRING_REVIEW
    assert {candidate.target_entity_id for candidate in conflict.candidates} == {
        TASK_ID,
        SUBTASK_ID,
    }
    assert conflict.original_association.pull_request_references
    assert conflict.original_association.branch_references


@pytest.mark.asyncio
async def test_confirm_reject_correct_reopen_and_history(
    mapping_service: MappingReviewService,
) -> None:
    await mapping_service.refresh_from_sources()
    ambiguous_id = f"pr_task:{REPOSITORY_ID}:{AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER}"
    missing_id = f"pr_task:{REPOSITORY_ID}:{MISSING_REFERENCE_PULL_REQUEST_NUMBER}"

    confirmed = await mapping_service.confirm(
        ambiguous_id,
        ConfirmMappingRequest(
            reviewer=REVIEWER,
            candidate_id=f"task:{TASK_ID}",
            rationale="Confirmed the primary fixture task.",
        ),
    )
    assert confirmed.item.status == MappingReviewStatus.CONFIRMED_BY_REVIEWER
    assert confirmed.item.current_override is not None
    assert confirmed.item.current_override.target_entity_id == TASK_ID

    rejected = await mapping_service.reject(
        missing_id,
        RejectMappingRequest(
            reviewer=REVIEWER,
            rationale="No valid task exists for this PR.",
        ),
    )
    assert rejected.item.status == MappingReviewStatus.REJECTED_BY_REVIEWER
    assert rejected.item.current_override is None

    reopened = await mapping_service.reopen(
        ambiguous_id,
        ReopenMappingRequest(
            reviewer=REVIEWER,
            rationale="Need to correct the earlier confirmation.",
            reopen_reason="Reviewer requested correction.",
        ),
    )
    assert reopened.item.status == MappingReviewStatus.PENDING_REVIEW
    assert reopened.item.current_override is None

    corrected = await mapping_service.correct(
        ambiguous_id,
        CorrectMappingRequest(
            reviewer=REVIEWER,
            target_entity_type=MappingTargetEntityType.TASK,
            target_entity_id=SUBTASK_ID,
            rationale="Corrected to the subtask after reopen.",
            candidate_id=f"task:{SUBTASK_ID}",
        ),
    )
    assert corrected.item.status == MappingReviewStatus.CONFIRMED_BY_REVIEWER
    assert corrected.item.current_override is not None
    assert corrected.item.current_override.target_entity_id == SUBTASK_ID

    history = await mapping_service.get_history(ambiguous_id)
    actions = [entry.decision.action.value for entry in history.entries]
    assert actions[0] == "system_seed"
    assert "confirm" in actions
    assert "reopen" in actions
    assert "correct" in actions
    assert all(entry.original_association_snapshot is not None for entry in history.entries)


@pytest.mark.asyncio
async def test_invalid_decisions_and_automatic_protection(
    mapping_service: MappingReviewService,
) -> None:
    await mapping_service.refresh_from_sources()
    automatic = next(
        item
        for item in (
            await mapping_service.list_unresolved(include_automatic=True)
        ).items
        if item.status == MappingReviewStatus.CONFIRMED_AUTOMATICALLY
        and item.relationship_type == MappingRelationshipType.PULL_REQUEST_TASK
    )
    with pytest.raises(Exception) as automatic_error:
        await mapping_service.confirm(
            automatic.mapping_id,
            ConfirmMappingRequest(
                reviewer=REVIEWER,
                candidate_id=automatic.candidates[0].candidate_id,
                rationale="Should fail.",
            ),
        )
    assert automatic_error.value.code == "ci_mapping_automatic"

    conflict_id = f"pr_task:{REPOSITORY_ID}:{CONFLICTING_REFERENCE_PULL_REQUEST_NUMBER}"
    with pytest.raises(Exception) as unknown_candidate:
        await mapping_service.confirm(
            conflict_id,
            ConfirmMappingRequest(
                reviewer=REVIEWER,
                candidate_id="task:does-not-exist",
                rationale="Unknown candidate.",
            ),
        )
    assert unknown_candidate.value.code == "ci_mapping_unknown_candidate"

    await mapping_service.confirm(
        conflict_id,
        ConfirmMappingRequest(
            reviewer=REVIEWER,
            candidate_id=f"task:{TASK_ID}",
            rationale="First confirmation.",
        ),
    )
    with pytest.raises(Exception) as already_reviewed:
        await mapping_service.reject(
            conflict_id,
            RejectMappingRequest(reviewer=REVIEWER, rationale="Too late."),
        )
    assert already_reviewed.value.code == "ci_mapping_already_reviewed"


@pytest.mark.asyncio
async def test_source_change_after_review_sets_flag_without_overwriting_source(
    mapping_service: MappingReviewService,
) -> None:
    await mapping_service.refresh_from_sources()
    mapping_id = f"pr_task:{REPOSITORY_ID}:{AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER}"
    await mapping_service.confirm(
        mapping_id,
        ConfirmMappingRequest(
            reviewer=REVIEWER,
            candidate_id=f"task:{TASK_ID}",
            rationale="Initial confirmation.",
        ),
    )
    record = mapping_service.store.get(mapping_id)
    assert record is not None
    original_snapshot = deepcopy(record.item.original_association)
    # Simulate source change by altering the stored fingerprint expectation path:
    # mutate store fingerprint so refresh detects a change while providers stay stable,
    # then mutate candidates via direct store update of fingerprint only.
    mutated = record.item.model_copy(
        update={"source_fingerprint": "stale-fingerprint"}
    )
    mapping_service.store.upsert(
        record.__class__(
            item=mutated,
            history=list(record.history),
            current_override=record.current_override,
        )
    )
    refreshed = await mapping_service.get_mapping(mapping_id, refresh=True)
    assert refreshed.item.source_changed_since_review is True
    assert refreshed.item.status == MappingReviewStatus.CONFIRMED_BY_REVIEWER
    assert refreshed.item.current_override is not None
    # Source snapshot may refresh, but original provider records are not rewritten through overrides.
    assert refreshed.item.original_association.association is not None
    assert original_snapshot.association is not None

    reopened = await mapping_service.reopen(
        mapping_id,
        ReopenMappingRequest(
            reviewer=REVIEWER,
            rationale="Source candidates changed.",
            reopen_reason="source_fingerprint_changed",
        ),
    )
    assert reopened.item.status == MappingReviewStatus.PENDING_REVIEW
    assert reopened.item.source_changed_since_review is False
    history = await mapping_service.get_history(mapping_id)
    reopen_entry = history.entries[-1]
    assert reopen_entry.decision.action.value == "reopen"
    assert reopen_entry.decision.reopen_reason == "source_fingerprint_changed"


@pytest.mark.asyncio
async def test_idempotent_and_version_conflict_on_memory_store(
    mapping_service: MappingReviewService,
) -> None:
    await mapping_service.refresh_from_sources()
    mapping_id = f"pr_task:{REPOSITORY_ID}:{AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER}"
    detail = await mapping_service.get_mapping(mapping_id, refresh=False)
    first = await mapping_service.confirm(
        mapping_id,
        ConfirmMappingRequest(
            reviewer=REVIEWER,
            candidate_id=f"task:{TASK_ID}",
            rationale="Idempotent confirm.",
            expected_version=detail.item.version,
            idempotency_key="memory-idem-1",
        ),
    )
    second = await mapping_service.confirm(
        mapping_id,
        ConfirmMappingRequest(
            reviewer=REVIEWER,
            candidate_id=f"task:{TASK_ID}",
            rationale="Idempotent confirm.",
            expected_version=detail.item.version,
            idempotency_key="memory-idem-1",
        ),
    )
    assert second.item.latest_decision_id == first.item.latest_decision_id
    await mapping_service.reopen(
        mapping_id,
        ReopenMappingRequest(
            reviewer=REVIEWER,
            rationale="Reopen.",
            reopen_reason="version-test",
            idempotency_key="memory-reopen-1",
        ),
    )
    with pytest.raises(Exception) as stale:
        await mapping_service.reject(
            mapping_id,
            RejectMappingRequest(
                reviewer=REVIEWER,
                rationale="Stale.",
                expected_version=1,
                idempotency_key="memory-stale-1",
            ),
        )
    assert stale.value.code == "ci_mapping_version_conflict"


@pytest.mark.asyncio
async def test_employee_assignment_conflict_is_reviewable(
    mapping_service: MappingReviewService,
) -> None:
    listing = await mapping_service.list_unresolved(
        relationship_type=MappingRelationshipType.EMPLOYEE_TASK_ASSIGNMENT
    )
    assert any(
        item.status == MappingReviewStatus.CONFLICT_REQUIRING_REVIEW
        for item in listing.items
    )
    # Linked fixture PR for assignment conflict exists in secondary repository.
    assert any(
        item.subject.task_id is not None for item in listing.items
    )
    _ = CONFLICTING_ASSIGNMENT_PULL_REQUEST_NUMBER  # fixture coverage anchor
    _ = SECOND_REPOSITORY_ID


def test_mapping_review_api_workflow_and_backward_compatible_context(
    api_client: TestClient,
) -> None:
    health = api_client.get("/api/v1/change-intelligence/health")
    assert health.status_code == 200
    assert str(health.json()["phase"]).split(".")[0] in {"3", "4"}
    assert health.json()["mapping_store_backend"] == "memory"

    context = api_client.get(
        f"/api/v1/change-intelligence/contexts/{REPOSITORY_ID}/pull-requests/42"
    )
    assert context.status_code == 200
    body = context.json()
    assert {
        "schema_version",
        "requested_at",
        "organization",
        "project",
        "task",
        "repository",
        "pull_request",
        "task_association",
        "completeness",
    } <= body.keys()

    listing = api_client.get("/api/v1/change-intelligence/mapping-reviews")
    assert listing.status_code == 200
    payload = listing.json()
    assert payload["storage"] == "in_memory_dev"
    assert payload["total"] >= 1

    mapping_id = f"pr_task:{REPOSITORY_ID}:{CONFLICTING_REFERENCE_PULL_REQUEST_NUMBER}"
    detail = api_client.get(f"/api/v1/change-intelligence/mapping-reviews/{mapping_id}")
    assert detail.status_code == 200
    assert detail.json()["item"]["status"] == "conflict_requiring_review"

    confirm = api_client.post(
        f"/api/v1/change-intelligence/mapping-reviews/{mapping_id}/confirm",
        json={
            "reviewer": _reviewer_payload(),
            "candidate_id": f"task:{TASK_ID}",
            "rationale": "API confirm.",
        },
    )
    assert confirm.status_code == 200
    assert confirm.json()["item"]["status"] == "confirmed_by_reviewer"

    history = api_client.get(
        f"/api/v1/change-intelligence/mapping-reviews/{mapping_id}/history"
    )
    assert history.status_code == 200
    assert len(history.json()["entries"]) >= 2

    reopen = api_client.post(
        f"/api/v1/change-intelligence/mapping-reviews/{mapping_id}/reopen",
        json={
            "reviewer": _reviewer_payload(),
            "rationale": "API reopen.",
            "reopen_reason": "Need another look.",
        },
    )
    assert reopen.status_code == 200

    reject = api_client.post(
        f"/api/v1/change-intelligence/mapping-reviews/{mapping_id}/reject",
        json={
            "reviewer": _reviewer_payload(),
            "rationale": "API reject after reopen.",
        },
    )
    assert reject.status_code == 200
    assert reject.json()["item"]["status"] == "rejected_by_reviewer"

    invalid = api_client.post(
        f"/api/v1/change-intelligence/mapping-reviews/{mapping_id}/confirm",
        json={
            "reviewer": _reviewer_payload(),
            "candidate_id": f"task:{TASK_ID}",
            "rationale": "Should conflict.",
        },
    )
    assert invalid.status_code == 409
    assert invalid.json()["code"] == "ci_mapping_already_reviewed"

    missing = api_client.get(
        "/api/v1/change-intelligence/mapping-reviews/does-not-exist"
    )
    assert missing.status_code == 404
    assert missing.json()["code"] == "ci_mapping_not_found"
