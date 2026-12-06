# Spec 166: Shared LazyKG Instance — Eliminate Duplicate Graph Walks

**Status**: Draft  
**Spec ID**: 166-shared-lazy-kg  
**Owner**: Tom Dyar  
**Predecessor**: spec 163 (community detection), spec 162 (centrality)  
**Target release**: v1.99.3 (bundled with spec 167)

## Clarifications

### Session 2026-05-29

- Q: Should the shared LazyKG be a property on `IRISGraphEngine` or a separate cache object? → A: Property on `IRISGraphEngine` as `self._shared_lkg`. Mirrors the existing `self._nkg_dirty` and `self._arno_available` instance-state pattern. Simple, no new abstraction.
- Q: When should the shared LazyKG cache be invalidated? → A: On `rebuild_kg()`, `bulk_ingest_edges()`, and `create_edge()`. Any mutation that changes `^KG` adjacency invalidates it. Set `self._shared_lkg = None` in those methods.
- Q: Should callers be able to opt out (force a fresh LazyKG)? → A: No opt-out needed. The shared instance's per-node dict cache is correct as long as `^KG` hasn't changed (invalidation handles that). If isolation is needed for testing, callers can call `rebuild_kg()` which resets the cache.
- Q: What happens if two community algorithms run concurrently with the same engine? → A: IRISGraphEngine is not thread-safe today; same assumption applies. Not a new constraint.
- Q: Should `_get_shared_lkg()` be on the engine or the store? How does the store access it? → A: On the engine. The store methods (`_leiden_lazykg` etc.) gain an optional `lkg: Optional[LazyKG] = None` parameter. The engine dispatch layer passes `self._get_shared_lkg()` to the store when calling these methods. Store methods fall back to `LazyKG(self.conn)` if `lkg is None` (backward-compatible, preserves testability in isolation). This is the cleanest separation: engine owns the lifecycle, store owns the algorithm.

## TL;DR

Every call to `engine.leiden_communities()`, `engine.triangle_count()`, `engine.strongly_connected_components()`, `engine.k_core()`, `engine.degree_centrality()`, `engine.betweenness_centrality()`, `engine.closeness_centrality()`, `engine.eigenvector_centrality()` currently creates a **fresh** `LazyKG(conn)` instance that pays O(V) `nextSubscript` calls to populate `iter_nodes()`. Calling two algorithms in sequence pays the cost **twice**.

This spec adds `self._shared_lkg: Optional[LazyKG]` on `IRISGraphEngine`. All LazyKG-backed algorithms share the same instance within a Python session. The shared cache is invalidated on any write operation. Zero new infrastructure; ~0.5 day implementation. When spec 167 lands, this multiplies its effect — the JSON exporter builds the graph once, LazyKG feeds all subsequent algorithm calls from its dict cache.

## The Problem

From the spec 164/165 benchmark on 20 nodes / 35 edges:
- `LazyKG.iter_nodes()` → ~V `nextSubscript` calls (~20)
- `LazyKG.out_neighbors(v)` for first call → ~P + O calls per node (~3-5)
- Total first-call cost: ~V + E = ~55 round-trips per LazyKG instantiation

Calling 4 community algorithms in sequence (e.g., a "graph health check"):
- **Before spec 166**: 4 × ~55 = **~220 round-trips** just for graph traversal setup
- **After spec 166**: ~55 round-trips total (first algo), **~0 for subsequent**

## Functional Requirements

- **FR-166-001**: `IRISGraphEngine.__init__` initializes `self._shared_lkg: Optional[LazyKG] = None`.
- **FR-166-002**: A new private method `engine._get_shared_lkg(include_sinks: bool = True) -> LazyKG` returns `self._shared_lkg` if not None, else creates one via `LazyKG(self.conn, include_sinks=include_sinks)`, stores it in `self._shared_lkg`, and returns it.
- **FR-166-003**: All 8 LazyKG-backed algorithm implementations in `iris_sql_store.py` gain an optional `lkg: Optional[LazyKG] = None` parameter. When `lkg` is provided, the method uses it directly; otherwise creates `LazyKG(self.conn, include_sinks=include_sinks)` as before. The engine dispatch methods (`leiden_communities`, `triangle_count`, etc.) pass `self._get_shared_lkg()` to the store call (clarification 6).
- **FR-166-004**: `engine.rebuild_kg()` sets `self._shared_lkg = None` after a successful rebuild.
- **FR-166-005**: `engine.bulk_ingest_edges()` sets `self._shared_lkg = None` after completion.
- **FR-166-006**: `engine.create_edge()` does NOT invalidate `_shared_lkg` (individual edge creates are already best-effort; the sync path via `Graph.KG.EdgeScan` handles `^KG` updates, and the `_shared_lkg` is invalidated by any `rebuild_kg()` call that follows).
- **FR-166-007**: `engine._shared_lkg` is exposed for tests via `engine._invalidate_shared_lkg()` helper that sets it to None.

## Non-Functional Requirements

- **NFR-166-001**: Calling `engine.leiden_communities()` followed by `engine.triangle_count()` on the same engine instance: the second call must produce **zero additional `iter_nodes()` traversals** (all node IDs already in `_shared_lkg._nodes_cache`).
- **NFR-166-002**: No correctness regression — results identical to fresh-LazyKG path on the same graph state.
- **NFR-166-003**: Memory: shared LazyKG cache for a 1M-node graph ≤ 200MB (conservative; each node = ~50 bytes string key + ~50 bytes list of neighbors).

## Acceptance Scenarios

### AS-166-1: Second algorithm reuses shared LazyKG

**Given** an engine with a graph loaded and `rebuild_kg()` called,  
**When** calling `engine.leiden_communities()` then immediately `engine.triangle_count()`,  
**Then** `engine._shared_lkg` is the same Python object before and after the second call (no new LazyKG created).

### AS-166-2: Cache invalidated on rebuild_kg

**Given** `engine._shared_lkg` is populated,  
**When** calling `engine.rebuild_kg()`,  
**Then** `engine._shared_lkg is None`.

### AS-166-3: Results unchanged

**Given** the same graph state,  
**When** calling `engine.leiden_communities()` on a fresh engine vs on an engine that has already called `engine.triangle_count()`,  
**Then** the Leiden community assignments are identical (set-equality of partition).

## Out of Scope

- Sharing `iris.createIRIS()` objects across calls (session-state risk)
- Thread safety (not a current engine guarantee)
- Spec 167 graph-JSON exporter (separate spec)

## Implementation Sketch

```python
# engine.py IRISGraphEngine.__init__:
self._shared_lkg: Optional[LazyKG] = None

# engine.py new method:
def _get_shared_lkg(self, include_sinks: bool = True) -> LazyKG:
    if self._shared_lkg is None:
        from iris_vector_graph.stores.lazy_kg import LazyKG
        self._shared_lkg = LazyKG(self.conn, include_sinks=include_sinks)
    return self._shared_lkg

def _invalidate_shared_lkg(self) -> None:
    self._shared_lkg = None

# engine.rebuild_kg() — add at end:
self._invalidate_shared_lkg()

# engine.bulk_ingest_edges() — add at end:
self._invalidate_shared_lkg()

# iris_sql_store.py — each LazyKG-backed method:
# Before: lkg = LazyKG(self.conn, include_sinks=True)
# After: lkg = self._engine._get_shared_lkg()
# (requires store to hold reference to engine, or pass lkg as parameter)
```

The cleaner path: pass `lkg` from the engine dispatch layer to the store method as an optional parameter. That way the store methods remain testable in isolation.

## Test Plan

- **Unit (2 tests)**: mock `LazyKG.__init__`, assert called exactly once for two sequential algorithm calls vs twice without shared cache.
- **E2E (2 tests)**: `test_shared_lkg_reused_across_calls` (AS-166-1), `test_results_unchanged_with_shared_lkg` (AS-166-3).
- **Regression**: spec 162 + spec 163 full e2e suites must remain green.

## Status

- 2026-05-29: Spec drafted. All 5 clarifications locked.
