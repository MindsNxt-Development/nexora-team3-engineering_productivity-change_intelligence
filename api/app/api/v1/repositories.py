"""Repository discovery endpoints (Module 1 – Phases 2–4).

Phase 2: repositories
Phase 3: branches / commits
Phase 4: pull requests / files / reviews

GitHub remains the source of truth. Responses are never persisted.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.dependencies import repository_service, unified_catalogue_service
from app.schemas.common import PaginatedResponse
from app.schemas.repository import (
    BranchSummary,
    ChangedFileSummary,
    CommitSummary,
    PullRequestDetail,
    PullRequestSummary,
    RepositoryDetail,
    RepositorySummary,
    ReviewSummary,
    UnifiedRepositoryCatalogue,
)
from app.services.repository_service import RepositoryService
from app.services.unified_catalogue_service import UnifiedCatalogueService

router = APIRouter(prefix="/repositories", tags=["repositories"])


@router.get("", response_model=PaginatedResponse[RepositorySummary])
async def list_repositories(
    page: int = Query(1, ge=1),
    per_page: int = Query(30, ge=1, le=100),
    type: str = Query(
        "all",
        pattern="^(all|public|private|forks|sources|member)$",
        description="GitHub repository type filter",
    ),
    sort: str = Query(
        "updated",
        pattern="^(created|updated|pushed|full_name)$",
    ),
    direction: str = Query("desc", pattern="^(asc|desc)$"),
    service: RepositoryService = Depends(repository_service),
) -> PaginatedResponse[RepositorySummary]:
    """List repositories for the primary connected organisation (Module 1)."""
    return await service.list_repositories(
        page=page,
        per_page=per_page,
        type=type,
        sort=sort,
        direction=direction,
    )


@router.get("/catalogue", response_model=UnifiedRepositoryCatalogue)
async def get_unified_repository_catalogue(
    service: UnifiedCatalogueService = Depends(unified_catalogue_service),
) -> UnifiedRepositoryCatalogue:
    """Live unified repository catalogue across all connected PATs."""
    return await service.get_catalogue()


@router.post("/catalogue/refresh", response_model=UnifiedRepositoryCatalogue)
async def refresh_unified_repository_catalogue(
    service: UnifiedCatalogueService = Depends(unified_catalogue_service),
) -> UnifiedRepositoryCatalogue:
    """Re-run live discovery across all connected PATs (no persistence)."""
    return await service.get_catalogue()


@router.get("/{owner}/{repo}", response_model=RepositoryDetail)
async def get_repository(
    owner: str,
    repo: str,
    service: RepositoryService = Depends(repository_service),
) -> RepositoryDetail:
    return await service.get_repository(owner, repo)


@router.get("/{owner}/{repo}/branches", response_model=PaginatedResponse[BranchSummary])
async def list_branches(
    owner: str,
    repo: str,
    page: int = Query(1, ge=1),
    per_page: int = Query(30, ge=1, le=100),
    service: RepositoryService = Depends(repository_service),
) -> PaginatedResponse[BranchSummary]:
    return await service.list_branches(owner, repo, page=page, per_page=per_page)


@router.get("/{owner}/{repo}/commits", response_model=PaginatedResponse[CommitSummary])
async def list_commits(
    owner: str,
    repo: str,
    page: int = Query(1, ge=1),
    per_page: int = Query(30, ge=1, le=100),
    sha: str = Query(..., min_length=1, description="Branch name or commit SHA"),
    service: RepositoryService = Depends(repository_service),
) -> PaginatedResponse[CommitSummary]:
    return await service.list_commits(
        owner, repo, page=page, per_page=per_page, sha=sha
    )


@router.get(
    "/{owner}/{repo}/pull-requests",
    response_model=PaginatedResponse[PullRequestSummary],
)
async def list_pull_requests(
    owner: str,
    repo: str,
    page: int = Query(1, ge=1),
    per_page: int = Query(30, ge=1, le=100),
    state: str = Query("open", pattern="^(open|closed|all)$"),
    sort: str = Query(
        "updated",
        pattern="^(created|updated|popularity|long-running)$",
    ),
    direction: str = Query("desc", pattern="^(asc|desc)$"),
    service: RepositoryService = Depends(repository_service),
) -> PaginatedResponse[PullRequestSummary]:
    return await service.list_pull_requests(
        owner,
        repo,
        page=page,
        per_page=per_page,
        state=state,
        sort=sort,
        direction=direction,
    )


@router.get(
    "/{owner}/{repo}/pull-requests/{number}",
    response_model=PullRequestDetail,
)
async def get_pull_request(
    owner: str,
    repo: str,
    number: int,
    service: RepositoryService = Depends(repository_service),
) -> PullRequestDetail:
    return await service.get_pull_request(owner, repo, number)


@router.get(
    "/{owner}/{repo}/pull-requests/{number}/files",
    response_model=PaginatedResponse[ChangedFileSummary],
)
async def list_pull_request_files(
    owner: str,
    repo: str,
    number: int,
    page: int = Query(1, ge=1),
    per_page: int = Query(30, ge=1, le=100),
    service: RepositoryService = Depends(repository_service),
) -> PaginatedResponse[ChangedFileSummary]:
    return await service.list_pull_request_files(
        owner, repo, number, page=page, per_page=per_page
    )


@router.get(
    "/{owner}/{repo}/pull-requests/{number}/reviews",
    response_model=PaginatedResponse[ReviewSummary],
)
async def list_reviews(
    owner: str,
    repo: str,
    number: int,
    page: int = Query(1, ge=1),
    per_page: int = Query(30, ge=1, le=100),
    service: RepositoryService = Depends(repository_service),
) -> PaginatedResponse[ReviewSummary]:
    return await service.list_reviews(
        owner, repo, number, page=page, per_page=per_page
    )
