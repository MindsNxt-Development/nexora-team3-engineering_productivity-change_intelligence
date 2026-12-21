"""Deterministic import resolution against a repository module index.

Does not execute imports. An import is internal only when it resolves to a
file or package inside the repository. Standard-library modules, declared
dependencies, and (when the full repository tree is known) names that map to
no repository path are external.
"""

from __future__ import annotations

import configparser
import re
import sys
import tomllib
from dataclasses import dataclass

from app.change_intelligence.analysis.module_index import ModuleIndex
from app.change_intelligence.schemas.dependency_extraction import ModuleKind
from app.change_intelligence.schemas.impact import (
    CodeSymbol,
    ImportClassification,
    ImportDeclarationKind,
    ImportDependency,
    ImportedSymbolResolution,
    ImportedSymbolResolutionStatus,
    ImportResolutionStatus,
)

_REQUIREMENTS_NAME = re.compile(
    r"^\s*([A-Za-z0-9][A-Za-z0-9._\-]*)",
)


@dataclass(frozen=True, slots=True)
class ExternalPackageCatalog:
    """Explicit evidence of third-party packages (never inferred from absence)."""

    packages: frozenset[str]
    sources: tuple[str, ...] = ()


def parse_requirements_txt(content: str) -> frozenset[str]:
    """Extract distribution/import-style top-level names from requirements text."""
    names: set[str] = set()
    for raw in content.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("-"):
            continue
        # Strip environment markers / extras roughly: pkg[extra]==1.0 ; python_version
        line = line.split(";", 1)[0].strip()
        line = line.split("[", 1)[0].strip()
        match = _REQUIREMENTS_NAME.match(line)
        if not match:
            continue
        dist = match.group(1)
        # Normalize distribution name to a likely import top-level (best-effort).
        top = dist.replace("-", "_").split(".", 1)[0]
        names.add(top.lower())
        names.add(dist.lower())
    return frozenset(names)


def _requirement_names(specs: list[str]) -> frozenset[str]:
    return parse_requirements_txt("\n".join(str(spec) for spec in specs))


def parse_pyproject_toml(content: str) -> frozenset[str]:
    """Declared dependencies from PEP 621, dependency groups, and Poetry tables."""
    try:
        data = tomllib.loads(content)
    except (tomllib.TOMLDecodeError, TypeError, ValueError):
        return frozenset()
    specs: list[str] = []
    project = data.get("project") or {}
    specs.extend(project.get("dependencies") or [])
    for group in (project.get("optional-dependencies") or {}).values():
        specs.extend(group or [])
    for group in (data.get("dependency-groups") or {}).values():
        specs.extend(item for item in group or [] if isinstance(item, str))
    poetry = (data.get("tool") or {}).get("poetry") or {}
    tables = [poetry.get("dependencies") or {}, poetry.get("dev-dependencies") or {}]
    tables.extend(
        (group or {}).get("dependencies") or {}
        for group in (poetry.get("group") or {}).values()
    )
    for table in tables:
        specs.extend(name for name in table if name.lower() != "python")
    return _requirement_names(specs)


def parse_setup_cfg(content: str) -> frozenset[str]:
    """install_requires / tests_require / extras_require from setup.cfg."""
    parser = configparser.ConfigParser()
    try:
        parser.read_string(content)
    except configparser.Error:
        return frozenset()
    specs: list[str] = []
    if parser.has_section("options"):
        for key in ("install_requires", "tests_require", "setup_requires"):
            specs.extend(parser.get("options", key, fallback="").splitlines())
    if parser.has_section("options.extras_require"):
        for _, value in parser.items("options.extras_require"):
            specs.extend(value.splitlines())
    return _requirement_names(specs)


def is_dependency_manifest(path: str) -> bool:
    name = path.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name in {"pyproject.toml", "setup.cfg"} or (
        name.startswith("requirements") and name.endswith(".txt")
    )


def parse_dependency_manifest(path: str, content: str) -> frozenset[str]:
    name = path.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if name == "pyproject.toml":
        return parse_pyproject_toml(content)
    if name == "setup.cfg":
        return parse_setup_cfg(content)
    return parse_requirements_txt(content)


_SOURCE_EXTENSIONS = frozenset(
    {
        ".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".go", ".rb",
        ".java", ".kt", ".rs", ".cs", ".php", ".swift", ".scala",
    }
)


_SOURCE_ROOTS = ("src", "lib")


@dataclass(frozen=True, slots=True)
class RepositoryLayout:
    """Module-like names present in a complete repository tree (any language).

    Only source files and directories count, so config files such as
    ``pytest.ini`` never make an import name internal.
    """

    names: frozenset[str]
    roots: frozenset[str]

    @classmethod
    def from_paths(cls, paths: list[str] | frozenset[str]) -> RepositoryLayout:
        names: set[str] = set()
        roots: set[str] = set()
        for raw in paths:
            path = raw.replace("\\", "/").strip("/")
            if not path:
                continue
            parts = path.split("/")
            for depth in range(1, len(parts)):
                names.add("/".join(parts[:depth]))
            if len(parts) > 1:
                roots.add(parts[0])
            stem, dot, ext = path.rpartition(".")
            if dot and f".{ext.lower()}" in _SOURCE_EXTENSIONS:
                names.add(stem)
                if "/" not in stem:
                    roots.add(stem)
        return cls(names=frozenset(names), roots=frozenset(roots))

    def contains(self, module_name: str, *, importing_file: str | None = None) -> bool:
        rel = module_name.strip(".").replace(".", "/")
        if not rel:
            return False
        if rel in self.names or rel.split("/", 1)[0] in self.roots:
            return True
        if any(f"{root}/{rel}" in self.names for root in _SOURCE_ROOTS):
            return True
        if importing_file and "/" in importing_file:
            sibling = importing_file.replace("\\", "/").rsplit("/", 1)[0]
            if f"{sibling}/{rel}" in self.names:
                return True
        if "/" not in rel:
            # A bare name like "requests" must not match "leave/requests.py".
            return False
        suffix = "/" + rel
        return any(name.endswith(suffix) for name in self.names)


def merge_external_catalogs(*catalogs: ExternalPackageCatalog) -> ExternalPackageCatalog:
    packages: set[str] = set()
    sources: list[str] = []
    for catalog in catalogs:
        packages.update(catalog.packages)
        sources.extend(catalog.sources)
    return ExternalPackageCatalog(
        packages=frozenset(packages),
        sources=tuple(dict.fromkeys(sources)),
    )


def _stdlib_top_levels() -> frozenset[str]:
    names = getattr(sys, "stdlib_module_names", None)
    if names is None:  # pragma: no cover - Python <3.10 fallback
        return frozenset()
    return frozenset(names)


def importing_package_name(module_id: str, *, is_package_init: bool) -> str | None:
    """Return the PEP 328 ``__package__`` equivalent for relative imports."""
    if is_package_init:
        return module_id if module_id != "__root_init__" else None
    if "." not in module_id:
        return None
    return module_id.rsplit(".", 1)[0]


def resolve_relative_module_name(
    *,
    package: str | None,
    level: int,
    module: str | None,
) -> tuple[str | None, str | None]:
    """Resolve a relative import to an absolute module name.

    Returns ``(absolute_name, error_explanation)``.
    Mirrors importlib semantics: level is the number of leading dots.
    """
    if level <= 0:
        return (module, None) if module else (None, "Absolute import missing module name")
    if package is None:
        return None, "Relative import used outside a package context"
    parts = package.split(".")
    if level > len(parts):
        return (
            None,
            f"Relative import level {level} exceeds package depth for '{package}'",
        )
    # level=1 keeps the full package; level=2 drops one trailing segment, etc.
    base_parts = parts[: len(parts) - (level - 1)]
    base = ".".join(base_parts)
    if not module:
        return base, None
    if module.startswith("."):
        return None, f"Unexpected relative module token '{module}'"
    return f"{base}.{module}", None


def _lookup_modules(index: ModuleIndex, absolute_name: str) -> list[str]:
    """Exact module-id matches, then inventory path layout (no fuzzy basenames)."""
    if absolute_name in index.by_module_id:
        return [absolute_name]
    # Inventory-backed layout: pkg.mod → pkg/mod.py or pkg/mod/__init__.py
    rel = absolute_name.replace(".", "/")
    matched: list[str] = []
    for candidate in (f"{rel}.py", f"{rel}/__init__.py"):
        module = index.by_path.get(candidate)
        if module is not None and module.module_id not in matched:
            matched.append(module.module_id)
    if matched:
        return matched
    # Unique suffix match when inventory nests the package under a single root.
    suffixes = (f"/{rel}.py", f"/{rel}/__init__.py")
    suffix_hits: list[str] = []
    for path, module in index.by_path.items():
        if path == f"{rel}.py" or path == f"{rel}/__init__.py":
            continue
        if any(path.endswith(suffix) for suffix in suffixes):
            if module.module_id not in suffix_hits:
                suffix_hits.append(module.module_id)
    if len(suffix_hits) == 1:
        return suffix_hits
    return []


def _symbols_for_module(
    symbols: list[CodeSymbol],
    *,
    module_id: str,
) -> dict[str, CodeSymbol]:
    result: dict[str, CodeSymbol] = {}
    for symbol in symbols:
        if symbol.module_id != module_id:
            continue
        # Prefer top-level names for from-import binding.
        if symbol.qualname and "." in symbol.qualname:
            continue
        result[symbol.name] = symbol
    return result


def _resolve_imported_names(
    dependency: ImportDependency,
    *,
    module_id: str,
    module_path: str,
    index: ModuleIndex,
    symbols: list[CodeSymbol],
) -> list[ImportedSymbolResolution]:
    if not dependency.imported_names:
        return [
            ImportedSymbolResolution(
                name="*",
                status=ImportedSymbolResolutionStatus.NOT_APPLICABLE,
                explanation="Module import without selective names",
            )
        ]

    top_level = _symbols_for_module(symbols, module_id=module_id)
    resolutions: list[ImportedSymbolResolution] = []
    for idx, name in enumerate(dependency.imported_names):
        alias = None
        if idx < len(dependency.aliases) and dependency.aliases[idx]:
            alias = dependency.aliases[idx]
        if name == "*":
            resolutions.append(
                ImportedSymbolResolution(
                    name=name,
                    alias=alias,
                    status=ImportedSymbolResolutionStatus.NOT_APPLICABLE,
                    explanation="Star-import symbol binding is not expanded",
                )
            )
            continue

        submodule_id = f"{module_id}.{name}"
        if submodule_id in index.by_module_id:
            sub = index.by_module_id[submodule_id]
            resolutions.append(
                ImportedSymbolResolution(
                    name=name,
                    alias=alias,
                    status=ImportedSymbolResolutionStatus.RESOLVED_SUBMODULE,
                    resolved_module_id=sub.module_id,
                    resolved_path=sub.path,
                    explanation=f"Resolved as submodule '{submodule_id}'",
                )
            )
            continue

        symbol = top_level.get(name)
        if symbol is not None:
            resolutions.append(
                ImportedSymbolResolution(
                    name=name,
                    alias=alias,
                    status=ImportedSymbolResolutionStatus.RESOLVED_SYMBOL,
                    resolved_symbol_id=symbol.symbol_id,
                    resolved_module_id=module_id,
                    resolved_path=module_path,
                    explanation=f"Resolved as symbol in module '{module_id}'",
                )
            )
            continue

        resolutions.append(
            ImportedSymbolResolution(
                name=name,
                alias=alias,
                status=ImportedSymbolResolutionStatus.UNRESOLVED,
                resolved_module_id=module_id,
                resolved_path=module_path,
                explanation=(
                    f"Module '{module_id}' resolved, but name '{name}' was not found "
                    "as a top-level symbol or submodule in the analyzed snapshot"
                ),
            )
        )
    return resolutions


def resolve_import(
    dependency: ImportDependency,
    *,
    index: ModuleIndex,
    symbols: list[CodeSymbol],
    external: ExternalPackageCatalog,
    stdlib_names: frozenset[str] | None = None,
    repository: RepositoryLayout | None = None,
) -> ImportDependency:
    """Resolve one syntactic import declaration."""
    stdlib = stdlib_names if stdlib_names is not None else _stdlib_top_levels()
    source = index.by_path.get(dependency.from_file)
    source_module_id = dependency.source_module_id or (
        source.module_id if source is not None else None
    )
    is_init = bool(source and source.is_package_init)
    package = (
        importing_package_name(source_module_id, is_package_init=is_init)
        if source_module_id
        else None
    )

    level = dependency.relative_level or 0
    module_token = dependency.imported_module
    absolute_name: str | None
    relative_error: str | None = None

    if dependency.declaration_kind == ImportDeclarationKind.RELATIVE_FROM_IMPORT or level > 0:
        # For `from . import name`, imported_module may be "." * level.
        module_for_relative: str | None
        if module_token == ("." * level) or module_token == "." * max(level, 1):
            module_for_relative = None
        elif module_token.startswith("."):
            module_for_relative = None
        else:
            module_for_relative = module_token
        absolute_name, relative_error = resolve_relative_module_name(
            package=package,
            level=level,
            module=module_for_relative,
        )
        # Selective relative import: from . import mod_b → resolve each name under base.
        if (
            absolute_name is not None
            and module_for_relative is None
            and dependency.imported_names
            and dependency.imported_names != ["*"]
        ):
            # Resolve against package base; names may be submodules.
            return _resolve_relative_selective(
                dependency,
                base_package=absolute_name,
                index=index,
                symbols=symbols,
            )
    else:
        absolute_name = module_token
        relative_error = None

    if absolute_name is None:
        return dependency.model_copy(
            update={
                "resolution": ImportResolutionStatus.UNRESOLVED,
                "classification": ImportClassification.UNRESOLVED,
                "resolution_method": "relative_package_context",
                "resolution_explanation": relative_error
                or "Could not compute absolute module name",
                "absolute_module_name": None,
                "resolved_path": None,
                "resolved_module_id": None,
                "imported_symbol_resolutions": [],
            }
        )

    candidates = _lookup_modules(index, absolute_name)
    if len(candidates) > 1:
        return dependency.model_copy(
            update={
                "resolution": ImportResolutionStatus.UNRESOLVED,
                "classification": ImportClassification.AMBIGUOUS,
                "resolution_method": "module_index_exact",
                "resolution_explanation": (
                    "Multiple module index candidates matched "
                    f"'{absolute_name}': {', '.join(candidates)}"
                ),
                "absolute_module_name": absolute_name,
                "resolved_path": None,
                "resolved_module_id": None,
                "imported_symbol_resolutions": [],
            }
        )

    if len(candidates) == 1:
        module = index.by_module_id[candidates[0]]
        if module.kind == ModuleKind.AMBIGUOUS:
            return dependency.model_copy(
                update={
                    "resolution": ImportResolutionStatus.UNRESOLVED,
                    "classification": ImportClassification.AMBIGUOUS,
                    "resolution_method": "module_index_exact",
                    "resolution_explanation": (
                        f"Module identity for '{absolute_name}' is ambiguous: "
                        + "; ".join(module.identity_notes)
                    ),
                    "absolute_module_name": absolute_name,
                    "resolved_path": module.path,
                    "resolved_module_id": module.module_id,
                    "imported_symbol_resolutions": [],
                }
            )
        # Inventory-backed SCRIPT / non-package paths are still internal repository
        # modules when the index mapped the import name to a concrete repo path.
        # Stdlib/external are handled below when no inventory candidate exists.
        inventory_backed_script = module.kind in {
            ModuleKind.SCRIPT,
            ModuleKind.UNSUPPORTED,
        } and bool(module.path) and module.path in index.by_path

        if module.kind in {ModuleKind.SCRIPT, ModuleKind.UNSUPPORTED}:
            if not inventory_backed_script:
                return dependency.model_copy(
                    update={
                        "resolution": ImportResolutionStatus.UNRESOLVED,
                        "classification": ImportClassification.UNRESOLVED,
                        "resolution_method": "module_index_exact",
                        "resolution_explanation": (
                            f"Path '{module.path}' is indexed as {module.kind.value} "
                            "without an inventory-backed repository path mapping"
                        ),
                        "absolute_module_name": absolute_name,
                        "resolved_path": None,
                        "resolved_module_id": None,
                        "imported_symbol_resolutions": [],
                    }
                )

        symbol_resolutions = _resolve_imported_names(
            dependency,
            module_id=module.module_id,
            module_path=module.path,
            index=index,
            symbols=symbols,
        )
        resolution_method = (
            "module_index_inventory_script_path"
            if inventory_backed_script
            else "module_index_exact"
        )
        explanation = (
            f"Resolved to inventory-backed internal path '{module.path}' "
            f"(indexed as {module.kind.value}; treated as repository module for "
            f"import '{absolute_name}')"
            if inventory_backed_script
            else (
                f"Resolved to internal module '{module.module_id}' at {module.path}"
            )
        )
        return dependency.model_copy(
            update={
                "resolution": ImportResolutionStatus.RESOLVED,
                "classification": ImportClassification.INTERNAL_RESOLVED,
                "resolution_method": resolution_method,
                "resolution_explanation": explanation,
                "absolute_module_name": absolute_name,
                "resolved_path": module.path,
                "resolved_module_id": module.module_id,
                "imported_symbol_resolutions": symbol_resolutions,
            }
        )

    top = absolute_name.split(".", 1)[0]
    if top in stdlib or absolute_name in stdlib:
        return dependency.model_copy(
            update={
                "resolution": ImportResolutionStatus.UNRESOLVED,
                "classification": ImportClassification.STDLIB,
                "resolution_method": "sys.stdlib_module_names",
                "resolution_explanation": (
                    f"Top-level '{top}' is a Python standard-library module; "
                    "no internal repository path"
                ),
                "absolute_module_name": absolute_name,
                "resolved_path": None,
                "resolved_module_id": None,
                "imported_symbol_resolutions": [],
            }
        )

    external_keys = {name.lower() for name in external.packages}
    if top.lower() in external_keys or absolute_name.lower() in external_keys:
        source_note = (
            ", ".join(external.sources) if external.sources else "configured catalog"
        )
        return dependency.model_copy(
            update={
                "resolution": ImportResolutionStatus.UNRESOLVED,
                "classification": ImportClassification.EXTERNAL,
                "resolution_method": "explicit_external_catalog",
                "resolution_explanation": (
                    f"Top-level '{top}' is listed as an external dependency via {source_note}"
                ),
                "absolute_module_name": absolute_name,
                "resolved_path": None,
                "resolved_module_id": None,
                "imported_symbol_resolutions": [],
            }
        )

    is_relative = (
        dependency.declaration_kind == ImportDeclarationKind.RELATIVE_FROM_IMPORT
        or level > 0
    )
    if (
        repository is not None
        and not is_relative
        and not repository.contains(absolute_name, importing_file=dependency.from_file)
    ):
        return dependency.model_copy(
            update={
                "resolution": ImportResolutionStatus.UNRESOLVED,
                "classification": ImportClassification.EXTERNAL,
                "resolution_method": "not_in_repository",
                "resolution_explanation": (
                    f"'{absolute_name}' does not resolve to a file or package in the "
                    "repository tree; treated as external"
                ),
                "absolute_module_name": absolute_name,
                "resolved_path": None,
                "resolved_module_id": None,
                "imported_symbol_resolutions": [],
            }
        )

    return dependency.model_copy(
        update={
            "resolution": ImportResolutionStatus.UNRESOLVED,
            "classification": ImportClassification.UNRESOLVED,
            "resolution_method": "module_index_exact",
            "resolution_explanation": (
                f"No internal module '{absolute_name}' in the revision index; "
                f"'{top}' is not stdlib and has no explicit external-package evidence"
            ),
            "absolute_module_name": absolute_name,
            "resolved_path": None,
            "resolved_module_id": None,
            "imported_symbol_resolutions": [],
        }
    )


def _resolve_relative_selective(
    dependency: ImportDependency,
    *,
    base_package: str,
    index: ModuleIndex,
    symbols: list[CodeSymbol],
) -> ImportDependency:
    """Handle ``from . import a, b`` / ``from ..pkg import name`` style bases."""
    # If a single name and it forms one module, treat as module resolution.
    symbol_resolutions: list[ImportedSymbolResolution] = []
    resolved_paths: list[str] = []
    unresolved_names: list[str] = []

    for idx, name in enumerate(dependency.imported_names):
        alias = (
            dependency.aliases[idx]
            if idx < len(dependency.aliases) and dependency.aliases[idx]
            else None
        )
        absolute = f"{base_package}.{name}"
        candidates = _lookup_modules(index, absolute)
        if len(candidates) == 1:
            module = index.by_module_id[candidates[0]]
            if module.kind in {
                ModuleKind.PACKAGE,
                ModuleKind.REGULAR_MODULE,
            }:
                resolved_paths.append(module.path)
                symbol_resolutions.append(
                    ImportedSymbolResolution(
                        name=name,
                        alias=alias,
                        status=ImportedSymbolResolutionStatus.RESOLVED_SUBMODULE,
                        resolved_module_id=module.module_id,
                        resolved_path=module.path,
                        explanation=f"Relative import resolved to '{module.module_id}'",
                    )
                )
                continue
        # Name may be a symbol exported by the package __init__.
        if base_package in index.by_module_id:
            pkg = index.by_module_id[base_package]
            top_level = _symbols_for_module(symbols, module_id=pkg.module_id)
            if name in top_level:
                symbol = top_level[name]
                resolved_paths.append(pkg.path)
                symbol_resolutions.append(
                    ImportedSymbolResolution(
                        name=name,
                        alias=alias,
                        status=ImportedSymbolResolutionStatus.RESOLVED_SYMBOL,
                        resolved_symbol_id=symbol.symbol_id,
                        resolved_module_id=pkg.module_id,
                        resolved_path=pkg.path,
                        explanation=(
                            f"Relative name resolved as symbol on package '{base_package}'"
                        ),
                    )
                )
                continue
        unresolved_names.append(name)
        symbol_resolutions.append(
            ImportedSymbolResolution(
                name=name,
                alias=alias,
                status=ImportedSymbolResolutionStatus.UNRESOLVED,
                explanation=(
                    f"Relative import name '{name}' under '{base_package}' was not found"
                ),
            )
        )

    if resolved_paths and not unresolved_names:
        primary = resolved_paths[0]
        module_id = next(
            (
                index.by_path[path].module_id
                for path in resolved_paths
                if path in index.by_path
            ),
            base_package,
        )
        return dependency.model_copy(
            update={
                "resolution": ImportResolutionStatus.RESOLVED,
                "classification": ImportClassification.INTERNAL_RESOLVED,
                "resolution_method": "relative_package_context",
                "resolution_explanation": (
                    f"Relative import resolved under package '{base_package}'"
                ),
                "absolute_module_name": base_package,
                "resolved_path": primary,
                "resolved_module_id": module_id,
                "imported_symbol_resolutions": symbol_resolutions,
            }
        )

    if resolved_paths and unresolved_names:
        return dependency.model_copy(
            update={
                "resolution": ImportResolutionStatus.RESOLVED,
                "classification": ImportClassification.INTERNAL_RESOLVED,
                "resolution_method": "relative_package_context",
                "resolution_explanation": (
                    f"Relative import partially resolved under '{base_package}'; "
                    f"unresolved names: {', '.join(unresolved_names)}"
                ),
                "absolute_module_name": base_package,
                "resolved_path": resolved_paths[0],
                "resolved_module_id": base_package,
                "imported_symbol_resolutions": symbol_resolutions,
            }
        )

    return dependency.model_copy(
        update={
            "resolution": ImportResolutionStatus.UNRESOLVED,
            "classification": ImportClassification.UNRESOLVED,
            "resolution_method": "relative_package_context",
            "resolution_explanation": (
                f"Relative import under '{base_package}' could not be resolved; "
                "names were not found as submodules or package symbols"
            ),
            "absolute_module_name": base_package,
            "resolved_path": None,
            "resolved_module_id": None,
            "imported_symbol_resolutions": symbol_resolutions,
        }
    )


def resolve_imports(
    imports: list[ImportDependency],
    *,
    index: ModuleIndex,
    symbols: list[CodeSymbol],
    external: ExternalPackageCatalog | None = None,
    repository_paths: list[str] | None = None,
) -> list[ImportDependency]:
    """Resolve imports; pass ``repository_paths`` only for a complete repository tree."""
    catalog = external or ExternalPackageCatalog(packages=frozenset())
    stdlib = _stdlib_top_levels()
    layout = None if repository_paths is None else RepositoryLayout.from_paths(repository_paths)
    resolved = [
        resolve_import(
            item,
            index=index,
            symbols=symbols,
            external=catalog,
            stdlib_names=stdlib,
            repository=layout,
        )
        for item in imports
    ]
    return sorted(
        resolved,
        key=lambda item: (
            item.from_file,
            item.line or 0,
            item.imported_module,
            tuple(item.imported_names),
        ),
    )
