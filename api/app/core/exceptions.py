"""Domain and HTTP-facing exceptions for Module 1."""

from __future__ import annotations


class AppError(Exception):
    """Base application error."""

    def __init__(self, message: str, *, code: str = "app_error") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


class GitHubNotConnectedError(AppError):
    def __init__(self, message: str = "GitHub organisation is not connected.") -> None:
        super().__init__(message, code="github_not_connected")


class GitHubAuthError(AppError):
    def __init__(self, message: str = "GitHub token is invalid, expired, or revoked.") -> None:
        super().__init__(message, code="github_auth_error")


class GitHubPermissionError(AppError):
    def __init__(
        self,
        message: str = (
            "GitHub token lacks the organisation access required for this operation. "
            "Ensure the fine-grained PAT is owned by or authorised for the organisation "
            "and includes Members: Read permission."
        ),
    ) -> None:
        super().__init__(message, code="github_permission_error")


class GitHubOrganisationNotFoundError(AppError):
    def __init__(
        self,
        message: str = (
            "GitHub organisation was not found, or this token cannot see it. "
            "Ensure the fine-grained PAT is authorised for the organisation."
        ),
    ) -> None:
        super().__init__(message, code="github_organisation_not_found")


class GitHubNoEligibleOrganisationError(AppError):
    def __init__(
        self,
        message: str = (
            "No eligible GitHub organisations were found for this token. "
            "The authenticated account must have an active organisation membership "
            "visible to a fine-grained PAT with Organisation → Members: Read."
        ),
    ) -> None:
        super().__init__(message, code="github_no_eligible_organisation")


class GitHubRateLimitError(AppError):
    def __init__(
        self,
        message: str = "GitHub API rate limit exceeded. Try again later.",
        *,
        retry_after: int | None = None,
        reset_at: int | None = None,
    ) -> None:
        super().__init__(message, code="github_rate_limit")
        self.retry_after = retry_after
        self.reset_at = reset_at


class GitHubTimeoutError(AppError):
    def __init__(self, message: str = "GitHub API request timed out. Try again.") -> None:
        super().__init__(message, code="github_timeout")


class GitHubUnavailableError(AppError):
    def __init__(
        self,
        message: str = "GitHub API is temporarily unavailable. Try again later.",
    ) -> None:
        super().__init__(message, code="github_unavailable")


class GitHubValidationError(AppError):
    def __init__(
        self,
        message: str = "GitHub rejected the request as invalid or unprocessable.",
    ) -> None:
        super().__init__(message, code="github_validation_error")


class GitHubAPIError(AppError):
    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message, code="github_api_error")
        self.status_code = status_code


class CredentialEncryptionError(AppError):
    def __init__(
        self,
        message: str = (
            "Credential encryption key is missing or invalid. "
            "Set CREDENTIALS_ENCRYPTION_KEY in api/.env "
            "(generate with: python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\")."
        ),
    ) -> None:
        super().__init__(message, code="credential_encryption_error")


class CredentialStoreError(AppError):
    def __init__(
        self,
        message: str = "Stored GitHub credentials are missing or corrupted. Disconnect and connect again.",
    ) -> None:
        super().__init__(message, code="credential_store_error")


class NotFoundError(AppError):
    def __init__(self, message: str = "Resource not found.") -> None:
        super().__init__(message, code="not_found")


class GitHubConnectionNotFoundError(NotFoundError):
    def __init__(self, message: str = "GitHub connection was not found.") -> None:
        super().__init__(message)
        self.code = "github_connection_not_found"
