# Tasks: Incremental Node Embedding (embed_nodes) — Spec 041

**Feature Branch**: `041-embed-nodes`
**Status**: Implementation complete. Unit tests complete. Integration E2E tests for
vector recall round-trip need a real embedding model and are deferred.

---

## Phase 1: Unit Tests (Complete)

- [X] T001 `test_embed_selector.py` — selector param validation (23 tests pass, no container)
- [X] T002 `test_embed_selector_unit.py` — SQL generation for WHERE clauses (11 tests)
- [X] T003 `test_embeddings_unit.py` — embed_nodes unit tests with mocked embedding calls
- [X] T004 `test_embed_nodes_params.py` — parameter validation unit tests
- [X] T005 `test_edge_embeddings.py` — edge embedding unit + E2E tests (22 tests)
- [X] T006 `test_engine_embeddings.py` — engine-level embedding unit tests

---

## Phase 2: Integration Tests (Mostly complete)

- [X] T010 `tests/integration/test_embeddings_integration.py` — 15 pass (1 skip)
- [X] T011 `tests/integration/test_embeddings_paths.py` — embedding code path coverage
- [X] T012 `tests/integration/test_embed_queue_e2e.py` — async embed queue round-trip
- [ ] T013 `tests/integration/test_embeddings_api.py::test_store_embedding_and_knn`
  — **FAILING**: IRIS vector dimension mismatch in test setup (stores wrong-dimension
  vector; field validation error). Not introduced by spec-041; pre-existing.
  Fix: test must use `embedding_dimension=4` and a 4-element vector.

---

## Phase 3: E2E — Vector Recall Round-Trip (Deferred)

These tests require a real embedding model (OpenAI, sentence-transformers, or similar)
and are not runnable in CI without credentials or a local model server.

- [ ] T020 [US1] E2E: `embed_nodes(where=None)` → all nodes have embeddings in
  `kg_NodeEmbeddings`; `execute_knn_vec(query_vec, k=5)` returns nodes including
  the embedded one. **Requires**: real embedding model.
- [ ] T021 [US1] E2E: `embed_nodes(where="node_id NOT LIKE 'NCIT:%'")` → only
  non-NCIT nodes embedded; NCIT nodes unchanged. **Requires**: real embedding model.
- [ ] T022 [US1] E2E: `embed_nodes` idempotent — second call with same nodes returns
  `embedded=0, skipped=N`. **Requires**: real embedding model.
- [ ] T023 [US1] E2E: `embed_nodes(force=True)` re-embeds all matching nodes.
  **Requires**: real embedding model.
- [ ] T024 [US2] E2E: `progress_callback` receives (n, total) pairs incrementally.
  **Requires**: real embedding model.

---

## Known issues

- `test_embeddings_api.py::test_store_embedding_and_knn` fails due to vector dimension
  mismatch in the test fixture. The test inserts a FLOAT vector into a DOUBLE column
  or uses a mismatched dimension. This is a test bug, not an engine bug. Fix tracked
  separately.
