"""Deterministic change facts shared by the redesigned risk factors.

Facts are derived from base/head sources and the dependency graphs. No LLM.
"""

from __future__ import annotations

import ast
import difflib
import re
from dataclasses import dataclass, field

from app.change_intelligence.analysis.cross_task_facts import (
    BehaviourFacts,
    behaviour_facts,
    pair_renames,
)
from app.change_intelligence.analysis.hunk_inventory import path_kind
from app.change_intelligence.analysis.risk.context import RiskEvaluationInput
from app.change_intelligence.schemas.dependency_graph import (
    DependencyGraph,
    GraphEdgeType,
    GraphNodeKind,
)

_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_SYMBOL_EDGES = {
    GraphEdgeType.FUNCTION_CALL,
    GraphEdgeType.METHOD_CALL,
    GraphEdgeType.CLASS_INSTANTIATION,
    GraphEdgeType.SYMBOL_REFERENCE,
}
_FUNCTION_KINDS = {"function", "async_function", "method", "static_method", "class_method", "nested_function"}


def is_test_path(path: str | None) -> bool:
    return bool(path) and path_kind(str(path)) == "test"


def is_product_path(path: str | None) -> bool:
    """Production code: source and configuration. Tests and documentation are not."""
    return bool(path) and path_kind(str(path)) in {"source", "config"}


def _kind(value: object) -> str:
    return str(getattr(value, "value", value) or "")


@dataclass
class SymbolChange:
    path: str
    name: str
    kind: str
    change: str  # added, modified, deleted
    base_source: str
    head_source: str
    public: bool
    facts: BehaviourFacts | None = None
    rename_of: str | None = None
    renamed_to: str | None = None
    signature_changed: bool = False
    behaviour_preserving: bool = False


@dataclass
class CallerSet:
    direct_product: set[str] = field(default_factory=set)
    transitive_product: set[str] = field(default_factory=set)
    direct_test: set[str] = field(default_factory=set)
    transitive_test: set[str] = field(default_factory=set)
    unresolved_internal: set[str] = field(default_factory=set)


@dataclass
class ChangeFacts:
    symbols: list[SymbolChange]
    base_sources: dict[str, str]
    head_sources: dict[str, str]
    product_callers: dict[tuple[str, str], CallerSet]
    sources_available: bool
    hunks: list[dict]
    other_open_pr_sources: dict[str, dict[str, str]]
    impact: object | None = None


def _symbol_node(source: str, qualname: str) -> ast.AST | None:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    parts = qualname.split(".")
    body: list[ast.AST] = list(tree.body)
    node: ast.AST | None = None
    for part in parts:
        node = None
        for child in body:
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and child.name == part:
                node = child
                break
        if node is None:
            return None
        body = list(getattr(node, "body", []))
    return node


def _segment(source: str, node: ast.AST) -> str:
    lines = source.splitlines()
    start = getattr(node, "lineno", 1)
    end = getattr(node, "end_lineno", start) or start
    decorators = getattr(node, "decorator_list", []) or []
    if decorators:
        start = min(start, *(item.lineno for item in decorators))
    import textwrap

    return textwrap.dedent("\n".join(lines[start - 1 : end]))


def _exports(source: str) -> set[str] | None:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "__all__":
                    if isinstance(node.value, (ast.List, ast.Tuple, ast.Set)):
                        return {
                            str(item.value)
                            for item in node.value.elts
                            if isinstance(item, ast.Constant) and isinstance(item.value, str)
                        }
    return None


def is_public_symbol(path: str, qualname: str, source: str | None) -> bool:
    """Exported, non-underscore symbols are public."""
    parts = qualname.split(".")
    if any(part.startswith("_") for part in parts):
        return False
    if source and path.endswith(".py"):
        exported = _exports(source)
        if exported is not None and parts[0] not in exported:
            return False
    return True


def _signature(source: str, qualname: str) -> str | None:
    node = _symbol_node(source, qualname)
    if node is None:
        return None
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        args = node.args
        names = [arg.arg for arg in [*args.posonlyargs, *args.args, *args.kwonlyargs]]
        defaults = [ast.dump(item) for item in args.defaults]
        kw_defaults = [ast.dump(item) if item is not None else "" for item in args.kw_defaults]
        vararg = args.vararg.arg if args.vararg else ""
        kwarg = args.kwarg.arg if args.kwarg else ""
        returns = ast.dump(node.returns) if node.returns is not None else ""
        return repr((names, defaults, kw_defaults, vararg, kwarg, returns))
    if isinstance(node, ast.ClassDef):
        init = next(
            (
                item
                for item in node.body
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == "__init__"
            ),
            None,
        )
        fields = []
        for stmt in node.body:
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                fields.append(stmt.target.id + "=" + (ast.dump(stmt.value) if stmt.value is not None else ""))
        init_sig = ""
        if init is not None:
            init_sig = _signature(_segment(source, init), "__init__") or ""
        return repr(([ast.dump(base) for base in node.bases], fields, init_sig))
    return None


@dataclass
class MemberChange:
    name: str
    kind: str  # optional_added, breaking, type_changed
    readers: int = 0


def _class_members(source: str, qualname: str) -> dict[str, tuple[str, bool, str]] | None:
    """Member name -> (annotation, has_default, kind)."""
    node = _symbol_node(source, qualname)
    if not isinstance(node, ast.ClassDef):
        return None
    members: dict[str, tuple[str, bool, str]] = {}
    for stmt in node.body:
        if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            members[stmt.target.id] = (ast.dump(stmt.annotation), stmt.value is not None, "field")
        elif isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                if isinstance(target, ast.Name):
                    members[target.id] = (ast.dump(stmt.value), True, "attribute")
        elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            members[stmt.name] = (_signature(_segment(source, stmt), stmt.name) or "", True, "method")
            if stmt.name == "__init__":
                for inner in ast.walk(stmt):
                    if isinstance(inner, ast.Assign):
                        for target in inner.targets:
                            if (
                                isinstance(target, ast.Attribute)
                                and isinstance(target.value, ast.Name)
                                and target.value.id == "self"
                                and target.attr not in members
                            ):
                                members[target.attr] = (ast.dump(inner.value), True, "attribute")
    return members


def _member_readers(sources: dict[str, str], member: str) -> int:
    readers: set[str] = set()
    for path, body in sources.items():
        if not body or not path.endswith(".py") or not is_product_path(path):
            continue
        try:
            tree = ast.parse(body)
        except SyntaxError:
            continue
        for node in tree.body:
            owners = [node]
            if isinstance(node, ast.ClassDef):
                owners = [member_node for member_node in node.body if isinstance(member_node, (ast.FunctionDef, ast.AsyncFunctionDef))] or [node]
            for owner in owners:
                for inner in ast.walk(owner):
                    if isinstance(inner, ast.Attribute) and inner.attr == member and isinstance(inner.ctx, ast.Load):
                        name = getattr(owner, "name", "<module>")
                        if isinstance(node, ast.ClassDef) and owner is not node:
                            name = f"{node.name}.{name}"
                        readers.add(f"{path}::{name}")
                        break
                    if (
                        isinstance(inner, ast.Call)
                        and any(keyword.arg == member for keyword in inner.keywords)
                    ):
                        name = getattr(owner, "name", "<module>")
                        if isinstance(node, ast.ClassDef) and owner is not node:
                            name = f"{node.name}.{name}"
                        readers.add(f"{path}::{name}")
                        break
    return len(readers)


def member_changes(base: str, head: str, qualname: str, sources: dict[str, str]) -> list[MemberChange] | None:
    before = _class_members(base, qualname)
    after = _class_members(head, qualname)
    if before is None or after is None:
        return None
    changes: list[MemberChange] = []
    for name, (annotation, has_default, _kind) in before.items():
        if name not in after:
            changes.append(MemberChange(name, "breaking", _member_readers(sources, name)))
            continue
        new_annotation, new_default, new_kind = after[name]
        if _kind == "method" and new_kind == "method":
            old_method = _symbol_node(base, f"{qualname}.{name}")
            new_method = _symbol_node(head, f"{qualname}.{name}")
            if isinstance(old_method, (ast.FunctionDef, ast.AsyncFunctionDef)) and isinstance(
                new_method, (ast.FunctionDef, ast.AsyncFunctionDef)
            ):
                issues = function_signature_issues(old_method, new_method)
                if issues:
                    if any(issue.kind == "breaking" for issue in issues):
                        kind = "breaking"
                    elif any(issue.kind == "moderate" for issue in issues):
                        kind = "type_changed"
                    else:
                        kind = "optional_added"
                    changes.append(MemberChange(name, kind, _member_readers(sources, name)))
                continue
        if annotation != new_annotation:
            kind = "type_changed" if _kind != "method" else "breaking"
            changes.append(MemberChange(name, kind, _member_readers(sources, name)))
        elif has_default and not new_default and _kind != "method":
            changes.append(MemberChange(name, "breaking", _member_readers(sources, name)))
    before_node = _symbol_node(base, qualname)
    after_node = _symbol_node(head, qualname)
    positional_fields = (
        isinstance(before_node, ast.ClassDef)
        and isinstance(after_node, ast.ClassDef)
        and _is_dataclass(before_node)
        and _is_dataclass(after_node)
    )
    before_order = _field_order(before_node) if positional_fields else []
    after_order = _field_order(after_node) if positional_fields else []
    common_before = [name for name in before_order if name in after_order]
    common_after = [name for name in after_order if name in before_order]
    reordered = positional_fields and common_before != common_after
    for name, (_annotation, has_default, _kind) in after.items():
        if name in before:
            continue
        kind = "optional_added" if has_default else "breaking"
        if kind == "optional_added" and positional_fields and name in after_order:
            later = after_order[after_order.index(name) + 1 :]
            if any(item in before for item in later):
                kind = "breaking"
        changes.append(MemberChange(name, kind, _member_readers(sources, name)))
    if reordered:
        changes.append(MemberChange("order", "breaking", 0))
    if isinstance(before_node, ast.ClassDef) and isinstance(after_node, ast.ClassDef):
        old_bases = [ast.dump(base_item) for base_item in before_node.bases]
        new_bases = [ast.dump(base_item) for base_item in after_node.bases]
        if old_bases != new_bases:
            changes.append(MemberChange("bases", "breaking", 0))
    return changes


def class_member_scope(base: str, head: str, qualname: str) -> list[str] | None:
    """Members that changed when a class change is limited to specific members.

    None means the class itself changed as a whole, or the symbol is not a class.
    """
    before = _symbol_node(base, qualname)
    after = _symbol_node(head, qualname)
    if not isinstance(before, ast.ClassDef) or not isinstance(after, ast.ClassDef):
        return None
    if [ast.dump(item) for item in before.bases] != [ast.dump(item) for item in after.bases]:
        return None
    if [ast.dump(item) for item in before.decorator_list] != [ast.dump(item) for item in after.decorator_list]:
        return None

    def members_of(node: ast.ClassDef) -> tuple[dict[str, str], str]:
        members: dict[str, str] = {}
        other: list[str] = []
        body = list(node.body)
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
            body = body[1:]
        for stmt in body:
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                members[stmt.target.id] = ast.dump(stmt)
            elif isinstance(stmt, ast.Assign) and all(isinstance(target, ast.Name) for target in stmt.targets):
                for target in stmt.targets:
                    members[target.id] = ast.dump(stmt)
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                members[stmt.name] = ast.dump(stmt)
            elif isinstance(stmt, (ast.Import, ast.ImportFrom)):
                continue
            else:
                other.append(ast.dump(stmt))
        return members, "\n".join(other)

    old_members, old_other = members_of(before)
    new_members, new_other = members_of(after)
    if old_other != new_other:
        return None
    changed = [
        name
        for name in dict.fromkeys([*old_members, *new_members])
        if old_members.get(name) != new_members.get(name)
    ]
    # Instance attributes assigned in __init__ are members too.
    old_self = _class_members(base, qualname) or {}
    new_self = _class_members(head, qualname) or {}
    for name in dict.fromkeys([*old_self, *new_self]):
        if old_self.get(name) != new_self.get(name) and name not in changed:
            changed.append(name)
    if not changed:
        return None
    return changed


def member_dependents(
    sources: dict[str, str],
    class_path: str,
    class_name: str,
    members: list[str],
) -> CallerSet:
    """Product and test symbols that reference the named members of one class."""
    callers = CallerSet()
    wanted = set(members)
    leaf = class_name.split(".")[-1]
    for path, body in sources.items():
        if not body or not path.endswith(".py"):
            continue
        if not mentions(body, leaf) and path != class_path:
            continue
        try:
            tree = ast.parse(body)
        except SyntaxError:
            continue
        for node in tree.body:
            owners: list[tuple[str, ast.AST]] = []
            if isinstance(node, ast.ClassDef):
                for member_node in node.body:
                    if isinstance(member_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        owners.append((f"{node.name}.{member_node.name}", member_node))
                    else:
                        owners.append((node.name, member_node))
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                owners.append((node.name, node))
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            else:
                owners.append(("<module>", node))
            for owner_name, owner in owners:
                if path == class_path and owner_name.split(".")[0] == leaf:
                    own = owner_name.split(".")[-1]
                    if owner_name == leaf or own in wanted:
                        continue
                if _references_member(owner, wanted):
                    key = f"{path}::{owner_name}"
                    if is_test_path(path):
                        callers.direct_test.add(key)
                    elif is_product_path(path):
                        callers.direct_product.add(key)
    direct_pairs = [tuple(item.split("::", 1)) for item in callers.direct_product]
    for caller_path, caller_name in direct_pairs:
        if caller_name == "<module>":
            continue
        for up_path, up_name in _source_callers(sources, caller_path, caller_name):
            key = f"{up_path}::{up_name}"
            if key in callers.direct_product or key in callers.direct_test:
                continue
            if is_test_path(up_path):
                callers.transitive_test.add(key)
            elif is_product_path(up_path):
                callers.transitive_product.add(key)
    callers.transitive_product -= callers.direct_product
    callers.transitive_test -= callers.direct_test
    return callers


def _references_member(owner: ast.AST, members: set[str]) -> bool:
    for inner in ast.walk(owner):
        if isinstance(inner, ast.Attribute) and inner.attr in members:
            return True
        if isinstance(inner, ast.Call):
            if any(keyword.arg in members for keyword in inner.keywords):
                return True
            callee = inner.func
            callee_name = callee.id if isinstance(callee, ast.Name) else getattr(callee, "attr", "")
            if callee_name in {"getattr", "hasattr", "setattr"} and len(inner.args) >= 2:
                attr = inner.args[1]
                if isinstance(attr, ast.Constant) and attr.value in members:
                    return True
    return False


def _is_dataclass(node: ast.ClassDef) -> bool:
    for decorator in node.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        name = target.id if isinstance(target, ast.Name) else getattr(target, "attr", "")
        if name in {"dataclass", "dataclasses.dataclass"} or name.endswith("dataclass"):
            return True
    for base in node.bases:
        name = base.id if isinstance(base, ast.Name) else getattr(base, "attr", "")
        if name in {"NamedTuple", "TypedDict"}:
            return True
    return False


def _field_order(node: ast.ClassDef) -> list[str]:
    order: list[str] = []
    for stmt in node.body:
        if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            order.append(stmt.target.id)
    return order


@dataclass
class SignatureIssue:
    name: str
    kind: str  # compatible, breaking, moderate
    detail: str


def _function_params(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> list[tuple[str, str, bool, str]]:
    """(name, position kind, has default, annotation)."""
    args = fn.args
    positional = [*args.posonlyargs, *args.args]
    defaults_start = len(positional) - len(args.defaults)
    rows: list[tuple[str, str, bool, str]] = []
    for index, arg in enumerate(positional):
        kind = "posonly" if index < len(args.posonlyargs) else "positional"
        has_default = index >= defaults_start
        annotation = ast.dump(arg.annotation) if arg.annotation is not None else ""
        rows.append((arg.arg, kind, has_default, annotation))
    if args.vararg is not None:
        annotation = ast.dump(args.vararg.annotation) if args.vararg.annotation is not None else ""
        rows.append((args.vararg.arg, "vararg", True, annotation))
    for arg, default in zip(args.kwonlyargs, args.kw_defaults):
        annotation = ast.dump(arg.annotation) if arg.annotation is not None else ""
        rows.append((arg.arg, "kwonly", default is not None, annotation))
    if args.kwarg is not None:
        annotation = ast.dump(args.kwarg.annotation) if args.kwarg.annotation is not None else ""
        rows.append((args.kwarg.arg, "kwarg", True, annotation))
    return rows


def _default_of(fn: ast.FunctionDef | ast.AsyncFunctionDef, name: str) -> str | None:
    args = fn.args
    positional = [*args.posonlyargs, *args.args]
    defaults_start = len(positional) - len(args.defaults)
    for index, arg in enumerate(positional):
        if arg.arg == name and index >= defaults_start:
            return ast.dump(args.defaults[index - defaults_start])
    for arg, default in zip(args.kwonlyargs, args.kw_defaults):
        if arg.arg == name and default is not None:
            return ast.dump(default)
    return None


def function_signature_issues(
    base: ast.FunctionDef | ast.AsyncFunctionDef,
    head: ast.FunctionDef | ast.AsyncFunctionDef,
) -> list[SignatureIssue]:
    """Classify how one function or method signature changed."""
    issues: list[SignatureIssue] = []
    before = _function_params(base)
    after = _function_params(head)
    before_by = {name: (kind, has_default, annotation) for name, kind, has_default, annotation in before}
    after_by = {name: (kind, has_default, annotation) for name, kind, has_default, annotation in after}
    before_pos = [name for name, kind, _d, _a in before if kind in {"posonly", "positional"}]
    after_pos = [name for name, kind, _d, _a in after if kind in {"posonly", "positional"}]

    removed = [name for name in before_by if name not in after_by]
    added = [name for name in after_by if name not in before_by]
    # A removed parameter replaced in the same slot is a renamed parameter.
    renamed_old: set[str] = set()
    renamed_new: set[str] = set()
    if len(removed) == len(added):
        for old in removed:
            old_kind = before_by[old][0]
            old_index = [name for name, *_ in before].index(old)
            candidates = [
                name
                for name in added
                if name not in renamed_new and after_by[name][0] == old_kind
                and [item for item, *_ in after].index(name) == old_index
            ]
            if candidates:
                new = candidates[0]
                renamed_old.add(old)
                renamed_new.add(new)
                issues.append(SignatureIssue(old, "breaking", f"parameter {old} renamed to {new}"))
    for old in removed:
        if old not in renamed_old:
            issues.append(SignatureIssue(old, "breaking", f"parameter {old} removed"))
    for new in added:
        if new in renamed_new:
            continue
        kind, has_default, _annotation = after_by[new]
        if kind in {"vararg", "kwarg"}:
            issues.append(SignatureIssue(new, "compatible", f"optional parameter {new} added"))
            continue
        if not has_default:
            issues.append(SignatureIssue(new, "breaking", f"required parameter {new} added"))
            continue
        if kind in {"posonly", "positional"}:
            later = after_pos[after_pos.index(new) + 1 :]
            if any(item in before_by for item in later):
                issues.append(
                    SignatureIssue(new, "breaking", f"optional parameter {new} inserted before existing positional parameters")
                )
                continue
        issues.append(SignatureIssue(new, "compatible", f"optional parameter {new} added with a default"))

    common_before = [name for name in before_pos if name in after_by]
    common_after = [name for name in after_pos if name in before_by]
    if common_before != common_after:
        issues.append(SignatureIssue("order", "breaking", "positional parameters reordered"))

    for name, (old_kind, old_default, old_annotation) in before_by.items():
        if name not in after_by:
            continue
        new_kind, new_default, new_annotation = after_by[name]
        if old_kind != new_kind and name not in {"self", "cls"}:
            if old_kind in {"posonly", "positional"} and new_kind == "kwonly":
                issues.append(SignatureIssue(name, "breaking", f"parameter {name} is no longer positional"))
            elif old_kind == "kwonly" and new_kind in {"posonly", "positional"}:
                issues.append(SignatureIssue(name, "compatible", f"parameter {name} became positional"))
            else:
                issues.append(SignatureIssue(name, "breaking", f"parameter {name} changed kind"))
        if old_default and not new_default:
            issues.append(SignatureIssue(name, "breaking", f"parameter {name} is now required"))
        elif not old_default and new_default:
            issues.append(SignatureIssue(name, "compatible", f"parameter {name} became optional"))
        elif old_default and new_default and _default_of(base, name) != _default_of(head, name):
            issues.append(SignatureIssue(name, "moderate", f"default of parameter {name} changed"))
        if old_annotation != new_annotation:
            issues.append(SignatureIssue(name, "moderate", f"type of parameter {name} changed"))

    old_return = ast.dump(base.returns) if base.returns is not None else ""
    new_return = ast.dump(head.returns) if head.returns is not None else ""
    if old_return != new_return:
        issues.append(SignatureIssue("return", "breaking", "return type changed"))
    return issues


def _module_level_assignment(source: str, name: str) -> str | None:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == name:
                    return _segment(source, node)
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == name:
            return _segment(source, node)
    return None


def _symbol_text(source: str | None, qualname: str) -> str | None:
    if not source:
        return None
    node = _symbol_node(source, qualname)
    if node is not None:
        return _segment(source, node)
    return _module_level_assignment(source, qualname.split(".")[-1])


def _internal_names(graph: DependencyGraph | None) -> set[str]:
    names: set[str] = set()
    if graph is None:
        return names
    for node in graph.nodes:
        if node.kind in {GraphNodeKind.FUNCTION, GraphNodeKind.METHOD, GraphNodeKind.CLASS, GraphNodeKind.OTHER_SYMBOL}:
            names.add(node.name)
    return names


def _external_label(label: str) -> bool:
    return label.startswith(("stdlib:", "external:"))


def _caller_key(node) -> str:
    return f"{node.file_path}::{node.qualname or node.name}"


def collect_callers(
    graph: DependencyGraph | None,
    path: str,
    name: str,
    *,
    internal_names: set[str],
    sources: dict[str, str] | None = None,
) -> CallerSet:
    """Direct and transitive callers of one symbol on one revision."""
    callers = CallerSet()
    leaf = name.split(".")[-1]
    internal_names = set(internal_names) | {leaf}
    if graph is None:
        graph_nodes = []
    else:
        graph_nodes = list(graph.nodes)
    if graph is None and not sources:
        return callers
    if graph is None:
        from app.change_intelligence.schemas.dependency_graph import DependencyGraph as _G
        graph = _G(schema_version="5.3.6", repository_id="x", revision="x")
    nodes = {node.node_id: node for node in graph.nodes}
    leaf = name.split(".")[-1]
    targets = {
        node.node_id
        for node in graph.nodes
        if node.file_path == path and (node.qualname or node.name) in {name, leaf}
    }
    reverse: dict[str, list] = {}
    unresolved: dict[str, list] = {}
    for edge in graph.edges:
            source = nodes.get(edge.source_node_id)
            if source is None:
                continue
            if edge.edge_type not in _SYMBOL_EDGES:
                continue
            if edge.target_node_id and edge.target_node_id in nodes and _kind(edge.resolution_status) == "resolved":
                reverse.setdefault(edge.target_node_id, []).append(source)
                continue
            label = edge.unresolved_label or ""
            if not label or _external_label(label):
                continue
            callee = label.split(".")[-1]
            if callee in internal_names:
                unresolved.setdefault(callee, []).append(source)

    frontier = list(targets)
    seen = set(targets)
    depth = 0
    while frontier and depth < 8:
        depth += 1
        nxt = []
        for target_id in frontier:
            target = nodes[target_id]
            callers_of = list(reverse.get(target_id, []))
            target_leaf = (target.qualname or target.name).split(".")[-1]
            if target_id in targets:
                for source in unresolved.get(leaf, []):
                    if source.file_path and is_product_path(source.file_path):
                        callers.unresolved_internal.add(_caller_key(source))
            for source in callers_of:
                if source.node_id in seen:
                    continue
                seen.add(source.node_id)
                key = _caller_key(source)
                test = is_test_path(source.file_path)
                product = is_product_path(source.file_path)
                if depth == 1:
                    if test:
                        callers.direct_test.add(key)
                    elif product:
                        callers.direct_product.add(key)
                else:
                    if test:
                        callers.transitive_test.add(key)
                    elif product:
                        callers.transitive_product.add(key)
                if source.kind != GraphNodeKind.MODULE:
                    nxt.append(source.node_id)
        frontier = nxt
    if sources:
        for caller_path, caller_name in _source_callers(sources, path, name):
            key = f"{caller_path}::{caller_name}"
            if caller_path == path and caller_name == leaf:
                continue
            if is_test_path(caller_path):
                callers.direct_test.add(key)
            elif is_product_path(caller_path):
                callers.direct_product.add(key)
        # Transitive source callers of direct callers.
        direct_pairs = [tuple(item.split("::", 1)) for item in callers.direct_product]
        for caller_path, caller_name in direct_pairs:
            if caller_name == "<module>":
                continue
            for up_path, up_name in _source_callers(sources, caller_path, caller_name):
                key = f"{up_path}::{up_name}"
                if key in callers.direct_product or key in callers.direct_test:
                    continue
                if is_test_path(up_path):
                    callers.transitive_test.add(key)
                elif is_product_path(up_path):
                    callers.transitive_product.add(key)
    callers.transitive_product -= callers.direct_product
    callers.transitive_test -= callers.direct_test
    return callers


def _bound_locally(node: ast.AST, leaf: str) -> bool:
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return False
    args = node.args
    params = [*args.posonlyargs, *args.args, *args.kwonlyargs]
    if any(arg.arg == leaf for arg in params):
        return True
    for inner in ast.walk(node):
        if isinstance(inner, ast.Name) and inner.id == leaf and isinstance(inner.ctx, ast.Store):
            return True
    return False


def _uses_symbol(node: ast.AST, leaf: str, *, allow_bare: bool) -> bool:
    for inner in ast.walk(node):
        if allow_bare and isinstance(inner, ast.Name) and inner.id == leaf and isinstance(inner.ctx, ast.Load):
            return True
        if isinstance(inner, ast.Attribute) and inner.attr == leaf and isinstance(inner.ctx, ast.Load):
            return True
    return False


def _imports_leaf(tree: ast.AST, leaf: str) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if (alias.asname or alias.name) == leaf:
                    return True
    return False


def _source_callers(sources: dict[str, str], path: str, name: str) -> list[tuple[str, str]]:
    """(caller path, caller symbol) for product and test callers found in source.

    A bare name counts only in the defining module or a module that imports that
    name. A local parameter or assignment of the same name is not a caller.
    """
    leaf = name.split(".")[-1]
    method = "." in name
    found: list[tuple[str, str]] = []
    for caller_path, body in sources.items():
        if not body or not caller_path.endswith(".py"):
            continue
        try:
            tree = ast.parse(body)
        except SyntaxError:
            continue
        defined_here = caller_path == path
        imported = _imports_leaf(tree, leaf)
        bare_ok = defined_here or imported
        if not bare_ok and not method:
            # Module-qualified use such as module.leaf.
            qualified = any(
                isinstance(inner, ast.Attribute) and inner.attr == leaf for inner in ast.walk(tree)
            )
            if not qualified:
                continue
        for stmt in tree.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                allow_bare = bare_ok and not _bound_locally(stmt, leaf)
                if _uses_symbol(stmt, leaf, allow_bare=allow_bare):
                    found.append((caller_path, stmt.name))
            elif isinstance(stmt, ast.ClassDef):
                for member in stmt.body:
                    if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        allow_bare = bare_ok and not _bound_locally(member, leaf)
                        if _uses_symbol(member, leaf, allow_bare=allow_bare):
                            found.append((caller_path, f"{stmt.name}.{member.name}"))
                    elif _uses_symbol(member, leaf, allow_bare=bare_ok):
                        found.append((caller_path, stmt.name))
            elif isinstance(stmt, (ast.Import, ast.ImportFrom)):
                continue
            elif _uses_symbol(stmt, leaf, allow_bare=bare_ok):
                found.append((caller_path, "<module>"))
    return list(dict.fromkeys(found))


def changed_line_count(base: str | None, head: str | None) -> int:
    """Non-blank added or removed lines between two file revisions."""
    base_lines = (base or "").splitlines()
    head_lines = (head or "").splitlines()
    count = 0
    matcher = difflib.SequenceMatcher(a=base_lines, b=head_lines, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        count += sum(1 for line in base_lines[i1:i2] if line.strip())
        count += sum(1 for line in head_lines[j1:j2] if line.strip())
    return count


def _unified_patch(path: str, base: str | None, head: str | None) -> str:
    return "\n".join(
        difflib.unified_diff(
            (base or "").splitlines(),
            (head or "").splitlines(),
            fromfile=path,
            tofile=path,
            lineterm="",
            n=3,
        )
    )


def collect_facts(context: RiskEvaluationInput) -> ChangeFacts | None:
    impact = context.impact
    if impact is None:
        return None
    base_sources = dict(getattr(impact, "base_sources", None) or {})
    head_sources = dict(getattr(impact, "head_sources", None) or {})
    sources_available = bool(base_sources or head_sources)
    summary = impact.change_summary
    symbols: list[SymbolChange] = []
    deleted: list[tuple[str, str, str]] = []
    added: list[tuple[str, str, str]] = []
    for item in summary.symbol_changes:
        change = _kind(item.change_kind)
        name = item.qualname or item.name
        base_text = _symbol_text(base_sources.get(item.file_path), name) or ""
        head_text = _symbol_text(head_sources.get(item.file_path), name) or ""
        source_for_public = head_sources.get(item.file_path) if change != "deleted" else base_sources.get(item.file_path)
        symbol = SymbolChange(
            path=item.file_path,
            name=name,
            kind=str(item.kind),
            change=change,
            base_source=base_text,
            head_source=head_text,
            public=is_public_symbol(item.file_path, name, source_for_public),
        )
        if change == "modified" and base_text and head_text:
            symbol.facts = behaviour_facts(item.file_path, name, base_text, head_text)
            base_sig = _signature(base_sources.get(item.file_path) or "", name)
            head_sig = _signature(head_sources.get(item.file_path) or "", name)
            symbol.signature_changed = (
                base_sig is not None and head_sig is not None and base_sig != head_sig
            )
        if change == "deleted" and base_text:
            deleted.append((item.file_path, name, base_text))
        if change == "added" and head_text:
            added.append((item.file_path, name, head_text))
        symbols.append(symbol)

    pairs = pair_renames(deleted, added)
    by_old = {(pair.path, pair.old_name): pair for pair in pairs}
    by_new = {(pair.path, pair.new_name): pair for pair in pairs}
    for symbol in symbols:
        if symbol.change == "deleted" and (symbol.path, symbol.name) in by_old:
            symbol.renamed_to = by_old[(symbol.path, symbol.name)].new_name
        if symbol.change == "added" and (symbol.path, symbol.name) in by_new:
            symbol.rename_of = by_old and by_new[(symbol.path, symbol.name)].old_name

    head_graph = impact.head_dependency_graph
    base_graph = getattr(impact, "base_dependency_graph", None)
    if base_graph is None and impact.base_extraction is not None:
        base_graph = impact.base_extraction.dependency_graph
    head_internal = _internal_names(head_graph)
    base_internal = _internal_names(base_graph) | head_internal
    callers: dict[tuple[str, str], CallerSet] = {}
    for symbol in symbols:
        if symbol.change == "deleted":
            callers[(symbol.path, symbol.name)] = collect_callers(
                base_graph or head_graph, symbol.path, symbol.name, internal_names=base_internal,
                sources=base_sources,
            )
        else:
            callers[(symbol.path, symbol.name)] = collect_callers(
                head_graph or base_graph, symbol.path, symbol.name, internal_names=head_internal | base_internal,
                sources=head_sources,
            )
            if symbol.rename_of:
                base_callers = collect_callers(
                    base_graph or head_graph, symbol.path, symbol.rename_of, internal_names=base_internal,
                    sources=base_sources,
                )
                current = callers[(symbol.path, symbol.name)]
                current.direct_product |= base_callers.direct_product
                current.transitive_product |= base_callers.transitive_product
                current.direct_test |= base_callers.direct_test
                current.transitive_test |= base_callers.transitive_test
                current.unresolved_internal |= base_callers.unresolved_internal

    hunks = _hunks(context, base_sources, head_sources)
    _mark_behaviour_preserving(symbols, base_sources, head_sources)
    for symbol in symbols:
        if symbol.change != "modified" or not is_product_path(symbol.path):
            continue
        members = class_member_scope(
            base_sources.get(symbol.path) or "",
            head_sources.get(symbol.path) or "",
            symbol.name,
        )
        if not members:
            continue
        # Only specific members changed: dependents are the product symbols that
        # reference those members, not every user of the class.
        head_members = member_dependents(head_sources, symbol.path, symbol.name, members)
        base_members = member_dependents(base_sources, symbol.path, symbol.name, members)
        callers[(symbol.path, symbol.name)] = CallerSet(
            direct_product=head_members.direct_product | base_members.direct_product,
            transitive_product=(head_members.transitive_product | base_members.transitive_product)
            - (head_members.direct_product | base_members.direct_product),
            direct_test=head_members.direct_test | base_members.direct_test,
            transitive_test=(head_members.transitive_test | base_members.transitive_test)
            - (head_members.direct_test | base_members.direct_test),
            unresolved_internal=set(),
        )
    other = dict(context.other_open_pr_sources or getattr(impact, "other_open_pr_sources", None) or {})
    return ChangeFacts(
        symbols=symbols,
        base_sources=base_sources,
        head_sources=head_sources,
        product_callers=callers,
        sources_available=sources_available,
        hunks=hunks,
        other_open_pr_sources=other,
        impact=impact,
    )


def _mark_behaviour_preserving(
    symbols: list[SymbolChange],
    base_sources: dict[str, str],
    head_sources: dict[str, str],
) -> None:
    """Mark symbols whose change only renames, moves, updates call sites, or updates imports.

    Reuses the scope-validation behaviour-preserving detector. A modified symbol
    is preserving when every hunk that touches it is preserving, or when the
    symbol itself is unchanged after the detector's renames and call-site updates.
    """
    from app.change_intelligence.analysis.behaviour_preserving import (
        behaviour_preserving_hunks,
        declared_renames,
        moved_definition,
        symbol_behaviour_preserving,
    )
    from app.change_intelligence.analysis.hunk_inventory import parse_file_hunks

    hunks = []
    for path in sorted(set(base_sources) | set(head_sources)):
        if (base_sources.get(path) or "") == (head_sources.get(path) or ""):
            continue
        patch = _unified_patch(path, base_sources.get(path), head_sources.get(path))
        hunks.extend(parse_file_hunks(path, patch, head_source=head_sources.get(path)))
    if not hunks:
        return
    preserving = behaviour_preserving_hunks(hunks)
    renames = declared_renames(hunks)
    for symbol in symbols:
        if symbol.rename_of:
            renames.setdefault(symbol.rename_of.split(".")[-1], symbol.name.split(".")[-1])
        if symbol.renamed_to:
            renames.setdefault(symbol.name.split(".")[-1], symbol.renamed_to.split(".")[-1])

    by_old = {}
    by_new = {}
    for symbol in symbols:
        if symbol.change == "deleted" and symbol.renamed_to:
            by_old[(symbol.path, symbol.name)] = symbol
        if symbol.change == "added" and symbol.rename_of:
            by_new[(symbol.path, symbol.rename_of)] = symbol

    for symbol in symbols:
        if symbol.change == "modified" and symbol.base_source and symbol.head_source:
            if symbol_behaviour_preserving(symbol.base_source, symbol.head_source, renames):
                symbol.behaviour_preserving = True
                continue
            touching = _touching_hunks(symbol, hunks, base_sources.get(symbol.path), head_sources.get(symbol.path))
            if touching and all(hunk.hunk_id in preserving for hunk in touching):
                symbol.behaviour_preserving = True
            continue
        if symbol.change == "deleted" and symbol.base_source:
            partner = by_new.get((symbol.path, symbol.name))
            if partner is not None and symbol_behaviour_preserving(symbol.base_source, partner.head_source, renames):
                symbol.behaviour_preserving = True
                partner.behaviour_preserving = True
                continue
            others = [
                body
                for path, body in head_sources.items()
                if body and path != symbol.path
            ]
            if moved_definition(symbol.base_source, others, renames):
                symbol.behaviour_preserving = True
        if symbol.change == "added" and symbol.head_source and symbol.rename_of:
            partner = next(
                (
                    item
                    for item in symbols
                    if item.change == "deleted" and item.name == symbol.rename_of
                ),
                None,
            )
            if partner is not None and partner.behaviour_preserving:
                symbol.behaviour_preserving = True


def _symbol_span(source: str | None, qualname: str) -> tuple[int, int] | None:
    if not source:
        return None
    node = _symbol_node(source, qualname)
    if node is None:
        return None
    start = getattr(node, "lineno", 1)
    decorators = getattr(node, "decorator_list", []) or []
    if decorators:
        start = min(start, *(item.lineno for item in decorators))
    end = getattr(node, "end_lineno", start) or start
    return start, end


def _touching_hunks(symbol: SymbolChange, hunks, base: str | None, head: str | None) -> list:
    base_span = _symbol_span(base, symbol.name)
    head_span = _symbol_span(head, symbol.name)
    touching = []
    for hunk in hunks:
        if hunk.path != symbol.path:
            continue
        old_line = hunk.old_start
        new_line = hunk.new_start
        hit = False
        for line in hunk.body_lines:
            if line.startswith("-"):
                if base_span and base_span[0] <= old_line <= base_span[1]:
                    hit = True
                old_line += 1
            elif line.startswith("+"):
                if head_span and head_span[0] <= new_line <= head_span[1]:
                    hit = True
                new_line += 1
            else:
                old_line += 1
                new_line += 1
        if hit:
            touching.append(hunk)
    return touching


def _hunks(context: RiskEvaluationInput, base_sources: dict[str, str], head_sources: dict[str, str]) -> list[dict]:
    from app.change_intelligence.analysis.hunk_inventory import parse_file_hunks

    impact = context.impact
    assert impact is not None
    scope = impact.scope
    decision = None
    if scope is not None and scope.semantic_scope is not None:
        decision = scope.semantic_scope.scope_decision
    attributions = list(getattr(decision, "hunk_attributions", None) or [])
    by_id = {str(row.get("hunk_id") or ""): row for row in attributions if isinstance(row, dict)}
    rows: list[dict] = []
    paths = sorted(set(base_sources) | set(head_sources))
    changed_paths = {
        item.path
        for item in impact.change_summary.file_changes
        if _kind(item.change_kind) != "unchanged"
    }
    for path in paths:
        if path not in changed_paths:
            continue
        patch = _unified_patch(path, base_sources.get(path), head_sources.get(path))
        for hunk in parse_file_hunks(path, patch, head_source=head_sources.get(path)):
            attribution = by_id.get(hunk.hunk_id) or {}
            rows.append(
                {
                    "hunk_id": hunk.hunk_id,
                    "path": path,
                    "path_kind": path_kind(path),
                    "role": str(attribution.get("role") or ""),
                    "serves_criteria": [str(item) for item in (attribution.get("serves_criteria") or [])],
                    "enclosing_symbol": attribution.get("enclosing_symbol") or hunk.enclosing_symbol,
                    "added_lines": list(hunk.added_lines),
                    "removed_lines": list(hunk.removed_lines),
                    "changed_lines": list(hunk.changed_lines),
                    "body_lines": list(hunk.body_lines),
                }
            )
    return rows


def band_points(bands, count: float) -> float:
    for band in bands:
        if count <= band.max_count:
            return float(band.points)
    return float(bands[-1].points)


def mentions(text: str, name: str) -> bool:
    leaf = name.split(".")[-1]
    return re.search(rf"\b{re.escape(leaf)}\b", text or "") is not None


def _logic_changed(lines: list[str]) -> int:
    count = 0
    for line in lines:
        text = line[1:].strip() if line[:1] in "+-" else line.strip()
        if not text or text.startswith("#") or text.startswith("//"):
            continue
        count += 1
    return count


def unrelated_non_test_share(context: RiskEvaluationInput) -> tuple[int, int]:
    """(unrelated non-test changed lines, all non-test changed lines)."""
    facts = collect_facts(context)
    if facts is None:
        return 0, 0
    unrelated = 0
    total = 0
    for hunk in facts.hunks:
        if hunk["path_kind"] == "test":
            continue
        lines = _logic_changed(hunk["changed_lines"])
        total += lines
        if hunk["role"] == "unrelated":
            unrelated += lines
    return unrelated, total


def other_open_pr_references(facts: ChangeFacts, name: str) -> list[str]:
    """Other open pull requests whose head source still references ``name``."""
    found: list[str] = []
    for number, sources in facts.other_open_pr_sources.items():
        for path, body in sources.items():
            if not is_product_path(path):
                continue
            if mentions(body, name):
                found.append(f"#{number}:{path}")
                break
    impact = context_impact(facts)
    scope = None if impact is None else impact.scope
    decision = None
    if scope is not None and scope.semantic_scope is not None:
        decision = scope.semantic_scope.scope_decision
    for row in list(getattr(decision, "cross_task_impacts", None) or []):
        if not isinstance(row, dict):
            continue
        if str(row.get("impact_type") or "") != "conflict_risk":
            continue
        reason = str(row.get("reason") or "")
        leaf = name.split(".")[-1]
        if mentions(reason, leaf) and ("other pull request" in reason.casefold() or "other open" in reason.casefold()):
            label = f"other open PR ({row.get('task_id')})"
            if label not in found:
                found.append(label)
    return found


def context_impact(facts: ChangeFacts):
    return facts.impact
