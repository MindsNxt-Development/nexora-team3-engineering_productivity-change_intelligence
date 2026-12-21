"""Head bodies of repository functions called by pull-request hunks (one hop).

Lets the fulfilment judge see what a called helper actually does instead of
assuming it from its name. Python sources only; bounded by a character budget.
"""

from __future__ import annotations

import ast
import builtins
import keyword
import re
from dataclasses import dataclass
from typing import Any

from app.change_intelligence.analysis.hunk_inventory import normalize_path, path_kind

_CALL = re.compile(r"(?<![\w])([A-Za-z_]\w*)\s*\(")
_DEFINED = re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_]\w*)")
_IGNORED = frozenset(dir(builtins)) | frozenset(keyword.kwlist)

DEFAULT_MAX_CHARS = 8000
DEFAULT_MAX_BODY_CHARS = 3000
_MAX_DEFINITIONS_PER_NAME = 2


@dataclass(frozen=True)
class FunctionDefinition:
    path: str
    name: str
    qualified_name: str
    body: str


def function_definitions(sources: dict[str, str]) -> dict[str, list[FunctionDefinition]]:
    """Index module-level functions and methods of non-test Python sources by name."""
    index: dict[str, list[FunctionDefinition]] = {}
    for raw_path in sorted(sources):
        path = normalize_path(raw_path)
        source = sources[raw_path]
        if not path.endswith(".py") or path_kind(path) == "test" or not source:
            continue
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue
        lines = source.splitlines()
        for owner, node in _functions(tree):
            start = min(
                [node.lineno, *(item.lineno for item in node.decorator_list)]
            )
            body = "\n".join(lines[start - 1 : node.end_lineno or node.lineno])
            index.setdefault(node.name, []).append(
                FunctionDefinition(
                    path=path,
                    name=node.name,
                    qualified_name=f"{owner}.{node.name}" if owner else node.name,
                    body=body,
                )
            )
    return index


def _functions(tree: ast.Module):
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            yield None, node
        elif isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef):
                    yield node.name, item


def called_names(changed_lines: list[str]) -> list[str]:
    """Names called on added lines, excluding builtins and functions defined there."""
    added = [
        line[1:] if line.startswith("+") else line
        for line in changed_lines
        if not line.startswith("-")
    ]
    defined = {match.group(1) for line in added if (match := _DEFINED.match(line))}
    names: list[str] = []
    for line in added:
        if _DEFINED.match(line):
            continue
        code = line.split("#", 1)[0]
        for match in _CALL.finditer(code):
            name = match.group(1)
            if name in _IGNORED or name in defined:
                continue
            names.append(name)
    return list(dict.fromkeys(names))


def callee_bodies(
    hunk_payloads: list[dict[str, Any]],
    sources: dict[str, str],
    *,
    index: dict[str, list[FunctionDefinition]] | None = None,
    max_chars: int = DEFAULT_MAX_CHARS,
    max_body_chars: int = DEFAULT_MAX_BODY_CHARS,
) -> list[dict[str, Any]]:
    """Bodies of repository functions the given hunks call, within ``max_chars``.

    A function the hunk itself encloses is skipped (its code is the hunk).
    Bodies longer than ``max_body_chars`` are cut and marked ``truncated``.
    """
    definitions = index if index is not None else function_definitions(sources)
    result: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    remaining = max_chars
    for payload in hunk_payloads:
        enclosing = str(payload.get("enclosing_symbol") or "").rsplit(".", 1)[-1]
        for name in called_names(list(payload.get("changed_lines") or [])):
            if name == enclosing:
                continue
            for definition in definitions.get(name, [])[:_MAX_DEFINITIONS_PER_NAME]:
                key = (definition.path, definition.qualified_name)
                if key in seen:
                    continue
                seen.add(key)
                body = definition.body
                truncated = len(body) > max_body_chars
                if truncated:
                    body = body[:max_body_chars]
                if len(body) > remaining:
                    continue
                remaining -= len(body)
                result.append(
                    {
                        "path": definition.path,
                        "function": definition.qualified_name,
                        "head_body": body,
                        "truncated": truncated,
                    }
                )
    return result
