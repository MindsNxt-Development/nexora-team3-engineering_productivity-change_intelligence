"""DORA Discovery Phase 2 — read-only workflow classifier tests."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from cryptography.fernet import Fernet

from app.clients.github_client import RepositoryFileContent
from app.core.config import Settings
from app.core.exceptions import GitHubPermissionError, GitHubRateLimitError
from app.schemas.repository import CatalogueRepository
from app.services.deployment_workflow_classifier import DeploymentWorkflowClassifier


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        credentials_encryption_key=Fernet.generate_key().decode(),
        credentials_file_path=str(tmp_path / "github_connection.enc"),
        workflow_registry_file_path=str(tmp_path / "deployment_workflow_registry.enc"),
        discovery_max_workflow_pages=2,
        discovery_workflows_per_page=50,
        discovery_max_yaml_fetches_per_repo=10,
        discovery_max_repositories=10,
        discovery_repo_concurrency=2,
    )


def _classifier(settings: Settings) -> DeploymentWorkflowClassifier:
    return DeploymentWorkflowClassifier(settings)


def _workflow(
    *,
    workflow_id: int = 1,
    name: str,
    path: str,
    state: str = "active",
) -> dict:
    return {"id": workflow_id, "name": name, "path": path, "state": state}


def _file(path: str, text: str) -> RepositoryFileContent:
    return RepositoryFileContent(
        path=path,
        name=path.rsplit("/", 1)[-1],
        sha="sha",
        size=len(text),
        encoding="base64",
        content_base64=None,
        decoded_text=text,
        download_url=None,
        html_url=None,
        type="file",
        raw={},
    )


PRODUCTION_YAML = """
name: Deploy Frontend (Production)
on:
  push:
    branches: [main]
jobs:
  deploy:
    runs-on: ubuntu-latest
    environment:
      name: production
    steps:
      - uses: actions/checkout@v4
      - name: Roll out
        run: kubectl apply -f k8s/frontend
"""

DEVELOPMENT_YAML = """
name: Deploy Backend (dev)
on:
  push:
    branches: [ICP-Dev]
  workflow_dispatch:
jobs:
  deploy-backend:
    runs-on: ubuntu-latest
    environment: development
    steps:
      - uses: actions/checkout@v4
      - run: helm upgrade --install backend ./charts/backend
"""

CI_YAML = """
name: CI
on:
  pull_request:
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: pytest -q
      - run: eslint .
"""

AMBIGUOUS_YAML = """
name: Release helper
on:
  workflow_dispatch:
jobs:
  prepare:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: echo "prepare artifacts"
"""

MALFORMED_YAML = "name: Broken\njobs: [\n  this is not: valid yaml: [["


def test_production_deployment_high_confidence(settings: Settings) -> None:
    result = _classifier(settings).classify_workflow(
        owner_login="indiacollab",
        repository_name="India-collaboration-frontend",
        workflow=_workflow(
            name="Deploy Frontend (Production)",
            path=".github/workflows/production-frontend.yml",
        ),
        yaml_text=PRODUCTION_YAML,
        yaml_fetched=True,
    )
    assert result.confidence == "high"
    assert result.classification == "likely_deployment"
    assert result.suggested_environment == "production"
    assert result.suggested_component == "frontend"
    assert result.expected_branch == "main"
    assert result.dora_enabled is False
    assert any("environment" in e.lower() for e in result.evidence)
    assert any("kubectl" in e.lower() or "deployment-related" in e.lower() for e in result.evidence)
    assert any("ignored" in e.lower() and "success" in e.lower() for e in result.evidence)


def test_staging_environment_suggested(settings: Settings) -> None:
    yaml_text = """
name: Deploy to Staging
on:
  push:
    branches: [staging]
jobs:
  deploy:
    environment: staging
    runs-on: ubuntu-latest
    steps:
      - run: kubectl apply -f k8s/staging
"""
    result = _classifier(settings).classify_workflow(
        owner_login="acme",
        repository_name="app-frontend",
        workflow=_workflow(
            name="Deploy to Staging",
            path=".github/workflows/deploy-staging.yml",
        ),
        yaml_text=yaml_text,
        yaml_fetched=True,
    )
    assert result.suggested_environment == "staging"
    assert result.classification in {"likely_deployment", "possible_deployment"}
    assert result.dora_enabled is False


def test_development_deployment_classified(settings: Settings) -> None:
    result = _classifier(settings).classify_workflow(
        owner_login="indiacollab",
        repository_name="india-collaboration-backend",
        workflow=_workflow(
            name="Deploy Backend (dev)",
            path=".github/workflows/deploy-backend.yml",
        ),
        yaml_text=DEVELOPMENT_YAML,
        yaml_fetched=True,
    )
    assert result.confidence in {"high", "medium"}
    assert result.classification in {"likely_deployment", "possible_deployment"}
    assert result.suggested_environment == "development"
    assert result.suggested_component == "backend"
    assert result.expected_branch == "ICP-Dev"
    assert result.dora_enabled is False


def test_ci_only_workflow_excluded(settings: Settings) -> None:
    result = _classifier(settings).classify_workflow(
        owner_login="acme",
        repository_name="service",
        workflow=_workflow(name="CI", path=".github/workflows/ci.yml"),
        yaml_text=CI_YAML,
        yaml_fetched=True,
    )
    assert result.confidence == "low"
    assert result.classification == "likely_ci"
    assert result.rejection_reasons
    assert result.dora_enabled is False
    assert result.suggested_environment == "unknown"


def test_ambiguous_workflow_requires_confirmation(settings: Settings) -> None:
    result = _classifier(settings).classify_workflow(
        owner_login="acme",
        repository_name="tools",
        workflow=_workflow(
            name="Release helper",
            path=".github/workflows/release-helper.yml",
        ),
        yaml_text=AMBIGUOUS_YAML,
        yaml_fetched=True,
    )
    assert result.confidence in {"medium", "low"}
    assert result.classification in {"possible_deployment", "unclassified", "likely_ci"}
    assert result.dora_enabled is False
    # Must not auto-enable; uncertainty or rejection documented.
    assert result.uncertainty_reasons or result.rejection_reasons


def test_malformed_yaml_recorded(settings: Settings) -> None:
    result = _classifier(settings).classify_workflow(
        owner_login="acme",
        repository_name="svc",
        workflow=_workflow(
            name="Deploy something",
            path=".github/workflows/deploy.yml",
        ),
        yaml_text=MALFORMED_YAML,
        yaml_fetched=True,
    )
    assert result.yaml_parse_error or any(
        "malformed" in r.lower() or "parse" in r.lower()
        for r in result.uncertainty_reasons
    )
    assert result.dora_enabled is False
    # Name still provides deploy signal → not forced to success-based classify.
    assert any("success" in e.lower() and "ignored" in e.lower() for e in result.evidence)


def test_success_alone_never_classifies_as_deployment(settings: Settings) -> None:
    """Even with a vague name, run success is not an input — stays non-enabled."""
    result = _classifier(settings).classify_workflow(
        owner_login="acme",
        repository_name="svc",
        workflow=_workflow(name="Nightly", path=".github/workflows/nightly.yml"),
        yaml_text="on: push\njobs:\n  a:\n    runs-on: ubuntu-latest\n    steps: [{run: echo hi}]\n",
        yaml_fetched=True,
    )
    assert result.dora_enabled is False
    assert result.confidence == "low"
    assert result.classification in {"likely_ci", "unclassified"}


@pytest.mark.asyncio
async def test_discover_repository_permission_failure(settings: Settings) -> None:
    client = MagicMock()
    client.list_workflows = AsyncMock(
        side_effect=GitHubPermissionError("GitHub token lacks repository Actions: Read")
    )
    result = await _classifier(settings).discover_repository(
        client, "acme", "demo", connection_id="c1"
    )
    assert result.workflows == []
    assert result.permission_error
    assert result.discovery_complete is False
    assert "Actions: Read" in (result.permission_error or "")


@pytest.mark.asyncio
async def test_discover_repository_rate_limit(settings: Settings) -> None:
    client = MagicMock()
    client.list_workflows = AsyncMock(
        side_effect=GitHubRateLimitError("GitHub API rate limit exceeded.")
    )
    result = await _classifier(settings).discover_repository(client, "acme", "demo")
    assert result.rate_limited is True
    assert result.workflows == []
    assert result.discovery_complete is False


@pytest.mark.asyncio
async def test_discover_repository_classifies_mixed_workflows(
    settings: Settings,
) -> None:
    client = MagicMock()
    client.list_workflows = AsyncMock(
        return_value=(
            [
                _workflow(
                    workflow_id=1,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                ),
                _workflow(
                    workflow_id=2,
                    name="CI",
                    path=".github/workflows/ci.yml",
                ),
            ],
            False,
            2,
        )
    )

    async def fake_contents(owner, repo, path, *, ref=None):
        if "production" in path:
            return _file(path, PRODUCTION_YAML)
        return _file(path, CI_YAML)

    client.get_repository_file_content = AsyncMock(side_effect=fake_contents)
    result = await _classifier(settings).discover_repository(
        client, "indiacollab", "India-collaboration-frontend", connection_id="c1"
    )
    assert result.workflows_listed == 2
    assert result.yaml_fetches_used == 2
    by_path = {item.workflow_path: item for item in result.workflows}
    prod = by_path[".github/workflows/production-frontend.yml"]
    ci = by_path[".github/workflows/ci.yml"]
    assert prod.confidence == "high"
    assert prod.dora_enabled is False
    assert ci.classification == "likely_ci"
    assert all(item.dora_enabled is False for item in result.workflows)


@pytest.mark.asyncio
async def test_multi_pat_failover_to_second_connection(settings: Settings) -> None:
    integration = MagicMock()
    bad = MagicMock()
    bad.list_workflows = AsyncMock(
        side_effect=GitHubPermissionError("Actions: Read missing")
    )
    bad.aclose = AsyncMock()
    good = MagicMock()
    good.list_workflows = AsyncMock(
        return_value=(
            [
                _workflow(
                    name="Deploy Backend (dev)",
                    path=".github/workflows/deploy-backend.yml",
                )
            ],
            False,
            1,
        )
    )
    good.get_repository_file_content = AsyncMock(
        return_value=_file(
            ".github/workflows/deploy-backend.yml",
            DEVELOPMENT_YAML,
        )
    )
    good.aclose = AsyncMock()

    def build_client_for(connection_id: str):
        return bad if connection_id == "c1" else good

    integration.build_client_for.side_effect = build_client_for
    classifier = DeploymentWorkflowClassifier(settings, integration)
    repo = CatalogueRepository(
        id=1,
        name="india-collaboration-backend",
        full_name="indiacollab/india-collaboration-backend",
        owner_login="indiacollab",
        description=None,
        html_url=None,
        private=True,
        visibility="private",
        default_branch="main",
        language="Python",
        created_at=None,
        updated_at=None,
        pushed_at=None,
        archived=False,
        disabled=False,
        fork=False,
        stargazers_count=0,
        forks_count=0,
        accessible_via=["c1", "c2"],
        organisations=["indiacollab"],
    )
    catalogue = await classifier.discover_catalogue_repositories([repo])
    assert catalogue.processed_repository_count == 1
    item = catalogue.repositories[0]
    assert item.connection_id == "c2"
    assert item.workflows
    assert item.workflows[0].suggested_environment == "development"
    assert item.workflows[0].dora_enabled is False
    bad.aclose.assert_awaited()
    good.aclose.assert_awaited()


@pytest.mark.asyncio
async def test_catalogue_rate_limit_marks_incomplete(settings: Settings) -> None:
    integration = MagicMock()
    client = MagicMock()
    client.list_workflows = AsyncMock(side_effect=GitHubRateLimitError("rate limited"))
    client.aclose = AsyncMock()
    integration.build_client_for.return_value = client
    classifier = DeploymentWorkflowClassifier(settings, integration)
    repo = CatalogueRepository(
        id=2,
        name="svc",
        full_name="acme/svc",
        owner_login="acme",
        description=None,
        html_url=None,
        private=False,
        visibility="public",
        default_branch="main",
        language=None,
        created_at=None,
        updated_at=None,
        pushed_at=None,
        archived=False,
        disabled=False,
        fork=False,
        stargazers_count=0,
        forks_count=0,
        accessible_via=["c9"],
        organisations=["acme"],
    )
    result = await classifier.discover_catalogue_repositories([repo])
    assert result.rate_limited is True
    assert result.discovery_complete is False
    assert result.repositories[0].workflows == []
