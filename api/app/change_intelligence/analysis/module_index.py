"""Deterministic repository-relative path → Python module identity mapping."""

from __future__ import annotations

from dataclasses import dataclass

from app.change_intelligence.schemas.dependency_extraction import CodeModule, ModuleKind


@dataclass(frozen=True, slots=True)
class ModuleIndex:
    """Lookup tables for one revision's Python paths."""

    modules: tuple[CodeModule, ...]
    by_path: dict[str, CodeModule]
    by_module_id: dict[str, CodeModule]
    package_dirs: frozenset[str]
    limitations: tuple[str, ...]


def _normalize_path(path: str) -> str:
    return path.replace("\\", "/").lstrip("./")


def _package_dirs_from_paths(py_paths: list[str]) -> set[str]:
    dirs: set[str] = set()
    for path in py_paths:
        if path == "__init__.py":
            dirs.add("")
        elif path.endswith("/__init__.py"):
            dirs.add(path[: -len("/__init__.py")])
    return dirs


def _ancestors_are_packages(path: str, package_dirs: set[str]) -> bool:
    parts = _normalize_path(path).split("/")
    # Ancestors are the directories containing this file.
    for depth in range(1, len(parts)):
        directory = "/".join(parts[:depth])
        if directory not in package_dirs:
            return False
    return True


def build_module_index(paths: list[str], *, revision: str) -> ModuleIndex:
    """Build module identities from inventory paths for one revision.

    Namespace packages (directories without ``__init__.py``) are out of scope.
    Files under such directories are classified as ``script`` or ``unsupported``
    with explicit identity notes — never silently as regular packages.
    """
    normalized = sorted({_normalize_path(path) for path in paths})
    py_paths = [path for path in normalized if path.endswith(".py")]
    package_dirs = _package_dirs_from_paths(py_paths)

    modules: list[CodeModule] = []
    by_path: dict[str, CodeModule] = {}
    by_module_id: dict[str, CodeModule] = {}
    limitations: list[str] = []

    for path in py_paths:
        notes: list[str] = []
        parts = path.split("/")
        is_init = path == "__init__.py" or path.endswith("/__init__.py")

        if is_init:
            package_name = (
                ""
                if path == "__init__.py"
                else path[: -len("/__init__.py")].replace("/", ".")
            )
            if path == "__init__.py":
                module_id = "__root_init__"
                kind = ModuleKind.AMBIGUOUS
                notes.append("Top-level __init__.py has ambiguous import identity")
                parent_package = None
            elif _ancestors_are_packages(path, package_dirs):
                module_id = package_name
                kind = ModuleKind.PACKAGE
                parent_package = (
                    None if "." not in package_name else package_name.rsplit(".", 1)[0]
                )
            else:
                module_id = package_name
                kind = ModuleKind.UNSUPPORTED
                notes.append(
                    "Namespace packages without __init__.py ancestors are unsupported"
                )
                parent_package = None

            module = CodeModule(
                module_id=module_id,
                path=path,
                kind=kind,
                package_name=package_name or None,
                parent_package=parent_package,
                revision=revision,
                is_package_init=True,
                identity_notes=notes,
            )
        elif len(parts) == 1:
            module_id = path[: -len(".py")]
            module = CodeModule(
                module_id=module_id,
                path=path,
                kind=ModuleKind.REGULAR_MODULE,
                package_name=None,
                parent_package=None,
                revision=revision,
                is_package_init=False,
                identity_notes=notes,
            )
        elif _ancestors_are_packages(path, package_dirs):
            module_id = path[: -len(".py")].replace("/", ".")
            package_name = "/".join(parts[:-1]).replace("/", ".")
            parent_package = (
                None if "." not in package_name else package_name.rsplit(".", 1)[0]
            )
            module = CodeModule(
                module_id=module_id,
                path=path,
                kind=ModuleKind.REGULAR_MODULE,
                package_name=package_name,
                parent_package=parent_package,
                revision=revision,
                is_package_init=False,
                identity_notes=notes,
            )
        else:
            # Outside regular packages: non-package script / namespace-style path.
            module_id = path[: -len(".py")].replace("/", ".")
            notes.append(
                "File is outside regular package boundaries "
                "(missing __init__.py ancestors)"
            )
            notes.append(
                "Namespace packages without __init__.py are unsupported; "
                "this path is not treated as an importable package module"
            )
            module = CodeModule(
                module_id=module_id,
                path=path,
                kind=ModuleKind.SCRIPT,
                package_name=None,
                parent_package=None,
                revision=revision,
                is_package_init=False,
                identity_notes=notes,
            )

        if module.module_id in by_module_id:
            limitations.append(
                f"Duplicate module identity '{module.module_id}' for paths "
                f"{by_module_id[module.module_id].path} and {path}"
            )
            module = module.model_copy(
                update={
                    "kind": ModuleKind.AMBIGUOUS,
                    "module_id": f"{module.module_id}#path:{path}",
                    "identity_notes": [
                        *module.identity_notes,
                        "Duplicate module identity avoided by path-qualified id",
                    ],
                }
            )

        modules.append(module)
        by_path[path] = module
        by_module_id[module.module_id] = module

    if any(
        m.kind in {ModuleKind.SCRIPT, ModuleKind.UNSUPPORTED, ModuleKind.AMBIGUOUS}
        for m in modules
    ):
        limitations.append(
            "One or more Python paths have script/ambiguous/unsupported module identity"
        )

    modules_sorted = tuple(sorted(modules, key=lambda item: item.path))
    return ModuleIndex(
        modules=modules_sorted,
        by_path=by_path,
        by_module_id=by_module_id,
        package_dirs=frozenset(package_dirs),
        limitations=tuple(dict.fromkeys(limitations)),
    )
