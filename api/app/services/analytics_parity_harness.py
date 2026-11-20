"""Phase 7.7 — Live vs SQLite analytics parity comparison harness.

Internal / test-oriented only. Does not change public API contracts, does not
persist credentials, does not trigger sync, and does not enable feature flags.

Use deterministic fixtures for automated tests. ``analytics_sqlite_parity_compare``
is unused; this harness is the supported Phase 7.7 comparison mechanism.
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterable, Mapping, Sequence

from app.schemas.analytics import (
    PrWorkflowAnalyticsResponse,
    UnifiedPrWorkflowAnalyticsResponse,
)
from app.schemas.engineering_metrics import EngineeringMetricsResponse
from app.schemas.organisation_metrics import (
    OrganisationDeploymentHistoryResponse,
    OrganisationEngineeringMetricsResponse,
)
from app.schemas.repository import CatalogueRepository, RepositorySummary
from app.schemas.unified_engineering_metrics import UnifiedEngineeringMetricsResponse

logger = logging.getLogger(__name__)

# Secret-looking tokens must never appear in comparison output.
_SECRET_PATTERNS = (
    re.compile(r"github_pat_[A-Za-z0-9_]+"),
    re.compile(r"ghp_[A-Za-z0-9]+"),
    re.compile(r"gho_[A-Za-z0-9]+"),
    re.compile(r"ghu_[A-Za-z0-9]+"),
    re.compile(r"ghs_[A-Za-z0-9]+"),
    re.compile(r"ghr_[A-Za-z0-9]+"),
)

# Warnings that are expected to differ between live and SQLite paths (class G / F).
_EXPECTED_WARNING_SUBSTRINGS = (
    "analytics_read_from_sqlite",
    "sqlite-persisted",
    "sqlite catalogue",
    "phase 7.",
    "github_requests_used",
    "production deployment fetch window",
    "repository fan-out used up to",
)

# Float fields compared with exact equality unless listed here with a tiny epsilon
# for statistics.fmean / median of hours (IEEE float only — not formula drift).
_FLOAT_EPS = 1e-9


class DiscrepancyClass(str, Enum):
    """Phase 7.7 discrepancy taxonomy."""

    A_CALCULATION = "A_calculation_mismatch"
    B_SOURCE_DATA = "B_source_data_mismatch"
    C_MISSING_SYNC = "C_missing_incomplete_historical_sync"
    D_REPOSITORY_SCOPE = "D_repository_scope_mismatch"
    E_FRESHNESS = "E_freshness_mismatch"
    F_WARNING_COMPLETENESS = "F_warning_completeness_mismatch"
    G_EXPECTED_DOCUMENTED = "G_expected_documented_behaviour"


@dataclass(frozen=True, slots=True)
class ScopeSnapshot:
    """Exact repository scope observed on one side of a comparison."""

    side: str  # "live" | "sqlite"
    organisation: str | None = None
    repository_filter: str | None = None
    full_names: tuple[str, ...] = ()
    archived_included: tuple[str, ...] = ()
    fork_included: tuple[str, ...] = ()
    disabled_included: tuple[str, ...] = ()
    discovery_complete: bool | None = None
    truncated: bool | None = None
    notes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class FieldDiff:
    path: str
    live_value: Any
    sqlite_value: Any
    classification: DiscrepancyClass
    note: str = ""


@dataclass
class ParityReport:
    """Structured live vs SQLite comparison result."""

    metric_family: str
    scope_live: ScopeSnapshot
    scope_sqlite: ScopeSnapshot
    diffs: list[FieldDiff] = field(default_factory=list)
    incomplete_sqlite_notes: list[str] = field(default_factory=list)
    expected_differences: list[FieldDiff] = field(default_factory=list)
    compared_paths: list[str] = field(default_factory=list)

    @property
    def unexpected_diffs(self) -> list[FieldDiff]:
        return [
            d
            for d in self.diffs
            if d.classification
            not in {
                DiscrepancyClass.G_EXPECTED_DOCUMENTED,
                DiscrepancyClass.E_FRESHNESS,
            }
            or (
                d.classification == DiscrepancyClass.E_FRESHNESS
                and d.path.endswith("data_freshness") is False
            )
        ]

    @property
    def parity_confirmed(self) -> bool:
        """True when only expected freshness/warning/documented diffs remain."""
        for diff in self.diffs:
            if diff.classification in {
                DiscrepancyClass.A_CALCULATION,
                DiscrepancyClass.B_SOURCE_DATA,
                DiscrepancyClass.D_REPOSITORY_SCOPE,
            }:
                return False
            if (
                diff.classification == DiscrepancyClass.F_WARNING_COMPLETENESS
                and "sample_complete" in diff.path
            ):
                return False
            if diff.classification == DiscrepancyClass.C_MISSING_SYNC:
                return False
        return True

    def summary(self) -> dict[str, Any]:
        return {
            "metric_family": self.metric_family,
            "parity_confirmed": self.parity_confirmed,
            "live_scope": list(self.scope_live.full_names),
            "sqlite_scope": list(self.scope_sqlite.full_names),
            "diff_count": len(self.diffs),
            "unexpected_count": len(
                [
                    d
                    for d in self.diffs
                    if d.classification
                    in {
                        DiscrepancyClass.A_CALCULATION,
                        DiscrepancyClass.B_SOURCE_DATA,
                        DiscrepancyClass.C_MISSING_SYNC,
                        DiscrepancyClass.D_REPOSITORY_SCOPE,
                    }
                ]
            ),
            "incomplete_sqlite_notes": list(self.incomplete_sqlite_notes),
            "diffs": [
                {
                    "path": d.path,
                    "classification": d.classification.value,
                    "live": redact_secrets(d.live_value),
                    "sqlite": redact_secrets(d.sqlite_value),
                    "note": d.note,
                }
                for d in self.diffs
            ],
        }


def redact_secrets(value: Any) -> Any:
    """Strip PAT-like tokens from comparison payloads (never log secrets)."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        text = value
        for pattern in _SECRET_PATTERNS:
            text = pattern.sub("[REDACTED]", text)
        return text
    if isinstance(value, Mapping):
        return {str(k): redact_secrets(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_secrets(v) for v in value]
    return redact_secrets(str(value))


def scope_from_repository_summaries(
    side: str,
    repositories: Sequence[RepositorySummary | CatalogueRepository],
    *,
    organisation: str | None = None,
    repository_filter: str | None = None,
    discovery_complete: bool | None = None,
    truncated: bool | None = None,
    notes: Iterable[str] = (),
) -> ScopeSnapshot:
    names = tuple(sorted({r.full_name for r in repositories}))
    return ScopeSnapshot(
        side=side,
        organisation=organisation,
        repository_filter=repository_filter,
        full_names=names,
        archived_included=tuple(
            sorted(r.full_name for r in repositories if getattr(r, "archived", False))
        ),
        fork_included=tuple(
            sorted(r.full_name for r in repositories if getattr(r, "fork", False))
        ),
        disabled_included=tuple(
            sorted(r.full_name for r in repositories if getattr(r, "disabled", False))
        ),
        discovery_complete=discovery_complete,
        truncated=truncated,
        notes=tuple(notes),
    )


def _is_expected_warning(text: str) -> bool:
    lowered = text.lower()
    return any(token in lowered for token in _EXPECTED_WARNING_SUBSTRINGS)


def _normalize_warnings(warnings: Sequence[str] | None) -> list[str]:
    cleaned: list[str] = []
    for item in warnings or []:
        text = redact_secrets(str(item)).strip()
        if not text or _is_expected_warning(text):
            continue
        cleaned.append(text)
    return sorted(set(cleaned))


def _values_equal(live: Any, sqlite: Any, *, path: str) -> bool:
    if live is None and sqlite is None:
        return True
    if isinstance(live, float) and isinstance(sqlite, float):
        if math.isnan(live) and math.isnan(sqlite):
            return True
        return abs(live - sqlite) <= _FLOAT_EPS
    if isinstance(live, (int, float)) and isinstance(sqlite, (int, float)):
        return abs(float(live) - float(sqlite)) <= _FLOAT_EPS
    return live == sqlite


def _classify_path(path: str, *, live: Any, sqlite: Any) -> DiscrepancyClass:
    leaf = path.rsplit(".", 1)[-1]
    if leaf == "data_freshness" or path.endswith(".data_freshness"):
        return DiscrepancyClass.E_FRESHNESS
    if "warning" in leaf or path.endswith(".warnings"):
        return DiscrepancyClass.F_WARNING_COMPLETENESS
    if leaf in {"sample_complete", "partial", "reason"}:
        # Incomplete SQLite often surfaces here — callers may reclassify to C.
        return DiscrepancyClass.F_WARNING_COMPLETENESS
    if leaf in {
        "github_requests_used",
        "deployment_requests",
        "churn_requests_used",
        "compares_used",
        "closed_pr_list_requests",
        "pr_detail_requests",
        "pr_file_requests",
        "compare_requests",
        "commit_pr_lookup_requests",
        "transient_retries",
        "deployment_collection_ms",
        "total_duration_ms",
        "churn_discovery_ms",
        "pr_detail_ms",
        "pr_files_ms",
        "max_observed_file_concurrency",
        "max_observed_detail_concurrency",
        "pages_fetched",
        "timeline_requests_used",
        "prs_attempted",
        "prs_succeeded",
    }:
        return DiscrepancyClass.G_EXPECTED_DOCUMENTED
    if leaf in {"connection_id"}:
        return DiscrepancyClass.G_EXPECTED_DOCUMENTED
    if path.startswith("timeline_enrichment."):
        # Live path records HTTP timeline diagnostics; SQLite loads persisted rows.
        return DiscrepancyClass.G_EXPECTED_DOCUMENTED
    return DiscrepancyClass.A_CALCULATION


def _dump_metric_fields(obj: Any, *, prefix: str = "") -> dict[str, Any]:
    """Flatten comparable metric fields from a Pydantic model or mapping."""
    if obj is None:
        return {prefix or "value": None}
    if hasattr(obj, "model_dump"):
        data = obj.model_dump(mode="python")
    elif isinstance(obj, Mapping):
        data = dict(obj)
    else:
        return {prefix or "value": obj}

    out: dict[str, Any] = {}

    def walk(node: Any, path: str) -> None:
        if isinstance(node, Mapping):
            for key, value in node.items():
                child = f"{path}.{key}" if path else str(key)
                walk(value, child)
            return
        if isinstance(node, list):
            # Compare lists as sorted tuples of scalar dumps for stable identity sets;
            # ordered supporting samples compared positionally when all scalars.
            if not node:
                out[path] = []
                return
            if all(not isinstance(item, (Mapping, list)) for item in node):
                out[path] = list(node)
                return
            # For lists of models/dicts, compare length + identity-ish keys only.
            out[f"{path}.__len__"] = len(node)
            for index, item in enumerate(node):
                walk(item, f"{path}[{index}]")
            return
        out[path] = node

    walk(data, prefix)
    return out


_SKIP_PATH_SUFFIXES = (
    "as_of",
    "limits.total_duration_ms",
    "limits.deployment_collection_ms",
    "limits.churn_discovery_ms",
    "limits.pr_detail_ms",
    "limits.pr_files_ms",
    "limits.compare_ms",
    "limits.commit_pr_lookup_ms",
    "total_duration_ms",
    "limits.github_requests_used",
    "limits.deployment_requests",
    "limits.churn_requests_used",
    "limits.compares_used",
    "limits.closed_pr_list_requests",
    "limits.pr_detail_requests",
    "limits.pr_file_requests",
    "limits.compare_requests",
    "limits.commit_pr_lookup_requests",
    "limits.transient_retries",
    "limits.max_observed_file_concurrency",
    "limits.max_observed_detail_concurrency",
    "deployment_limits.github_requests_used",
    "connection_id",
)


def _should_skip_path(path: str) -> bool:
    return any(path.endswith(suffix) for suffix in _SKIP_PATH_SUFFIXES)


def compare_flat_fields(
    live: Mapping[str, Any],
    sqlite: Mapping[str, Any],
    *,
    metric_family: str,
    scope_live: ScopeSnapshot,
    scope_sqlite: ScopeSnapshot,
    incomplete_sqlite_notes: Sequence[str] = (),
) -> ParityReport:
    report = ParityReport(
        metric_family=metric_family,
        scope_live=scope_live,
        scope_sqlite=scope_sqlite,
        incomplete_sqlite_notes=[redact_secrets(n) for n in incomplete_sqlite_notes],
    )
    keys = sorted(set(live) | set(sqlite))
    for path in keys:
        if _should_skip_path(path):
            continue
        live_value = live.get(path)
        sqlite_value = sqlite.get(path)
        report.compared_paths.append(path)
        if _values_equal(live_value, sqlite_value, path=path):
            continue
        if path.endswith("warnings") or path.endswith(".warnings"):
            live_w = _normalize_warnings(
                live_value if isinstance(live_value, list) else [live_value]
            )
            sqlite_w = _normalize_warnings(
                sqlite_value if isinstance(sqlite_value, list) else [sqlite_value]
            )
            if live_w == sqlite_w:
                # Only expected SQLite/live wording differed.
                report.expected_differences.append(
                    FieldDiff(
                        path=path,
                        live_value=live_value,
                        sqlite_value=sqlite_value,
                        classification=DiscrepancyClass.G_EXPECTED_DOCUMENTED,
                        note="Warning wording differs; substantive warnings match after filter.",
                    )
                )
                continue
            classification = DiscrepancyClass.F_WARNING_COMPLETENESS
        else:
            classification = _classify_path(path, live=live_value, sqlite=sqlite_value)
            if incomplete_sqlite_notes and classification in {
                DiscrepancyClass.A_CALCULATION,
                DiscrepancyClass.F_WARNING_COMPLETENESS,
            }:
                # Prefer sync incompleteness over blaming the calculator.
                if any(
                    token in path
                    for token in ("available", "sample_complete", "value", "reason")
                ):
                    classification = DiscrepancyClass.C_MISSING_SYNC

        diff = FieldDiff(
            path=path,
            live_value=live_value,
            sqlite_value=sqlite_value,
            classification=classification,
            note=(
                "SQLite source incomplete/missing"
                if classification == DiscrepancyClass.C_MISSING_SYNC
                else ""
            ),
        )
        if classification in {
            DiscrepancyClass.G_EXPECTED_DOCUMENTED,
            DiscrepancyClass.E_FRESHNESS,
        }:
            report.expected_differences.append(diff)
        report.diffs.append(diff)
    return report


def compare_engineering_metrics(
    live: EngineeringMetricsResponse,
    sqlite: EngineeringMetricsResponse,
    *,
    incomplete_sqlite_notes: Sequence[str] = (),
) -> ParityReport:
    scope_live = ScopeSnapshot(
        side="live",
        organisation=None,
        full_names=(live.repository_full_name,),
    )
    scope_sqlite = ScopeSnapshot(
        side="sqlite",
        organisation=None,
        full_names=(sqlite.repository_full_name,),
    )
    # Exclude nested production_deployments event payloads (identity via metric ids).
    live_dump = _dump_metric_fields(live)
    sqlite_dump = _dump_metric_fields(sqlite)
    for key in list(live_dump):
        if key.startswith("production_deployments"):
            live_dump.pop(key, None)
    for key in list(sqlite_dump):
        if key.startswith("production_deployments"):
            sqlite_dump.pop(key, None)
    return compare_flat_fields(
        live_dump,
        sqlite_dump,
        metric_family="repository_engineering_metrics",
        scope_live=scope_live,
        scope_sqlite=scope_sqlite,
        incomplete_sqlite_notes=incomplete_sqlite_notes,
    )


def compare_pr_workflow(
    live: PrWorkflowAnalyticsResponse,
    sqlite: PrWorkflowAnalyticsResponse,
    *,
    incomplete_sqlite_notes: Sequence[str] = (),
) -> ParityReport:
    scope_live = ScopeSnapshot(
        side="live",
        full_names=(f"{live.owner}/{live.repo}",),
    )
    scope_sqlite = ScopeSnapshot(
        side="sqlite",
        full_names=(f"{sqlite.owner}/{sqlite.repo}",),
    )
    live_dump = _dump_metric_fields(live)
    sqlite_dump = _dump_metric_fields(sqlite)
    # Supporting PR lists can be large; compare aggregate metrics + lengths.
    for key in list(live_dump):
        if key.startswith("pull_requests[") or key.startswith("open_pr_age.buckets["):
            live_dump.pop(key, None)
    for key in list(sqlite_dump):
        if key.startswith("pull_requests[") or key.startswith("open_pr_age.buckets["):
            sqlite_dump.pop(key, None)
    return compare_flat_fields(
        live_dump,
        sqlite_dump,
        metric_family="repository_pr_workflow",
        scope_live=scope_live,
        scope_sqlite=scope_sqlite,
        incomplete_sqlite_notes=incomplete_sqlite_notes,
    )


def compare_repository_scopes(
    live_repos: Sequence[RepositorySummary | CatalogueRepository],
    sqlite_repos: Sequence[RepositorySummary | CatalogueRepository],
    *,
    metric_family: str,
    organisation: str | None = None,
    live_discovery_complete: bool | None = None,
    sqlite_discovery_complete: bool | None = None,
    live_truncated: bool | None = None,
    sqlite_truncated: bool | None = None,
    expect_org_exclusion_rules: bool = False,
) -> ParityReport:
    """Compare repository inclusion sets without forcing org/unified rule equality."""
    scope_live = scope_from_repository_summaries(
        "live",
        live_repos,
        organisation=organisation,
        discovery_complete=live_discovery_complete,
        truncated=live_truncated,
    )
    scope_sqlite = scope_from_repository_summaries(
        "sqlite",
        sqlite_repos,
        organisation=organisation,
        discovery_complete=sqlite_discovery_complete,
        truncated=sqlite_truncated,
    )
    report = ParityReport(
        metric_family=metric_family,
        scope_live=scope_live,
        scope_sqlite=scope_sqlite,
    )
    live_set = set(scope_live.full_names)
    sqlite_set = set(scope_sqlite.full_names)
    report.compared_paths.append("repository_full_names")
    if live_set != sqlite_set:
        only_live = sorted(live_set - sqlite_set)
        only_sqlite = sorted(sqlite_set - live_set)
        note = (
            "Organisation discovery excludes archived/fork/disabled by default; "
            "unified catalogue does not. Do not force identical inclusion."
            if expect_org_exclusion_rules
            else "Repository sets differ between live and SQLite sides."
        )
        report.diffs.append(
            FieldDiff(
                path="repository_full_names",
                live_value=sorted(live_set),
                sqlite_value=sorted(sqlite_set),
                classification=(
                    DiscrepancyClass.G_EXPECTED_DOCUMENTED
                    if expect_org_exclusion_rules
                    and (
                        set(scope_live.archived_included)
                        | set(scope_live.fork_included)
                        | set(scope_live.disabled_included)
                        | set(scope_sqlite.archived_included)
                        | set(scope_sqlite.fork_included)
                        | set(scope_sqlite.disabled_included)
                    )
                    else DiscrepancyClass.D_REPOSITORY_SCOPE
                ),
                note=f"{note} only_live={only_live} only_sqlite={only_sqlite}",
            )
        )
    if (
        live_discovery_complete is not None
        and sqlite_discovery_complete is not None
        and live_discovery_complete != sqlite_discovery_complete
    ):
        report.diffs.append(
            FieldDiff(
                path="discovery_complete",
                live_value=live_discovery_complete,
                sqlite_value=sqlite_discovery_complete,
                classification=DiscrepancyClass.F_WARNING_COMPLETENESS,
            )
        )
    return report


def compare_organisation_engineering(
    live: OrganisationEngineeringMetricsResponse,
    sqlite: OrganisationEngineeringMetricsResponse,
    *,
    incomplete_sqlite_notes: Sequence[str] = (),
) -> ParityReport:
    scope_report = compare_repository_scopes(
        live.eligible_repositories,
        sqlite.eligible_repositories,
        metric_family="organisation_engineering_scope",
        organisation=live.organisation,
        live_discovery_complete=live.scope.repo_list_complete,
        sqlite_discovery_complete=sqlite.scope.repo_list_complete,
    )
    live_dump = _dump_metric_fields(
        {
            "deployment_frequency": live.deployment_frequency,
            "lead_time_for_changes": live.lead_time_for_changes,
            "production_deployment_failure_rate": live.production_deployment_failure_rate,
            "deployment_recovery_time": live.deployment_recovery_time,
            "code_churn": live.code_churn,
            "file_revisit_rate": live.file_revisit_rate,
            "data_freshness": live.data_freshness,
            "rate_limited": live.rate_limited,
        }
    )
    sqlite_dump = _dump_metric_fields(
        {
            "deployment_frequency": sqlite.deployment_frequency,
            "lead_time_for_changes": sqlite.lead_time_for_changes,
            "production_deployment_failure_rate": sqlite.production_deployment_failure_rate,
            "deployment_recovery_time": sqlite.deployment_recovery_time,
            "code_churn": sqlite.code_churn,
            "file_revisit_rate": sqlite.file_revisit_rate,
            "data_freshness": sqlite.data_freshness,
            "rate_limited": sqlite.rate_limited,
        }
    )
    metric_report = compare_flat_fields(
        live_dump,
        sqlite_dump,
        metric_family="organisation_engineering_metrics",
        scope_live=scope_report.scope_live,
        scope_sqlite=scope_report.scope_sqlite,
        incomplete_sqlite_notes=incomplete_sqlite_notes,
    )
    metric_report.diffs.extend(scope_report.diffs)
    return metric_report


def compare_organisation_deployments(
    live: OrganisationDeploymentHistoryResponse,
    sqlite: OrganisationDeploymentHistoryResponse,
) -> ParityReport:
    scope_report = compare_repository_scopes(
        [RepositorySummary.model_validate(r.model_dump()) for r in []],
        [],
        metric_family="organisation_deployments_scope",
        organisation=live.organisation,
        live_discovery_complete=live.discovery_complete,
        sqlite_discovery_complete=sqlite.discovery_complete,
    )
    # Prefer repository result names from deployment responses.
    live_names = tuple(sorted({r.full_name for r in live.repositories}))
    sqlite_names = tuple(sorted({r.full_name for r in sqlite.repositories}))
    scope_live = ScopeSnapshot(
        side="live",
        organisation=live.organisation,
        full_names=live_names,
        discovery_complete=live.discovery_complete,
    )
    scope_sqlite = ScopeSnapshot(
        side="sqlite",
        organisation=sqlite.organisation,
        full_names=sqlite_names,
        discovery_complete=sqlite.discovery_complete,
    )
    live_dump = {
        "total_matched": live.total_matched,
        "completeness.sample_complete": live.completeness.sample_complete,
        "data_freshness": live.data_freshness,
        "rate_limited": live.rate_limited,
        "event_run_ids": sorted(
            {(e.repository_full_name, e.run_id) for e in live.items}
        ),
        "repo_statuses": sorted(
            {(r.full_name, r.status, r.event_count) for r in live.repositories}
        ),
    }
    sqlite_dump = {
        "total_matched": sqlite.total_matched,
        "completeness.sample_complete": sqlite.completeness.sample_complete,
        "data_freshness": sqlite.data_freshness,
        "rate_limited": sqlite.rate_limited,
        "event_run_ids": sorted(
            {(e.repository_full_name, e.run_id) for e in sqlite.items}
        ),
        "repo_statuses": sorted(
            {(r.full_name, r.status, r.event_count) for r in sqlite.repositories}
        ),
    }
    report = compare_flat_fields(
        live_dump,
        sqlite_dump,
        metric_family="organisation_deployments",
        scope_live=scope_live,
        scope_sqlite=scope_sqlite,
    )
    if live_names != sqlite_names:
        report.diffs.append(
            FieldDiff(
                path="repository_full_names",
                live_value=list(live_names),
                sqlite_value=list(sqlite_names),
                classification=DiscrepancyClass.D_REPOSITORY_SCOPE,
            )
        )
    report.diffs.extend(scope_report.diffs)
    return report


def compare_unified_engineering(
    live: UnifiedEngineeringMetricsResponse,
    sqlite: UnifiedEngineeringMetricsResponse,
    *,
    incomplete_sqlite_notes: Sequence[str] = (),
) -> ParityReport:
    scope_report = compare_repository_scopes(
        live.eligible_repositories,
        sqlite.eligible_repositories,
        metric_family="unified_engineering_scope",
        organisation=live.scope.organisation,
        live_discovery_complete=live.scope.catalogue_discovery_complete,
        sqlite_discovery_complete=sqlite.scope.catalogue_discovery_complete,
        live_truncated=live.scope.catalogue_truncated,
        sqlite_truncated=sqlite.scope.catalogue_truncated,
    )
    live_dump = _dump_metric_fields(
        {
            "deployment_frequency": live.deployment_frequency,
            "lead_time_for_changes": live.lead_time_for_changes,
            "production_deployment_failure_rate": live.production_deployment_failure_rate,
            "deployment_recovery_time": live.deployment_recovery_time,
            "code_churn": live.code_churn,
            "file_revisit_rate": live.file_revisit_rate,
            "data_freshness": live.data_freshness,
            "partial": live.partial,
            "sample_complete": live.sample_complete,
            "selected_repository_count": live.scope.selected_repository_count,
        }
    )
    sqlite_dump = _dump_metric_fields(
        {
            "deployment_frequency": sqlite.deployment_frequency,
            "lead_time_for_changes": sqlite.lead_time_for_changes,
            "production_deployment_failure_rate": sqlite.production_deployment_failure_rate,
            "deployment_recovery_time": sqlite.deployment_recovery_time,
            "code_churn": sqlite.code_churn,
            "file_revisit_rate": sqlite.file_revisit_rate,
            "data_freshness": sqlite.data_freshness,
            "partial": sqlite.partial,
            "sample_complete": sqlite.sample_complete,
            "selected_repository_count": sqlite.scope.selected_repository_count,
        }
    )
    metric_report = compare_flat_fields(
        live_dump,
        sqlite_dump,
        metric_family="unified_engineering_metrics",
        scope_live=scope_report.scope_live,
        scope_sqlite=scope_report.scope_sqlite,
        incomplete_sqlite_notes=incomplete_sqlite_notes,
    )
    metric_report.diffs.extend(scope_report.diffs)
    return metric_report


def compare_unified_pr(
    live: UnifiedPrWorkflowAnalyticsResponse,
    sqlite: UnifiedPrWorkflowAnalyticsResponse,
    *,
    incomplete_sqlite_notes: Sequence[str] = (),
) -> ParityReport:
    live_names = tuple(
        sorted({r.full_name for r in live.repository_results if r.full_name != "unknown"})
    )
    sqlite_names = tuple(
        sorted(
            {r.full_name for r in sqlite.repository_results if r.full_name != "unknown"}
        )
    )
    scope_live = ScopeSnapshot(
        side="live",
        organisation=live.scope.organisation,
        full_names=live_names,
        discovery_complete=live.scope.catalogue_discovery_complete,
        truncated=live.scope.catalogue_truncated,
    )
    scope_sqlite = ScopeSnapshot(
        side="sqlite",
        organisation=sqlite.scope.organisation,
        full_names=sqlite_names,
        discovery_complete=sqlite.scope.catalogue_discovery_complete,
        truncated=sqlite.scope.catalogue_truncated,
    )
    live_dump = _dump_metric_fields(
        {
            "open_pr_age": live.open_pr_age,
            "pr_size": live.pr_size,
            "throughput": live.throughput,
            "cycle_time": live.cycle_time,
            "time_to_first_review": live.time_to_first_review,
            "review_activity": live.review_activity,
            "review_request_wait": live.review_request_wait,
            "reopen_summary": live.reopen_summary,
            "data_freshness": live.data_freshness,
            "partial": live.partial,
            "sample_complete": live.sample_complete,
            "selected_repository_count": live.scope.selected_repository_count,
            "pull_requests.__len__": len(live.pull_requests),
        }
    )
    sqlite_dump = _dump_metric_fields(
        {
            "open_pr_age": sqlite.open_pr_age,
            "pr_size": sqlite.pr_size,
            "throughput": sqlite.throughput,
            "cycle_time": sqlite.cycle_time,
            "time_to_first_review": sqlite.time_to_first_review,
            "review_activity": sqlite.review_activity,
            "review_request_wait": sqlite.review_request_wait,
            "reopen_summary": sqlite.reopen_summary,
            "data_freshness": sqlite.data_freshness,
            "partial": sqlite.partial,
            "sample_complete": sqlite.sample_complete,
            "selected_repository_count": sqlite.scope.selected_repository_count,
            "pull_requests.__len__": len(sqlite.pull_requests),
        }
    )
    report = compare_flat_fields(
        live_dump,
        sqlite_dump,
        metric_family="unified_pr_workflow",
        scope_live=scope_live,
        scope_sqlite=scope_sqlite,
        incomplete_sqlite_notes=incomplete_sqlite_notes,
    )
    if live_names != sqlite_names:
        report.diffs.append(
            FieldDiff(
                path="repository_full_names",
                live_value=list(live_names),
                sqlite_value=list(sqlite_names),
                classification=DiscrepancyClass.D_REPOSITORY_SCOPE,
            )
        )
    return report


def classify_incomplete_sync_notes(notes: Sequence[str]) -> list[str]:
    """Return notes that indicate missing/incomplete SQLite sync (class C)."""
    markers = (
        "incomplete",
        "catalogue miss",
        "no workflow_runs sync",
        "partial",
        "failed",
        "not present in the sqlite",
        "cursor marked incomplete",
        "must not fall back",
    )
    out: list[str] = []
    for note in notes:
        text = redact_secrets(str(note))
        lowered = text.lower()
        if any(marker in lowered for marker in markers):
            out.append(text)
    return out


def log_parity_report(report: ParityReport) -> None:
    """Safe structured log — secrets redacted."""
    payload = redact_secrets(report.summary())
    logger.info("analytics_parity_report %s", payload)
