# Research: GraphStore Protocol (Spec 156)

**Date**: 2026-05-15 | **For**: `specs/156-graphstore-protocol/plan.md`

---

## R1: Python Protocol Pattern for Runtime-Checkable Interfaces

**Decision**: Use `typing.Protocol` with `@runtime_checkable`.

**Rationale**: `Protocol` enables duck-typing without forced inheritance — any class with the right method signatures satisfies the contract. `@runtime_checkable` allows `isinstance(store, GraphStore)` checks in tests and the engine. This is the modern Python pattern for structural subtyping (PEP 544, Python 3.8+). Compared to ABC: Protocol requires no `register()` call, no inheritance, and is zero-cost at runtime for non-isinstance-checked code paths.

**Alternatives considered**:
- Abstract Base Class (ABC): Requires inheritance, forces `@abstractmethod` which breaks duck-typing for arno stores that may be implemented in Rust/ctypes wrappers.
- Pure duck-typing (no Protocol): Loses IDE type checking, `isinstance()` guards, and self-documenting contracts.
- Pydantic Protocol: Unnecessary; IVGResult already handles output validation.

---

## R2: IRISGraphStore Extraction Scope

**Decision**: Extract 25 protocol methods + 8 private helpers into `stores/iris_sql_store.py`. 109 public methods that use `self.conn` remain on the engine for non-store operations.

**Rationale**: Static analysis of `engine.py` (6,965 lines) found 165 public methods and 30 private helpers. Of these:
- **25 methods** map cleanly to the GraphStore protocol (traversal, analytics, temporal, CRUD)
- **8 private helpers** are tightly coupled to those 25 (arno detection, objectscript bridge, fallback implementations)
- **109 public methods + 22 private helpers** use `self.conn` for non-store operations (schema init, embedding, import/export, table bridging, vector indexing infrastructure) — these stay on the engine

The extraction is surgical: `_execute_parsed()` becomes a routing dispatcher; `_execute_var_length_cypher()` becomes `_route_var_length()` which calls `self._store.execute_bfs()`. The rest of engine.py is untouched.

**Alternatives considered**:
- Extract everything to store: Would require arno stores to implement `embed_nodes`, `import_rdf`, `save_snapshot`, etc. These are IRIS-specific infrastructure methods with no meaningful variant in fjall or globals backends. Over-prescribing the protocol.
- Keep everything on engine, only add store as acceleration: The current `_detect_arno()` pattern. Rejected — this is exactly what we're replacing.

---

## R3: `query_nodes()` Routing for Non-SQL Stores

**Decision**: `query_nodes(label_filter, property_filters, return_properties, limit)` added to protocol. For `IRISGraphStore`, it executes SQL against `rdf_labels` + `rdf_props`. For non-SQL stores, the store handles it natively. Engine detects via `capabilities()["native_sql"]` and routes accordingly.

**Rationale**: Without `query_nodes()`, a non-SQL store cannot handle `MATCH (n:Gene) RETURN n.id` — the most common Cypher pattern. The engine cannot call `execute_sql()` on a store without SQL. The protocol needs a predicate-based node lookup that each store implements in its native storage system.

**Scope limitation for Phase 1 implementation**: `query_nodes()` in `IRISGraphStore` handles: label filter (equi-join on `rdf_labels`), simple property equality filters (`{"organism": "human"}`), and return property projection. Complex predicates (range filters, regex, NOT) fall back to `execute_sql()` with the translated SQL. Non-SQL stores implement `query_nodes()` fully for all predicate types they support.

**Alternatives considered**:
- Always translate to SQL and call `execute_sql()`: Breaks non-SQL stores. Rejected.
- Add full predicate pushdown to `query_nodes()` in Phase 1: Over-engineered for the initial refactor. Complex predicates are rare in the fast-path patterns and can use SQL fallback via IRISGraphStore. Deferred to spec 036 arno implementation.

---

## R4: Adjacency Index Consistency in `write_edges()`

**Decision**: `write_edges()` is atomic — each store updates its traversal index (SQL + `^KG("out"/"in")` for IRISGraphStore, fjall indexes for ArnoFjallStore, `^NKG` subscripts for ArnoGlobalsStore) within the same write operation. Engine never calls any `rebuild_*` method after delegating `write_edges()`.

**Rationale**: Spec 048 (unified edge store) already established the pattern: single `create_edge()` → synchronous `^KG` write. That behavior is preserved inside `IRISGraphStore.write_edges()`. The engine does not need to know about adjacency index mechanics. This keeps the protocol clean and prevents the engine from accumulating store-internal knowledge.

**Alternatives considered**:
- Engine calls `store.sync_indices()` as a separate step after writes: Exposes index internals to the engine. Rejected.
- Lazy index rebuild on next BFS: Acceptable for bulk loads (existing `bulk_create_edges()` behavior) but not for single writes. Not appropriate as the default.

---

## R5: Arno Acceleration in IRISGraphStore vs. ArnoGlobalsStore

**Decision**: `IRISGraphStore.execute_bfs()` retains `_detect_arno()` / `_arno_call()` as an internal optimization. The engine sees no difference. Arno acceleration continues working from day 1 of the refactor.

**Rationale**: This is the existing `_detect_arno()` pattern, simply moved from engine to store. It gives us:
1. Zero regression risk: existing arno acceleration tests pass unchanged
2. `ArnoGlobalsStore` can be developed in parallel without blocking the refactor
3. When `ArnoGlobalsStore` is ready, users switch by passing `store=ArnoGlobalsStore(conn)` — no engine changes needed

The duplication (arno acceleration in both `IRISGraphStore` and `ArnoGlobalsStore`) is intentional and temporary. Once `ArnoGlobalsStore` is the canonical arno backend, `IRISGraphStore` can drop the `_detect_arno` optimization via a future cleanup spec.

**Alternatives considered**:
- Remove arno acceleration from IRISGraphStore now: Creates a regression for all current arno-accelerated deployments. Rejected.
- Make arno acceleration a composable mixin: Over-engineered for Phase 1. Deferred.

---

## R6: `self.conn` Requirement When Using Non-IRIS Stores

**Decision**: `self.conn` is required in `IRISGraphEngine.__init__` regardless of store. Used exclusively for non-store operations: `initialize_schema()`, `embed_nodes()`, `embed_text()`, `import_rdf()`, `save_snapshot()`, `restore_snapshot()`, and SQL table bridge methods.

**Rationale**: These 109 methods are IRIS-specific infrastructure that have no meaningful generic equivalent. Rather than creating an `EngineServices` abstraction or making `conn` Optional (which would require every caller to guard against `None`), we keep `conn` required and clearly document its role. `IRISGraphEngine(iris_conn, store=ArnoFjallStore(path))` is valid — the IRIS connection provides schema/embedding/import services; the fjall store provides graph operations.

**Alternatives considered**:
- `conn: Optional` with `NotImplementedError` for unavailable services: Adds complexity and breaks many existing callers silently. Rejected.
- Move non-store services to separate `IRISServices` class: Clean but over-engineered for Phase 1. The 109 methods are already coherent on the engine. Deferred to a potential future spec.

---

## Summary Decision Table

| Question | Decision | Key Constraint |
|---|---|---|
| Protocol pattern | `typing.Protocol` + `@runtime_checkable` | Duck-typing, no forced inheritance |
| Extraction scope | 25 protocol methods + 8 helpers | 109 non-store methods stay on engine |
| `query_nodes()` scope | Label + equality filters in Phase 1 | Complex predicates fall back to SQL via IRISGraphStore |
| `write_edges()` atomicity | Store owns adjacency sync atomically | Engine never calls rebuild after delegation |
| Arno acceleration | Stays inside IRISGraphStore | Zero regression; ArnoGlobalsStore developed separately |
| `self.conn` requirement | Always required | Non-store operations are IRIS-specific; conn is a service dependency |
