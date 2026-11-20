"""SQLite / SQLAlchemy database foundation."""

from app.db.base import Base
from app.db.session import (
    check_connectivity,
    get_db,
    get_engine,
    get_session_factory,
    init_db,
    shutdown_db,
)

# Ensure Phase 2 models register on Base.metadata for Alembic / create_all.
from app.db import models as _models  # noqa: F401

__all__ = [
    "Base",
    "check_connectivity",
    "get_db",
    "get_engine",
    "get_session_factory",
    "init_db",
    "shutdown_db",
]
