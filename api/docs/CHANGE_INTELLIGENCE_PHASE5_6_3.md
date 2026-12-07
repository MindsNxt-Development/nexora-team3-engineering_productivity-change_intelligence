# Change Intelligence Phase 5.6.3 — Test-to-Code Relationship Analysis

## 1. Scope

Deterministic static analysis linking Phase 5.6.2 discovered tests to
production modules, classes, functions and methods. AST/static only; never
imports or executes repository code. No impact mapping, prioritization,
execution, generation, persistence, LLM, public API or frontend.

## 2. Architecture

| Piece | Role |
| --- | --- |
| `analysis/test_relationships.py` | Pure builder `build_test_code_relationships(discovery, extraction, parsed_test_files)` |
| `services/test_relationships.py` | `TestRelationshipAnalysisService` — discovery (5.6.2) + `DependencyExtractionService` (5.3) |
| `providers/mock_test_relationship_fixtures.py` | Deterministic `shopcore` fixture repository (clean + incomplete revisions) |
| `api/dependencies.py` | `get_test_relationship_service`, `create_test_relationship_service` |

### Reused Phase 5.3 components

Module index, AST parser, import extractor, import resolver (classification +
imported-symbol resolution), symbol extractor, reference extractor (resolution
status, call kind, `enclosing_symbol_id`), dynamic import observations — all via
`DependencyExtractionService.extract` over the full inventory. No second
resolver or symbol extractor.

### Narrow extension (documented gap)

The 5.3.5 reference extractor binds from-imported classes as plain symbols and
does not track local assignments, so method calls on imported production
classes stay unresolved. The test layer resolves only:

- `ImportedClass.method(...)` when the receiver is a resolved imported class not
  rebound locally → `calls_method`, strong / high.
- `x = ImportedClass(...); x.method(...)` when `x` is stored exactly once in the
  test scope and the constructor call is a resolved 5.3 reference → `calls_method`,
  weak / medium, with an inferred-receiver limitation.

Inherited methods, `self.attr.method()` chains and other receivers remain
`unsupported_receiver` observations.

## 3. Schema additions (additive, 5.6.1 module)

- `TestCodeRelationshipType`: `imports_symbol`, `calls_method`
- `TestCodeRelationship`: `scope` (test_case / test_class / file), `target_kind`
  (module / class / function / method / unknown), `test_file_path`;
  `test_case_id` optional **only** for file scope (validated)
- `TestRelationshipObservation`, `TestRelationshipCoverage`,
  `TestRelationshipAnalysisRequest`, `TestRelationshipAnalysisResult`
  (`schema_version="5.6.3"`), `TestRelationshipAnalyzer` protocol
- Result invariant: relationships are always `resolved`; anything else is an
  observation

## 4. Relationship semantics

| Evidence | Type | Strength | Confidence |
| --- | --- | --- | --- |
| Resolved direct function call | `calls_function` | strong | high |
| Resolved constructor call | `instantiates_class` | strong | high |
| Static method call on imported class | `calls_method` | strong | high |
| Method call on inferred local receiver | `calls_method` | weak | medium |
| Resolved reference without call | `references_symbol` | strong | medium |
| Resolved selective import | `imports_symbol` | strong | medium |
| Resolved module import | `imports_module` (no symbol id) | strong (module-level) | medium |
| Ambiguous / unresolved / dynamic | observation | — | none |

Confidence is qualitative relationship confidence — not a probability, not
execution, not measured coverage. Module imports never carry a symbol target.

## 5. Attribution

`enclosing_symbol_id` from 5.3 is mapped to discovered test qualnames
(longest dotted prefix):

- Inside a test function/method (incl. nested helpers) → `test_case`
- Inside a test class but outside test methods (setUp, setup_method) → `test_class`
- Module level or module-level helpers → `file` (no test_case_id)

Logically identical relationships (same file, scope, test, type, target) are
merged; distinct evidence sites are kept. Call receivers at the same site as a
call are not emitted as separate references.

## 6. Resolution handling

- Only resolved internal **production** targets produce relationships.
- Test-support targets (conventional test files, `conftest.py`, `tests/`/`test/`
  directories) are skipped and counted.
- Stdlib / external imports → observations; their call sites are counted, not
  listed.
- Unresolved / ambiguous imports and imported names → observations.
- Dynamic imports (`importlib.import_module`, `__import__`) and `getattr` calls →
  observations (one per site).
- Unknown receivers (parameters, chains) → `unsupported_receiver` observations.
- `self`/`cls` receivers and untyped locals are counted, not listed.

## 7. Status

| Status | Rule |
| --- | --- |
| `failed` | Discovery failed, or 5.3 extraction unavailable |
| `empty` | Discovery empty (no children) |
| `partial` | Discovery partial, production `.py` analysis errors, test file missing from extraction, or AST unavailable for receiver resolution |
| `complete` | Otherwise (zero relationships allowed) |

## 8. Non-goals

No impact mapping, recommendations, prioritization, execution, generation,
persistence, public HTTP, frontend, or new dependencies.
