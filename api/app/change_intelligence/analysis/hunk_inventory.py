"""Language-agnostic pull-request hunk inventory.

Parses unified diffs into hunks and attaches an enclosing symbol when one can
be determined. Path kinds use generic test, documentation, and config
conventions. Nothing here classifies scope.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field


_HUNK_HEADER = re.compile(
    r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$"
)
_PY_DEF = re.compile(r"^(\s*)(?:async\s+)?def\s+([A-Za-z_][\w]*)\s*\(")
_PY_CLASS = re.compile(r"^(\s*)class\s+([A-Za-z_][\w]*)\s*[\(:]")
_GENERIC_DEF = re.compile(
    r"^\s*(?:"
    r"(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_][\w]*)"
    r"|(?:export\s+)?(?:default\s+)?class\s+([A-Za-z_][\w]*)"
    r"|(?:public|private|protected|static|final|async|override)+\s+"
    r"[\w.<>,\[\]\s*&?]+\s+([A-Za-z_][\w]*)\s*\("
    r"|(?:const|let|var)\s+([A-Za-z_][\w]*)\s*=\s*(?:async\s*)?\("
    r"|(?:def|fn|func)\s+([A-Za-z_][\w]*)"
    r")"
)

_TEST_DIR_NAMES = {"test", "tests", "__tests__", "spec", "specs"}
_DOC_EXTENSIONS = {".md", ".rst", ".adoc", ".txt"}
_CONFIG_EXTENSIONS = {
    ".json",
    ".yml",
    ".yaml",
    ".toml",
    ".ini",
    ".cfg",
    ".conf",
    ".env",
    ".properties",
    ".lock",
}
_CONFIG_NAMES = {
    "dockerfile",
    "makefile",
    "cmakelists.txt",
    "package.json",
    "package-lock.json",
    "tsconfig.json",
    "pyproject.toml",
    "setup.cfg",
    "setup.py",
    "requirements.txt",
    "go.mod",
    "cargo.toml",
}


@dataclass(frozen=True)
class DiffHunk:
    hunk_id: str
    path: str
    header: str
    old_start: int
    new_start: int
    added_lines: tuple[str, ...]
    removed_lines: tuple[str, ...]
    changed_lines: tuple[str, ...]
    enclosing_symbol: str | None
    symbol_limitation: str | None
    path_kind: str
    surrounding_context: tuple[str, ...] = field(default_factory=tuple)


def normalize_path(path: str) -> str:
    return (path or "").replace("\\", "/").lstrip("./")


def path_kind(path: str) -> str:
    """Classify a path as test, docs, config, or source using generic conventions."""
    normalized = normalize_path(path)
    lowered = normalized.casefold()
    parts = [part for part in lowered.split("/") if part]
    name = parts[-1] if parts else lowered
    stem_ext = name.rsplit(".", 1)
    extension = f".{stem_ext[1]}" if len(stem_ext) == 2 else ""
    if any(part in _TEST_DIR_NAMES for part in parts[:-1]):
        return "test"
    if (
        name.startswith("test_")
        or name.endswith(("_test.py", "_test.go", "_spec.rb"))
        or ".test." in name
        or ".spec." in name
    ):
        return "test"
    if extension in _DOC_EXTENSIONS or (parts and parts[0] in {"docs", "doc", "documentation"}):
        return "docs"
    if name in _CONFIG_NAMES or extension in _CONFIG_EXTENSIONS:
        return "config"
    return "source"


def parse_file_hunks(
    path: str,
    patch: str | None,
    *,
    head_source: str | None = None,
    context_lines: int = 8,
) -> list[DiffHunk]:
    """Parse one file patch into hunks. Empty patches yield no hunks."""
    if not patch or not patch.strip():
        return []
    lines = patch.splitlines()
    hunks: list[DiffHunk] = []
    index = 0
    hunk_number = 0
    while index < len(lines):
        match = _HUNK_HEADER.match(lines[index])
        if match is None:
            index += 1
            continue
        hunk_number += 1
        header = lines[index]
        old_start = int(match.group(1))
        new_start = int(match.group(3))
        trailer = (match.group(5) or "").strip()
        index += 1
        added: list[str] = []
        removed: list[str] = []
        changed: list[str] = []
        body: list[str] = []
        while index < len(lines) and not lines[index].startswith("@@ "):
            line = lines[index]
            if line.startswith("\\"):
                index += 1
                continue
            body.append(line)
            if line.startswith("+") and not line.startswith("+++"):
                added.append(line)
                changed.append(line)
            elif line.startswith("-") and not line.startswith("---"):
                removed.append(line)
                changed.append(line)
            index += 1
        symbol, limitation = enclosing_symbol(
            path,
            new_start=new_start,
            hunk_trailer=trailer,
            head_source=head_source,
            hunk_lines=body,
        )
        head_lines = head_source.splitlines() if head_source else []
        if head_lines and new_start <= len(head_lines):
            context = surrounding_context(
                head_source,
                new_start=new_start,
                context_lines=context_lines,
            )
        else:
            context = [
                line[1:]
                for line in body
                if line.startswith(" ")
            ][: max(context_lines * 2, 0)]
        hunks.append(
            DiffHunk(
                hunk_id=f"{normalize_path(path)}#{hunk_number}",
                path=normalize_path(path),
                header=header,
                old_start=old_start,
                new_start=new_start,
                added_lines=tuple(added),
                removed_lines=tuple(removed),
                changed_lines=tuple(changed),
                enclosing_symbol=symbol,
                symbol_limitation=limitation,
                path_kind=path_kind(path),
                surrounding_context=tuple(context),
            )
        )
    return hunks


def inventory_changed_files(
    files: list[tuple[str, str | None]],
    *,
    head_sources: dict[str, str] | None = None,
    context_lines: int = 8,
) -> list[DiffHunk]:
    """Parse every changed file, preserving the supplied file order."""
    sources = head_sources or {}
    hunks: list[DiffHunk] = []
    for path, patch in files:
        hunks.extend(
            parse_file_hunks(
                path,
                patch,
                head_source=sources.get(path) or sources.get(normalize_path(path)),
                context_lines=context_lines,
            )
        )
    return hunks


def surrounding_context(
    head_source: str | None,
    *,
    new_start: int,
    context_lines: int,
) -> list[str]:
    if not head_source or context_lines <= 0:
        return []
    lines = head_source.splitlines()
    if not lines:
        return []
    start = max(1, new_start - context_lines)
    end = min(len(lines), new_start + context_lines)
    return [f"{number}:{lines[number - 1]}" for number in range(start, end + 1)]


def enclosing_symbol(
    path: str,
    *,
    new_start: int,
    hunk_trailer: str,
    head_source: str | None,
    hunk_lines: list[str],
) -> tuple[str | None, str | None]:
    """Return the enclosing function or class, or a limitation when unknown."""
    introduced = _introduced_definition(hunk_lines)
    if introduced:
        return introduced, None
    if head_source and normalize_path(path).endswith(".py"):
        symbol = _python_enclosing_symbol(head_source, new_start)
        if symbol:
            return symbol, None
    if head_source:
        symbol = _nearest_definition(head_source.splitlines(), new_start)
        if symbol:
            return symbol, None
    trailer_symbol = _symbol_from_trailer(hunk_trailer)
    if trailer_symbol:
        return trailer_symbol, None
    symbol = _nearest_definition(
        [line[1:] if line[:1] in {" ", "+", "-"} else line for line in hunk_lines],
        max(1, len(hunk_lines)),
    )
    if symbol:
        return symbol, None
    return None, "enclosing symbol could not be determined"


def _python_enclosing_symbol(source: str, line_number: int) -> str | None:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    best: ast.AST | None = None
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        start = getattr(node, "lineno", None)
        end = getattr(node, "end_lineno", None) or start
        if start is None or end is None:
            continue
        if start <= line_number <= end:
            if best is None or start >= getattr(best, "lineno", 0):
                best = node
    if best is None:
        return None
    return getattr(best, "name", None)


def _nearest_definition(lines: list[str], line_number: int) -> str | None:
    limit = min(max(line_number, 1), len(lines))
    for index in range(limit, 0, -1):
        text = lines[index - 1]
        py_def = _PY_DEF.match(text)
        if py_def:
            return py_def.group(2)
        py_class = _PY_CLASS.match(text)
        if py_class:
            return py_class.group(2)
        generic = _GENERIC_DEF.match(text)
        if generic:
            for group in generic.groups():
                if group:
                    return group
    return None


def _introduced_definition(hunk_lines: list[str]) -> str | None:
    for line in hunk_lines:
        if not line.startswith("+") or line.startswith("+++"):
            continue
        text = line[1:]
        py_def = _PY_DEF.match(text)
        if py_def:
            return py_def.group(2)
        py_class = _PY_CLASS.match(text)
        if py_class:
            return py_class.group(2)
        generic = _GENERIC_DEF.match(text)
        if generic:
            for group in generic.groups():
                if group:
                    return group
    return None


def _symbol_from_trailer(trailer: str) -> str | None:
    text = (trailer or "").strip()
    if not text:
        return None
    py_def = _PY_DEF.match(text)
    if py_def:
        return py_def.group(2)
    py_class = _PY_CLASS.match(text)
    if py_class:
        return py_class.group(2)
    generic = _GENERIC_DEF.match(text)
    if generic:
        for group in generic.groups():
            if group:
                return group
    token = re.search(r"([A-Za-z_][\w]*)", text)
    return token.group(1) if token else None
