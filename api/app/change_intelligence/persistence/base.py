"""Declarative base for Change Intelligence PostgreSQL models only."""

from sqlalchemy.orm import DeclarativeBase


class CIBase(DeclarativeBase):
    """Independent metadata registry — never mixed with EP Base.metadata."""
