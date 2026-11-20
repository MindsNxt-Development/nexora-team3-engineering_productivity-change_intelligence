"""DORA Discovery Phase 3/4/5 — workflow registry orchestration.

Seeds ICP workflows as verified, syncs catalogue-wide discovery into candidates,
supports confirm / edit / reject, auto-verifies HIGH production mappings, and
enables verified registry configs for DORA collection.

Phase 5: stale reconciliation runs only when discovery_status is ``complete``.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from app.core.exceptions import (
    AppError,
    GitHubValidationError,
    NotFoundError,
)
from app.schemas.workflow_discovery import WorkflowClassificationResult
from app.schemas.workflow_registry import (
    DiscoveryStatus,
    WorkflowRegistryEntry,
    WorkflowRegistryEnvironment,
    WorkflowRegistryListResponse,
    WorkflowRegistryStatus,
    WorkflowRegistryUpdateRequest,
)
from app.services.deployment_workflow_classifier import DeploymentWorkflowClassifier
from app.services.discovery_completeness import (
    derive_discovery_status,
    stale_reconciliation_allowed,
)
from app.services.dora_workflow_config import (
    can_auto_verify_high_confidence,
    compute_dora_enabled,
    seed_icp_entries,
)
from app.services.unified_catalogue_service import UnifiedCatalogueService
from app.services.workflow_registry_store import (
    WorkflowRegistryStoreProtocol,
    new_registry_id,
)

logger = logging.getLogger(__name__)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _natural_key(repository_full_name: str, workflow_path: str) -> tuple[str, str]:
    return repository_full_name.strip().lower(), workflow_path.strip().lower()


def _filename_from_path(path: str) -> str:
    cleaned = path.strip().lstrip("/")
    return cleaned.rsplit("/", 1)[-1] if cleaned else cleaned


class WorkflowRegistryService:
    """Configuration registry for deployment workflows (Phase 3)."""

    def __init__(
        self,
        store: WorkflowRegistryStoreProtocol,
        classifier: DeploymentWorkflowClassifier,
        catalogue: UnifiedCatalogueService,
    ) -> None:
        self._store = store
        self._classifier = classifier
        self._catalogue = catalogue

    def ensure_icp_seeds(self, entries: list[WorkflowRegistryEntry] | None = None) -> list[WorkflowRegistryEntry]:
        """Upsert the four ICP workflows as verified, DORA-enabled seeds."""
        current = list(entries) if entries is not None else self._store.load_entries()
        merged = seed_icp_entries(current, now=_utc_now())
        self._store.save_entries(merged)
        return merged

    @staticmethod
    def _with_dora_flag(entry: WorkflowRegistryEntry) -> WorkflowRegistryEntry:
        enabled = compute_dora_enabled(entry)
        if entry.dora_enabled == enabled:
            return entry
        return entry.model_copy(update={"dora_enabled": enabled})

    def _auto_verify_if_eligible(self, entry: WorkflowRegistryEntry) -> WorkflowRegistryEntry:
        """Promote HIGH production candidates with reliable mappings to verified."""
        if entry.status == "verified" and entry.source == "icp_seed":
            return self._with_dora_flag(entry)
        if entry.status == "rejected":
            return entry.model_copy(update={"dora_enabled": False})
        if not can_auto_verify_high_confidence(entry):
            # MEDIUM / incomplete HIGH stay pending; never enable DORA.
            if entry.status == "pending":
                return entry.model_copy(update={"dora_enabled": False})
            return self._with_dora_flag(entry)

        now = _utc_now()
        verified = entry.model_copy(
            update={
                "status": "verified",
                "confirmed_at": now,
                "rejected_at": None,
                "updated_at": now,
                "stale": False,
                "dora_enabled": True,
                "uncertainty_reasons": [
                    reason
                    for reason in entry.uncertainty_reasons
                    if "phase 4" not in reason.lower()
                    and "manual confirmation" not in reason.lower()
                    and "confirmation required" not in reason.lower()
                ]
                + [
                    "Auto-verified (Phase 4): high confidence with production "
                    "environment, component, and branch."
                ],
            }
        )
        return self._with_dora_flag(verified)

    def list_entries(
        self,
        *,
        organisation: str | None = None,
        repository: str | None = None,
        status: WorkflowRegistryStatus | None = None,
    ) -> list[WorkflowRegistryEntry]:
        entries = self.ensure_icp_seeds()
        org = (organisation or "").strip().lower()
        repo = (repository or "").strip().lower()
        filtered: list[WorkflowRegistryEntry] = []
        for entry in entries:
            if org and entry.owner_login.lower() != org and org not in entry.repository_full_name.lower():
                continue
            if repo and entry.repository_full_name.lower() != repo and entry.repository_name.lower() != repo:
                continue
            if status and entry.status != status:
                continue
            filtered.append(entry)
        filtered.sort(
            key=lambda item: (
                0 if item.status == "pending" else 1 if item.status == "verified" else 2,
                item.repository_full_name.lower(),
                item.workflow_path.lower(),
            )
        )
        return filtered

    def get_entry(self, entry_id: str) -> WorkflowRegistryEntry:
        for entry in self.ensure_icp_seeds():
            if entry.id == entry_id:
                return entry
        raise NotFoundError("Workflow registry entry was not found.")

    def _replace_entry(
        self,
        entries: list[WorkflowRegistryEntry],
        updated: WorkflowRegistryEntry,
    ) -> list[WorkflowRegistryEntry]:
        out: list[WorkflowRegistryEntry] = []
        found = False
        for item in entries:
            if item.id == updated.id:
                out.append(updated)
                found = True
            else:
                out.append(item)
        if not found:
            raise NotFoundError("Workflow registry entry was not found.")
        self._store.save_entries(out)
        return out

    def update_entry(
        self,
        entry_id: str,
        payload: WorkflowRegistryUpdateRequest,
    ) -> WorkflowRegistryEntry:
        entries = self.ensure_icp_seeds()
        current = next((item for item in entries if item.id == entry_id), None)
        if current is None:
            raise NotFoundError("Workflow registry entry was not found.")

        data = current.model_dump()
        if payload.workflow_name is not None:
            data["workflow_name"] = payload.workflow_name.strip() or current.workflow_name
        if payload.workflow_path is not None:
            path = payload.workflow_path.strip().lstrip("/")
            if not path:
                raise GitHubValidationError("workflow_path cannot be empty.")
            # Prevent colliding with another entry's natural key.
            new_key = _natural_key(current.repository_full_name, path)
            for item in entries:
                if item.id != current.id and _natural_key(
                    item.repository_full_name, item.workflow_path
                ) == new_key:
                    raise GitHubValidationError(
                        "Another registry entry already uses this repository and workflow path."
                    )
            data["workflow_path"] = path
            data["workflow_filename"] = _filename_from_path(path)
        if payload.environment is not None:
            data["environment"] = payload.environment
        if payload.component is not None:
            data["component"] = payload.component
        if payload.expected_branch is not None:
            branch = payload.expected_branch.strip()
            data["expected_branch"] = branch or None
        if payload.notes is not None:
            data["notes"] = payload.notes
        data["updated_at"] = _utc_now()
        updated = WorkflowRegistryEntry.model_validate(data)
        # Editing a rejected entry returns it to pending for re-review.
        if updated.status == "rejected" and (
            payload.environment is not None
            or payload.component is not None
            or payload.expected_branch is not None
            or payload.workflow_path is not None
        ):
            updated = updated.model_copy(
                update={
                    "status": "pending",
                    "rejected_at": None,
                    "rejection_reasons": [],
                }
            )
        updated = self._auto_verify_if_eligible(updated)
        updated = self._with_dora_flag(updated)
        self._replace_entry(entries, updated)
        return updated

    def confirm_entry(self, entry_id: str) -> WorkflowRegistryEntry:
        entries = self.ensure_icp_seeds()
        current = next((item for item in entries if item.id == entry_id), None)
        if current is None:
            raise NotFoundError("Workflow registry entry was not found.")
        if current.status == "rejected":
            raise GitHubValidationError(
                "Rejected workflows cannot be confirmed directly; edit and re-review first."
            )
        if current.environment == "unknown":
            raise GitHubValidationError(
                "Set environment (production, development, or staging) before confirming."
            )
        if current.environment in {"production", "development"}:
            if current.component not in {"frontend", "backend"}:
                raise GitHubValidationError(
                    "Set component (frontend or backend) before confirming for DORA."
                )
            if not (current.expected_branch or "").strip():
                raise GitHubValidationError(
                    "Set expected_branch before confirming for DORA."
                )
        now = _utc_now()
        dora_ready = (
            current.environment in {"production", "development"}
            and current.component in {"frontend", "backend"}
            and bool((current.expected_branch or "").strip())
        )
        updated = current.model_copy(
            update={
                "status": "verified",
                "confirmed_at": now,
                "rejected_at": None,
                "updated_at": now,
                "stale": False,
                "dora_enabled": dora_ready,
                "uncertainty_reasons": [
                    reason
                    for reason in current.uncertainty_reasons
                    if "confirmation required" not in reason.lower()
                    and "phase 4" not in reason.lower()
                ]
                + (
                    [
                        "Manually confirmed; verified registry configuration feeds DORA collection."
                    ]
                    if dora_ready
                    else [
                        "Manually confirmed, but staging/unknown mappings do not feed DORA."
                    ]
                ),
            }
        )
        updated = self._with_dora_flag(updated)
        self._replace_entry(entries, updated)
        return updated

    def reject_entry(self, entry_id: str, *, reason: str | None = None) -> WorkflowRegistryEntry:
        entries = self.ensure_icp_seeds()
        current = next((item for item in entries if item.id == entry_id), None)
        if current is None:
            raise NotFoundError("Workflow registry entry was not found.")
        if current.source == "icp_seed":
            raise GitHubValidationError(
                "ICP seed workflows cannot be rejected; they remain verified configuration seeds."
            )
        now = _utc_now()
        rejection = [reason.strip()] if reason and reason.strip() else ["Rejected by operator."]
        updated = current.model_copy(
            update={
                "status": "rejected",
                "rejected_at": now,
                "confirmed_at": None,
                "updated_at": now,
                "dora_enabled": False,
                "rejection_reasons": rejection,
            }
        )
        self._replace_entry(entries, updated)
        return updated

    @staticmethod
    def _should_ingest_candidate(candidate: WorkflowClassificationResult) -> bool:
        if candidate.classification == "likely_ci":
            return False
        if candidate.classification in {"likely_deployment", "possible_deployment"}:
            return True
        # Ambiguous unclassified with deploy-ish score still goes pending for review.
        return candidate.confidence in {"high", "medium"}

    def _upsert_from_candidate(
        self,
        entries: list[WorkflowRegistryEntry],
        candidate: WorkflowClassificationResult,
        *,
        seen_keys: set[tuple[str, str]],
    ) -> list[WorkflowRegistryEntry]:
        path = (candidate.workflow_path or "").strip()
        if not path:
            return entries
        key = _natural_key(candidate.repository_full_name, path)
        seen_keys.add(key)
        env: WorkflowRegistryEnvironment = (
            candidate.suggested_environment
            if candidate.suggested_environment in {"production", "development", "staging", "unknown"}
            else "unknown"
        )
        now = _utc_now()
        existing = next(
            (
                item
                for item in entries
                if _natural_key(item.repository_full_name, item.workflow_path) == key
            ),
            None,
        )
        if existing and existing.source == "icp_seed":
            # Refresh sighting metadata only; keep verified ICP seed mappings.
            updated = existing.model_copy(
                update={
                    "workflow_id": candidate.workflow_id or existing.workflow_id,
                    "last_seen_at": now,
                    "stale": False,
                    "updated_at": now,
                    "evidence": list(
                        dict.fromkeys([*existing.evidence, *candidate.evidence])
                    )[:20],
                    "dora_enabled": True,
                    "status": "verified",
                }
            )
            return [
                self._with_dora_flag(updated) if item.id == existing.id else item
                for item in entries
            ]

        if existing and existing.status == "rejected":
            # Keep rejected — never re-enable for DORA from discovery alone.
            updated = existing.model_copy(
                update={
                    "workflow_id": candidate.workflow_id or existing.workflow_id,
                    "last_seen_at": now,
                    "stale": False,
                    "updated_at": now,
                    "confidence": candidate.confidence,
                    "confidence_score": candidate.confidence_score,
                    "classification": candidate.classification,
                    "evidence": candidate.evidence,
                    "uncertainty_reasons": candidate.uncertainty_reasons,
                    "dora_enabled": False,
                }
            )
            return [
                updated if item.id == existing.id else item for item in entries
            ]

        if existing:
            # Refresh discovery fields. Verified discovered entries stay verified
            # unless mappings become unreliable; HIGH production may auto-verify.
            status = existing.status
            if status != "verified":
                status = "pending"
            refreshed = existing.model_copy(
                update={
                    "workflow_id": candidate.workflow_id or existing.workflow_id,
                    "workflow_name": candidate.workflow_name or existing.workflow_name,
                    "last_seen_at": now,
                    "stale": False,
                    "updated_at": now,
                    "confidence": candidate.confidence,
                    "confidence_score": candidate.confidence_score,
                    "classification": candidate.classification,
                    "evidence": candidate.evidence,
                    "uncertainty_reasons": list(candidate.uncertainty_reasons),
                    "status": status,
                    # Keep operator-edited mappings; only fill gaps from suggestions.
                    "environment": existing.environment
                    if existing.environment != "unknown"
                    else env,
                    "component": existing.component or candidate.suggested_component,
                    "expected_branch": existing.expected_branch or candidate.expected_branch,
                }
            )
            if refreshed.status == "pending":
                if candidate.confidence == "medium":
                    refreshed = refreshed.model_copy(
                        update={
                            "uncertainty_reasons": list(
                                dict.fromkeys(
                                    [
                                        *refreshed.uncertainty_reasons,
                                        "Medium-confidence candidates require manual confirmation.",
                                    ]
                                )
                            ),
                            "dora_enabled": False,
                        }
                    )
                elif candidate.confidence == "high" and refreshed.environment != "production":
                    refreshed = refreshed.model_copy(
                        update={
                            "uncertainty_reasons": list(
                                dict.fromkeys(
                                    [
                                        *refreshed.uncertainty_reasons,
                                        "High-confidence non-production candidates require "
                                        "manual confirmation before DORA use.",
                                    ]
                                )
                            ),
                            "dora_enabled": False,
                        }
                    )
            refreshed = self._auto_verify_if_eligible(refreshed)
            return [
                refreshed if item.id == existing.id else item for item in entries
            ]

        if not self._should_ingest_candidate(candidate):
            return entries

        pending = WorkflowRegistryEntry(
            id=new_registry_id(),
            repository_full_name=candidate.repository_full_name,
            owner_login=candidate.owner_login,
            repository_name=candidate.repository_name,
            workflow_id=candidate.workflow_id,
            workflow_name=candidate.workflow_name,
            workflow_path=path,
            workflow_filename=_filename_from_path(path),
            environment=env,
            component=candidate.suggested_component,
            expected_branch=candidate.expected_branch,
            status="pending",
            source="discovered",
            confidence=candidate.confidence,
            confidence_score=candidate.confidence_score,
            classification=candidate.classification,
            evidence=candidate.evidence,
            uncertainty_reasons=list(candidate.uncertainty_reasons)
            + (
                ["Medium-confidence candidates require manual confirmation."]
                if candidate.confidence == "medium"
                else (
                    [
                        "High-confidence non-production candidates require "
                        "manual confirmation before DORA use."
                    ]
                    if candidate.confidence == "high" and env != "production"
                    else (
                        ["Manual confirmation required before DORA use."]
                        if candidate.confidence != "high"
                        else []
                    )
                )
            ),
            rejection_reasons=[],
            stale=False,
            last_seen_at=now,
            confirmed_at=None,
            rejected_at=None,
            updated_at=now,
            dora_enabled=False,
            notes=None,
        )
        pending = self._auto_verify_if_eligible(pending)
        return [*entries, pending]

    async def refresh_from_discovery(
        self,
        *,
        organisation: str | None = None,
        repository: str | None = None,
    ) -> WorkflowRegistryListResponse:
        """Run catalogue-wide discovery, upsert candidates, optionally reconcile stale.

        Empty organisation/repository filters discover the full unified catalogue
        (still bounded by configured discovery limits). Stale reconciliation and
        ``dora_enabled`` clearing run only when ``discovery_status == complete``.
        """
        entries = self.ensure_icp_seeds()
        warnings: list[str] = []
        skip_reasons: list[str] = []
        failure_reasons: list[str] = []
        discovery_ran = True
        discovery_complete = False
        discovery_truncated = False
        discovery_rate_limited = False
        discovery_status: DiscoveryStatus = "failed"
        catalogue_total = 0
        repositories_inspected = 0
        repositories_skipped = 0
        repositories_failed = 0
        workflows_discovered = 0
        yaml_files_inspected = 0
        stale_reconciliation_performed = False
        hard_failure = False

        try:
            catalogue = await self._catalogue.get_catalogue()
            raw_warnings = getattr(catalogue, "warnings", None)
            warnings.extend(raw_warnings if isinstance(raw_warnings, list) else [])
            catalogue_total = len(catalogue.repositories)
            # MagicMock attrs are truthy — only trust real bools from catalogue.
            raw_complete = getattr(catalogue, "discovery_complete", True)
            raw_truncated = getattr(catalogue, "truncated", False)
            catalogue_complete = (
                raw_complete if isinstance(raw_complete, bool) else True
            )
            catalogue_truncated = (
                raw_truncated if isinstance(raw_truncated, bool) else False
            )
            if not catalogue_complete or catalogue_truncated:
                warnings.append(
                    "Unified repository catalogue discovery is incomplete or truncated; "
                    "workflow discovery cannot be reported as complete."
                )

            discovery = await self._classifier.discover_catalogue_repositories(
                catalogue.repositories,
                organisation=organisation,
                repository=repository,
            )
            discovery_truncated = discovery.truncated
            discovery_rate_limited = discovery.rate_limited
            warnings.extend(discovery.warnings)
            skip_reasons.extend(discovery.skip_reasons)
            failure_reasons.extend(discovery.failure_reasons)
            repositories_inspected = discovery.repositories_inspected or sum(
                1 for item in discovery.repositories if item.outcome == "inspected"
            )
            repositories_skipped = discovery.repositories_skipped or sum(
                1 for item in discovery.repositories if item.outcome == "skipped"
            )
            repositories_failed = discovery.repositories_failed or sum(
                1 for item in discovery.repositories if item.outcome == "failed"
            )
            workflows_discovered = discovery.workflows_discovered or sum(
                item.workflows_listed
                for item in discovery.repositories
                if item.outcome == "inspected"
            )
            yaml_files_inspected = discovery.yaml_files_inspected or sum(
                item.yaml_fetches_used
                for item in discovery.repositories
                if item.outcome == "inspected"
            )
            if not discovery.skip_reasons and repositories_skipped:
                skip_reasons.extend(
                    f"{item.repository_full_name}: {item.outcome_reason}"
                    for item in discovery.repositories
                    if item.outcome == "skipped" and item.outcome_reason
                )
            if not discovery.failure_reasons and repositories_failed:
                failure_reasons.extend(
                    f"{item.repository_full_name}: {item.outcome_reason}"
                    for item in discovery.repositories
                    if item.outcome == "failed" and item.outcome_reason
                )

            discovery_status = derive_discovery_status(
                catalogue_complete=catalogue_complete,
                catalogue_truncated=catalogue_truncated,
                discovery=discovery,
                hard_failure=False,
            )
            # Backward-compatible boolean: true only for Phase 5 complete.
            discovery_complete = discovery_status == "complete"

            # Upsert only from successfully inspected repositories.
            # Failed/skipped repos must never be treated as "no workflows".
            seen_keys: set[tuple[str, str]] = set()
            inspected_repos: set[str] = set()
            for repo_result in discovery.repositories:
                if repo_result.outcome != "inspected":
                    continue
                inspected_repos.add(repo_result.repository_full_name.strip().lower())
                for candidate in repo_result.workflows:
                    entries = self._upsert_from_candidate(
                        entries, candidate, seen_keys=seen_keys
                    )

            if stale_reconciliation_allowed(discovery_status):
                # Exact discovery scope is the inspected repository set from this run.
                # Classifier org matching uses owner_login OR organisations[]; relying on
                # owner_login alone would skip stale reconciliation for membership-matched
                # repos and incorrectly diverge from discovery scope. Out-of-scope orgs/repos
                # are preserved because they are absent from inspected_repos.
                refreshed: list[WorkflowRegistryEntry] = []
                for entry in entries:
                    if entry.source == "icp_seed":
                        refreshed.append(entry)
                        continue
                    if entry.repository_full_name.strip().lower() not in inspected_repos:
                        refreshed.append(entry)
                        continue
                    key = _natural_key(entry.repository_full_name, entry.workflow_path)
                    if key not in seen_keys:
                        refreshed.append(
                            entry.model_copy(
                                update={
                                    "stale": True,
                                    "dora_enabled": False,
                                    "updated_at": _utc_now(),
                                    "uncertainty_reasons": list(
                                        dict.fromkeys(
                                            [
                                                *entry.uncertainty_reasons,
                                                "Workflow was not found in the latest complete "
                                                "discovery (possible rename or removal).",
                                            ]
                                        )
                                    ),
                                }
                            )
                        )
                    else:
                        refreshed.append(entry)
                entries = refreshed
                stale_reconciliation_performed = True
            else:
                warnings.append(
                    f"Stale reconciliation skipped because discovery_status={discovery_status}; "
                    "verified DORA configurations are preserved."
                )

            self._store.save_entries(entries)
        except AppError as exc:
            hard_failure = True
            discovery_status = "failed"
            discovery_complete = False
            warnings.append(exc.message)
            failure_reasons.append(exc.message)
        except Exception as exc:  # noqa: BLE001
            hard_failure = True
            discovery_status = "failed"
            discovery_complete = False
            logger.exception("Workflow registry discovery refresh failed")
            msg = str(exc) or exc.__class__.__name__
            warnings.append(msg)
            failure_reasons.append(msg)

        if hard_failure:
            discovery_status = "failed"

        return self._to_list_response(
            entries,
            organisation=organisation,
            repository=repository,
            discovery_ran=discovery_ran,
            discovery_complete=discovery_complete,
            discovery_truncated=discovery_truncated,
            discovery_rate_limited=discovery_rate_limited,
            discovery_status=discovery_status,
            catalogue_total=catalogue_total,
            repositories_inspected=repositories_inspected,
            repositories_skipped=repositories_skipped,
            repositories_failed=repositories_failed,
            workflows_discovered=workflows_discovered,
            yaml_files_inspected=yaml_files_inspected,
            skip_reasons=skip_reasons,
            failure_reasons=failure_reasons,
            stale_reconciliation_performed=stale_reconciliation_performed,
            warnings=warnings,
        )

    def get_registry_snapshot(
        self,
        *,
        organisation: str | None = None,
        repository: str | None = None,
        status: WorkflowRegistryStatus | None = None,
    ) -> WorkflowRegistryListResponse:
        entries = self.list_entries(
            organisation=organisation, repository=repository, status=status
        )
        return self._to_list_response(
            entries,
            discovery_ran=False,
            discovery_complete=False,
            discovery_truncated=False,
            discovery_rate_limited=False,
            discovery_status=None,
            warnings=[],
        )

    def _to_list_response(
        self,
        entries: list[WorkflowRegistryEntry],
        *,
        discovery_ran: bool,
        discovery_complete: bool,
        discovery_truncated: bool,
        discovery_rate_limited: bool,
        warnings: list[str],
        organisation: str | None = None,
        repository: str | None = None,
        status: WorkflowRegistryStatus | None = None,
        discovery_status: DiscoveryStatus | None = None,
        catalogue_total: int = 0,
        repositories_inspected: int = 0,
        repositories_skipped: int = 0,
        repositories_failed: int = 0,
        workflows_discovered: int = 0,
        yaml_files_inspected: int = 0,
        skip_reasons: list[str] | None = None,
        failure_reasons: list[str] | None = None,
        stale_reconciliation_performed: bool = False,
    ) -> WorkflowRegistryListResponse:
        # When called from refresh, filter the saved set for response visibility.
        visible = entries
        if organisation or repository or status:
            org = (organisation or "").strip().lower()
            repo = (repository or "").strip().lower()
            visible = []
            for entry in entries:
                if org and entry.owner_login.lower() != org and org not in entry.repository_full_name.lower():
                    continue
                if repo and entry.repository_full_name.lower() != repo and entry.repository_name.lower() != repo:
                    continue
                if status and entry.status != status:
                    continue
                visible.append(entry)

        return WorkflowRegistryListResponse(
            entries=visible,
            verified_count=sum(1 for item in visible if item.status == "verified"),
            pending_count=sum(1 for item in visible if item.status == "pending"),
            rejected_count=sum(1 for item in visible if item.status == "rejected"),
            stale_count=sum(1 for item in visible if item.stale),
            icp_seed_count=sum(1 for item in visible if item.source == "icp_seed"),
            discovery_ran=discovery_ran,
            discovery_complete=discovery_complete,
            discovery_truncated=discovery_truncated,
            discovery_rate_limited=discovery_rate_limited,
            discovery_status=discovery_status,
            catalogue_total=catalogue_total,
            repositories_inspected=repositories_inspected,
            repositories_skipped=repositories_skipped,
            repositories_failed=repositories_failed,
            workflows_discovered=workflows_discovered,
            yaml_files_inspected=yaml_files_inspected,
            skip_reasons=list(dict.fromkeys(skip_reasons or [])),
            failure_reasons=list(dict.fromkeys(failure_reasons or [])),
            stale_reconciliation_performed=stale_reconciliation_performed,
            dora_uses_registry=True,
            warnings=list(dict.fromkeys(warnings)),
        )
