"""Change Intelligence HTTP routes (Phases 1–4)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.change_intelligence.api.dependencies import (
    get_change_intelligence_service,
    get_code_change_analysis_service,
    get_mapping_review_service,
    get_task_understanding_service,
)
from app.change_intelligence.core.errors import (
    ChangeIntelligenceNotFoundError,
    as_provider_unavailable,
)
from app.change_intelligence.providers.errors import ProviderError
from app.change_intelligence.schemas.analysis import (
    CodeChangeAnalysisResponse,
    TaskUnderstandingResult,
)
from app.change_intelligence.schemas.context import (
    AnalysisContext,
    EmployeeContext,
    OrganizationContext,
    ProjectContext,
    PullRequestContext,
    RepositoryContext,
    TaskContext,
)
from app.change_intelligence.schemas.poc_dashboard import PocDashboardResponse
from app.change_intelligence.services.poc_dashboard import get_poc_dashboard
from app.change_intelligence.schemas.mapping_review import (
    ConfirmMappingRequest,
    CorrectMappingRequest,
    MappingDecisionHistoryResponse,
    MappingRelationshipType,
    MappingReviewDetailResponse,
    MappingReviewListResponse,
    MappingReviewStatus,
    RejectMappingRequest,
    ReopenMappingRequest,
)
from app.change_intelligence.services.change_analysis import ChangeAnalysisService
from app.change_intelligence.services.context_assembly import (
    ChangeIntelligenceService,
    ContextNotFoundError,
)
from app.change_intelligence.services.mapping_review import MappingReviewService

router = APIRouter(prefix="/change-intelligence", tags=["change-intelligence"])


@router.get("/health")
async def health() -> dict[str, object]:
    from app.core.config import get_settings

    settings = get_settings()
    backend = settings.resolved_ci_mapping_store_backend
    return {
        "status": "ok",
        "module": "change-intelligence",
        "phase": "4.0",
        "persistence": "postgresql" if backend == "postgresql" else "in_memory_dev",
        "durable_persistence": "enabled" if backend == "postgresql" else "disabled",
        "mapping_store_backend": backend,
        "analysis": "deterministic_task_and_code_change",
        "mapping_review": "enabled",
        "mapping_projection": "enabled",
        "reviewer_auth": "development_test_only",
    }


@router.get("/status")
async def status() -> dict[str, object]:
    return await health()


@router.get("/organizations", response_model=list[OrganizationContext])
async def list_organizations(
    service: ChangeIntelligenceService = Depends(get_change_intelligence_service),
) -> list[OrganizationContext]:
    return await _provider_call(service.list_organizations())


@router.get("/organizations/{organization_id}", response_model=OrganizationContext)
async def get_organization(
    organization_id: str,
    service: ChangeIntelligenceService = Depends(get_change_intelligence_service),
) -> OrganizationContext:
    organization = await _provider_call(service.get_organization(organization_id))
    if organization is None:
        raise ChangeIntelligenceNotFoundError(
            "ci_organization_not_found", "Organization was not found."
        )
    return organization


@router.get("/employees", response_model=list[EmployeeContext])
async def list_employees(
    organization_id: str | None = None,
    service: ChangeIntelligenceService = Depends(get_change_intelligence_service),
) -> list[EmployeeContext]:
    return await _provider_call(service.list_employees(organization_id))


@router.get("/projects", response_model=list[ProjectContext])
async def list_projects(
    organization_id: str | None = None,
    service: ChangeIntelligenceService = Depends(get_change_intelligence_service),
) -> list[ProjectContext]:
    return await _provider_call(service.list_projects(organization_id))


@router.get("/tasks", response_model=list[TaskContext])
async def list_tasks(
    project_id: str | None = None,
    service: ChangeIntelligenceService = Depends(get_change_intelligence_service),
) -> list[TaskContext]:
    return await _provider_call(service.list_tasks(project_id))


@router.get("/repositories", response_model=list[RepositoryContext])
async def list_repositories(
    service: ChangeIntelligenceService = Depends(get_change_intelligence_service),
) -> list[RepositoryContext]:
    return await _provider_call(service.list_repositories())


@router.get("/pull-requests", response_model=list[PullRequestContext])
async def list_pull_requests(
    repository_id: str | None = None,
    service: ChangeIntelligenceService = Depends(get_change_intelligence_service),
) -> list[PullRequestContext]:
    return await _provider_call(service.list_pull_requests(repository_id))


@router.get(
    "/contexts/{repository_id}/pull-requests/{pull_request_number}",
    response_model=AnalysisContext,
)
async def get_context(
    repository_id: str,
    pull_request_number: int,
    service: ChangeIntelligenceService = Depends(get_change_intelligence_service),
) -> AnalysisContext:
    try:
        return await service.get_context(repository_id, pull_request_number)
    except ContextNotFoundError as exc:
        raise ChangeIntelligenceNotFoundError("ci_context_not_found", str(exc)) from exc
    except ProviderError as exc:
        raise as_provider_unavailable(exc) from exc


@router.get(
    "/tasks/{task_id}/understanding",
    response_model=TaskUnderstandingResult,
)
async def get_task_understanding(
    task_id: str,
    service: ChangeAnalysisService = Depends(get_task_understanding_service),
) -> TaskUnderstandingResult:
    try:
        return await service.get_task_understanding(task_id)
    except ProviderError as exc:
        raise as_provider_unavailable(exc) from exc


@router.get(
    "/contexts/{repository_id}/pull-requests/{pull_request_number}/analyses/code-change",
    response_model=CodeChangeAnalysisResponse,
)
async def get_code_change_analysis(
    repository_id: str,
    pull_request_number: int,
    task_id: str | None = Query(default=None),
    service: ChangeAnalysisService = Depends(get_code_change_analysis_service),
) -> CodeChangeAnalysisResponse:
    try:
        return await service.analyze_pull_request(
            repository_id,
            pull_request_number,
            task_id=task_id,
        )
    except ProviderError as exc:
        raise as_provider_unavailable(exc) from exc


@router.get("/mapping-reviews", response_model=MappingReviewListResponse)
async def list_mapping_reviews(
    status: MappingReviewStatus | None = Query(default=None),
    relationship_type: MappingRelationshipType | None = Query(default=None),
    include_automatic: bool = Query(default=False),
    service: MappingReviewService = Depends(get_mapping_review_service),
) -> MappingReviewListResponse:
    try:
        return await service.list_unresolved(
            status=status,
            relationship_type=relationship_type,
            include_automatic=include_automatic,
        )
    except ProviderError as exc:
        raise as_provider_unavailable(exc) from exc


@router.get(
    "/mapping-reviews/{mapping_id}",
    response_model=MappingReviewDetailResponse,
)
async def get_mapping_review(
    mapping_id: str,
    service: MappingReviewService = Depends(get_mapping_review_service),
) -> MappingReviewDetailResponse:
    try:
        return await service.get_mapping(mapping_id)
    except ProviderError as exc:
        raise as_provider_unavailable(exc) from exc


@router.get(
    "/mapping-reviews/{mapping_id}/history",
    response_model=MappingDecisionHistoryResponse,
)
async def get_mapping_review_history(
    mapping_id: str,
    service: MappingReviewService = Depends(get_mapping_review_service),
) -> MappingDecisionHistoryResponse:
    return await service.get_history(mapping_id)


@router.post(
    "/mapping-reviews/{mapping_id}/confirm",
    response_model=MappingReviewDetailResponse,
)
async def confirm_mapping_review(
    mapping_id: str,
    request: ConfirmMappingRequest,
    service: MappingReviewService = Depends(get_mapping_review_service),
) -> MappingReviewDetailResponse:
    try:
        return await service.confirm(mapping_id, request)
    except ProviderError as exc:
        raise as_provider_unavailable(exc) from exc


@router.post(
    "/mapping-reviews/{mapping_id}/reject",
    response_model=MappingReviewDetailResponse,
)
async def reject_mapping_review(
    mapping_id: str,
    request: RejectMappingRequest,
    service: MappingReviewService = Depends(get_mapping_review_service),
) -> MappingReviewDetailResponse:
    try:
        return await service.reject(mapping_id, request)
    except ProviderError as exc:
        raise as_provider_unavailable(exc) from exc


@router.post(
    "/mapping-reviews/{mapping_id}/correct",
    response_model=MappingReviewDetailResponse,
)
async def correct_mapping_review(
    mapping_id: str,
    request: CorrectMappingRequest,
    service: MappingReviewService = Depends(get_mapping_review_service),
) -> MappingReviewDetailResponse:
    try:
        return await service.correct(mapping_id, request)
    except ProviderError as exc:
        raise as_provider_unavailable(exc) from exc


@router.post(
    "/mapping-reviews/{mapping_id}/reopen",
    response_model=MappingReviewDetailResponse,
)
async def reopen_mapping_review(
    mapping_id: str,
    request: ReopenMappingRequest,
    service: MappingReviewService = Depends(get_mapping_review_service),
) -> MappingReviewDetailResponse:
    try:
        return await service.reopen(mapping_id, request)
    except ProviderError as exc:
        raise as_provider_unavailable(exc) from exc


@router.get("/poc/dashboard", response_model=PocDashboardResponse)
async def get_change_intelligence_poc_dashboard(
    refresh: bool = Query(default=False),
) -> PocDashboardResponse:
    """POC screen payload. Copies checkout-fixture output from Modules 1–12."""
    return await get_poc_dashboard(refresh=refresh)


async def _provider_call(awaitable):
    try:
        return await awaitable
    except ProviderError as exc:
        raise as_provider_unavailable(exc) from exc
