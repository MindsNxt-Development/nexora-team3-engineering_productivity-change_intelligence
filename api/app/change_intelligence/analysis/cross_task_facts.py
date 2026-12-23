"""Deterministic facts for cross-task impact.

Rename pairing and behaviour-change facts are computed from symbol source.
They do not decide an impact type.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field

_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_NORMALISE = frozenset({"lower", "casefold", "strip", "upper", "normalize", "normalise"})


@dataclass(frozen=True)
class RenamePair:
    path: str
    old_name: str
    new_name: str


@dataclass
class BehaviourFacts:
    symbol: str
    path: str
    new_calls: list[str] = field(default_factory=list)
    new_raises: list[str] = field(default_factory=list)
    return_changed: bool = False
    params_changed: bool = False
    new_normalisation: list[str] = field(default_factory=list)
    defaults_changed: bool = False
    new_validation: list[str] = field(default_factory=list)
    body_changed: bool = False

    def as_lines(self) -> list[str]:
        lines: list[str] = []
        if self.new_calls:
            lines.append(f"{self.symbol} adds calls: {', '.join(self.new_calls)}")
        if self.new_raises:
            lines.append(f"{self.symbol} adds raises: {', '.join(self.new_raises)}")
        if self.return_changed:
            lines.append(f"{self.symbol} changes what it returns")
        if self.params_changed:
            lines.append(f"{self.symbol} changes its parameters")
        if self.new_normalisation:
            lines.append(
                f"{self.symbol} adds normalisation: {', '.join(self.new_normalisation)}"
            )
        return lines


def bodies_match_after_rename(old_body: str, new_body: str) -> bool:
    """True when the bodies are equal after a consistent identifier substitution."""
    old_tokens = _tokens(old_body)
    new_tokens = _tokens(new_body)
    if not old_tokens or len(old_tokens) != len(new_tokens):
        return False
    forward: dict[str, str] = {}
    backward: dict[str, str] = {}
    changed = False
    for left, right in zip(old_tokens, new_tokens, strict=True):
        left_id = bool(_IDENT.fullmatch(left))
        right_id = bool(_IDENT.fullmatch(right))
        if left_id != right_id:
            return False
        if not left_id:
            if left != right:
                return False
            continue
        if left != right:
            changed = True
        if forward.setdefault(left, right) != right:
            return False
        if backward.setdefault(right, left) != left:
            return False
    return changed


def pair_renames(
    deleted: list[tuple[str, str, str]],
    added: list[tuple[str, str, str]],
) -> list[RenamePair]:
    """Pair deleted and added symbols. Each item is (path, name, body)."""
    pairs: list[RenamePair] = []
    used: set[int] = set()
    for old_path, old_name, old_body in deleted:
        match: int | None = None
        for index, (new_path, new_name, new_body) in enumerate(added):
            if index in used or old_name == new_name:
                continue
            if not bodies_match_after_rename(old_body, new_body):
                continue
            if match is not None:
                match = None
                break
            match = index
        if match is None:
            continue
        used.add(match)
        new_path, new_name, _body = added[match]
        pairs.append(RenamePair(path=new_path or old_path, old_name=old_name, new_name=new_name))
    return pairs


def behaviour_facts(path: str, name: str, base_source: str, head_source: str) -> BehaviourFacts:
    """Compare one modified function or method."""
    facts = BehaviourFacts(symbol=name, path=path)
    base = _function_info(base_source)
    head = _function_info(head_source)
    if base is None or head is None:
        return facts
    facts.new_calls = sorted(head.calls - base.calls)
    facts.new_raises = sorted(head.raises - base.raises)
    if not facts.new_raises and head.raise_count > base.raise_count:
        facts.new_raises = ["raise"]
    facts.return_changed = base.returns != head.returns
    facts.params_changed = base.params != head.params
    facts.new_normalisation = sorted(
        call for call in facts.new_calls if call.split(".")[-1] in _NORMALISE
    )
    facts.defaults_changed = base.defaults != head.defaults
    facts.new_validation = sorted(head.validations - base.validations)
    facts.body_changed = base.body != head.body
    return facts


@dataclass
class _Fn:
    calls: set[str]
    raises: set[str]
    returns: tuple[str, ...]
    params: tuple[str, ...]
    defaults: tuple[str, ...] = ()
    validations: set[str] = field(default_factory=set)
    body: str = ""
    raise_count: int = 0


_VALIDATION_PREFIXES = ("validate", "verify", "ensure", "check_", "assert_")


def _is_validation_call(name: str) -> bool:
    leaf = name.split(".")[-1].lstrip("_").casefold()
    return leaf.startswith(_VALIDATION_PREFIXES)


def _own_nodes(fn: ast.AST) -> list[ast.AST]:
    """Nodes of one function, excluding nested function and class bodies."""
    found: list[ast.AST] = []
    stack = list(ast.iter_child_nodes(fn))
    while stack:
        node = stack.pop()
        found.append(node)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        stack.extend(ast.iter_child_nodes(node))
    return found


def _executable_dump(fn: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> str:
    body = list(fn.body)
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
        body = body[1:]
    parts = []
    for stmt in body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            parts.append(f"def:{stmt.name}")
            continue
        parts.append(ast.dump(stmt))
    return "\n".join(parts)


def _function_info(source: str) -> _Fn | None:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    fn = next(
        (
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        ),
        None,
    )
    if fn is None:
        return None
    calls: set[str] = set()
    raises: set[str] = set()
    raise_count = 0
    returns: list[str] = []
    validations: set[str] = set()
    params_names: set[str] = set()
    if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
        params_names = {
            arg.arg
            for arg in [*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs]
        }
    own = set(map(id, _own_nodes(fn)))
    for node in ast.walk(fn):
        if isinstance(node, ast.Call):
            name = _call_name(node.func)
            calls.add(name)
            if id(node) in own and _is_validation_call(name):
                validations.add(name)
        elif isinstance(node, ast.Raise):
            raises.add(_raise_name(node))
            raise_count += 1
        elif isinstance(node, ast.Return):
            returns.append(ast.dump(node.value) if node.value is not None else "None")
        elif isinstance(node, ast.If):
            used = {
                item.id
                for item in ast.walk(node.test)
                if isinstance(item, ast.Name)
            }
            guarded = any(isinstance(item, ast.Raise) for item in node.body)
            if guarded and used & params_names:
                validations.add("if:" + ast.dump(node.test))
        elif isinstance(node, ast.Assert):
            used = {
                item.id
                for item in ast.walk(node.test)
                if isinstance(item, ast.Name)
            }
            if used & params_names:
                validations.add("assert:" + ast.dump(node.test))
    if isinstance(fn, ast.ClassDef):
        params = tuple(ast.dump(base) for base in fn.bases)
        defaults: tuple[str, ...] = ()
        for stmt in fn.body:
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                defaults += (f"{stmt.target.id}={ast.dump(stmt.value) if stmt.value is not None else ''}",)
    else:
        params = tuple(arg.arg for arg in [*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs])
        defaults = tuple(ast.dump(item) for item in fn.args.defaults) + tuple(
            ast.dump(item) if item is not None else "" for item in fn.args.kw_defaults
        )
        defaults += (
            "*" + (fn.args.vararg.arg if fn.args.vararg is not None else ""),
            "**" + (fn.args.kwarg.arg if fn.args.kwarg is not None else ""),
            "->" + (ast.dump(fn.returns) if fn.returns is not None else ""),
        )
    return _Fn(
        calls=calls,
        raises=raises,
        returns=tuple(returns),
        params=params,
        defaults=defaults,
        validations=validations,
        body=_executable_dump(fn),
        raise_count=raise_count,
    )


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _call_name(node.value)
        return f"{parent}.{node.attr}" if parent else node.attr
    return ""


def _raise_name(node: ast.Raise) -> str:
    exc = node.exc
    if isinstance(exc, ast.Call):
        return _call_name(exc.func) or "raise"
    if isinstance(exc, ast.Name):
        return exc.id
    return "raise"


def _tokens(source: str) -> list[str]:
    tokens: list[str] = []
    index = 0
    text = source or ""
    while index < len(text):
        char = text[index]
        if char.isspace():
            index += 1
            continue
        match = _IDENT.match(text, index)
        if match:
            tokens.append(match.group(0))
            index = match.end()
            continue
        tokens.append(char)
        index += 1
    return tokens
