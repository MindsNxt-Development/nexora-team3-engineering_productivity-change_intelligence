"""DORA Discovery Phase 4 — map verified registry entries to deployment configs.

Verified, non-stale registry workflows with reliable environment/component/branch
feed DeploymentService. CI, low-confidence, rejected, stale, and ambiguous
mappings never become deployment configs.
"""

from __future__ import annotations

from app.core.deployment_workflows import (
    DeploymentComponent,
    DeploymentEnvironment,
    DeploymentWorkflowConfig,
    list_all_deployment_workflows,
)
from app.schemas.workflow_registry import WorkflowRegistryEntry
from app.services.workflow_registry_store import (
    WorkflowRegistryStoreProtocol,
    new_registry_id,
)


def _repo_key(owner: str, repo: str) -> str:
    return f"{owner.strip()}/{repo.strip()}".lower()


def _filename_from_path(path: str) -> str:
    cleaned = path.strip().lstrip("/")
    return cleaned.rsplit("/", 1)[-1] if cleaned else cleaned


def has_reliable_dora_mapping(entry: WorkflowRegistryEntry) -> bool:
    """True when env/component/branch can feed NormalizedDeploymentEvent configs."""
    if entry.environment not in ("production", "development"):
        return False
    if entry.component not in ("frontend", "backend"):
        return False
    if not (entry.expected_branch or "").strip():
        return False
    if not (entry.workflow_path or "").strip():
        return False
    return True


def can_auto_verify_high_confidence(entry: WorkflowRegistryEntry) -> bool:
    """Phase 4 auto-verify: HIGH + production + component + branch only.

    MEDIUM stays pending. Development HIGH stays pending for manual confirmation.
    LOW/CI never qualify.
    """
    if entry.status == "rejected":
        return False
    if entry.stale:
        return False
    if entry.source == "icp_seed":
        return False
    if entry.confidence != "high":
        return False
    if entry.classification == "likely_ci":
        return False
    if entry.environment != "production":
        return False
    if entry.component not in ("frontend", "backend"):
        return False
    if not (entry.expected_branch or "").strip():
        return False
    return True


def compute_dora_enabled(entry: WorkflowRegistryEntry) -> bool:
    """Whether this entry may contribute to deployment collection / DORA."""
    if entry.status != "verified":
        return False
    if entry.stale:
        return False
    return has_reliable_dora_mapping(entry)


def is_dora_eligible_entry(entry: WorkflowRegistryEntry) -> bool:
    return bool(entry.dora_enabled) and compute_dora_enabled(entry)


def entry_to_deployment_config(
    entry: WorkflowRegistryEntry,
) -> DeploymentWorkflowConfig | None:
    """Convert an eligible registry entry to DeploymentWorkflowConfig, or None."""
    if not is_dora_eligible_entry(entry):
        return None
    env: DeploymentEnvironment = entry.environment  # type: ignore[assignment]
    component: DeploymentComponent = entry.component  # type: ignore[assignment]
    path = entry.workflow_path.strip()
    return DeploymentWorkflowConfig(
        repository_full_name=entry.repository_full_name,
        workflow_path=path,
        workflow_filename=entry.workflow_filename or _filename_from_path(path),
        workflow_name=entry.workflow_name or entry.workflow_filename or path,
        environment=env,
        component=component,
        expected_branch=(entry.expected_branch or "").strip(),
    )


def seed_icp_entries(
    existing: list[WorkflowRegistryEntry] | None = None,
    *,
    now: str,
) -> list[WorkflowRegistryEntry]:
    """Upsert the four ICP workflows as verified, DORA-enabled seeds."""
    by_key = {
        (item.repository_full_name.strip().lower(), item.workflow_path.strip().lower()): item
        for item in (existing or [])
    }
    for cfg in list_all_deployment_workflows():
        key = (cfg.repository_full_name.lower(), cfg.workflow_path.lower())
        prior = by_key.get(key)
        owner, _, name = cfg.repository_full_name.partition("/")
        by_key[key] = WorkflowRegistryEntry(
            id=prior.id if prior else new_registry_id(),
            repository_full_name=cfg.repository_full_name,
            owner_login=owner,
            repository_name=name,
            workflow_id=prior.workflow_id if prior else None,
            workflow_name=cfg.workflow_name,
            workflow_path=cfg.workflow_path,
            workflow_filename=cfg.workflow_filename,
            environment=cfg.environment,  # type: ignore[arg-type]
            component=cfg.component,  # type: ignore[arg-type]
            expected_branch=cfg.expected_branch,
            status="verified",
            source="icp_seed",
            confidence="high",
            confidence_score=100.0,
            classification="likely_deployment",
            evidence=[
                "Seeded from verified ICP deployment workflow allowlist.",
                "Phase 4: verified registry configurations feed DORA collection.",
            ],
            uncertainty_reasons=[],
            rejection_reasons=[],
            stale=False,
            last_seen_at=now,
            confirmed_at=prior.confirmed_at if prior and prior.confirmed_at else now,
            rejected_at=None,
            updated_at=now,
            dora_enabled=True,
            notes=prior.notes if prior else "ICP seed configuration",
        )
    return list(by_key.values())


def ensure_icp_seeds_in_store(
    store: WorkflowRegistryStoreProtocol,
) -> list[WorkflowRegistryEntry]:
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc).isoformat()
    merged = seed_icp_entries(store.load_entries(), now=now)
    store.save_entries(merged)
    return merged


def workflows_for_repository(
    store: WorkflowRegistryStoreProtocol,
    owner: str,
    repo: str,
) -> tuple[DeploymentWorkflowConfig, ...]:
    """Verified registry workflows for a repository (ICP seeds always present)."""
    entries = ensure_icp_seeds_in_store(store)
    key = _repo_key(owner, repo)
    configs: list[DeploymentWorkflowConfig] = []
    for entry in entries:
        if entry.repository_full_name.lower() != key:
            continue
        config = entry_to_deployment_config(entry)
        if config is not None:
            configs.append(config)
    configs.sort(key=lambda item: (item.environment, item.component, item.workflow_path))
    return tuple(configs)


def is_repository_configured(
    store: WorkflowRegistryStoreProtocol,
    owner: str,
    repo: str,
) -> bool:
    return bool(workflows_for_repository(store, owner, repo))
