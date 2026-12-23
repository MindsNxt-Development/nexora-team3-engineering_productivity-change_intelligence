"""Deterministic scope verdict from judged hunk attributions.

Fulfilment labels never enter this roll-up.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field, replace
from itertools import product

import re

from app.change_intelligence.analysis.hunk_inventory import DiffHunk, path_kind


_CONTRIBUTING_ROLES = {"implements", "supports"}
_JUDGED_ROLES = {"implements", "supports", "test", "unrelated"}


@dataclass(frozen=True)
class HunkAttribution:
    hunk_id: str
    path: str
    role: str
    serves_criteria: tuple[str, ...]
    what_it_does: str
    evidence_lines: tuple[str, ...]
    path_kind: str
    enclosing_symbol: str | None = None
    judged: bool = True
    evidence_by_criterion: tuple[tuple[str, tuple[str, ...]], ...] = ()


@dataclass
class HunkScopeVerdict:
    scope_verdict: str
    confidence: str
    limitations: list[str] = field(default_factory=list)
    file_labels: dict[str, str] = field(default_factory=dict)
    outside_allowed_paths: list[str] = field(default_factory=list)


def path_is_allowed(path: str, allowed_paths: list[str] | None) -> bool:
    if not allowed_paths:
        return True
    normalized = path.replace("\\", "/").lstrip("./")
    for raw in allowed_paths:
        allowed = (raw or "").replace("\\", "/").strip().lstrip("./")
        if not allowed:
            continue
        if allowed.endswith("/"):
            if normalized == allowed[:-1] or normalized.startswith(allowed):
                return True
            continue
        if normalized == allowed or normalized.startswith(allowed.rstrip("/") + "/"):
            return True
    return False


def is_test_file_path(path: str, path_kind_value: str | None = None) -> bool:
    """True when generic path conventions classify the file as a test file."""
    return (path_kind_value or "") == "test" or path_kind(path) == "test"


def is_test_hunk(item: HunkAttribution) -> bool:
    """A test-file hunk stays a test hunk even if the judge labels its role otherwise."""
    return item.role == "test" or is_test_file_path(item.path, item.path_kind)


def file_labels_from_hunks(attributions: list[HunkAttribution]) -> dict[str, str]:
    grouped: dict[str, list[HunkAttribution]] = {}
    for item in attributions:
        grouped.setdefault(item.path, []).append(item)
    labels: dict[str, str] = {}
    for path, rows in grouped.items():
        if any(not item.judged or item.role == "insufficient_evidence" for item in rows):
            labels[path] = "insufficient_evidence"
            continue
        contributing = any(
            not is_test_hunk(item)
            and item.role in _CONTRIBUTING_ROLES
            and item.serves_criteria
            for item in rows
        )
        unrelated = any(
            not is_test_hunk(item) and item.role == "unrelated" for item in rows
        )
        tests = any(is_test_hunk(item) for item in rows)
        if contributing and unrelated:
            labels[path] = "partially_in_scope"
        elif contributing:
            labels[path] = "in_scope"
        elif unrelated:
            labels[path] = "out_of_scope"
        elif tests:
            labels[path] = "test"
        else:
            labels[path] = "out_of_scope"
    return labels


def _contributing(attributions: list[HunkAttribution]) -> list[HunkAttribution]:
    return [
        item
        for item in attributions
        if not is_test_hunk(item) and item.role in _CONTRIBUTING_ROLES and item.serves_criteria
    ]


def _truth_table_verdict(attributions: list[HunkAttribution]) -> str:
    contributing = _contributing(attributions)
    unrelated = [
        item for item in attributions if not is_test_hunk(item) and item.role == "unrelated"
    ]
    if contributing and unrelated:
        return "partially_in_scope"
    if contributing:
        return "in_scope"
    return "out_of_scope"


_MAX_SPLIT_VOTE_COMBINATIONS = 256


def _split_vote_can_change_verdict(
    attributions: list[HunkAttribution], variations: list[dict], verdict: str
) -> bool:
    """A hunk without a majority matters only if one of its votes changes the verdict."""
    split = {
        str(item["hunk_id"]): [
            (str(vote.get("role") or ""), tuple(vote.get("serves_criteria") or ()))
            for vote in item.get("votes") or []
        ]
        for item in variations
        if not item.get("majority")
    }
    if not split:
        return False
    if any(not options for options in split.values()):
        return True
    combinations = 1
    for options in split.values():
        combinations *= len(options)
    if combinations > _MAX_SPLIT_VOTE_COMBINATIONS:
        return True
    ids = list(split)
    for choice in product(*(split[hunk_id] for hunk_id in ids)):
        chosen = dict(zip(ids, choice))
        trial = [
            replace(item, role=chosen[item.hunk_id][0], serves_criteria=chosen[item.hunk_id][1])
            if item.hunk_id in chosen
            else item
            for item in attributions
        ]
        if _truth_table_verdict(trial) != verdict:
            return True
    return False


def scope_verdict_from_hunks(
    attributions: list[HunkAttribution],
    *,
    allowed_paths: list[str] | None = None,
    disagreement: bool = False,
    context_omitted: bool = False,
    variations: list[dict] | None = None,
) -> HunkScopeVerdict:
    """Apply the hunk truth table.

    - in_scope: at least one non-test hunk implements or supports a criterion,
      and no non-test hunk is unrelated.
    - partially_in_scope: at least one contributing non-test hunk and at least
      one unrelated non-test hunk.
    - out_of_scope: no non-test hunk contributes to any criterion.
    - insufficient_evidence: a hunk could not be judged.
    """
    limitations: list[str] = []
    if not attributions:
        return HunkScopeVerdict(
            scope_verdict="insufficient_evidence",
            confidence="low",
            limitations=["No changed hunks were available to judge."],
            file_labels={},
        )
    unjudged = [
        item
        for item in attributions
        if not item.judged or item.role not in _JUDGED_ROLES
    ]
    if unjudged:
        return HunkScopeVerdict(
            scope_verdict="insufficient_evidence",
            confidence="low",
            limitations=["One or more hunks could not be judged."],
            file_labels=file_labels_from_hunks(attributions),
        )

    verdict = _truth_table_verdict(attributions)
    contributing = _contributing(attributions)

    outside: list[str] = []
    if allowed_paths:
        for item in contributing:
            if not path_is_allowed(item.path, allowed_paths) and item.path not in outside:
                outside.append(item.path)
        if outside:
            limitations.append("change outside allowed paths")

    test_serves = any(
        is_test_hunk(item) and item.serves_criteria for item in attributions
    )
    if contributing and not test_serves:
        limitations.append("No tests added for in-scope changes")

    variations = list(variations or [])
    if _split_vote_can_change_verdict(attributions, variations, verdict):
        confidence = "low"
    elif outside or disagreement or variations or context_omitted:
        confidence = "medium" if verdict != "insufficient_evidence" else "low"
    else:
        confidence = "high"
    if variations:
        limitations.append(
            "Hunk attribution varied across runs — needs review: "
            + ", ".join(str(item["hunk_id"]) for item in variations)
        )
    elif disagreement:
        limitations.append("Hunk attribution varied across runs — needs review.")

    return HunkScopeVerdict(
        scope_verdict=verdict,
        confidence=confidence,
        limitations=limitations,
        file_labels=file_labels_from_hunks(attributions),
        outside_allowed_paths=outside,
    )


def normalize_contribution_labels(
    attributions: list[HunkAttribution],
) -> tuple[list[HunkAttribution], list[dict[str, str]]]:
    """Keep test-file hunks as tests. Non-test implements/supports need a criterion.

    Empty serves_criteria on a non-test hunk is normalised to unrelated and
    recorded. The change is not silent. Test-file hunks are never rewritten to
    unrelated.
    """
    normalised: list[HunkAttribution] = []
    notes: list[dict[str, str]] = []
    for item in attributions:
        if item.judged and is_test_file_path(item.path, item.path_kind):
            if item.role != "test":
                notes.append(
                    {
                        "hunk_id": item.hunk_id,
                        "from_role": item.role,
                        "to_role": "test",
                        "reason": "hunks in test files keep role test",
                    }
                )
                normalised.append(replace(item, role="test"))
            else:
                normalised.append(item)
            continue
        if (
            item.judged
            and item.role in _CONTRIBUTING_ROLES
            and not item.serves_criteria
        ):
            notes.append(
                {
                    "hunk_id": item.hunk_id,
                    "from_role": item.role,
                    "to_role": "unrelated",
                    "reason": (
                        "role implements or supports requires at least one "
                        "served criterion"
                    ),
                }
            )
            normalised.append(replace(item, role="unrelated"))
            continue
        normalised.append(item)
    return normalised, notes


_ADDED_DEF = re.compile(r"^\+\s*(?:async\s+)?def\s+")
_WRITE = re.compile(
    r"\.\w+\s*(?:\+|-|\*|/)?=|\[[^\]]+\]\s*=|\.(?:add|append|update|pop|extend|remove|clear|discard)\("
)


def hunk_only_reads(hunk: DiffHunk | None) -> bool:
    """True when the hunk only adds a function that reads values and returns them."""
    if hunk is None:
        return False
    definitions = [line for line in hunk.added_lines if _ADDED_DEF.match(line)]
    if len(definitions) != 1:
        return False
    return not any(_WRITE.search(line[1:]) for line in hunk.changed_lines if line[:1] in "+-")


def _bare(line: str) -> str:
    return line[1:] if line[:1] in {"+", "-", " "} else line


def _module_name(path: str) -> str:
    text = path[:-3] if path.endswith(".py") else path
    return text.replace("\\", "/").replace("/", ".")


def _parse(source: str | None) -> ast.AST | None:
    if not source or not source.strip():
        return None
    try:
        return ast.parse(source)
    except SyntaxError:
        return None


def _body_head_text(raw: str) -> str | None:
    if raw.startswith("-") and not raw.startswith("---"):
        return None
    if raw[:1] in {"+", " "}:
        return raw[1:]
    return raw


def _locate_hunk_body(hunk: DiffHunk) -> int | None:
    """0-based head-file index of this hunk body, including split hunks."""
    source = (hunk.head_source or "").splitlines()
    wanted = [text for text in (_body_head_text(line) for line in hunk.body_lines) if text is not None]
    if not source or not wanted or len(wanted) > len(source):
        return None
    matches = [
        start
        for start in range(len(source) - len(wanted) + 1)
        if source[start : start + len(wanted)] == wanted
    ]
    if not matches:
        return None
    expected = hunk.new_start - 1
    if expected in matches:
        return expected
    return matches[0]


def _hunk_head_lines(hunk: DiffHunk) -> set[int]:
    """Head-file lines changed by this hunk, located in the head source when present."""
    located = _locate_hunk_body(hunk)
    if located is not None:
        lines: set[int] = set()
        cursor = located
        for raw in hunk.body_lines:
            if raw.startswith("-") and not raw.startswith("---"):
                continue
            cursor += 1
            if raw.startswith("+") and not raw.startswith("+++"):
                lines.add(cursor)
        return lines
    from app.change_intelligence.analysis.hunk_inventory import head_lines_for_evidence

    mapped = [line for line in hunk.changed_lines if line[:1] in {"+", "-"}]
    return {number for number in head_lines_for_evidence(hunk, mapped) if number}


def _overlaps(node: ast.AST, lines: set[int]) -> bool:
    start = getattr(node, "lineno", None)
    end = getattr(node, "end_lineno", None) or start
    if start is None or end is None or not lines:
        return False
    return any(start <= line <= end for line in lines)


def _assigned_names(node: ast.AST) -> set[str]:
    names: set[str] = set()
    if isinstance(node, ast.Assign):
        targets = node.targets
    elif isinstance(node, ast.AnnAssign):
        targets = [node.target]
    else:
        return names
    for target in targets:
        if isinstance(target, ast.Name):
            names.add(target.id)
    return names


def defined_symbols(hunk: DiffHunk) -> set[str]:
    """Symbols whose head-file definition overlaps this hunk. Imports define nothing."""
    lines = _hunk_head_lines(hunk)
    tree = _parse(hunk.head_source) if hunk.path.endswith(".py") else None
    names: set[str] = set()
    if tree is not None and lines:
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and _overlaps(node, lines):
                names.add(node.name)
        for node in getattr(tree, "body", []):
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and _overlaps(node, lines):
                names.update(_assigned_names(node))
        return names
    source = "\n".join(_bare(line) for line in hunk.added_lines)
    for line in source.splitlines():
        match = re.match(r"^\s*(?:async\s+)?(?:def|class)\s+([A-Za-z_][\w]*)", line)
        if match:
            names.add(match.group(1))
            continue
        match = re.match(r"^([A-Za-z_][\w]*)\s*(?::[^=]+)?=", line)
        if match:
            names.add(match.group(1))
    return names


def imported_names(hunk: DiffHunk) -> set[str]:
    """Names bound by import lines in this hunk. An import does not define them."""
    names: set[str] = set()
    for line in hunk.added_lines:
        text = _bare(line).strip()
        if text.startswith("from ") and " import " in text:
            tail = text.split(" import ", 1)[1]
        elif text.startswith("import "):
            tail = text[len("import ") :]
        else:
            continue
        for part in tail.split(","):
            token = part.strip().strip("()")
            if not token or token == "*":
                continue
            pieces = token.split()
            names.add(pieces[-1] if " as " in token else pieces[0].split(".")[-1])
    return names


def _import_only(hunk: DiffHunk) -> bool:
    saw_import = False
    for line in hunk.added_lines:
        text = _bare(line).strip()
        if not text or text.startswith("#"):
            continue
        if text.startswith(("import ", "from ")) or text[:1] in {")", "("} or text.endswith(","):
            saw_import = True
            continue
        return False
    return saw_import


def _resolve_import_module(path: str, module: str | None, level: int) -> str:
    if level <= 0:
        return module or ""
    package = _module_name(path).split(".")[:-1]
    if level > 1:
        package = package[: max(len(package) - (level - 1), 0)]
    parts = [*package, *(module.split(".") if module else [])]
    return ".".join(part for part in parts if part)


def _file_imports(source: str | None, path: str) -> dict[str, tuple[str, str]]:
    """Local name -> (module, original name) for imports in one file."""
    tree = _parse(source)
    found: dict[str, tuple[str, str]] = {}
    if tree is None:
        return found
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = _resolve_import_module(path, node.module, node.level or 0)
            if not module:
                continue
            for alias in node.names:
                if alias.name == "*":
                    continue
                found[alias.asname or alias.name] = (module, alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                found[alias.asname or alias.name.split(".")[0]] = (alias.name, alias.name.split(".")[-1])
    return found


def _attribute_chain(node: ast.AST) -> str | None:
    parts: list[str] = []
    current: ast.AST | None = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        return None
    parts.append(current.id)
    return ".".join(reversed(parts))


def _reference_lines(hunk: DiffHunk) -> list[tuple[str, str]]:
    """Return (line text, referenced name) for functions this hunk overlaps."""
    source = hunk.head_source or ""
    lines = _hunk_head_lines(hunk)
    tree = _parse(source) if hunk.path.endswith(".py") else None
    source_lines = source.splitlines()
    found: list[tuple[str, str]] = []
    if tree is None or not lines:
        return found
    overlapping = [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and _overlaps(node, lines)
    ]
    bodies = [
        node
        for node in overlapping
        if not any(
            other is not node
            and getattr(node, "lineno", 0) <= getattr(other, "lineno", 0)
            and (getattr(other, "end_lineno", 0) or 0) <= (getattr(node, "end_lineno", 0) or 0)
            for other in overlapping
        )
    ]
    if not bodies:
        return found
    imports = _file_imports(source, hunk.path)
    for body in bodies:
        for node in ast.walk(body):
            line_no = getattr(node, "lineno", None)
            text = source_lines[line_no - 1] if line_no and line_no <= len(source_lines) else ""
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                found.append((text, node.id))
                imported = imports.get(node.id)
                if imported:
                    found.append((text, f"{imported[0]}.{imported[1]}"))
            elif isinstance(node, ast.Attribute):
                chain = _attribute_chain(node)
                if chain:
                    found.append((text, chain))
                    root, _, rest = chain.partition(".")
                    imported = imports.get(root)
                    if imported and rest:
                        found.append((text, f"{imported[0]}.{rest}"))
    return found


def _criterion_evidence(attributions: list[HunkAttribution]) -> set[str]:
    lines: set[str] = set()
    for item in attributions:
        for _criterion, evidence in item.evidence_by_criterion:
            for line in evidence:
                text = _bare(str(line)).strip()
                if text:
                    lines.add(text)
    return lines


def _other_task_citations(cross_task_impacts: list[dict] | None) -> tuple[set[str], set[str]]:
    cited_lines: set[str] = set()
    cited_text: list[str] = []
    for row in cross_task_impacts or []:
        if str(row.get("impact_type") or "") != "implements_other_task":
            continue
        for line in row.get("evidence") or []:
            if isinstance(line, dict):
                line = line.get("line") or ""
            text = _bare(str(line)).strip()
            if text:
                cited_lines.add(text)
                cited_text.append(text)
        for item in row.get("criteria") or []:
            if not isinstance(item, dict):
                continue
            for line in item.get("evidence_lines") or []:
                text = _bare(str(line)).strip()
                if text:
                    cited_lines.add(text)
                    cited_text.append(text)
    return cited_lines, set(cited_text)


def _owned_by_other_task(hunk: DiffHunk, symbols: set[str], cited_lines: set[str], cited_text: set[str]) -> bool:
    own = {_bare(line).strip() for line in hunk.changed_lines if _bare(line).strip()}
    if own & cited_lines:
        return True
    blob = "\n".join(cited_text)
    return any(re.search(rf"\b{re.escape(symbol)}\b", blob) for symbol in symbols if symbol)


def _public_use_lacks_criterion_evidence(
    symbols: set[str],
    references: list[tuple[str, str]],
    criterion_lines: set[str],
) -> bool:
    public = {symbol for symbol in symbols if symbol and not symbol.startswith("_")}
    if not public or (symbols - public):
        return False
    matched = [
        line.strip()
        for line, name in references
        if name in public or name.split(".")[-1] in public
    ]
    if not matched:
        return False
    return not any(line in criterion_lines for line in matched)


def helper_users(
    attributions: list[HunkAttribution],
    hunks: list[DiffHunk],
) -> dict[str, tuple[str, ...]]:
    """Map an unrelated helper hunk to the implementing symbols that reference it."""
    by_id = {hunk.hunk_id: hunk for hunk in hunks}
    implementers = [
        item
        for item in attributions
        if item.role == "implements" and not is_test_hunk(item)
    ]
    references = {
        item.hunk_id: _reference_lines(by_id[item.hunk_id])
        for item in implementers
        if item.hunk_id in by_id
    }
    users: dict[str, list[str]] = {}
    for helper in attributions:
        if helper.role != "unrelated" or is_test_hunk(helper):
            continue
        helper_hunk = by_id.get(helper.hunk_id)
        if helper_hunk is None:
            continue
        module = _module_name(helper_hunk.path)
        defined = defined_symbols(helper_hunk)
        imported = imported_names(helper_hunk) if _import_only(helper_hunk) else set()
        if not defined and not imported:
            continue
        for item in implementers:
            if item.hunk_id == helper.hunk_id or item.hunk_id not in references:
                continue
            user_hunk = by_id[item.hunk_id]
            names = {name for _line, name in references[item.hunk_id]}
            bare = {name.split(".")[-1] for name in names}
            linked = False
            if defined and user_hunk.path == helper_hunk.path and defined & bare:
                linked = True
            if defined and any(f"{module}.{symbol}" in names for symbol in defined):
                linked = True
            if imported and user_hunk.path == helper_hunk.path and imported & bare:
                linked = True
            if not linked:
                continue
            symbol = (item.enclosing_symbol or user_hunk.enclosing_symbol or item.hunk_id).split(".")[-1]
            users.setdefault(helper.hunk_id, [])
            if symbol not in users[helper.hunk_id]:
                users[helper.hunk_id].append(symbol)
    return {hunk_id: tuple(symbols) for hunk_id, symbols in users.items()}


def promote_used_helpers(
    attributions: list[HunkAttribution],
    hunks: list[DiffHunk],
    *,
    cross_task_impacts: list[dict] | None = None,
) -> tuple[list[HunkAttribution], list[dict[str, str]]]:
    """Raise an unrelated helper to supports. Never change any other role."""
    by_id = {hunk.hunk_id: hunk for hunk in hunks}
    users = helper_users(attributions, hunks)
    criterion_lines = _criterion_evidence(attributions)
    cited_lines, cited_text = _other_task_citations(cross_task_impacts)
    references = [
        pair
        for item in attributions
        if item.role == "implements" and item.hunk_id in by_id
        for pair in _reference_lines(by_id[item.hunk_id])
    ]
    criteria_by_user: dict[str, set[str]] = {}
    for item in attributions:
        if item.role != "implements" or is_test_hunk(item):
            continue
        symbol = (item.enclosing_symbol or item.hunk_id).split(".")[-1]
        criteria_by_user.setdefault(symbol, set()).update(item.serves_criteria)
    updated: list[HunkAttribution] = []
    notes: list[dict[str, str]] = []
    for item in attributions:
        symbols = users.get(item.hunk_id)
        hunk = by_id.get(item.hunk_id)
        if item.role != "unrelated" or not symbols or hunk is None or is_test_hunk(item):
            updated.append(item)
            continue
        owned = defined_symbols(hunk) | (imported_names(hunk) if _import_only(hunk) else set())
        if _owned_by_other_task(hunk, owned, cited_lines, cited_text):
            updated.append(item)
            continue
        if _public_use_lacks_criterion_evidence(owned, references, criterion_lines):
            updated.append(item)
            continue
        criteria = tuple(
            sorted(
                {
                    criterion
                    for symbol in symbols
                    for criterion in criteria_by_user.get(symbol, ())
                }
            )
        )
        reason = "used by " + ", ".join(symbols)
        notes.append(
            {
                "hunk_id": item.hunk_id,
                "from_role": "unrelated",
                "to_role": "supports",
                "reason": reason,
            }
        )
        updated.append(replace(item, role="supports", serves_criteria=criteria or item.serves_criteria))
    return updated, notes


def veto_read_only_display(
    attributions: list[HunkAttribution],
    hunks: list[DiffHunk],
) -> tuple[list[HunkAttribution], list[dict[str, str]]]:
    """A read-only display does not serve a criterion another hunk already implements."""
    by_id = {hunk.hunk_id: hunk for hunk in hunks}
    writers = {
        criterion
        for item in attributions
        if item.role == "implements" and not hunk_only_reads(by_id.get(item.hunk_id))
        for criterion in item.serves_criteria
    }
    updated: list[HunkAttribution] = []
    notes: list[dict[str, str]] = []
    for item in attributions:
        served = set(item.serves_criteria)
        if (
            item.role in _CONTRIBUTING_ROLES
            and served
            and served <= writers
            and hunk_only_reads(by_id.get(item.hunk_id))
        ):
            notes.append(
                {
                    "hunk_id": item.hunk_id,
                    "from_role": item.role,
                    "to_role": "unrelated",
                    "reason": (
                        "hunk only reads, reports or displays data produced by "
                        "the task's behaviour"
                    ),
                }
            )
            updated.append(replace(item, role="unrelated", serves_criteria=()))
            continue
        updated.append(item)
    return updated, notes


def attributed_criteria(attributions: list[HunkAttribution]) -> set[str]:
    served: set[str] = set()
    for item in attributions:
        if item.role in _CONTRIBUTING_ROLES or is_test_hunk(item):
            served.update(item.serves_criteria)
    return served
