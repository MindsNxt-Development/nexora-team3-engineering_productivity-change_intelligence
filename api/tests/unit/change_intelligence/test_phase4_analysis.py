"""Phase 4 Task Understanding and Code Change Analysis tests."""

from __future__ import annotations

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
    PHASE4_IN_SCOPE_PR,
    PHASE4_INCOMPLETE_TASK_ID,
    PHASE4_INCOMPLETE_TASK_PR,
    PHASE4_INFRA_SUPPORT_PR,
    PHASE4_MISSING_DIFF_PR,
    PHASE4_MIXED_PR,
    PHASE4_MULTI_A_TASK_ID,
    PHASE4_MULTI_B_TASK_ID,
    PHASE4_MULTI_COMMIT_PR,
    PHASE4_MULTI_TASK_PR,
    PHASE4_RICH_TASK_ID,
    PHASE4_UNRELATED_PR,
    REPOSITORY_ID,
    SUBTASK_ID,
    TASK_ID,
)
from app.change_intelligence.schemas.analysis import (
    AnalysisStatus,
    ChangeClassification,
    OverallScopeClassification,
)
from app.change_intelligence.schemas.mapping_review import (
    ConfirmMappingRequest,
    RejectMappingRequest,
    ReopenMappingRequest,
    ReviewerAuthenticity,
    ReviewerIdentity,
)
from app.change_intelligence.services.change_analysis import ChangeAnalysisService
from app.change_intelligence.services.code_change_analysis import CodeChangeAnalysisEngine
from app.change_intelligence.services.context_assembly import ChangeIntelligenceService
from app.change_intelligence.services.mapping_review import MappingReviewService
from app.change_intelligence.services.task_understanding import TaskUnderstandingService
from app.change_intelligence.storage.mapping_review_store import (
    create_in_memory_mapping_review_store,
)
from app.core.config import get_settings
from app.main import app

REVIEWER = ReviewerIdentity(
    reviewer_id="dev:reviewer:phase4",
    display_name="Phase 4 Reviewer",
    authenticity=ReviewerAuthenticity.DEVELOPMENT_TEST,
)


@pytest.fixture
def providers():
    return create_mock_providers()


@pytest.fixture
def store():
    return create_in_memory_mapping_review_store()


@pytest.fixture
def context_service(providers, store) -> ChangeIntelligenceService:
    return ChangeIntelligenceService(providers, mapping_review_store=store)


@pytest.fixture
def analysis_service(providers, context_service) -> ChangeAnalysisService:
    return ChangeAnalysisService(context_service, providers)


@pytest.mark.asyncio
async def test_task_understanding_preserves_explicit_fields(providers) -> None:
    task = await providers.project_task.get_task(PHASE4_RICH_TASK_ID)
    project = await providers.project_task.get_project(task.project_id)
    result = TaskUnderstandingService().understand_task(task, project=project, subtasks=[])
    assert result.task_id == PHASE4_RICH_TASK_ID
    assert result.title == task.title
    assert result.description == task.description
    assert result.acceptance_criteria
    assert all(item.kind.value == "explicit" for item in result.acceptance_criteria)
    assert result.dependency_task_ids == [SUBTASK_ID]
    assert result.assignee_employee_id == task.assignee_employee_id
    assert any(item.source_kind.value == "title" for item in result.requirements)
    assert result.completeness in {"complete", "partial"}


@pytest.mark.asyncio
async def test_task_understanding_reports_missing_and_does_not_invent(providers) -> None:
    task = await providers.project_task.get_task(PHASE4_INCOMPLETE_TASK_ID)
    result = TaskUnderstandingService().understand_task(task)
    assert result.description is None
    assert result.acceptance_criteria == []
    assert any(gap.code == "missing_description" for gap in result.missing_information)
    assert any(
        gap.code == "missing_acceptance_criteria" for gap in result.missing_information
    )
    assert any(gap.code == "title_only_specification" for gap in result.ambiguous_information)
    assert result.completeness == "insufficient"
    # No invented acceptance criteria statements.
    assert not any(
        item.source_kind.value == "acceptance_criterion" for item in result.requirements
    )


@pytest.mark.asyncio
async def test_task_understanding_includes_subtasks(providers) -> None:
    task = await providers.project_task.get_task(TASK_ID)
    subtasks = [
        item
        for item in await providers.project_task.list_tasks(task.project_id)
        if item.parent_task_id == task.task_id
    ]
    result = TaskUnderstandingService().understand_task(task, subtasks=subtasks)
    assert SUBTASK_ID in result.subtask_ids
    assert any(item.source_kind.value == "subtask" for item in result.requirements)


@pytest.mark.asyncio
async def test_in_scope_code_change_analysis(analysis_service: ChangeAnalysisService) -> None:
    response = await analysis_service.analyze_pull_request(REPOSITORY_ID, PHASE4_IN_SCOPE_PR)
    assert response.status in {AnalysisStatus.COMPLETE, AnalysisStatus.PARTIAL}
    assert response.analyses
    analysis = response.analyses[0]
    assert analysis.task_id == PHASE4_RICH_TASK_ID
    assert analysis.mapping is not None and analysis.mapping.usable
    assert analysis.file_analyses
    assert all(
        item.classification == ChangeClassification.IN_SCOPE for item in analysis.file_analyses
    )
    assert analysis.overall.overall_scope_classification == OverallScopeClassification.IN_SCOPE


@pytest.mark.asyncio
async def test_infrastructure_support_is_partial(
    analysis_service: ChangeAnalysisService,
) -> None:
    response = await analysis_service.analyze_pull_request(
        REPOSITORY_ID, PHASE4_INFRA_SUPPORT_PR
    )
    analysis = response.analyses[0]
    classes = {item.path: item.classification for item in analysis.file_analyses}
    assert (
        classes["api/app/change_intelligence/services/context_assembly.py"]
        == ChangeClassification.IN_SCOPE
    )
    assert classes[".github/workflows/ci.yml"] == ChangeClassification.PARTIALLY_IN_SCOPE
    assert analysis.overall.overall_scope_classification == (
        OverallScopeClassification.PARTIALLY_IN_SCOPE
    )


@pytest.mark.asyncio
async def test_unrelated_changes_are_out_of_scope(
    analysis_service: ChangeAnalysisService,
) -> None:
    response = await analysis_service.analyze_pull_request(REPOSITORY_ID, PHASE4_UNRELATED_PR)
    analysis = response.analyses[0]
    assert analysis.file_analyses[0].classification == ChangeClassification.OUT_OF_SCOPE
    assert analysis.overall.overall_scope_classification == (
        OverallScopeClassification.OUT_OF_SCOPE
    )


@pytest.mark.asyncio
async def test_mixed_changes(analysis_service: ChangeAnalysisService) -> None:
    response = await analysis_service.analyze_pull_request(REPOSITORY_ID, PHASE4_MIXED_PR)
    analysis = response.analyses[0]
    classes = {item.classification for item in analysis.file_analyses}
    assert ChangeClassification.IN_SCOPE in classes
    assert ChangeClassification.OUT_OF_SCOPE in classes
    assert analysis.overall.overall_scope_classification == (
        OverallScopeClassification.PARTIALLY_IN_SCOPE
    )


@pytest.mark.asyncio
async def test_missing_diff_is_uncertain(analysis_service: ChangeAnalysisService) -> None:
    response = await analysis_service.analyze_pull_request(
        REPOSITORY_ID, PHASE4_MISSING_DIFF_PR
    )
    analysis = response.analyses[0]
    file_analysis = analysis.file_analyses[0]
    assert file_analysis.diff_available is False
    assert file_analysis.classification == ChangeClassification.UNCERTAIN
    assert "missing_diff" in file_analysis.uncertainty_reasons


@pytest.mark.asyncio
async def test_incomplete_task_context_analysis(
    analysis_service: ChangeAnalysisService,
) -> None:
    response = await analysis_service.analyze_pull_request(
        REPOSITORY_ID, PHASE4_INCOMPLETE_TASK_PR
    )
    analysis = response.analyses[0]
    assert analysis.task_understanding is not None
    assert analysis.task_understanding.completeness == "insufficient"
    assert analysis.status == AnalysisStatus.INCOMPLETE_TASK_CONTEXT
    assert analysis.overall.overall_scope_classification in {
        OverallScopeClassification.INCOMPLETE,
        OverallScopeClassification.UNCERTAIN,
        OverallScopeClassification.OUT_OF_SCOPE,
    }


@pytest.mark.asyncio
async def test_multi_commit_and_contributors(
    analysis_service: ChangeAnalysisService,
) -> None:
    response = await analysis_service.analyze_pull_request(
        REPOSITORY_ID, PHASE4_MULTI_COMMIT_PR
    )
    analysis = response.analyses[0]
    assert analysis.change_summary.commit_count == 3
    assert len(analysis.change_summary.contributor_logins) >= 3


@pytest.mark.asyncio
async def test_shared_pr_evidence_for_multiple_tasks(
    context_service: ChangeIntelligenceService,
    providers,
) -> None:
    context = await context_service.get_context(REPOSITORY_ID, PHASE4_MULTI_TASK_PR)
    understanding_a = await ChangeAnalysisService(
        context_service, providers
    ).get_task_understanding(PHASE4_MULTI_A_TASK_ID)
    understanding_b = await ChangeAnalysisService(
        context_service, providers
    ).get_task_understanding(PHASE4_MULTI_B_TASK_ID)
    engine = CodeChangeAnalysisEngine()
    _, files_a, _ = engine.analyze(context=context, understanding=understanding_a)
    _, files_b, _ = engine.analyze(context=context, understanding=understanding_b)
    assert {item.path for item in files_a} == {item.path for item in context.changed_files}
    assert {item.path for item in files_b} == {item.path for item in context.changed_files}
    assert any(
        item.path.endswith("middleware.py") and item.classification == ChangeClassification.IN_SCOPE
        for item in files_a
    )
    assert any(
        item.path.endswith("login.css") and item.classification == ChangeClassification.IN_SCOPE
        for item in files_b
    )


@pytest.mark.asyncio
async def test_analysis_reproducible_for_identical_input(
    analysis_service: ChangeAnalysisService,
) -> None:
    first = await analysis_service.analyze_pull_request(REPOSITORY_ID, PHASE4_IN_SCOPE_PR)
    second = await analysis_service.analyze_pull_request(REPOSITORY_ID, PHASE4_IN_SCOPE_PR)
    assert first.analyses[0].file_analyses == second.analyses[0].file_analyses
    assert first.analyses[0].overall.summary == second.analyses[0].overall.summary


@pytest.mark.asyncio
async def test_ambiguous_mapping_is_not_guessed(
    analysis_service: ChangeAnalysisService,
) -> None:
    response = await analysis_service.analyze_pull_request(
        REPOSITORY_ID, AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER
    )
    assert response.status == AnalysisStatus.UNRESOLVED_MAPPING
    assert response.analyses[0].status == AnalysisStatus.UNRESOLVED_MAPPING
    assert response.analyses[0].task_id is None
    assert response.analyses[0].file_analyses == []


@pytest.mark.asyncio
async def test_rejected_mapping_is_not_used(
    providers, store, context_service, analysis_service
) -> None:
    review = MappingReviewService(providers, store)
    await review.refresh_from_sources()
    mapping_id = f"pr_task:{REPOSITORY_ID}:{AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER}"
    await review.reject(
        mapping_id,
        RejectMappingRequest(reviewer=REVIEWER, rationale="Reject ambiguous association."),
    )
    response = await analysis_service.analyze_pull_request(
        REPOSITORY_ID, AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER
    )
    assert response.status == AnalysisStatus.UNRESOLVED_MAPPING
    assert any(
        item.effective_availability.value == "unavailable_rejected"
        for item in response.unresolved_mappings
    )


@pytest.mark.asyncio
async def test_confirmed_mapping_is_usable(
    providers, store, analysis_service
) -> None:
    review = MappingReviewService(providers, store)
    await review.refresh_from_sources()
    mapping_id = f"pr_task:{REPOSITORY_ID}:{AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER}"
    await review.confirm(
        mapping_id,
        ConfirmMappingRequest(
            reviewer=REVIEWER,
            candidate_id=f"task:{TASK_ID}",
            rationale="Confirm primary task for analysis.",
        ),
    )
    response = await analysis_service.analyze_pull_request(
        REPOSITORY_ID, AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER
    )
    assert response.analyses
    assert response.analyses[0].task_id == TASK_ID
    assert response.analyses[0].mapping is not None
    assert response.analyses[0].mapping.usable is True


@pytest.mark.asyncio
async def test_reopened_mapping_not_treated_as_confirmed(
    providers, store, analysis_service
) -> None:
    review = MappingReviewService(providers, store)
    await review.refresh_from_sources()
    mapping_id = f"pr_task:{REPOSITORY_ID}:{AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER}"
    await review.confirm(
        mapping_id,
        ConfirmMappingRequest(
            reviewer=REVIEWER,
            candidate_id=f"task:{TASK_ID}",
            rationale="Confirm then reopen.",
        ),
    )
    await review.reopen(
        mapping_id,
        ReopenMappingRequest(
            reviewer=REVIEWER,
            rationale="Need another look.",
            reopen_reason="Still ambiguous.",
        ),
    )
    response = await analysis_service.analyze_pull_request(
        REPOSITORY_ID, AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER
    )
    assert response.status == AnalysisStatus.UNRESOLVED_MAPPING


@pytest.mark.asyncio
async def test_stale_mapping_is_not_used(providers, store, analysis_service) -> None:
    review = MappingReviewService(providers, store)
    await review.refresh_from_sources()
    mapping_id = f"pr_task:{REPOSITORY_ID}:{AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER}"
    await review.confirm(
        mapping_id,
        ConfirmMappingRequest(
            reviewer=REVIEWER,
            candidate_id=f"task:{TASK_ID}",
            rationale="Confirm before staleness.",
        ),
    )
    record = store.get(mapping_id)
    assert record is not None
    stale_item = record.item.model_copy(update={"source_changed_since_review": True})
    store.upsert(
        record.__class__(
            item=stale_item,
            history=list(record.history),
            current_override=record.current_override,
        )
    )
    response = await analysis_service.analyze_pull_request(
        REPOSITORY_ID, AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER
    )
    assert response.status == AnalysisStatus.UNRESOLVED_MAPPING
    assert any(
        item.effective_availability.value == "unavailable_stale_review"
        for item in response.unresolved_mappings
    )


@pytest.mark.asyncio
async def test_missing_pr_returns_not_found(analysis_service: ChangeAnalysisService) -> None:
    with pytest.raises(Exception) as exc:
        await analysis_service.analyze_pull_request(REPOSITORY_ID, 404)
    assert "ci_context_not_found" in str(exc.value.code)


@pytest.mark.asyncio
async def test_requirements_not_demonstrably_covered(
    analysis_service: ChangeAnalysisService,
) -> None:
    response = await analysis_service.analyze_pull_request(REPOSITORY_ID, PHASE4_UNRELATED_PR)
    analysis = response.analyses[0]
    assert analysis.overall.requirements_not_demonstrably_covered


def test_phase4_api_endpoints(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CI_MAPPING_STORE_BACKEND", "memory")
    monkeypatch.delenv("CI_DATABASE_URL", raising=False)
    get_settings.cache_clear()
    store = reset_mapping_review_store_for_tests()
    app.dependency_overrides[get_change_intelligence_providers] = create_mock_providers
    app.dependency_overrides[get_mapping_review_store] = lambda: store
    try:
        client = TestClient(app)
        understanding = client.get(
            f"/api/v1/change-intelligence/tasks/{PHASE4_RICH_TASK_ID}/understanding"
        )
        assert understanding.status_code == 200
        body = understanding.json()
        assert body["task_id"] == PHASE4_RICH_TASK_ID
        assert body["acceptance_criteria"]

        missing = client.get(
            "/api/v1/change-intelligence/tasks/team2:task:does-not-exist/understanding"
        )
        assert missing.status_code == 404
        assert missing.json()["code"] == "ci_task_not_found"

        analysis = client.get(
            "/api/v1/change-intelligence/contexts/"
            f"{REPOSITORY_ID}/pull-requests/{PHASE4_IN_SCOPE_PR}/analyses/code-change"
        )
        assert analysis.status_code == 200
        payload = analysis.json()
        assert payload["analyses"]
        assert payload["analyses"][0]["task_id"] == PHASE4_RICH_TASK_ID
        assert payload["analyses"][0]["file_analyses"]

        unresolved = client.get(
            "/api/v1/change-intelligence/contexts/"
            f"{REPOSITORY_ID}/pull-requests/"
            f"{AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER}/analyses/code-change"
        )
        assert unresolved.status_code == 200
        assert unresolved.json()["status"] == "unresolved_mapping"

        health = client.get("/api/v1/change-intelligence/health")
        assert health.json()["phase"] == "4.0"
        assert health.json()["analysis"] == "deterministic_task_and_code_change"
    finally:
        app.dependency_overrides.clear()
        reset_mapping_review_store_for_tests()
        get_settings.cache_clear()
