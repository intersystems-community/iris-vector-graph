# Tasks: Enhanced Embedding Queue

**Input**: Design documents from `/specs/199-embed-queue/`
**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/engine-api.md

**Tests**: MANDATORY (constitution III Test-First + IV IRIS E2E). Tests are written
before implementation in every phase; the E2E phase gate (US1) must pass before the
feature is considered done.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: parallelizable (different files, no incomplete dependency)
- **[Story]**: US1 / US2 / US3 (Setup & Foundational have no story label)
- All paths are repo-root relative.

## Test discipline (R8 — the lesson this feature came from)

- Unit tests patch the REAL seam `iris_vector_graph.schema._call_classmethod`.
  **NEVER `mock.patch(..., create=True)` on a name the code does not actually resolve**
  at that target — that fabricates phantom symbols and masks bugs (it is exactly what
  hid the three bugs that spawned this spec).
- New test files set `SKIP_IRIS_TESTS` default `"false"`; no hardcoded IRIS ports.

---

## Phase 1: Setup

- [x] T001 Create unit test file `tests/unit/test_embed_queue_unit.py` (skeleton:
  imports, `_make_eng()` helper mirroring `test_embeddings_unit.py`, no
  `create=True`).
- [x] T002 Create E2E test file `tests/integration/test_embed_queue_e2e.py` (skeleton:
  uses the `iris_connection` fixture, `SKIP_IRIS_TESTS` default `"false"`, no
  hardcoded ports).

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: The `^EmbedQueue` subscripted entry schema + status canonicalization that
ALL stories depend on. Must complete before US1–US3.

- [x] T003 [P] Unit test (FAIL-FIRST): `ClaimPendingBatch` / `SetResult` round-trip and
  status canonicalization (PENDING/DONE/ERROR; legacy lowercase tolerated on read) —
  patch `schema._call_classmethod`, assert the right classmethod + args. In
  `tests/unit/test_embed_queue_unit.py`.
- [x] T004 Enhance `iris_src/src/Graph/KG/EmbedQueue.cls`: migrate entry storage to the
  subscripted form `^EmbedQueue(reqId, "text"|"status"|"result"|"error"|"node_id"|"queued_at")`
  per data-model.md; write UPPERCASE statuses; keep legacy `Enqueue`/`ProcessBatch`
  working (back-compat, FR-012) by reading both forms.
- [x] T005 Add ObjectScript `SetResult(reqId, status, payload)` to `EmbedQueue.cls`
  (DONE→result, ERROR→message) per contract.
- [x] T006 Add ObjectScript `ClaimPendingBatch(batchSize)` to `EmbedQueue.cls` — plain
  ordered scan returning first N PENDING entries as JSON `[{reqId,text,node_id}]`
  (single-processor, no claim state — R2).
- [x] T007 Update `PendingCount` / `ClearDone` in `EmbedQueue.cls` for the subscripted
  schema (PendingCount tolerant of legacy lowercase; ClearDone removes DONE, leaves
  PENDING/ERROR — FR-009/FR-016).
- [x] T008 Compile `EmbedQueue.cls` into the live container and confirm it resolves
  (`ivg-iris-enterprise` on this machine). Phase gate for foundational.

**Checkpoint**: queue schema + lifecycle primitives exist and compile; T003 passes.

---

## Phase 3: User Story 1 — Batch-embed a graph asynchronously (Priority: P1) 🎯 MVP

**Goal**: enqueue → batched process (one model call per batch) → results land → search
finds them.

**Independent test**: enqueue text for N nodes, process in batches with a test
embedder, assert all DONE, embeddings stored, vector search returns them.

### Tests first

- [x] T009 [P] [US1] Unit test (FAIL-FIRST): `enqueue_for_embedding(node_ids=[...])`
  calls `BulkEnqueue` with the right args and returns the count (patch
  `schema._call_classmethod`).
- [x] T010 [P] [US1] Unit test (FAIL-FIRST): `enqueue_for_embedding(texts=[...])` calls
  `BulkEnqueueText` and returns the count.
- [x] T011 [P] [US1] Unit test (FAIL-FIRST): `process_embed_queue(batch_size=B)` claims
  a batch, calls `self.embedder.encode([...])` **exactly once** for the batch (assert
  call count == 1 — SC-002), and writes each result via `SetResult(..., "DONE", ...)`.
- [x] T012 [US1] Unit test (FAIL-FIRST): `process_embed_queue` returns at most B
  processed when more than B are pending; remainder stays PENDING.

### Implementation

- [x] T013 [US1] Add ObjectScript `BulkEnqueueText(texts, config)` to `EmbedQueue.cls`
  (free-text, generated reqIds via `$Increment(^EmbedQueue("$seq"))`, always-new — R3).
- [x] T014 [US1] Update `enqueue_for_embedding` in `iris_vector_graph/_engine/embeddings.py`
  to accept `node_ids=None, texts=None, embedding_config=""` — route node_ids→BulkEnqueue,
  texts→BulkEnqueueText; back-compat preserved (positional node_ids still works, FR-012).
- [x] T015 [US1] Rewrite `process_embed_queue` (batched) in `embeddings.py`: call
  `ClaimPendingBatch`; if empty return `{"processed":0,"errors":0}`; resolve the engine
  embedder (same path fixed in bd735b4); `encode` ALL texts in ONE call; per entry
  `SetResult(DONE, vecStr)` + upsert `kg_NodeEmbeddings` when node_id present (FR-013);
  return counts. All via `schema._call_classmethod`.

### E2E phase gate (constitution IV — NON-OPTIONAL)

- [x] T016 [US1] E2E (live container) in `tests/integration/test_embed_queue_e2e.py`:
  create N nodes → `enqueue_for_embedding(node_ids=...)` → loop
  `process_embed_queue(batch_size=...)` until pending==0 → assert all DONE, embeddings
  present in `kg_NodeEmbeddings`, and `vector_search` returns the enqueued nodes
  (covers acceptance scenarios 1–3 + FR-013). **Must pass before Phase 4.**

**Checkpoint**: US1 fully works end to end against a live DB. This is the MVP.

---

## Phase 4: User Story 2 — Inspect & manage queue state (Priority: P2)

**Goal**: pending count drives a poller; clear_done bounds growth.

### Tests first

- [x] T017 [P] [US2] Unit test (FAIL-FIRST): `embed_queue_pending()` returns
  `PendingCount` result; 0 on empty and on backend-absent (no raise — FR-011).
- [x] T018 [P] [US2] Unit test (FAIL-FIRST): `clear_done()` calls `ClearDone`, returns
  the cleared count; 0 on backend-absent.

### Implementation

- [x] T019 [US2] Add `clear_done()` engine method to `embeddings.py` (thin pass-through
  to `ClearDone` via the seam, graceful default).
- [x] T020 [US2] Confirm `embed_queue_pending()` works against the subscripted schema
  (already a pass-through; adjust if needed).

### E2E phase gate

- [x] T021 [US2] E2E (live): enqueue K → assert pending==K → process some → assert
  pending drops → `clear_done()` → assert DONE removed, PENDING intact (acceptance
  scenarios 1–3). **Must pass before Phase 5.**

**Checkpoint**: queue is operable (visibility + cleanup) on a live DB.

---

## Phase 5: User Story 3 — Per-entry failure isolation (Priority: P3)

**Goal**: one bad entry → ERROR with message; rest of batch completes.

### Tests first

- [x] T022 [P] [US3] Unit test (FAIL-FIRST): in `process_embed_queue`, when one entry's
  embedding raises, that entry gets `SetResult(..., "ERROR", msg)` and the others still
  reach DONE; returned `errors`==1, `processed`==rest (FR-007).
- [x] T023 [P] [US3] Unit test (FAIL-FIRST): ERROR entries are not counted by
  `embed_queue_pending()` (FR-003).

### Implementation

- [x] T024 [US3] Add per-entry try/except around the encode→SetResult step in
  `process_embed_queue` so a single failure marks only that entry ERROR and does not
  abort the batch (FR-007). Capture the message into the entry.

### E2E phase gate

- [x] T025 [US3] E2E (live): enqueue several entries incl. one that fails embedding →
  process → assert the failing entry is ERROR with a message, the rest DONE, and the
  errored entry is excluded from pending count. **Must pass before Phase 6.**

**Checkpoint**: robust batch processing on a live DB.

---

## Phase 6: Polish & Cross-Cutting

- [x] T026 [P] Verify `start_background_embedding()` still works (regression; FR-010) —
  unit test asserts the `StartBackgroundTask` pass-through.
- [x] T027 [P] Update CHANGELOG.md (v2.4.0 entry) and docstrings on the 5 engine queue
  methods describing the new text+batch capability and the single-processor /
  persist-until-cleared semantics.
- [x] T028 [P] Coverage check: ≥90% on changed code in `embeddings.py` (queue methods)
  via `.venv/bin/python -m coverage` (NOT conda base — numpy reimport guard). Confirm
  no `create=True`-masked phantom patches remain in the new tests.
- [x] T029 Full unit suite green CI-style (no container): `.venv/bin/python -m pytest
  tests/unit/ -q`. Full E2E green on `ivg-iris-enterprise`.

---

## Dependencies & Execution Order

- **Phase 1 (Setup)** → **Phase 2 (Foundational, blocking)** → **US1** → **US2** → **US3** → **Polish**.
- US1 is the MVP and the primary E2E gate; US2/US3 build on the same schema and methods.
- Within a phase: tests (T0xx [P]) first, then implementation, then the E2E gate.
- ObjectScript tasks (T004–T007, T013) must compile (T008) before the Python batch path
  (T015) can run against a live container.

## Parallel opportunities

- Setup: T001, T002 in parallel.
- US1 tests T009/T010/T011 in parallel (distinct test cases, same file — write
  together).
- Polish: T026/T027/T028 in parallel.

## Implementation Strategy

MVP = Phase 1 + 2 + US1 (T001–T016): a working async batched embed queue with live E2E.
US2 and US3 are incremental hardening. Ship after each E2E gate passes.
