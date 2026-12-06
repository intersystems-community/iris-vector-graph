# Feature Specification: v1.97.0 Correctness Fixes + Tests

**Feature Branch**: `161-v197-correctness-tests`  
**Created**: 2026-05-16  
**Status**: Draft  

## User Scenarios & Testing

### User Story 1 — EMBEDDING config passthrough in ivg.retrieve (Priority: P1)

A developer calls `CALL ivg.retrieve('insulin resistance', 10)` and expects the Vec_Retrieve CTE to use their IRIS EMBEDDING() configuration — not an empty string that silently fails on any IRIS instance without a default embedding config registered.

**Why this priority**: `EMBEDDING(?, '')` will throw an IRIS SQL error on every instance without a registered default config. This makes `ivg.retrieve` broken out of the box.

**Independent Test**: `translate_to_sql` for `CALL ivg.retrieve('q', 5, 'myidx', '*', 60, 'my-model')` produces SQL containing `EMBEDDING(?, 'my-model')`.

**Acceptance Scenarios**:

1. **Given** `CALL ivg.retrieve('query', 10)` with no config arg, **When** translated, **Then** Vec_Retrieve uses `EMBEDDING(?, '')` (caller's responsibility if no default registered)
2. **Given** `CALL ivg.retrieve('query', 10, 'bm25idx', '*', 60, 'my-config')`, **When** translated, **Then** Vec_Retrieve contains `EMBEDDING(?, 'my-config')`
3. **Given** engine with `embedding_config='server-config'`, **When** retrieve called without explicit config, **Then** engine's config used as default

---

### User Story 2 — IRIS-efficient RRF SQL (Priority: P1)

The current double-scan ROW_NUMBER() pattern forces IRIS to scan BM25_Retrieve and Vec_Retrieve twice each. UNION ALL rank-assignment eliminates the double scan.

**Independent Test**: Generated SQL uses `UNION ALL` for RRF, not `FULL OUTER JOIN ... LEFT JOIN (SELECT ... ROW_NUMBER())`.

**Acceptance Scenarios**:

1. **Given** a valid `ivg.retrieve` call, **When** translated, **Then** SQL uses UNION ALL for RRF
2. **Given** nodes in both BM25 and vector indexes, **When** retrieve executes, **Then** results are ranked by combined RRF score descending
3. **Given** a node only in BM25, **When** retrieve executes, **Then** it still appears with BM25 contribution only
4. **Given** a node only in vector index, **When** retrieve executes, **Then** it still appears with vector contribution only

---

### User Story 3 — Unit tests for translator additions (Priority: P2)

`pytest tests/unit/test_retrieve_and_vector_distance.py` passes with zero IRIS connections.

**Acceptance Scenarios**:

1. `CALL ivg.retrieve('q', 5)` → SQL contains `BM25_Retrieve`, `Vec_Retrieve`, `UNION ALL`, `FETCH FIRST 5 ROWS ONLY`
2. `WHERE vector_distance(n, $vec) < 0.3` → SQL contains `VECTOR_COSINE(...)` with `1 -` prefix
3. `RETURN vector_similarity(n, $vec) AS sim` → SQL contains `VECTOR_COSINE(...)` without `1 -`
4. Retrieve with `'my-model'` config → SQL contains `EMBEDDING(?, 'my-model')`

---

### User Story 4 — E2E tests for EmbedQueue pipeline (Priority: P2)

`pytest tests/e2e/test_embed_queue_e2e.py` runs against the `iris_vector_graph` container.

**Acceptance Scenarios**:

1. `engine.enqueue_for_embedding(['n1','n2'])` → `engine.embed_queue_pending()` returns ≥ 2
2. `engine.process_embed_queue(batch_size=10)` → returns dict with `processed` and `errors` keys
3. Missing `Graph.KG.EmbedQueue` class → methods return gracefully (0/empty), no exception

---

## Functional Requirements

| ID | Requirement | Priority |
|----|-------------|----------|
| FR-001 | `ivg.retrieve` accepts optional 6th positional arg: embedding config string | P1 |
| FR-002 | When config arg provided, Vec_Retrieve uses `EMBEDDING(?, '<config>')` | P1 |
| FR-003 | When config absent, fallback to engine `embedding_config`, then empty string | P1 |
| FR-004 | `ivg.retrieve` SQL uses UNION ALL RRF pattern, not FULL OUTER JOIN + ROW_NUMBER subqueries | P1 |
| FR-005 | UNION ALL RRF includes nodes present in only one source | P1 |
| FR-006 | `tests/unit/test_retrieve_and_vector_distance.py` covers US3 acceptance scenarios | P2 |
| FR-007 | `tests/e2e/test_embed_queue_e2e.py` covers US4 acceptance scenarios | P2 |
| FR-008 | `vector_distance()` still produces `1 - VECTOR_COSINE(...)` | P2 |
| FR-009 | `vector_similarity()` still produces `VECTOR_COSINE(...)` | P2 |
| FR-010 | All existing translator unit tests continue to pass | P1 |

---

## Assumptions

- `ivg.retrieve` syntax: `CALL ivg.retrieve(query, limit, bm25_name?, vec_label?, rrf_k?, embedding_config?)`
- UNION ALL RRF: assign rank within each source, UNION ALL, aggregate `1/(rrf_k+rank)` per node, sort DESC, FETCH FIRST limit
- EmbedQueue e2e test skips when `Graph.KG.EmbedQueue` not compiled (uses `SKIP_IRIS_TESTS` guard + try/except)
- `TranslationContext` does not carry engine reference — embedding config must be passed as Cypher argument or resolved at call site

## Out of Scope

- Changing `ivg.retrieve` Cypher syntax
- `vector_distance` / `vector_similarity` behavior changes
- `start_background_embedding` e2e test (requires IRIS Task infrastructure)
