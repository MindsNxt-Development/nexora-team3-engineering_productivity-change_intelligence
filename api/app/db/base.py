"""SQLAlchemy declarative base for future schema models."""

from __future__ import annotations

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Shared metadata root for Alembic and future ORM models.

    Phase 1 intentionally defines no mapped tables. Later phases register
    models against this Base so Alembic can discover metadata automatically.
    """
