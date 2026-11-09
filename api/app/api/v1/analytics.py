"""Module 2 Phase 1 — live PR workflow analytics endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.dependencies import analytics_service
from app.schemas.analytics import PrWorkflowAnalyticsResponse
from app.services.analytics_service import AnalyticsService

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get(
    "/repositories/{owner}/{repo}/pr-workflow",
    response_model=PrWorkflowAnalyticsResponse,
)
async def get_pr_workflow_analytics(
    owner: str,
    repo: str,
    from_: str | None = Query(
        default=None,
        alias="from",
        description="Range start (UTC ISO-8601 or YYYY-MM-DD). Inclusive.",
    ),
    to: str | None = Query(
        default=None,
        description="Range end (UTC ISO-8601 or YYYY-MM-DD). Exclusive.",
    ),
    service: AnalyticsService = Depends(analytics_service),
) -> PrWorkflowAnalyticsResponse:
    return await service.get_pr_workflow_analytics(
        owner,
        repo,
        from_raw=from_,
        to_raw=to,
    )
