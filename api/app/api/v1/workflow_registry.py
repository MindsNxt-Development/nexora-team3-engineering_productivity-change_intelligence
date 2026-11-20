"""DORA Discovery Phase 3 — deployment workflow registry API."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.dependencies import workflow_registry_service
from app.schemas.workflow_registry import (
    WorkflowRegistryEntry,
    WorkflowRegistryListResponse,
    WorkflowRegistryStatus,
    WorkflowRegistryUpdateRequest,
)
from app.services.workflow_registry_service import WorkflowRegistryService

router = APIRouter(prefix="/deployment-workflows", tags=["deployment-workflows"])


@router.get("", response_model=WorkflowRegistryListResponse)
async def list_deployment_workflows(
    organisation: str | None = Query(default=None),
    repository: str | None = Query(default=None),
    status: WorkflowRegistryStatus | None = Query(default=None),
    refresh: bool = Query(
        default=False,
        description="When true, run Phase 2 discovery and sync pending candidates.",
    ),
    service: WorkflowRegistryService = Depends(workflow_registry_service),
) -> WorkflowRegistryListResponse:
    """List registry entries (ICP seeds + discovered). Does not enable DORA."""
    if refresh:
        result = await service.refresh_from_discovery(
            organisation=organisation,
            repository=repository,
        )
        if status:
            filtered = [item for item in result.entries if item.status == status]
            return result.model_copy(
                update={
                    "entries": filtered,
                    "verified_count": sum(1 for i in filtered if i.status == "verified"),
                    "pending_count": sum(1 for i in filtered if i.status == "pending"),
                    "rejected_count": sum(1 for i in filtered if i.status == "rejected"),
                    "stale_count": sum(1 for i in filtered if i.stale),
                    "icp_seed_count": sum(1 for i in filtered if i.source == "icp_seed"),
                }
            )
        return result
    return service.get_registry_snapshot(
        organisation=organisation,
        repository=repository,
        status=status,
    )


@router.post("/refresh", response_model=WorkflowRegistryListResponse)
async def refresh_deployment_workflows(
    organisation: str | None = Query(default=None),
    repository: str | None = Query(default=None),
    service: WorkflowRegistryService = Depends(workflow_registry_service),
) -> WorkflowRegistryListResponse:
    """Run discovery across the catalogue and sync the registry."""
    return await service.refresh_from_discovery(
        organisation=organisation,
        repository=repository,
    )


@router.get("/{entry_id}", response_model=WorkflowRegistryEntry)
async def get_deployment_workflow(
    entry_id: str,
    service: WorkflowRegistryService = Depends(workflow_registry_service),
) -> WorkflowRegistryEntry:
    return service.get_entry(entry_id)


@router.patch("/{entry_id}", response_model=WorkflowRegistryEntry)
async def update_deployment_workflow(
    entry_id: str,
    payload: WorkflowRegistryUpdateRequest,
    service: WorkflowRegistryService = Depends(workflow_registry_service),
) -> WorkflowRegistryEntry:
    return service.update_entry(entry_id, payload)


@router.post("/{entry_id}/confirm", response_model=WorkflowRegistryEntry)
async def confirm_deployment_workflow(
    entry_id: str,
    service: WorkflowRegistryService = Depends(workflow_registry_service),
) -> WorkflowRegistryEntry:
    return service.confirm_entry(entry_id)


@router.post("/{entry_id}/reject", response_model=WorkflowRegistryEntry)
async def reject_deployment_workflow(
    entry_id: str,
    reason: str | None = Query(default=None),
    service: WorkflowRegistryService = Depends(workflow_registry_service),
) -> WorkflowRegistryEntry:
    return service.reject_entry(entry_id, reason=reason)
