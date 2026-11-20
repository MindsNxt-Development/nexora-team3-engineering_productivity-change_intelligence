"""Phase 7.3 — SQLite-backed Lead Time + provider compare/snapshot reads."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.core.deployment_workflows import list_all_deployment_workflows
from app.db.base import Base
from app.db.models import CommitPullRequest, CommitSnapshot, Repository, WorkflowRun
from app.db.models.sync import SyncCheckpoint, SyncEntityStatus
from app.db.session import get_engine, get_session_factory, init_db, shutdown_db
from app.schemas.repository import CatalogueRepository, UnifiedRepositoryCatalogue
from app.services.analytics_sqlite_provider import AnalyticsSqliteDataProvider
from app.services.catalogue_persistence_service import CataloguePersistenceService
from app.services.credential_store import CredentialStore, StoredGitHubConnection
from app.services.deployment_service import DeploymentCollectionResult, DeploymentService
from app.services.dora_workflow_config import seed_icp_entries
from app.services.engineering_metrics_service import EngineeringMetricsService
from app.services.workflow_registry_store import WorkflowRegistryStore


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    values = {
        "credentials_encryption_key": Fernet.generate_key().decode(),
        "credentials_file_path": str(tmp_path / "github_connection.enc"),
        "workflow_registry_file_path": str(tmp_path / "deployment_workflow_registry.enc"),
        "database_file_path": str(tmp_path / "nexora.db"),
        "workflow_registry_use_database": False,
        "analytics_read_from_sqlite": True,
        "analytics_sqlite_parity_compare": False,
        "metrics_baseline_lookback_days": 90,
        "metrics_recovery_lookahead_days": 90,
        "metrics_max_compares_per_request": 20,
        "metrics_max_commit_pr_lookups": 10,
        "metrics_max_supporting_commits": 50,
        "github_api_transient_retries": 0,
    }
    values.update(overrides)
    return Settings(**values)


def _naive(stamp: datetime) -> datetime:
    return stamp.replace(tzinfo=None) if stamp.tzinfo else stamp


def _sha(char: str) -> str:
    return (char * 40)[:40]


def _seed_repo(settings: Settings, connection: StoredGitHubConnection):
    registry = WorkflowRegistryStore(settings)
    registry.save_entries(
        seed_icp_entries([], now=datetime.now(timezone.utc).isoformat())
    )
    prod_fe = next(
        wf
        for wf in list_all_deployment_workflows()
        if wf.environment == "production" and wf.component == "frontend"
    )
    prod_be = next(
        wf
        for wf in list_all_deployment_workflows()
        if wf.environment == "production" and wf.component == "backend"
    )
    owner, _, name = prod_fe.repository_full_name.partition("/")
    session = get_session_factory()()
    try:
        CataloguePersistenceService().persist_discovered_catalogue(
            session,
            UnifiedRepositoryCatalogue(
                repositories=[
                    CatalogueRepository(
                        id=7310,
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
        repo_id = repo.id
        full_name = repo.full_name
    finally:
        session.close()
    return {
        "registry": registry,
        "prod_fe": prod_fe,
        "prod_be": prod_be,
        "owner": owner,
        "name": name,
        "repo_id": repo_id,
        "full_name": full_name,
    }


def _mark_workflow_runs_complete(repo_id: int, full_name: str, watermark: datetime) -> None:
    session = get_session_factory()()
    try:
        session.add(
            SyncEntityStatus(
                repository_id=repo_id,
                entity_type="workflow_runs",
                completeness="complete",
                last_success_at=datetime.now(timezone.utc),
                last_attempt_at=datetime.now(timezone.utc),
                rows_upserted=1,
            )
        )
        session.add(
            SyncCheckpoint(
                scope_type="repository",
                scope_key=full_name.lower(),
                entity_type="workflow_runs",
                watermark_at=_naive(watermark),
                cursor_json={"incomplete": False},
                updated_at=datetime.now(timezone.utc),
            )
        )
        session.commit()
    finally:
        session.close()


def _add_run(
    repo_id: int,
    *,
    run_id: int,
    sha: str,
    when: datetime,
    path: str,
    branch: str,
    conclusion: str = "success",
) -> None:
    session = get_session_factory()()
    try:
        stamp = _naive(when)
        session.add(
            WorkflowRun(
                github_run_id=run_id,
                repository_id=repo_id,
                head_sha=sha,
                head_branch=branch,
                status="completed",
                conclusion=conclusion,
                path=path,
                created_at=stamp,
                run_started_at=stamp,
                updated_at=stamp,
                completed_at=stamp,
            )
        )
        session.commit()
    finally:
        session.close()


def _add_snapshot(
    repo_id: int,
    sha: str,
    *,
    author: datetime | None,
    committer: datetime | None = None,
    message: str = "feat",
    is_merge: bool = False,
) -> None:
    session = get_session_factory()()
    try:
        session.add(
            CommitSnapshot(
                repository_id=repo_id,
                sha=sha,
                author_date=_naive(author) if author else None,
                committer_date=_naive(committer) if committer else None,
                message_subject=message,
                is_merge_commit=is_merge,
                parent_count=2 if is_merge else 1,
                first_seen_at=datetime.now(timezone.utc),
                last_seen_at=datetime.now(timezone.utc),
                synced_at=datetime.now(timezone.utc),
            )
        )
        session.commit()
    finally:
        session.close()


def _set_compare_cursor(
    full_name: str,
    pairs: list[dict[str, Any]],
    *,
    version: int = 2,
    incomplete: bool = False,
) -> None:
    session = get_session_factory()()
    try:
        repo_id = session.scalar(
            select(Repository.id).where(Repository.full_name == full_name)
        )
        existing = session.scalar(
            select(SyncCheckpoint).where(
                SyncCheckpoint.scope_type == "repository",
                SyncCheckpoint.scope_key == full_name.lower(),
                SyncCheckpoint.entity_type == "commit_snapshots",
            )
        )
        cursor = {
            "version": version,
            "incomplete": incomplete,
            "compare_pairs": pairs,
            "incomplete_pairs": [
                p for p in pairs if p.get("status") in {"pending", "failed", "truncated"}
            ],
        }
        if existing is None:
            session.add(
                SyncCheckpoint(
                    scope_type="repository",
                    scope_key=full_name.lower(),
                    entity_type="commit_snapshots",
                    cursor_json=cursor,
                    watermark_at=datetime.now(timezone.utc),
                    updated_at=datetime.now(timezone.utc),
                )
            )
        else:
            existing.cursor_json = cursor
            existing.updated_at = datetime.now(timezone.utc)
        status = session.scalar(
            select(SyncEntityStatus).where(
                SyncEntityStatus.repository_id == repo_id,
                SyncEntityStatus.entity_type == "commit_snapshots",
            )
        )
        if status is None:
            session.add(
                SyncEntityStatus(
                    repository_id=repo_id,
                    entity_type="commit_snapshots",
                    completeness="partial" if incomplete else "complete",
                    last_success_at=datetime.now(timezone.utc),
                    last_attempt_at=datetime.now(timezone.utc),
                )
            )
        else:
            status.completeness = "partial" if incomplete else "complete"
            status.last_success_at = datetime.now(timezone.utc)
            status.last_attempt_at = datetime.now(timezone.utc)
        session.commit()
    finally:
        session.close()


def _pair(
    prev: str,
    head: str,
    shas: list[str],
    *,
    component: str = "frontend",
    status: str = "complete",
    total: int | None = None,
) -> dict[str, Any]:
    return {
        "previous_sha": prev,
        "head_sha": head,
        "component": component,
        "commit_shas": shas,
        "commits_returned": len(shas),
        "commits_total_reported": total if total is not None else len(shas),
        "comparison_complete": status == "complete",
        "status": status,
    }


def _service(settings: Settings, registry: WorkflowRegistryStore):
    provider = AnalyticsSqliteDataProvider(settings, registry)
    github = MagicMock(spec=GitHubClient)
    github.compare_commits = AsyncMock(
        side_effect=AssertionError("GitHub compare must not be called in SQLite LT mode")
    )
    github.list_commit_pull_requests = AsyncMock(
        side_effect=AssertionError("GitHub PR lookup must not be called in SQLite LT mode")
    )
    github.list_pull_requests = AsyncMock(return_value=([], False))
    github.get_pull_request = AsyncMock(return_value={})
    github.list_pull_request_files = AsyncMock(return_value=([], False))
    github.aclose = AsyncMock()
    live = MagicMock(spec=DeploymentService)
    live.collect_deployment_events = AsyncMock(
        side_effect=AssertionError("Live deployments must not be called in SQLite mode")
    )
    service = EngineeringMetricsService(
        github, settings, deployment_service=live, sqlite_provider=provider
    )
    return service, github, live, provider


@pytest.fixture
def prepared(tmp_path: Path):
    settings = _settings(tmp_path)
    init_db(settings)
    Base.metadata.create_all(bind=get_engine())
    store = CredentialStore(settings)
    connection = store.add_connection(
        StoredGitHubConnection(
            organisation="indiacollab",
            personal_access_token="github_pat_phase73_lt_do_not_leak",
            account_login="octocat",
            membership_verified=True,
        )
    )
    meta = _seed_repo(settings, connection)
    service, github, live, provider = _service(settings, meta["registry"])
    try:
        yield {
            "settings": settings,
            "service": service,
            "github": github,
            "live": live,
            "provider": provider,
            **meta,
        }
    finally:
        shutdown_db()


@pytest.mark.asyncio
async def test_provider_snapshot_pair_and_pr_reads(prepared) -> None:
    repo_id = prepared["repo_id"]
    full_name = prepared["full_name"]
    mid = _sha("c")
    _add_snapshot(
        repo_id,
        mid,
        author=datetime(2024, 6, 4, 12, 0, tzinfo=timezone.utc),
    )
    session = get_session_factory()()
    try:
        session.add(
            CommitPullRequest(
                repository_id=repo_id,
                sha=mid,
                pr_number=42,
                synced_at=datetime.now(timezone.utc),
            )
        )
        session.commit()
    finally:
        session.close()
    _set_compare_cursor(
        full_name,
        [_pair(_sha("a"), _sha("b"), [mid])],
    )

    provider = prepared["provider"]
    repo = provider.get_repository_by_full_name(full_name)
    assert repo is not None
    snaps = provider.list_commit_snapshots(repo_id, shas=[mid])
    assert len(snaps) == 1
    assert snaps[0].sha == mid
    prs = provider.list_commit_pull_requests(repo_id, shas=[mid])
    assert len(prs) == 1
    assert prs[0].pr_number == 42
    outcomes = provider.list_compare_pair_outcomes(repo)
    assert len(outcomes) == 1
    assert outcomes[0].membership_known is True
    assert outcomes[0].commit_shas == [mid]
    snap_fresh = provider.get_commit_snapshots_sync_freshness(repo)
    pr_fresh = provider.get_commit_pull_requests_sync_freshness(repo)
    assert snap_fresh.entity_type == "commit_snapshots"
    assert pr_fresh.entity_type == "commit_pull_requests"
    # Independent: PR entity may be unknown while snapshots complete.
    assert pr_fresh.completeness in {"unknown", "partial", "complete", "failed"}


@pytest.mark.asyncio
async def test_provider_missing_pair_and_v1_unknown(prepared) -> None:
    provider = prepared["provider"]
    repo = provider.get_repository_by_full_name(prepared["full_name"])
    assert repo is not None
    assert provider.get_compare_pair_outcome(
        repo, previous_sha=_sha("a"), head_sha=_sha("b"), component="frontend"
    ) is None

    _set_compare_cursor(
        prepared["full_name"],
        [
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
        version=1,
        incomplete=True,
    )
    outcome = provider.get_compare_pair_outcome(
        repo, previous_sha=_sha("a"), head_sha=_sha("b"), component="frontend"
    )
    assert outcome is not None
    assert outcome.membership_known is False


@pytest.mark.asyncio
async def test_sqlite_lt_single_commit(prepared) -> None:
    fe = prepared["prod_fe"]
    repo_id = prepared["repo_id"]
    base, head, mid = _sha("a"), _sha("b"), _sha("c")
    t0 = datetime(2024, 6, 1, 10, 20, tzinfo=timezone.utc)
    t1 = datetime(2024, 6, 5, 12, 0, tzinfo=timezone.utc)
    _add_run(repo_id, run_id=100, sha=base, when=t0, path=fe.workflow_path, branch=fe.expected_branch)
    _add_run(repo_id, run_id=101, sha=head, when=t1, path=fe.workflow_path, branch=fe.expected_branch)
    _mark_workflow_runs_complete(repo_id, prepared["full_name"], t1)
    _add_snapshot(repo_id, mid, author=datetime(2024, 6, 4, 12, 0, tzinfo=timezone.utc), message="feat: one")
    _set_compare_cursor(prepared["full_name"], [_pair(base, head, [mid])])

    result = await prepared["service"].get_engineering_metrics(
        prepared["owner"], prepared["name"], from_raw="2024-06-01", to_raw="2024-06-08"
    )
    prepared["live"].collect_deployment_events.assert_not_called()
    prepared["github"].compare_commits.assert_not_called()
    lt = result.lead_time_for_changes
    assert lt.available is True
    assert lt.sample_count == 1
    assert lt.median == pytest.approx(24.0)
    assert lt.mean == pytest.approx(24.0)
    assert lt.value == pytest.approx(24.0)


@pytest.mark.asyncio
async def test_sqlite_lt_multiple_commits(prepared) -> None:
    fe = prepared["prod_fe"]
    repo_id = prepared["repo_id"]
    base, head = _sha("a"), _sha("b")
    c1, c2 = _sha("1"), _sha("2")
    t0 = datetime(2024, 6, 1, 8, 30, tzinfo=timezone.utc)
    t1 = datetime(2024, 6, 5, 8, 0, tzinfo=timezone.utc)
    _add_run(repo_id, run_id=110, sha=base, when=t0, path=fe.workflow_path, branch=fe.expected_branch)
    _add_run(repo_id, run_id=111, sha=head, when=t1, path=fe.workflow_path, branch=fe.expected_branch)
    _mark_workflow_runs_complete(repo_id, prepared["full_name"], t1)
    _add_snapshot(repo_id, c1, author=datetime(2024, 6, 3, 8, 0, tzinfo=timezone.utc))
    _add_snapshot(repo_id, c2, author=datetime(2024, 6, 4, 8, 0, tzinfo=timezone.utc))
    _set_compare_cursor(prepared["full_name"], [_pair(base, head, [c1, c2])])

    lt = (
        await prepared["service"].get_engineering_metrics(
            prepared["owner"], prepared["name"], from_raw="2024-06-01", to_raw="2024-06-08"
        )
    ).lead_time_for_changes
    assert lt.sample_count == 2
    assert lt.median == pytest.approx(36.0)
    assert lt.mean == pytest.approx(36.0)


@pytest.mark.asyncio
async def test_sqlite_lt_pr_context_and_optional_failure(prepared) -> None:
    fe = prepared["prod_fe"]
    repo_id = prepared["repo_id"]
    base, head, c1, c2 = _sha("a"), _sha("b"), _sha("1"), _sha("2")
    t0 = datetime(2024, 6, 1, 10, 10, tzinfo=timezone.utc)
    t1 = datetime(2024, 6, 5, 10, 10, tzinfo=timezone.utc)
    _add_run(repo_id, run_id=120, sha=base, when=t0, path=fe.workflow_path, branch=fe.expected_branch)
    _add_run(repo_id, run_id=121, sha=head, when=t1, path=fe.workflow_path, branch=fe.expected_branch)
    _mark_workflow_runs_complete(repo_id, prepared["full_name"], t1)
    _add_snapshot(repo_id, c1, author=datetime(2024, 6, 4, 10, 0, tzinfo=timezone.utc))
    _add_snapshot(repo_id, c2, author=datetime(2024, 6, 4, 12, 0, tzinfo=timezone.utc))
    session = get_session_factory()()
    try:
        session.add(CommitPullRequest(repository_id=repo_id, sha=c1, pr_number=10))
        # c2 has no PR row — optional association failure does not invalidate durations.
        session.commit()
    finally:
        session.close()
    _set_compare_cursor(prepared["full_name"], [_pair(base, head, [c1, c2])])

    lt = (
        await prepared["service"].get_engineering_metrics(
            prepared["owner"], prepared["name"], from_raw="2024-06-01", to_raw="2024-06-08"
        )
    ).lead_time_for_changes
    assert lt.available is True
    assert lt.sample_count == 2
    prs = {tuple(c.associated_pr_numbers) for c in lt.supporting_commits}
    assert (10,) in prs


@pytest.mark.asyncio
async def test_sqlite_lt_baseline_outside_window(prepared) -> None:
    fe = prepared["prod_fe"]
    repo_id = prepared["repo_id"]
    base, head, mid = _sha("a"), _sha("b"), _sha("c")
    t0 = datetime(2024, 5, 1, 10, 0, tzinfo=timezone.utc)
    t1 = datetime(2024, 6, 5, 10, 0, tzinfo=timezone.utc)
    _add_run(repo_id, run_id=130, sha=base, when=t0, path=fe.workflow_path, branch=fe.expected_branch)
    _add_run(repo_id, run_id=131, sha=head, when=t1, path=fe.workflow_path, branch=fe.expected_branch)
    _mark_workflow_runs_complete(repo_id, prepared["full_name"], t1)
    _add_snapshot(repo_id, mid, author=datetime(2024, 6, 4, 10, 0, tzinfo=timezone.utc))
    _set_compare_cursor(prepared["full_name"], [_pair(base, head, [mid])])

    lt = (
        await prepared["service"].get_engineering_metrics(
            prepared["owner"], prepared["name"], from_raw="2024-06-01", to_raw="2024-06-08"
        )
    ).lead_time_for_changes
    assert lt.available is True
    assert lt.deployments_with_baseline == 1
    assert lt.sample_count == 1


@pytest.mark.asyncio
async def test_sqlite_lt_missing_baseline(prepared) -> None:
    fe = prepared["prod_fe"]
    repo_id = prepared["repo_id"]
    head = _sha("b")
    t1 = datetime(2024, 6, 5, 10, 0, tzinfo=timezone.utc)
    _add_run(repo_id, run_id=140, sha=head, when=t1, path=fe.workflow_path, branch=fe.expected_branch)
    _mark_workflow_runs_complete(repo_id, prepared["full_name"], t1)
    _set_compare_cursor(prepared["full_name"], [])

    lt = (
        await prepared["service"].get_engineering_metrics(
            prepared["owner"], prepared["name"], from_raw="2024-06-01", to_raw="2024-06-08"
        )
    ).lead_time_for_changes
    assert lt.deployments_without_baseline == 1
    assert lt.sample_complete is False
    prepared["github"].compare_commits.assert_not_called()


@pytest.mark.asyncio
async def test_sqlite_lt_identical_sha(prepared) -> None:
    fe = prepared["prod_fe"]
    repo_id = prepared["repo_id"]
    sha = _sha("a")
    t0 = datetime(2024, 6, 1, 10, 0, tzinfo=timezone.utc)
    t1 = datetime(2024, 6, 5, 10, 0, tzinfo=timezone.utc)
    _add_run(repo_id, run_id=150, sha=sha, when=t0, path=fe.workflow_path, branch=fe.expected_branch)
    _add_run(repo_id, run_id=151, sha=sha, when=t1, path=fe.workflow_path, branch=fe.expected_branch)
    _mark_workflow_runs_complete(repo_id, prepared["full_name"], t1)
    _set_compare_cursor(
        prepared["full_name"],
        [_pair(sha, sha, [], status="identical_sha", total=0)],
    )

    lt = (
        await prepared["service"].get_engineering_metrics(
            prepared["owner"], prepared["name"], from_raw="2024-06-01", to_raw="2024-06-08"
        )
    ).lead_time_for_changes
    assert lt.sample_count == 0
    assert any(s.comparison_complete for s in lt.supporting_deployments)


@pytest.mark.asyncio
async def test_sqlite_lt_missing_timestamp_and_negative(prepared) -> None:
    fe = prepared["prod_fe"]
    repo_id = prepared["repo_id"]
    base, head = _sha("a"), _sha("b")
    missing, negative = _sha("1"), _sha("2")
    t0 = datetime(2024, 6, 1, 10, 0, tzinfo=timezone.utc)
    t1 = datetime(2024, 6, 5, 10, 0, tzinfo=timezone.utc)
    _add_run(repo_id, run_id=160, sha=base, when=t0, path=fe.workflow_path, branch=fe.expected_branch)
    _add_run(repo_id, run_id=161, sha=head, when=t1, path=fe.workflow_path, branch=fe.expected_branch)
    _mark_workflow_runs_complete(repo_id, prepared["full_name"], t1)
    _add_snapshot(repo_id, missing, author=None)
    _add_snapshot(
        repo_id,
        negative,
        author=datetime(2024, 6, 6, 10, 0, tzinfo=timezone.utc),  # after deploy
    )
    _set_compare_cursor(prepared["full_name"], [_pair(base, head, [missing, negative])])

    lt = (
        await prepared["service"].get_engineering_metrics(
            prepared["owner"], prepared["name"], from_raw="2024-06-01", to_raw="2024-06-08"
        )
    ).lead_time_for_changes
    assert lt.sample_count == 0
    assert all(
        (c.lead_time_hours is None) or c.lead_time_hours >= 0 for c in lt.supporting_commits
    )


@pytest.mark.asyncio
async def test_sqlite_lt_truncated_and_merge_and_duplicate_sha(prepared) -> None:
    fe = prepared["prod_fe"]
    repo_id = prepared["repo_id"]
    base, head = _sha("a"), _sha("b")
    merge_sha = _sha("m")
    t0 = datetime(2024, 6, 1, 10, 0, tzinfo=timezone.utc)
    t1 = datetime(2024, 6, 5, 10, 0, tzinfo=timezone.utc)
    _add_run(repo_id, run_id=170, sha=base, when=t0, path=fe.workflow_path, branch=fe.expected_branch)
    _add_run(repo_id, run_id=171, sha=head, when=t1, path=fe.workflow_path, branch=fe.expected_branch)
    _mark_workflow_runs_complete(repo_id, prepared["full_name"], t1)
    _add_snapshot(
        repo_id,
        merge_sha,
        author=datetime(2024, 6, 4, 10, 0, tzinfo=timezone.utc),
        is_merge=True,
        message="merge",
    )
    _set_compare_cursor(
        prepared["full_name"],
        [_pair(base, head, [merge_sha, merge_sha], status="truncated", total=50)],
    )

    lt = (
        await prepared["service"].get_engineering_metrics(
            prepared["owner"], prepared["name"], from_raw="2024-06-01", to_raw="2024-06-08"
        )
    ).lead_time_for_changes
    assert lt.available is True
    assert lt.sample_count == 1
    assert lt.sample_complete is False
    assert lt.supporting_commits[0].is_merge_commit is True
    assert any("truncated" in w.lower() for w in lt.warnings)


@pytest.mark.asyncio
async def test_sqlite_lt_component_isolation(prepared) -> None:
    fe = prepared["prod_fe"]
    be = prepared["prod_be"]
    repo_id = prepared["repo_id"]
    fe_base, fe_head, fe_mid = _sha("a"), _sha("b"), _sha("c")
    be_sha = _sha("d")
    t_be = datetime(2024, 6, 2, 10, 0, tzinfo=timezone.utc)
    t0 = datetime(2024, 6, 1, 10, 0, tzinfo=timezone.utc)
    t1 = datetime(2024, 6, 5, 10, 0, tzinfo=timezone.utc)
    _add_run(repo_id, run_id=180, sha=fe_base, when=t0, path=fe.workflow_path, branch=fe.expected_branch)
    _add_run(repo_id, run_id=181, sha=be_sha, when=t_be, path=be.workflow_path, branch=be.expected_branch)
    _add_run(repo_id, run_id=182, sha=fe_head, when=t1, path=fe.workflow_path, branch=fe.expected_branch)
    _mark_workflow_runs_complete(repo_id, prepared["full_name"], t1)
    _add_snapshot(repo_id, fe_mid, author=datetime(2024, 6, 4, 10, 0, tzinfo=timezone.utc))
    _set_compare_cursor(
        prepared["full_name"],
        [_pair(fe_base, fe_head, [fe_mid], component="frontend")],
    )

    lt = (
        await prepared["service"].get_engineering_metrics(
            prepared["owner"], prepared["name"], from_raw="2024-06-01", to_raw="2024-06-08"
        )
    ).lead_time_for_changes
    samples = [s for s in lt.supporting_deployments if s.component == "frontend"]
    assert samples
    assert samples[-1].previous_sha == fe_base


@pytest.mark.asyncio
async def test_sqlite_lt_incomplete_production_unavailable(prepared) -> None:
    fe = prepared["prod_fe"]
    repo_id = prepared["repo_id"]
    t1 = datetime(2024, 6, 5, 10, 0, tzinfo=timezone.utc)
    _add_run(
        repo_id,
        run_id=190,
        sha=_sha("b"),
        when=t1,
        path=fe.workflow_path,
        branch=fe.expected_branch,
    )
    session = get_session_factory()()
    try:
        session.add(
            SyncEntityStatus(
                repository_id=repo_id,
                entity_type="workflow_runs",
                completeness="partial",
                last_attempt_at=datetime.now(timezone.utc),
            )
        )
        session.add(
            SyncCheckpoint(
                scope_type="repository",
                scope_key=prepared["full_name"].lower(),
                entity_type="workflow_runs",
                cursor_json={"incomplete": True},
                updated_at=datetime.now(timezone.utc),
            )
        )
        session.commit()
    finally:
        session.close()

    lt = (
        await prepared["service"].get_engineering_metrics(
            prepared["owner"], prepared["name"], from_raw="2024-06-01", to_raw="2024-06-08"
        )
    ).lead_time_for_changes
    assert lt.available is False
    assert lt.value is None


@pytest.mark.asyncio
async def test_sqlite_lt_missing_pair_membership_incomplete(prepared) -> None:
    fe = prepared["prod_fe"]
    repo_id = prepared["repo_id"]
    base, head = _sha("a"), _sha("b")
    t0 = datetime(2024, 6, 1, 10, 0, tzinfo=timezone.utc)
    t1 = datetime(2024, 6, 5, 10, 0, tzinfo=timezone.utc)
    _add_run(repo_id, run_id=200, sha=base, when=t0, path=fe.workflow_path, branch=fe.expected_branch)
    _add_run(repo_id, run_id=201, sha=head, when=t1, path=fe.workflow_path, branch=fe.expected_branch)
    _mark_workflow_runs_complete(repo_id, prepared["full_name"], t1)
    # Snapshots exist but no durable pair membership.
    _add_snapshot(repo_id, _sha("c"), author=datetime(2024, 6, 4, 10, 0, tzinfo=timezone.utc))
    _set_compare_cursor(prepared["full_name"], [])

    lt = (
        await prepared["service"].get_engineering_metrics(
            prepared["owner"], prepared["name"], from_raw="2024-06-01", to_raw="2024-06-08"
        )
    ).lead_time_for_changes
    assert lt.sample_complete is False
    assert any("membership" in w.lower() or "unknown" in w.lower() for w in lt.warnings)


@pytest.mark.asyncio
async def test_flag_off_still_uses_live_path(tmp_path: Path) -> None:
    settings = _settings(tmp_path, analytics_read_from_sqlite=False)
    init_db(settings)
    Base.metadata.create_all(bind=get_engine())
    registry = WorkflowRegistryStore(settings)
    registry.save_entries(seed_icp_entries([], now=datetime.now(timezone.utc).isoformat()))
    provider = AnalyticsSqliteDataProvider(settings, registry)
    github = MagicMock(spec=GitHubClient)
    github.list_pull_requests = AsyncMock(return_value=([], False))
    live = MagicMock(spec=DeploymentService)
    live.collect_deployment_events = AsyncMock(
        return_value=DeploymentCollectionResult(
            configured=False,
            configuration_message="not configured",
            events=[],
            retrieval_succeeded=False,
            requests_used=1,
        )
    )
    service = EngineeringMetricsService(
        github, settings, deployment_service=live, sqlite_provider=provider
    )
    try:
        await service.get_engineering_metrics(
            "acme", "x", from_raw="2024-06-01", to_raw="2024-06-08"
        )
        assert live.collect_deployment_events.await_count == 1
    finally:
        shutdown_db()
