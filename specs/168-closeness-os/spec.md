# Spec 168: Closeness Centrality — ObjectScript ClassMethod

**Status**: Draft  
**Spec ID**: 168-closeness-os  
**Owner**: Tom Dyar  
**Predecessor**: spec 162 (`_closeness_gref` LazyKG path), spec 164 (KHopNeighborsSeedLocal template), spec 167 (graph JSON serverside)  
**Target release**: v2.0.0 (bundled with spec 169 + spec 170)

## Clarifications

### Session 2026-05-29

- Q: Which closeness formula — harmonic or classical? → A: **Both** — same as current `_closeness_gref` which supports `formula="harmonic"` (default) and `formula="classical"`. The ObjectScript method takes a `formula` parameter; "harmonic" computes `sum(1/d(v,u)) / (n-1)`, "classical" computes `(n-1) / sum(d(v,u))`.
- Q: Use `^NKG` (spec 164 fast path) or `^KG` (original string-keyed) for BFS? → A: **`^NKG`** — it's the fast path, same as `KHopNeighborsSeedLocal`. Falls back to `^KG` walk if `^NKG("$NI", node)` is empty (same pattern as spec 164).
- Q: Include `max_hops` limit? → A: **Yes** — same as current `_closeness_gref` `max_hops=0` (unlimited) or `max_hops>0` (limit BFS depth). Most closeness queries are unlimited (compute full reachability), but for large graphs BFS depth limiting is important.
- Q: Return format? → A: Same as current: `[{"id": "node", "score": 0.85}]` sorted descending score, capped at `top_k`.
- Q: How does Python dispatch to new ClassMethod? → A: Same spec 164 SEEDLOCAL/KGFALLBACK prefix pattern. ObjectScript returns `"OK:<json>"` or `"ERROR:<msg>"`. `_closeness_gref` dispatches to `ClosenessGlobal(formula, direction, maxHops, topK)` ClassMethod first; on any exception falls back to existing LazyKG path.

## TL;DR

`_closeness_gref` currently does V BFS traversals each paying O(V+E) LazyKG round-trips = O(V*(V+E)) total = ~13.4ms on 20 nodes / 35 edges. Moving the BFS to an ObjectScript ClassMethod on `Graph.KG.Traversal` (same file as `KHopNeighborsSeedLocal`) reduces this to **1 round-trip** that runs the entire algorithm server-side.

The algorithm is straightforward: for each node S, run BFS via `$Order(^NKG(-1, sIdx, *, *))` (the fast path from spec 164), accumulate distances, compute harmonic or classical closeness. Return sorted JSON in one call.

## Functional Requirements

- **FR-168-001**: New ClassMethod `Graph.KG.NKGAccel.ClosenessGlobal(formula As %String, direction As %String, maxHops As %Integer, topK As %Integer) As %String`. Walks `^NKG` for each node as BFS source. Returns `"OK:<json>"` or `"ERROR:<msg>"`.
- **FR-168-002**: Harmonic formula: `score(v) = sum_{u≠v, reachable} (1/dist(v,u)) / (n-1)`. Returns 0 for isolated nodes.
- **FR-168-003**: Classical formula: `score(v) = (n-1) / sum_{u reachable} dist(v,u)`. Returns 0 if any node unreachable.
- **FR-168-004**: `direction` parameter: `"out"` (forward edges), `"in"` (reverse via `^NKG(-2, ...)`), `"both"` (symmetrized).
- **FR-168-005**: When `^NKG("$NI", node)` is missing, method returns `"ERROR:^NKG not built"`. Python falls back to `_closeness_gref` LazyKG path.
- **FR-168-006**: `_closeness_gref` in `iris_sql_store.py` updated: call `ClosenessGlobal` first (1 round-trip); on `"ERROR:"` or exception, fall through to existing LazyKG BFS.
- **FR-168-007**: Python parses the result string: `OK:` prefix stripped, remainder is JSON array. `IVGResult` built from it.

## Non-Functional Requirements

- **NFR-168-001**: On 20-node graph (spec 162 benchmark), `engine.closeness_centrality()` drops from **13.4ms to ≤ 500µs**.
- **NFR-168-002**: Method body ≤ 80 LOC ObjectScript.

## Acceptance Scenarios

### AS-168-1: Closeness values match Python reference

**Given** a 10-node chain graph,  
**When** calling `engine.closeness_centrality()` (which dispatches to `ClosenessGlobal`),  
**Then** scores match `networkx.harmonic_centrality(G)` within ε=0.01 for all nodes.

### AS-168-2: Fallback on missing ^NKG

**Given** `^NKG` not built,  
**When** calling `engine.closeness_centrality()`,  
**Then** falls back to LazyKG path (produces result without error, maybe slower).

## Test Plan

- **Unit (1)**: mock ClassMethod returning `"OK:[...]"`, assert IVGResult populated.
- **E2E (2)**: `test_closeness_matches_networkx` (AS-168-1), `test_closeness_fallback` (AS-168-2).

## Status

- 2026-05-29: Spec drafted. 5 clarifications locked.
