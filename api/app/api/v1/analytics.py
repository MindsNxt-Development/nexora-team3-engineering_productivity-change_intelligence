"""Module 2 PR workflow analytics and Module 3 deployment / metrics endpoints."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query

from app.dependencies import (
    analytics_service,
    deployment_service,
    engineering_metrics_service,
    organisation_metrics_service,
    unified_engineering_metrics_service,
    unified_pr_analytics_service,
)
from app.schemas.analytics import (
    PrWorkflowAnalyticsResponse,
    UnifiedPrWorkflowAnalyticsResponse,
)
from app.schemas.deployments import DeploymentHistoryResponse
from app.schemas.engineering_metrics import EngineeringMetricsResponse
from app.schemas.organisation_metrics import (
    OrganisationDeploymentHistoryResponse,
    OrganisationEngineeringMetricsResponse,
)
from app.schemas.unified_engineering_metrics import UnifiedEngineeringMetricsResponse
from app.services.analytics_service import AnalyticsService
from app.services.deployment_service import DeploymentService
from app.services.engineering_metrics_service import EngineeringMetricsService
from app.services.organisation_metrics_service import OrganisationMetricsService
from app.services.unified_engineering_metrics_service import (
    UnifiedEngineeringMetricsService,
)
from app.services.unified_pr_analytics_service import UnifiedPrAnalyticsService

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get(
    "/unified/pr-workflow",
    response_model=UnifiedPrWorkflowAnalyticsResponse,
)
async def get_unified_pr_workflow_analytics(
    from_: str | None = Query(
        default=None,
        alias="from",
        description="Range start (UTC ISO-8601 or YYYY-MM-DD). Inclusive.",
    ),
    to: str | None = Query(
        default=None,
        description="Range end (UTC ISO-8601 or YYYY-MM-DD). Exclusive.",
    ),
    organisation: str | None = Query(
        default=None,
        description="Optional organisation login filter from the unified catalogue.",
    ),
    repository: str | None = Query(
        default=None,
        description="Optional repository full_name or name filter.",
    ),
    service: UnifiedPrAnalyticsService = Depends(unified_pr_analytics_service),
) -> UnifiedPrWorkflowAnalyticsResponse:
    """Combined PR workflow analytics across catalogue repositories (all by default)."""
    return await service.get_unified_pr_workflow_analytics(
        from_raw=from_,
        to_raw=to,
        organisation=organisation,
        repository=repository,
    )


@router.get(
    "/unified/engineering-metrics",
    response_model=UnifiedEngineeringMetricsResponse,
)
async def get_unified_engineering_metrics(
    from_: str | None = Query(
        default=None,
        alias="from",
        description="Range start (UTC ISO-8601 or YYYY-MM-DD). Inclusive.",
    ),
    to: str | None = Query(
        default=None,
        description="Range end (UTC ISO-8601 or YYYY-MM-DD). Exclusive.",
    ),
    organisation: str | None = Query(
        default=None,
        description="Optional organisation login filter from the unified catalogue.",
    ),
    repository: str | None = Query(
        default=None,
        description="Optional repository full_name or name filter.",
    ),
    service: UnifiedEngineeringMetricsService = Depends(
        unified_engineering_metrics_service
    ),
) -> UnifiedEngineeringMetricsResponse:
    """Combined Engineering Metrics across catalogue repositories (all by default)."""
    return await service.get_unified_engineering_metrics(
        from_raw=from_,
        to_raw=to,
        organisation=organisation,
        repository=repository,
    )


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


@router.get(
    "/repositories/{owner}/{repo}/deployments",
    response_model=DeploymentHistoryResponse,
)
async def get_deployment_history(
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
    environment: Literal["development", "production"] | None = Query(
        default=None,
        description="Optional environment filter.",
    ),
    component: Literal["frontend", "backend"] | None = Query(
        default=None,
        description="Optional component filter.",
    ),
    status: Literal[
        "success",
        "failure",
        "cancelled",
        "timed_out",
        "neutral",
        "in_progress",
        "queued",
        "unknown",
    ]
    | None = Query(
        default=None,
        description="Optional normalized deployment status filter.",
    ),
    page: int = Query(1, ge=1),
    per_page: int = Query(30, ge=1, le=100),
    service: DeploymentService = Depends(deployment_service),
) -> DeploymentHistoryResponse:
    return await service.get_deployment_history(
        owner,
        repo,
        from_raw=from_,
        to_raw=to,
        environment=environment,
        component=component,
        status=status,
        page=page,
        per_page=per_page,
    )


@router.get(
    "/repositories/{owner}/{repo}/engineering-metrics",
    response_model=EngineeringMetricsResponse,
)
async def get_engineering_metrics(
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
    service: EngineeringMetricsService = Depends(engineering_metrics_service),
) -> EngineeringMetricsResponse:
    return await service.get_engineering_metrics(
        owner,
        repo,
        from_raw=from_,
        to_raw=to,
    )


@router.get(
    "/organisation/engineering-metrics",
    response_model=OrganisationEngineeringMetricsResponse,
)
async def get_organisation_engineering_metrics(
    from_: str | None = Query(
        default=None,
        alias="from",
        description="Range start (UTC ISO-8601 or YYYY-MM-DD). Inclusive.",
    ),
    to: str | None = Query(
        default=None,
        description="Range end (UTC ISO-8601 or YYYY-MM-DD). Exclusive.",
    ),
    service: OrganisationMetricsService = Depends(organisation_metrics_service),
) -> OrganisationEngineeringMetricsResponse:
    """Organisation-wide Engineering Metrics using the connected GitHub organisation."""
    return await service.get_organisation_engineering_metrics(
        from_raw=from_,
        to_raw=to,
    )


@router.get(
    "/organisation/deployments",
    response_model=OrganisationDeploymentHistoryResponse,
)
async def get_organisation_deployment_history(
    from_: str | None = Query(
        default=None,
        alias="from",
        description="Range start (UTC ISO-8601 or YYYY-MM-DD). Inclusive.",
    ),
    to: str | None = Query(
        default=None,
        description="Range end (UTC ISO-8601 or YYYY-MM-DD). Exclusive.",
    ),
    environment: Literal["development", "production"] | None = Query(
        default=None,
        description="Optional environment filter.",
    ),
    component: Literal["frontend", "backend"] | None = Query(
        default=None,
        description="Optional component filter.",
    ),
    page: int = Query(1, ge=1),
    per_page: int = Query(30, ge=1, le=100),
    service: OrganisationMetricsService = Depends(organisation_metrics_service),
) -> OrganisationDeploymentHistoryResponse:
    """Merged deployment history across configured organisation repositories."""
    return await service.get_organisation_deployment_history(
        from_raw=from_,
        to_raw=to,
        environment=environment,
        component=component,
        page=page,
        per_page=per_page,
    )
