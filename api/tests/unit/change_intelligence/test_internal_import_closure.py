"""Unchanged internal modules imported by analysed files are fetched, not unresolved."""

from __future__ import annotations

import pytest

from app.change_intelligence.analysis.impact_service import (
    RepositoryImpactService,
    _unresolved_internal_imports,
)
from app.change_intelligence.analysis.import_neighbour_paths import (
    expand_paths_with_one_hop_imports,
)
from app.change_intelligence.schemas.repository_snapshot import (
    InventoryCompleteness,
    RepositoryFileSnapshot,
    RepositoryPathInventoryResult,
    RepositorySnapshotResult,
    SnapshotCoverage,
    SnapshotFileAvailability,
    SnapshotResultStatus,
    SnapshotScopeKind,
)

_REPO = "github:repository:acme/r"
_BASE = "a" * 40
_HEAD = "b" * 40

_FILES = {
    "pkg/__init__.py": "",
    "pkg/service.py": "from pkg.store import save\n\ndef run(x):\n    return save(x)\n",
    "pkg/store.py": (
        "from pkg.errors import StoreError\nfrom pkg import records\n\n"
        "def save(x):\n    if x is None:\n        raise StoreError()\n"
        "    return records.make(x)\n"
    ),
    "pkg/errors.py": "class StoreError(Exception):\n    pass\n",
    "pkg/records/__init__.py": "def make(x):\n    return {'x': x}\n",
    "pkg/clock.py": "def now():\n    return 0\n",
    "tests/test_service.py": (
        "from pkg.service import run\nfrom pkg.clock import now\n\n"
        "def test_run():\n    assert run(now()) == {'x': 0}\n"
    ),
}


class _Provider:
    def __init__(self) -> None:
        self.requested: list[str] = []

    async def list_paths(self, request):
        return RepositoryPathInventoryResult(
            repository_id=request.repository_id,
            revision=request.revision,
            status=SnapshotResultStatus.OK,
            paths=sorted(_FILES),
            completeness=InventoryCompleteness.COMPLETE,
        )

    async def get_snapshot(self, request):
        self.requested.extend(request.paths)
        paths = request.paths or sorted(_FILES)
        files = [
            RepositoryFileSnapshot(
                path=path,
                revision=request.revision,
                availability=SnapshotFileAvailability.AVAILABLE,
                content=_FILES[path],
            )
            for path in paths
            if path in _FILES
        ]
        return RepositorySnapshotResult(
            repository_id=request.repository_id,
            revision=request.revision,
            status=SnapshotResultStatus.OK,
            files=files,
            coverage=SnapshotCoverage(
                repository_id=request.repository_id,
                revision=request.revision,
                scope=SnapshotScopeKind.SELECTED_PATHS,
                paths_requested=list(paths),
                paths_returned=[item.path for item in files],
                available_paths=[item.path for item in files],
            ),
        )


def test_from_package_import_submodule_resolves_to_package_file() -> None:
    expansion = expand_paths_with_one_hop_imports(
        seed_paths=["pkg/store.py"],
        seed_contents={"pkg/store.py": _FILES["pkg/store.py"]},
        inventory_paths=sorted(_FILES),
    )
    assert "pkg/errors.py" in expansion.neighbour_paths
    assert "pkg/records/__init__.py" in expansion.neighbour_paths
    assert expansion.unresolved_modules == []


def test_symbol_imported_from_module_is_not_reported_as_missing_submodule() -> None:
    expansion = expand_paths_with_one_hop_imports(
        seed_paths=["pkg/service.py"],
        seed_contents={"pkg/service.py": _FILES["pkg/service.py"]},
        inventory_paths=sorted(_FILES),
    )
    assert expansion.neighbour_paths == ["pkg/store.py"]
    assert expansion.unresolved_modules == []


def test_test_seed_imports_are_followed_only_when_requested() -> None:
    contents = {"tests/test_service.py": _FILES["tests/test_service.py"]}
    skipped = expand_paths_with_one_hop_imports(
        seed_paths=["tests/test_service.py"],
        seed_contents=contents,
        inventory_paths=sorted(_FILES),
    )
    followed = expand_paths_with_one_hop_imports(
        seed_paths=["tests/test_service.py"],
        seed_contents=contents,
        inventory_paths=sorted(_FILES),
        include_test_importers=True,
    )
    assert skipped.neighbour_paths == []
    assert set(followed.neighbour_paths) == {"pkg/service.py", "pkg/clock.py"}


@pytest.mark.asyncio
async def test_scoped_paths_include_transitive_internal_imports() -> None:
    provider = _Provider()
    service = RepositoryImpactService(provider)
    paths, notes = await service._expand_scoped_paths_with_imports(
        repository_id=_REPO,
        base_revision=_BASE,
        head_revision=_HEAD,
        seed_paths=["pkg/service.py", "tests/test_service.py"],
    )
    assert set(paths) >= {
        "pkg/service.py",
        "tests/test_service.py",
        "pkg/store.py",
        "pkg/clock.py",
        "pkg/errors.py",
        "pkg/records/__init__.py",
    }
    assert not any("Unresolved" in note for note in notes)


@pytest.mark.asyncio
async def test_unchanged_internal_modules_are_not_reported_unresolved() -> None:
    service = RepositoryImpactService(_Provider())
    result = await service.analyze(
        repository_id=_REPO,
        base_revision=_BASE,
        head_revision=_HEAD,
        paths=["pkg/service.py", "tests/test_service.py"],
        include_scope=False,
        include_extractions=True,
    )
    assert result is not None and result.head_extraction is not None
    assert _unresolved_internal_imports(result.head_extraction.dependency_graph) == {}
    assert not any(
        "unresolved internal imports" in item.lower() for item in result.limitations
    )
