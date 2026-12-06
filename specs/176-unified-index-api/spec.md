# Feature Specification: Unified Index API

**Feature Branch**: `176-unified-index-api`
**Created**: 2026-05-30
**Status**: Draft (Index object partially implemented)
**Related**: 175 (error model), 181 (neighborhood-vector type); RUBRIC.md

---

## Motivation

IVG exposes five parallel index vocabularies — `ivf_*`, `bm25_*`, `vec_*`,
`plaid_*`, plus native `hnsw` — each with its own `build`/`search`/`info`/`drop`
verbs and loosely-typed `**kwargs`. This fails rubric Principles 1 (no single
discovery verb), 5 (no predictable grammar), 6 (flat method explosion: ~25
index methods), 7 (indexes referenced by string name, not object), and 8 (no
uniform readiness check).

Build methods also silently succeed on empty input (`bm25_build`, `vec_build`),
so a later search returns `[]` forever with no error (Principle 2).

This spec introduces one verb — `engine.create_index(config)` — returning a
first-class `Index` object, with **Pydantic config models per index type** that
validate the decision surface before any IRIS round-trip.

---

## Clarifications

### 2026-05-30 — Pydantic discriminated-union config
`create_index` takes a typed config object, not `(name, type, **kwargs)`. Each
index type has a Pydantic model with a `type` discriminator literal. Pydantic
validates `metric ∈ {cosine,l2,ip}`, `nlist > 0`, `properties` non-empty, etc.,
producing clear `ValidationError`s instead of silent failure or IRIS crashes.
This embodies Principle 3 (decision surface as types).

### 2026-05-30 — Register-then-build (not eager build)
`create_index(config)` registers the index and returns an `Index`; it does not
build. The user calls `idx.build(wait=True)`. Rationale: builds are
multi-minute, have training-data prerequisites, and must be pipeline-controllable
(matches LanceDB/Neo4j). `idx.status()` is the one readiness call (Principle 8).

### 2026-05-30 — Rename IndexHandle → Index, keep alias
The returned type is `Index` (clean noun, Principle 7). `IndexHandle` remains as
a module-level alias so existing imports do not break.

### 2026-05-30 — Old verbs retired (waiver)
Per the arc's breaking-change waiver, `ivf_*`/`bm25_*`/`vec_*`/`plaid_*` public
methods are removed after the unified API lands. Internal `_*` helpers that the
`Index` dispatch tables call remain (they wrap the ObjectScript classes).

---

## Requirements

- **FR-176-001** `engine.create_index(config: IndexConfig) -> Index`.
- **FR-176-002** Pydantic config models with `type` discriminator:
  - `VectorIndexConfig` (type="vector"; `method` ∈ {ivf,vec}; `metric`; `nlist`/`num_trees`…)
  - `FulltextIndexConfig` (type="fulltext"; `properties: list[str]` non-empty; `k1`,`b`)
  - `MultiVectorIndexConfig` (type="multivector"; PLAID; `dim`,`n_clusters`)
  - `NeighborhoodVectorConfig` (type="neighborhood_vector"; spec 181)
  - `HNSWIndexConfig` (type="hnsw"; native)
- **FR-176-003** `IndexConfig = Annotated[Union[…], Field(discriminator="type")]`.
- **FR-176-004** `Index` object methods: `build(wait=True, **kw)`, `status() -> {state, rows}`, `search(query, k)`, `insert(id, vector)`, `info()`, `drop()`.
- **FR-176-005** `engine.index(name) -> Index` raises `IndexNotFoundError` (175) when absent (was `ValueError` naming wrong build method).
- **FR-176-006** `Index.search` raises `IndexNotBuiltError` (175) when `status().state == "empty"`.
- **FR-176-007** `_build_fulltext_index` / `_build_vector_index` raise `IndexNotBuiltError`/`EmbeddingsMissingError` on empty source (close the silent-build hole; `ivf_build` already does this).
- **FR-176-008** `engine.list_indexes() -> list[Index]`.
- **FR-176-009** `create_index` is idempotent: re-creating a registered name with `replace=True` drops+recreates; without it, raises.

---

## Data Model

`iris_vector_graph/index_config.py` (new) — Pydantic models.
`iris_vector_graph/index_protocol.py` — `Index` (was `IndexHandle`) + dispatch tables `_BUILD/_SEARCH/_INSERT/_DROP/_INFO` keyed by the type literal.
Engine private helpers `_build_vector_index`, `_search_vector_index`,
`_vector_index_insert/drop/info`, `_build_fulltext_index`, `_build_multivector_index`,
`_build_neighborhood_index` (181) wrap the existing ObjectScript class calls
(`Graph.KG.IVFIndex`, `BM25Index`, `VecIndex`, `PLAIDSearch`, `QBucket`).

Example surface:
```python
idx = engine.create_index(VectorIndexConfig(name="genes", method="ivf", metric="cosine", nlist=256))
idx.build(wait=True)
idx.status()                         # {"state":"ready","rows":97238}
idx.search(query_vec, k=10)
engine.create_index(FulltextIndexConfig(name="docs", properties=["name","description"]))
```

---

## Acceptance Criteria (rubric-gated)

- **P1**: `create_index` is the only build verb; all types discoverable via the config union.
- **P2**: empty build → typed error; search on empty → `IndexNotBuiltError`.
- **P3**: every config field is a real decision; `metric`/`method` validated by Pydantic.
- **P4**: zero-config common path — `create_index(VectorIndexConfig(name=…)) ; idx.build()` works with defaults.
- **P5**: grammar — knowing `VectorIndexConfig` + `FulltextIndexConfig` predicts `MultiVectorIndexConfig`.
- **P7**: `Index` object is proof of existence; passed to search, not a string.
- **P8**: `idx.status()` is the single readiness call.
- e2e (live `ivg-iris`): build vector + fulltext index, status reports rows, search returns hits; empty-source build raises.

---

## Migration

All call sites of `ivf_build`/`bm25_build`/`vec_build`/`plaid_build`/`*_search`
in tests, examples, README, USER_GUIDE updated to the unified API.
