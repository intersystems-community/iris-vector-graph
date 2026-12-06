# Implementation Plan: 193 — BFS Serialization & NKG Fast-Path

**Branch**: `193-bfs-nkg-fast-path` | **Date**: 2026-06-05 | **Spec**: specs/193-bfs-nkg-fast-path/spec.md

## Summary

Replace `%DynamicObject`-per-row allocation in `BFSFastJson` with direct string
concatenation (`BFSFastJsonDirect`), and extend `_try_khop_fast_path` to intercept
3-5 hop Cypher patterns routing them to `NKGAccelTraversal.KHopNeighbors` when
`^NKG` is populated. Both are drop-in improvements with no API surface changes.

## Technical Context

**Language/Version**: Python 3.10+, ObjectScript (IRIS 2024.1+)  
**Primary Dependencies**: intersystems-irispython, iris-devtester, pytest  
**Storage**: `^NKG` global (integer-keyed), `^KG` global (string-keyed), `^||BFS.Results` (process-private)  
**Testing**: pytest, live IRIS containers (`ivg-iris` port 21972, `ivg-iris-enterprise` port 31972)  
**Performance Goals**: BFSFastJsonDirect p50 ≤ 80% of BFSFastJson on 300+ result sets; NKG routing correct counts  
**Constraints**: Zero API breakage; backward-compatible; no new dependencies

## Constitution Check

- [x] IRIS containers: `ivg-iris` (21972) and `ivg-iris-enterprise` (31972) — verified from `docker-compose.yml` and CLAUDE.md
- [x] E2E tests in Phase 2 (non-optional) against live container
- [x] `SKIP_IRIS_TESTS` defaults to `"false"` in new test file
- [x] No hardcoded ports — using `iris_connection` fixture from conftest.py

## Project Structure

```text
iris_src/src/Graph/KG/
├── TraversalBFS.cls         # Add BFSFastJsonDirect classmethod
└── Traversal.cls            # Add BFSFastJsonDirect facade delegation

iris_vector_graph/_engine/
└── query.py                 # Extend _try_khop_fast_path with 3-5 hop NKG patterns

tests/unit/
└── test_193_bfs_nkg_fast_path.py   # New — unit + E2E tests
```

## Phases

### Phase 1 — BFSFastJsonDirect (ObjectScript)

Add `BFSFastJsonDirect` to `TraversalBFS.cls`: same signature as `BFSFastJson`,
replaces `%DynamicObject`/`%DynamicArray` loop with direct string concatenation
over `^||BFS.Results`. Add facade delegation in `Traversal.cls`.

**Phase gate**: correctness test — `BFSFastJsonDirect` count == `BFSFastJson` count on
live IRIS with 300+ result BFS.

### Phase 2 — NKG Fast-Path Extension (Python)

Extend `_try_khop_fast_path` in `query.py` to detect patterns:
```
MATCH (n {node_id: $x})-[:PRED*1..K]->(m) RETURN m.node_id [LIMIT N]
MATCH (n {node_id: $x})-[*1..K]->(m) RETURN m.node_id [LIMIT N]
```
where K in {1..5}. When `^NKG` is populated (checked via `NKGPopulated()`),
route to `NKGAccelTraversal.KHopNeighbors(src, K, maxNodes)` and extract
`nodes[].id` from the JSON result. Fall back to existing path if NKG not built.

**Phase gate**: E2E test — Cypher `[*1..3]` with NKG built returns same count as
BFS path; with NKG absent falls back cleanly.
