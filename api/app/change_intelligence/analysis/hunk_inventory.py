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
    body_lines: tuple[str, ...] = field(default_factory=tuple)
    head_source: str | None = None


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
                body_lines=tuple(body),
                head_source=head_source,
            )
        )
    return _split_added_definitions(path, hunks, head_source)


_ADDED_DEFINITION = re.compile(r"^\+(?:async\s+)?(?:def|class)\s+([A-Za-z_][\w]*)")


def _split_added_definitions(
    path: str,
    hunks: list[DiffHunk],
    head_source: str | None,
) -> list[DiffHunk]:
    """Give each newly added top-level function or class its own hunk.

    A single git hunk can add several definitions. Scope attribution judges
    one hunk at a time, so a later definition must not inherit the role of
    the definition before it.
    """
    split: list[DiffHunk] = []
    for hunk in hunks:
        if hunk.path_kind == "test":
            split.append(hunk)
            continue
        starts = [
            index
            for index, line in enumerate(hunk.body_lines)
            if _ADDED_DEFINITION.match(line)
        ]
        if len(starts) < 2:
            split.append(hunk)
            continue
        bounds = [0, *starts[1:], len(hunk.body_lines)]
        for start, end in zip(bounds, bounds[1:]):
            body = hunk.body_lines[start:end]
            added = tuple(line for line in body if line.startswith("+") and not line.startswith("+++"))
            removed = tuple(line for line in body if line.startswith("-") and not line.startswith("---"))
            changed = tuple(
                line
                for line in body
                if (line.startswith("+") and not line.startswith("+++"))
                or (line.startswith("-") and not line.startswith("---"))
            )
            symbol, limitation = enclosing_symbol(
                path,
                new_start=hunk.new_start,
                hunk_trailer="",
                head_source=head_source,
                hunk_lines=list(body),
            )
            split.append(
                DiffHunk(
                    hunk_id=hunk.hunk_id,
                    path=hunk.path,
                    header=hunk.header,
                    old_start=hunk.old_start,
                    new_start=hunk.new_start,
                    added_lines=added,
                    removed_lines=removed,
                    changed_lines=changed,
                    enclosing_symbol=symbol,
                    symbol_limitation=limitation,
                    path_kind=hunk.path_kind,
                    surrounding_context=hunk.surrounding_context,
                    body_lines=body,
                    head_source=hunk.head_source,
                )
            )
    numbered: list[DiffHunk] = []
    for index, hunk in enumerate(split, start=1):
        numbered.append(
            DiffHunk(
                hunk_id=f"{normalize_path(path)}#{index}",
                path=hunk.path,
                header=hunk.header,
                old_start=hunk.old_start,
                new_start=hunk.new_start,
                added_lines=hunk.added_lines,
                removed_lines=hunk.removed_lines,
                changed_lines=hunk.changed_lines,
                enclosing_symbol=hunk.enclosing_symbol,
                symbol_limitation=hunk.symbol_limitation,
                path_kind=hunk.path_kind,
                surrounding_context=hunk.surrounding_context,
                body_lines=hunk.body_lines,
                head_source=hunk.head_source,
            )
        )
    return numbered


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


MODULE_LEVEL = "module level"


def enclosing_symbol(
    path: str,
    *,
    new_start: int,
    hunk_trailer: str,
    head_source: str | None,
    hunk_lines: list[str],
) -> tuple[str | None, str | None]:
    """Return the enclosing function or class, or a limitation when unknown."""
    del hunk_trailer  # Card and hunk symbols come from the head file, not @@ text.
    introduced = _introduced_definition(hunk_lines)
    if introduced:
        return introduced, None
    symbol = card_symbol(path, head_source, new_start)
    if symbol and symbol != MODULE_LEVEL:
        return symbol, None
    if symbol == MODULE_LEVEL:
        return None, None
    return None, "enclosing symbol could not be determined"


def card_symbol(path: str, head_source: str | None, line_number: int | None) -> str | None:
    """Enclosing symbol for one head line.

    Returns a function or class name, ``module level``, or None when the
    symbol cannot be determined. Does not guess from diff text.
    """
    if not head_source or line_number is None or line_number < 1:
        return None
    lines = head_source.splitlines()
    if line_number > len(lines):
        return None
    if normalize_path(path).endswith(".py"):
        parsed = _python_card_symbol(head_source, line_number)
        if parsed is not None:
            return parsed
    return _regex_card_symbol(lines, line_number)


def _python_card_symbol(source: str, line_number: int) -> str | None:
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
        return MODULE_LEVEL
    return getattr(best, "name", None)


def _python_enclosing_symbol(source: str, line_number: int) -> str | None:
    symbol = _python_card_symbol(source, line_number)
    if symbol in {None, MODULE_LEVEL}:
        return None
    return symbol


def _regex_card_symbol(lines: list[str], line_number: int) -> str | None:
    if line_number < 1 or line_number > len(lines):
        return None
    current = lines[line_number - 1]
    own = _definition_name(current)
    if own:
        return own
    target_indent = _line_indent(current)
    if not current.strip():
        target_indent = _nearby_indent(lines, line_number)
    if target_indent <= 0:
        return MODULE_LEVEL
    for index in range(line_number - 1, 0, -1):
        text = lines[index - 1]
        if not text.strip():
            continue
        indent = _line_indent(text)
        name = _definition_name(text)
        if name and indent < target_indent:
            return name
        if indent < target_indent:
            if indent == 0:
                return MODULE_LEVEL
            target_indent = indent
    return MODULE_LEVEL


def _nearby_indent(lines: list[str], line_number: int) -> int:
    for index in range(line_number, len(lines) + 1):
        text = lines[index - 1]
        if text.strip():
            return _line_indent(text)
    for index in range(line_number - 1, 0, -1):
        text = lines[index - 1]
        if text.strip():
            return _line_indent(text)
    return 0


def _line_indent(text: str) -> int:
    return len(text) - len(text.lstrip(" \t"))


def _definition_name(text: str) -> str | None:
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


def _nearest_definition(lines: list[str], line_number: int) -> str | None:
    symbol = _regex_card_symbol(lines, line_number)
    if symbol in {None, MODULE_LEVEL}:
        return None
    return symbol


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


def head_lines_for_evidence(hunk: DiffHunk, lines: list[str]) -> list[int | None]:
    """Head line of each evidence line, matched in hunk order."""
    body = list(hunk.body_lines)
    mapped: list[int | None] = []
    if not body:
        return [None] * len(lines)
    cursor = 0
    for target in lines:
        head_line = hunk.new_start
        found: int | None = None
        index = 0
        for raw in body:
            at_head = head_line
            advances = False
            if raw.startswith("-") and not raw.startswith("---"):
                at_head = max(head_line, 1)
            elif raw.startswith("+") and not raw.startswith("+++"):
                advances = True
            elif raw.startswith(" ") or raw == "":
                advances = True
            if index >= cursor and raw == target and (
                raw.startswith("+") or raw.startswith("-")
            ):
                found = at_head
                cursor = index + 1
                break
            if advances:
                head_line += 1
            index += 1
        mapped.append(found)
    return mapped


def head_line_for_evidence(hunk: DiffHunk, evidence_line: str, *, start_at: int = 0) -> int | None:
    """Head line of one changed evidence line, using the hunk body."""
    del start_at
    mapped = head_lines_for_evidence(hunk, [evidence_line])
    return mapped[0] if mapped else None


_IMPORT_LINE = re.compile(
    r"^\s*(?:"
    r"from\s+\S+\s+import\b"
    r"|import\s+\S+"
    r"|export\s+(?:type\s+)?(?:\*|\{|default\b|async\b|function\b|class\b|const\b|let\b|var\b)"
    r"|export\s*\{"
    r")"
)


def is_import_or_export_line(text: str) -> bool:
    stripped = text[1:] if text[:1] in {"+", "-", " "} else text
    return bool(_IMPORT_LINE.match(stripped))


def is_docstring_only_line(path: str, head_source: str | None, line_number: int | None, text: str) -> bool:
    stripped = (text[1:] if text[:1] in {"+", "-", " "} else text).strip()
    if not stripped:
        return False
    if head_source and line_number and normalize_path(path).endswith(".py"):
        marked = _python_docstring_lines(head_source)
        if marked is not None:
            return line_number in marked
    if stripped.startswith(('"""', "'''")) or stripped.endswith(('"""', "'''")):
        return True
    return False


def _python_docstring_lines(source: str) -> set[int] | None:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    lines: set[int] = set()

    def _mark(node: ast.AST) -> None:
        body = getattr(node, "body", None)
        if not body:
            return
        first = body[0]
        if not isinstance(first, ast.Expr):
            return
        value = first.value
        if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
            return
        start = getattr(first, "lineno", None)
        end = getattr(first, "end_lineno", None) or start
        if start is None or end is None:
            return
        lines.update(range(start, end + 1))

    _mark(tree)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            _mark(node)
    return lines


def is_logic_line(path: str, head_source: str | None, line_number: int | None, text: str) -> bool:
    stripped = (text[1:] if text[:1] in {"+", "-", " "} else text).strip()
    if not stripped:
        return False
    if is_import_or_export_line(text):
        return False
    if is_docstring_only_line(path, head_source, line_number, text):
        return False
    # Continuation lines inside a parenthesised import are not logic.
    if head_source and line_number and _inside_import_block(head_source, line_number):
        return False
    return True


def _inside_import_block(source: str, line_number: int) -> bool:
    lines = source.splitlines()
    if line_number < 1 or line_number > len(lines):
        return False
    depth = 0
    started = False
    for index, text in enumerate(lines, start=1):
        code = text.split("#", 1)[0]
        if not started and _IMPORT_LINE.match(code):
            started = True
            depth = code.count("(") - code.count(")")
            if index == line_number:
                return True
            if depth <= 0:
                started = False
            continue
        if started:
            depth += code.count("(") - code.count(")")
            if index == line_number:
                return True
            if depth <= 0:
                started = False
    return False


def prefer_logic_lines(
    path: str,
    head_source: str | None,
    hunk: DiffHunk,
    lines: list[str],
    *,
    criterion_has_logic: bool,
) -> list[str]:
    if not criterion_has_logic:
        return list(lines)
    kept: list[str] = []
    for line, head_line in zip(lines, head_lines_for_evidence(hunk, lines), strict=True):
        if is_logic_line(path, head_source or hunk.head_source, head_line, line):
            kept.append(line)
    return kept


def split_evidence_by_symbol(
    hunk: DiffHunk,
    lines: list[str],
    *,
    head_source: str | None = None,
) -> list[tuple[str | None, list[str]]]:
    """Split one excerpt so each piece has a single enclosing symbol."""
    source = head_source or hunk.head_source
    groups: list[tuple[str | None, list[str]]] = []
    for line, head_line in zip(lines, head_lines_for_evidence(hunk, lines), strict=True):
        symbol = card_symbol(hunk.path, source, head_line)
        if groups and groups[-1][0] == symbol:
            groups[-1][1].append(line)
        else:
            groups.append((symbol, [line]))
    return groups
