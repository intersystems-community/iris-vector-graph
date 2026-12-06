# Spec 193: BFS Serialization & NKG Fast-Path for 3-5 Hop Queries

## Problem

Two large performance gaps identified in the 2026-06-05 architecture review:

1. **BFSFastJson allocates one %DynamicObject per result row** (`TraversalBFS.cls:144-157`).
   For a 392-node BFS result, that's 392 `%New()` + 392 `%Push()` + 1 `%ToJSON()` — all
   allocation overhead that appears in every variable-length path query. A colleague
   identified this as the highest-priority quick win (arno/docs/ASQ_NIO_Performance_Notes.md §10).

2. **`_try_khop_fast_path` only covers 1-2 hop exact patterns**. 3-5 hop queries fall
   through to full Cypher→SQL translation then `BFSFastJsonSorted` via the slow path,
   even though `NKGAccelTraversal.KHopNeighbors` is available and 2.4x faster on the
   enterprise container. This is the biomedically important query range.

## Goals

- **Phase 1**: `BFSFastJsonDirect` — replace %DynamicObject loop with direct string
  concatenation in `TraversalBFS.cls`. Drop-in replacement callable by existing code.
- **Phase 2**: Extend `_try_khop_fast_path` to intercept 3-5 hop patterns and route to
  `NKGAccelTraversal.KHopNeighbors` when `^NKG` is populated.

## Non-Goals

- Multi-source BFS (separate spec)
- SQL function wrapper / Option A CTE bridge (separate spec)
- Pagination protocol changes

## Success Criteria

- BFSFastJson result counts identical before/after (correctness)
- Phase 1: `BFSFastJsonDirect` p50 latency ≤ 80% of `BFSFastJson` on 300+ result sets
- Phase 2: `MATCH (n {node_id:$x})-[:R*1..3]->(m) RETURN m.node_id` routes to NKG
  fast-path when `^NKG` populated, with correct result count
- Full test suite green (no regressions)

## Affected Files

- `iris_src/src/Graph/KG/TraversalBFS.cls` — add `BFSFastJsonDirect`
- `iris_src/src/Graph/KG/Traversal.cls` — expose `BFSFastJsonDirect` on facade
- `iris_vector_graph/_engine/query.py` — extend `_try_khop_fast_path`
- `tests/unit/test_193_bfs_nkg_fast_path.py` — new test file

## References

- `../arno/docs/ASQ_NIO_Performance_Notes.md` §9-10 — alignment with a colleague's notes
- `docs/cypher-gap-recommendations.md` Addendum Option 2 — a colleague's original recommendation
- Benchmark results: community Q3 BFS=1.65ms, NKG Q3=677µs (2.4x gap)
