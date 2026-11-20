"""Phase 3 — workflow registry SQLite store, import, and DORA parity."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, func, inspect, select, text

from app.core.config import Settings
from unittest.mock import AsyncMock, MagicMock

from app.db.base import Base
from app.db.models import WorkflowRegistryEntryRow
from app.db.session import get_engine, get_session_factory, init_db, shutdown_db
from app.schemas.workflow_registry import WorkflowRegistryEntry
from app.services.dora_workflow_config import (
    compute_dora_enabled,
    is_dora_eligible_entry,
    seed_icp_entries,
    workflows_for_repository,
)
from app.services.sqlite_workflow_registry_store import SqliteWorkflowRegistryStore
from app.services.workflow_registry_import import WorkflowRegistryImportService
from app.services.workflow_registry_service import WorkflowRegistryService
from app.services.workflow_registry_store import (
    WorkflowRegistryStore,
    create_workflow_registry_store,
    new_registry_id,
)


def _settings(tmp_path: Path, **overrides) -> Settings:
    values = {
        "credentials_encryption_key": Fernet.generate_key().decode(),
        "credentials_file_path": str(tmp_path / "github_connection.enc"),
        "workflow_registry_file_path": str(tmp_path / "deployment_workflow_registry.enc"),
        "database_file_path": str(tmp_path / "nexora.db"),
        "workflow_registry_use_database": False,
    }
    values.update(overrides)
    return Settings(**values)


def _entry(**overrides) -> WorkflowRegistryEntry:
    payload = {
        "id": new_registry_id(),
        "repository_full_name": "acme-org/alpha",
        "owner_login": "acme-org",
        "repository_name": "alpha",
        "workflow_id": 11,
        "workflow_name": "Deploy",
        "workflow_path": ".github/workflows/deploy.yml",
        "workflow_filename": "deploy.yml",
        "environment": "production",
        "component": "backend",
        "expected_branch": "main",
        "status": "verified",
        "source": "discovered",
        "confidence": "high",
        "confidence_score": 90.0,
        "classification": "likely_deployment",
        "evidence": ["path match"],
        "uncertainty_reasons": [],
        "rejection_reasons": [],
        "stale": False,
        "last_seen_at": "2026-11-01T00:00:00+00:00",
        "confirmed_at": "2026-11-01T00:00:00+00:00",
        "rejected_at": None,
        "updated_at": "2026-11-01T00:00:00+00:00",
        "dora_enabled": True,
        "notes": None,
    }
    payload.update(overrides)
    return WorkflowRegistryEntry.model_validate(payload)


@pytest.fixture
def db_ready(tmp_path: Path):
    settings = _settings(tmp_path)
    init_db(settings)
    Base.metadata.create_all(bind=get_engine())
    try:
        yield settings
    finally:
        shutdown_db()


def test_factory_defaults_to_encrypted_store(tmp_path: Path) -> None:
    settings = _settings(tmp_path, workflow_registry_use_database=False)
    store = create_workflow_registry_store(settings)
    assert isinstance(store, WorkflowRegistryStore)


def test_factory_can_select_sqlite_store(db_ready: Settings) -> None:
    settings = db_ready.model_copy(update={"workflow_registry_use_database": True})
    store = create_workflow_registry_store(settings)
    assert isinstance(store, SqliteWorkflowRegistryStore)


def test_sqlite_store_round_trip_preserves_statuses(db_ready: Settings) -> None:
    store = SqliteWorkflowRegistryStore(db_ready)
    now = datetime.now(timezone.utc).isoformat()
    entries = seed_icp_entries([], now=now)
    entries.extend(
        [
            _entry(
                id="pending-1",
                status="pending",
                dora_enabled=False,
                environment="development",
                updated_at=now,
            ),
            _entry(
                id="rejected-1",
                status="rejected",
                dora_enabled=False,
                repository_full_name="acme-org/beta",
                repository_name="beta",
                workflow_path=".github/workflows/ci.yml",
                workflow_filename="ci.yml",
                rejection_reasons=["not a deploy"],
                updated_at=now,
            ),
            _entry(
                id="stale-1",
                status="verified",
                stale=True,
                dora_enabled=False,
                repository_full_name="acme-org/gamma",
                repository_name="gamma",
                workflow_path=".github/workflows/old.yml",
                workflow_filename="old.yml",
                updated_at=now,
            ),
        ]
    )
    store.save_entries(entries)
    loaded = {item.id: item for item in store.load_entries()}
    assert len(loaded) == len(entries)
    assert all(loaded[item.id].source == "icp_seed" for item in entries if item.source == "icp_seed")
    assert loaded["pending-1"].status == "pending"
    assert loaded["rejected-1"].status == "rejected"
    assert loaded["stale-1"].stale is True
    assert compute_dora_enabled(loaded["pending-1"]) is False
    assert compute_dora_enabled(loaded["rejected-1"]) is False
    assert compute_dora_enabled(loaded["stale-1"]) is False


def test_sqlite_dora_eligibility_parity_with_encrypted(db_ready: Settings, tmp_path: Path) -> None:
    encrypted = WorkflowRegistryStore(db_ready)
    sqlite = SqliteWorkflowRegistryStore(db_ready)
    now = datetime.now(timezone.utc).isoformat()
    entries = seed_icp_entries([], now=now)
    encrypted.save_entries(entries)
    sqlite.save_entries(entries)

    for cfg in workflows_for_repository(encrypted, "indiacollab", "India-collaboration-frontend"):
        assert cfg.environment in ("production", "development")
    assert workflows_for_repository(encrypted, "indiacollab", "India-collaboration-frontend") == (
        workflows_for_repository(sqlite, "indiacollab", "India-collaboration-frontend")
    )
    for entry in sqlite.load_entries():
        assert entry.dora_enabled == compute_dora_enabled(entry)
        assert is_dora_eligible_entry(entry) == (
            bool(entry.dora_enabled) and compute_dora_enabled(entry)
        )


def test_import_full_registry_and_idempotency(db_ready: Settings) -> None:
    encrypted = WorkflowRegistryStore(db_ready)
    now = datetime.now(timezone.utc).isoformat()
    entries = seed_icp_entries([], now=now) + [
        _entry(id="discovered-1", updated_at=now),
    ]
    encrypted.save_entries(entries)
    assert encrypted.path.exists()

    importer = WorkflowRegistryImportService(db_ready)
    first = importer.import_from_encrypted_store(encrypted_store=encrypted)
    assert first.success is True
    assert first.source_entry_count == len(entries)
    assert first.inserted == len(entries)
    assert first.updated == 0
    assert encrypted.path.exists()  # backup retained

    second = importer.import_from_encrypted_store(encrypted_store=encrypted)
    assert second.success is True
    assert second.inserted == 0
    assert second.updated == len(entries)

    session = get_session_factory()()
    try:
        assert session.scalar(select(func.count()).select_from(WorkflowRegistryEntryRow)) == len(
            entries
        )
    finally:
        session.close()


def test_import_empty_registry_leaves_database_unchanged(db_ready: Settings) -> None:
    store = SqliteWorkflowRegistryStore(db_ready)
    store.save_entries([_entry(id="keep-me")])
    encrypted = WorkflowRegistryStore(db_ready)
    # No save → empty / missing encrypted registry
    report = WorkflowRegistryImportService(db_ready).import_from_encrypted_store(
        encrypted_store=encrypted
    )
    assert report.success is True
    assert report.source_entry_count == 0
    assert report.inserted == 0
    loaded = store.load_entries()
    assert len(loaded) == 1
    assert loaded[0].id == "keep-me"


def test_import_skips_newer_database_rows(db_ready: Settings) -> None:
    encrypted = WorkflowRegistryStore(db_ready)
    older = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    newer = datetime.now(timezone.utc).isoformat()
    encrypted.save_entries([_entry(id="shared", updated_at=older, notes="from-file")])

    sqlite = SqliteWorkflowRegistryStore(db_ready)
    sqlite.save_entries([_entry(id="shared", updated_at=newer, notes="from-db")])

    report = WorkflowRegistryImportService(db_ready).import_from_encrypted_store(
        encrypted_store=encrypted
    )
    assert report.skipped_newer_db == 1
    assert report.updated == 0
    loaded = {item.id: item for item in sqlite.load_entries()}
    assert loaded["shared"].notes == "from-db"


def test_import_skips_natural_key_conflicts(db_ready: Settings) -> None:
    encrypted = WorkflowRegistryStore(db_ready)
    encrypted.save_entries(
        [_entry(id="incoming", repository_full_name="acme-org/alpha", workflow_path=".github/workflows/deploy.yml")]
    )
    sqlite = SqliteWorkflowRegistryStore(db_ready)
    sqlite.save_entries(
        [_entry(id="existing", repository_full_name="acme-org/alpha", workflow_path=".github/workflows/deploy.yml")]
    )

    report = WorkflowRegistryImportService(db_ready).import_from_encrypted_store(
        encrypted_store=encrypted
    )
    assert report.skipped_natural_key_conflict == 1
    assert report.inserted == 0
    ids = {item.id for item in sqlite.load_entries()}
    assert ids == {"existing"}


def test_import_corrupted_encrypted_registry(db_ready: Settings) -> None:
    path = db_ready.workflow_registry_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"not-valid-fernet-payload")
    encrypted = WorkflowRegistryStore(db_ready)
    report = WorkflowRegistryImportService(db_ready).import_from_encrypted_store(
        encrypted_store=encrypted
    )
    assert report.success is False
    assert report.errors
    assert "decrypt" in report.errors[0].lower() or "corrupted" in report.errors[0].lower() or "key" in report.errors[0].lower()


def test_alembic_phase3_upgrade_downgrade(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(tmp_path)
    monkeypatch.setattr("app.core.config.get_settings", lambda: settings)
    api_root = Path(__file__).resolve().parents[2]
    config = Config(str(api_root / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", settings.database_url)

    command.upgrade(config, "head")
    engine = create_engine(settings.database_url)
    tables = set(inspect(engine).get_table_names())
    assert "workflow_registry_entries" in tables

    command.downgrade(config, "20261116_0002")
    tables = set(inspect(engine).get_table_names())
    assert "workflow_registry_entries" not in tables
    with engine.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == (
            "20261116_0002"
        )
    command.upgrade(config, "head")


def test_sqlite_backed_registry_service_icp_seeds(db_ready: Settings) -> None:
    settings = db_ready.model_copy(update={"workflow_registry_use_database": True})
    store = create_workflow_registry_store(settings)
    classifier = MagicMock()
    classifier.discover_catalogue_repositories = AsyncMock()
    catalogue = MagicMock()
    service = WorkflowRegistryService(store, classifier, catalogue)
    entries = service.ensure_icp_seeds()
    assert len(entries) == 4
    assert all(item.status == "verified" for item in entries)
    assert all(item.dora_enabled for item in entries)
    assert all(compute_dora_enabled(item) for item in entries)
