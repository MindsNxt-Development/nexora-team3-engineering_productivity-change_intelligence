"""Phase 1 — SQLite / SQLAlchemy / Alembic foundation tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from cryptography.fernet import Fernet
from sqlalchemy import inspect, text

from app.core.config import Settings
from app.db.base import Base
from app.db.session import (
    check_connectivity,
    get_db,
    get_engine,
    init_db,
    shutdown_db,
)


@pytest.fixture
def db_settings(tmp_path: Path) -> Settings:
    return Settings(
        credentials_encryption_key=Fernet.generate_key().decode(),
        credentials_file_path=str(tmp_path / "github_connection.enc"),
        workflow_registry_file_path=str(tmp_path / "deployment_workflow_registry.enc"),
        database_file_path=str(tmp_path / "nexora.db"),
    )


@pytest.fixture
def initialised_db(db_settings: Settings):
    engine = init_db(db_settings)
    try:
        yield engine, db_settings
    finally:
        shutdown_db()


def test_database_file_is_created_at_configured_path(initialised_db) -> None:
    _engine, settings = initialised_db
    assert settings.database_path.exists()
    assert settings.database_path.name == "nexora.db"


def test_sqlalchemy_connects_and_check_connectivity(initialised_db) -> None:
    engine, _settings = initialised_db
    check_connectivity(engine)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT 1")).scalar_one() == 1


def test_sessions_can_be_created_and_closed(initialised_db) -> None:
    first = get_db()
    session = next(first)
    assert session.execute(text("SELECT 1")).scalar_one() == 1
    first.close()

    second = get_db()
    session_two = next(second)
    try:
        assert session_two is not session
        assert session_two.execute(text("SELECT 1")).scalar_one() == 1
    finally:
        second.close()


def test_foreign_key_enforcement_is_active(initialised_db) -> None:
    engine, _settings = initialised_db
    with engine.connect() as connection:
        assert connection.execute(text("PRAGMA foreign_keys")).scalar_one() == 1


def test_wal_mode_is_enabled(initialised_db) -> None:
    engine, _settings = initialised_db
    with engine.connect() as connection:
        mode = connection.execute(text("PRAGMA journal_mode")).scalar_one()
    assert str(mode).lower() == "wal"


def test_init_db_does_not_auto_create_entity_tables(initialised_db) -> None:
    """Startup initialises SQLite connectivity only; schema comes from Alembic."""
    engine, _settings = initialised_db
    table_names = set(inspect(engine).get_table_names())
    assert "organisations" not in table_names
    assert "repositories" not in table_names
    assert "pull_requests" not in table_names
    assert "workflow_runs" not in table_names


def test_alembic_metadata_discovery_uses_base() -> None:
    api_root = Path(__file__).resolve().parents[2]
    config = Config(str(api_root / "alembic.ini"))
    script = ScriptDirectory.from_config(config)
    revisions = list(script.walk_revisions())
    assert revisions, "Expected Alembic revisions"
    heads = list(script.get_heads())
    assert "20261116_0006" in heads
    assert Base.metadata is not None
    assert "organisations" in Base.metadata.tables
    assert "repositories" in Base.metadata.tables
    assert "workflow_registry_entries" in Base.metadata.tables
    assert "workflow_runs" in Base.metadata.tables
    assert "sync_jobs" in Base.metadata.tables
    assert "pull_requests" in Base.metadata.tables
    assert "pull_request_reviews" in Base.metadata.tables
    assert "pull_request_files" in Base.metadata.tables
    assert "pull_request_timeline_events" in Base.metadata.tables
    assert "commit_snapshots" in Base.metadata.tables
    assert "commit_pull_requests" in Base.metadata.tables


def test_get_engine_requires_initialisation() -> None:
    shutdown_db()
    with pytest.raises(RuntimeError, match="not initialised"):
        get_engine()
