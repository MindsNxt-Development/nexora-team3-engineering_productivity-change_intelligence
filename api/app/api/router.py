"""Aggregate Module 1–2 API routers under /api/v1."""

from fastapi import APIRouter

from app.api.v1 import analytics, health, integrations, repositories

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(integrations.router)
api_router.include_router(repositories.router)
api_router.include_router(analytics.router)
