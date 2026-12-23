"""Which acceptance-criterion values are derived from a pull request's changes.

The cross-task judge names the value in each affected criterion. This module
checks that claim against a forward data-flow of the repository: a named
value is kept only when it is derived from a changed field or symbol.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from typing import Any

_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_UNITS = frozenset({"day", "hour"})
_QUANTITY = re.compile(r"\b(?:number|count|amount)\s+of\s+([A-Za-z]+)\b", re.IGNORECASE)
_FILTERED_TYPES = frozenset(
    {"possibly_impacted", "behaviour_change", "regression_risk", "conflict_risk"}
)
_GENERIC = frozenset(
    {
        "self",
        "cls",
        "id",
        "item",
        "value",
        "data",
        "result",
        "key",
        "name",
        "store",
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "are",
        "each",
        "its",
        "into",
        "when",
        "than",
        "then",
        "only",
        "also",
        "show",
        "display",
        "list",
        "statement",
        "report",
        "message",
        "request",
        "leave",
        "employee",
        "ticket",
        "task",
        "day",
        "start",
        "end",
        "today",
        "reason",
        "body",
        "subject",
        "at",
    }
)
_ALIASES = {
    "hashtag": "tag",
    "hashtags": "tag",
}


def _is_test_path(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return (
        path.startswith("tests/")
        or "/tests/" in path
        or name.startswith("test_")
        or name == "__main__.py"
    )


def _stem(word: str) -> str:
    word = word.casefold()
    if word in _ALIASES:
        return _ALIASES[word]
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("ing") and len(word) > 5:
        base = word[:-3]
        if len(base) >= 2 and base[-1] == base[-2]:
            base = base[:-1]
        return base
    if word.endswith("ed") and len(word) > 4:
        return word[:-2]
    if word.endswith("es") and len(word) > 4:
        return word[:-2]
    if word.endswith("s") and len(word) > 3 and not word.endswith("ss"):
        return word[:-1]
    return word


def _parts(name: str) -> tuple[str, ...]:
    pieces: list[str] = []
    for part in re.split(r"[_\-\s]+", name.strip("_")):
        for piece in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", part) or (
            [part] if part else []
        ):
            pieces.append(_stem(piece))
    return tuple(piece for piece in pieces if piece)


def _tokens(text: str) -> list[str]:
    return [
        _stem(word)
        for word in re.findall(r"[A-Za-z0-9]+", (text or "").replace("-", " "))
    ]


@dataclass
class DependencyIndex:
    roots: set[str] = field(default_factory=set)
    derived: dict[str, set[str]] = field(default_factory=dict)
    known: set[str] = field(default_factory=set)
    modified_fields: set[str] = field(default_factory=set)
    stored_fields: set[str] = field(default_factory=set)
    changed_functions: set[str] = field(default_factory=set)
    available: bool = False

    def depends(self, name: str) -> bool:
        return name in self.derived

    def origins(self, name: str) -> set[str]:
        return set(self.derived.get(name) or ())


def _call_name(node: ast.Call) -> str | None:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _side_lines(patch: str | None, marker: str) -> list[str]:
    prefix = marker * 3
    return [
        line[1:]
        for line in (patch or "").splitlines()
        if line.startswith(marker) and not line.startswith(prefix)
    ]


def _head_changed_lines(patch: str | None) -> set[int]:
    changed: set[int] = set()
    head = 0
    active = False
    for line in (patch or "").splitlines():
        if line.startswith("@@"):
            match = re.search(r"\+(\d+)", line)
            head = int(match.group(1)) if match else 0
            active = True
            continue
        if not active:
            continue
        if line.startswith("+") and not line.startswith("+++"):
            changed.add(head)
            head += 1
        elif line.startswith("-") and not line.startswith("---"):
            changed.add(max(head, 1))
        else:
            head += 1
    return changed


def _targets(node: ast.AST) -> set[str]:
    found: set[str] = set()
    if isinstance(node, ast.Name):
        found.add(node.id)
    elif isinstance(node, ast.Attribute):
        found.add(node.attr)
    elif isinstance(node, (ast.Tuple, ast.List)):
        for elt in node.elts:
            found |= _targets(elt)
    elif isinstance(node, ast.Subscript):
        found |= _targets(node.value)
    return found


def _stores(name: str) -> bool:
    return name.startswith(("add_", "store_", "save_", "put_", "insert_"))


def _entirely_added(node: ast.AST, changed_lines: set[int]) -> bool:
    start = getattr(node, "lineno", 0)
    end = getattr(node, "end_lineno", start) or start
    body = set(range(start, end + 1))
    return bool(body) and body <= changed_lines


def build_dependency_index(
    sources: dict[str, str],
    patches: dict[str, str],
    symbols: list[dict[str, Any]] | None = None,
) -> DependencyIndex:
    """Forward data-flow from changed fields and changed functions."""
    trees: dict[str, ast.Module] = {}
    for path, source in sources.items():
        if not path.endswith(".py") or not source or _is_test_path(path):
            continue
        try:
            trees[path] = ast.parse(source)
        except SyntaxError:
            continue
    if not trees:
        return DependencyIndex()

    owners: dict[str, str] = {}
    classes: set[str] = set()
    functions: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
    known: set[str] = set()
    for tree in trees.values():
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                classes.add(node.name)
                known.add(node.name)
                for stmt in node.body:
                    if isinstance(stmt, ast.AnnAssign) and isinstance(
                        stmt.target, ast.Name
                    ):
                        owners[stmt.target.id] = node.name
                        known.add(stmt.target.id)
                    elif isinstance(
                        stmt, (ast.FunctionDef, ast.AsyncFunctionDef)
                    ) and any(
                        isinstance(dec, ast.Name) and dec.id == "property"
                        for dec in stmt.decorator_list
                    ):
                        owners[stmt.name] = node.name
                        known.add(stmt.name)
                for stmt in node.body:
                    if isinstance(stmt, ast.Assign):
                        for target in stmt.targets:
                            if isinstance(target, ast.Name) and target.id.isupper():
                                known.add(target.id.lower())
                                if isinstance(stmt.value, ast.Constant) and isinstance(
                                    stmt.value.value, str
                                ):
                                    known.add(stmt.value.value)
            elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                functions[node.name] = node
                known.add(node.name)
            elif isinstance(node, ast.Dict):
                for key in node.keys:
                    if (
                        isinstance(key, ast.Constant)
                        and isinstance(key.value, str)
                        and _IDENT.fullmatch(key.value)
                    ):
                        known.add(key.value)

    roots: set[str] = set()
    modified_fields: set[str] = set()
    added_functions: set[str] = set()
    for item in symbols or []:
        path = str(item.get("path") or "")
        if _is_test_path(path):
            continue
        name = str(item.get("name") or "").split(".")[-1]
        if (
            name
            and str(item.get("kind") or "") in {"modified", "added", "deleted"}
            and (name in functions or name in owners)
        ):
            roots.add(name)

    for path, patch in patches.items():
        if path not in trees:
            continue
        changed_lines = _head_changed_lines(patch)
        tree = trees[path]
        removed_fields: set[str] = set()
        added_fields: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                for stmt in node.body:
                    if (
                        isinstance(stmt, ast.AnnAssign)
                        and isinstance(stmt.target, ast.Name)
                        and stmt.lineno in changed_lines
                    ):
                        roots.add(stmt.target.id)
                        added_fields.add(stmt.target.id)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                end = getattr(node, "end_lineno", node.lineno) or node.lineno
                if any(node.lineno <= line <= end for line in changed_lines):
                    roots.add(node.name)
                    if _entirely_added(node, changed_lines):
                        added_functions.add(node.name)
        for line in _side_lines(patch, "-"):
            match = re.match(r"^\s*([A-Za-z_]\w*)\s*:\s*", line)
            if match and match.group(1) in owners:
                roots.add(match.group(1))
                removed_fields.add(match.group(1))
        modified_fields |= removed_fields & added_fields

    # A newly added function is a root only through the fields it writes.
    for name in added_functions:
        roots.discard(name)
        func = functions[name]
        for child in ast.walk(func):
            if isinstance(child, ast.Call) and _call_name(child) in classes:
                callee = _call_name(child) or ""
                for keyword in child.keywords:
                    if keyword.arg and owners.get(keyword.arg) == callee and keyword.arg in roots:
                        roots.add(keyword.arg)
    derived: dict[str, set[str]] = {name: {name} for name in roots}

    def mark(name: str, origins: set[str]) -> bool:
        if not name or not origins:
            return False
        bucket = derived.setdefault(name, set())
        before = len(bucket)
        bucket |= origins
        return len(bucket) != before

    def expr_origins(node: ast.AST | None, local: dict[str, set[str]]) -> set[str]:
        found: set[str] = set()
        if node is None:
            return found
        if isinstance(node, ast.Name):
            if node.id in local:
                return set(local[node.id])
            if node.id in derived and (node.id in owners or node.id in functions):
                return set(derived[node.id])
            return found
        if isinstance(node, ast.Attribute):
            if node.attr in derived and node.attr in owners:
                found |= derived[node.attr]
            return found
        if isinstance(node, ast.Call):
            callee = _call_name(node)
            if callee and callee in functions and callee in derived:
                found |= derived[callee]
            if callee and callee in classes and callee in derived:
                found |= derived[callee]
            for child in [*node.args, *[keyword.value for keyword in node.keywords]]:
                found |= expr_origins(child, local)
            if isinstance(node.func, ast.Attribute) and callee not in functions:
                found |= expr_origins(node.func.value, local)
            return found
        if isinstance(node, ast.Lambda):
            return expr_origins(node.body, local)
        for child in ast.iter_child_nodes(node):
            found |= expr_origins(child, local)
        return found

    # Status members used by a changed producer are values of the objects it handles.
    for tree in trees.values():
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            members = {
                target.id
                for stmt in node.body
                if isinstance(stmt, ast.Assign)
                for target in stmt.targets
                if isinstance(target, ast.Name) and target.id.isupper()
            }
            if not members:
                continue
            for func_name in roots:
                func = functions.get(func_name)
                if func is None:
                    continue
                used = {
                    child.attr
                    for child in ast.walk(func)
                    if isinstance(child, ast.Attribute) and child.attr in members
                }
                for member in used:
                    mark(member.lower(), derived[func_name])
                    known.add(member.lower())

    # A changed producer derives the stored fields it writes.
    for func_name, func in functions.items():
        if func_name not in roots:
            continue
        for child in ast.walk(func):
            if isinstance(child, ast.Call) and _call_name(child) in classes:
                callee = _call_name(child) or ""
                for keyword in child.keywords:
                    if keyword.arg and owners.get(keyword.arg) == callee:
                        mark(keyword.arg, derived[func_name])
            if isinstance(child, ast.Assign):
                for target in child.targets:
                    if isinstance(target, ast.Attribute) and target.attr in owners:
                        mark(target.attr, derived[func_name])

    for _ in range(6):
        moved = False
        for func_name, func in functions.items():
            local: dict[str, set[str]] = {}
            params = [arg.arg for arg in func.args.args]
            for param in params:
                if param in roots and param in owners:
                    local[param] = set(derived.get(param) or ())
            for stmt in ast.walk(func):
                if isinstance(stmt, ast.Assign):
                    origins = expr_origins(stmt.value, local)
                    if origins:
                        for target in stmt.targets:
                            for name in _targets(target):
                                local[name] = local.get(name, set()) | origins
                                if not name.startswith("__"):
                                    moved |= mark(name, origins)
                            if isinstance(stmt.value, ast.Dict):
                                for key, value in zip(
                                    stmt.value.keys, stmt.value.values
                                ):
                                    if (
                                        isinstance(key, ast.Constant)
                                        and isinstance(key.value, str)
                                        and _IDENT.fullmatch(key.value)
                                    ):
                                        key_origins = expr_origins(value, local)
                                        if key_origins:
                                            known.add(key.value)
                                            moved |= mark(key.value, key_origins)
                elif isinstance(stmt, ast.AugAssign):
                    origins = expr_origins(stmt.value, local)
                    if origins:
                        for name in _targets(stmt.target):
                            local[name] = local.get(name, set()) | origins
                            moved |= mark(name, origins)
                elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
                    origins = expr_origins(stmt.value, local)
                    if origins:
                        for name in _targets(stmt.target):
                            local[name] = local.get(name, set()) | origins
                            moved |= mark(name, origins)
                elif isinstance(stmt, (ast.For, ast.AsyncFor, ast.comprehension)):
                    origins = expr_origins(stmt.iter, local)
                    if origins:
                        for name in _targets(stmt.target):
                            local[name] = local.get(name, set()) | origins
                elif isinstance(stmt, ast.Return) and stmt.value is not None:
                    origins = expr_origins(stmt.value, local)
                    if origins and func_name not in classes:
                        moved |= mark(func_name, origins)
                    if isinstance(stmt.value, ast.Dict):
                        for key, value in zip(stmt.value.keys, stmt.value.values):
                            if (
                                isinstance(key, ast.Constant)
                                and isinstance(key.value, str)
                                and _IDENT.fullmatch(key.value)
                            ):
                                key_origins = expr_origins(value, local)
                                if key_origins:
                                    known.add(key.value)
                                    moved |= mark(key.value, key_origins)
                elif isinstance(stmt, ast.Call):
                    callee = _call_name(stmt)
                    if callee in classes:
                        for keyword in stmt.keywords:
                            if keyword.arg and keyword.arg in owners:
                                origins = expr_origins(keyword.value, local)
                                if origins:
                                    moved |= mark(keyword.arg, origins)
                    elif (
                        callee
                        and callee in functions
                        and isinstance(stmt.func, ast.Attribute)
                        and _stores(callee)
                    ):
                        origins: set[str] = set()
                        for arg in stmt.args:
                            origins |= expr_origins(arg, local)
                        if origins:
                            for inner in ast.walk(functions[callee]):
                                if isinstance(inner, ast.Assign):
                                    for target in inner.targets:
                                        if isinstance(
                                            target, ast.Subscript
                                        ) and isinstance(target.value, ast.Attribute):
                                            moved |= mark(target.value.attr, origins)
        if not moved:
            break

    return DependencyIndex(
        roots=roots,
        derived=derived,
        known=known | set(derived),
        modified_fields=modified_fields,
        stored_fields=set(owners),
        changed_functions={name for name in roots if name in functions},
        available=True,
    )


def named_values(criterion: str, index: DependencyIndex) -> list[str]:
    """Specific values or fields named by this criterion."""
    text = criterion or ""
    tokens = _tokens(text)
    found: list[str] = []
    covered = [False] * len(tokens)

    def take(start: int, size: int, name: str) -> None:
        if start < 0 or size <= 0 or start + size > len(tokens):
            return
        if any(covered[start : start + size]):
            return
        for offset in range(size):
            covered[start + offset] = True
        if name not in found:
            found.append(name)

    position = 0
    for word in re.findall(r"[A-Za-z_][A-Za-z0-9_]*(?:-[A-Za-z0-9_]+)*", text):
        parts = _parts(word)
        if "-" in word:
            name = word.casefold().replace("-", "_")
            matched = next(
                (known for known in index.known if _parts(known) == parts), None
            )
            take(position, len(parts), matched or name)
            nxt = position + len(parts)
            if nxt < len(tokens) and tokens[nxt] in _UNITS:
                covered[nxt] = True
        position += len(parts)

    for match in _QUANTITY.finditer(text):
        unit = _stem(match.group(1))
        if unit not in _UNITS:
            continue
        fields = [
            name
            for name in index.known
            if len(_parts(name)) >= 2
            and _parts(name)[-1] == unit
            and name[:1].islower()
            and not name.startswith("is_")
        ]
        dependent_fields = [name for name in fields if index.depends(name)]
        pool = dependent_fields or fields
        if not pool:
            continue
        modified = [name for name in pool if name in index.modified_fields]
        stored = [name for name in pool if name in index.stored_fields]
        rooted = [name for name in pool if name in index.roots]
        name = sorted(modified or stored or rooted or pool)[0]
        start = len(_tokens(text[: match.start(1)]))
        take(start, 1, name)

    # A changed function's own action, named by the criterion, is that behaviour.
    for name in sorted(index.roots):
        parts = _parts(name)
        if len(parts) < 2:
            continue
        action = parts[0]
        if action in _GENERIC or len(action) < 4:
            continue
        for start, token in enumerate(tokens):
            if token == action and not covered[start]:
                take(start, 1, name)

    candidates: list[tuple[tuple[str, ...], str]] = []
    for name in index.known:
        parts = _parts(name)
        if not parts:
            continue
        if len(parts) == 1 and (parts[0] in _GENERIC or len(parts[0]) < 3):
            continue
        if name[:1].isupper() and len(parts) >= 1:
            # Class names are matched only through their own multi-part names.
            pass
        candidates.append((parts, name))
    candidates.sort(key=lambda item: (-len(item[0]), item[1]))
    for parts, name in candidates:
        size = len(parts)
        for start in range(0, len(tokens) - size + 1):
            if tuple(tokens[start : start + size]) == parts:
                take(start, size, name)
    return found


def criterion_dependency(
    criterion: str, index: DependencyIndex
) -> tuple[str, list[str]]:
    named = named_values(criterion, index)
    dependent = [name for name in named if index.depends(name)]
    return (dependent[0] if dependent else ""), named


def _stated(item: dict[str, Any], criterion: str) -> str:
    stated = str(item.get("affected_value") or "").strip()
    if not stated:
        return ""
    criterion_tokens = _tokens(criterion)
    stated_tokens = _tokens(stated)
    size = len(stated_tokens)
    if not size:
        return ""
    for start in range(0, len(criterion_tokens) - size + 1):
        if criterion_tokens[start : start + size] == stated_tokens:
            return stated
    return ""


def _criterion_phrase(criterion: str, name: str) -> str:
    """Return the criterion's own wording for a named value."""
    quantity = _QUANTITY.search(criterion or "")
    if (
        quantity
        and _stem(quantity.group(1)) in _UNITS
        and _parts(name)[-1:] == (_stem(quantity.group(1)),)
    ):
        return quantity.group(0)
    words = re.findall(r"[A-Za-z_][A-Za-z0-9_]*(?:-[A-Za-z0-9_]+)*", criterion or "")
    wanted = _parts(name)
    size = len(wanted)
    for start in range(0, len(words) - size + 1):
        span = words[start : start + size]
        if tuple(part for word in span for part in _parts(word)) == wanted:
            phrase = " ".join(span)
            nxt = start + size
            if (
                nxt < len(words)
                and _stem(words[nxt]) in _UNITS
                and wanted[-1] not in _UNITS
            ):
                phrase = f"{phrase} {words[nxt]}"
            return phrase
    if wanted:
        for start, word in enumerate(words):
            if _stem(word) == wanted[0] and wanted[0] not in _GENERIC:
                phrase = word
                nxt = start + 1
                if nxt < len(words) and _stem(words[nxt]) in _UNITS:
                    phrase = f"{phrase} {words[nxt]}"
                return phrase
    return name.lstrip("_").replace("_", " ")


def _fallback_value(criterion: str, index: DependencyIndex) -> tuple[str, str]:
    """Name a criterion phrase when no recognised value was extracted."""
    words = re.findall(r"[A-Za-z_][A-Za-z0-9_]*(?:-[A-Za-z0-9_]+)*", criterion or "")
    for word in words:
        stem = _stem(word)
        if stem in _GENERIC or len(stem) < 4:
            continue
        for root in sorted(index.roots):
            if stem in _parts(root) and root in index.roots:
                return word, root
    for word in words:
        stem = _stem(word)
        if stem not in _GENERIC and len(stem) >= 4:
            roots = sorted(index.roots)
            return word, roots[0] if roots else ""
    return "", ""


def _origin(index: DependencyIndex, name: str) -> str:
    origins = index.origins(name)
    modified = sorted(origin for origin in origins if origin in index.modified_fields)
    if modified:
        return modified[0]
    functions = sorted(
        (
            origin
            for origin in origins
            if origin in index.roots and origin in index.changed_functions
        ),
        key=lambda origin: (origin.startswith("_"), origin),
    )
    if functions:
        return functions[0]
    roots = sorted(origin for origin in origins if origin in index.roots)
    return (roots or sorted(origins) or [""])[0]


def refine_cross_task_criteria(
    impacts: list[dict[str, Any]],
    tasks: dict[str, list[str]],
    index: DependencyIndex,
) -> list[dict[str, Any]]:
    """Keep an affected criterion only when a value it names is derived from the change."""
    if not index.available or not index.roots:
        return impacts
    refined: list[dict[str, Any]] = []
    for row in impacts:
        impact = str(row.get("impact_type") or "no_impact")
        task_id = str(row.get("task_id") or "")
        if impact == "no_impact":
            refined.append(row)
            continue
        all_criteria = [str(item) for item in (tasks.get(task_id) or [])]
        current = [str(item) for item in (row.get("affected_criteria") or [])]
        details = {
            str(item.get("criterion") or ""): dict(item)
            for item in (row.get("criteria") or [])
            if isinstance(item, dict)
        }
        if impact == "implements_other_task":
            annotated = []
            for criterion in current:
                item = dict(details.get(criterion) or {"criterion": criterion})
                chosen, _named = criterion_dependency(criterion, index)
                stated = _stated(item, criterion)
                if chosen:
                    item["affected_value"] = stated or _criterion_phrase(
                        criterion, chosen
                    )
                    item["derived_from"] = _origin(index, chosen)
                else:
                    fallback, origin = _fallback_value(criterion, index)
                    item["affected_value"] = stated or fallback
                    item["derived_from"] = origin
                annotated.append(item)
            updated = dict(row)
            if annotated:
                updated["criteria"] = annotated
            refined.append(updated)
            continue
        if impact not in _FILTERED_TYPES:
            refined.append(row)
            continue
        order = (
            list(dict.fromkeys(all_criteria))
            if index.modified_fields and all_criteria
            else current
        )
        kept: list[str] = []
        annotated = []
        for criterion in order:
            item = dict(details.get(criterion) or {"criterion": criterion})
            named = named_values(criterion, index)
            dependent = [name for name in named if index.depends(name)]
            stated = _stated(item, criterion)
            if stated:
                stated_names = named_values(stated, index)
                if (
                    stated_names
                    and not any(index.depends(name) for name in stated_names)
                    and not dependent
                ):
                    continue
            already = criterion in current
            if named and not dependent:
                continue
            if not dependent and not already:
                continue
            item["criterion"] = criterion
            if dependent:
                chosen = dependent[0]
                stated_names = named_values(stated, index) if stated else []
                if stated and any(index.depends(name) for name in stated_names):
                    item["affected_value"] = stated
                    chosen = next(name for name in stated_names if index.depends(name))
                else:
                    item["affected_value"] = _criterion_phrase(criterion, chosen)
                item["derived_from"] = _origin(index, chosen)
                if not item.get("evidence_lines"):
                    item["evidence_lines"] = list(row.get("evidence") or [])[:3]
            else:
                fallback, origin = _fallback_value(criterion, index)
                item["affected_value"] = stated or fallback
                item["derived_from"] = origin
            kept.append(criterion)
            annotated.append(item)
        updated = dict(row)
        updated["affected_criteria"] = kept
        updated["criteria"] = annotated
        if not kept and impact in {"possibly_impacted", "behaviour_change"} and current:
            updated["impact_type"] = "no_impact"
            updated["reason"] = (
                "The values named by this task's criteria are not derived from "
                "the pull request's changed fields or symbols."
            )
        refined.append(updated)
    return refined
