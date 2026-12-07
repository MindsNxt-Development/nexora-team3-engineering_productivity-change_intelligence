# Change Intelligence Phase 5.3.4 — Python Import Resolution

## Scope

Resolve syntactic import declarations from Phase 5.3.1–5.3.3 against the
repository module index. No call detection, graph construction, impact analysis,
API, UI, persistence, or live GitHub.

## Classifications

| Classification | Meaning |
| --- | --- |
| `internal_resolved` | Exact module-id match in the revision index |
| `stdlib` | Top-level name in `sys.stdlib_module_names` (after internal miss) |
| `external` | Top-level name present in **explicit** evidence only |
| `unresolved` | Not internal, not stdlib, and no external evidence |
| `ambiguous` | Module identity marked ambiguous / multiple exact candidates |

Missing internal modules are **never** assumed external.

## Relative imports

Uses the importer’s package context (`__package__` equivalent):

- Package `__init__.py` → package name is its module id
- Regular module `pkg.mod` → package is `pkg`
- Scripts / non-packages → relative imports remain unresolved with explanation

`from .mod_b import x` and `from ..pkg_a.util import tag` are supported.
`from . import mod_b` resolves each name under the base package.

## External evidence

Sources (merged):

1. Optional `external_packages=` on `DependencyExtractionService`
2. `requirements.txt` content from the snapshot (auto-included when present in inventory)

## Module vs symbol resolution

- Module resolution sets `resolved_path` / `resolved_module_id` / `classification`
- Selective `from` names are recorded in `imported_symbol_resolutions` as
  submodule, top-level symbol, unresolved, or not applicable

Legacy `resolution` remains `resolved` only for `internal_resolved`.

## Integration

`DependencyExtractionService.extract` runs `resolve_imports` after extraction.
DI unchanged; no public HTTP route.

Phase 5.3 overview: [`CHANGE_INTELLIGENCE_PHASE5_3.md`](CHANGE_INTELLIGENCE_PHASE5_3.md).
