"""Phase 7.8 — controlled SQLite analytics cutover helpers.

Global default remains ``analytics_read_from_sqlite=false``. Optional allowlists
scope SQLite reads to explicit repository and/or organisation identities.

Semantics:
- Flag false → live GitHub for every repository (allowlists ignored).
- Flag true + empty allowlists → SQLite for all repositories (full cutover mode;
  only after explicit approval).
- Flag true + non-empty allowlist(s) → SQLite only for matching repositories /
  organisations; all others stay on the live path.

SQLite failures must not silently fall back to GitHub. Mixed live/SQLite
aggregations must be reported explicitly via warnings / data_freshness.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.core.config import Settings

MIXED_SOURCE_WARNING = (
    "Mixed analytics data sources: some repositories in this response used "
    "SQLite-persisted data while others used live GitHub. Values are not a "
    "single-source sample."
)


def _split_csv(raw: str | None) -> frozenset[str]:
    if not raw:
        return frozenset()
    items: set[str] = set()
    for part in str(raw).split(","):
        token = part.strip().lower()
        if token:
            items.add(token)
    return frozenset(items)


def parse_repository_allowlist(settings: Settings) -> frozenset[str]:
    """Normalised ``owner/repo`` identities from settings (lower-case)."""
    return _split_csv(getattr(settings, "analytics_sqlite_repository_allowlist", ""))


def parse_organisation_allowlist(settings: Settings) -> frozenset[str]:
    """Normalised organisation logins from settings (lower-case)."""
    return _split_csv(getattr(settings, "analytics_sqlite_organisation_allowlist", ""))


def allowlists_configured(settings: Settings) -> bool:
    return bool(parse_repository_allowlist(settings) or parse_organisation_allowlist(settings))


def global_sqlite_flag_enabled(settings: Settings) -> bool:
    return bool(settings.analytics_read_from_sqlite)


def uses_sqlite_for_repository(settings: Settings, owner: str, repo: str) -> bool:
    """Whether migrated analytics for this repository should read SQLite."""
    if not global_sqlite_flag_enabled(settings):
        return False
    repos = parse_repository_allowlist(settings)
    orgs = parse_organisation_allowlist(settings)
    if not repos and not orgs:
        # Full cutover mode (flag on, no scope). Operator must set allowlists
        # for controlled rollout.
        return True
    owner_clean = owner.strip().lower()
    repo_clean = repo.strip().lower()
    full_name = f"{owner_clean}/{repo_clean}"
    if full_name in repos:
        return True
    if owner_clean in orgs:
        return True
    return False


def uses_sqlite_catalogue_fully(settings: Settings) -> bool:
    """True when catalogue resolution should be SQLite-only (no live PAT fan-out)."""
    return global_sqlite_flag_enabled(settings) and not allowlists_configured(settings)


def uses_sqlite_org_discovery(settings: Settings, organisation: str) -> bool:
    """Whether organisation repository discovery should use the SQLite catalogue."""
    if not global_sqlite_flag_enabled(settings):
        return False
    if not allowlists_configured(settings):
        return True
    return organisation.strip().lower() in parse_organisation_allowlist(settings)


@dataclass(frozen=True, slots=True)
class CutoverScopeSummary:
    """Operator-facing summary of the active cutover configuration."""

    flag_enabled: bool
    repository_allowlist: tuple[str, ...]
    organisation_allowlist: tuple[str, ...]
    mode: str  # off | scoped | all

    @property
    def rollback_hint(self) -> str:
        if not self.flag_enabled:
            return "Already on live GitHub analytics (flag false)."
        return (
            "Set ANALYTICS_READ_FROM_SQLITE=false (or clear allowlists and keep "
            "flag false) to restore live GitHub analytics without deleting SQLite data."
        )


def describe_cutover_scope(settings: Settings) -> CutoverScopeSummary:
    repos = tuple(sorted(parse_repository_allowlist(settings)))
    orgs = tuple(sorted(parse_organisation_allowlist(settings)))
    flag = global_sqlite_flag_enabled(settings)
    if not flag:
        mode = "off"
    elif repos or orgs:
        mode = "scoped"
    else:
        mode = "all"
    return CutoverScopeSummary(
        flag_enabled=flag,
        repository_allowlist=repos,
        organisation_allowlist=orgs,
        mode=mode,
    )
