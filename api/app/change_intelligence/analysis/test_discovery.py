"""Phase 5.6.2 — deterministic Python AST test discovery.

Uses stdlib ``ast.parse`` only. Never imports, executes, or evaluates
repository modules. Discovers pytest- and unittest-style tests into
Phase 5.6.1 contracts.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from hashlib import sha1
from pathlib import PurePosixPath

from app.change_intelligence.analysis.python_parser import (
    DEFAULT_MAX_SOURCE_BYTES,
    ParseSkip,
    ParsedPythonFile,
    parse_snapshot_file,
)
from app.change_intelligence.providers.contracts import RepositorySnapshotProvider
from app.change_intelligence.schemas.dependency_extraction import (
    ExtractionFileErrorCategory,
)
from app.change_intelligence.schemas.repository_snapshot import (
    RepositoryPathInventoryRequest,
    RepositorySnapshotRequest,
    SnapshotFileAvailability,
    SnapshotResultStatus,
    SnapshotScopeKind,
)
from app.change_intelligence.schemas.test_recommendation import (
    TestCase,
    TestCaseDiscoveryStatus,
    TestCaseKind,
    TestDiscoveryCoverage,
    TestDiscoveryProvenance,
    TestDiscoveryRequest,
    TestDiscoveryResult,
    TestDiscoveryStatus,
    TestEvidenceReference,
    TestFile,
    TestFileDiscoveryStatus,
    TestFramework,
)

_TEST_FILE_PREFIX = re.compile(r"^test_.*\.py$")
_TEST_FILE_SUFFIX = re.compile(r"^.*_test\.py$")
_TEST_NAME = re.compile(r"^test_.+")
_PYTEST_CLASS = re.compile(r"^Test.+")


def is_conventional_test_file_path(path: str) -> bool:
    """True for ``test_*.py`` / ``*_test.py`` basenames only."""
    name = PurePosixPath(path.replace("\\", "/")).name
    return bool(_TEST_FILE_PREFIX.match(name) or _TEST_FILE_SUFFIX.match(name))


def _digest(*parts: str) -> str:
    return sha1("|".join(parts).encode()).hexdigest()[:16]


def make_test_file_id(repository_id: str, revision: str, path: str) -> str:
    return f"testfile:{_digest(repository_id, revision, path)}"


def make_test_case_id(
    repository_id: str,
    revision: str,
    path: str,
    *,
    kind: str,
    qualname: str,
) -> str:
    return f"testcase:{_digest(repository_id, revision, path, kind, qualname)}"


def discovery_id(repository_id: str, revision: str, fingerprint: str) -> str:
    return f"discovery:{_digest(repository_id, revision, fingerprint)}"


@dataclass
class _ImportAliases:
    """Static unittest.TestCase alias tracking — no import execution."""

    module_aliases: set[str] = field(default_factory=set)  # names bound to unittest module
    testcase_aliases: set[str] = field(default_factory=set)  # names bound to TestCase class

    def observes_unittest(self) -> bool:
        return bool(self.module_aliases or self.testcase_aliases)


def _collect_unittest_aliases(tree: ast.AST) -> _ImportAliases:
    aliases = _ImportAliases()
    for node in getattr(tree, "body", []):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "unittest" or alias.name.startswith("unittest."):
                    aliases.module_aliases.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module == "unittest":
                for alias in node.names:
                    if alias.name == "TestCase":
                        aliases.testcase_aliases.add(alias.asname or "TestCase")
                    elif alias.name == "*":
                        # Star-import: only treat bare TestCase as possible — mark soft.
                        aliases.testcase_aliases.add("TestCase")
                        aliases.module_aliases.add("unittest")
            elif node.module and node.module.startswith("unittest."):
                for alias in node.names:
                    if alias.name == "TestCase":
                        aliases.testcase_aliases.add(alias.asname or "TestCase")
    return aliases


def _base_is_unittest_testcase(base: ast.expr, aliases: _ImportAliases) -> bool:
    if isinstance(base, ast.Name):
        return base.id in aliases.testcase_aliases
    if isinstance(base, ast.Attribute) and isinstance(base.value, ast.Name):
        return (
            base.attr == "TestCase"
            and base.value.id in aliases.module_aliases
        )
    return False


def _class_is_unittest(node: ast.ClassDef, aliases: _ImportAliases) -> bool:
    return any(_base_is_unittest_testcase(base, aliases) for base in node.bases)


def _end_lineno(node: ast.AST) -> int | None:
    end = getattr(node, "end_lineno", None)
    if isinstance(end, int) and end >= 1:
        return end
    lineno = getattr(node, "lineno", None)
    return lineno if isinstance(lineno, int) and lineno >= 1 else None


def _evidence(
    *,
    path: str,
    revision: str,
    summary: str,
    line: int | None,
    suffix: str,
) -> TestEvidenceReference:
    ref = f"{path}:{line}" if line else path
    return TestEvidenceReference(
        evidence_id=f"ev:{_digest(path, revision, summary, suffix)}",
        source_kind=TestDiscoveryProvenance.AST_PARSE,
        reference=ref,
        summary=summary,
        file_path=path,
        start_line=line,
        end_line=line,
        revision=revision,
    )


@dataclass
class _FileDiscovery:
    test_file: TestFile
    test_cases: list[TestCase]
    frameworks_seen: set[TestFramework]


def discover_tests_in_tree(
    *,
    repository_id: str,
    revision: str,
    path: str,
    tree: ast.AST,
    file_status: TestFileDiscoveryStatus = TestFileDiscoveryStatus.DISCOVERED,
    extra_limitations: list[str] | None = None,
) -> _FileDiscovery:
    """Extract test cases from a parsed module AST."""
    aliases = _collect_unittest_aliases(tree)
    cases: list[TestCase] = []
    frameworks: set[TestFramework] = set()
    file_id = make_test_file_id(repository_id, revision, path)
    limitations = list(extra_limitations or [])

    for node in getattr(tree, "body", []):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if not _TEST_NAME.match(node.name):
                continue
            frameworks.add(TestFramework.PYTEST)
            qual = node.name
            line = getattr(node, "lineno", None)
            cases.append(
                TestCase(
                    test_case_id=make_test_case_id(
                        repository_id, revision, path, kind="function", qualname=qual
                    ),
                    repository_id=repository_id,
                    revision=revision,
                    test_file_id=file_id,
                    file_path=path,
                    name=node.name,
                    qualname=qual,
                    kind=TestCaseKind.FUNCTION,
                    framework=TestFramework.PYTEST,
                    discovery_status=TestCaseDiscoveryStatus.DISCOVERED,
                    start_line=line if isinstance(line, int) else None,
                    end_line=_end_lineno(node),
                    evidence=[
                        _evidence(
                            path=path,
                            revision=revision,
                            summary=f"pytest function {node.name}",
                            line=line if isinstance(line, int) else None,
                            suffix=qual,
                        )
                    ],
                    explanation=f"AST: top-level pytest-style function '{node.name}'",
                )
            )
        elif isinstance(node, ast.ClassDef):
            is_unittest = _class_is_unittest(node, aliases)
            is_pytest_class = bool(_PYTEST_CLASS.match(node.name)) and not is_unittest
            if not is_unittest and not is_pytest_class:
                continue

            framework = (
                TestFramework.UNITTEST if is_unittest else TestFramework.PYTEST
            )
            frameworks.add(framework)
            class_line = getattr(node, "lineno", None)
            cases.append(
                TestCase(
                    test_case_id=make_test_case_id(
                        repository_id,
                        revision,
                        path,
                        kind="class",
                        qualname=node.name,
                    ),
                    repository_id=repository_id,
                    revision=revision,
                    test_file_id=file_id,
                    file_path=path,
                    name=node.name,
                    qualname=node.name,
                    kind=TestCaseKind.CLASS,
                    framework=framework,
                    discovery_status=TestCaseDiscoveryStatus.DISCOVERED,
                    start_line=class_line if isinstance(class_line, int) else None,
                    end_line=_end_lineno(node),
                    evidence=[
                        _evidence(
                            path=path,
                            revision=revision,
                            summary=f"{framework.value} class {node.name}",
                            line=class_line if isinstance(class_line, int) else None,
                            suffix=f"class:{node.name}",
                        )
                    ],
                    explanation=(
                        f"AST: {framework.value} test class '{node.name}'"
                        + (
                            " (unittest.TestCase base)"
                            if is_unittest
                            else " (pytest Test* convention)"
                        )
                    ),
                )
            )
            for child in node.body:
                if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                if not _TEST_NAME.match(child.name):
                    continue
                frameworks.add(framework)
                qual = f"{node.name}.{child.name}"
                mline = getattr(child, "lineno", None)
                cases.append(
                    TestCase(
                        test_case_id=make_test_case_id(
                            repository_id,
                            revision,
                            path,
                            kind="method",
                            qualname=qual,
                        ),
                        repository_id=repository_id,
                        revision=revision,
                        test_file_id=file_id,
                        file_path=path,
                        name=child.name,
                        qualname=qual,
                        kind=TestCaseKind.METHOD,
                        framework=framework,
                        discovery_status=TestCaseDiscoveryStatus.DISCOVERED,
                        parent_class_name=node.name,
                        start_line=mline if isinstance(mline, int) else None,
                        end_line=_end_lineno(child),
                        evidence=[
                            _evidence(
                                path=path,
                                revision=revision,
                                summary=f"{framework.value} method {qual}",
                                line=mline if isinstance(mline, int) else None,
                                suffix=qual,
                            )
                        ],
                        explanation=(
                            f"AST: {framework.value} method '{child.name}' "
                            f"in class '{node.name}'"
                        ),
                    )
                )

    if TestFramework.PYTEST in frameworks and TestFramework.UNITTEST in frameworks:
        file_framework = TestFramework.UNKNOWN
        limitations.append(
            "File contains both pytest-style and unittest-style tests; "
            "file-level framework left unknown — see per-case framework"
        )
    elif len(frameworks) == 1:
        file_framework = next(iter(frameworks))
    elif cases:
        file_framework = TestFramework.UNKNOWN
        limitations.append("Tests found but framework classification is ambiguous")
    else:
        file_framework = TestFramework.UNKNOWN
        if aliases.observes_unittest():
            limitations.append(
                "unittest import observed but no TestCase subclasses with test_* methods"
            )
        limitations.append(
            "Conventional test filename without identifiable test cases"
        )

    status = file_status
    if not cases and status == TestFileDiscoveryStatus.DISCOVERED:
        # Candidate file with no extractable tests — still a discovered file inventory hit.
        status = TestFileDiscoveryStatus.DISCOVERED

    test_file = TestFile(
        test_file_id=file_id,
        repository_id=repository_id,
        revision=revision,
        path=path,
        discovery_status=status,
        framework=file_framework,
        provenance=TestDiscoveryProvenance.AST_PARSE,
        evidence=[
            _evidence(
                path=path,
                revision=revision,
                summary="AST module parse for test discovery",
                line=1,
                suffix="module",
            )
        ],
        limitations=limitations,
        explanation=f"AST discovery for {path}: {len(cases)} test case(s)",
    )
    return _FileDiscovery(
        test_file=test_file, test_cases=cases, frameworks_seen=frameworks
    )


def _skip_to_file_status(
    category: ExtractionFileErrorCategory,
) -> tuple[TestFileDiscoveryStatus, str]:
    if category == ExtractionFileErrorCategory.SKIPPED_MISSING:
        return TestFileDiscoveryStatus.UNAVAILABLE, "missing"
    if category == ExtractionFileErrorCategory.SKIPPED_BINARY:
        return TestFileDiscoveryStatus.UNSUPPORTED, "binary"
    if category == ExtractionFileErrorCategory.SKIPPED_UNSUPPORTED:
        return TestFileDiscoveryStatus.UNSUPPORTED, "unsupported"
    if category == ExtractionFileErrorCategory.SKIPPED_TRUNCATED:
        return TestFileDiscoveryStatus.UNSUPPORTED, "truncated"
    if category == ExtractionFileErrorCategory.SKIPPED_NON_PYTHON:
        return TestFileDiscoveryStatus.UNSUPPORTED, "non_python"
    if category in {
        ExtractionFileErrorCategory.SYNTAX_ERROR,
        ExtractionFileErrorCategory.UNICODE_ERROR,
        ExtractionFileErrorCategory.VALUE_ERROR,
        ExtractionFileErrorCategory.RECURSION_ERROR,
        ExtractionFileErrorCategory.PARSE_FAILED,
        ExtractionFileErrorCategory.SIZE_LIMIT,
    }:
        return TestFileDiscoveryStatus.PARSE_FAILED, "parse_failed"
    return TestFileDiscoveryStatus.UNSUPPORTED, "skipped"


class PythonTestDiscoveryEngine:
    """Pure discovery helpers over already-loaded snapshots (no I/O)."""

    __test__ = False

    def discover_parsed_file(
        self,
        *,
        repository_id: str,
        revision: str,
        path: str,
        parsed: ParsedPythonFile,
    ) -> _FileDiscovery:
        return discover_tests_in_tree(
            repository_id=repository_id,
            revision=revision,
            path=path,
            tree=parsed.tree,
        )


# Soft cap for Contents snapshots of conventional test files. Live hybrid
# repositories can contain hundreds of test modules; unbounded Contents
# fan-out hangs Modules 1–12 and can exhaust GitHub rate limits.
DEFAULT_MAX_TEST_SNAPSHOT_CANDIDATES = 80


class SnapshotBackedTestDiscoveryProvider:
    """``TestDiscoveryProvider`` backed by ``RepositorySnapshotProvider``."""

    __test__ = False

    def __init__(
        self,
        snapshot_provider: RepositorySnapshotProvider,
        *,
        max_source_bytes: int = DEFAULT_MAX_SOURCE_BYTES,
        max_snapshot_candidates: int = DEFAULT_MAX_TEST_SNAPSHOT_CANDIDATES,
        engine: PythonTestDiscoveryEngine | None = None,
    ) -> None:
        self._snapshots = snapshot_provider
        self._max_source_bytes = max_source_bytes
        if int(max_snapshot_candidates) < 1:
            raise ValueError("max_snapshot_candidates must be >= 1")
        self._max_snapshot_candidates = int(max_snapshot_candidates)
        self._engine = engine or PythonTestDiscoveryEngine()

    async def discover_tests(
        self, request: TestDiscoveryRequest
    ) -> TestDiscoveryResult:
        analyzed_at = datetime.now(tz=UTC)
        inventory = await self._snapshots.list_paths(
            RepositoryPathInventoryRequest(
                repository_id=request.repository_id,
                revision=request.revision,
            )
        )

        if inventory.status == SnapshotResultStatus.REPOSITORY_NOT_FOUND:
            return self._failed(
                request,
                analyzed_at,
                explanation=inventory.message or "Repository not found",
                limitations=list(inventory.limitations)
                + ["Repository not found for test discovery"],
            )
        if inventory.status == SnapshotResultStatus.REVISION_NOT_FOUND:
            return self._failed(
                request,
                analyzed_at,
                explanation=inventory.message or "Revision not found",
                limitations=list(inventory.limitations)
                + ["Revision not found for test discovery"],
            )

        inventory_paths = list(inventory.paths)
        if request.paths is not None:
            # Explicit selection may include conventional paths omitted from
            # inventory (e.g. MISSING-marked fixtures) so snapshot can report them.
            candidates = sorted(
                {
                    p
                    for p in request.paths
                    if is_conventional_test_file_path(p)
                }
            )
            eligible_considered = len(request.paths)
        else:
            candidates = sorted(
                p for p in inventory_paths if is_conventional_test_file_path(p)
            )
            eligible_considered = len(inventory_paths)
        if not candidates:
            return TestDiscoveryResult(
                discovery_id=discovery_id(
                    request.repository_id, request.revision, "empty"
                ),
                repository_id=request.repository_id,
                revision=request.revision,
                status=TestDiscoveryStatus.EMPTY,
                analyzed_at=analyzed_at,
                coverage=TestDiscoveryCoverage(
                    eligible_paths_considered=eligible_considered,
                    explanation=(
                        "No conventional test_*.py / *_test.py candidates in inventory"
                    ),
                ),
                provenance=[
                    TestDiscoveryProvenance.PATH_INVENTORY,
                    TestDiscoveryProvenance.REPOSITORY_SNAPSHOT,
                ],
                limitations=[
                    "Empty repository test inventory is not a discovery failure",
                    "Only conventional test_*.py and *_test.py paths are candidates",
                ],
                explanation=(
                    "Discovery completed successfully; no conventional test files found"
                ),
            )

        limitations: list[str] = [
            "Test discovery uses AST only — repository code is never executed",
            "Filename conventions alone do not prove a file is a valid test module",
        ]
        if len(candidates) > self._max_snapshot_candidates:
            limitations.append(
                f"Test discovery snapshot capped from {len(candidates)} to "
                f"{self._max_snapshot_candidates} conventional candidates; "
                "remaining candidates were not fetched and must not be treated "
                "as absent"
            )
            candidates = candidates[: self._max_snapshot_candidates]

        snap = await self._snapshots.get_snapshot(
            RepositorySnapshotRequest(
                repository_id=request.repository_id,
                revision=request.revision,
                paths=candidates,
                scope=SnapshotScopeKind.SELECTED_PATHS,
            )
        )

        test_files: list[TestFile] = []
        test_cases: list[TestCase] = []
        unsupported_paths: list[str] = []
        unavailable_paths: list[str] = []
        parse_failed_paths: list[str] = []
        partial_files = 0
        discovered_files = 0

        by_path = {f.path: f for f in snap.files}
        for path in candidates:
            file_snap = by_path.get(path)
            if file_snap is None:
                unavailable_paths.append(path)
                test_files.append(
                    TestFile(
                        test_file_id=make_test_file_id(
                            request.repository_id, request.revision, path
                        ),
                        repository_id=request.repository_id,
                        revision=request.revision,
                        path=path,
                        discovery_status=TestFileDiscoveryStatus.UNAVAILABLE,
                        framework=TestFramework.UNKNOWN,
                        provenance=TestDiscoveryProvenance.REPOSITORY_SNAPSHOT,
                        limitations=["Path absent from snapshot result"],
                        explanation="Candidate path missing from snapshot",
                    )
                )
                continue

            parsed = parse_snapshot_file(
                file_snap, max_source_bytes=self._max_source_bytes
            )
            if isinstance(parsed, ParseSkip):
                status, bucket = _skip_to_file_status(parsed.error.category)
                if bucket == "missing":
                    unavailable_paths.append(path)
                elif bucket == "parse_failed":
                    parse_failed_paths.append(path)
                else:
                    unsupported_paths.append(path)
                if status == TestFileDiscoveryStatus.PARTIALLY_DISCOVERED:
                    partial_files += 1
                test_files.append(
                    TestFile(
                        test_file_id=make_test_file_id(
                            request.repository_id, request.revision, path
                        ),
                        repository_id=request.repository_id,
                        revision=request.revision,
                        path=path,
                        discovery_status=status,
                        framework=TestFramework.UNKNOWN,
                        provenance=TestDiscoveryProvenance.REPOSITORY_SNAPSHOT,
                        limitations=[
                            parsed.error.message,
                            f"category={parsed.error.category.value}",
                            "Skipped content is not parsed as valid Python test source",
                        ],
                        explanation=(
                            f"Candidate not parsed: {parsed.error.category.value}"
                        ),
                    )
                )
                continue

            result = self._engine.discover_parsed_file(
                repository_id=request.repository_id,
                revision=request.revision,
                path=path,
                parsed=parsed,
            )
            discovered_files += 1
            test_files.append(result.test_file)
            test_cases.extend(result.test_cases)

        fingerprint = "|".join(
            sorted(f"{tf.path}:{tf.discovery_status.value}" for tf in test_files)
        )
        coverage = TestDiscoveryCoverage(
            eligible_paths_considered=eligible_considered,
            test_files_discovered=discovered_files,
            test_cases_discovered=len(test_cases),
            unsupported_files=len(unsupported_paths),
            unavailable_files=len(unavailable_paths),
            parse_failures=len(parse_failed_paths),
            partially_discovered_files=partial_files,
            limitations=[
                "Discovery coverage counts inventory outcomes only — "
                "not executed code coverage"
            ],
            explanation=(
                f"Considered {len(candidates)} candidate(s); "
                f"discovered_files={discovered_files}, cases={len(test_cases)}, "
                f"parse_failures={len(parse_failed_paths)}"
            ),
        )

        has_problems = bool(
            unsupported_paths or unavailable_paths or parse_failed_paths or partial_files
        )
        if not test_cases and has_problems:
            status = TestDiscoveryStatus.PARTIAL
            explanation = (
                "No tests extracted; one or more candidate files were "
                "unavailable, unsupported, or failed to parse"
            )
            limitations.append(
                "Parse/availability failures are not classified as empty discovery"
            )
        elif not test_cases:
            status = TestDiscoveryStatus.EMPTY
            explanation = (
                "Discovery completed successfully; no identifiable tests found"
            )
            # EMPTY schema invariant: no test children.
            test_files = []
        elif has_problems:
            status = TestDiscoveryStatus.PARTIAL
            explanation = (
                f"Partial discovery: {len(test_cases)} test case(s) from "
                f"{discovered_files} file(s); some candidates incomplete"
            )
        else:
            status = TestDiscoveryStatus.COMPLETE
            explanation = (
                f"Discovery complete: {len(test_cases)} test case(s) in "
                f"{discovered_files} file(s)"
            )

        return TestDiscoveryResult(
            discovery_id=discovery_id(
                request.repository_id, request.revision, fingerprint
            ),
            repository_id=request.repository_id,
            revision=request.revision,
            status=status,
            analyzed_at=analyzed_at,
            test_files=sorted(test_files, key=lambda item: item.path),
            test_cases=sorted(
                test_cases, key=lambda item: (item.file_path, item.qualname or item.name)
            ),
            coverage=coverage,
            unsupported_paths=sorted(unsupported_paths),
            unavailable_paths=sorted(unavailable_paths),
            parse_failed_paths=sorted(parse_failed_paths),
            provenance=[
                TestDiscoveryProvenance.PATH_INVENTORY,
                TestDiscoveryProvenance.REPOSITORY_SNAPSHOT,
                TestDiscoveryProvenance.AST_PARSE,
            ],
            limitations=list(dict.fromkeys(limitations)),
            explanation=explanation,
        )

    @staticmethod
    def _failed(
        request: TestDiscoveryRequest,
        analyzed_at: datetime,
        *,
        explanation: str,
        limitations: list[str],
    ) -> TestDiscoveryResult:
        return TestDiscoveryResult(
            discovery_id=discovery_id(
                request.repository_id, request.revision, "failed"
            ),
            repository_id=request.repository_id,
            revision=request.revision,
            status=TestDiscoveryStatus.FAILED,
            analyzed_at=analyzed_at,
            coverage=TestDiscoveryCoverage(
                explanation="Discovery failed before candidate processing",
            ),
            limitations=limitations,
            explanation=explanation,
        )
