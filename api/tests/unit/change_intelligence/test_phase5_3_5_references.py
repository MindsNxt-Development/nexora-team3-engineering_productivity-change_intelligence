"""Phase 5.3.5 symbol reference and call extraction tests."""

from __future__ import annotations

import pytest

from app.change_intelligence.analysis.extraction_service import (
    DependencyExtractionService,
)
from app.change_intelligence.providers.mock_repository_snapshot import (
    PATH_ALPHA_MOD_A,
    PATH_FEATURES_ALIASES,
    PATH_FEATURES_CONDITIONAL,
    PATH_FEATURES_REFERENCES,
    PATH_SERVICES_AUTH,
    PATH_SERVICES_BILLING,
    PATH_UTILS_HELPERS,
    SNAPSHOT_BASE_REVISION,
    SNAPSHOT_HEAD_REVISION,
    SNAPSHOT_REPOSITORY_ID,
    MockRepositorySnapshotProvider,
)
from app.change_intelligence.schemas.impact import (
    CallKind,
    SymbolReferenceKind,
    SymbolReferenceResolutionStatus,
)


@pytest.fixture
def service() -> DependencyExtractionService:
    return DependencyExtractionService(MockRepositorySnapshotProvider())


@pytest.mark.asyncio
async def test_local_imported_alias_relative_and_method_calls(
    service: DependencyExtractionService,
) -> None:
    result = await service.extract(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        revision=SNAPSHOT_HEAD_REVISION,
        paths=[
            PATH_FEATURES_REFERENCES,
            PATH_FEATURES_ALIASES,
            PATH_SERVICES_AUTH,
            PATH_SERVICES_BILLING,
            PATH_UTILS_HELPERS,
            PATH_ALPHA_MOD_A,
            "packages/alpha/mod_b.py",
            "features/__init__.py",
            "services/__init__.py",
            "utils/__init__.py",
            "packages/__init__.py",
            "packages/alpha/__init__.py",
        ],
    )
    refs = result.symbol_references
    assert refs

    # Local function call helper() inside local_calls / shadowed.
    local_helper_calls = [
        item
        for item in refs
        if item.file_path == PATH_FEATURES_REFERENCES
        and item.kind == SymbolReferenceKind.CALL
        and item.name == "helper"
        and item.resolution_status == SymbolReferenceResolutionStatus.RESOLVED
    ]
    assert local_helper_calls
    assert all(item.line and item.line >= 1 for item in local_helper_calls)

    # Imported login/clamp/AuthService calls.
    login_calls = [
        item
        for item in refs
        if item.file_path == PATH_FEATURES_REFERENCES
        and item.kind == SymbolReferenceKind.CALL
        and item.name == "login"
        and item.resolution_status == SymbolReferenceResolutionStatus.RESOLVED
    ]
    assert login_calls
    assert login_calls[0].target_symbol_id is not None

    auth_ctors = [
        item
        for item in refs
        if item.file_path == PATH_FEATURES_REFERENCES
        and item.call_kind == CallKind.CONSTRUCTOR_CALL
        and item.name == "AuthService"
        and item.resolution_status == SymbolReferenceResolutionStatus.RESOLVED
    ]
    assert auth_ctors

    # Alias module attribute call helpers_mod.normalize_name(...)
    alias_calls = [
        item
        for item in refs
        if item.file_path == PATH_FEATURES_ALIASES
        and item.kind == SymbolReferenceKind.CALL
        and "normalize_name" in item.name
        and item.resolution_status == SymbolReferenceResolutionStatus.RESOLVED
    ]
    assert alias_calls

    # Relative-import partner call from alpha mod_a
    relative_calls = [
        item
        for item in refs
        if item.file_path == PATH_ALPHA_MOD_A
        and item.kind == SymbolReferenceKind.CALL
        and item.resolution_status == SymbolReferenceResolutionStatus.RESOLVED
    ]
    assert relative_calls

    # self.step / cls() method and constructor-style calls
    self_calls = [
        item
        for item in refs
        if item.file_path == PATH_FEATURES_REFERENCES
        and item.kind == SymbolReferenceKind.CALL
        and item.name == "self.step"
        and item.resolution_status == SymbolReferenceResolutionStatus.RESOLVED
        and item.call_kind == CallKind.METHOD_CALL
    ]
    assert self_calls

    cls_calls = [
        item
        for item in refs
        if item.file_path == PATH_FEATURES_REFERENCES
        and item.kind == SymbolReferenceKind.CALL
        and item.name == "cls"
        and item.call_kind == CallKind.CONSTRUCTOR_CALL
        and item.resolution_status == SymbolReferenceResolutionStatus.RESOLVED
    ]
    assert cls_calls

    # Billing uses imported login/clamp
    billing_resolved = [
        item
        for item in refs
        if item.file_path == PATH_SERVICES_BILLING
        and item.kind == SymbolReferenceKind.CALL
        and item.resolution_status == SymbolReferenceResolutionStatus.RESOLVED
    ]
    assert billing_resolved


@pytest.mark.asyncio
async def test_unknown_dynamic_shadowing_and_locations(
    service: DependencyExtractionService,
) -> None:
    result = await service.extract(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        revision=SNAPSHOT_HEAD_REVISION,
        paths=[
            PATH_FEATURES_REFERENCES,
            PATH_FEATURES_CONDITIONAL,
            PATH_SERVICES_AUTH,
            PATH_UTILS_HELPERS,
            "features/__init__.py",
            "services/__init__.py",
            "utils/__init__.py",
        ],
    )
    refs = result.symbol_references

    unknown = [
        item
        for item in refs
        if item.file_path == PATH_FEATURES_REFERENCES
        and item.kind == SymbolReferenceKind.CALL
        and item.name == "service.process"
        and item.resolution_status == SymbolReferenceResolutionStatus.UNRESOLVED
    ]
    assert unknown
    assert "unknown static type" in (unknown[0].resolution_explanation or "")

    dynamic = [
        item
        for item in refs
        if item.file_path == PATH_FEATURES_REFERENCES
        and item.resolution_status
        == SymbolReferenceResolutionStatus.UNSUPPORTED_DYNAMIC
    ]
    assert dynamic

    # Shadowed nested helper call should resolve (not the module-level helper alone).
    shadowed_calls = [
        item
        for item in refs
        if item.file_path == PATH_FEATURES_REFERENCES
        and item.kind == SymbolReferenceKind.CALL
        and item.name == "helper"
        and item.enclosing_symbol_id
        and item.enclosing_symbol_id.endswith(":shadowed")
        and item.resolution_status == SymbolReferenceResolutionStatus.RESOLVED
    ]
    assert shadowed_calls
    assert shadowed_calls[0].target_symbol_id is not None
    assert shadowed_calls[0].target_symbol_id.endswith(":shadowed.helper")

    # Source locations present for calls.
    assert all(
        item.line is not None and item.start_col is not None
        for item in refs
        if item.kind == SymbolReferenceKind.CALL and item.file_path == PATH_FEATURES_REFERENCES
    )

    conditional_dynamic = [
        item
        for item in refs
        if item.file_path == PATH_FEATURES_CONDITIONAL
        and item.resolution_status
        == SymbolReferenceResolutionStatus.UNSUPPORTED_DYNAMIC
    ]
    assert conditional_dynamic


@pytest.mark.asyncio
async def test_base_head_and_determinism(
    service: DependencyExtractionService,
) -> None:
    head = await service.extract(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        revision=SNAPSHOT_HEAD_REVISION,
    )
    base = await service.extract(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        revision=SNAPSHOT_BASE_REVISION,
    )
    again = await service.extract(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        revision=SNAPSHOT_HEAD_REVISION,
    )
    assert any(item.file_path == PATH_SERVICES_BILLING for item in head.symbol_references)
    assert not any(
        item.file_path == PATH_SERVICES_BILLING for item in base.symbol_references
    )
    assert again.symbol_references == head.symbol_references
    assert again.imports == head.imports
    assert again.extraction_id == head.extraction_id
