# Change Intelligence Phase 5.3.1–5.3.3 — Extraction Schemas, Inventory, AST Parse, Import & Symbol Extraction

## 1. Extraction schema

`schemas/dependency_extraction.py` introduces `DependencyExtractionResult` — a **separate** envelope from `RepositoryImpactAnalysisResult`.

It carries repository/revision identity, status, modules, symbols, syntactic imports, optional symbol references (empty in this phase), dynamic-import observations, file-level errors, analyzed/skipped files, and `ExtractionCoverage`.

No impact findings, risk scores, or graph edges are produced.

## 2. Repository inventory contract

`RepositorySnapshotProvider.list_paths(RepositoryPathInventoryRequest) -> RepositoryPathInventoryResult`

- Returns known **existing** paths at a revision (mock omits `MISSING` entries).
- `completeness=complete` for the mock inventory of that revision.
- Does **not** load file contents.
- Does **not** imply a selected-path snapshot covered the whole repo.
- Unknown repository/revision → `repository_not_found` / `revision_not_found` with `completeness=unavailable`.

`get_snapshot` behavior is unchanged.

## 3. Module identity rules

`analysis/module_index.py` / `build_module_index`:

| Path | Kind | Module id |
| --- | --- | --- |
| `pkg/__init__.py` (regular packages) | `package` | `pkg` |
| `pkg/mod.py` (ancestors have `__init__.py`) | `regular_module` | `pkg.mod` |
| `standalone.py` | `regular_module` | `standalone` |
| Outside package boundaries | `script` | path-derived dotted id + notes |
| Namespace-style paths | notes mark unsupported; not silent packages | — |

Same basename in different packages → distinct ids (`packages.pkg_a.util` vs `packages.pkg_b.util`). No fuzzy matching.

## 4. Python parser behavior

`analysis/python_parser.py` uses:

```python
ast.parse(source, filename=path, mode="exec", type_comments=True)
```

Never `exec`, `eval`, or `importlib` of repository modules.

## 5. File eligibility and skip rules

Parse only when: `.py` + `availability=available` + content present + not truncated.

Skip with explicit `ExtractionFileError`: missing, binary, unsupported, truncated, non-Python, size limit.

Defaults: max source **1 MiB**; max files per extraction **500**.

## 6. Import extraction

`analysis/import_extractor.py` extracts `ast.Import` / `ast.ImportFrom` only (no resolution).

Captures absolute/from/relative forms, aliases, multiple names, relative level, line/column, declaration kind, conditional / `TYPE_CHECKING` / function-scope flags, statement text.

Obvious dynamic sites (`__import__`, `importlib.import_module`) become `DynamicImportObservation` limitations — not resolved edges.

## 7. Symbol extraction

`analysis/symbol_extractor.py` extracts functions, async functions, classes, nested defs/classes, methods.

Method kinds use decorator evidence (`staticmethod` / `classmethod`) — never name heuristics.

Stable id: `sym:{revision}:{module_id}:{qualname}`.

Captures decorators and base **expressions** (unresolved).

## 8. Conditional and TYPE_CHECKING imports

Imports inside `if TYPE_CHECKING:`, other `if` branches, `try/except`, and function bodies are **kept** with `is_conditional` / `is_type_checking` / `in_function_scope` flags. They are not claimed as runtime-executed.

## 9. Error handling

Per-file parse failures (including syntax errors) are recorded in `file_errors`. Other files continue. One broken file does not fail the whole extraction.

## 10. Resource limits

Documented defaults above; overridable on `DependencyExtractionService` constructor. Oversized files → `SIZE_LIMIT` skip. Excess path counts truncated with a limitation note.

## 11. Coverage semantics

`ExtractionCoverage.complete_repository_analysis` is always `false` in this phase. Coverage lists discovered/parsed/skipped Python paths and non-analyzable categories.

## 12. Explicit limitations

- Import resolution is delivered in Phase 5.3.4 — see
  [`CHANGE_INTELLIGENCE_PHASE5_3_4.md`](CHANGE_INTELLIGENCE_PHASE5_3_4.md).
- No symbol-reference extraction, call detection, inheritance resolution, or dependency graph.
- No impact traversal, API, UI, persistence, or live GitHub.
- Namespace packages deferred.

## 13. Future resolver and graph integration points

Phase 5.3.4 resolves imports in place on `ImportDependency`. Later phases should:

1. Add reference/call extractors without changing the snapshot provider.
2. Build graphs into additive edge schemas.
3. Keep `DependencyExtractionResult` separate from impact findings.

Phase 5.3 overview (pipeline through 5.3.7):
[`CHANGE_INTELLIGENCE_PHASE5_3.md`](CHANGE_INTELLIGENCE_PHASE5_3.md).
