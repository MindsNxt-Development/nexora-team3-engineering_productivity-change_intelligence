"""Phase 5.4.1 — base/head file and symbol change detection."""

from __future__ import annotations

import textwrap
from hashlib import sha1

from app.change_intelligence.schemas.dependency_extraction import (
    DependencyExtractionResult,
    ExtractionCoverage,
)
from app.change_intelligence.schemas.impact import (
    ChangedSymbol,
    ChangedSymbolBasis,
    CodeSymbol,
    ImpactEvidenceReference,
    ImpactRelationshipKind,
)
from app.change_intelligence.schemas.repository_impact import (
    BaseHeadChangeSummary,
    FileRevisionChange,
    FileRevisionChangeKind,
    SymbolRevisionChange,
    SymbolRevisionChangeKind,
)
from app.change_intelligence.schemas.repository_snapshot import SnapshotFileAvailability

_ABSENT = {
    SnapshotFileAvailability.MISSING.value,
}

_NON_COMPARABLE = {
    SnapshotFileAvailability.TRUNCATED.value,
    SnapshotFileAvailability.BINARY.value,
    SnapshotFileAvailability.UNSUPPORTED.value,
}


def _is_absent(availability: str | None) -> bool:
    return availability is None or availability in _ABSENT


def _is_available(availability: str | None) -> bool:
    return availability == SnapshotFileAvailability.AVAILABLE.value


def _stable_symbol_key(symbol: CodeSymbol) -> str:
    module = symbol.module_id or symbol.file_path
    qual = symbol.qualname or symbol.name
    return f"{module}|{qual}|{symbol.kind.value}"


def _symbol_signature(symbol: CodeSymbol) -> str:
    """Revision-agnostic structural signature for modification detection."""
    decorators = ",".join(symbol.decorators or [])
    bases = ",".join(symbol.base_expressions or [])
    span = f"{symbol.start_line or 0}-{symbol.end_line or 0}"
    return f"{symbol.kind.value}|{decorators}|{bases}|{span}"


def _symbol_shape(symbol: CodeSymbol) -> str:
    decorators = ",".join(symbol.decorators or [])
    bases = ",".join(symbol.base_expressions or [])
    return f"{symbol.kind.value}|{decorators}|{bases}"


def _symbol_source(symbol: CodeSymbol, content: str | None) -> str | None:
    """The symbol's own source lines, dedented, or None when they cannot be located."""
    if content is None or symbol.start_line is None or symbol.end_line is None:
        return None
    lines = content.splitlines()
    if symbol.start_line < 1 or symbol.end_line < symbol.start_line or symbol.end_line > len(lines):
        return None
    return textwrap.dedent("\n".join(lines[symbol.start_line - 1 : symbol.end_line]))


def _symbol_modified(
    base: CodeSymbol,
    head: CodeSymbol,
    *,
    base_content: str | None,
    head_content: str | None,
    file_modified: bool,
) -> bool:
    """Compare symbol source when both revisions supply it.

    A line shift caused by edits elsewhere in the file does not modify a
    symbol. Without source for both sides, any symbol in a modified file, or
    with a different span, is treated as modified.
    """
    base_source = _symbol_source(base, base_content)
    head_source = _symbol_source(head, head_content)
    if base_source is not None and head_source is not None:
        return _symbol_shape(base) != _symbol_shape(head) or base_source != head_source
    return _symbol_signature(base) != _symbol_signature(head) or file_modified


def detect_base_head_changes(
    *,
    repository_id: str,
    base: DependencyExtractionResult,
    head: DependencyExtractionResult,
    base_content: dict[str, str | None] | None = None,
    head_content: dict[str, str | None] | None = None,
    base_availability: dict[str, str] | None = None,
    head_availability: dict[str, str] | None = None,
) -> BaseHeadChangeSummary:
    """Compare two extraction results (optionally with snapshot content maps)."""
    base_content = base_content or {}
    head_content = head_content or {}
    base_availability = base_availability or _infer_availability(base)
    head_availability = head_availability or _infer_availability(head)

    all_paths = sorted(set(base_availability) | set(head_availability))
    file_changes: list[FileRevisionChange] = []
    added_files: list[str] = []
    modified_files: list[str] = []
    deleted_files: list[str] = []
    unavailable_files: list[str] = []
    limitations: list[str] = []

    for path in all_paths:
        b_av = base_availability.get(path)
        h_av = head_availability.get(path)
        change, note = _classify_file(
            path=path,
            base_availability=b_av,
            head_availability=h_av,
            base_content=base_content.get(path),
            head_content=head_content.get(path),
            base_revision=base.revision,
            head_revision=head.revision,
        )
        file_changes.append(change)
        if change.change_kind == FileRevisionChangeKind.ADDED:
            added_files.append(path)
        elif change.change_kind == FileRevisionChangeKind.MODIFIED:
            modified_files.append(path)
        elif change.change_kind == FileRevisionChangeKind.DELETED:
            deleted_files.append(path)
        elif change.change_kind == FileRevisionChangeKind.COMPARISON_UNAVAILABLE:
            unavailable_files.append(path)
            if note:
                limitations.append(note)

    # Symbol comparison uses revision-agnostic keys.
    base_symbols = {_stable_symbol_key(s): s for s in base.symbols}
    head_symbols = {_stable_symbol_key(s): s for s in head.symbols}
    symbol_changes: list[SymbolRevisionChange] = []

    changed_paths = set(added_files) | set(modified_files) | set(deleted_files)
    unchanged_paths = {
        c.path
        for c in file_changes
        if c.change_kind == FileRevisionChangeKind.UNCHANGED
    }

    for key in sorted(set(base_symbols) | set(head_symbols)):
        b_sym = base_symbols.get(key)
        h_sym = head_symbols.get(key)
        path = (h_sym or b_sym).file_path  # type: ignore[union-attr]
        if path in unchanged_paths and b_sym is not None and h_sym is not None:
            # File content identical — treat symbols as unchanged.
            continue
        if path not in changed_paths and path not in unavailable_files:
            # Present on both sides with identical content path classification.
            if b_sym is not None and h_sym is not None:
                if _symbol_signature(b_sym) == _symbol_signature(h_sym):
                    continue

        if b_sym is None and h_sym is not None:
            symbol_changes.append(
                _symbol_change(
                    kind=SymbolRevisionChangeKind.ADDED,
                    head=h_sym,
                    base=None,
                    basis=ChangedSymbolBasis.SYMBOL_ADDED
                    if path not in added_files
                    else ChangedSymbolBasis.FILE_ADDED,
                    explanation=f"Symbol '{h_sym.qualname or h_sym.name}' added at head.",
                )
            )
        elif h_sym is None and b_sym is not None:
            symbol_changes.append(
                _symbol_change(
                    kind=SymbolRevisionChangeKind.DELETED,
                    head=None,
                    base=b_sym,
                    basis=ChangedSymbolBasis.SYMBOL_REMOVED
                    if path not in deleted_files
                    else ChangedSymbolBasis.FILE_REMOVED,
                    explanation=f"Symbol '{b_sym.qualname or b_sym.name}' removed at head.",
                )
            )
        elif b_sym is not None and h_sym is not None:
            if _symbol_modified(
                b_sym,
                h_sym,
                base_content=base_content.get(b_sym.file_path),
                head_content=head_content.get(h_sym.file_path),
                file_modified=path in modified_files,
            ):
                symbol_changes.append(
                    _symbol_change(
                        kind=SymbolRevisionChangeKind.MODIFIED,
                        head=h_sym,
                        base=b_sym,
                        basis=ChangedSymbolBasis.SYMBOL_MODIFIED,
                        explanation=(
                            f"Symbol '{h_sym.qualname or h_sym.name}' changed between "
                            f"base and head."
                        ),
                    )
                )

    symbol_changes.sort(
        key=lambda item: (item.file_path, item.qualname or item.name, item.change_kind.value)
    )
    file_changes = _annotate_possible_renames(
        file_changes,
        base_content=base_content,
        head_content=head_content,
        limitations=limitations,
    )
    file_changes.sort(key=lambda item: item.path)

    added_n = sum(
        1 for s in symbol_changes if s.change_kind == SymbolRevisionChangeKind.ADDED
    )
    modified_n = sum(
        1 for s in symbol_changes if s.change_kind == SymbolRevisionChangeKind.MODIFIED
    )
    deleted_n = sum(
        1 for s in symbol_changes if s.change_kind == SymbolRevisionChangeKind.DELETED
    )

    limitations.extend(base.coverage.limitations[:3])
    limitations.extend(head.coverage.limitations[:3])
    limitations = list(dict.fromkeys(limitations))

    explanation = (
        f"Compared base {base.revision[:12]}… to head {head.revision[:12]}…: "
        f"{len(added_files)} added, {len(modified_files)} modified, "
        f"{len(deleted_files)} deleted file(s); "
        f"{added_n} added, {modified_n} modified, {deleted_n} deleted symbol(s)."
    )
    return BaseHeadChangeSummary(
        repository_id=repository_id,
        base_revision=base.revision,
        head_revision=head.revision,
        file_changes=file_changes,
        symbol_changes=symbol_changes,
        added_files=sorted(added_files),
        modified_files=sorted(modified_files),
        deleted_files=sorted(deleted_files),
        unavailable_files=sorted(unavailable_files),
        added_symbol_count=added_n,
        modified_symbol_count=modified_n,
        deleted_symbol_count=deleted_n,
        limitations=limitations,
        explanation=explanation,
    )


def _annotate_possible_renames(
    file_changes: list[FileRevisionChange],
    *,
    base_content: dict[str, str | None],
    head_content: dict[str, str | None],
    limitations: list[str],
) -> list[FileRevisionChange]:
    """Pair content-identical deleted↔added paths as possible renames (1:1).

    Does not rewrite change_kind or invent impact — annotation only.
    """
    deleted = [
        c
        for c in file_changes
        if c.change_kind == FileRevisionChangeKind.DELETED
        and base_content.get(c.path) is not None
    ]
    added = [
        c
        for c in file_changes
        if c.change_kind == FileRevisionChangeKind.ADDED
        and head_content.get(c.path) is not None
    ]
    # Group by exact content; only annotate when exactly one deleted and one added share it.
    by_content: dict[str, dict[str, list[FileRevisionChange]]] = {}
    for item in deleted:
        body = base_content.get(item.path) or ""
        by_content.setdefault(body, {"deleted": [], "added": []})["deleted"].append(item)
    for item in added:
        body = head_content.get(item.path) or ""
        by_content.setdefault(body, {"deleted": [], "added": []})["added"].append(item)

    peer_map: dict[str, str] = {}
    for body, groups in by_content.items():
        if not body:
            continue
        if len(groups["deleted"]) == 1 and len(groups["added"]) == 1:
            d_path = groups["deleted"][0].path
            a_path = groups["added"][0].path
            peer_map[d_path] = a_path
            peer_map[a_path] = d_path
            limitations.append(
                f"Possible rename detected by identical content: "
                f"'{d_path}' → '{a_path}' (not treated as a single change kind)"
            )

    if not peer_map:
        return file_changes
    updated: list[FileRevisionChange] = []
    for item in file_changes:
        peer = peer_map.get(item.path)
        if peer is None:
            updated.append(item)
            continue
        updated.append(
            item.model_copy(
                update={
                    "possible_rename_peer": peer,
                    "explanation": (
                        f"{item.explanation} Possible rename peer: '{peer}' "
                        "(content-identical add/delete pair)."
                    ),
                }
            )
        )
    return updated


def _infer_availability(extraction: DependencyExtractionResult) -> dict[str, str]:
    coverage: ExtractionCoverage = extraction.coverage
    result: dict[str, str] = {}
    for path in extraction.analyzed_files:
        result[path] = SnapshotFileAvailability.AVAILABLE.value
    for path in coverage.missing_files:
        result[path] = SnapshotFileAvailability.MISSING.value
    for path in coverage.truncated_files:
        result[path] = SnapshotFileAvailability.TRUNCATED.value
    for path in coverage.binary_files:
        result[path] = SnapshotFileAvailability.BINARY.value
    for path in coverage.unsupported_files:
        result[path] = SnapshotFileAvailability.UNSUPPORTED.value
    for path in coverage.syntax_error_files:
        result.setdefault(path, SnapshotFileAvailability.AVAILABLE.value)
    for path in coverage.python_files_discovered:
        result.setdefault(path, SnapshotFileAvailability.AVAILABLE.value)
    for module in extraction.modules:
        result.setdefault(module.path, SnapshotFileAvailability.AVAILABLE.value)
    return result


def _classify_file(
    *,
    path: str,
    base_availability: str | None,
    head_availability: str | None,
    base_content: str | None,
    head_content: str | None,
    base_revision: str,
    head_revision: str,
) -> tuple[FileRevisionChange, str | None]:
    evidence = [
        ImpactEvidenceReference(
            source_file_path=path,
            method="base_head_file_compare",
            revision=head_revision,
            explanation="Base/head path comparison",
        )
    ]
    base_absent = _is_absent(base_availability)
    head_absent = _is_absent(head_availability)

    # Added: absent/missing on base, available on head.
    if base_absent and _is_available(head_availability):
        return (
            FileRevisionChange(
                path=path,
                change_kind=FileRevisionChangeKind.ADDED,
                base_availability=base_availability,
                head_availability=head_availability,
                evidence=evidence,
                explanation=f"Path added at head revision {head_revision[:12]}…",
            ),
            None,
        )
    # Deleted: available on base, absent/missing on head.
    if head_absent and _is_available(base_availability):
        return (
            FileRevisionChange(
                path=path,
                change_kind=FileRevisionChangeKind.DELETED,
                base_availability=base_availability,
                head_availability=head_availability,
                evidence=evidence,
                explanation=f"Path deleted at head (present on base {base_revision[:12]}…)",
            ),
            None,
        )

    # Head-only or base-only non-comparable availability.
    if base_absent and head_availability in _NON_COMPARABLE:
        return (
            FileRevisionChange(
                path=path,
                change_kind=FileRevisionChangeKind.COMPARISON_UNAVAILABLE,
                base_availability=base_availability,
                head_availability=head_availability,
                evidence=evidence,
                explanation=(
                    f"Path appears only on head with availability "
                    f"'{head_availability}' — structural compare skipped."
                ),
            ),
            f"Unavailable head-only path: {path} ({head_availability})",
        )
    if head_absent and base_availability in _NON_COMPARABLE:
        return (
            FileRevisionChange(
                path=path,
                change_kind=FileRevisionChangeKind.COMPARISON_UNAVAILABLE,
                base_availability=base_availability,
                head_availability=head_availability,
                evidence=evidence,
                explanation=(
                    f"Path appears only on base with availability "
                    f"'{base_availability}' — structural compare skipped."
                ),
            ),
            f"Unavailable base-only path: {path} ({base_availability})",
        )

    if (
        (base_availability in _NON_COMPARABLE)
        or (head_availability in _NON_COMPARABLE)
        or base_absent
        or head_absent
    ):
        return (
            FileRevisionChange(
                path=path,
                change_kind=FileRevisionChangeKind.COMPARISON_UNAVAILABLE,
                base_availability=base_availability,
                head_availability=head_availability,
                evidence=evidence,
                explanation=(
                    f"Cannot compare path — base={base_availability}, "
                    f"head={head_availability}."
                ),
            ),
            f"Unavailable comparison for {path}",
        )

    if base_content is not None and head_content is not None:
        if base_content == head_content:
            kind = FileRevisionChangeKind.UNCHANGED
            explanation = "File content identical between base and head."
        else:
            kind = FileRevisionChangeKind.MODIFIED
            explanation = "File content differs between base and head."
    elif base_content is None and head_content is None:
        # Fallback without raw content: treat as unchanged unless coverage differs.
        kind = FileRevisionChangeKind.UNCHANGED
        explanation = (
            "Both revisions list the path as available; raw content was not "
            "supplied for byte comparison — treated as unchanged at file level."
        )
    else:
        kind = FileRevisionChangeKind.MODIFIED
        explanation = "Content available on only one revision — treated as modified."

    return (
        FileRevisionChange(
            path=path,
            change_kind=kind,
            base_availability=base_availability,
            head_availability=head_availability,
            evidence=evidence,
            explanation=explanation,
        ),
        None,
    )


def _symbol_change(
    *,
    kind: SymbolRevisionChangeKind,
    head: CodeSymbol | None,
    base: CodeSymbol | None,
    basis: ChangedSymbolBasis,
    explanation: str,
) -> SymbolRevisionChange:
    symbol = head or base
    assert symbol is not None
    key = _stable_symbol_key(symbol)
    changed = ChangedSymbol(
        file_path=symbol.file_path,
        symbol_id=(head.symbol_id if head else None)
        or (base.symbol_id if base else None),
        symbol_name=symbol.qualname or symbol.name,
        change_basis=basis,
        evidence=[
            ImpactEvidenceReference(
                source_file_path=symbol.file_path,
                symbol_name=symbol.qualname or symbol.name,
                relationship_kind=ImpactRelationshipKind.CHANGED_COMPONENT,
                start_line=symbol.start_line,
                end_line=symbol.end_line,
                method="base_head_symbol_compare",
                revision=symbol.revision,
                explanation=explanation,
            )
        ],
    )
    return SymbolRevisionChange(
        stable_key=key,
        change_kind=kind,
        file_path=symbol.file_path,
        module_id=symbol.module_id,
        qualname=symbol.qualname,
        name=symbol.name,
        kind=symbol.kind.value,
        base_symbol_id=base.symbol_id if base else None,
        head_symbol_id=head.symbol_id if head else None,
        changed_symbol=changed,
        evidence=list(changed.evidence),
        explanation=explanation,
    )


def change_summary_fingerprint(summary: BaseHeadChangeSummary) -> str:
    raw = "|".join(
        [
            summary.base_revision,
            summary.head_revision,
            *summary.added_files,
            *summary.modified_files,
            *summary.deleted_files,
            *(f"{s.stable_key}:{s.change_kind.value}" for s in summary.symbol_changes),
        ]
    )
    return sha1(raw.encode()).hexdigest()
