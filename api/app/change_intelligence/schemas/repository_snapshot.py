"""Phase 5.1 repository file snapshot contracts.

Analysis-time only. No persistence. Content retrieval is separate from
dependency extraction (Phase 5.3+) and impact traversal.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field, model_validator

from app.change_intelligence.schemas.context import CanonicalContext


class SnapshotFileAvailability(StrEnum):
    """Per-file availability for analysis consumers.

    - available: text content is present and usable as a full snapshot of that path
    - missing: path is known absent (or not found) at the revision; content is null
    - truncated: partial text may be present; must not be treated as complete source
    - binary: non-text payload; content is null
    - unsupported: file exists (content may be present) but language/format is out of
      current analyzer support
    """

    AVAILABLE = "available"
    MISSING = "missing"
    TRUNCATED = "truncated"
    BINARY = "binary"
    UNSUPPORTED = "unsupported"


class SnapshotScopeKind(StrEnum):
    """How the snapshot request selects files.

    selected_paths — only the explicitly requested paths are considered.
    A successful selected_paths result never implies a complete repository tree.
    """

    SELECTED_PATHS = "selected_paths"


class SnapshotResultStatus(StrEnum):
    """Overall outcome of a snapshot request."""

    OK = "ok"
    PARTIAL = "partial"
    REPOSITORY_NOT_FOUND = "repository_not_found"
    REVISION_NOT_FOUND = "revision_not_found"


class RepositorySnapshotRequest(CanonicalContext):
    """Request repository file contents at a single revision.

    Empty ``paths`` with ``scope=selected_paths`` yields an empty file list and
    does **not** claim complete repository coverage.
    """

    repository_id: str = Field(min_length=1)
    revision: str = Field(min_length=1, description="Commit SHA or provider-recognized ref")
    paths: list[str] = Field(default_factory=list)
    scope: SnapshotScopeKind = SnapshotScopeKind.SELECTED_PATHS


class RepositoryFileSnapshot(CanonicalContext):
    """One path at one revision with explicit availability semantics."""

    path: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    availability: SnapshotFileAvailability
    content: str | None = None
    content_truncated: bool = False
    language_hint: str | None = None
    byte_size: int | None = Field(default=None, ge=0)
    sha: str | None = None
    message: str | None = None

    @model_validator(mode="after")
    def validate_content_rules(self) -> RepositoryFileSnapshot:
        if self.availability == SnapshotFileAvailability.MISSING:
            if self.content is not None:
                raise ValueError("missing files must not carry content")
            if self.content_truncated:
                raise ValueError("missing files cannot be marked content_truncated")
        if self.availability == SnapshotFileAvailability.BINARY:
            if self.content is not None:
                raise ValueError("binary files must not carry text content")
        if self.availability == SnapshotFileAvailability.AVAILABLE:
            if self.content is None:
                raise ValueError("available files must include content")
            if self.content_truncated:
                raise ValueError("available files must not be content_truncated")
        if self.availability == SnapshotFileAvailability.TRUNCATED:
            if self.content is None:
                raise ValueError(
                    "truncated files must include partial content; "
                    "do not substitute an empty stand-in for an absent body"
                )
            if not self.content_truncated:
                raise ValueError("truncated availability requires content_truncated=True")
        return self


class SnapshotCoverage(CanonicalContext):
    """Honest coverage for a snapshot result — never invents a full-tree claim."""

    repository_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    scope: SnapshotScopeKind
    paths_requested: list[str] = Field(default_factory=list)
    paths_returned: list[str] = Field(default_factory=list)
    available_paths: list[str] = Field(default_factory=list)
    missing_paths: list[str] = Field(default_factory=list)
    truncated_paths: list[str] = Field(default_factory=list)
    binary_paths: list[str] = Field(default_factory=list)
    unsupported_paths: list[str] = Field(default_factory=list)
    complete_repository_snapshot: bool = False
    limitations: list[str] = Field(default_factory=list)


class RepositorySnapshotResult(CanonicalContext):
    """Provider response for a snapshot request."""

    repository_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    status: SnapshotResultStatus
    files: list[RepositoryFileSnapshot] = Field(default_factory=list)
    coverage: SnapshotCoverage
    message: str | None = None


class InventoryCompleteness(StrEnum):
    """Whether the inventory claims to list every known path at the revision.

    complete — provider asserts the returned path list is the full known inventory
    for that repository revision (still not a claim that analysis covered all files).
    partial — inventory is incomplete or unavailable.
    unavailable — repository or revision unknown.
    """

    COMPLETE = "complete"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"


class RepositoryPathInventoryRequest(CanonicalContext):
    """Request the known repository-relative paths at one revision."""

    repository_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)


class RepositoryPathInventoryResult(CanonicalContext):
    """Deterministic path inventory for one repository revision.

    Distinct from a selected-path snapshot: listing paths does not load file
    contents and does not imply analysis coverage.
    """

    repository_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    status: SnapshotResultStatus
    paths: list[str] = Field(default_factory=list)
    completeness: InventoryCompleteness
    limitations: list[str] = Field(default_factory=list)
    message: str | None = None
