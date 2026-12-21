"""Phase 5.5.3 — normalized CI validation evidence contracts.

No live GitHub Checks API implementation here. Missing evidence is never invented.
Successful CI is not proof that production deployment is safe.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal, Protocol, runtime_checkable

from pydantic import Field, model_validator

from app.change_intelligence.schemas.context import CanonicalContext


class ContinuousIntegrationCheckStatus(StrEnum):
    """Normalized check outcome for risk evaluation."""

    PASSED = "passed"
    FAILED = "failed"
    PENDING = "pending"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"
    MISSING = "missing"


class ContinuousIntegrationCheckRequirement(StrEnum):
    REQUIRED = "required"
    OPTIONAL = "optional"
    UNKNOWN = "unknown"


class ContinuousIntegrationRequirementProvenance(StrEnum):
    """Where the required/optional designation came from."""

    BRANCH_PROTECTION = "branch_protection"
    CONFIGURED_LIST = "configured_list"
    # No configured list or branch protection: every reported check is treated as required.
    ALL_REPORTED = "all_reported"
    PROVIDER_HINT = "provider_hint"
    UNKNOWN = "unknown"
    NOT_CONFIGURED = "not_configured"


class ContinuousIntegrationValidationAvailability(StrEnum):
    AVAILABLE = "available"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"


class ContinuousIntegrationCheckEvidence(CanonicalContext):
    """One normalized CI check / status record."""

    check_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    status: ContinuousIntegrationCheckStatus
    repository_id: str = Field(min_length=1)
    pull_request_number: int | None = Field(default=None, ge=1)
    commit_sha: str | None = None
    expected_commit_sha: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    url: str | None = None
    external_id: str | None = None
    requirement: ContinuousIntegrationCheckRequirement = (
        ContinuousIntegrationCheckRequirement.UNKNOWN
    )
    requirement_provenance: ContinuousIntegrationRequirementProvenance = (
        ContinuousIntegrationRequirementProvenance.UNKNOWN
    )
    workflow_name: str | None = None
    stale_relative_to_head: bool = False
    explanation: str | None = None
    limitations: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _stale_flag(self) -> ContinuousIntegrationCheckEvidence:
        if (
            self.commit_sha
            and self.expected_commit_sha
            and self.commit_sha != self.expected_commit_sha
            and not self.stale_relative_to_head
        ):
            # Mutate in place — returning model_copy from after-validators is
            # ignored during __init__ validation in current Pydantic.
            object.__setattr__(self, "stale_relative_to_head", True)
        return self


class ContinuousIntegrationValidationResult(CanonicalContext):
    """CI validation snapshot for one repository revision and/or PR."""

    schema_version: Literal["5.5.3"] = "5.5.3"
    repository_id: str = Field(min_length=1)
    pull_request_number: int | None = Field(default=None, ge=1)
    head_commit_sha: str | None = None
    availability: ContinuousIntegrationValidationAvailability
    checks: list[ContinuousIntegrationCheckEvidence] = Field(default_factory=list)
    # True only when a required-check name list (or branch protection) was supplied.
    required_checks_configured: bool = False
    required_check_names: list[str] = Field(default_factory=list)
    duplicate_checks_collapsed: int = Field(default=0, ge=0)
    stale_check_count: int = Field(default=0, ge=0)
    analyzed_at: datetime | None = None
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)

    @property
    def has_check_evidence(self) -> bool:
        return bool(self.checks) or self.availability != (
            ContinuousIntegrationValidationAvailability.UNAVAILABLE
        )


@runtime_checkable
class ContinuousIntegrationProvider(Protocol):
    """CI validation evidence source (mock or future live GitHub Checks adapter)."""

    async def get_validation_for_pull_request(
        self,
        repository_id: str,
        pull_request_number: int,
        *,
        expected_commit_sha: str | None = None,
    ) -> ContinuousIntegrationValidationResult: ...

    async def get_validation_for_revision(
        self,
        repository_id: str,
        revision: str,
    ) -> ContinuousIntegrationValidationResult: ...
