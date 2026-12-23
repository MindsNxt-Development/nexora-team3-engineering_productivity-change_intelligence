"""Detect hunks that only move or rename existing code.

A non-test hunk is behaviour-preserving when every significant line it adds
was removed elsewhere in the pull request and every significant line it
removes was added elsewhere, after applying the renames the pull request
itself declares (a definition removed and re-added under a new name with the
same signature). Imports, comments, blank lines and lone string literals are
not significant.

The detector also recognises:
- import-only changes,
- definitions moved to another file, including a move that also renames,
- call-site updates that only follow a renamed or moved callee or a renamed
  parameter.
"""

from __future__ import annotations

import ast
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import replace

from app.change_intelligence.analysis.hunk_inventory import (
    DiffHunk,
    is_import_or_export_line,
)
from app.change_intelligence.analysis.hunk_scope_verdict import (
    HunkAttribution,
    is_test_file_path,
)

BEHAVIOUR_PRESERVING_REASON = (
    "the hunk only moves or renames code that exists elsewhere in this pull request "
    "(behaviour-preserving), which is not contribution"
)

_DECLARATION = re.compile(
    r"^(?P<lead>(?:export\s+)?(?:async\s+)?(?:def|class|function|func|fn)\s+)"
    r"(?P<name>[A-Za-z_]\w*)(?P<rest>.*)$"
)
_COMMENT = re.compile(r"^(?:#|//|/\*|\*)")
_STRING_ONLY = re.compile(r"""^[rbuf]{0,2}(?:\"\"\"|'''|"|').*$""", re.IGNORECASE)
_PUNCTUATION_ONLY = re.compile(r"^[\s()\[\]{},;:]*$")


def _bare(line: str) -> str:
    text = line[1:] if line[:1] in {"+", "-"} else line
    return " ".join(text.split())


def _significant(line: str) -> str | None:
    bare = _bare(line)
    if (
        not bare
        or _PUNCTUATION_ONLY.match(bare)
        or _COMMENT.match(bare)
        or _STRING_ONLY.match(bare)
        or is_import_or_export_line(bare)
    ):
        return None
    return bare


def declared_renames(hunks: Iterable[DiffHunk]) -> dict[str, str]:
    """Old→new names of definitions removed and re-added with the same signature in one file."""
    removed: dict[str, dict[str, str]] = {}
    added: dict[str, dict[str, str]] = {}
    for hunk in hunks:
        for lines, store in ((hunk.removed_lines, removed), (hunk.added_lines, added)):
            for line in lines:
                match = _DECLARATION.match(_bare(line))
                if match:
                    key = match.group("lead") + "\0" + match.group("rest")
                    store.setdefault(hunk.path, {}).setdefault(key, match.group("name"))
    renames: dict[str, str] = {}
    for path, old_by_key in removed.items():
        new_by_key = added.get(path, {})
        for key, old in old_by_key.items():
            new = new_by_key.get(key)
            if new and new != old:
                renames[old] = new
    # A definition moved to another file under a new name, with the same signature.
    removed_anywhere: dict[str, set[str]] = {}
    added_anywhere: dict[str, set[str]] = {}
    for store, target in ((removed, removed_anywhere), (added, added_anywhere)):
        for by_key in store.values():
            for key, name in by_key.items():
                target.setdefault(key, set()).add(name)
    for key, olds in removed_anywhere.items():
        news = added_anywhere.get(key) or set()
        if len(olds) == 1 and len(news) == 1:
            old = next(iter(olds))
            new = next(iter(news))
            if old != new and old not in renames and new not in renames.values():
                renames[old] = new
    renames.update(_parameter_renames(hunks, renames))
    return renames


_PARAM = re.compile(r"^\*{0,2}([A-Za-z_]\w*)")


def _split_params(text: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    for char in text:
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        if char == "," and depth == 0:
            parts.append("".join(current).strip())
            current = []
            continue
        current.append(char)
    tail = "".join(current).strip()
    if tail:
        parts.append(tail)
    return [part for part in parts if part]


def _parameter_renames(hunks: Iterable[DiffHunk], renames: dict[str, str]) -> dict[str, str]:
    """Parameter names renamed in place on a definition whose name is unchanged or renamed."""
    removed: dict[str, list[str]] = {}
    added: dict[str, list[str]] = {}
    for hunk in hunks:
        for lines, store in ((hunk.removed_lines, removed), (hunk.added_lines, added)):
            for line in lines:
                match = _DECLARATION.match(_bare(line))
                if not match:
                    continue
                rest = match.group("rest").strip()
                if not rest.startswith("(") or ")" not in rest:
                    continue
                params = _split_params(rest[1 : rest.rfind(")")])
                names = []
                for param in params:
                    found = _PARAM.match(param)
                    if found:
                        names.append(found.group(1))
                store[match.group("name")] = names
    found_renames: dict[str, str] = {}
    for old_name, old_params in removed.items():
        new_name = renames.get(old_name, old_name)
        new_params = added.get(new_name)
        if new_params is None or len(new_params) != len(old_params):
            continue
        for old, new in zip(old_params, new_params):
            if old != new and old not in renames and old not in {"self", "cls"}:
                found_renames[old] = new
    return found_renames


def _parse_statement(text: str) -> ast.AST | None:
    for candidate in (text, text + "\n    pass"):
        try:
            return ast.parse(candidate)
        except SyntaxError:
            continue
    return None


def _call_callee(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


class _CallSiteNormaliser(ast.NodeTransformer):
    """Rewrite renamed identifiers and equivalent call-site argument forms."""

    def __init__(self, renames: dict[str, str]) -> None:
        self.renames = renames

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        self.generic_visit(node)
        node.name = self.renames.get(node.name, node.name)
        return node

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        self.generic_visit(node)
        node.name = self.renames.get(node.name, node.name)
        return node

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.AST:
        self.generic_visit(node)
        node.name = self.renames.get(node.name, node.name)
        return node

    def visit_Name(self, node: ast.Name) -> ast.AST:
        node.id = self.renames.get(node.id, node.id)
        return node

    def visit_Attribute(self, node: ast.Attribute) -> ast.AST:
        self.generic_visit(node)
        node.attr = self.renames.get(node.attr, node.attr)
        return node

    def visit_keyword(self, node: ast.keyword) -> ast.AST:
        self.generic_visit(node)
        if node.arg is not None:
            node.arg = self.renames.get(node.arg, node.arg)
        return node

    def visit_arg(self, node: ast.arg) -> ast.AST:
        self.generic_visit(node)
        node.arg = self.renames.get(node.arg, node.arg)
        return node

    def visit_Call(self, node: ast.Call) -> ast.AST:
        self.generic_visit(node)
        # Keyword arguments are unordered. Sorting them ignores call-site reordering
        # of named arguments without treating a changed value as equivalent.
        node.keywords = sorted(node.keywords, key=lambda item: item.arg or "")
        return node


def _normal_statement(text: str, renames: dict[str, str]) -> str:
    renamed = _rename(text, renames)
    tree = _parse_statement(renamed)
    if tree is None:
        return renamed
    tree = _CallSiteNormaliser(renames).visit(tree)
    return ast.dump(tree)


def _call_site_update(old: str, new: str, renames: dict[str, str]) -> bool:
    """True when two lines are the same statement after a call-site update."""
    old_norm = _normal_statement(old, renames)
    new_norm = _normal_statement(new, {})
    if old_norm == new_norm:
        return True
    old_tree = _parse_statement(_rename(old, renames))
    new_tree = _parse_statement(new)
    if old_tree is None or new_tree is None:
        return False
    old_calls = [node for node in ast.walk(old_tree) if isinstance(node, ast.Call)]
    new_calls = [node for node in ast.walk(new_tree) if isinstance(node, ast.Call)]
    if not old_calls or len(old_calls) != len(new_calls):
        return False
    for left, right in zip(old_calls, new_calls):
        if _call_callee(left.func) != _call_callee(right.func):
            return False
        left_values = sorted(ast.dump(item) for item in [*left.args, *(kw.value for kw in left.keywords)])
        right_values = sorted(ast.dump(item) for item in [*right.args, *(kw.value for kw in right.keywords)])
        if left_values != right_values:
            return False
        # Same callee and the same argument expressions: the call site only
        # changed how those arguments are passed.
        left.args = []
        left.keywords = []
        right.args = []
        right.keywords = []
    return ast.dump(old_tree) == ast.dump(new_tree)


def _paired_call_site_updates(added: Counter[str], removed: Counter[str], renames: dict[str, str]) -> bool:
    leftover_added = list((added - removed).elements())
    leftover_removed = list((removed - added).elements())
    if not leftover_added and not leftover_removed:
        return True
    if len(leftover_added) != len(leftover_removed):
        return False
    remaining = list(leftover_added)
    for old in leftover_removed:
        match = next(
            (index for index, new in enumerate(remaining) if _call_site_update(old, new, {})),
            None,
        )
        if match is None:
            return False
        remaining.pop(match)
    return not remaining


def _only_imports_or_trivia(hunk: DiffHunk) -> bool:
    changed = [*hunk.added_lines, *hunk.removed_lines]
    if not changed:
        return False
    saw_import = False
    for line in changed:
        bare = _bare(line)
        if not bare or _PUNCTUATION_ONLY.match(bare) or _COMMENT.match(bare) or _STRING_ONLY.match(bare):
            continue
        if is_import_or_export_line(bare):
            saw_import = True
            continue
        return False
    return saw_import


def _rename(text: str, renames: dict[str, str]) -> str:
    if not renames:
        return text
    pattern = re.compile(r"\b(" + "|".join(map(re.escape, renames)) + r")\b")
    return pattern.sub(lambda match: renames[match.group(1)], text)


def behaviour_preserving_hunks(hunks: list[DiffHunk]) -> set[str]:
    """Ids of non-test hunks whose changes only move or rename existing code."""
    source = [hunk for hunk in hunks if not is_test_file_path(hunk.path, hunk.path_kind)]
    renames = declared_renames(source)
    added_by_hunk: dict[str, Counter[str]] = {}
    removed_by_hunk: dict[str, Counter[str]] = {}
    all_added: Counter[str] = Counter()
    all_removed: Counter[str] = Counter()
    for hunk in source:
        added = Counter(item for line in hunk.added_lines if (item := _significant(line)))
        removed = Counter(
            _rename(item, renames)
            for line in hunk.removed_lines
            if (item := _significant(line))
        )
        added_by_hunk[hunk.hunk_id] = added
        removed_by_hunk[hunk.hunk_id] = removed
        all_added.update(added)
        all_removed.update(removed)
    preserving: set[str] = set()
    for hunk in source:
        added = added_by_hunk[hunk.hunk_id]
        removed = removed_by_hunk[hunk.hunk_id]
        if not added and not removed:
            if _only_imports_or_trivia(hunk):
                preserving.add(hunk.hunk_id)
            continue
        moved_in = all(all_removed[line] >= count for line, count in added.items())
        moved_out = all(all_added[line] >= count for line, count in removed.items())
        if moved_in and moved_out:
            preserving.add(hunk.hunk_id)
            continue
        # Call-site updates: the same callee and the same argument values, passed
        # in an updated form.
        if _paired_call_site_updates(added, removed, renames) and _call_site_only(added, removed):
            preserving.add(hunk.hunk_id)
    return preserving


def _call_site_only(added: Counter[str], removed: Counter[str]) -> bool:
    leftover_added = list((added - removed).elements())
    leftover_removed = list((removed - added).elements())
    if not leftover_added or len(leftover_added) != len(leftover_removed):
        return False
    return all("(" in line for line in [*leftover_added, *leftover_removed])


def _normalised_symbol(source: str, renames: dict[str, str]) -> str | None:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None

    class _Strip(ast.NodeTransformer):
        def visit_Import(self, node: ast.Import) -> None:
            return None

        def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
            return None

    tree = _Strip().visit(tree)
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if isinstance(body, list) and body:
            first = body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                node.body = body[1:]
    tree = _CallSiteNormaliser(renames).visit(tree)
    return ast.dump(tree)


def symbol_behaviour_preserving(base_symbol: str, head_symbol: str, renames: dict[str, str]) -> bool:
    """True when one symbol's own change is only a rename, move, import, or call-site update."""
    if not base_symbol or not head_symbol:
        return False
    before = _normalised_symbol(base_symbol, renames)
    after = _normalised_symbol(head_symbol, {})
    if before is None or after is None:
        return False
    if before == after:
        return True
    # The definition's own name may have been renamed.
    try:
        base_tree = ast.parse(base_symbol)
        head_tree = ast.parse(head_symbol)
    except SyntaxError:
        return False
    base_def = next((n for n in base_tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))), None)
    head_def = next((n for n in head_tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))), None)
    if base_def is not None and head_def is not None and base_def.name != head_def.name:
        local = dict(renames)
        local[base_def.name] = head_def.name
        return _normalised_symbol(base_symbol, local) == after
    return False


def moved_definition(base_symbol: str, other_sources: Iterable[str], renames: dict[str, str]) -> bool:
    """True when a removed definition reappears, unchanged, in another source."""
    before = _normalised_symbol(base_symbol, renames)
    if before is None:
        return False
    for source in other_sources:
        try:
            tree = ast.parse(source or "")
        except SyntaxError:
            continue
        for node in tree.body:
            candidate = ast.get_source_segment(source, node)
            if candidate is None:
                continue
            if _normalised_symbol(candidate, {}) == before:
                return True
    return False


def veto_behaviour_preserving(
    attributions: list[HunkAttribution], preserving: set[str]
) -> tuple[list[HunkAttribution], list[dict[str, str]]]:
    """Judged implements/supports on a behaviour-preserving hunk becomes unrelated (recorded)."""
    rows: list[HunkAttribution] = []
    notes: list[dict[str, str]] = []
    for item in attributions:
        if item.judged and item.hunk_id in preserving and item.role in {"implements", "supports"}:
            notes.append(
                {
                    "hunk_id": item.hunk_id,
                    "from_role": item.role,
                    "to_role": "unrelated",
                    "reason": BEHAVIOUR_PRESERVING_REASON,
                }
            )
            rows.append(
                replace(item, role="unrelated", serves_criteria=(), evidence_by_criterion=())
            )
        else:
            rows.append(item)
    return rows, notes
