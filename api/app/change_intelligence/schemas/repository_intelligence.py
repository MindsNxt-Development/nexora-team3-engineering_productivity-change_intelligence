"""Phase 8.2 Phase-1 — repository intelligence contracts.

Describes languages, frameworks, file roles and analysis capabilities for a
repository path inventory. Domain-agnostic: no business-feature assumptions.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from app.change_intelligence.schemas.context import CanonicalContext
from app.change_intelligence.schemas.repository_snapshot import InventoryCompleteness


class LanguageAnalysisCapability(StrEnum):
    """What structural analysis Nexora can currently perform for a language."""

    FULL_AST = "full_ast"
    SYMBOLS_AND_IMPORTS = "symbols_and_imports"
    DIFF_TEXT_ONLY = "diff_text_only"
    UNSUPPORTED = "unsupported"


class RepositoryFileRole(StrEnum):
    SOURCE = "source"
    TEST = "test"
    CONFIGURATION = "configuration"
    INFRASTRUCTURE = "infrastructure"
    DOCUMENTATION = "documentation"
    OTHER = "other"


class DetectedLanguage(CanonicalContext):
    """One programming language observed in the inventory."""

    language: str = Field(min_length=1)
    file_count: int = Field(ge=0, default=0)
    extensions: list[str] = Field(default_factory=list)
    capability: LanguageAnalysisCapability
    example_paths: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class DetectedFramework(CanonicalContext):
    """Build system or framework inferred from manifests / config paths."""

    name: str = Field(min_length=1)
    category: str = Field(min_length=1)
    evidence_paths: list[str] = Field(default_factory=list)
    confidence: str = Field(default="path_manifest")


class DirectoryOverview(CanonicalContext):
    """Top-level or nested directory summary."""

    path: str = Field(min_length=1)
    file_count: int = Field(ge=0, default=0)
    role_counts: dict[str, int] = Field(default_factory=dict)
    language_counts: dict[str, int] = Field(default_factory=dict)


class FileRoleBucket(CanonicalContext):
    role: RepositoryFileRole
    file_count: int = Field(ge=0, default=0)
    example_paths: list[str] = Field(default_factory=list)


class RepositoryIntelligence(CanonicalContext):
    """Deterministic repository intelligence derived from a path inventory."""

    schema_version: str = "1.0"
    repository_id: str | None = None
    revision: str | None = None
    inventory_path_count: int = Field(ge=0, default=0)
    inventory_completeness: InventoryCompleteness = InventoryCompleteness.PARTIAL
    languages: list[DetectedLanguage] = Field(default_factory=list)
    frameworks: list[DetectedFramework] = Field(default_factory=list)
    file_roles: list[FileRoleBucket] = Field(default_factory=list)
    directories: list[DirectoryOverview] = Field(default_factory=list)
    capability_summary: dict[str, str] = Field(
        default_factory=dict,
        description="language → LanguageAnalysisCapability value",
    )
    structurally_analyzed_languages: list[str] = Field(default_factory=list)
    diff_text_only_languages: list[str] = Field(default_factory=list)
    unsupported_languages: list[str] = Field(default_factory=list)
    unsupported_file_count: int = Field(ge=0, default=0)
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(default="")
