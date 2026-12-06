# Implementation Plan: Enhanced Embedding Queue

**Branch**: `199-embed-queue` | **Date**: 2026-06-27 | **Spec**: [spec.md](./spec.md)
**Input**: Feature specification from `/specs/199-embed-queue/spec.md`

## Summary

Make ivg's async embedding queue usable end to end. Queue entries gain a text payload
and an inline result; processing happens in batches (one embedder call per batch);
entries move through PENDING → DONE → ERROR with a captured failure reason; and the
engine exposes enqueue (bulk), process-batch, pending-count, and clear-done, plus the
existing start-background. Single-processor, node-id-keyed enqueue (free-text
always-new), DONE entries persist until cleared.

**Key technical approach** — *where the embedding runs*: the existing
`Graph.KG.EmbedQueue` (ObjectScript) embeds via native IRIS `EMBEDDING()` SQL, one row
at a time. That cannot batch a Python `SentenceTransformer` call, which is what the
spec's "one model invocation per batch" and the real consumer (PartnerB) actually do.
Therefore the **lifecycle/storage stays in ObjectScript** (the `^EmbedQueue` global is
the source of truth for entries and status) and the **batch embedding moves to the
Python `process_embed_queue` method**, which already holds the engine's embedder. The
flow:

1. `enqueue_for_embedding(...)` → ObjectScript `BulkEnqueue` writes PENDING entries
   (now carrying text).
2. `process_embed_queue(batch_size)` (Python) → ObjectScript `ClaimPendingBatch`
   returns up to N pending entries' `(reqId, text)`; Python encodes ALL texts in one
   `self.embedder` call; writes each vector back via ObjectScript `SetResult(reqId,
   status, result|error)`; stores the embedding into `kg_NodeEmbeddings` for node-keyed
   entries so vector search finds them (FR-013).
3. `embed_queue_pending()` / `clear_done()` / `start_background_embedding()` are thin
   ObjectScript pass-throughs.

This keeps the global the single source of truth (ObjectScript owns it), satisfies
batched encoding (Python owns the model), and preserves backward compatibility: the
old `Enqueue(nodeId, config)` and `ProcessBatch` (native-SQL embedding) paths remain
for callers that relied on them; the new text+batch path is additive.

## Technical Context

**Language/Version**: Python 3.10+ (3.13 verified); ObjectScript (IRIS 2024.1+)
**Primary Dependencies**: existing `iris_vector_graph` engine + `schema._call_classmethod`
seam; an embedder with a batch-capable `encode([...])` (sentence-transformers in
`[full]`/optional); no new third-party dependency
**Storage**: `^EmbedQueue(reqId)` global (entry: text, status, result, error, node_id,
queued_at); `Graph_KG.kg_NodeEmbeddings` for landed node embeddings (existing schema)
**Testing**: pytest — unit (mocked `_call_classmethod`, real seam targets, NO
`create=True` on phantom names) + live-container E2E
**Target Platform**: InterSystems IRIS (Linux container)
**Project Type**: single (library) — `iris_vector_graph/` + `iris_src/src/`
**Performance Goals**: batch of size B uses ~1 embedder invocation per B items (SC-002),
not 1 per item
**Constraints**: single-processor (no cross-process claim guarantee); backward
compatible with the existing node-id `Enqueue`/`ProcessBatch`; DONE/ERROR persist until
cleared
**Scale/Scope**: validated at ~10,000-node enqueue (SC-001); 6 engine methods, 1
ObjectScript class enhanced

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

- **I. Library-First** — ✅ all work in `iris_vector_graph/` + `iris_src/src/`; no
  app-specific workaround. Brings the proven external design into the shared library.
- **II. Compatibility-First** — ✅ existing `Enqueue(nodeId, config)` and the native-SQL
  `ProcessBatch` remain; text+batch path is additive (FR-012). New engine method
  `clear_done()` only adds surface.
- **III. Test-First (Non-Negotiable)** — ✅ each phase writes failing unit tests before
  code; E2E is a phase gate, not polish.
- **IV. Integration & E2E for IRIS** — ✅ this is an IRIS-backend feature; plan includes
  a non-optional E2E phase (see below).
- **V. Simplicity** — ✅ no new abstraction; reuse `^EmbedQueue` global + the existing
  `_call_classmethod` seam + the existing engine embedder. No daemon, no multi-model.
- **VI. Grounding** — verified against authoritative sources:

**Principle IV gate (IRIS-backend features)**:

- [x] Dedicated, named IRIS container — `ivg-iris` (Community, port 21972) /
  `ivg-iris-enterprise` (Enterprise, port 31972), per constitution + CLAUDE.md,
  managed by `scripts/test-container.sh` / `scripts/enterprise-container.sh`. (Note:
  on this 16+-core machine, Community ≤2 cores → use enterprise as primary:
  `IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972`.)
- [x] Explicit E2E test phase (non-optional, not "polish") covering all user stories —
  Phase E below, the US1 phase gate.
- [x] `SKIP_IRIS_TESTS` defaults to `"false"` in all new test files.
- [x] No hardcoded IRIS ports; resolved via the conftest fixtures (`iris_connection`)
  and `IVG_PORT`/registry — never literal ports in test code.

> Grounding note: container names (`ivg-iris`/`ivg-iris-enterprise`), ports
> (21972/31972), schema prefix (`Graph_KG`), and the `_call_classmethod(conn, ...)`
> seam were all read from constitution.md, CLAUDE.md, `iris_src/src/Graph/KG/EmbedQueue.cls`,
> and `iris_vector_graph/schema.py` in this repo — not assumed.

## Project Structure

### Documentation (this feature)

```text
specs/199-embed-queue/
├── plan.md              # This file
├── research.md          # Phase 0 — design decisions (embedding location, schema shape)
├── data-model.md        # Phase 1 — ^EmbedQueue entry schema + lifecycle
├── quickstart.md        # Phase 1 — enqueue→process→search usage walkthrough
├── contracts/
│   └── engine-api.md    # Phase 1 — the 6 engine method signatures + ObjectScript classmethods
└── tasks.md             # Phase 2 (/speckit.tasks)
```

### Source Code (repository root)

```text
iris_vector_graph/
├── _engine/
│   └── embeddings.py          # EmbeddingsMixin — enqueue_for_embedding, process_embed_queue
│                              #   (now batched, text-aware), embed_queue_pending,
│                              #   clear_done (NEW), start_background_embedding
├── schema.py                  # _call_classmethod(conn, cls, method, *args) — the seam (unchanged)
└── engine.py                  # IRISGraphEngine facade (no change beyond mixin)

iris_src/src/Graph/KG/
└── EmbedQueue.cls             # Enhanced: text+result+error inline; EnqueueText,
                               #   ClaimPendingBatch, SetResult, PendingCount, ClearDone;
                               #   legacy Enqueue/ProcessBatch retained

tests/
├── unit/
│   └── test_embed_queue_unit.py        # NEW — mocked seam, lifecycle, batching, dedup, errors
└── integration/  (or tests/e2e/)
    └── test_embed_queue_e2e.py         # NEW — live container: enqueue→process→search (US1 gate)
```

**Structure Decision**: Single-project library layout (the established ivg structure).
ObjectScript queue class is the source of truth for entries; Python mixin orchestrates
batched embedding. No new package, no new module file — enhances the existing
`EmbeddingsMixin` and `EmbedQueue.cls`.

## Design Notes (resolves spec Assumptions + deferred clarify items)

- **Entry schema** (`^EmbedQueue(reqId)`): subscripted form
  `^EmbedQueue(reqId, "text"|"status"|"result"|"error"|"node_id"|"queued_at")`.
  `reqId` = node_id for node-keyed enqueue (overwrite), or a generated id for free text
  (always-new). Status values uppercased to PENDING/DONE/ERROR (legacy lowercase mapped
  on read for back-compat). Result stored as a comma-joined float string (matches the
  consumer pattern; accommodates full dimension — addresses the "result larger than one
  cell" edge case via the existing large-string handling if needed).
- **Batching seam**: new `ClaimPendingBatch(batchSize)` returns JSON
  `[{reqId, text, node_id}, ...]` of up to N PENDING entries (single-processor, so a
  plain `$Order` scan is sufficient — no atomic claim needed per clarify Q1). Python
  encodes the texts in one `self.embedder.encode([...])` call, then calls
  `SetResult(reqId, "DONE", vecStr)` or `SetResult(reqId, "ERROR", msg)` per entry.
- **Default batch size** (deferred clarify item): 100, matching the existing method
  default. Documented in the contract.
- **Error surfacing** (deferred clarify item): per-entry ERROR status + message on the
  entry (FR-003/FR-007); Python logs a warning on batch-level failure and returns safe
  defaults (FR-011), consistent with the existing house style.
- **Node-keyed result landing**: when an entry has a `node_id`, its vector is also
  written to `kg_NodeEmbeddings` so vector search finds it (FR-013). Free-text-only
  entries keep the result inline (no node to attach to).

## Complexity Tracking

> No constitution violations. No entries required.
