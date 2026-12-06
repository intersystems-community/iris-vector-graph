# Feature Specification: Neighborhood-Vector Index

**Feature Branch**: `181-neighborhood-vector-index`
**Created**: 2026-05-30
**Status**: Draft (research validated under spec 168)
**Related**: 183-niche-quantized-embeddings (research), 176 (index API), RUBRIC.md

---

## Motivation

Spec 168 (NICHE) proved out a fused BFS + vector-rerank search — "find nodes
similar to a query vector *within* a graph neighborhood" — and validated recall
on DRKG (Recall@10 = 0.901). But the prototype is wired to the benchmark, not
shippable as an SDK feature:

1. `Graph.KG.QBucket.BFSWithBuckets` reads embeddings from a hardcoded
   benchmark global `^DRKGEmb(nodeId)`, not the standard `kg_NodeEmbeddings`.
2. The bucket index + k-means centroids are produced by a research script
   (`scripts/niche/build_qbuckets.py`) that hardcodes a bench port and saves
   centroids to a `.npy` file on disk — not in IRIS.
3. The public `bfs_vector_rerank` engine method calls a store method
   (`execute_bfs_vector_rerank`) that does not exist → `AttributeError`.
4. The docstring points users at `scripts/niche/` — internal dev scripts.

This is the canonical "internal plumbing leaked as a public feature" case the
whole ergonomics arc is about. Spec 181 generalizes NICHE into a proper index
type under the unified API (176): `type="neighborhood_vector"`.

---

## Clarifications

### 2026-05-30 — Becomes an index type, not a bespoke method
NICHE is exposed as `create_index(NeighborhoodVectorConfig(...))` returning an
`Index` whose `.search(query_vec, k, seed=…, hops=…)` runs the fused
BFS+rerank. No standalone `bfs_vector_rerank` public method; the prototype
method is removed (it never worked off-DRKG).

### 2026-05-30 — Reads kg_NodeEmbeddings; centroids live in IRIS
The build reads the standard `Graph_KG.kg_NodeEmbeddings` table (no `^DRKGEmb`).
k-means centroids are persisted to `^NKG("q","centroid",i)` inside IRIS (not a
disk `.npy`), so search is self-contained — the Python side reads centroids from
IRIS to pick probe buckets, or an ObjectScript path does it server-side.

### 2026-05-30 — Dimension-agnostic
Works at whatever dimension `kg_NodeEmbeddings` holds (the DRKG 400-dim vs
384-dim mismatch that forced `^DRKGEmb` is removed — there is one embeddings
table of the engine's configured dimension).

### 2026-05-30 — Latency: ObjectScript path now, Rust deferred
v-this ships the ObjectScript fused path (correct; ~tens of ms). The Rust
sub-millisecond callout (`kg_bfs_vector_rerank`) remains deferred (was 168
Phase 2) and can later back the same `Index.search` surface transparently.

### 2026-05-30 — scripts/niche retired
`scripts/niche/download_drkg.py` / `build_qbuckets.py` stay as research/bench
artifacts (and feed the e2e fixture) but are no longer referenced by any public
docstring. `QBucket.cls` moves into `iris_src/src/Graph/KG/` and reads
`kg_NodeEmbeddings`.

---

## Requirements

- **FR-181-001** `NeighborhoodVectorConfig(name, buckets=256, metric="cosine", max_buckets=32)` Pydantic model (type="neighborhood_vector").
- **FR-181-002** `_build_neighborhood_index`: k-means over `kg_NodeEmbeddings`; write `^NKG("q",bucket,nodeIdx)` + `^NKG("q","centroid",i)` + `$meta`.
- **FR-181-003** `Index.search(query_vec, k, seed, hops, max_buckets)` → fused BFS+rerank via `Graph.KG.QBucket.BFSWithBuckets` reading `kg_NodeEmbeddings`.
- **FR-181-004** `Graph.KG.QBucket.cls` relocated to `iris_src/src/Graph/KG/`; embedding reads use `kg_NodeEmbeddings`, not `^DRKGEmb`.
- **FR-181-005** Remove `engine.bfs_vector_rerank` and the dead `execute_bfs_vector_rerank` reference.
- **FR-181-006** Empty/missing embeddings → `EmbeddingsMissingError` (175); missing index → `IndexNotFoundError`; missing seed → `NodeNotFoundError`.
- **FR-181-007** No public docstring references `scripts/niche/` or `^DRKGEmb`.

---

## Acceptance Criteria (rubric-gated)

- **P1/P5/P7**: NICHE is just another `create_index` type returning an `Index`; grammar consistent with vector/fulltext.
- **P2**: every prerequisite gap raises a typed 175 error; never silent `[]`.
- **P3**: no `scripts/niche`, no `^DRKGEmb` in any public surface.
- Recall gate (from 168): Recall@10 ≥ 0.85 on the DRKG fixture at max_buckets=32, measured in e2e against live `ivg-iris` (or bench container) on `kg_NodeEmbeddings`-loaded DRKG.
- Canonical e2e: TP53 (`Gene::7157`) neighborhood search returns biologically-plausible gene family members.

---

## Note on 168

Spec 168 stays as the research record (recall/latency study, DRKG rationale).
Spec 181 is its productization. The v2.0.0 decision to *defer* the public method
is honored: the clean feature lands here, on the unified index API, not as the
prototype.
