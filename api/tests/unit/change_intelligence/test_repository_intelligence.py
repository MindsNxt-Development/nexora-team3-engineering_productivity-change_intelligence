"""Phase 8.2 Phase-1 — repository intelligence (languages, frameworks, capabilities)."""

from __future__ import annotations

import pytest

from app.change_intelligence.analysis.repository_intelligence import (
    build_repository_intelligence,
    classify_file_role,
    language_capability,
)
from app.change_intelligence.analysis.scope_evidence import build_scope_evidence_spine
from app.change_intelligence.schemas.repository_intelligence import (
    LanguageAnalysisCapability,
    RepositoryFileRole,
)
from app.change_intelligence.schemas.repository_snapshot import InventoryCompleteness


def test_python_only_repository_full_ast() -> None:
    intel = build_repository_intelligence(
        [
            "pyproject.toml",
            "requirements.txt",
            "src/app/main.py",
            "src/app/service.py",
            "tests/test_service.py",
            "README.md",
            ".github/workflows/ci.yml",
        ],
        repository_id="repo:python",
        revision="abc",
        inventory_completeness=InventoryCompleteness.COMPLETE,
    )
    assert intel.inventory_path_count == 7
    assert intel.capability_summary["python"] == LanguageAnalysisCapability.FULL_AST.value
    assert intel.structurally_analyzed_languages == ["python"]
    assert intel.diff_text_only_languages == []
    assert "python" not in intel.unsupported_languages
    names = {item.name for item in intel.frameworks}
    assert "Python packaging (pyproject)" in names or "pip requirements" in names
    assert "GitHub Actions" in names
    roles = {item.role: item.file_count for item in intel.file_roles}
    assert roles[RepositoryFileRole.SOURCE] >= 2
    assert roles[RepositoryFileRole.TEST] >= 1
    assert roles[RepositoryFileRole.DOCUMENTATION] >= 1
    assert roles[RepositoryFileRole.INFRASTRUCTURE] >= 1
    assert any("full_ast" in note or "AST" in note for lang in intel.languages for note in lang.notes)
    assert intel.directories


def test_typescript_only_repository_diff_text_only() -> None:
    intel = build_repository_intelligence(
        [
            "package.json",
            "package-lock.json",
            "tsconfig.json",
            "src/index.ts",
            "src/components/App.tsx",
            "src/utils.ts",
            "src/index.test.ts",
            "README.md",
        ],
        inventory_completeness=InventoryCompleteness.COMPLETE,
    )
    assert "python" not in intel.capability_summary
    assert intel.capability_summary.get("typescript") == (
        LanguageAnalysisCapability.DIFF_TEXT_ONLY.value
    )
    assert intel.capability_summary.get("tsx") == (
        LanguageAnalysisCapability.DIFF_TEXT_ONLY.value
    )
    assert intel.structurally_analyzed_languages == []
    assert set(intel.diff_text_only_languages) >= {"typescript", "tsx"}
    assert any("diff_text_only" in item for item in intel.limitations)
    assert any(
        "not structurally analysed" in item.lower() or "diff_text_only" in item
        for item in intel.limitations
    )
    framework_names = {item.name for item in intel.frameworks}
    assert "Node.js package manifest" in framework_names
    assert "TypeScript compiler config" in framework_names
    assert language_capability("typescript") == LanguageAnalysisCapability.DIFF_TEXT_ONLY


def test_python_and_go_monorepo_polyglot_capabilities() -> None:
    intel = build_repository_intelligence(
        [
            "go.mod",
            "go.sum",
            "cmd/server/main.go",
            "internal/api/handler.go",
            "pyproject.toml",
            "python/worker/jobs.py",
            "python/tests/test_jobs.py",
            "Dockerfile",
            "docs/architecture.md",
        ],
        inventory_completeness=InventoryCompleteness.COMPLETE,
    )
    assert intel.capability_summary["python"] == LanguageAnalysisCapability.FULL_AST.value
    assert intel.capability_summary["go"] == LanguageAnalysisCapability.DIFF_TEXT_ONLY.value
    assert intel.structurally_analyzed_languages == ["python"]
    assert "go" in intel.diff_text_only_languages
    assert len(intel.languages) >= 2
    framework_names = {item.name for item in intel.frameworks}
    assert "Go modules" in framework_names
    assert "Docker" in framework_names
    # Polyglot directories retain per-directory language counts.
    assert any(
        overview.language_counts.get("go") or overview.language_counts.get("python")
        for overview in intel.directories
    )


def test_unsupported_file_types_are_reported_not_structurally_analysed() -> None:
    intel = build_repository_intelligence(
        [
            "assets/logo.png",
            "assets/font.woff2",
            "data/dump.bin",
            "vendor/lib.so",
            "notes.unknownext",
            "README.md",
        ],
        inventory_completeness=InventoryCompleteness.COMPLETE,
    )
    assert intel.structurally_analyzed_languages == []
    assert intel.unsupported_file_count >= 4
    assert any(
        "No languages with full_ast" in item or "structural extraction will not cover" in item
        for item in intel.limitations
    )
    roles = {item.role for item in intel.file_roles}
    assert RepositoryFileRole.DOCUMENTATION in roles
    assert RepositoryFileRole.OTHER in roles


def test_missing_or_incomplete_manifests_and_inventory() -> None:
    empty = build_repository_intelligence(
        [],
        inventory_completeness=InventoryCompleteness.UNAVAILABLE,
    )
    assert empty.inventory_path_count == 0
    assert empty.languages == []
    assert empty.frameworks == []
    assert any("no path inventory" in item.lower() for item in empty.limitations)

    partial = build_repository_intelligence(
        ["src/main.py"],
        inventory_completeness=InventoryCompleteness.PARTIAL,
    )
    assert partial.inventory_completeness == InventoryCompleteness.PARTIAL
    assert any("partial" in item.lower() for item in partial.limitations)
    assert any(
        "No recognised build or framework manifests" in item for item in partial.limitations
    )
    assert partial.capability_summary["python"] == LanguageAnalysisCapability.FULL_AST.value


def test_file_role_classification_helpers() -> None:
    assert classify_file_role("src/app.py") == RepositoryFileRole.SOURCE
    assert classify_file_role("tests/test_app.py") == RepositoryFileRole.TEST
    assert classify_file_role("src/app.test.ts") == RepositoryFileRole.TEST
    assert classify_file_role("Dockerfile") == RepositoryFileRole.INFRASTRUCTURE
    assert classify_file_role(".github/workflows/ci.yml") == RepositoryFileRole.INFRASTRUCTURE
    assert classify_file_role("README.md") == RepositoryFileRole.DOCUMENTATION
    assert classify_file_role("pyproject.toml") == RepositoryFileRole.CONFIGURATION


def test_spine_attaches_repository_intelligence_from_inventory() -> None:
    spine = build_scope_evidence_spine(
        inventory_paths=[
            "app/main.py",
            "app/util.py",
            "tests/test_main.py",
            "pyproject.toml",
        ],
        inventory_completeness=InventoryCompleteness.COMPLETE,
        repository_id="repo:demo",
        repository_revision="deadbeef",
    )
    assert spine.repository_intelligence is not None
    assert spine.repository_intelligence.capability_summary["python"] == "full_ast"
    assert spine.repository_intelligence.repository_id == "repo:demo"
    assert any("AST" in item or "full_ast" in item or "python" in item.lower() for item in spine.limitations)


def test_spine_polyglot_and_derived_partial_intelligence() -> None:
    spine = build_scope_evidence_spine(
        file_analyses=[],
        inventory_paths=[
            "services/api/main.go",
            "services/api/go.mod",
            "services/worker/worker.py",
            "package.json",
            "web/src/App.tsx",
        ],
        inventory_completeness="complete",
        repository_id="repo:poly",
    )
    intel = spine.repository_intelligence
    assert intel is not None
    assert intel.capability_summary["python"] == "full_ast"
    assert intel.capability_summary["go"] == "diff_text_only"
    assert intel.capability_summary["tsx"] == "diff_text_only"

    derived = build_scope_evidence_spine(
        repository_content={"only.ts": " cons x = 1\n"},
        repository_revision="abc123",
    )
    assert derived.repository_intelligence is not None
    assert (
        derived.repository_intelligence.inventory_completeness
        == InventoryCompleteness.PARTIAL
    )
    assert derived.repository_intelligence.capability_summary.get("typescript") == (
        "diff_text_only"
    )


def test_no_business_domain_assumptions_in_detector() -> None:
    # Generic inventory with no cart/checkout vocabulary still produces capabilities.
    intel = build_repository_intelligence(
        [
            "cmd/widget/main.go",
            "internal/widget/engine.go",
            "go.mod",
        ]
    )
    blob = " ".join(
        [
            " ".join(item.language for item in intel.languages),
            " ".join(item.name for item in intel.frameworks),
            " ".join(item.explanation for item in []),
            intel.explanation,
        ]
    ).lower()
    for banned in ("cart", "checkout", "wishlist", "shopcore", "ecommerce"):
        assert banned not in blob
    assert intel.capability_summary["go"] == "diff_text_only"


@pytest.mark.asyncio
async def test_language_capability_matrix_values() -> None:
    assert language_capability("python") == LanguageAnalysisCapability.FULL_AST
    assert language_capability("typescript") == LanguageAnalysisCapability.DIFF_TEXT_ONLY
    assert language_capability("go") == LanguageAnalysisCapability.DIFF_TEXT_ONLY
    assert language_capability("brainfuck") == LanguageAnalysisCapability.UNSUPPORTED
