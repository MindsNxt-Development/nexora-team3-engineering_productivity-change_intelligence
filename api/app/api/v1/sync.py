"""Phase 4/5/6 — manual synchronisation endpoints.

Never triggered by dashboard page loads or analytics refresh.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.dependencies import (
    lead_time_commit_sync_service,
    pr_graph_sync_service,
    workflow_run_sync_service,
)
from app.schemas.sync import (
    LeadTimeCommitSyncResponse,
    PullRequestGraphSyncResponse,
    SyncMode,
    WorkflowRunSyncResponse,
)
from app.services.lead_time_commit_sync_service import LeadTimeCommitSyncService
from app.services.pr_graph_sync_service import PullRequestGraphSyncService
from app.services.workflow_run_sync_service import WorkflowRunSyncService

router = APIRouter(prefix="/sync", tags=["sync"])


@router.post(
    "/workflow-runs",
    response_model=WorkflowRunSyncResponse,
    summary="Manually synchronise GitHub Actions workflow runs into SQLite",
)
async def sync_workflow_runs(
    mode: SyncMode = Query(
        default="auto",
        description="auto uses initial history when no watermark exists, else incremental.",
    ),
    organisation: str | None = Query(default=None),
    repository: str | None = Query(default=None),
    service: WorkflowRunSyncService = Depends(workflow_run_sync_service),
) -> WorkflowRunSyncResponse:
    """Persist DORA-eligible workflow runs. Does not change live analytics sources."""
    return await service.sync_workflow_runs(
        mode=mode,
        organisation=organisation,
        repository=repository,
    )


@router.post(
    "/pull-requests",
    response_model=PullRequestGraphSyncResponse,
    summary="Manually synchronise pull request graph into SQLite",
)
async def sync_pull_requests(
    mode: SyncMode = Query(
        default="auto",
        description="auto uses initial 180-day history when no watermark exists, else incremental.",
    ),
    organisation: str | None = Query(default=None),
    repository: str | None = Query(default=None),
    service: PullRequestGraphSyncService = Depends(pr_graph_sync_service),
) -> PullRequestGraphSyncResponse:
    """Persist PRs, reviews, files, and filtered timeline events. Analytics stay live."""
    return await service.sync_pull_request_graph(
        mode=mode,
        organisation=organisation,
        repository=repository,
    )


@router.post(
    "/lead-time-commits",
    response_model=LeadTimeCommitSyncResponse,
    summary="Manually synchronise lead-time commit snapshots into SQLite",
)
async def sync_lead_time_commits(
    mode: SyncMode = Query(
        default="auto",
        description="auto uses initial 180-day history when no watermark exists, else incremental.",
    ),
    organisation: str | None = Query(default=None),
    repository: str | None = Query(default=None),
    service: LeadTimeCommitSyncService = Depends(lead_time_commit_sync_service),
) -> LeadTimeCommitSyncResponse:
    """Persist compare-derived commits and optional commit→PR links. Analytics stay live."""
    return await service.sync_lead_time_commits(
        mode=mode,
        organisation=organisation,
        repository=repository,
    )
