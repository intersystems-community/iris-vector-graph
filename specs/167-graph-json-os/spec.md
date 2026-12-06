# Spec 167: ivg_build_graph_json_os — LazyKG Community Fallback in 1 Round-Trip

**Status**: Draft  
**Spec ID**: 167-graph-json-os  
**Owner**: Tom Dyar  
**Predecessor**: spec 163 (community detection), spec 165 (`ivg_arno_build_adj` template), spec 166 (shared LazyKG)  
**Target release**: v1.99.3 (bundled with spec 166)

## Clarifications

### Session 2026-05-29

- Q: Should the SQL OBJECTSCRIPT function return JSON (for igraph/networkx) or NODEMAP-prefixed adjacency (for arno/Rust)? → A: **JSON** — specifically the format already consumed by `_parse_kg_json_for_kernels()` in arno_bridge.py: `{"nodes": [...], "edges": [{"s":..., "d":...}, ...]}`. This is what Python feeds to `igraph.Graph` and `networkx.DiGraph` in the LazyKG paths. Return result in chunks via `^||graphjsonchunks` process-private global (same pattern as spec 165's `ivg_arno_build_adj`).
- Q: Should it replace `_build_kg_adjacency_serverside` (spec 163 arno path) or coexist? → A: **Coexist** — `_build_kg_adjacency_serverside` returns NODEMAP-prefixed adjacency for the Rust kernel path; `ivg_build_graph_json_os` returns JSON for the Python igraph/networkx path. Different consumers, different formats. Both installed as SQL OBJECTSCRIPT functions.
- Q: Should the JSON exporter also handle `include_sinks` (nodes with no out-edges)? → A: **Yes** — walk `^KG("in", 0, dst, *, *)` to collect sink-only nodes, same as LazyKG's `include_sinks=True` default. Adds minor overhead but ensures all nodes appear in the graph.
- Q: What's the chunk size for the returned JSON? → A: **12KB chunks** (matching spec 165's `ivg_arno_build_adj` which found 12KB avoids `<OUT OF $ZF HEAP SPACE>` errors). Each chunk stored in `^||graphjsonchunks(N)`.
- Q: Does this spec also update `_leiden_lazykg`, `_triangle_count_lazykg`, `_scc_lazykg`, `_k_core_lazykg` to call the new function? → A: **Yes** — each LazyKG fallback method gains a fast path: call `ivg_build_graph_json_os()`, parse JSON, pass to igraph/leidenalg/Python algorithm. Old per-node `lkg.out_neighbors(v)` loops become fallback-of-fallback when the SQL function isn't installed.

## TL;DR

The four LazyKG community algorithm fallbacks (`_leiden_lazykg`, `_triangle_count_lazykg`, `_scc_lazykg`, `_kcore_lazykg`) walk `^KG` via ~V+E Python→IRIS `nextSubscript` round-trips. Installing `ivg_build_graph_json_os()` as a SQL OBJECTSCRIPT function collapses this to **1 round-trip** (plus 2-4 chunk-fetch calls). The ObjectScript body is near-identical to `ivg_arno_build_adj` from spec 165/163 but returns JSON instead of pushing to a Rust buffer.

**Expected speedup on ER(2000, 9941 edges):**
- Before: ~11,900 round-trips (V + E + V*in-degree overhead) → ~940ms
- After: 1 build call + 3 chunk fetches → **~100-200ms** (ObjectScript `$Order` walk is fast; result is ~600KB JSON for ER(2000))

## Functional Requirements

- **FR-167-001**: New SQL OBJECTSCRIPT function `ivg_graph_json_build(include_sinks INTEGER DEFAULT 1)` installed in `iris_vector_graph/schema.py::get_procedures_sql_list()`. Returns `"OK:<nodeCount>:<edgeCount>:<chunkCount>"`. Stores JSON in `^||graphjsonchunks(1..N)` process-private global.
- **FR-167-002**: New SQL OBJECTSCRIPT function `ivg_graph_json_chunk(idx INT)` returns the N-th JSON chunk from `^||graphjsonchunks(idx)`.
- **FR-167-003**: New Python function `arno_bridge.build_graph_json_serverside(conn, include_sinks=True) -> dict` that calls `ivg_graph_json_build()`, fetches chunks, parses JSON, returns `{"nodes": [...], "edges": [...]}`. Falls back to `build_kg_adjacency_json()` (existing Python walk) on any exception.
- **FR-167-004**: `_leiden_lazykg` updated: before doing LazyKG per-node walk, call `arno_bridge.build_graph_json_serverside(conn)`; if successful, build `igraph.Graph` or `networkx.Graph` from that JSON; run `leidenalg.find_partition`; return result. LazyKG per-node walk stays as fallback.
- **FR-167-005**: `_triangle_count_lazykg`, `_scc_lazykg`, `_k_core_lazykg` updated identically (FR-167-004 pattern).
- **FR-167-006**: DDL installation is idempotent (`CREATE OR REPLACE`); no container restart required.
- **FR-167-007**: If `ivg_graph_json_build()` raises (e.g., not installed yet), the fallback to LazyKG per-node walk occurs silently (existing behavior). No regression.

## Non-Functional Requirements

- **NFR-167-001**: On ER(2000, 9941 edges), `engine.leiden_communities()` (LazyKG path, no libarno) drops from **47ms to ≤ 300ms** (conservative; ObjectScript $Order walk + JSON parse + igraph Leiden). Stretch goal: ≤ 200ms.
- **NFR-167-002**: `ivg_graph_json_build()` DDL body ≤ 100 LOC ObjectScript.
- **NFR-167-003**: JSON output passes `json.loads()` validation; schema: `{"nodes": [str, ...], "edges": [{"s": str, "d": str}, ...]}`.

## Test Plan

- **Unit (1)**: `test_build_graph_json_serverside_parses_correctly` — mock SQL call returning `"OK:5:4:1"` + 1 chunk with valid JSON; assert parsed result has correct structure.
- **E2E (2)**: `test_leiden_uses_serverside_json` (AS-167-1 — Leiden result identical before/after DDL install), `test_graph_json_perf_improvement` (NFR-167-001 — timing).

## Implementation Sketch

**ObjectScript function body** (`ivg_graph_json_build`):
```objectscript
kill ^||graphjsonchunks
set n = 0, e = 0
// Phase 1: collect nodes
set nodeIdx = 0, nodeList = "{""nodes"":["
set node = $Order(^KG("out", 0, ""))
while node '= "" {
    set ^||gji(node) = nodeIdx
    set nodeList = nodeList _ (nodeIdx > 0 ? "," : "") _ """" _ node _ """"
    set nodeIdx = nodeIdx + 1, n = nodeIdx
    set node = $Order(^KG("out", 0, node))
}
// optional sinks
if include_sinks {
    set dst = $Order(^KG("in", 0, ""))
    while dst '= "" {
        if '$Data(^||gji(dst)) {
            set ^||gji(dst) = nodeIdx
            set nodeList = nodeList _ "," _ """" _ dst _ """"
            set nodeIdx = nodeIdx + 1, n = nodeIdx
        }
        set dst = $Order(^KG("in", 0, dst))
    }
}
// Phase 2: edges
set edgeList = "], ""edges"":["
set src = $Order(^KG("out", 0, ""))
while src '= "" {
    set pred = $Order(^KG("out", 0, src, ""))
    while pred '= "" {
        set dst = $Order(^KG("out", 0, src, pred, ""))
        while dst '= "" {
            set edgeList = edgeList _ (e > 0 ? "," : "") _ "{""s"":""" _ src _ """,""d"":""" _ dst _ """}"
            set e = e + 1
            set dst = $Order(^KG("out", 0, src, pred, dst))
        }
        set pred = $Order(^KG("out", 0, src, pred))
    }
    set src = $Order(^KG("out", 0, src))
}
// Build + chunk result
set full = nodeList _ edgeList _ "]}"
set chunkNum = 0, pos = 1
while pos <= $Length(full) {
    set chunkNum = chunkNum + 1
    set ^||graphjsonchunks(chunkNum) = $Extract(full, pos, pos + 11999)
    set pos = pos + 12000
}
set ^||graphjsonchunks = chunkNum
quit "OK:"_n_":"_e_":"_chunkNum
```

## Status

- 2026-05-29: Spec drafted. 5 clarifications locked.
