"""Phase 7.3 — cursor_json v2 compare-pair durability."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select

from app.core.config import Settings
from app.core.deployment_workflows import list_all_deployment_workflows
from app.core.exceptions import GitHubRateLimitError
from app.db.base import Base
from app.db.models import Repository, WorkflowRun
from app.db.models.sync import SyncCheckpoint
from app.db.session import get_engine, get_session_factory, init_db, shutdown_db
from app.schemas.repository import CatalogueRepository, UnifiedRepositoryCatalogue
from app.services.catalogue_persistence_service import CataloguePersistenceService
from app.services.credential_store import CredentialStore, StoredGitHubConnection
from app.services.dora_workflow_config import seed_icp_entries
from app.services.lead_time_commit_sync_service import (
    CURSOR_SCHEMA_VERSION,
    LeadTimeCommitSyncService,
    merge_compare_pair_outcomes,
    normalize_compare_pair,
    pair_membership_known,
    pair_needs_resume,
)
from app.services.workflow_registry_store import WorkflowRegistryStore


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    values = {
        "credentials_encryption_key": Fernet.generate_key().decode(),
        "credentials_file_path": str(tmp_path / "github_connection.enc"),
        "workflow_registry_file_path": str(tmp_path / "deployment_workflow_registry.enc"),
        "database_file_path": str(tmp_path / "nexora.db"),
        "workflow_registry_use_database": False,
        "sync_lead_time_commits_initial_days": 180,
        "sync_lead_time_commits_overlap_days": 2,
        "sync_lead_time_max_compares_per_repo": 10,
        "sync_lead_time_max_commit_pr_lookups": 0,
        "metrics_baseline_lookback_days": 90,
    }
    values.update(overrides)
    return Settings(**values)


def _sha(char: str) -> str:
    return (char * 40)[:40]


def _iso(days_ago: float = 0) -> str:
    stamp = datetime.now(timezone.utc) - timedelta(days=days_ago)
    return stamp.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _raw_commit(sha: str, *, author_date: str | None = None) -> dict[str, Any]:
    return {
        "sha": sha,
        "commit": {
            "message": "feat",
            "author": {"date": author_date} if author_date else {},
            "committer": {},
        },
        "parents": [{"sha": "p" * 40}],
    }


def _compare_payload(commits: list[dict[str, Any]], total: int | None = None) -> dict[str, Any]:
    return {
        "commits": commits,
        "total_commits": total if total is not None else len(commits),
        "ahead_by": total if total is not None else len(commits),
    }


@pytest.fixture
def prepared(tmp_path: Path):
    settings = _settings(tmp_path)
    init_db(settings)
    Base.metadata.create_all(bind=get_engine())
    store = CredentialStore(settings)
    connection = store.add_connection(
        StoredGitHubConnection(
            organisation="indiacollab",
            personal_access_token="github_pat_phase73_cursor_do_not_leak",
            account_login="octocat",
            membership_verified=True,
        )
    )
    registry = WorkflowRegistryStore(settings)
    registry.save_entries(seed_icp_entries([], now=datetime.now(timezone.utc).isoformat()))
    prod_fe = next(
        wf
        for wf in list_all_deployment_workflows()
        if wf.environment == "production" and wf.component == "frontend"
    )
    owner, _, name = prod_fe.repository_full_name.partition("/")
    session = get_session_factory()()
    try:
        CataloguePersistenceService().persist_discovered_catalogue(
            session,
            UnifiedRepositoryCatalogue(
                repositories=[
                    CatalogueRepository(
                        id=7301,
                        name=name,
                        full_name=prod_fe.repository_full_name,
                        owner_login=owner,
                        accessible_via=[connection.connection_id],
                        organisations=[owner],
                    )
                ],
                total_repositories=1,
            ),
            [connection],
        )
        session.commit()
        repo = session.scalar(
            select(Repository).where(Repository.full_name == prod_fe.repository_full_name)
        )
        assert repo is not None
        t0 = datetime.now(timezone.utc) - timedelta(days=5)
        t1 = datetime.now(timezone.utc) - timedelta(days=1)
        for run_id, sha, when in ((1, _sha("a"), t0), (2, _sha("b"), t1)):
            stamp = when.replace(tzinfo=None)
            session.add(
                WorkflowRun(
                    github_run_id=run_id,
                    repository_id=repo.id,
                    head_sha=sha,
                    head_branch=prod_fe.expected_branch,
                    status="completed",
                    conclusion="success",
                    path=prod_fe.workflow_path,
                    name=prod_fe.workflow_name,
                    created_at=stamp,
                    run_started_at=stamp,
                    updated_at=stamp,
                    completed_at=stamp,
                )
            )
        session.commit()
        repo_id = repo.id
        full_name = repo.full_name
    finally:
        session.close()

    from app.services.github_integration_service import GitHubIntegrationService

    integration = GitHubIntegrationService(settings)
    service = LeadTimeCommitSyncService(settings, integration, registry)
    try:
        yield {
            "settings": settings,
            "service": service,
            "prod_fe": prod_fe,
            "repo_id": repo_id,
            "full_name": full_name,
            "connection": connection,
        }
    finally:
        shutdown_db()


def test_v1_pair_without_commit_shas_is_unknown() -> None:
    v1 = {
        "previous_sha": _sha("a"),
        "head_sha": _sha("b"),
        "component": "frontend",
        "commits_returned": 1,
        "commits_total_reported": 1,
        "comparison_complete": True,
        "status": "complete",
    }
    assert pair_membership_known(v1) is False
    assert pair_needs_resume(v1) is True
    normalised = normalize_compare_pair(v1)
    assert normalised is not None
    assert "commit_shas" not in normalised


def test_merge_preserves_prior_complete_against_weak_pending() -> None:
    prior = [
        {
            "previous_sha": _sha("a"),
            "head_sha": _sha("b"),
            "component": "frontend",
            "commit_shas": [_sha("c")],
            "commits_returned": 1,
            "commits_total_reported": 1,
            "comparison_complete": True,
            "status": "complete",
        }
    ]
    new = [
        {
            "previous_sha": _sha("a"),
            "head_sha": _sha("b"),
            "component": "frontend",
            "commit_shas": [],
            "commits_returned": 0,
            "comparison_complete": False,
            "status": "pending",
        }
    ]
    merged = merge_compare_pair_outcomes(prior, new)
    assert len(merged) == 1
    assert merged[0]["status"] == "complete"
    assert merged[0]["commit_shas"] == [_sha("c")]


def test_merge_retains_historical_pairs_no_prune() -> None:
    prior = [
        {
            "previous_sha": _sha("a"),
            "head_sha": _sha("b"),
            "component": "frontend",
            "commit_shas": [_sha("1")],
            "status": "complete",
            "comparison_complete": True,
            "commits_returned": 1,
            "commits_total_reported": 1,
        }
    ]
    new = [
        {
            "previous_sha": _sha("b"),
            "head_sha": _sha("d"),
            "component": "frontend",
            "commit_shas": [_sha("2")],
            "status": "complete",
            "comparison_complete": True,
            "commits_returned": 1,
            "commits_total_reported": 1,
        }
    ]
    merged = merge_compare_pair_outcomes(prior, new)
    assert len(merged) == 2


def test_identical_sha_membership_known() -> None:
    pair = {
        "previous_sha": _sha("a"),
        "head_sha": _sha("a"),
        "component": "frontend",
        "status": "identical_sha",
        "comparison_complete": True,
        "commits_returned": 0,
        "commits_total_reported": 0,
    }
    normalised = normalize_compare_pair(pair)
    assert normalised is not None
    assert normalised["commit_shas"] == []
    assert pair_membership_known(normalised) is True
    assert pair_needs_resume(normalised) is False


@pytest.mark.asyncio
async def test_completed_pairs_survive_incremental_and_store_commit_shas(prepared) -> None:
    service = prepared["service"]
    mid = _sha("c")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "app.clients.github_client.GitHubClient.compare_commits",
            AsyncMock(
                return_value=_compare_payload(
                    [_raw_commit(mid, author_date=_iso(2))]
                )
            ),
        )
        mp.setattr(
            "app.clients.github_client.GitHubClient.list_commit_pull_requests",
            AsyncMock(return_value=([], False)),
        )
        first = await service.sync_lead_time_commits(mode="initial")
    assert first.repository_results[0].watermark_advanced is True

    session = get_session_factory()()
    try:
        cursor = session.scalar(
            select(SyncCheckpoint).where(SyncCheckpoint.entity_type == "commit_snapshots")
        ).cursor_json
        assert cursor["version"] == CURSOR_SCHEMA_VERSION == 2
        assert len(cursor["compare_pairs"]) == 1
        pair = cursor["compare_pairs"][0]
        assert pair["commit_shas"] == [mid]
        assert pair["status"] == "complete"
        assert pair["comparison_complete"] is True
    finally:
        session.close()

    # Move historical runs and watermark so the original pair is outside the
    # incremental window (no rebuild / re-compare). Durable pair must remain.
    session = get_session_factory()()
    try:
        old = datetime.now(timezone.utc) - timedelta(days=30)
        for row in session.scalars(select(WorkflowRun)).all():
            stamp = old.replace(tzinfo=None)
            row.completed_at = stamp
            row.updated_at = stamp
            row.created_at = stamp
            row.run_started_at = stamp
        cp = session.scalar(
            select(SyncCheckpoint).where(SyncCheckpoint.entity_type == "commit_snapshots")
        )
        cp.watermark_at = datetime.now(timezone.utc) - timedelta(days=1)
        session.commit()
    finally:
        session.close()

    compare_mock = AsyncMock(return_value=_compare_payload([]))
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "app.clients.github_client.GitHubClient.compare_commits",
            compare_mock,
        )
        mp.setattr(
            "app.clients.github_client.GitHubClient.list_commit_pull_requests",
            AsyncMock(return_value=([], False)),
        )
        await service.sync_lead_time_commits(mode="incremental")

    compare_mock.assert_not_called()
    session = get_session_factory()()
    try:
        cursor = session.scalar(
            select(SyncCheckpoint).where(SyncCheckpoint.entity_type == "commit_snapshots")
        ).cursor_json
        assert cursor["version"] == 2
        assert any(
            p.get("commit_shas") == [mid] and p.get("status") == "complete"
            for p in cursor["compare_pairs"]
        ), cursor["compare_pairs"]
    finally:
        session.close()


@pytest.mark.asyncio
async def test_v1_cursor_accepted_and_marked_incomplete(prepared) -> None:
    session = get_session_factory()()
    try:
        session.add(
            SyncCheckpoint(
                scope_type="repository",
                scope_key=prepared["full_name"].lower(),
                entity_type="commit_snapshots",
                cursor_json={
                    "version": 1,
                    "incomplete": False,
                    "compare_pairs": [
                        {
                            "previous_sha": _sha("a"),
                            "head_sha": _sha("b"),
                            "component": "frontend",
                            "commits_returned": 1,
                            "commits_total_reported": 1,
                            "comparison_complete": True,
                            "status": "complete",
                        }
                    ],
                    "incomplete_pairs": [],
                },
                watermark_at=datetime.now(timezone.utc) - timedelta(days=1),
                updated_at=datetime.now(timezone.utc),
            )
        )
        session.commit()
    finally:
        session.close()

    service = prepared["service"]
    mid = _sha("z")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "app.clients.github_client.GitHubClient.compare_commits",
            AsyncMock(
                return_value=_compare_payload(
                    [_raw_commit(mid, author_date=_iso(1))]
                )
            ),
        )
        mp.setattr(
            "app.clients.github_client.GitHubClient.list_commit_pull_requests",
            AsyncMock(return_value=([], False)),
        )
        await service.sync_lead_time_commits(mode="incremental")

    session = get_session_factory()()
    try:
        cursor = session.scalar(
            select(SyncCheckpoint).where(SyncCheckpoint.entity_type == "commit_snapshots")
        ).cursor_json
        assert cursor["version"] == 2
        # Re-synced pair now has membership.
        matched = [
            p
            for p in cursor["compare_pairs"]
            if p["previous_sha"] == _sha("a") and p["head_sha"] == _sha("b")
        ]
        assert matched
        assert matched[0].get("commit_shas") == [mid]
        assert pair_membership_known(matched[0]) is True
    finally:
        session.close()


@pytest.mark.asyncio
async def test_rate_limit_preserves_completed_pair_transactionally(prepared) -> None:
    service = prepared["service"]
    mid = _sha("c")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "app.clients.github_client.GitHubClient.compare_commits",
            AsyncMock(
                return_value=_compare_payload(
                    [_raw_commit(mid, author_date=_iso(2))]
                )
            ),
        )
        mp.setattr(
            "app.clients.github_client.GitHubClient.list_commit_pull_requests",
            AsyncMock(return_value=([], False)),
        )
        await service.sync_lead_time_commits(mode="initial")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "app.clients.github_client.GitHubClient.compare_commits",
            AsyncMock(side_effect=GitHubRateLimitError("rate limited", retry_after=30)),
        )
        result = await service.sync_lead_time_commits(mode="incremental")

    assert result.status in {"failed", "partial"}
    session = get_session_factory()()
    try:
        cursor = session.scalar(
            select(SyncCheckpoint).where(SyncCheckpoint.entity_type == "commit_snapshots")
        ).cursor_json
        complete = [
            p
            for p in cursor["compare_pairs"]
            if p.get("status") == "complete" and p.get("commit_shas") == [mid]
        ]
        assert complete, "durable completed pair must not be deleted on rate limit"
        assert cursor["version"] == 2
    finally:
        session.close()
