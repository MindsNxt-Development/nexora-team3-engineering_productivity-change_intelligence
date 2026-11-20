"""Verified ICP deployment workflow configuration for Module 3 Phase 3a.

Only explicitly listed workflows are treated as deployment events.
CI, lint, test, and unrelated workflows are never inferred as deployments.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

DeploymentEnvironment = Literal["development", "production"]
DeploymentComponent = Literal["frontend", "backend"]


@dataclass(frozen=True, slots=True)
class DeploymentWorkflowConfig:
    """One verified GitHub Actions deployment workflow."""

    repository_full_name: str
    workflow_path: str
    workflow_filename: str
    workflow_name: str
    environment: DeploymentEnvironment
    component: DeploymentComponent
    expected_branch: str

    @property
    def owner(self) -> str:
        return self.repository_full_name.split("/", 1)[0]

    @property
    def repo(self) -> str:
        return self.repository_full_name.split("/", 1)[1]


# Exact verified ICP workflows (inspection of indiacollab frontend/backend repos).
_ICP_DEPLOYMENT_WORKFLOWS: tuple[DeploymentWorkflowConfig, ...] = (
    DeploymentWorkflowConfig(
        repository_full_name="indiacollab/India-collaboration-frontend",
        workflow_path=".github/workflows/deploy-frontend.yml",
        workflow_filename="deploy-frontend.yml",
        workflow_name="Deploy Frontend (dev)",
        environment="development",
        component="frontend",
        expected_branch="ICP-dev",
    ),
    DeploymentWorkflowConfig(
        repository_full_name="indiacollab/India-collaboration-frontend",
        workflow_path=".github/workflows/production-frontend.yml",
        workflow_filename="production-frontend.yml",
        workflow_name="Deploy Frontend (Production)",
        environment="production",
        component="frontend",
        expected_branch="main",
    ),
    DeploymentWorkflowConfig(
        repository_full_name="indiacollab/india-collaboration-backend",
        workflow_path=".github/workflows/deploy-backend.yml",
        workflow_filename="deploy-backend.yml",
        workflow_name="Deploy Backend (dev)",
        environment="development",
        component="backend",
        expected_branch="ICP-Dev",
    ),
    DeploymentWorkflowConfig(
        repository_full_name="indiacollab/india-collaboration-backend",
        workflow_path=".github/workflows/production-backend.yml",
        workflow_filename="production-backend.yml",
        workflow_name="Deploy Backend (Production)",
        environment="production",
        component="backend",
        expected_branch="main",
    ),
)


def _repo_key(owner: str, repo: str) -> str:
    return f"{owner.strip()}/{repo.strip()}".lower()


def list_all_deployment_workflows() -> tuple[DeploymentWorkflowConfig, ...]:
    return _ICP_DEPLOYMENT_WORKFLOWS


def get_deployment_workflows_for_repository(
    owner: str,
    repo: str,
) -> tuple[DeploymentWorkflowConfig, ...]:
    """Return configured deployment workflows for a repository, or empty if unconfigured."""
    key = _repo_key(owner, repo)
    return tuple(
        cfg
        for cfg in _ICP_DEPLOYMENT_WORKFLOWS
        if cfg.repository_full_name.lower() == key
    )


def is_repository_configured(owner: str, repo: str) -> bool:
    return bool(get_deployment_workflows_for_repository(owner, repo))


def filter_workflows(
    workflows: tuple[DeploymentWorkflowConfig, ...],
    *,
    environment: DeploymentEnvironment | None = None,
    component: DeploymentComponent | None = None,
) -> tuple[DeploymentWorkflowConfig, ...]:
    selected = workflows
    if environment is not None:
        selected = tuple(w for w in selected if w.environment == environment)
    if component is not None:
        selected = tuple(w for w in selected if w.component == component)
    return selected
