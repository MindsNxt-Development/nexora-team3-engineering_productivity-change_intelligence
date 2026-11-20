"""Phase 7.8 — repository / organisation SQLite cutover readiness assessment.

Read-only. Does not trigger sync, mutate flags, or call GitHub.
Completeness is evaluated per entity and metric family independently.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Iterable, Sequence

from app.core.config import Settings
from app.db.models import Repository
from app.services.analytics_sqlite_cutover import (
    describe_cutover_scope,
    uses_sqlite_for_repository,
)
from app.services.analytics_sqlite_provider import (
    ENTITY_COMMIT_PULL_REQUESTS,
    ENTITY_COMMIT_SNAPSHOTS,
    ENTITY_PR_FILES,
    ENTITY_PR_REVIEWS,
    ENTITY_PR_TIMELINE,
    ENTITY_PULL_REQUESTS,
    ENTITY_WORKFLOW_RUNS,
    AnalyticsSqliteDataProvider,
    EntitySyncFreshness,
)
from app.services.dora_workflow_config import (
    ensure_icp_seeds_in_store,
    is_dora_eligible_entry,
)
from app.services.workflow_registry_store import (
    WorkflowRegistryStoreProtocol,
    create_workflow_registry_store,
)

# Metric family → required sync entity types (independent; do not over-require).
METRIC_FAMILY_ENTITIES: dict[str, tuple[str, ...]] = {
    "deployment_frequency": (ENTITY_WORKFLOW_RUNS,),
    "failure_rate": (ENTITY_WORKFLOW_RUNS,),
    "recovery_time": (ENTITY_WORKFLOW_RUNS,),
    "lead_time": (ENTITY_WORKFLOW_RUNS, ENTITY_COMMIT_SNAPSHOTS),
    "open_pr_age": (ENTITY_PULL_REQUESTS,),
    "throughput": (ENTITY_PULL_REQUESTS,),
    "pr_size": (ENTITY_PULL_REQUESTS,),
    "cycle_time": (ENTITY_PULL_REQUESTS, ENTITY_PR_TIMELINE),
    "time_to_first_review": (ENTITY_PULL_REQUESTS, ENTITY_PR_REVIEWS),
    "review_activity": (ENTITY_PULL_REQUESTS, ENTITY_PR_REVIEWS),
    "reopen_summary": (ENTITY_PULL_REQUESTS, ENTITY_PR_TIMELINE),
    "review_request_wait": (ENTITY_PULL_REQUESTS, ENTITY_PR_TIMELINE),
    "code_churn": (ENTITY_PULL_REQUESTS,),
    "file_revisit_rate": (ENTITY_PULL_REQUESTS, ENTITY_PR_FILES),
}

ALL_MIGRATED_FAMILIES: tuple[str, ...] = tuple(METRIC_FAMILY_ENTITIES.keys())

# Proposed operational freshness policy for review (not enforced unless configured).
PROPOSED_MAX_STALENESS_HOURS = 72


@dataclass(frozen=True, slots=True)
class EntityReadiness:
    entity_type: str
    required: bool
    present: bool
    completeness: str
    cursor_incomplete: bool
    last_success_at: datetime | None
    watermark_at: datetime | None
    stale: bool
    ready: bool
    notes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class FamilyReadiness:
    metric_family: str
    ready: bool
    blocking_entities: tuple[str, ...]
    notes: tuple[str, ...] = ()


@dataclass
class RepositoryReadinessReport:
    full_name: str
    owner: str
    repo: str
    in_catalogue: bool
    has_connection_mapping: bool
    organisations: tuple[str, ...]
    dora_workflows_configured: bool
    sqlite_selected_by_cutover: bool
    entities: list[EntityReadiness] = field(default_factory=list)
    families: list[FamilyReadiness] = field(default_factory=list)
    ready_for_requested_families: bool = False
    notes: list[str] = field(default_factory=list)
    cutover_mode: str = "off"

    def summary(self) -> dict[str, object]:
        return {
            "full_name": self.full_name,
            "in_catalogue": self.in_catalogue,
            "has_connection_mapping": self.has_connection_mapping,
            "organisations": list(self.organisations),
            "dora_workflows_configured": self.dora_workflows_configured,
            "sqlite_selected_by_cutover": self.sqlite_selected_by_cutover,
            "cutover_mode": self.cutover_mode,
            "ready_for_requested_families": self.ready_for_requested_families,
            "families": [
                {
                    "metric_family": f.metric_family,
                    "ready": f.ready,
                    "blocking_entities": list(f.blocking_entities),
                    "notes": list(f.notes),
                }
                for f in self.families
            ],
            "notes": list(self.notes),
        }


class AnalyticsCutoverReadinessService:
    """Assess whether a repository may safely use SQLite analytics."""

    def __init__(
        self,
        settings: Settings,
        *,
        provider: AnalyticsSqliteDataProvider | None = None,
        registry_store: WorkflowRegistryStoreProtocol | None = None,
    ) -> None:
        self._settings = settings
        self._registry = registry_store or create_workflow_registry_store(settings)
        self._provider = provider or AnalyticsSqliteDataProvider(
            settings, self._registry
        )

    def _staleness_hours(self) -> int | None:
        return self._settings.analytics_sqlite_max_staleness_hours

    def _is_stale(self, freshness: EntitySyncFreshness, *, now: datetime) -> bool:
        limit = self._staleness_hours()
        if limit is None:
            return False
        if freshness.last_success_at is None:
            return True
        age = (now - freshness.last_success_at).total_seconds() / 3600.0
        return age > float(limit)

    def _entity_ready(
        self,
        freshness: EntitySyncFreshness,
        *,
        required: bool,
        now: datetime,
    ) -> EntityReadiness:
        notes: list[str] = []
        if not required:
            return EntityReadiness(
                entity_type=freshness.entity_type,
                required=False,
                present=freshness.completeness != "unknown",
                completeness=freshness.completeness,
                cursor_incomplete=freshness.cursor_incomplete,
                last_success_at=freshness.last_success_at,
                watermark_at=freshness.watermark_at,
                stale=False,
                ready=True,
                notes=("Not required for the requested metric families.",),
            )
        present = freshness.last_attempt_at is not None or freshness.completeness != "unknown"
        if freshness.completeness == "unknown" and freshness.last_attempt_at is None:
            notes.append("No sync status recorded for this entity.")
        if freshness.completeness == "partial":
            notes.append("Sync completeness is partial.")
        if freshness.completeness == "failed":
            notes.append("Last sync completed as failed.")
        if freshness.cursor_incomplete:
            notes.append("Checkpoint cursor marked incomplete.")
        stale = self._is_stale(freshness, now=now)
        if stale:
            notes.append(
                f"last_success_at exceeds configured staleness "
                f"({self._staleness_hours()}h)."
            )
        elif self._staleness_hours() is None:
            notes.append(
                f"No staleness policy configured "
                f"(proposed review default: {PROPOSED_MAX_STALENESS_HOURS}h)."
            )
        ready = (
            freshness.completeness == "complete"
            and not freshness.cursor_incomplete
            and not stale
        )
        # Empty-complete is still complete — readiness does not require rows.
        return EntityReadiness(
            entity_type=freshness.entity_type,
            required=True,
            present=present,
            completeness=freshness.completeness,
            cursor_incomplete=freshness.cursor_incomplete,
            last_success_at=freshness.last_success_at,
            watermark_at=freshness.watermark_at,
            stale=stale,
            ready=ready,
            notes=tuple(notes),
        )

    def _dora_configured(self, full_name: str) -> bool:
        ensure_icp_seeds_in_store(self._registry)
        return any(
            is_dora_eligible_entry(entry)
            for entry in self._registry.load_entries()
            if entry.repository_full_name.lower() == full_name.lower()
        )

    def assess_repository(
        self,
        owner: str,
        repo: str,
        *,
        metric_families: Sequence[str] | None = None,
        now: datetime | None = None,
    ) -> RepositoryReadinessReport:
        stamp = now or datetime.now(timezone.utc)
        owner_clean = owner.strip()
        repo_clean = repo.strip()
        full_name = f"{owner_clean}/{repo_clean}"
        families = tuple(metric_families or ALL_MIGRATED_FAMILIES)
        required_entities: set[str] = set()
        for family in families:
            required_entities.update(METRIC_FAMILY_ENTITIES.get(family, ()))

        scope = describe_cutover_scope(self._settings)
        repository: Repository | None = None
        orgs: tuple[str, ...] = ()
        has_connection = False
        for candidate in self._provider.list_repositories(
            organisation=None, require_connection=False
        ):
            if candidate.full_name.lower() == full_name.lower():
                repository = candidate
                has_connection = bool(candidate.connection_links)
                orgs = tuple(
                    sorted({link.org_login for link in candidate.organisation_links})
                )
                break

        notes: list[str] = []
        if repository is None:
            notes.append(
                "Repository is not present in the SQLite catalogue — sync and "
                "catalogue persistence are required before SQLite analytics."
            )

        entity_reports: list[EntityReadiness] = []
        entity_by_type: dict[str, EntityReadiness] = {}
        if repository is not None:
            for entity_type in sorted(required_entities):
                freshness = self._provider.get_entity_sync_freshness(
                    repository, entity_type
                )
                report = self._entity_ready(
                    freshness,
                    required=True,
                    now=stamp,
                )
                entity_reports.append(report)
                entity_by_type[entity_type] = report
            # Lead-time also needs durable compare membership when pairs exist —
            # absence of pairs with complete commit_snapshots is still a gate note.
            if ENTITY_COMMIT_SNAPSHOTS in required_entities:
                snapshots = entity_by_type.get(ENTITY_COMMIT_SNAPSHOTS)
                if snapshots and snapshots.ready:
                    # Soft note: compare pairs live inside commit_snapshots cursor.
                    notes.append(
                        "Lead Time additionally requires durable compare-pair "
                        "membership in the commit_snapshots checkpoint cursor."
                    )

        family_reports: list[FamilyReadiness] = []
        for family in families:
            needed = METRIC_FAMILY_ENTITIES.get(family, ())
            blocking = [
                entity
                for entity in needed
                if entity not in entity_by_type or not entity_by_type[entity].ready
            ]
            if repository is None:
                blocking = list(needed) or ["catalogue"]
            family_notes: list[str] = []
            if family in {"deployment_frequency", "failure_rate", "recovery_time", "lead_time"}:
                if repository is not None and not self._dora_configured(full_name):
                    blocking = list(dict.fromkeys([*blocking, "dora_workflow_registry"]))
                    family_notes.append(
                        "No DORA-eligible workflow registry entries for this repository."
                    )
            family_reports.append(
                FamilyReadiness(
                    metric_family=family,
                    ready=not blocking,
                    blocking_entities=tuple(blocking),
                    notes=tuple(family_notes),
                )
            )

        ready = repository is not None and all(f.ready for f in family_reports)
        if not has_connection and repository is not None:
            notes.append(
                "No repository↔connection mapping found; future manual sync may "
                "lack a PAT mapping."
            )

        return RepositoryReadinessReport(
            full_name=full_name,
            owner=owner_clean,
            repo=repo_clean,
            in_catalogue=repository is not None,
            has_connection_mapping=has_connection,
            organisations=orgs,
            dora_workflows_configured=self._dora_configured(full_name)
            if repository is not None
            else False,
            sqlite_selected_by_cutover=uses_sqlite_for_repository(
                self._settings, owner_clean, repo_clean
            ),
            entities=entity_reports,
            families=family_reports,
            ready_for_requested_families=ready,
            notes=notes,
            cutover_mode=scope.mode,
        )

    def assess_repositories(
        self,
        repositories: Iterable[tuple[str, str]],
        *,
        metric_families: Sequence[str] | None = None,
    ) -> list[RepositoryReadinessReport]:
        return [
            self.assess_repository(owner, repo, metric_families=metric_families)
            for owner, repo in repositories
        ]
