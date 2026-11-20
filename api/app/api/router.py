"""Aggregate Module 1–2 API routers under /api/v1."""

from fastapi import APIRouter

from app.api.v1 import analytics, health, integrations, repositories, sync, workflow_registry

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(integrations.router)
api_router.include_router(repositories.router)
api_router.include_router(analytics.router)
api_router.include_router(workflow_registry.router)
api_router.include_router(sync.router)
