"""Phase 5.3.1 structural dependency extraction contracts.

Separate from RepositoryImpactAnalysisResult. No impact findings, risk scores,
or graph traversal. Imports are syntactic until a later resolution phase.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import Field

from app.change_intelligence.schemas.context import CanonicalContext
from app.change_intelligence.schemas.dependency_graph import DependencyGraph
from app.change_intelligence.schemas.impact import (
    CodeSymbol,
    ImportDependency,
    SymbolReference,
)


class ModuleKind(StrEnum):
    PACKAGE = "package"
    REGULAR_MODULE = "regular_module"
    SCRIPT = "script"
    AMBIGUOUS = "ambiguous"
    UNSUPPORTED = "unsupported"


class ExtractionStatus(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    FAILED = "failed"
    REPOSITORY_NOT_FOUND = "repository_not_found"
    REVISION_NOT_FOUND = "revision_not_found"


class ExtractionFileErrorCategory(StrEnum):
    SYNTAX_ERROR = "syntax_error"
    UNICODE_ERROR = "unicode_error"
    VALUE_ERROR = "value_error"
    RECURSION_ERROR = "recursion_error"
    SIZE_LIMIT = "size_limit"
    SKIPPED_MISSING = "skipped_missing"
    SKIPPED_TRUNCATED = "skipped_truncated"
    SKIPPED_BINARY = "skipped_binary"
    SKIPPED_UNSUPPORTED = "skipped_unsupported"
    SKIPPED_NON_PYTHON = "skipped_non_python"
    # Dependency manifests / config / metadata — not AST source, not a coverage gap.
    SKIPPED_METADATA = "skipped_metadata"
    SKIPPED_EMPTY = "skipped_empty"
    PARSE_FAILED = "parse_failed"


class CodeModule(CanonicalContext):
    module_id: str = Field(min_length=1)
    path: str = Field(min_length=1)
    kind: ModuleKind
    package_name: str | None = None
    parent_package: str | None = None
    revision: str = Field(min_length=1)
    is_package_init: bool = False
    identity_notes: list[str] = Field(default_factory=list)


class ExtractionFileError(CanonicalContext):
    path: str = Field(min_length=1)
    category: ExtractionFileErrorCategory
    message: str = Field(min_length=1)
    line: int | None = Field(default=None, ge=1)
    offset: int | None = Field(default=None, ge=0)
    revision: str | None = None


class DynamicImportObservation(CanonicalContext):
    """Unsupported dynamic import site — not a resolved dependency."""

    path: str = Field(min_length=1)
    line: int | None = Field(default=None, ge=1)
    column: int | None = Field(default=None, ge=0)
    pattern: str = Field(min_length=1)
    explanation: str = Field(min_length=1)
    revision: str | None = None


class ExtractionCoverage(CanonicalContext):
    """Honest extraction coverage for one revision."""

    repository_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    inventory_path_count: int = Field(ge=0, default=0)
    # Full inventory paths when the provider returned them (may be empty when
    # unavailable). Used for repository intelligence without re-listing.
    inventory_paths: list[str] = Field(default_factory=list)
    inventory_completeness: str | None = None
    python_files_discovered: list[str] = Field(default_factory=list)
    python_files_parsed: list[str] = Field(default_factory=list)
    python_files_skipped: list[str] = Field(default_factory=list)
    syntax_error_files: list[str] = Field(default_factory=list)
    missing_files: list[str] = Field(default_factory=list)
    truncated_files: list[str] = Field(default_factory=list)
    binary_files: list[str] = Field(default_factory=list)
    unsupported_files: list[str] = Field(default_factory=list)
    # Dependency manifests and recognized config/metadata (not Python AST source).
    metadata_files: list[str] = Field(default_factory=list)
    size_limited_files: list[str] = Field(default_factory=list)
    complete_repository_analysis: bool = False
    limitations: list[str] = Field(default_factory=list)


class DependencyExtractionResult(CanonicalContext):
    """Structural extraction for one repository revision.

    Includes resolved imports (5.3.4), references/calls (5.3.5), and an optional
    dependency graph (5.3.6). Does not include impact findings or traversal.
    """

    extraction_id: str = Field(min_length=1)
    schema_version: Literal["5.3"] = "5.3"
    status: ExtractionStatus
    analyzed_at: datetime
    repository_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    modules: list[CodeModule] = Field(default_factory=list)
    symbols: list[CodeSymbol] = Field(default_factory=list)
    imports: list[ImportDependency] = Field(default_factory=list)
    symbol_references: list[SymbolReference] = Field(default_factory=list)
    dynamic_import_observations: list[DynamicImportObservation] = Field(
        default_factory=list
    )
    file_errors: list[ExtractionFileError] = Field(default_factory=list)
    analyzed_files: list[str] = Field(default_factory=list)
    skipped_files: list[str] = Field(default_factory=list)
    coverage: ExtractionCoverage
    explanation: str = Field(min_length=1)
    # Phase 5.3.6 additive — optional so older constructors remain valid.
    dependency_graph: DependencyGraph | None = None
