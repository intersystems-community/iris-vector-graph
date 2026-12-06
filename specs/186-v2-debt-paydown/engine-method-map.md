# C1 — engine.py method → domain map (spec 186 Phase C)

217 methods across 12 domains. Mixin decomposition: `IRISGraphEngine(CoreMixin, SchemaMixin, ...)`.
Shared state (`self.conn`, `self._store`, `self._index_registry`, embedding settings) stays resolvable via `self.` — mixins never instantiate, only contribute methods.

| Domain | Methods | Module |
|---|---|---|
| CORE | 11 | engine/_core.py (stays in engine.py base) |
| SCHEMA | 22 | engine/_schema.py |
| NODES_EDGES | 30 | engine/_nodes_edges.py |
| ALGORITHMS | 28 | engine/_algorithms.py |
| EMBEDDINGS | 16 | engine/_embeddings.py |
| VECTOR | 55 | engine/_vector.py |
| TEMPORAL | 12 | engine/_temporal.py |
| SNAPSHOT | 10 | engine/_snapshot.py |
| FHIR | 11 | engine/_fhir.py |
| QUERY | 13 | engine/_query.py |
| ADMIN | 8 | engine/_admin.py |
| PROCEDURES | 1 (433L) | engine/_procedures.py (handler registry) |

Full per-method table with line numbers and private-helper call-sites: see session bg_7d2f6d7e output (2026-05-31).

## Execution order (lowest risk first, validate mixin mechanics early)
1. TEMPORAL (12, no private helpers, all thin delegators) — proves the mixin pattern.
2. SNAPSHOT, FHIR, ADMIN, EMBEDDINGS, SCHEMA, NODES_EDGES, ALGORITHMS, QUERY, VECTOR.
3. PROCEDURES → registry last (C2).
4. CORE stays as the base class body.

## Guards
- tests/regression/test_engine_api.py — 161-method signature snapshot (must stay green every step).
- Full unit+e2e suite — baseline 3 pre-existing closeness fails, must not grow.
- After each mixin: run simplifier on the new module (avoid myopic split artifacts).
