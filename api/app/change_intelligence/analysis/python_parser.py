"""Safe, non-executing Python AST parsing for CI extraction."""

from __future__ import annotations

import ast
from dataclasses import dataclass

from app.change_intelligence.schemas.dependency_extraction import (
    ExtractionFileError,
    ExtractionFileErrorCategory,
)
from app.change_intelligence.schemas.repository_snapshot import (
    RepositoryFileSnapshot,
    SnapshotFileAvailability,
)

# Conservative defaults — documented in Phase 5.3.1–5.3.3 docs.
DEFAULT_MAX_SOURCE_BYTES = 1_048_576  # 1 MiB
DEFAULT_MAX_FILES_PER_EXTRACTION = 500


@dataclass(frozen=True, slots=True)
class ParsedPythonFile:
    path: str
    revision: str
    tree: ast.AST
    source: str


@dataclass(frozen=True, slots=True)
class ParseSkip:
    path: str
    error: ExtractionFileError


def is_python_path(path: str) -> bool:
    return path.replace("\\", "/").endswith(".py")


# Dependency manifests and common config/metadata — not Python AST sources.
# Used for external-package classification; must not create false coverage gaps.
_METADATA_BASENAMES = frozenset(
    {
        "requirements.txt",
        "requirements.in",
        "constraints.txt",
        "pipfile",
        "pipfile.lock",
        "pyproject.toml",
        "setup.cfg",
        "setup.py",
        "poetry.lock",
        "package.json",
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "tsconfig.json",
        "jsconfig.json",
        "go.mod",
        "go.sum",
        "cargo.toml",
        "cargo.lock",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
        "settings.gradle",
        "gemfile",
        "gemfile.lock",
        "composer.json",
        "dockerfile",
        "docker-compose.yml",
        "docker-compose.yaml",
        "compose.yml",
        "compose.yaml",
        "makefile",
        "cmakelists.txt",
        "readme",
        "readme.md",
        "license",
        "license.md",
        ".gitignore",
        ".dockerignore",
        ".editorconfig",
        "tox.ini",
        "pytest.ini",
        "mypy.ini",
        ".flake8",
        "ruff.toml",
    }
)
def is_metadata_or_manifest_path(path: str) -> bool:
    """True for dependency manifests and recognized config/metadata files."""
    normalized = path.replace("\\", "/").strip()
    basename = normalized.rsplit("/", 1)[-1].lower()
    if basename in _METADATA_BASENAMES:
        return True
    # Nested requirement files: requirements-dev.txt, requirements/base.txt
    if basename.startswith("requirements") and basename.endswith(".txt"):
        return True
    if basename.startswith(".") and any(
        basename.endswith(suffix) for suffix in (".yml", ".yaml", ".toml", ".cfg", ".ini")
    ):
        return True
    # Keep genuine unsupported source languages (e.g. .js/.ts/.java) out of metadata.
    if is_python_path(normalized):
        return False
    if any(
        basename.endswith(suffix)
        for suffix in (
            ".js",
            ".jsx",
            ".ts",
            ".tsx",
            ".java",
            ".go",
            ".rs",
            ".rb",
            ".php",
            ".c",
            ".cc",
            ".cpp",
            ".h",
            ".hpp",
        )
    ):
        return False
    if basename.startswith("dockerfile"):
        return True
    return False


def evaluate_file_eligibility(
    snapshot: RepositoryFileSnapshot,
    *,
    max_source_bytes: int = DEFAULT_MAX_SOURCE_BYTES,
) -> ExtractionFileError | None:
    """Return a skip/error record when the file must not be parsed."""
    path = snapshot.path
    revision = snapshot.revision

    # Availability statuses take precedence over extension checks so binary /
    # unsupported non-.py paths are classified accurately in coverage.
    if snapshot.availability == SnapshotFileAvailability.MISSING:
        return ExtractionFileError(
            path=path,
            category=ExtractionFileErrorCategory.SKIPPED_MISSING,
            message=snapshot.message or "File content is missing",
            revision=revision,
        )
    if snapshot.availability == SnapshotFileAvailability.BINARY:
        return ExtractionFileError(
            path=path,
            category=ExtractionFileErrorCategory.SKIPPED_BINARY,
            message=snapshot.message or "Binary file skipped",
            revision=revision,
        )
    if snapshot.availability == SnapshotFileAvailability.UNSUPPORTED:
        return ExtractionFileError(
            path=path,
            category=ExtractionFileErrorCategory.SKIPPED_UNSUPPORTED,
            message=snapshot.message or "Unsupported language/format",
            revision=revision,
        )
    if (
        snapshot.availability == SnapshotFileAvailability.TRUNCATED
        or snapshot.content_truncated
    ):
        return ExtractionFileError(
            path=path,
            category=ExtractionFileErrorCategory.SKIPPED_TRUNCATED,
            message=(
                snapshot.message
                or "Truncated content is not parsed as a complete AST"
            ),
            revision=revision,
        )
    if not is_python_path(path):
        if is_metadata_or_manifest_path(path):
            return ExtractionFileError(
                path=path,
                category=ExtractionFileErrorCategory.SKIPPED_METADATA,
                message=(
                    "Dependency manifest or configuration/metadata file — "
                    "not a Python AST source file"
                ),
                revision=revision,
            )
        return ExtractionFileError(
            path=path,
            category=ExtractionFileErrorCategory.SKIPPED_NON_PYTHON,
            message="Not a Python source file",
            revision=revision,
        )
    if snapshot.availability != SnapshotFileAvailability.AVAILABLE:
        return ExtractionFileError(
            path=path,
            category=ExtractionFileErrorCategory.SKIPPED_UNSUPPORTED,
            message=f"Unsupported availability: {snapshot.availability}",
            revision=revision,
        )
    if snapshot.content is None:
        return ExtractionFileError(
            path=path,
            category=ExtractionFileErrorCategory.SKIPPED_MISSING,
            message="Available file is missing content",
            revision=revision,
        )

    size = snapshot.byte_size
    if size is None:
        size = len(snapshot.content.encode())
    if size > max_source_bytes:
        return ExtractionFileError(
            path=path,
            category=ExtractionFileErrorCategory.SIZE_LIMIT,
            message=(
                f"Source size {size} bytes exceeds limit of {max_source_bytes} bytes"
            ),
            revision=revision,
        )
    return None


def parse_python_source(
    *,
    path: str,
    revision: str,
    source: str,
) -> ParsedPythonFile | ExtractionFileError:
    """Parse source with stdlib ast. Never executes code."""
    if source == "":
        # Empty module is valid Python — return empty Module.
        tree = ast.parse(
            source, filename=path, mode="exec", type_comments=True
        )
        return ParsedPythonFile(path=path, revision=revision, tree=tree, source=source)

    try:
        tree = ast.parse(source, filename=path, mode="exec", type_comments=True)
    except SyntaxError as exc:
        return ExtractionFileError(
            path=path,
            category=ExtractionFileErrorCategory.SYNTAX_ERROR,
            message=exc.msg or "SyntaxError",
            line=exc.lineno if exc.lineno and exc.lineno > 0 else None,
            offset=exc.offset if exc.offset is not None and exc.offset >= 0 else None,
            revision=revision,
        )
    except UnicodeError as exc:
        return ExtractionFileError(
            path=path,
            category=ExtractionFileErrorCategory.UNICODE_ERROR,
            message=str(exc) or "UnicodeError",
            revision=revision,
        )
    except ValueError as exc:
        return ExtractionFileError(
            path=path,
            category=ExtractionFileErrorCategory.VALUE_ERROR,
            message=str(exc) or "ValueError",
            revision=revision,
        )
    except RecursionError:
        return ExtractionFileError(
            path=path,
            category=ExtractionFileErrorCategory.RECURSION_ERROR,
            message="AST recursion limit exceeded while parsing",
            revision=revision,
        )
    except Exception as exc:  # pragma: no cover - defensive
        return ExtractionFileError(
            path=path,
            category=ExtractionFileErrorCategory.PARSE_FAILED,
            message=f"Parse failed: {exc.__class__.__name__}",
            revision=revision,
        )

    return ParsedPythonFile(path=path, revision=revision, tree=tree, source=source)


def parse_snapshot_file(
    snapshot: RepositoryFileSnapshot,
    *,
    max_source_bytes: int = DEFAULT_MAX_SOURCE_BYTES,
) -> ParsedPythonFile | ParseSkip:
    skip = evaluate_file_eligibility(snapshot, max_source_bytes=max_source_bytes)
    if skip is not None:
        return ParseSkip(path=snapshot.path, error=skip)
    assert snapshot.content is not None
    result = parse_python_source(
        path=snapshot.path,
        revision=snapshot.revision,
        source=snapshot.content,
    )
    if isinstance(result, ExtractionFileError):
        return ParseSkip(path=snapshot.path, error=result)
    return result
