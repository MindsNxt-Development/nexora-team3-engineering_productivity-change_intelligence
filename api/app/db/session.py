"""SQLAlchemy engine, session factory, and FastAPI session dependency."""

from __future__ import annotations

import logging
from collections.abc import Generator
from typing import Optional

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

_engine: Optional[Engine] = None
_SessionLocal: Optional[sessionmaker[Session]] = None


def _configure_sqlite_connection(dbapi_connection: object, _connection_record: object) -> None:
    """Enable foreign keys and WAL on every new SQLite DB-API connection."""
    cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
    finally:
        cursor.close()


def _build_engine(settings: Settings) -> Engine:
    database_path = settings.database_path
    database_path.parent.mkdir(parents=True, exist_ok=True)

    engine = create_engine(
        settings.database_url,
        connect_args={"check_same_thread": False},
        pool_pre_ping=True,
    )
    event.listen(engine, "connect", _configure_sqlite_connection)
    return engine


def init_db(settings: Settings | None = None) -> Engine:
    """Create the engine/session factory and verify connectivity.

    Safe to call more than once (e.g. tests): disposes any previous engine.
    Does not create application entity tables — schema evolves via Alembic.
    """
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
    check_connectivity(_engine)
    logger.info(
        "SQLite database ready at %s",
        resolved.database_path.name,
    )
    return _engine


def shutdown_db() -> None:
    """Dispose the engine and clear module-level session state."""
    global _engine, _SessionLocal
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _SessionLocal = None


def get_engine() -> Engine:
    if _engine is None:
        raise RuntimeError("Database is not initialised. Call init_db() during application startup.")
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    if _SessionLocal is None:
        raise RuntimeError("Database is not initialised. Call init_db() during application startup.")
    return _SessionLocal


def check_connectivity(engine: Engine | None = None) -> None:
    """Lightweight connectivity probe used at startup and in tests."""
    target = engine if engine is not None else get_engine()
    with target.connect() as connection:
        connection.execute(text("SELECT 1"))


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency that yields a short-lived SQLAlchemy session."""
    session_factory = get_session_factory()
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
