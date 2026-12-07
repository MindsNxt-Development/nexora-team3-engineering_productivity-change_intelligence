"""Deterministic repository snapshot fixtures for Phase 5.1+.

Python mini-repository only. No import resolution or impact analysis.
Does not alter Team 1 / Team 2 / GitHub PR mock behavior.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha1

from app.change_intelligence.schemas.repository_snapshot import (
    InventoryCompleteness,
    RepositoryFileSnapshot,
    RepositoryPathInventoryRequest,
    RepositoryPathInventoryResult,
    RepositorySnapshotRequest,
    RepositorySnapshotResult,
    SnapshotCoverage,
    SnapshotFileAvailability,
    SnapshotResultStatus,
    SnapshotScopeKind,
)

# Stable identifiers for the impact mini-repo (independent of PR fixtures).
SNAPSHOT_REPOSITORY_ID = "github:repository:ci-fixture-impact"
SNAPSHOT_HEAD_REVISION = "a1b2c3d4e5f60718293a4b5c6d7e8f901234abcd"
SNAPSHOT_BASE_REVISION = "b2c3d4e5f60718293a4b5c6d7e8f901234abcde0"
UNKNOWN_REPOSITORY_ID = "github:repository:ci-fixture-impact-unknown"
UNKNOWN_REVISION = "ffffffffffffffffffffffffffffffffffffffff"

# Paths used by tests and Phase 5.3 fixtures.
PATH_UTILS_HELPERS = "utils/helpers.py"
PATH_UTILS_INIT = "utils/__init__.py"
PATH_SERVICES_INIT = "services/__init__.py"
PATH_SERVICES_AUTH = "services/auth.py"
PATH_SERVICES_BILLING = "services/billing.py"
PATH_SERVICES_PAYMENTS = "services/payments.py"
PATH_SERVICES_LEGACY = "services/legacy_util.py"
PATH_STANDALONE = "standalone.py"
PATH_CONFIG_YML = "config.yml"
PATH_LOGO_BIN = "assets/logo.bin"
PATH_TRUNCATED = "services/partial.py"
PATH_KNOWN_MISSING = "services/removed_module.py"

# Phase 5.3.1–5.3.3 expanded fixtures.
PATH_PKG_A_UTIL = "packages/pkg_a/util.py"
PATH_PKG_A_INIT = "packages/pkg_a/__init__.py"
PATH_PKG_B_UTIL = "packages/pkg_b/util.py"
PATH_PKG_B_INIT = "packages/pkg_b/__init__.py"
PATH_PACKAGES_INIT = "packages/__init__.py"
PATH_ALPHA_INIT = "packages/alpha/__init__.py"
PATH_ALPHA_MOD_A = "packages/alpha/mod_a.py"
PATH_ALPHA_MOD_B = "packages/alpha/mod_b.py"
PATH_FEATURES_INIT = "features/__init__.py"
PATH_FEATURES_ALIASES = "features/aliases.py"
PATH_FEATURES_TYPED = "features/typed.py"
PATH_FEATURES_CONDITIONAL = "features/conditional.py"
PATH_FEATURES_DECORATED = "features/decorated.py"
PATH_FEATURES_BROKEN = "features/broken_syntax.py"
PATH_SCRIPTS_RUN = "scripts/run_tool.py"
PATH_NAMESPACE_ALONE = "namespace_pkg/alone.py"
PATH_REQUIREMENTS = "requirements.txt"
PATH_FEATURES_EXTERNAL = "features/external_imports.py"
PATH_FEATURES_MISSING = "features/missing_import.py"
PATH_FEATURES_RELATIVE_UP = "packages/alpha/relative_up.py"
PATH_FEATURES_REFERENCES = "features/references.py"


def _content_sha(path: str, revision: str, body: str) -> str:
    digest = sha1()
    digest.update(f"{revision}:{path}:".encode())
    digest.update(body.encode())
    return digest.hexdigest()


@dataclass(frozen=True, slots=True)
class _FixtureEntry:
    """Inventory record for one path at a known revision."""

    availability: SnapshotFileAvailability
    content: str | None = None
    content_truncated: bool = False
    language_hint: str | None = None
    message: str | None = None


_HELPERS_PY = '''\
"""Shared helpers with no local package imports."""

def normalize_name(value: str) -> str:
    return value.strip().lower()


def clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))
'''

# Head revision adds an extra helper symbol (Phase 5.4 modified-file fixture).
_HELPERS_PY_HEAD = _HELPERS_PY + '''\

def scale_amount(value: int, factor: int = 1) -> int:
    return clamp(value * factor, 0, 10_000)
'''

_PAYMENTS_PY_BASE = '''\
"""Payments helper — base revision."""

def pay(amount: int) -> int:
    return amount
'''

_PAYMENTS_PY_HEAD = '''\
"""Payments helper — head revision (modified + new symbol)."""

from utils.helpers import clamp
from services.legacy_util import legacy_tag  # deleted at head — unresolved


def pay(amount: int) -> int:
    _ = legacy_tag
    return clamp(amount, 0, 10_000)


def refund(amount: int) -> int:
    return clamp(amount, 0, 10_000)
'''

_LEGACY_UTIL_PY = '''\
"""Legacy util present only on base (deleted at head)."""

def legacy_tag() -> str:
    return "legacy"
'''

# Base-only auth variant depends on legacy (for deleted-module reverse impact).
_AUTH_PY_BASE = '''\
"""Authentication service — base revision also depends on legacy util."""

from utils.helpers import normalize_name
from services.legacy_util import legacy_tag


class AuthError(Exception):
    """Raised when credentials are invalid."""


class AuthService:
    def authenticate(self, username: str, token: str) -> bool:
        return bool(normalize_name(username) and token and legacy_tag())

    def revoke(self, session_id: str) -> None:
        _ = session_id


def login(username: str, token: str) -> AuthService:
    service = AuthService()
    if not service.authenticate(username, token):
        raise AuthError("invalid credentials")
    return service


def logout(session_id: str) -> None:
    AuthService().revoke(session_id)
'''

_UTILS_INIT = '''\
"""Utility package re-exports."""

from utils.helpers import clamp, normalize_name

__all__ = ["clamp", "normalize_name"]
'''

_SERVICES_INIT = '''\
"""Services package."""
'''

_AUTH_PY = '''\
"""Authentication service — imports shared helpers; defines multiple symbols."""

from utils.helpers import normalize_name


class AuthError(Exception):
    """Raised when credentials are invalid."""


class AuthService:
    def authenticate(self, username: str, token: str) -> bool:
        return bool(normalize_name(username) and token)

    def revoke(self, session_id: str) -> None:
        _ = session_id


def login(username: str, token: str) -> AuthService:
    service = AuthService()
    if not service.authenticate(username, token):
        raise AuthError("invalid credentials")
    return service


def logout(session_id: str) -> None:
    AuthService().revoke(session_id)
'''

_BILLING_PY = '''\
"""Billing service — depends on auth and shared helpers."""

from services.auth import AuthService, login
from utils.helpers import clamp


def charge(user: str, token: str, amount: int) -> int:
    service = login(user, token)
    assert isinstance(service, AuthService)
    return clamp(amount, 0, 10_000)
'''

_STANDALONE_PY = '''\
"""Leaf module with no local imports."""

ANSWER = 42


def answer() -> int:
    return ANSWER
'''

_CONFIG_YML = """\
# Unsupported language for Python-only Phase 5 analyzers
service:
  name: ci-fixture-impact
  port: 8080
"""

_TRUNCATED_PY = '''\
"""Intentionally truncated module body for coverage tests."""

def partial_helper(
'''

_PACKAGES_INIT = '''\
"""Packages namespace root."""
'''

_PKG_A_INIT = '''\
"""Package A."""
'''

_PKG_A_UTIL = '''\
"""Util in package A — same basename as packages.pkg_b.util."""

VALUE = "a"


def tag() -> str:
    return VALUE
'''

_PKG_B_INIT = '''\
"""Package B."""
'''

_PKG_B_UTIL = '''\
"""Util in package B — same basename as packages.pkg_a.util."""

VALUE = "b"


def tag() -> str:
    return VALUE
'''

_ALPHA_INIT = '''\
"""Alpha package for relative and circular imports."""
'''

_ALPHA_MOD_A = '''\
"""Circular partner A — relative imports."""

from . import mod_b
from .mod_b import partner_b


def partner_a() -> str:
    return "a:" + partner_b()
'''

_ALPHA_MOD_B = '''\
"""Circular partner B — relative imports."""

from .mod_a import partner_a


def partner_b() -> str:
    return "b"
'''

_FEATURES_INIT = '''\
"""Feature extraction fixtures."""
'''

_FEATURES_ALIASES = '''\
"""Aliased and multi-name imports."""

import utils.helpers as helpers_mod
from utils.helpers import clamp as bound, normalize_name


def use_aliases(value: str) -> str:
    return helpers_mod.normalize_name(value) + str(bound(1, 0, 9))
'''

_FEATURES_TYPED = '''\
"""TYPE_CHECKING guarded imports."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from services.auth import AuthService


def accepts_service(service: "AuthService") -> bool:
    return service is not None
'''

_FEATURES_CONDITIONAL = '''\
"""Conditional, try/except, function-local, and dynamic imports."""

import importlib

FLAG = True

if FLAG:
    import json as json_mod

try:
    from utils.helpers import clamp
except ImportError:  # pragma: no cover - fixture structure
    clamp = None  # type: ignore[assignment]


def local_import(name: str):
    import ast as local_ast

    return local_ast.literal_eval(name)


def dynamic_load(module_name: str):
    return importlib.import_module(module_name)


def dynamic_builtin(name: str):
    return __import__(name)
'''

_FEATURES_DECORATED = '''\
"""Decorators, nested defs/classes, static/class methods."""

def tracked(fn):
    fn._tracked = True
    return fn


@tracked
def decorated_top(value: int) -> int:
    return value


class Outer:
    class Inner:
        def ping(self) -> str:
            return "ping"

    @staticmethod
    def static_ping() -> str:
        return "static"

    @classmethod
    def class_ping(cls) -> str:
        return cls.__name__

    def instance_ping(self) -> str:
        def nested() -> str:
            return "nested"

        return nested()


async def async_top() -> int:
    return 1
'''

_FEATURES_BROKEN = '''\
"""Intentionally invalid Python for syntax-error isolation."""

def broken(
'''

_SCRIPTS_RUN = '''\
"""Non-package script under scripts/ without package __init__."""

def main() -> None:
    print("run")
'''

_NAMESPACE_ALONE = '''\
"""File under a directory without __init__.py (namespace-package limitation)."""

def alone() -> str:
    return "alone"
'''

_REQUIREMENTS_TXT = """\
# Explicit external dependency evidence for Phase 5.3.4
requests==2.31.0
httpx>=0.27.0
"""

_FEATURES_EXTERNAL = '''\
"""Imports with explicit external evidence and unresolved third-party names."""

import requests
import not_a_real_internal_package


def ping() -> str:
    return "external"
'''

_FEATURES_MISSING = '''\
"""Import of a module that is not in the repository index."""

import totally_missing_module


def noop() -> None:
    return None
'''

_FEATURES_RELATIVE_UP = '''\
"""Relative import that walks up to a sibling package."""

from ..pkg_a.util import tag


def use_tag() -> str:
    return tag()
'''

_FEATURES_REFERENCES = '''\
"""Reference/call fixtures: shadowing, unknown receivers, local calls."""

from services.auth import AuthService, login
from utils.helpers import clamp


def helper() -> int:
    return 1


def shadowed() -> int:
    def helper() -> int:
        return 2

    return helper()


def local_calls(value: int) -> int:
    service = AuthService()
    _ = login("a", "b")
    return clamp(helper() + value, 0, 9)


class Worker:
    def run(self) -> str:
        return self.step()

    def step(self) -> str:
        return "step"

    @classmethod
    def build(cls) -> "Worker":
        return cls()


def unknown_receiver(service) -> None:
    service.process()


def dynamic_attr(obj) -> None:
    getattr(obj, "process")()
'''


def _available(content: str, language_hint: str = "python") -> _FixtureEntry:
    return _FixtureEntry(
        availability=SnapshotFileAvailability.AVAILABLE,
        content=content,
        language_hint=language_hint,
    )


_CORE_INVENTORY: dict[str, _FixtureEntry] = {
    PATH_UTILS_HELPERS: _available(_HELPERS_PY),
    PATH_UTILS_INIT: _available(_UTILS_INIT),
    PATH_SERVICES_INIT: _available(_SERVICES_INIT),
    PATH_SERVICES_AUTH: _available(_AUTH_PY),
    PATH_STANDALONE: _available(_STANDALONE_PY),
    PATH_CONFIG_YML: _FixtureEntry(
        availability=SnapshotFileAvailability.UNSUPPORTED,
        content=_CONFIG_YML,
        language_hint="yaml",
        message="Language/format is outside Python-only analyzer support",
    ),
    PATH_LOGO_BIN: _FixtureEntry(
        availability=SnapshotFileAvailability.BINARY,
        content=None,
        language_hint="binary",
        message="Binary asset; text content is not provided",
    ),
    PATH_TRUNCATED: _FixtureEntry(
        availability=SnapshotFileAvailability.TRUNCATED,
        content=_TRUNCATED_PY,
        content_truncated=True,
        language_hint="python",
        message="Provider returned truncated source; treat as incomplete",
    ),
    PATH_KNOWN_MISSING: _FixtureEntry(
        availability=SnapshotFileAvailability.MISSING,
        content=None,
        language_hint="python",
        message="Path is known missing at this revision",
    ),
    PATH_PACKAGES_INIT: _available(_PACKAGES_INIT),
    PATH_PKG_A_INIT: _available(_PKG_A_INIT),
    PATH_PKG_A_UTIL: _available(_PKG_A_UTIL),
    PATH_PKG_B_INIT: _available(_PKG_B_INIT),
    PATH_PKG_B_UTIL: _available(_PKG_B_UTIL),
    PATH_ALPHA_INIT: _available(_ALPHA_INIT),
    PATH_ALPHA_MOD_A: _available(_ALPHA_MOD_A),
    PATH_ALPHA_MOD_B: _available(_ALPHA_MOD_B),
    PATH_FEATURES_INIT: _available(_FEATURES_INIT),
    PATH_FEATURES_ALIASES: _available(_FEATURES_ALIASES),
    PATH_FEATURES_TYPED: _available(_FEATURES_TYPED),
    PATH_FEATURES_CONDITIONAL: _available(_FEATURES_CONDITIONAL),
    PATH_FEATURES_DECORATED: _available(_FEATURES_DECORATED),
    PATH_FEATURES_BROKEN: _available(_FEATURES_BROKEN),
    PATH_SCRIPTS_RUN: _available(_SCRIPTS_RUN),
    PATH_NAMESPACE_ALONE: _available(_NAMESPACE_ALONE),
    PATH_REQUIREMENTS: _FixtureEntry(
        availability=SnapshotFileAvailability.UNSUPPORTED,
        content=_REQUIREMENTS_TXT,
        language_hint="text",
        message="Dependency manifest — not Python source; used as external evidence",
    ),
    PATH_FEATURES_EXTERNAL: _available(_FEATURES_EXTERNAL),
    PATH_FEATURES_MISSING: _available(_FEATURES_MISSING),
    PATH_FEATURES_RELATIVE_UP: _available(_FEATURES_RELATIVE_UP),
    PATH_FEATURES_REFERENCES: _available(_FEATURES_REFERENCES),
}

_HEAD_INVENTORY: dict[str, _FixtureEntry] = {
    **_CORE_INVENTORY,
    PATH_UTILS_HELPERS: _available(_HELPERS_PY_HEAD),
    PATH_SERVICES_BILLING: _available(_BILLING_PY),
    PATH_SERVICES_PAYMENTS: _available(_PAYMENTS_PY_HEAD),
}

# Base revision: no billing; includes legacy util; older payments/auth/helpers.
_BASE_INVENTORY: dict[str, _FixtureEntry] = {
    **_CORE_INVENTORY,
    PATH_SERVICES_AUTH: _available(_AUTH_PY_BASE),
    PATH_SERVICES_PAYMENTS: _available(_PAYMENTS_PY_BASE),
    PATH_SERVICES_LEGACY: _available(_LEGACY_UTIL_PY),
}


# Additional repository IDs that reuse the impact mini-repo inventories so
# Phase 5.5.6 end-to-end runs can share one structural fixture across CI/PR/HR IDs.
_SNAPSHOT_ALIAS_REPOSITORY_IDS: tuple[str, ...] = (
    SNAPSHOT_REPOSITORY_ID,
    "github:repository:ci-fixture",
    "github:repository:ci-fixture-historical-rich",
    "github:repository:ci-fixture-historical-clean",
    "github:repository:ci-fixture-historical-missing",
    "github:repository:ci-fixture-historical-insufficient",
)


class MockRepositorySnapshotProvider:
    """Deterministic CI repository snapshot provider (mock only)."""

    def __init__(self) -> None:
        inventories = {
            SNAPSHOT_HEAD_REVISION: dict(_HEAD_INVENTORY),
            SNAPSHOT_BASE_REVISION: dict(_BASE_INVENTORY),
        }
        self._repositories: dict[str, dict[str, dict[str, _FixtureEntry]]] = {
            repo_id: {
                SNAPSHOT_HEAD_REVISION: dict(_HEAD_INVENTORY),
                SNAPSHOT_BASE_REVISION: dict(_BASE_INVENTORY),
            }
            for repo_id in _SNAPSHOT_ALIAS_REPOSITORY_IDS
        }
        # Keep a shared reference shape for clarity (each repo gets its own copy above).
        _ = inventories
        # Phase 5.6.2 — dedicated test-discovery fixture inventories (lazy import).
        from app.change_intelligence.providers.mock_test_discovery_fixtures import (
            TEST_DISCOVERY_EMPTY_REVISION,
            TEST_DISCOVERY_REPOSITORY_ID,
            TEST_DISCOVERY_REVISION,
            build_empty_test_discovery_inventory,
            build_test_discovery_inventory,
        )

        self._repositories[TEST_DISCOVERY_REPOSITORY_ID] = {
            TEST_DISCOVERY_REVISION: build_test_discovery_inventory(),
            TEST_DISCOVERY_EMPTY_REVISION: build_empty_test_discovery_inventory(),
        }
        # Phase 5.6.3 — test↔production relationship fixture inventories.
        from app.change_intelligence.providers.mock_test_relationship_fixtures import (
            TEST_RELATIONSHIP_INCOMPLETE_REVISION,
            TEST_RELATIONSHIP_REPOSITORY_ID,
            TEST_RELATIONSHIP_REVISION,
            build_incomplete_test_relationship_inventory,
            build_test_relationship_inventory,
        )

        self._repositories[TEST_RELATIONSHIP_REPOSITORY_ID] = {
            TEST_RELATIONSHIP_REVISION: build_test_relationship_inventory(),
            TEST_RELATIONSHIP_INCOMPLETE_REVISION: (
                build_incomplete_test_relationship_inventory()
            ),
        }
        from app.change_intelligence.providers.mock_test_pipeline_fixtures import (
            TEST_PIPELINE_BASE_REVISION,
            TEST_PIPELINE_EMPTY_REVISION,
            TEST_PIPELINE_HEAD_REVISION,
            TEST_PIPELINE_PARTIAL_REVISION,
            TEST_PIPELINE_REPOSITORY_ID,
            TEST_PIPELINE_TRUNCATED_REVISION,
            build_test_pipeline_base_inventory,
            build_test_pipeline_empty_inventory,
            build_test_pipeline_head_inventory,
            build_test_pipeline_partial_inventory,
            build_test_pipeline_truncated_inventory,
        )

        self._repositories[TEST_PIPELINE_REPOSITORY_ID] = {
            TEST_PIPELINE_BASE_REVISION: build_test_pipeline_base_inventory(),
            TEST_PIPELINE_HEAD_REVISION: build_test_pipeline_head_inventory(),
            TEST_PIPELINE_PARTIAL_REVISION: build_test_pipeline_partial_inventory(),
            TEST_PIPELINE_EMPTY_REVISION: build_test_pipeline_empty_inventory(),
            TEST_PIPELINE_TRUNCATED_REVISION: build_test_pipeline_truncated_inventory(),
        }

    def known_paths(self, repository_id: str, revision: str) -> list[str]:
        """Existing paths at revision (excludes MISSING). Test/helper API."""
        inventory = self._repositories.get(repository_id, {}).get(revision)
        if inventory is None:
            return []
        return sorted(
            path
            for path, entry in inventory.items()
            if entry.availability != SnapshotFileAvailability.MISSING
        )

    async def list_paths(
        self, request: RepositoryPathInventoryRequest
    ) -> RepositoryPathInventoryResult:
        repo = self._repositories.get(request.repository_id)
        if repo is None:
            return RepositoryPathInventoryResult(
                repository_id=request.repository_id,
                revision=request.revision,
                status=SnapshotResultStatus.REPOSITORY_NOT_FOUND,
                paths=[],
                completeness=InventoryCompleteness.UNAVAILABLE,
                limitations=[
                    "Repository is not present in the mock snapshot inventory",
                ],
                message=f"Unknown repository_id: {request.repository_id}",
            )
        inventory = repo.get(request.revision)
        if inventory is None:
            return RepositoryPathInventoryResult(
                repository_id=request.repository_id,
                revision=request.revision,
                status=SnapshotResultStatus.REVISION_NOT_FOUND,
                paths=[],
                completeness=InventoryCompleteness.UNAVAILABLE,
                limitations=[
                    "Revision is not present in the mock snapshot inventory",
                ],
                message=f"Unknown revision for repository: {request.revision}",
            )

        paths = sorted(
            path
            for path, entry in inventory.items()
            if entry.availability != SnapshotFileAvailability.MISSING
        )
        return RepositoryPathInventoryResult(
            repository_id=request.repository_id,
            revision=request.revision,
            status=SnapshotResultStatus.OK,
            paths=paths,
            completeness=InventoryCompleteness.COMPLETE,
            limitations=[
                "Inventory lists known existing paths at this mock revision only",
                "Inventory completeness does not imply selected-path snapshot coverage",
                "Missing-marked fixture paths are omitted from inventory",
            ],
            message=None,
        )

    async def get_snapshot(
        self, request: RepositorySnapshotRequest
    ) -> RepositorySnapshotResult:
        if request.scope != SnapshotScopeKind.SELECTED_PATHS:
            return self._error_result(
                request,
                status=SnapshotResultStatus.PARTIAL,
                message=f"Unsupported snapshot scope: {request.scope}",
                limitations=[
                    "Only selected_paths scope is implemented by the mock provider",
                    "Selected-path results never imply a complete repository snapshot",
                ],
            )

        repo = self._repositories.get(request.repository_id)
        if repo is None:
            return self._error_result(
                request,
                status=SnapshotResultStatus.REPOSITORY_NOT_FOUND,
                message=f"Unknown repository_id: {request.repository_id}",
                limitations=[
                    "Repository is not present in the mock snapshot inventory",
                    "Selected-path results never imply a complete repository snapshot",
                ],
            )

        inventory = repo.get(request.revision)
        if inventory is None:
            return self._error_result(
                request,
                status=SnapshotResultStatus.REVISION_NOT_FOUND,
                message=f"Unknown revision for repository: {request.revision}",
                limitations=[
                    "Revision is not present in the mock snapshot inventory",
                    "Selected-path results never imply a complete repository snapshot",
                ],
            )

        # Preserve request order; de-duplicate while keeping first occurrence.
        seen: set[str] = set()
        ordered_paths: list[str] = []
        for path in request.paths:
            if path in seen:
                continue
            seen.add(path)
            ordered_paths.append(path)

        files: list[RepositoryFileSnapshot] = []
        available: list[str] = []
        missing: list[str] = []
        truncated: list[str] = []
        binary: list[str] = []
        unsupported: list[str] = []

        for path in ordered_paths:
            entry = inventory.get(path)
            if entry is None:
                files.append(
                    RepositoryFileSnapshot(
                        path=path,
                        revision=request.revision,
                        availability=SnapshotFileAvailability.MISSING,
                        content=None,
                        content_truncated=False,
                        message="Path not found in mock inventory at this revision",
                    )
                )
                missing.append(path)
                continue

            content = entry.content
            byte_size = None if content is None else len(content.encode())
            sha = (
                None
                if content is None
                else _content_sha(path, request.revision, content)
            )
            files.append(
                RepositoryFileSnapshot(
                    path=path,
                    revision=request.revision,
                    availability=entry.availability,
                    content=content,
                    content_truncated=entry.content_truncated,
                    language_hint=entry.language_hint,
                    byte_size=byte_size,
                    sha=sha,
                    message=entry.message,
                )
            )
            if entry.availability == SnapshotFileAvailability.AVAILABLE:
                available.append(path)
            elif entry.availability == SnapshotFileAvailability.MISSING:
                missing.append(path)
            elif entry.availability == SnapshotFileAvailability.TRUNCATED:
                truncated.append(path)
            elif entry.availability == SnapshotFileAvailability.BINARY:
                binary.append(path)
            elif entry.availability == SnapshotFileAvailability.UNSUPPORTED:
                unsupported.append(path)

        limitations = [
            "Snapshot scope is selected_paths only; complete_repository_snapshot is false",
            "Mock provider does not perform AST, import resolution, or impact analysis",
        ]
        if not ordered_paths:
            limitations.append(
                "No paths requested; empty selected_paths result is not a full-tree snapshot"
            )
        if missing:
            limitations.append("One or more requested paths are missing at this revision")
        if truncated:
            limitations.append(
                "One or more requested paths returned truncated content"
            )
        if unsupported:
            limitations.append(
                "One or more requested paths use unsupported languages/formats"
            )
        if binary:
            limitations.append("One or more requested paths are binary")

        has_incomplete = bool(missing or truncated or binary or unsupported)
        status = (
            SnapshotResultStatus.PARTIAL if has_incomplete else SnapshotResultStatus.OK
        )
        # Empty request is OK for the empty selection, still not a full snapshot.
        if not ordered_paths:
            status = SnapshotResultStatus.OK

        coverage = SnapshotCoverage(
            repository_id=request.repository_id,
            revision=request.revision,
            scope=SnapshotScopeKind.SELECTED_PATHS,
            paths_requested=list(ordered_paths),
            paths_returned=[item.path for item in files],
            available_paths=available,
            missing_paths=missing,
            truncated_paths=truncated,
            binary_paths=binary,
            unsupported_paths=unsupported,
            complete_repository_snapshot=False,
            limitations=limitations,
        )
        message = None
        if not ordered_paths:
            message = (
                "No paths requested under selected_paths scope; "
                "returned an empty file list without claiming full repository coverage"
            )
        elif has_incomplete:
            message = "Snapshot completed with incomplete or non-analyzable paths"

        return RepositorySnapshotResult(
            repository_id=request.repository_id,
            revision=request.revision,
            status=status,
            files=files,
            coverage=coverage,
            message=message,
        )

    @staticmethod
    def _error_result(
        request: RepositorySnapshotRequest,
        *,
        status: SnapshotResultStatus,
        message: str,
        limitations: list[str],
    ) -> RepositorySnapshotResult:
        requested = list(dict.fromkeys(request.paths))
        return RepositorySnapshotResult(
            repository_id=request.repository_id,
            revision=request.revision,
            status=status,
            files=[],
            coverage=SnapshotCoverage(
                repository_id=request.repository_id,
                revision=request.revision,
                scope=request.scope,
                paths_requested=requested,
                paths_returned=[],
                available_paths=[],
                missing_paths=[],
                truncated_paths=[],
                binary_paths=[],
                unsupported_paths=[],
                complete_repository_snapshot=False,
                limitations=limitations,
            ),
            message=message,
        )
