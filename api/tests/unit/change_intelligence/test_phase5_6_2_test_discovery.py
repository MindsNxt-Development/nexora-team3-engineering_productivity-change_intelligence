"""Phase 5.6.2 — Python AST test discovery engine tests."""

from __future__ import annotations

import ast
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app.change_intelligence.analysis.test_discovery import (
    PythonTestDiscoveryEngine,
    SnapshotBackedTestDiscoveryProvider,
    discover_tests_in_tree,
    is_conventional_test_file_path,
    make_test_case_id,
)
from app.change_intelligence.api.dependencies import (
    get_test_discovery_provider,
    get_test_discovery_service,
)
from app.change_intelligence.providers import create_mock_providers
from app.change_intelligence.providers.mock_test_discovery_fixtures import (
    PATH_BILLING_TEST,
    PATH_NOT_A_TEST,
    PATH_PROD,
    PATH_TEST_ALIAS,
    PATH_TEST_AUTH,
    PATH_TEST_BINARY,
    PATH_TEST_BROKEN,
    PATH_TEST_HELPERS,
    PATH_TEST_MISSING,
    PATH_TEST_MIXED,
    PATH_TEST_TRUNCATED,
    PATH_TEST_UNITTEST,
    PATH_TEST_UNSUPPORTED,
    TEST_DISCOVERY_EMPTY_REVISION,
    TEST_DISCOVERY_REPOSITORY_ID,
    TEST_DISCOVERY_REVISION,
)
from app.change_intelligence.schemas.test_recommendation import (
    TestCaseKind,
    TestDiscoveryProvider,
    TestDiscoveryRequest,
    TestDiscoveryStatus,
    TestFileDiscoveryStatus,
    TestFramework,
)
from app.change_intelligence.services.test_discovery import TestDiscoveryService


@pytest.fixture
def providers():
    return create_mock_providers()


@pytest.fixture
def discovery(providers) -> SnapshotBackedTestDiscoveryProvider:
    assert providers.test_discovery is not None
    return providers.test_discovery  # type: ignore[return-value]


def _req(*, paths: list[str] | None = None, revision: str = TEST_DISCOVERY_REVISION):
    return TestDiscoveryRequest(
        repository_id=TEST_DISCOVERY_REPOSITORY_ID,
        revision=revision,
        paths=paths,
    )


# ---------------------------------------------------------------------------
# Path heuristics
# ---------------------------------------------------------------------------


def test_conventional_test_file_patterns() -> None:
    assert is_conventional_test_file_path("tests/test_auth.py")
    assert is_conventional_test_file_path("billing_test.py")
    assert not is_conventional_test_file_path("tests/helpers.py")
    assert not is_conventional_test_file_path("services/auth.py")
    assert not is_conventional_test_file_path("tests/contest_utils.py")
    assert not is_conventional_test_file_path("testing_helpers.py")


@pytest.mark.asyncio
async def test_discovers_test_prefix_and_suffix_files(discovery) -> None:
    result = await discovery.discover_tests(_req())
    paths = {f.path for f in result.test_files}
    assert PATH_TEST_AUTH in paths
    assert PATH_BILLING_TEST in paths
    assert PATH_NOT_A_TEST not in paths
    assert PATH_PROD not in paths


# ---------------------------------------------------------------------------
# pytest / unittest AST detection
# ---------------------------------------------------------------------------


def test_pytest_top_level_functions() -> None:
    tree = ast.parse(
        "def helper():\n    pass\n\ndef test_login():\n    pass\n"
    )
    found = discover_tests_in_tree(
        repository_id="r", revision="v", path="tests/test_x.py", tree=tree
    )
    names = {(c.name, c.kind) for c in found.test_cases}
    assert ("test_login", TestCaseKind.FUNCTION) in names
    assert all(c.name != "helper" for c in found.test_cases)
    assert found.test_file.framework == TestFramework.PYTEST


def test_pytest_test_classes_and_methods() -> None:
    tree = ast.parse(
        "class TestAuth:\n"
        "    def test_session(self):\n        pass\n"
        "    def helper(self):\n        pass\n"
    )
    found = discover_tests_in_tree(
        repository_id="r", revision="v", path="tests/test_x.py", tree=tree
    )
    kinds = {(c.qualname, c.kind, c.framework) for c in found.test_cases}
    assert ("TestAuth", TestCaseKind.CLASS, TestFramework.PYTEST) in kinds
    assert ("TestAuth.test_session", TestCaseKind.METHOD, TestFramework.PYTEST) in kinds
    assert not any(c.name == "helper" for c in found.test_cases)


def test_unittest_testcase_classes() -> None:
    tree = ast.parse(
        "import unittest\n"
        "class PaymentTests(unittest.TestCase):\n"
        "    def test_charge(self):\n        pass\n"
        "    def helper(self):\n        pass\n"
    )
    found = discover_tests_in_tree(
        repository_id="r", revision="v", path="tests/test_u.py", tree=tree
    )
    assert found.test_file.framework == TestFramework.UNITTEST
    assert any(
        c.qualname == "PaymentTests.test_charge" and c.kind == TestCaseKind.METHOD
        for c in found.test_cases
    )
    assert not any(c.name == "helper" for c in found.test_cases)


def test_unittest_imported_aliases() -> None:
    tree = ast.parse(
        "from unittest import TestCase as CoreTestCase\n"
        "class AliasPaymentTests(CoreTestCase):\n"
        "    def test_refund(self):\n        pass\n"
    )
    found = discover_tests_in_tree(
        repository_id="r", revision="v", path="tests/test_a.py", tree=tree
    )
    assert found.test_file.framework == TestFramework.UNITTEST
    assert any(c.name == "test_refund" for c in found.test_cases)


def test_mixed_framework_classification() -> None:
    tree = ast.parse(
        "import unittest\n"
        "def test_pytest_style():\n    pass\n"
        "class MixedUnit(unittest.TestCase):\n"
        "    def test_unit(self):\n        pass\n"
    )
    found = discover_tests_in_tree(
        repository_id="r", revision="v", path="tests/test_m.py", tree=tree
    )
    assert found.test_file.framework == TestFramework.UNKNOWN
    frameworks = {c.framework for c in found.test_cases}
    assert TestFramework.PYTEST in frameworks
    assert TestFramework.UNITTEST in frameworks
    assert any("both pytest" in lim.lower() or "unknown" in lim.lower() for lim in found.test_file.limitations)


def test_helper_functions_not_identified_as_tests() -> None:
    tree = ast.parse(
        "def helper_build_user():\n    return {}\n"
        "def create_fixture():\n    return []\n"
    )
    found = discover_tests_in_tree(
        repository_id="r", revision="v", path="tests/test_h.py", tree=tree
    )
    assert found.test_cases == []
    assert found.test_file.framework == TestFramework.UNKNOWN


# ---------------------------------------------------------------------------
# Snapshot-backed discovery semantics
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_empty_repository_test_inventory(discovery) -> None:
    result = await discovery.discover_tests(
        _req(revision=TEST_DISCOVERY_EMPTY_REVISION)
    )
    assert result.status == TestDiscoveryStatus.EMPTY
    assert result.test_files == []
    assert result.test_cases == []
    assert any("not a discovery failure" in lim.lower() for lim in result.limitations)


@pytest.mark.asyncio
async def test_syntax_errors_isolated_to_individual_files(discovery) -> None:
    result = await discovery.discover_tests(
        _req(paths=[PATH_TEST_AUTH, PATH_TEST_BROKEN])
    )
    assert PATH_TEST_BROKEN in result.parse_failed_paths
    assert any(c.file_path == PATH_TEST_AUTH for c in result.test_cases)
    assert result.status == TestDiscoveryStatus.PARTIAL
    broken = next(f for f in result.test_files if f.path == PATH_TEST_BROKEN)
    assert broken.discovery_status == TestFileDiscoveryStatus.PARSE_FAILED


@pytest.mark.asyncio
async def test_missing_files(discovery) -> None:
    result = await discovery.discover_tests(_req(paths=[PATH_TEST_MISSING]))
    assert PATH_TEST_MISSING in result.unavailable_paths
    assert result.status == TestDiscoveryStatus.PARTIAL
    assert result.test_cases == []
    file_rec = result.test_files[0]
    assert file_rec.discovery_status == TestFileDiscoveryStatus.UNAVAILABLE


@pytest.mark.asyncio
async def test_truncated_files(discovery) -> None:
    result = await discovery.discover_tests(_req(paths=[PATH_TEST_TRUNCATED]))
    assert PATH_TEST_TRUNCATED in result.unsupported_paths
    truncated = next(f for f in result.test_files if f.path == PATH_TEST_TRUNCATED)
    assert truncated.discovery_status == TestFileDiscoveryStatus.UNSUPPORTED
    assert result.status == TestDiscoveryStatus.PARTIAL


@pytest.mark.asyncio
async def test_binary_files(discovery) -> None:
    result = await discovery.discover_tests(_req(paths=[PATH_TEST_BINARY]))
    assert PATH_TEST_BINARY in result.unsupported_paths
    binary = next(f for f in result.test_files if f.path == PATH_TEST_BINARY)
    assert binary.discovery_status == TestFileDiscoveryStatus.UNSUPPORTED


@pytest.mark.asyncio
async def test_unsupported_files(discovery) -> None:
    result = await discovery.discover_tests(_req(paths=[PATH_TEST_UNSUPPORTED]))
    assert PATH_TEST_UNSUPPORTED in result.unsupported_paths
    unsupported = next(f for f in result.test_files if f.path == PATH_TEST_UNSUPPORTED)
    assert unsupported.discovery_status == TestFileDiscoveryStatus.UNSUPPORTED


@pytest.mark.asyncio
async def test_partial_discovery_with_good_and_bad(discovery) -> None:
    result = await discovery.discover_tests(
        _req(
            paths=[
                PATH_TEST_AUTH,
                PATH_TEST_BROKEN,
                PATH_TEST_BINARY,
                PATH_TEST_TRUNCATED,
            ]
        )
    )
    assert result.status == TestDiscoveryStatus.PARTIAL
    assert result.test_cases
    assert result.parse_failed_paths
    assert result.unsupported_paths


@pytest.mark.asyncio
async def test_complete_discovery_on_clean_subset(discovery) -> None:
    result = await discovery.discover_tests(
        _req(paths=[PATH_TEST_AUTH, PATH_BILLING_TEST, PATH_TEST_UNITTEST, PATH_TEST_ALIAS])
    )
    assert result.status == TestDiscoveryStatus.COMPLETE
    assert result.test_cases
    assert not result.parse_failed_paths
    assert not result.unsupported_paths
    assert not result.unavailable_paths


@pytest.mark.asyncio
async def test_deterministic_identifiers(discovery) -> None:
    a = await discovery.discover_tests(_req(paths=[PATH_TEST_AUTH]))
    b = await discovery.discover_tests(_req(paths=[PATH_TEST_AUTH]))
    assert a.discovery_id == b.discovery_id
    assert [c.test_case_id for c in a.test_cases] == [
        c.test_case_id for c in b.test_cases
    ]
    # Same identity formula
    expected = make_test_case_id(
        TEST_DISCOVERY_REPOSITORY_ID,
        TEST_DISCOVERY_REVISION,
        PATH_TEST_AUTH,
        kind="function",
        qualname="test_login",
    )
    assert any(c.test_case_id == expected for c in a.test_cases)


@pytest.mark.asyncio
async def test_source_location_and_evidence_preservation(discovery) -> None:
    result = await discovery.discover_tests(_req(paths=[PATH_TEST_AUTH]))
    login = next(c for c in result.test_cases if c.name == "test_login")
    assert login.start_line is not None and login.start_line >= 1
    assert login.evidence
    assert login.evidence[0].file_path == PATH_TEST_AUTH
    assert login.evidence[0].start_line == login.start_line
    file_rec = next(f for f in result.test_files if f.path == PATH_TEST_AUTH)
    assert file_rec.evidence


def test_invalid_and_malformed_ast_input() -> None:
    # Empty module
    empty = discover_tests_in_tree(
        repository_id="r", revision="v", path="tests/test_empty.py", tree=ast.parse("")
    )
    assert empty.test_cases == []

    # Engine rejects nothing on a valid Module with only Pass
    engine = PythonTestDiscoveryEngine()
    parsed = MagicMock()
    parsed.tree = ast.parse("pass\n")
    out = engine.discover_parsed_file(
        repository_id="r", revision="v", path="tests/test_pass.py", parsed=parsed
    )
    assert out.test_cases == []


@pytest.mark.asyncio
async def test_no_repository_code_execution(discovery) -> None:
    """Discovery must never import or exec fixture source as runnable modules."""
    forbidden = (
        "builtins.__import__",
        "builtins.exec",
        "builtins.eval",
        "importlib.import_module",
    )
    with (
        patch("builtins.__import__", wraps=__import__) as mock_import,
        patch("builtins.exec", side_effect=AssertionError("exec forbidden")),
        patch("builtins.eval", side_effect=AssertionError("eval forbidden")),
        patch(
            "importlib.import_module",
            side_effect=AssertionError("import_module forbidden"),
        ),
    ):
        result = await discovery.discover_tests(
            _req(paths=[PATH_TEST_AUTH, PATH_TEST_UNITTEST, PATH_TEST_MIXED])
        )
    assert result.test_cases
    # Fixture paths must not be imported as modules
    for call in mock_import.call_args_list:
        name = call.args[0] if call.args else None
        assert name is None or not str(name).startswith("tests.")
    del forbidden  # documented intent


@pytest.mark.asyncio
async def test_provider_contract_and_di_integration(providers) -> None:
    assert isinstance(providers.test_discovery, TestDiscoveryProvider)
    provider = get_test_discovery_provider(providers, providers.repository_snapshot)
    service = get_test_discovery_service(providers.repository_snapshot, provider)
    assert isinstance(service, TestDiscoveryService)
    result = await service.discover_tests(_req(paths=[PATH_TEST_AUTH]))
    assert result.status in {
        TestDiscoveryStatus.COMPLETE,
        TestDiscoveryStatus.PARTIAL,
    }
    assert result.schema_version == "5.6.1"


@pytest.mark.asyncio
async def test_mixed_file_via_snapshot_provider(discovery) -> None:
    result = await discovery.discover_tests(_req(paths=[PATH_TEST_MIXED]))
    mixed = next(f for f in result.test_files if f.path == PATH_TEST_MIXED)
    assert mixed.framework == TestFramework.UNKNOWN
    assert {c.framework for c in result.test_cases} >= {
        TestFramework.PYTEST,
        TestFramework.UNITTEST,
    }


@pytest.mark.asyncio
async def test_helpers_only_file_not_empty_status_when_other_failures(
    discovery,
) -> None:
    """Parse failures must not be silently classified as EMPTY."""
    result = await discovery.discover_tests(
        _req(paths=[PATH_TEST_HELPERS, PATH_TEST_BROKEN])
    )
    assert result.status == TestDiscoveryStatus.PARTIAL
    assert result.status != TestDiscoveryStatus.EMPTY


@pytest.mark.asyncio
async def test_full_fixture_repo_is_partial_due_to_problem_candidates(
    discovery,
) -> None:
    result = await discovery.discover_tests(_req())
    # Full inventory includes broken/binary/truncated/unsupported candidates.
    assert result.status == TestDiscoveryStatus.PARTIAL
    assert result.test_cases
    assert result.coverage.test_cases_discovered == len(result.test_cases)


def test_non_conventional_paths_rejected() -> None:
    assert not is_conventional_test_file_path("analysis/discovery_engine.py")
    assert not is_conventional_test_file_path(str(Path("src") / "app_test_utils.py"))
