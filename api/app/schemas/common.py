"""Shared response shapes used across Module 1 endpoints."""

from __future__ import annotations

from typing import Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class ErrorResponse(BaseModel):
    code: str
    message: str


class PaginatedResponse(BaseModel, Generic[T]):
    """Generic pagination envelope for GitHub-backed list endpoints."""

    items: list[T]
    page: int = Field(ge=1)
    per_page: int = Field(ge=1, le=100)
    has_next: bool = False
