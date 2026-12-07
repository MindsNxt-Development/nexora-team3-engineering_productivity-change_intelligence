"""Phase 3.2 PostgreSQL projection integration tests.

Requires CI Postgres:
  docker compose -f docker-compose.ci.yml up -d
  CI_DATABASE_URL=postgresql+psycopg://nexora_ci:nexora_ci_dev@127.0.0.1:5433/nexora_ci

When CI_DATABASE_URL or CI_MAPPING_STORE_BACKEND=postgresql is configured, these
tests do not skip — connection failures surface as real errors.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from app.change_intelligence.persistence.db import (
    ChangeIntelligenceDatabaseError,
    init_ci_db,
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
from app.change_intelligence.schemas.mapping_projection import (
    EffectiveAvailability,
    RelationshipProvenanceKind,
)
from app.change_intelligence.schemas.mapping_review import (
    ConfirmMappingRequest,
    MappingReviewStatus,
    RejectMappingRequest,
    ReviewerAuthenticity,
    ReviewerIdentity,
)
from app.change_intelligence.services.context_assembly import ChangeIntelligenceService
from app.change_intelligence.services.mapping_review import MappingReviewService
from app.core.config import Settings, get_settings

API_ROOT = Path(__file__).resolve().parents[3]
ALEMBIC_INI = (
    API_ROOT
    / "app"
    / "change_intelligence"
    / "persistence"
    / "alembic.ini"
)

REVIEWER = ReviewerIdentity(
    reviewer_id="dev:reviewer:phase32-pg",
    display_name="Phase 3.2 PG Reviewer",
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


def _ci_postgres_configured() -> bool:
    return bool(os.environ.get("CI_DATABASE_URL")) or (
        os.environ.get("CI_MAPPING_STORE_BACKEND") == "postgresql"
    )


_URL = _ci_database_url()
_CONFIGURED = _ci_postgres_configured()
_AVAILABLE = _postgres_available(_URL)

pytestmark = pytest.mark.skipif(
    (not _CONFIGURED) and (not _AVAILABLE),
    reason=(
        "CI PostgreSQL is unavailable and not configured. Start it with "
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
    if not _postgres_available(ci_settings.ci_database_url):
        if _CONFIGURED:
            raise ChangeIntelligenceDatabaseError(
                "CI PostgreSQL is configured but unreachable for Phase 3.2 projection tests."
            )
        pytest.fail("CI PostgreSQL unexpectedly unavailable after skip guard.")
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
async def test_postgres_review_confirmation_projects_into_context(
    migrated_ci_db: Settings,
) -> None:
    store = PostgresMappingReviewStore()
    review = MappingReviewService(create_mock_providers(), store)
    context_service = ChangeIntelligenceService(
        create_mock_providers(),
        mapping_review_store=store,
    )
    mapping_id = f"pr_task:{REPOSITORY_ID}:{AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER}"

    await review.refresh_from_sources()
    await review.confirm(
        mapping_id,
        ConfirmMappingRequest(
            reviewer=REVIEWER,
            candidate_id=f"task:{TASK_ID}",
            rationale="Persist then project.",
            idempotency_key="phase32-project-confirm",
        ),
    )

    # Simulate new process reading the same durable store.
    durable = PostgresMappingReviewStore()
    restored = durable.get(mapping_id)
    assert restored is not None
    history_len = len(restored.history)

    projected_service = ChangeIntelligenceService(
        create_mock_providers(),
        mapping_review_store=durable,
    )
    context = await projected_service.get_context(
        REPOSITORY_ID, AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER
    )
    pr_task = next(
        item
        for item in context.mapping_projections
        if item.mapping_id == mapping_id
    )
    assert pr_task.effective is not None
    assert pr_task.effective.target_entity_id == TASK_ID
    assert pr_task.effective.provenance == RelationshipProvenanceKind.REVIEW_DECISION
    assert pr_task.effective_availability == EffectiveAvailability.AVAILABLE
    assert context.task_association.status.value == "ambiguous"

    # Projection is read-only: history unchanged.
    after = durable.get(mapping_id)
    assert after is not None
    assert len(after.history) == history_len
    assert after.item.status == MappingReviewStatus.CONFIRMED_BY_REVIEWER


@pytest.mark.asyncio
async def test_postgres_rejection_projects_as_unavailable(
    migrated_ci_db: Settings,
) -> None:
    store = PostgresMappingReviewStore()
    review = MappingReviewService(create_mock_providers(), store)
    mapping_id = f"pr_task:{REPOSITORY_ID}:{AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER}"
    await review.refresh_from_sources()
    await review.reject(
        mapping_id,
        RejectMappingRequest(
            reviewer=REVIEWER,
            rationale="Reject in durable store.",
            idempotency_key="phase32-project-reject",
        ),
    )
    context = await ChangeIntelligenceService(
        create_mock_providers(),
        mapping_review_store=store,
    ).get_context(REPOSITORY_ID, AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER)
    pr_task = next(
        item
        for item in context.mapping_projections
        if item.mapping_id == mapping_id
    )
    assert pr_task.effective is None
    assert pr_task.effective_availability == EffectiveAvailability.UNAVAILABLE_REJECTED


@pytest.mark.asyncio
async def test_postgres_unavailability_is_clear_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bad_url = "postgresql+psycopg://nexora_ci:nexora_ci_dev@127.0.0.1:65530/nexora_ci"
    monkeypatch.setenv("CI_DATABASE_URL", bad_url)
    monkeypatch.setenv("CI_MAPPING_STORE_BACKEND", "postgresql")
    get_settings.cache_clear()
    settings = Settings(
        ci_database_url=bad_url,
        ci_mapping_store_backend="postgresql",
        app_env="development",
    )
    with pytest.raises(ChangeIntelligenceDatabaseError):
        init_ci_db(settings)
    get_settings.cache_clear()
