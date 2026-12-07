"""Independent SQLAlchemy engine/session for Change Intelligence PostgreSQL.

Never shares engines or sessions with Engineering Productivity SQLite.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Generator
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

_engine: Optional[Engine] = None
_SessionLocal: Optional[sessionmaker[Session]] = None

_CREDENTIAL_IN_URL = re.compile(r"://([^:/@]+):([^@]+)@")


class ChangeIntelligenceDatabaseError(RuntimeError):
    """Raised when the CI PostgreSQL database cannot be used."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def redact_database_url(url: str) -> str:
    """Return a URL safe for logs/errors (password removed)."""
    if not url:
        return ""
    redacted = _CREDENTIAL_IN_URL.sub(r"://\1:***@", url)
    try:
        parts = urlsplit(redacted)
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    except Exception:
        return "postgresql+psycopg://***"


def _build_engine(settings: Settings) -> Engine:
    url = settings.ci_database_url.strip()
    if not url:
        raise ChangeIntelligenceDatabaseError(
            "CI_DATABASE_URL is empty; cannot initialise Change Intelligence PostgreSQL."
        )
    if not url.startswith("postgresql"):
        raise ChangeIntelligenceDatabaseError(
            "CI_DATABASE_URL must use a PostgreSQL SQLAlchemy dialect "
            "(for example postgresql+psycopg://...)."
        )
    try:
        return create_engine(
            url,
            pool_pre_ping=True,
            pool_size=settings.ci_database_pool_size,
            max_overflow=settings.ci_database_max_overflow,
            pool_timeout=settings.ci_database_pool_timeout_seconds,
            future=True,
        )
    except SQLAlchemyError as exc:
        raise ChangeIntelligenceDatabaseError(
            f"Failed to create CI PostgreSQL engine for "
            f"{redact_database_url(url)}: {exc.__class__.__name__}"
        ) from exc


def init_ci_db(settings: Settings | None = None) -> Engine:
    """Create the CI engine/session factory and verify connectivity."""
    global _engine, _SessionLocal

    resolved = settings or get_settings()
    if _engine is not None:
        _engine.dispose()

    _engine = _build_engine(resolved)
    _SessionLocal = sessionmaker(
        bind=_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        class_=Session,
    )
    check_ci_connectivity(_engine)
    logger.info(
        "Change Intelligence PostgreSQL ready (%s)",
        redact_database_url(resolved.ci_database_url),
    )
    return _engine


def shutdown_ci_db() -> None:
    global _engine, _SessionLocal
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _SessionLocal = None


def get_ci_engine() -> Engine:
    if _engine is None:
        raise ChangeIntelligenceDatabaseError(
            "Change Intelligence database is not initialised. "
            "Call init_ci_db() during application startup."
        )
    return _engine


def get_ci_session_factory() -> sessionmaker[Session]:
    if _SessionLocal is None:
        raise ChangeIntelligenceDatabaseError(
            "Change Intelligence database is not initialised. "
            "Call init_ci_db() during application startup."
        )
    return _SessionLocal


def check_ci_connectivity(engine: Engine | None = None) -> None:
    target = engine if engine is not None else get_ci_engine()
    try:
        with target.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        raise ChangeIntelligenceDatabaseError(
            f"Change Intelligence PostgreSQL is unavailable: {exc.__class__.__name__}"
        ) from exc


def get_ci_db() -> Generator[Session, None, None]:
    session_factory = get_ci_session_factory()
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
