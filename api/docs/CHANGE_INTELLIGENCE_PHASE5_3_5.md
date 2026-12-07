# Change Intelligence Phase 5.3.5 — Symbol Reference & Call Extraction

## Scope

Conservatively extract name/attribute references and call sites using AST,
local bindings, and Phase 5.3.4 import resolutions. No inheritance resolution,
dependency graph, impact analysis, API, UI, persistence, or live GitHub.

## Supported reference kinds

| Kind | Meaning |
| --- | --- |
| `name` | Load of a bound name (not every `ast.Name`) |
| `attribute` | Attribute load on `self` / `cls` / imported module when useful |
| `call` | Call site — confirmation requires `resolution_status=resolved` |

Call subtypes (`call_kind`): `function_call`, `method_call`, `constructor_call`,
`unknown_call`, `not_a_call`.

## Static resolution rules

- Resolve through import aliases and selective `from` bindings from 5.3.4.
- Resolve local function/class bindings with nested scope shadowing.
- `self.method()` / `cls.method()` only when the enclosing class defines that method.
- `cls()` treated as constructor-style call to the enclosing class.
- Imported/local class `Name()` → constructor when the target symbol is a class.
- Module alias attribute calls (`helpers_mod.normalize_name()`) when the attribute
  maps to exactly one symbol in that module.
- Builtins recorded as resolved function calls with medium confidence.

## Deliberately unresolved / unsupported

- `obj.method()` when `obj` has unknown static type.
- Complex receivers (`foo().bar()`, `items[0].x()`).
- `getattr` / `__import__` / `importlib.import_module` → `unsupported_dynamic`.
- Ambiguous import bindings → `ambiguous`.
- No runtime type inference; no code execution.

## Integration

`DependencyExtractionService` runs reference extraction after import resolution
and fills `DependencyExtractionResult.symbol_references`. Deterministic ordering
and fingerprint include references.

Phase 5.3 overview: [`CHANGE_INTELLIGENCE_PHASE5_3.md`](CHANGE_INTELLIGENCE_PHASE5_3.md).
