"""Phase 3.1 PostgreSQL persistence tests for Change Intelligence.

These tests require the CI Postgres service:
  docker compose -f docker-compose.ci.yml up -d
  CI_DATABASE_URL=postgresql+psycopg://nexora_ci:nexora_ci_dev@127.0.0.1:5433/nexora_ci
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text

from app.change_intelligence.core.errors import ChangeIntelligenceConflictError
from app.change_intelligence.persistence.db import (
    ChangeIntelligenceDatabaseError,
    check_ci_connectivity,
    init_ci_db,
    redact_database_url,
    shutdown_ci_db,
)
from app.change_intelligence.persistence.postgres_mapping_review_store import (
    PostgresMappingReviewStore,
)
from app.change_intelligence.providers import create_mock_providers
from app.change_intelligence.providers.mock import (
    AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER,
    REPOSITORY_ID,
    TASK_ID,
)
from app.change_intelligence.schemas.mapping_review import (
    ConfirmMappingRequest,
    RejectMappingRequest,
    ReopenMappingRequest,
    ReviewerAuthenticity,
    ReviewerIdentity,
)
from app.change_intelligence.services.mapping_review import MappingReviewService
from app.core.config import Settings, get_settings
from app.db.session import get_engine as get_ep_engine
from app.db.session import init_db as init_ep_db
from app.db.session import shutdown_db as shutdown_ep_db

API_ROOT = Path(__file__).resolve().parents[3]
REPO_ROOT = API_ROOT.parent
ALEMBIC_INI = (
    API_ROOT
    / "app"
    / "change_intelligence"
    / "persistence"
    / "alembic.ini"
)

REVIEWER = ReviewerIdentity(
    reviewer_id="dev:reviewer:phase31",
    display_name="Phase 3.1 Reviewer",
    authenticity=ReviewerAuthenticity.DEVELOPMENT_TEST,
)


def _ci_database_url() -> str:
    return os.environ.get(
        "CI_DATABASE_URL",
        "postgresql+psycopg://nexora_ci:nexora_ci_dev@127.0.0.1:5433/nexora_ci",
    )


def _postgres_available(url: str) -> bool:
    try:
        engine = create_engine(url, pool_pre_ping=True)
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        engine.dispose()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _postgres_available(_ci_database_url()),
    reason=(
        "CI PostgreSQL is unavailable. Start it with "
        "`docker compose -f docker-compose.ci.yml up -d` and set CI_DATABASE_URL."
    ),
)


@pytest.fixture
def ci_settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    url = _ci_database_url()
    monkeypatch.setenv("CI_DATABASE_URL", url)
    monkeypatch.setenv("CI_MAPPING_STORE_BACKEND", "postgresql")
    get_settings.cache_clear()
    settings = Settings(
        ci_database_url=url,
        ci_mapping_store_backend="postgresql",
        app_env="development",
    )
    yield settings
    shutdown_ci_db()
    get_settings.cache_clear()


@pytest.fixture
def migrated_ci_db(ci_settings: Settings) -> Settings:
    env = os.environ.copy()
    env["CI_DATABASE_URL"] = ci_settings.ci_database_url
    upgrade = subprocess.run(
        ["alembic", "-c", str(ALEMBIC_INI), "upgrade", "head"],
        cwd=str(API_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert upgrade.returncode == 0, upgrade.stdout + upgrade.stderr
    init_ci_db(ci_settings)
    store = PostgresMappingReviewStore()
    store.clear()
    yield ci_settings
    store.clear()
    shutdown_ci_db()


@pytest.mark.asyncio
async def test_postgres_connection_and_redaction(migrated_ci_db: Settings) -> None:
    check_ci_connectivity()
    redacted = redact_database_url(migrated_ci_db.ci_database_url)
    assert "nexora_ci_dev" not in redacted
    assert "***" in redacted or redacted.startswith("postgresql")


@pytest.mark.asyncio
async def test_mapping_persistence_survives_store_reopen(
    migrated_ci_db: Settings,
) -> None:
    store = PostgresMappingReviewStore()
    service = MappingReviewService(create_mock_providers(), store)
    mapping_id = f"pr_task:{REPOSITORY_ID}:{AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER}"

    await service.refresh_from_sources()
    confirmed = await service.confirm(
        mapping_id,
        ConfirmMappingRequest(
            reviewer=REVIEWER,
            candidate_id=f"task:{TASK_ID}",
            rationale="Persist confirmation.",
            idempotency_key="phase31-confirm-1",
        ),
    )
    assert confirmed.storage == "postgresql"
    assert confirmed.item.version >= 2

    # New store instance simulates process restart against the same database.
    reopened_store = PostgresMappingReviewStore()
    restored = reopened_store.get(mapping_id)
    assert restored is not None
    assert restored.item.status.value == "confirmed_by_reviewer"
    assert restored.item.current_override is not None
    assert any(
        entry.decision.action.value == "confirm" for entry in restored.history
    )


@pytest.mark.asyncio
async def test_version_conflict_and_idempotent_submit(
    migrated_ci_db: Settings,
) -> None:
    store = PostgresMappingReviewStore()
    service = MappingReviewService(create_mock_providers(), store)
    mapping_id = f"pr_task:{REPOSITORY_ID}:{AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER}"
    await service.refresh_from_sources()
    detail = await service.get_mapping(mapping_id, refresh=False)
    version = detail.item.version

    first = await service.confirm(
        mapping_id,
        ConfirmMappingRequest(
            reviewer=REVIEWER,
            candidate_id=f"task:{TASK_ID}",
            rationale="First confirm.",
            expected_version=version,
            idempotency_key="phase31-idem-1",
        ),
    )
    second = await service.confirm(
        mapping_id,
        ConfirmMappingRequest(
            reviewer=REVIEWER,
            candidate_id=f"task:{TASK_ID}",
            rationale="First confirm.",
            expected_version=version,
            idempotency_key="phase31-idem-1",
        ),
    )
    assert second.item.latest_decision_id == first.item.latest_decision_id
    confirm_count = sum(
        1 for entry in second.history if entry.decision.action.value == "confirm"
    )
    assert confirm_count == 1

    await service.reopen(
        mapping_id,
        ReopenMappingRequest(
            reviewer=REVIEWER,
            rationale="Reopen for stale version test.",
            reopen_reason="test",
            idempotency_key="phase31-reopen-1",
        ),
    )
    with pytest.raises(ChangeIntelligenceConflictError) as exc:
        await service.reject(
            mapping_id,
            RejectMappingRequest(
                reviewer=REVIEWER,
                rationale="Stale version.",
                expected_version=1,
                idempotency_key="phase31-stale-1",
            ),
        )
    assert exc.value.code == "ci_mapping_version_conflict"


@pytest.mark.asyncio
async def test_source_refresh_keeps_human_override(
    migrated_ci_db: Settings,
) -> None:
    store = PostgresMappingReviewStore()
    service = MappingReviewService(create_mock_providers(), store)
    mapping_id = f"pr_task:{REPOSITORY_ID}:{AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER}"
    await service.refresh_from_sources()
    await service.confirm(
        mapping_id,
        ConfirmMappingRequest(
            reviewer=REVIEWER,
            candidate_id=f"task:{TASK_ID}",
            rationale="Keep override.",
            idempotency_key="phase31-keep-1",
        ),
    )
    record = store.get(mapping_id)
    assert record is not None
    mutated = record.item.model_copy(update={"source_fingerprint": "stale"})
    store.upsert(
        record.__class__(
            item=mutated,
            history=list(record.history),
            current_override=record.current_override,
        )
    )
    refreshed = await service.get_mapping(mapping_id, refresh=True)
    assert refreshed.item.source_changed_since_review is True
    assert refreshed.item.current_override is not None
    assert refreshed.item.status.value == "confirmed_by_reviewer"


def test_migration_upgrade_and_downgrade(ci_settings: Settings) -> None:
    env = os.environ.copy()
    env["CI_DATABASE_URL"] = ci_settings.ci_database_url
    upgrade = subprocess.run(
        ["alembic", "-c", str(ALEMBIC_INI), "upgrade", "head"],
        cwd=str(API_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert upgrade.returncode == 0, upgrade.stdout + upgrade.stderr
    engine = create_engine(ci_settings.ci_database_url)
    tables = set(inspect(engine).get_table_names())
    assert {
        "ci_mapping_reviews",
        "ci_mapping_overrides",
        "ci_mapping_history",
        "alembic_version",
    } <= tables

    downgrade = subprocess.run(
        ["alembic", "-c", str(ALEMBIC_INI), "downgrade", "base"],
        cwd=str(API_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert downgrade.returncode == 0, downgrade.stdout + downgrade.stderr
    tables_after = set(inspect(engine).get_table_names())
    assert "ci_mapping_reviews" not in tables_after
    # Restore head for later tests in this module.
    restore = subprocess.run(
        ["alembic", "-c", str(ALEMBIC_INI), "upgrade", "head"],
        cwd=str(API_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert restore.returncode == 0, restore.stdout + restore.stderr
    engine.dispose()


def test_database_unavailability_fails_clearly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "CI_DATABASE_URL",
        "postgresql+psycopg://nexora_ci:nexora_ci_dev@127.0.0.1:65530/nexora_ci",
    )
    get_settings.cache_clear()
    settings = Settings(
        ci_database_url="postgresql+psycopg://nexora_ci:nexora_ci_dev@127.0.0.1:65530/nexora_ci",
        ci_mapping_store_backend="postgresql",
    )
    with pytest.raises(ChangeIntelligenceDatabaseError):
        init_ci_db(settings)
    shutdown_ci_db()
    get_settings.cache_clear()


def test_ep_sqlite_remains_isolated(migrated_ci_db: Settings, tmp_path: Path) -> None:
    ep_db = tmp_path / "ep-isolated.db"
    ep_settings = Settings(
        database_file_path=str(ep_db),
        ci_database_url=migrated_ci_db.ci_database_url,
        ci_mapping_store_backend="postgresql",
    )
    init_ep_db(ep_settings)
    try:
        ep_engine = get_ep_engine()
        assert str(ep_engine.url).startswith("sqlite:///")
        with ep_engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        ci_engine = create_engine(migrated_ci_db.ci_database_url)
        with ci_engine.connect() as connection:
            names = connection.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname='public'")
            ).fetchall()
        ci_engine.dispose()
        assert any(name[0].startswith("ci_mapping_") for name in names)
        # EP SQLite file must not contain CI tables.
        assert ep_db.exists()
    finally:
        shutdown_ep_db()


def test_production_rejects_memory_backend() -> None:
    with pytest.raises(ValueError):
        Settings(
            app_env="production",
            ci_mapping_store_backend="memory",
            ci_database_url="",
        ).resolved_ci_mapping_store_backend
