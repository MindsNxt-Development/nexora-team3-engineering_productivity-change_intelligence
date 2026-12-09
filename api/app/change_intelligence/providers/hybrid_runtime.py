"""Fail-closed hybrid GitHub client resolution for Change Intelligence.

Hybrid mode never silently falls back to mock GitHub. Missing credentials or
repository configuration raise ``HybridConfigurationError``.
"""

from __future__ import annotations

from app.change_intelligence.providers.github_live_mapping import normalize_full_name
from app.change_intelligence.providers.hybrid_mapping import (
    HybridPrTaskMapping,
    parse_hybrid_pr_task_mapping,
)
from app.clients.github_client import GitHubClient
from app.core.config import Settings, get_settings
from app.core.exceptions import (
    CredentialEncryptionError,
    CredentialStoreError,
    GitHubNotConnectedError,
)
from app.services.credential_store import CONNECTION_STATUS_CONNECTED
from app.services.github_integration_service import GitHubIntegrationService


class HybridConfigurationError(Exception):
    """Hybrid mode is selected but cannot start safely.

    Kept independent of ``core.errors`` to avoid a providers↔core import cycle.
    Exposed to HTTP as 422 via the dedicated FastAPI handler.
    """

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.code = "ci_hybrid_misconfigured"
        self.message = message


def require_hybrid_repository(settings: Settings | None = None) -> str:
    """Return normalized ``owner/repo`` or raise."""
    resolved = settings or get_settings()
    raw = (resolved.ci_hybrid_repository or "").strip()
    if not raw:
        raise HybridConfigurationError(
            "Hybrid mode requires CI_HYBRID_REPOSITORY (owner/name). "
            "Configure the dedicated private test repository before enabling hybrid."
        )
    try:
        return normalize_full_name(raw)
    except ValueError as exc:
        raise HybridConfigurationError(
            f"CI_HYBRID_REPOSITORY must be owner/name: {exc}"
        ) from exc


def require_hybrid_github_client(
    settings: Settings | None = None,
    integration: GitHubIntegrationService | None = None,
) -> GitHubClient:
    """Build a live GitHubClient from the encrypted credential store.

    Prefers the stored connection whose organisation matches
    ``CI_HYBRID_REPOSITORY``'s owner so multi-PAT stores do not silently use
    the wrong organisation token. Raises ``HybridConfigurationError`` when
    credentials or repository config are missing — never returns a mock-backed
    substitute.
    """
    resolved = settings or get_settings()
    repository = require_hybrid_repository(resolved)
    owner = repository.split("/", 1)[0]
    owner_key = owner.casefold()
    service = integration or GitHubIntegrationService(resolved)
    try:
        connections = service._load_connections()
    except (CredentialStoreError, CredentialEncryptionError) as exc:
        raise HybridConfigurationError(
            "Hybrid mode could not read GitHub credentials from the secure store. "
            f"Detail: {exc}"
        ) from exc

    if not connections:
        raise HybridConfigurationError(
            "Hybrid mode requires a connected GitHub organisation (encrypted PAT). "
            "Connect GitHub in Engineering Productivity before enabling CI_DATA_MODE=hybrid."
        )

    def _matches_owner(item) -> bool:
        org_login = (item.organisation or "").strip().casefold()
        account_login = (item.account_login or "").strip().casefold()
        owner_type = (getattr(item, "owner_type", None) or "organisation").strip().casefold()
        if org_login == owner_key:
            return True
        # Personal-account connections may also match via authenticated login.
        if owner_type == "user" and account_login == owner_key:
            return True
        return False

    matching = [
        item
        for item in connections
        if _matches_owner(item)
        and (item.status or CONNECTION_STATUS_CONNECTED) == CONNECTION_STATUS_CONNECTED
    ]
    selected = matching[0] if matching else None
    if selected is None:
        # Fall back to the primary connection only when its organisation is empty
        # (legacy single-connection payloads) — never cross-wire a different owner.
        try:
            primary = service._load_connection()
        except (CredentialStoreError, CredentialEncryptionError) as exc:
            raise HybridConfigurationError(
                "Hybrid mode could not read GitHub credentials from the secure store. "
                f"Detail: {exc}"
            ) from exc
        if primary is not None and not (primary.organisation or "").strip():
            selected = primary
        else:
            owners = sorted(
                {
                    (item.organisation or "").strip()
                    for item in connections
                    if (item.organisation or "").strip()
                }
            )
            raise HybridConfigurationError(
                "Hybrid mode requires an encrypted PAT connection for repository owner "
                f"'{owner}' (from CI_HYBRID_REPOSITORY={repository}). "
                "The owner may be a GitHub organisation or a personal account. "
                f"Connected owners: {owners or ['(none)']}. "
                "Connect the matching owner — do not rely on another owner's token."
            )

    try:
        return GitHubClient(
            resolved,
            token=selected.personal_access_token,
            organisation=(selected.organisation or "").strip() or owner,
        )
    except GitHubNotConnectedError as exc:
        raise HybridConfigurationError(
            "Hybrid mode requires a connected GitHub organisation (encrypted PAT). "
            "Connect GitHub in Engineering Productivity before enabling CI_DATA_MODE=hybrid. "
            f"Detail: {exc}"
        ) from exc


def assert_hybrid_github_client(client: GitHubClient | None) -> GitHubClient:
    """Guard used by hybrid provider factories — no silent mock fallback."""
    if client is None:
        raise HybridConfigurationError(
            "Hybrid mode requires a live GitHubClient. "
            "Passing github_client=None is not allowed (no mock GitHub fallback)."
        )
    return client


def require_hybrid_pr_task_mapping(
    settings: Settings | None = None,
    *,
    raw: str | None = None,
) -> HybridPrTaskMapping:
    """Parse ``CI_HYBRID_PR_TASK_MAP`` or raise ``HybridConfigurationError`` (HTTP 422)."""
    resolved = settings or get_settings()
    text = resolved.ci_hybrid_pr_task_map if raw is None else raw
    try:
        return parse_hybrid_pr_task_mapping(text)
    except ValueError as exc:
        raise HybridConfigurationError(
            f"Hybrid mode CI_HYBRID_PR_TASK_MAP is invalid: {exc}"
        ) from exc
