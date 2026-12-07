# Change Intelligence Phase 5.3 — Dependency Analysis Pipeline

## 1. Purpose and scope

Phase 5.3 builds a **CI-owned, revision-isolated structural dependency pipeline** for
Python repositories. It extracts modules, symbols, imports, references/calls, and a
deterministic dependency graph from repository snapshots.

This phase does **not** implement:

- Dependency traversal or reachability
- Direct / indirect impact analysis
- Changed-symbol comparison
- Risk scoring or deployment readiness
- Production intelligence / RCA
- Public API or UI surfaces for extraction
- Persistence of extraction results
- Live GitHub Contents/Trees integration
- LLM integration

Subphase docs:

| Subphase | Doc |
| --- | --- |
| 5.3.1–5.3.3 | [`CHANGE_INTELLIGENCE_PHASE5_3_1_5_3_3.md`](CHANGE_INTELLIGENCE_PHASE5_3_1_5_3_3.md) |
| 5.3.4 | [`CHANGE_INTELLIGENCE_PHASE5_3_4.md`](CHANGE_INTELLIGENCE_PHASE5_3_4.md) |
| 5.3.5 | [`CHANGE_INTELLIGENCE_PHASE5_3_5.md`](CHANGE_INTELLIGENCE_PHASE5_3_5.md) |
| 5.3.6 | [`CHANGE_INTELLIGENCE_PHASE5_3_6.md`](CHANGE_INTELLIGENCE_PHASE5_3_6.md) |

Prerequisite contracts: [`CHANGE_INTELLIGENCE_PHASE5_1_5_2.md`](CHANGE_INTELLIGENCE_PHASE5_1_5_2.md).

## 2. Pipeline architecture

```text
Repository inventory (list_paths)
  → Selected-path snapshot (get_snapshot)
  → Module index (path → module_id)
  → Safe AST parse (stdlib ast; per-file skip/fail)
  → Import extraction + symbol extraction
  → Import resolution (classification + evidence)
  → Symbol reference / call extraction
  → Dependency graph construction
  → DependencyExtractionResult
```

Orchestrator: `DependencyExtractionService`
(`app/change_intelligence/analysis/extraction_service.py`).

| Stage | Module |
| --- | --- |
| Inventory / snapshot | `RepositorySnapshotProvider` |
| Module identity | `analysis/module_index.py` |
| Parse | `analysis/python_parser.py` |
| Imports | `analysis/import_extractor.py` |
| Symbols | `analysis/symbol_extractor.py` |
| Resolve | `analysis/import_resolver.py` |
| References / calls | `analysis/reference_extractor.py` |
| Graph | `analysis/graph_builder.py` |

DI: `get_dependency_extraction_service` → wraps the snapshot provider.
**No public HTTP extract/impact route** was added in Phase 5.3.

Base and head revisions are analyzed independently. Each result carries its own
`revision`, module IDs, graph nodes/edges, and fingerprint. Content from one
revision never leaks into another.

## 3. Module and symbol identity

### Modules

- Built from `.py` paths present in the snapshot (non-`missing`).
- Package modules require `__init__.py` on the path chain.
- Namespace packages without `__init__.py` are unsupported (recorded in limitations).
- IDs are deterministic: dotted module path relative to repository root
  (e.g. `packages.alpha.mod_a`).

### Symbols

- Top-level functions, classes, methods, and nested functions (kind-aware).
- `symbol_id` is deterministic from revision + module + qualname + kind.
- Locations use 1-based lines / 0-based columns from the AST.

## 4. Import resolution rules

Order of classification for each import declaration:

1. **internal_resolved** — exact module-id match in the revision’s module index
2. **stdlib** — top-level name in `sys.stdlib_module_names` (only after internal miss)
3. **external** — top-level name present in **explicit** evidence only
   (`requirements.txt` and/or `external_packages=` on the service)
4. **unresolved** — not internal, not stdlib, no external evidence
5. **ambiguous** — module identity marked ambiguous / multiple exact candidates

Rules:

- Missing internal modules are **never** assumed external.
- Relative imports use the importer’s package context.
- Selective `from` names record per-name submodule/symbol resolutions.
- Legacy `resolution=resolved` is set only for `internal_resolved`.

## 5. Reference and call extraction limitations

Conservatively extracts name/attribute loads and call sites using AST, local
bindings, and resolved imports.

Supported when statically clear:

- Import aliases and selective `from` bindings
- Local function/class bindings with nested-scope shadowing
- `self` / `cls` method calls when the enclosing class defines the method
- Constructor-style calls to known classes
- Module-alias attribute calls when the attribute maps to exactly one symbol
- Builtins as medium-confidence resolved function calls

Deliberately unresolved / unsupported:

- Receivers with unknown static type (`obj.method()`)
- Complex receivers (`foo().bar()`, subscript chains)
- `getattr` / `__import__` / `importlib.import_module` → `unsupported_dynamic`
- Ambiguous import bindings → `ambiguous`
- No inheritance resolution, runtime type inference, or code execution

## 6. Graph nodes and edges

Schemas: `schemas/dependency_graph.py` (`schema_version="5.3.6"`).

### Nodes

| Kind | Identity |
| --- | --- |
| Module / package | `node:module:{revision}:{module_id}` |
| Symbol | `node:symbol:{symbol_id}` |

### Edges

| Type | Source evidence |
| --- | --- |
| `module_import` | Resolved/unresolved import declarations |
| `symbol_reference` | Non-call references |
| `function_call` / `method_call` / `class_instantiation` | Call sites |

Properties:

- Directed; cycles retained as ordinary edges (no failure on cycles).
- Equivalent edges dedupe by `(edge_type, source, target, unresolved_label)`;
  additional source locations append to `evidence`.
- Unresolved / ambiguous / stdlib / external imports keep
  `target_node_id=None` with `unresolved_label` — **no invented targets**.
- Every graph edge carries source evidence and a resolution status.

## 7. Evidence and coverage semantics

`ExtractionCoverage` records:

- Inventory path count
- Python files discovered / parsed / skipped
- Syntax-error, missing, truncated, binary, unsupported, size-limited buckets
- `complete_repository_analysis` is **always false** in Phase 5.3 (snapshots are
  selected-path / inventory-driven; full-repo completeness is not claimed)
- Aggregate limitations from inventory, indexing, resolution, references, graph

Partial snapshots and per-file failures do not abort the pipeline. Status is
`partial` when any file error exists or the snapshot itself is partial.
Failed/skipped files appear in coverage buckets and `file_errors`.

Result fingerprint (and thus `extraction_id`) includes analyzed paths, symbols,
resolved imports, references, and graph node/edge ids — deterministic for the
same structural input.

## 8. Unsupported cases

- Non-Python sources (YAML, binary, etc.) — skipped / coverage-listed
- Truncated or size-limited source — skipped, never half-parsed
- Syntax errors — file skipped; others continue
- Namespace packages without `__init__.py`
- Dynamic imports observed but not resolved into the graph as real edges
- Inheritance / MRO / protocol / typing-only semantic edges beyond explicit AST
- Multi-language or polyglot dependency graphs

## 9. Current boundaries and next opportunities

**In scope now (Phase 5.3 complete through 5.3.7):**

- Structural extraction + resolution + conservative refs/calls + graph
- Mock snapshot inventory for deterministic tests
- DI-only service; Phase 5.1–5.2 schemas remain additive and compatible

**Phase 5.4 (implemented):** base/head change detection, reverse-dependency
impact traversal, findings, and optional task/PR scope comparison — see
[`CHANGE_INTELLIGENCE_PHASE5_4.md`](CHANGE_INTELLIGENCE_PHASE5_4.md).

**Still deferred (require approval; Phase 5.5+):**

- Risk scoring / deployment readiness
- Live GitHub snapshot adapter
- Public API / UI / persistence of graphs

## 10. EP isolation

Phase 5.3 lives entirely under `app/change_intelligence` and
`tests/unit/change_intelligence`. It uses CI provider contracts and mock
fixtures only. It does not call Engineering Productivity GitHub services, EP DB
models, or EP persistence layers.
