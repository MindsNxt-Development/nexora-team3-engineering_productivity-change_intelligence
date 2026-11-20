"""Module 2 Phase 2a — timeline mapper, client, and bounded enrichment tests."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.core.exceptions import (
    GitHubPermissionError,
    GitHubRateLimitError,
    NotFoundError,
)
from app.dependencies import github_client, settings_dependency
from app.main import app
from app.services.credential_store import CredentialStore, StoredGitHubConnection
from app.services.github_integration_service import GitHubIntegrationService
from app.services.timeline_events import (
    SUPPORTED_TIMELINE_EVENTS,
    map_timeline_event,
    map_timeline_events,
    parse_timeline_created_at,
)

PAT = "github_pat_module2_phase2a_timeline_secret"
ORG = "acme-org"
REPO = "alpha"


def _pr(
    number: int,
    *,
    state: str = "open",
    draft: bool = False,
    created: str | None = "2024-06-01T10:00:00Z",
    merged: str | None = None,
    closed: str | None = None,
    user: str | None = "octocat",
) -> dict:
    return {
        "number": number,
        "title": f"PR {number}",
        "body": "body",
        "state": state,
        "draft": draft,
        "user": {"login": user, "avatar_url": "https://avatars.githubusercontent.com/u/1"}
        if user
        else None,
        "created_at": created,
        "updated_at": created,
        "closed_at": closed,
        "merged_at": merged,
        "html_url": f"https://github.com/{ORG}/{REPO}/pull/{number}",
        "base": {"ref": "main", "sha": "b" * 40},
        "head": {"ref": f"feature/{number}", "sha": "a" * 40},
    }


def _detail(number: int) -> dict:
    payload = _pr(
        number,
        state="closed",
        merged="2024-06-05T12:00:00Z",
        closed="2024-06-05T12:00:00Z",
    )
    payload.update(
        {
            "merged": True,
            "mergeable": None,
            "comments": 0,
            "review_comments": 0,
            "commits": 1,
            "additions": 4,
            "deletions": 1,
            "changed_files": 1,
        }
    )
    return payload


def _timeline_event(
    event: str,
    *,
    created_at: str | None = "2024-06-02T12:00:00Z",
    actor: str | None = "alice",
    reviewer: str | None = None,
    team: dict | None = None,
    event_id: int | None = 100,
) -> dict:
    payload: dict = {"event": event, "created_at": created_at, "id": event_id}
    if actor is not None:
        payload["actor"] = {"login": actor}
    if reviewer is not None:
        payload["requested_reviewer"] = {"login": reviewer}
    if team is not None:
        payload["requested_team"] = team
    return payload


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    key = Fernet.generate_key().decode()
    path = tmp_path / "github_connection.enc"
    cfg = Settings(
        credentials_encryption_key=key,
        credentials_file_path=str(path),
        workflow_registry_file_path=str(tmp_path / "deployment_workflow_registry.enc"),
        github_api_timeout_seconds=5.0,
        github_api_transient_retries=0,
        analytics_max_open_prs=10,
        analytics_max_closed_prs=10,
        analytics_max_closed_pages=1,
        analytics_max_detail_fetches=10,
        analytics_max_review_fetches=10,
        analytics_max_timeline_prs=2,
        analytics_max_timeline_pages=2,
    )
    CredentialStore(cfg).save(
        StoredGitHubConnection(
            organisation=ORG,
            personal_access_token=PAT,
            account_login="octocat",
            organisation_name="Acme",
            membership_verified=True,
        )
    )
    return cfg


@pytest.fixture
def client(settings: Settings) -> TestClient:
    app.dependency_overrides[settings_dependency] = lambda: settings
    app.dependency_overrides[github_client] = (
        lambda: GitHubIntegrationService(settings).build_client()
    )
    yield TestClient(app)
    app.dependency_overrides.clear()


# --- Mapper unit tests -------------------------------------------------------


def test_supported_event_types_and_unknown_ignored() -> None:
    assert SUPPORTED_TIMELINE_EVENTS == {
        "ready_for_review",
        "convert_to_draft",
        "reopened",
        "review_requested",
        "review_request_removed",
    }
    for event in SUPPORTED_TIMELINE_EVENTS:
        mapped = map_timeline_event(_timeline_event(event))
        assert mapped is not None
        assert mapped.event_type == event
    assert map_timeline_event(_timeline_event("labeled")) is None
    assert map_timeline_event({"event": "committed", "created_at": "2024-01-01T00:00:00Z"}) is None


def test_missing_optional_fields_and_no_fabricated_timestamp() -> None:
    mapped = map_timeline_event(
        {"event": "ready_for_review", "created_at": "2024-06-02T12:00:00Z"}
    )
    assert mapped is not None
    assert mapped.actor_login is None
    assert mapped.requested_reviewer_login is None
    assert mapped.requested_team_slug is None
    assert mapped.event_id is None

    assert map_timeline_event({"event": "ready_for_review"}) is None
    assert map_timeline_event({"event": "ready_for_review", "created_at": ""}) is None
    assert map_timeline_event({"event": "ready_for_review", "created_at": "not-a-date"}) is None


def test_utc_timestamp_normalization() -> None:
    mapped = map_timeline_event(
        {
            "event": "reopened",
            "created_at": "2024-06-02T08:00:00-04:00",
            "id": 7,
            "actor": {"login": "bob"},
        }
    )
    assert mapped is not None
    assert mapped.created_at == datetime(2024, 6, 2, 12, 0, tzinfo=timezone.utc)
    assert mapped.created_at.tzinfo == timezone.utc

    naive = parse_timeline_created_at("2024-06-02T12:00:00")
    assert naive == datetime(2024, 6, 2, 12, 0, tzinfo=timezone.utc)


def test_review_requested_user_and_team_fields() -> None:
    user_only = map_timeline_event(
        _timeline_event("review_requested", reviewer="carol", team=None)
    )
    assert user_only is not None
    assert user_only.requested_reviewer_login == "carol"
    assert user_only.requested_team_slug is None

    with_team = map_timeline_event(
        _timeline_event(
            "review_requested",
            reviewer=None,
            team={"slug": "platform", "name": "Platform"},
        )
    )
    assert with_team is not None
    assert with_team.requested_team_slug == "platform"
    assert with_team.requested_team_name == "Platform"
    # Non-dict team must not invent structure.
    bad_team = map_timeline_event(
        {
            "event": "review_requested",
            "created_at": "2024-06-02T12:00:00Z",
            "requested_team": "platform",
        }
    )
    assert bad_team is not None
    assert bad_team.requested_team_slug is None


def test_map_timeline_events_filters_unknown() -> None:
    events = map_timeline_events(
        [
            _timeline_event("ready_for_review"),
            _timeline_event("labeled"),
            _timeline_event("convert_to_draft"),
            "not-a-dict",
        ]
    )
    assert [e.event_type for e in events] == ["ready_for_review", "convert_to_draft"]


# --- Client method -----------------------------------------------------------


@pytest.mark.asyncio
async def test_list_issue_timeline_uses_authenticated_request() -> None:
    cfg = Settings(
        credentials_encryption_key=Fernet.generate_key().decode(),
        credentials_file_path="/tmp/unused.enc",
        github_api_transient_retries=0,
    )
    client = GitHubClient(cfg, token="tok")
    response = MagicMock(spec=httpx.Response)
    response.json.return_value = [_timeline_event("ready_for_review")]
    response.headers = {"Link": ""}
    response.status_code = 200

    with patch.object(client, "request", new=AsyncMock(return_value=response)) as req:
        payloads, has_next = await client.list_issue_timeline("o", "r", 42, page=1, per_page=100)

    assert len(payloads) == 1
    assert has_next is False
    req.assert_awaited_once()
    args, kwargs = req.await_args
    assert args[0] == "GET"
    assert args[1] == "/repos/o/r/issues/42/timeline"
    assert kwargs["params"]["per_page"] == 100
    assert kwargs["params"]["page"] == 1


@pytest.mark.asyncio
async def test_list_issue_timeline_link_header_pagination() -> None:
    cfg = Settings(
        credentials_encryption_key=Fernet.generate_key().decode(),
        credentials_file_path="/tmp/unused.enc",
        github_api_transient_retries=0,
    )
    client = GitHubClient(cfg, token="tok")
    response = MagicMock(spec=httpx.Response)
    response.json.return_value = []
    response.headers = {
        "Link": '<https://api.github.com/resource?page=2>; rel="next"'
    }
    response.status_code = 200

    with patch.object(client, "request", new=AsyncMock(return_value=response)):
        _, has_next = await client.list_issue_timeline("o", "r", 1)

    assert has_next is True


# --- Enrichment integration --------------------------------------------------


def test_timeline_enrichment_success_with_events(client: TestClient) -> None:
    open_prs = [_pr(1, created="2024-06-07T00:00:00Z")]
    closed_prs = [
        _pr(
            2,
            state="closed",
            created="2024-06-01T00:00:00Z",
            merged="2024-06-03T00:00:00Z",
            closed="2024-06-03T00:00:00Z",
        )
    ]

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        return (open_prs, False) if state == "open" else (closed_prs, False)

    async def fake_timeline(owner, repo, issue_number, *, page, per_page):
        if issue_number == 2:
            return (
                [
                    _timeline_event("ready_for_review", created_at="2024-06-01T06:00:00Z"),
                    _timeline_event(
                        "review_requested",
                        reviewer="dana",
                        created_at="2024-06-01T07:00:00Z",
                    ),
                ],
                False,
            )
        return ([], False)

    with (
        patch.object(GitHubClient, "list_pull_requests", new=AsyncMock(side_effect=fake_list)),
        patch.object(
            GitHubClient, "get_pull_request", new=AsyncMock(side_effect=lambda o, r, n: _detail(n) if n == 2 else {**_pr(n), "merged": False, "additions": 1, "deletions": 0, "changed_files": 1, "comments": 0, "review_comments": 0, "commits": 1, "mergeable": None})
        ),
        patch.object(
            GitHubClient, "list_pull_request_reviews", new=AsyncMock(return_value=([], False))
        ),
        patch.object(GitHubClient, "list_issue_timeline", new=AsyncMock(side_effect=fake_timeline)),
    ):
        response = client.get(
            f"/api/v1/analytics/repositories/{ORG}/{REPO}/pr-workflow"
            "?from=2024-06-01&to=2024-06-08"
        )

    assert response.status_code == 200
    body = response.json()
    assert PAT not in response.text
    te = body["timeline_enrichment"]
    assert te["enabled"] is True
    assert te["prs_attempted"] == 2
    assert te["prs_succeeded"] == 2
    assert te["prs_failed"] == 0
    assert te["prs_with_events"] == 1
    assert te["prs_without_relevant_events"] == 1
    assert te["timeline_requests_used"] == 2
    assert te["complete"] is True
    # Phase 2b: ready event present → primary cycle-time basis.
    assert body["cycle_time"]["meta"]["basis"] == "ready_for_review"
    assert body["cycle_time"]["primary_count"] == 1
    assert body["cycle_time"]["median_hours"] == 42.0  # ready Jun1 06:00 → merge Jun3
    assert body["throughput"]["count"] == 1


def test_max_timeline_prs_limit(client: TestClient, settings: Settings) -> None:
    settings.analytics_max_timeline_prs = 1
    # One merged + two open → only 1 timeline PR attempted (merged prioritized).
    closed = [
        _pr(
            10,
            state="closed",
            created="2024-06-01T00:00:00Z",
            merged="2024-06-02T00:00:00Z",
            closed="2024-06-02T00:00:00Z",
        )
    ]
    open_prs = [_pr(11), _pr(12)]
    timeline_calls: list[int] = []

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        return (open_prs, False) if state == "open" else (closed, False)

    async def fake_timeline(owner, repo, issue_number, *, page, per_page):
        timeline_calls.append(issue_number)
        return ([], False)

    with (
        patch.object(GitHubClient, "list_pull_requests", new=AsyncMock(side_effect=fake_list)),
        patch.object(
            GitHubClient,
            "get_pull_request",
            new=AsyncMock(side_effect=lambda o, r, n: _detail(n) if n == 10 else {**_pr(n), "merged": False, "additions": 1, "deletions": 0, "changed_files": 1, "comments": 0, "review_comments": 0, "commits": 1, "mergeable": None}),
        ),
        patch.object(
            GitHubClient, "list_pull_request_reviews", new=AsyncMock(return_value=([], False))
        ),
        patch.object(GitHubClient, "list_issue_timeline", new=AsyncMock(side_effect=fake_timeline)),
    ):
        response = client.get(
            f"/api/v1/analytics/repositories/{ORG}/{REPO}/pr-workflow"
            "?from=2024-06-01&to=2024-06-08"
        )

    body = response.json()
    assert body["timeline_enrichment"]["prs_attempted"] == 1
    assert timeline_calls == [10]
    assert body["timeline_enrichment"]["complete"] is False
    assert any("limited" in n.lower() for n in body["timeline_enrichment"]["notes"])


def test_max_timeline_pages_capped(client: TestClient) -> None:
    closed = [
        _pr(
            3,
            state="closed",
            created="2024-06-01T00:00:00Z",
            merged="2024-06-02T00:00:00Z",
            closed="2024-06-02T00:00:00Z",
        )
    ]
    pages_seen: list[int] = []

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        return ([], False) if state == "open" else (closed, False)

    async def fake_timeline(owner, repo, issue_number, *, page, per_page):
        pages_seen.append(page)
        # Always claim another page exists → hits page cap.
        return ([_timeline_event("reopened", event_id=page)], True)

    with (
        patch.object(GitHubClient, "list_pull_requests", new=AsyncMock(side_effect=fake_list)),
        patch.object(GitHubClient, "get_pull_request", new=AsyncMock(return_value=_detail(3))),
        patch.object(
            GitHubClient, "list_pull_request_reviews", new=AsyncMock(return_value=([], False))
        ),
        patch.object(GitHubClient, "list_issue_timeline", new=AsyncMock(side_effect=fake_timeline)),
    ):
        response = client.get(
            f"/api/v1/analytics/repositories/{ORG}/{REPO}/pr-workflow"
            "?from=2024-06-01&to=2024-06-08"
        )

    body = response.json()
    te = body["timeline_enrichment"]
    assert pages_seen == [1, 2]
    assert te["pages_fetched"] == 2
    assert te["pages_capped"] == 1
    assert te["complete"] is False
    assert te["prs_succeeded"] == 1
    assert any("capped" in w.lower() for w in body["warnings"])


def test_per_pr_403_404_does_not_crash_and_not_empty(client: TestClient) -> None:
    closed = [
        _pr(
            4,
            state="closed",
            created="2024-06-01T00:00:00Z",
            merged="2024-06-02T00:00:00Z",
            closed="2024-06-02T00:00:00Z",
        ),
        _pr(
            5,
            state="closed",
            created="2024-06-01T00:00:00Z",
            merged="2024-06-03T00:00:00Z",
            closed="2024-06-03T00:00:00Z",
        ),
    ]

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        return ([], False) if state == "open" else (closed, False)

    async def fake_timeline(owner, repo, issue_number, *, page, per_page):
        if issue_number == 4:
            raise NotFoundError("Issue timeline was not found or is not accessible with this token.")
        if issue_number == 5:
            raise GitHubPermissionError("forbidden for this PR timeline")
        return ([], False)

    with (
        patch.object(GitHubClient, "list_pull_requests", new=AsyncMock(side_effect=fake_list)),
        patch.object(
            GitHubClient, "get_pull_request", new=AsyncMock(side_effect=lambda o, r, n: _detail(n))
        ),
        patch.object(
            GitHubClient, "list_pull_request_reviews", new=AsyncMock(return_value=([], False))
        ),
        patch.object(GitHubClient, "list_issue_timeline", new=AsyncMock(side_effect=fake_timeline)),
    ):
        response = client.get(
            f"/api/v1/analytics/repositories/{ORG}/{REPO}/pr-workflow"
            "?from=2024-06-01&to=2024-06-08"
        )

    assert response.status_code == 200
    body = response.json()
    te = body["timeline_enrichment"]
    assert te["prs_attempted"] == 2
    assert te["prs_failed"] == 2
    assert te["prs_succeeded"] == 0
    assert te["prs_without_relevant_events"] == 0  # failures ≠ empty
    assert te["complete"] is False
    assert any("failed" in w.lower() for w in body["warnings"])
    # Phase 1 metrics still computed.
    assert body["throughput"]["count"] == 2
    assert body["cycle_time"]["meta"]["basis"] == "created_at"


def test_timeline_rate_limit_propagates(client: TestClient) -> None:
    closed = [
        _pr(
            6,
            state="closed",
            created="2024-06-01T00:00:00Z",
            merged="2024-06-02T00:00:00Z",
            closed="2024-06-02T00:00:00Z",
        )
    ]

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        return ([], False) if state == "open" else (closed, False)

    with (
        patch.object(GitHubClient, "list_pull_requests", new=AsyncMock(side_effect=fake_list)),
        patch.object(GitHubClient, "get_pull_request", new=AsyncMock(return_value=_detail(6))),
        patch.object(
            GitHubClient, "list_pull_request_reviews", new=AsyncMock(return_value=([], False))
        ),
        patch.object(
            GitHubClient,
            "list_issue_timeline",
            new=AsyncMock(side_effect=GitHubRateLimitError(retry_after=60)),
        ),
    ):
        response = client.get(
            f"/api/v1/analytics/repositories/{ORG}/{REPO}/pr-workflow"
            "?from=2024-06-01&to=2024-06-08"
        )

    assert response.status_code == 429
    assert response.json()["code"] == "github_rate_limit"


def test_phase1_metrics_unchanged_when_timeline_empty(client: TestClient) -> None:
    closed = [
        _pr(
            7,
            state="closed",
            created="2024-06-01T00:00:00Z",
            merged="2024-06-03T12:00:00Z",
            closed="2024-06-03T12:00:00Z",
        )
    ]

    async def fake_list(owner, repo, *, state, page, per_page, sort, direction):
        return ([], False) if state == "open" else (closed, False)

    with (
        patch.object(GitHubClient, "list_pull_requests", new=AsyncMock(side_effect=fake_list)),
        patch.object(GitHubClient, "get_pull_request", new=AsyncMock(return_value=_detail(7))),
        patch.object(
            GitHubClient, "list_pull_request_reviews", new=AsyncMock(return_value=([], False))
        ),
        patch.object(
            GitHubClient, "list_issue_timeline", new=AsyncMock(return_value=([], False))
        ),
    ):
        response = client.get(
            f"/api/v1/analytics/repositories/{ORG}/{REPO}/pr-workflow"
            "?from=2024-06-01&to=2024-06-08"
        )

    body = response.json()
    assert body["cycle_time"]["median_hours"] == 60.0  # 2.5 days from created→merged
    assert body["cycle_time"]["meta"]["basis"] == "created_at"
    assert body["time_to_first_review"]["meta"]["basis"] == "created_at"
    assert body["timeline_enrichment"]["prs_without_relevant_events"] == 1
    assert body["timeline_enrichment"]["prs_failed"] == 0
    assert body["timeline_enrichment"]["complete"] is True
