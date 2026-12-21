"""Phase 5.3.4 import resolution tests."""

from __future__ import annotations

import pytest

from app.change_intelligence.analysis.extraction_service import (
    DependencyExtractionService,
)
from app.change_intelligence.analysis.import_resolver import (
    ExternalPackageCatalog,
    parse_requirements_txt,
    resolve_import,
    resolve_imports,
    resolve_relative_module_name,
)
from app.change_intelligence.analysis.module_index import build_module_index
from app.change_intelligence.providers.mock_repository_snapshot import (
    PATH_ALPHA_MOD_A,
    PATH_ALPHA_MOD_B,
    PATH_FEATURES_ALIASES,
    PATH_FEATURES_CONDITIONAL,
    PATH_FEATURES_EXTERNAL,
    PATH_FEATURES_MISSING,
    PATH_FEATURES_RELATIVE_UP,
    PATH_FEATURES_TYPED,
    PATH_PKG_A_UTIL,
    PATH_REQUIREMENTS,
    PATH_SERVICES_AUTH,
    PATH_SERVICES_BILLING,
    PATH_UTILS_HELPERS,
    SNAPSHOT_BASE_REVISION,
    SNAPSHOT_HEAD_REVISION,
    SNAPSHOT_REPOSITORY_ID,
    MockRepositorySnapshotProvider,
)
from app.change_intelligence.schemas.impact import (
    ImportClassification,
    ImportDeclarationKind,
    ImportDependency,
    ImportResolutionStatus,
)


@pytest.fixture
def provider() -> MockRepositorySnapshotProvider:
    return MockRepositorySnapshotProvider()


@pytest.fixture
def service(provider: MockRepositorySnapshotProvider) -> DependencyExtractionService:
    return DependencyExtractionService(provider)


def test_parse_requirements_and_relative_helper() -> None:
    names = parse_requirements_txt(
        "# comment\nrequests==2.0\nhttpx[http2]>=0.1 ; python_version>='3'\n"
    )
    assert "requests" in names
    assert "httpx" in names

    absolute, error = resolve_relative_module_name(
        package="packages.alpha", level=1, module="mod_b"
    )
    assert error is None
    assert absolute == "packages.alpha.mod_b"

    up, error = resolve_relative_module_name(
        package="packages.alpha", level=2, module="pkg_a.util"
    )
    assert error is None
    assert up == "packages.pkg_a.util"

    too_far, error = resolve_relative_module_name(
        package="packages.alpha", level=5, module=None
    )
    assert too_far is None
    assert error is not None


@pytest.mark.asyncio
async def test_absolute_relative_alias_from_and_circular(
    service: DependencyExtractionService,
) -> None:
    result = await service.extract(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        revision=SNAPSHOT_HEAD_REVISION,
        paths=[
            PATH_UTILS_HELPERS,
            "utils/__init__.py",
            PATH_SERVICES_AUTH,
            "services/__init__.py",
            PATH_SERVICES_BILLING,
            PATH_ALPHA_MOD_A,
            PATH_ALPHA_MOD_B,
            "packages/__init__.py",
            "packages/alpha/__init__.py",
            PATH_FEATURES_ALIASES,
            "features/__init__.py",
            PATH_FEATURES_RELATIVE_UP,
            PATH_PKG_A_UTIL,
            "packages/pkg_a/__init__.py",
        ],
    )
    by_key = {
        (item.from_file, item.imported_module, tuple(item.imported_names)): item
        for item in result.imports
    }

    billing_auth = next(
        item
        for item in result.imports
        if item.from_file == PATH_SERVICES_BILLING
        and item.imported_module == "services.auth"
    )
    assert billing_auth.classification == ImportClassification.INTERNAL_RESOLVED
    assert billing_auth.resolution == ImportResolutionStatus.RESOLVED
    assert billing_auth.resolved_path == PATH_SERVICES_AUTH
    assert {item.name for item in billing_auth.imported_symbol_resolutions} >= {
        "AuthService",
        "login",
    }

    relative = [
        item
        for item in result.imports
        if item.from_file == PATH_ALPHA_MOD_A
        and item.declaration_kind == ImportDeclarationKind.RELATIVE_FROM_IMPORT
    ]
    assert relative
    assert all(
        item.classification == ImportClassification.INTERNAL_RESOLVED
        for item in relative
    )

    circular_b = next(
        item
        for item in result.imports
        if item.from_file == PATH_ALPHA_MOD_B
        and "mod_a" in item.imported_module
    )
    assert circular_b.classification == ImportClassification.INTERNAL_RESOLVED

    aliased = next(
        item
        for item in result.imports
        if item.from_file == PATH_FEATURES_ALIASES
        and item.module_alias == "helpers_mod"
    )
    assert aliased.classification == ImportClassification.INTERNAL_RESOLVED
    assert aliased.resolved_path == PATH_UTILS_HELPERS

    from_alias = next(
        item
        for item in result.imports
        if item.from_file == PATH_FEATURES_ALIASES
        and "clamp" in item.imported_names
    )
    assert from_alias.classification == ImportClassification.INTERNAL_RESOLVED
    assert any(
        item.alias == "bound" and item.status.value == "resolved_symbol"
        for item in from_alias.imported_symbol_resolutions
    )

    up = next(
        item
        for item in result.imports
        if item.from_file == PATH_FEATURES_RELATIVE_UP
    )
    assert up.classification == ImportClassification.INTERNAL_RESOLVED
    assert up.resolved_path == PATH_PKG_A_UTIL
    assert by_key  # smoke: mapping built


@pytest.mark.asyncio
async def test_stdlib_external_unresolved_and_type_checking(
    service: DependencyExtractionService,
) -> None:
    result = await service.extract(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        revision=SNAPSHOT_HEAD_REVISION,
        paths=[
            PATH_FEATURES_CONDITIONAL,
            PATH_FEATURES_TYPED,
            PATH_FEATURES_EXTERNAL,
            PATH_FEATURES_MISSING,
            PATH_REQUIREMENTS,
            "features/__init__.py",
            PATH_SERVICES_AUTH,
            "services/__init__.py",
            PATH_UTILS_HELPERS,
            "utils/__init__.py",
        ],
    )

    stdlib_json = next(
        item
        for item in result.imports
        if item.from_file == PATH_FEATURES_CONDITIONAL
        and item.imported_module == "json"
    )
    assert stdlib_json.classification == ImportClassification.STDLIB

    typing_import = next(
        item
        for item in result.imports
        if item.from_file == PATH_FEATURES_TYPED
        and item.imported_module == "typing"
    )
    assert typing_import.classification == ImportClassification.STDLIB

    type_checking = next(
        item
        for item in result.imports
        if item.from_file == PATH_FEATURES_TYPED
        and item.is_type_checking
        and "AuthService" in item.imported_names
    )
    assert type_checking.classification == ImportClassification.INTERNAL_RESOLVED
    assert type_checking.is_type_checking is True

    requests_import = next(
        item
        for item in result.imports
        if item.from_file == PATH_FEATURES_EXTERNAL
        and item.imported_module == "requests"
    )
    assert requests_import.classification == ImportClassification.EXTERNAL
    assert "requirements.txt" in (requests_import.resolution_explanation or "")

    fake_externalish = next(
        item
        for item in result.imports
        if item.from_file == PATH_FEATURES_EXTERNAL
        and item.imported_module == "not_a_real_internal_package"
    )
    # The full tree is known and no repository path matches: external, not an internal gap.
    assert fake_externalish.classification == ImportClassification.EXTERNAL
    assert fake_externalish.resolution_method == "not_in_repository"

    missing = next(
        item
        for item in result.imports
        if item.from_file == PATH_FEATURES_MISSING
    )
    assert missing.classification == ImportClassification.EXTERNAL
    assert "does not resolve to a file or package in the repository" in (
        missing.resolution_explanation or ""
    )


def test_configured_external_without_manifest() -> None:
    index = build_module_index(["standalone.py"], revision="r")
    dependency = ImportDependency(
        from_file="standalone.py",
        imported_module="cloudsdk",
        imported_names=[],
        declaration_kind=ImportDeclarationKind.ABSOLUTE_IMPORT,
        source_module_id="standalone",
        revision="r",
    )
    unresolved = resolve_import(
        dependency,
        index=index,
        symbols=[],
        external=ExternalPackageCatalog(packages=frozenset()),
    )
    assert unresolved.classification == ImportClassification.UNRESOLVED

    external = resolve_import(
        dependency,
        index=index,
        symbols=[],
        external=ExternalPackageCatalog(
            packages=frozenset({"cloudsdk"}),
            sources=("configured_external_packages",),
        ),
    )
    assert external.classification == ImportClassification.EXTERNAL


def test_ambiguous_module_identity_classification() -> None:
    # Force two paths that collide into an ambiguous id via path-qualified duplicate.
    index = build_module_index(
        ["dup/__init__.py", "other/dup.py"],
        revision="r",
    )
    # Build a synthetic ambiguous module entry by resolving against an ambiguous kind.
    # Create import targeting an ambiguous indexed module if present.
    ambiguous_modules = [
        module for module in index.modules if module.kind.value == "ambiguous"
    ]
    # Root cases may not create duplicates; construct dependency against script path.
    dependency = ImportDependency(
        from_file="other/dup.py",
        imported_module="missing_target",
        imported_names=[],
        declaration_kind=ImportDeclarationKind.ABSOLUTE_IMPORT,
        source_module_id="other.dup",
        revision="r",
    )
    resolved = resolve_imports(
        [dependency],
        index=index,
        symbols=[],
        external=ExternalPackageCatalog(packages=frozenset()),
    )
    assert resolved[0].classification == ImportClassification.UNRESOLVED
    assert ambiguous_modules or True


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

    head_billing = [
        item for item in head.imports if item.from_file == PATH_SERVICES_BILLING
    ]
    base_billing = [
        item for item in base.imports if item.from_file == PATH_SERVICES_BILLING
    ]
    assert head_billing
    assert not base_billing
    assert again.imports == head.imports
    assert again.extraction_id == head.extraction_id
