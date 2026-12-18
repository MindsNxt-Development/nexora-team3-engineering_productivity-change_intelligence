"""Phase 8.2 Phase-1 — repository intelligence from path inventories.

Detects languages, frameworks/build systems, file roles, directory overview and
analysis capability per language. Does not classify requirement fulfilment and
does not encode business-domain feature knowledge.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import PurePosixPath

from app.change_intelligence.schemas.repository_intelligence import (
    DetectedFramework,
    DetectedLanguage,
    DirectoryOverview,
    FileRoleBucket,
    LanguageAnalysisCapability,
    RepositoryFileRole,
    RepositoryIntelligence,
)
from app.change_intelligence.schemas.repository_snapshot import InventoryCompleteness

# Languages with full Python AST + symbol/import/reference extraction today.
_FULL_AST_LANGUAGES = frozenset({"python"})

# Reserved for future partial structural extractors (none shipped in Phase 1).
_SYMBOLS_AND_IMPORTS_LANGUAGES: frozenset[str] = frozenset()

# Textual languages Nexora can include in diffs / snapshot excerpts for LLM
# semantic analysis without claiming structural AST coverage.
_DIFF_TEXT_ONLY_LANGUAGES = frozenset(
    {
        "javascript",
        "typescript",
        "tsx",
        "jsx",
        "go",
        "java",
        "kotlin",
        "ruby",
        "rust",
        "c",
        "cpp",
        "csharp",
        "swift",
        "php",
        "scala",
        "shell",
        "sql",
        "html",
        "css",
        "vue",
        "svelte",
    }
)

_EXTENSION_LANGUAGE: dict[str, str] = {
    ".py": "python",
    ".pyi": "python",
    ".pyw": "python",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "jsx",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".go": "go",
    ".java": "java",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".rb": "ruby",
    ".rs": "rust",
    ".c": "c",
    ".h": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".cs": "csharp",
    ".swift": "swift",
    ".php": "php",
    ".scala": "scala",
    ".sh": "shell",
    ".bash": "shell",
    ".zsh": "shell",
    ".sql": "sql",
    ".html": "html",
    ".htm": "html",
    ".css": "css",
    ".scss": "css",
    ".sass": "css",
    ".vue": "vue",
    ".svelte": "svelte",
    ".r": "r",
    ".R": "r",
    ".dart": "dart",
    ".lua": "lua",
    ".pl": "perl",
    ".pm": "perl",
    ".ex": "elixir",
    ".exs": "elixir",
    ".erl": "erlang",
    ".hs": "haskell",
    ".clj": "clojure",
    ".cljs": "clojure",
}

# Path-basename / relative path markers for frameworks and build systems.
# Evidence is path presence only — not package dependency graphs.
_FRAMEWORK_MARKERS: tuple[tuple[str, str, str], ...] = (
    ("pyproject.toml", "python-packaging", "Python packaging (pyproject)"),
    ("requirements.txt", "python-packaging", "pip requirements"),
    ("requirements.in", "python-packaging", "pip-tools requirements"),
    ("Pipfile", "python-packaging", "Pipenv"),
    ("Pipfile.lock", "python-packaging", "Pipenv lock"),
    ("setup.py", "python-packaging", "setuptools setup.py"),
    ("setup.cfg", "python-packaging", "setuptools setup.cfg"),
    ("poetry.lock", "python-packaging", "Poetry"),
    ("package.json", "javascript-packaging", "Node.js package manifest"),
    ("package-lock.json", "javascript-packaging", "npm lockfile"),
    ("yarn.lock", "javascript-packaging", "Yarn lockfile"),
    ("pnpm-lock.yaml", "javascript-packaging", "pnpm lockfile"),
    ("tsconfig.json", "typescript", "TypeScript compiler config"),
    ("jsconfig.json", "javascript", "JavaScript project config"),
    ("go.mod", "go-modules", "Go modules"),
    ("go.sum", "go-modules", "Go module checksums"),
    ("Cargo.toml", "rust-packaging", "Cargo / Rust"),
    ("Cargo.lock", "rust-packaging", "Cargo lockfile"),
    ("pom.xml", "java-build", "Maven"),
    ("build.gradle", "java-build", "Gradle"),
    ("build.gradle.kts", "java-build", "Gradle Kotlin DSL"),
    ("settings.gradle", "java-build", "Gradle settings"),
    ("Gemfile", "ruby-packaging", "Bundler / Ruby"),
    ("Gemfile.lock", "ruby-packaging", "Bundler lockfile"),
    ("composer.json", "php-packaging", "Composer / PHP"),
    ("Dockerfile", "container", "Docker"),
    ("docker-compose.yml", "container", "Docker Compose"),
    ("docker-compose.yaml", "container", "Docker Compose"),
    ("compose.yml", "container", "Docker Compose"),
    ("compose.yaml", "container", "Docker Compose"),
    ("Makefile", "build", "Make"),
    ("CMakeLists.txt", "build", "CMake"),
    ("meson.build", "build", "Meson"),
    ("BUILD", "build", "Bazel / Buck BUILD"),
    ("BUILD.bazel", "build", "Bazel"),
    ("WORKSPACE", "build", "Bazel WORKSPACE"),
    (".tf", "infrastructure", "Terraform"),  # suffix handled separately
)

_INFRA_DIR_MARKERS = (
    ".github/workflows/",
    ".circleci/",
    ".gitlab-ci",
    "deploy/",
    "deployment/",
    "infra/",
    "infrastructure/",
    "k8s/",
    "kubernetes/",
    "helm/",
    "terraform/",
    "charts/",
)

_CONFIG_NAMES = frozenset(
    {
        ".editorconfig",
        ".gitignore",
        ".gitattributes",
        ".nvmrc",
        ".node-version",
        ".python-version",
        ".env.example",
        ".env.sample",
        "tox.ini",
        "pytest.ini",
        "setup.cfg",
        "pyproject.toml",
        "tsconfig.json",
        "jsconfig.json",
        "babel.config.js",
        "babel.config.json",
        "webpack.config.js",
        "vite.config.js",
        "vite.config.ts",
        "rollup.config.js",
        "eslint.config.js",
        ".eslintrc",
        ".eslintrc.js",
        ".eslintrc.cjs",
        ".eslintrc.json",
        ".prettierrc",
        ".prettierrc.js",
        ".prettierrc.json",
        "prettier.config.js",
        "jest.config.js",
        "jest.config.ts",
        "vitest.config.ts",
        "vitest.config.js",
        "cargo.toml",
        "go.mod",
        "package.json",
        "composer.json",
        "gemfile",
        "dockerfile",
        "docker-compose.yml",
        "docker-compose.yaml",
        "compose.yml",
        "compose.yaml",
        "makefile",
        "cmakelists.txt",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
    }
)

_CONFIG_EXTENSIONS = frozenset(
    {
        ".yml",
        ".yaml",
        ".toml",
        ".ini",
        ".cfg",
        ".conf",
        ".json",
        ".xml",
        ".properties",
        ".env",
    }
)

_DOC_EXTENSIONS = frozenset({".md", ".mdx", ".rst", ".txt", ".adoc"})
_DOC_DIR_MARKERS = ("docs/", "doc/", "documentation/", "website/")

_BINARY_EXTENSIONS = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".pdf",
        ".zip",
        ".gz",
        ".tar",
        ".tgz",
        ".bz2",
        ".7z",
        ".rar",
        ".woff",
        ".woff2",
        ".ttf",
        ".eot",
        ".mp3",
        ".mp4",
        ".mov",
        ".avi",
        ".wasm",
        ".so",
        ".dylib",
        ".dll",
        ".exe",
        ".bin",
        ".class",
        ".jar",
        ".pyc",
        ".pyo",
        ".o",
        ".a",
        ".obj",
    }
)

_EXAMPLE_LIMIT = 5
_DIRECTORY_LIMIT = 40


def language_capability(language: str) -> LanguageAnalysisCapability:
    """Return the analysis capability for a normalized language id."""
    key = language.strip().lower()
    if key in _FULL_AST_LANGUAGES:
        return LanguageAnalysisCapability.FULL_AST
    if key in _SYMBOLS_AND_IMPORTS_LANGUAGES:
        return LanguageAnalysisCapability.SYMBOLS_AND_IMPORTS
    if key in _DIFF_TEXT_ONLY_LANGUAGES:
        return LanguageAnalysisCapability.DIFF_TEXT_ONLY
    return LanguageAnalysisCapability.UNSUPPORTED


def classify_file_role(path: str) -> RepositoryFileRole:
    """Classify a repository-relative path into a coarse file role."""
    normalized = _normalize(path)
    name = PurePosixPath(normalized).name
    lowered_name = name.lower()
    ext = PurePosixPath(normalized).suffix.lower()

    if _is_test_path(normalized):
        return RepositoryFileRole.TEST
    if _is_infrastructure_path(normalized, lowered_name, ext):
        return RepositoryFileRole.INFRASTRUCTURE
    if _is_documentation_path(normalized, ext):
        return RepositoryFileRole.DOCUMENTATION
    if _is_configuration_path(normalized, lowered_name, ext):
        return RepositoryFileRole.CONFIGURATION
    if ext in _EXTENSION_LANGUAGE or ext in {".py", ".ts", ".go", ".java", ".rb", ".rs"}:
        return RepositoryFileRole.SOURCE
    if ext in _BINARY_EXTENSIONS:
        return RepositoryFileRole.OTHER
    if ext in _CONFIG_EXTENSIONS:
        return RepositoryFileRole.CONFIGURATION
    if ext in _DOC_EXTENSIONS:
        return RepositoryFileRole.DOCUMENTATION
    return RepositoryFileRole.OTHER


def detect_language_for_path(path: str) -> str | None:
    """Return a language id for a source-like path, or None."""
    ext = PurePosixPath(_normalize(path)).suffix
    # Preserve case for .R vs .r mapping via exact then lower.
    if ext in _EXTENSION_LANGUAGE:
        return _EXTENSION_LANGUAGE[ext]
    lowered = ext.lower()
    return _EXTENSION_LANGUAGE.get(lowered)


def build_repository_intelligence(
    paths: list[str] | None,
    *,
    repository_id: str | None = None,
    revision: str | None = None,
    inventory_completeness: InventoryCompleteness | str | None = None,
    inventory_limitations: list[str] | None = None,
) -> RepositoryIntelligence:
    """Build repository intelligence from a path inventory.

    Path-only: does not open file contents. Incomplete inventories are labelled
    honestly via ``inventory_completeness`` and limitations.
    """
    normalized_paths = [_normalize(path) for path in (paths or []) if path and path.strip()]
    normalized_paths = list(dict.fromkeys(normalized_paths))

    completeness = _coerce_completeness(inventory_completeness, bool(normalized_paths))
    limitations = list(inventory_limitations or [])
    if not normalized_paths:
        limitations.append(
            "Repository intelligence has no path inventory; language and framework "
            "detection could not run."
        )
        return RepositoryIntelligence(
            repository_id=repository_id,
            revision=revision,
            inventory_path_count=0,
            inventory_completeness=completeness,
            limitations=list(dict.fromkeys(limitations)),
            explanation="No repository paths were available for intelligence analysis.",
        )
    if completeness == InventoryCompleteness.PARTIAL:
        limitations.append(
            "Path inventory is partial; detected languages and frameworks may be incomplete."
        )
    elif completeness == InventoryCompleteness.UNAVAILABLE:
        limitations.append(
            "Path inventory is unavailable; repository intelligence is not authoritative."
        )

    language_paths: dict[str, list[str]] = defaultdict(list)
    language_exts: dict[str, set[str]] = defaultdict(set)
    role_paths: dict[RepositoryFileRole, list[str]] = defaultdict(list)
    dir_files: dict[str, list[str]] = defaultdict(list)
    unsupported_files = 0

    for path in normalized_paths:
        role = classify_file_role(path)
        role_paths[role].append(path)
        top = _top_directory(path)
        dir_files[top].append(path)

        language = detect_language_for_path(path)
        if language is None:
            ext = PurePosixPath(path).suffix.lower()
            if ext in _BINARY_EXTENSIONS or role == RepositoryFileRole.OTHER:
                unsupported_files += 1
            continue
        language_paths[language].append(path)
        ext = PurePosixPath(path).suffix.lower() or "(none)"
        language_exts[language].add(ext)

    languages: list[DetectedLanguage] = []
    capability_summary: dict[str, str] = {}
    structurally: list[str] = []
    diff_only: list[str] = []
    unsupported_langs: list[str] = []

    for language in sorted(language_paths):
        capability = language_capability(language)
        capability_summary[language] = capability.value
        notes = _capability_notes(language, capability)
        if capability == LanguageAnalysisCapability.FULL_AST:
            structurally.append(language)
        elif capability == LanguageAnalysisCapability.SYMBOLS_AND_IMPORTS:
            structurally.append(language)
        elif capability == LanguageAnalysisCapability.DIFF_TEXT_ONLY:
            diff_only.append(language)
        else:
            unsupported_langs.append(language)
            unsupported_files += len(language_paths[language])
        languages.append(
            DetectedLanguage(
                language=language,
                file_count=len(language_paths[language]),
                extensions=sorted(language_exts[language]),
                capability=capability,
                example_paths=language_paths[language][:_EXAMPLE_LIMIT],
                notes=notes,
            )
        )

    frameworks = _detect_frameworks(normalized_paths)
    if not frameworks:
        limitations.append(
            "No recognised build or framework manifests were present in the path inventory."
        )

    file_roles = [
        FileRoleBucket(
            role=role,
            file_count=len(role_paths[role]),
            example_paths=role_paths[role][:_EXAMPLE_LIMIT],
        )
        for role in RepositoryFileRole
        if role_paths.get(role)
    ]

    directories: list[DirectoryOverview] = []
    for directory, files in sorted(dir_files.items(), key=lambda item: (-len(item[1]), item[0])):
        if len(directories) >= _DIRECTORY_LIMIT:
            break
        role_counts: Counter[str] = Counter()
        lang_counts: Counter[str] = Counter()
        for path in files:
            role_counts[classify_file_role(path).value] += 1
            language = detect_language_for_path(path)
            if language:
                lang_counts[language] += 1
        directories.append(
            DirectoryOverview(
                path=directory,
                file_count=len(files),
                role_counts=dict(role_counts),
                language_counts=dict(lang_counts),
            )
        )

    if diff_only:
        limitations.append(
            "Languages with diff_text_only capability contribute textual evidence only; "
            "they are not structurally analysed via AST or import graphs: "
            + ", ".join(diff_only)
            + "."
        )
    if unsupported_langs:
        limitations.append(
            "Languages marked unsupported have no structural or committed textual "
            "analysis pipeline: " + ", ".join(unsupported_langs) + "."
        )
    if structurally:
        limitations.append(
            "Structural AST / symbol / import analysis is currently available for: "
            + ", ".join(structurally)
            + "."
        )
    else:
        limitations.append(
            "No languages with full_ast or symbols_and_imports capability were detected; "
            "structural extraction will not cover this repository."
        )

    explanation = _explanation(
        languages=languages,
        frameworks=frameworks,
        completeness=completeness,
        path_count=len(normalized_paths),
    )

    return RepositoryIntelligence(
        repository_id=repository_id,
        revision=revision,
        inventory_path_count=len(normalized_paths),
        inventory_completeness=completeness,
        languages=languages,
        frameworks=frameworks,
        file_roles=file_roles,
        directories=directories,
        capability_summary=capability_summary,
        structurally_analyzed_languages=structurally,
        diff_text_only_languages=diff_only,
        unsupported_languages=unsupported_langs,
        unsupported_file_count=unsupported_files,
        limitations=list(dict.fromkeys(limitations)),
        explanation=explanation,
    )


def _capability_notes(language: str, capability: LanguageAnalysisCapability) -> list[str]:
    if capability == LanguageAnalysisCapability.FULL_AST:
        return [
            f"{language}: full AST parsing, symbols, imports and conservative call references."
        ]
    if capability == LanguageAnalysisCapability.SYMBOLS_AND_IMPORTS:
        return [f"{language}: symbols and imports only (no full AST semantic pipeline)."]
    if capability == LanguageAnalysisCapability.DIFF_TEXT_ONLY:
        return [
            f"{language}: changed-file / snapshot text only; not included in AST extraction."
        ]
    return [f"{language}: no structural analysis capability is configured."]


def _detect_frameworks(paths: list[str]) -> list[DetectedFramework]:
    by_name: dict[str, DetectedFramework] = {}
    path_set = set(paths)
    basenames = {PurePosixPath(path).name: path for path in paths}
    lower_basenames = {PurePosixPath(path).name.lower(): path for path in paths}

    for marker, category, label in _FRAMEWORK_MARKERS:
        if marker.startswith("."):
            # Extension marker (e.g. .tf) — match suffixes.
            evidence = [path for path in paths if path.lower().endswith(marker)]
            if not evidence:
                continue
            key = label
            by_name[key] = DetectedFramework(
                name=label,
                category=category,
                evidence_paths=evidence[:_EXAMPLE_LIMIT],
            )
            continue
        path = basenames.get(marker) or lower_basenames.get(marker.lower())
        if path is None and marker in path_set:
            path = marker
        # Also allow nested manifests (e.g. apps/web/package.json).
        if path is None:
            nested = [
                item
                for item in paths
                if PurePosixPath(item).name == marker
                or PurePosixPath(item).name.lower() == marker.lower()
            ]
            if nested:
                path = nested[0]
                evidence = nested[:_EXAMPLE_LIMIT]
            else:
                continue
        else:
            evidence = [
                item
                for item in paths
                if PurePosixPath(item).name == marker
                or PurePosixPath(item).name.lower() == marker.lower()
            ][:_EXAMPLE_LIMIT] or [path]
        by_name[label] = DetectedFramework(
            name=label,
            category=category,
            evidence_paths=evidence,
        )

    # CI / workflow directories.
    workflow_paths = [
        path
        for path in paths
        if path.startswith(".github/workflows/")
        or "/.github/workflows/" in f"/{path}"
    ]
    if workflow_paths:
        by_name["GitHub Actions"] = DetectedFramework(
            name="GitHub Actions",
            category="ci",
            evidence_paths=workflow_paths[:_EXAMPLE_LIMIT],
        )

    return [by_name[key] for key in sorted(by_name)]


def _is_test_path(path: str) -> bool:
    lowered = path.lower()
    name = PurePosixPath(lowered).name
    if (
        "/tests/" in f"/{lowered}"
        or "/test/" in f"/{lowered}"
        or "/__tests__/" in f"/{lowered}"
        or lowered.startswith("tests/")
        or lowered.startswith("test/")
    ):
        return True
    if name.startswith("test_") and name.endswith(".py"):
        return True
    if name.endswith(("_test.py", ".test.ts", ".test.tsx", ".test.js", ".spec.ts", ".spec.tsx", ".spec.js")):
        return True
    return False


def _is_infrastructure_path(path: str, lowered_name: str, ext: str) -> bool:
    lowered = path.lower()
    if any(marker in lowered for marker in _INFRA_DIR_MARKERS):
        return True
    if lowered_name in {
        "dockerfile",
        "docker-compose.yml",
        "docker-compose.yaml",
        "compose.yml",
        "compose.yaml",
        "makefile",
        "procfile",
        "vagrantfile",
    }:
        return True
    if ext in {".tf", ".tfvars"}:
        return True
    if lowered.startswith(".github/workflows/") or "/.github/workflows/" in f"/{lowered}":
        return True
    return False


def _is_documentation_path(path: str, ext: str) -> bool:
    lowered = path.lower()
    if any(marker in lowered for marker in _DOC_DIR_MARKERS):
        return True
    name = PurePosixPath(lowered).name
    if name in {"readme.md", "readme.rst", "readme.txt", "changelog.md", "contributing.md", "license", "license.md"}:
        return True
    if ext in _DOC_EXTENSIONS and not _is_test_path(path):
        # Treat root/docs markdown as documentation; config JSON is not.
        return True
    return False


def _is_configuration_path(path: str, lowered_name: str, ext: str) -> bool:
    if _is_infrastructure_path(path, lowered_name, ext):
        return False
    if lowered_name in _CONFIG_NAMES or lowered_name.lower() in _CONFIG_NAMES:
        return True
    if lowered_name.startswith(".env"):
        return True
    if lowered_name.endswith((".config.js", ".config.ts", ".config.cjs", ".config.mjs")):
        return True
    if path.lower().startswith("config/") or "/config/" in f"/{path.lower()}":
        return True
    if ext in {".yml", ".yaml", ".toml", ".ini", ".cfg", ".conf", ".env"}:
        return True
    if ext in _CONFIG_EXTENSIONS and detect_language_for_path(path) is None:
        return True
    return False


def _top_directory(path: str) -> str:
    parts = PurePosixPath(path).parts
    if len(parts) == 1:
        return "."
    return parts[0]


def _normalize(path: str) -> str:
    # Do not strip leading '.' — that would corrupt paths like ".github/...".
    text = path.replace("\\", "/").strip()
    while text.startswith("./"):
        text = text[2:]
    return text


def _coerce_completeness(
    value: InventoryCompleteness | str | None,
    has_paths: bool,
) -> InventoryCompleteness:
    if isinstance(value, InventoryCompleteness):
        return value
    if isinstance(value, str):
        try:
            return InventoryCompleteness(value)
        except ValueError:
            pass
    if not has_paths:
        return InventoryCompleteness.UNAVAILABLE
    return InventoryCompleteness.PARTIAL


def _explanation(
    *,
    languages: list[DetectedLanguage],
    frameworks: list[DetectedFramework],
    completeness: InventoryCompleteness,
    path_count: int,
) -> str:
    lang_bits = [
        f"{item.language} ({item.file_count}, {item.capability.value})"
        for item in languages
    ]
    framework_bits = [item.name for item in frameworks]
    parts = [
        f"Inspected {path_count} path(s) ({completeness.value} inventory).",
    ]
    if lang_bits:
        parts.append("Languages: " + ", ".join(lang_bits) + ".")
    else:
        parts.append("No programming-language source files were detected.")
    if framework_bits:
        parts.append("Frameworks/build systems: " + ", ".join(framework_bits) + ".")
    return " ".join(parts)
