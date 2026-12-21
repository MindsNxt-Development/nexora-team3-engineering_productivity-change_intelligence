"""One-hop internal import neighbours for scoped live repository snapshots.

Expands a seed path set (typically PR-changed files) with repository modules
directly imported by those files. Does not fetch the full tree contents and
does not treat stdlib/external packages as internal modules.
"""

from __future__ import annotations

import ast
import sys
from dataclasses import dataclass

from app.change_intelligence.analysis.import_resolver import (
    importing_package_name,
    resolve_relative_module_name,
)
from app.change_intelligence.analysis.module_index import ModuleIndex, build_module_index
from app.change_intelligence.analysis.repository_intelligence import classify_file_role
from app.change_intelligence.schemas.dependency_extraction import ModuleKind
from app.change_intelligence.schemas.repository_intelligence import RepositoryFileRole

_DEFAULT_MAX_NEIGHBOURS = 24


def _stdlib_top_levels() -> frozenset[str]:
    names = getattr(sys, "stdlib_module_names", None)
    if names is None:  # pragma: no cover
        return frozenset()
    return frozenset(names)


@dataclass(frozen=True)
class ImportNeighbourExpansion:
    """Result of expanding seed paths with one-hop internal imports."""

    paths: list[str]
    neighbour_paths: list[str]
    unresolved_modules: list[str]
    skipped_stdlib_or_external: list[str]
    notes: list[str]


def expand_paths_with_one_hop_imports(
    *,
    seed_paths: list[str],
    seed_contents: dict[str, str | None],
    inventory_paths: list[str],
    max_neighbours: int = _DEFAULT_MAX_NEIGHBOURS,
    revision_label: str = "head",
    include_test_importers: bool = False,
    known_paths: list[str] | None = None,
) -> ImportNeighbourExpansion:
    """Add inventory-resolved internal import targets of seed Python files.

    ``include_test_importers`` also reads the imports of test seeds, so modules a
    changed test depends on are snapshotted (test files are never added as
    neighbours). ``from pkg import name`` also tries ``pkg.name`` as a submodule;
    that candidate is never reported unresolved when it is not a module.
    ``known_paths`` are already snapshotted and are not added again.
    """
    seeds = list(dict.fromkeys(path for path in seed_paths if path))
    known = set(seeds) | set(known_paths or [])
    inventory = {
        path.replace("\\", "/").lstrip("./")
        for path in inventory_paths
        if path
    }
    index = build_module_index(sorted(inventory), revision=revision_label)
    stdlib = _stdlib_top_levels()

    neighbour_paths: list[str] = []
    unresolved: list[str] = []
    skipped: list[str] = []
    notes: list[str] = []

    for path in seeds:
        normalized = path.replace("\\", "/").lstrip("./")
        if not normalized.endswith(".py"):
            continue
        if (
            classify_file_role(normalized) == RepositoryFileRole.TEST
            and not include_test_importers
        ):
            continue
        body = seed_contents.get(path)
        if body is None:
            body = seed_contents.get(normalized)
        if not isinstance(body, str) or not body.strip():
            continue
        module_names, submodule_candidates = _import_module_names_for_file(
            path=normalized,
            source=body,
            index=index,
        )
        optional = set(submodule_candidates) - set(module_names)
        for absolute_name in [*module_names, *sorted(optional)]:
            top = absolute_name.split(".", 1)[0]
            if top in stdlib or absolute_name in stdlib:
                if absolute_name not in optional:
                    skipped.append(absolute_name)
                continue
            resolved = _resolve_internal_path(
                absolute_name=absolute_name,
                index=index,
                inventory=inventory,
            )
            if resolved is None:
                if absolute_name not in optional:
                    unresolved.append(absolute_name)
                continue
            if (
                resolved in known
                or resolved in neighbour_paths
                or classify_file_role(resolved) == RepositoryFileRole.TEST
            ):
                continue
            neighbour_paths.append(resolved)
            if len(neighbour_paths) >= max_neighbours:
                break
        if len(neighbour_paths) >= max_neighbours:
            notes.append(
                f"One-hop import neighbour budget ({max_neighbours}) reached; "
                "additional internal imports were not snapshotted."
            )
            break

    unresolved = list(dict.fromkeys(unresolved))
    skipped = list(dict.fromkeys(skipped))
    if neighbour_paths:
        notes.append(
            f"Expanded scoped snapshot with {len(neighbour_paths)} one-hop "
            "internal import neighbour(s) for baseline/helper evidence."
        )
    if unresolved:
        notes.append(
            "Unresolved one-hop internal import module(s) after inventory "
            f"lookup: {', '.join(unresolved[:12])}"
            + ("…" if len(unresolved) > 12 else "")
        )

    expanded = list(dict.fromkeys([*seeds, *neighbour_paths]))
    return ImportNeighbourExpansion(
        paths=expanded,
        neighbour_paths=neighbour_paths,
        unresolved_modules=unresolved,
        skipped_stdlib_or_external=skipped,
        notes=list(dict.fromkeys(notes)),
    )


def _import_module_names_for_file(
    *,
    path: str,
    source: str,
    index: ModuleIndex,
) -> tuple[list[str], list[str]]:
    """Imported module names, and ``pkg.name`` submodule candidates of ``from pkg import name``."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return _import_module_names_text(source), []

    source_mod = index.by_path.get(path)
    source_module_id = source_mod.module_id if source_mod is not None else None
    is_init = bool(source_mod and source_mod.is_package_init)
    package = (
        importing_package_name(source_module_id, is_package_init=is_init)
        if source_module_id
        else _package_guess_from_path(path)
    )

    names: list[str] = []
    submodules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and not node.level:
            submodules.extend(
                f"{node.module}.{alias.name}" for alias in node.names if alias.name != "*"
            )
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name:
                    names.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            level = int(getattr(node, "level", 0) or 0)
            module = node.module
            if level > 0:
                absolute, _error = resolve_relative_module_name(
                    package=package,
                    level=level,
                    module=module,
                )
                if absolute:
                    names.append(absolute)
                elif module is None and node.names:
                    # from . import foo → package.foo when selective
                    for alias in node.names:
                        if alias.name == "*":
                            continue
                        absolute, _ = resolve_relative_module_name(
                            package=package,
                            level=level,
                            module=alias.name,
                        )
                        if absolute:
                            names.append(absolute)
            elif module:
                names.append(module)
    return list(dict.fromkeys(names)), list(dict.fromkeys(submodules))


def _import_module_names_text(source: str) -> list[str]:
    """Best-effort import names when AST parse fails."""
    import re

    names: list[str] = []
    for match in re.finditer(
        r"(?m)^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))",
        source,
    ):
        token = match.group(1) or match.group(2)
        if token:
            names.append(token.lstrip("."))
    return list(dict.fromkeys(names))


def _package_guess_from_path(path: str) -> str | None:
    normalized = path.replace("\\", "/").lstrip("./")
    if "/" not in normalized:
        return None
    parent = "/".join(normalized.split("/")[:-1])
    return parent.replace("/", ".") or None


def _resolve_internal_path(
    *,
    absolute_name: str,
    index: ModuleIndex,
    inventory: set[str],
) -> str | None:
    module = index.by_module_id.get(absolute_name)
    if module is not None and module.kind != ModuleKind.AMBIGUOUS:
        # Prefer indexed path for REGULAR/PACKAGE/SCRIPT/UNSUPPORTED when the
        # concrete file is present in inventory. Ambiguous identities stay unresolved.
        if module.path in inventory:
            return module.path

    # Layout fallback: app.members → app/members.py or app/members/__init__.py
    rel = absolute_name.replace(".", "/")
    for candidate in (f"{rel}.py", f"{rel}/__init__.py"):
        if candidate in inventory:
            return candidate

    # Unique inventory suffix match (monorepo / nested roots) — only when
    # exactly one inventory path ends with the expected layout segment.
    suffixes = (f"/{rel}.py", f"/{rel}/__init__.py")
    matches = [
        path
        for path in inventory
        if path == f"{rel}.py"
        or path == f"{rel}/__init__.py"
        or any(path.endswith(suffix) for suffix in suffixes)
    ]
    unique = list(dict.fromkeys(matches))
    if len(unique) == 1:
        return unique[0]
    return None
