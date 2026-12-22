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
    facts.return_changed = base.returns != head.returns
    facts.params_changed = base.params != head.params
    facts.new_normalisation = sorted(
        call for call in facts.new_calls if call.split(".")[-1] in _NORMALISE
    )
    return facts


@dataclass
class _Fn:
    calls: set[str]
    raises: set[str]
    returns: tuple[str, ...]
    params: tuple[str, ...]


def _function_info(source: str) -> _Fn | None:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    fn = next(
        (
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ),
        None,
    )
    if fn is None:
        return None
    calls: set[str] = set()
    raises: set[str] = set()
    returns: list[str] = []
    for node in ast.walk(fn):
        if isinstance(node, ast.Call):
            calls.add(_call_name(node.func))
        elif isinstance(node, ast.Raise):
            raises.add(_raise_name(node))
        elif isinstance(node, ast.Return):
            returns.append(ast.dump(node.value) if node.value is not None else "None")
    params = tuple(arg.arg for arg in [*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs])
    return _Fn(calls=calls, raises=raises, returns=tuple(returns), params=params)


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
