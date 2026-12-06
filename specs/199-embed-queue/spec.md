# Feature Specification: Enhanced Embedding Queue

**Feature Branch**: `199-embed-queue`
**Created**: 2026-06-27
**Status**: Draft
**Input**: User description: "Enhanced embedding queue for iris-vector-graph — bring ivg's orphaned async embedding queue up to a usable, batched, lifecycle-managed feature, incorporating the proven design of the PartnerB embed daemon. 80/20 cut. Target v2.4.0."

## Overview

iris-vector-graph (ivg) embeds text into vectors so nodes can be found by semantic
similarity. Today embedding happens **inline**: a caller asks to embed a node and
waits while the model runs. For large graphs that is slow and ties up the caller.

ivg already ships an *async embedding queue* concept (an ObjectScript-backed queue
plus engine methods to enqueue, process, count, and start background work), but the
queue was never usable end to end — its entries could only reference pre-existing
node IDs (not arbitrary text), processing ran one item at a time, and the engine
methods were broken until a recent fix. As a result the one real consumer that
needed async batch embedding at scale built its own parallel queue instead.

This feature makes ivg's queue genuinely usable by adopting the proven shape of that
consumer's design: a queue entry carries its own **text** and its **result inline**,
processing happens in **batches** (many items embedded in one model call), and every
entry moves through a clear **PENDING → DONE → ERROR** lifecycle that callers can
inspect. The goal is that a consumer can rely on ivg's built-in queue rather than
reimplementing one.

## Clarifications

### Session 2026-06-27

- Q: Is concurrent multi-processor processing supported for v2.4.0, or single-processor? → A: Single-processor; concurrent processors are out of scope (run one processor).
- Q: Dedup behavior when the same content is enqueued twice? → A: Node-id enqueue is keyed (re-enqueue overwrites, one entry per node); free-text enqueue always creates a new entry (no dedup).
- Q: Do completed (DONE) entries persist or auto-expire? → A: Persist until the caller clears them (manual clear-done only; no auto-expiry).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Batch-embed a freshly loaded graph asynchronously (Priority: P1)

A practitioner loads a large graph (tens of thousands of nodes) and wants the node
text embedded so semantic search works — without blocking their load process on the
embedding model. They enqueue the text for all new nodes, let a background worker
process the queue in batches, and later confirm the embeddings landed and search
returns the expected nodes.

**Why this priority**: This is the core reason the feature exists and the workload
the real-world consumer proved out (bulk load → enqueue → batched process → search).
Delivering just this story makes the queue independently valuable.

**Independent Test**: Against a live database, enqueue text for a set of nodes,
process the queue in batches with a test embedder, and assert (a) every entry reaches
DONE, (b) embeddings are stored and retrievable, (c) a vector search returns the
enqueued nodes. Fully exercises the real path with no mocking of the queue mechanics.

**Acceptance Scenarios**:

1. **Given** a graph with N un-embedded nodes whose text has been enqueued, **When**
   the queue is processed in batches of size B, **Then** all N entries reach status
   DONE and each node has a stored embedding.
2. **Given** a processed queue, **When** a semantic search is run for text matching an
   enqueued node, **Then** that node appears in the results.
3. **Given** more pending entries than one batch holds, **When** a single
   process-batch call runs, **Then** at most B entries are processed and the rest
   remain PENDING for a subsequent call.

---

### User Story 2 - Inspect and manage queue state (Priority: P2)

An operator running embedding as a background job needs to know how much work remains
and to tidy up completed entries so the queue does not grow without bound. They query
the number of pending entries to drive their polling loop, and clear finished entries
once results are consumed.

**Why this priority**: Without visibility and cleanup the queue is hard to operate at
scale, but the queue still delivers value (Story 1) without it. It is the operational
layer on top of the core.

**Independent Test**: Enqueue a known number of entries, assert the pending count
matches; process some; assert the pending count drops; clear completed entries and
assert they are removed while pending ones remain.

**Acceptance Scenarios**:

1. **Given** K entries enqueued and none processed, **When** the pending count is
   requested, **Then** it returns K.
2. **Given** some entries processed to DONE and some still PENDING, **When** completed
   entries are cleared, **Then** DONE entries are removed and PENDING entries remain.
3. **Given** an empty queue, **When** the pending count is requested, **Then** it
   returns 0 (no error).

---

### User Story 3 - Robust failure handling per entry (Priority: P3)

When embedding fails for a particular entry (e.g. malformed text, model error), the
operator wants that single entry marked as failed with a reason — without the whole
batch failing and without the entry silently disappearing — so they can diagnose and
retry it.

**Why this priority**: Production robustness. The happy path (Stories 1–2) is usable
without it, but real batch jobs need per-entry isolation of failures.

**Independent Test**: Enqueue several entries where one will fail embedding; process
the batch; assert the failing entry is marked ERROR with a captured message while the
others reach DONE.

**Acceptance Scenarios**:

1. **Given** a batch where one entry's embedding raises an error, **When** the batch
   is processed, **Then** that entry's status is ERROR with a message and the
   remaining entries reach DONE.
2. **Given** an entry in ERROR, **When** the pending count is requested, **Then** the
   errored entry is not counted as pending.

---

### Edge Cases

- **Empty queue processed**: processing when nothing is pending completes successfully
  and reports zero processed.
- **Duplicate enqueue**: enqueuing the same node id again overwrites that node's entry
  (last-writer-wins, one entry per node). Enqueuing free text again creates a new,
  independent entry (no dedup).
- **Backward-compatible enqueue**: enqueuing by node id (no inline text) still works
  for callers that relied on the prior behavior.
- **Result larger than a single storage cell**: a high-dimensional embedding result
  is stored and read back without truncation.
- **Concurrent processors**: out of scope for this release. The queue is designed for
  a single processor; running more than one processor concurrently is unsupported and
  its behavior is undefined.
- **Backend absent / not deployed**: queue methods degrade gracefully (return
  empty/zero/clear error) rather than raising uncaught exceptions to the caller.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: A queue entry MUST be able to carry its own text payload to be embedded,
  independent of whether a matching node already exists.
- **FR-002**: A queue entry MUST store its embedding result inline once computed, so
  the result can be retrieved from the entry without a separate lookup.
- **FR-003**: Each queue entry MUST have an observable status of PENDING, DONE, or
  ERROR, and an ERROR entry MUST carry a human-readable failure reason.
- **FR-004**: The system MUST support enqueuing multiple items in one bulk operation
  and report how many were enqueued.
- **FR-005**: The system MUST process pending entries in batches of a caller-specified
  size, embedding all texts in a batch in a single model invocation rather than one at
  a time.
- **FR-006**: Processing a batch MUST move successfully embedded entries to DONE with
  their result stored, and report the number processed.
- **FR-007**: A per-entry embedding failure MUST mark only that entry ERROR (with a
  message) and MUST NOT prevent the rest of the batch from completing.
- **FR-008**: The system MUST report the count of currently pending entries.
- **FR-009**: The system MUST allow clearing completed (DONE) entries while leaving
  pending entries intact.
- **FR-010**: The system MUST retain the ability to start background processing of the
  queue (the existing capability), returning an identifier or status for the work
  started.
- **FR-011**: All queue operations MUST degrade gracefully when the queue backend is
  unavailable — returning empty/zero/safe defaults or a clear error — rather than
  surfacing an uncaught low-level exception.
- **FR-012**: Existing callers that enqueue by node id MUST continue to work
  unchanged (backward compatibility).
- **FR-013**: After processing, embeddings produced via the queue MUST be discoverable
  through the system's existing semantic (vector) search.
- **FR-014**: Enqueue-by-node-id MUST be keyed on the node id (one entry per node;
  re-enqueue overwrites, last-writer-wins). Enqueue-by-free-text MUST create a new,
  independent entry each time (no deduplication).
- **FR-015**: The queue MUST behave correctly under single-processor operation.
  Concurrent multi-processor processing is NOT a requirement; the system need not
  guarantee against double-processing when multiple processors run simultaneously.
- **FR-016**: Completed (DONE) and failed (ERROR) entries MUST persist until the
  caller clears completed entries; the system MUST NOT auto-expire them.

### Key Entities

- **Queue Entry**: A unit of embedding work. Attributes: a request identifier, the
  text to embed (and/or the target node id), current status (PENDING/DONE/ERROR), the
  inline embedding result when DONE, a failure reason when ERROR, and a queued-at
  timestamp.
- **Queue**: The ordered collection of entries, supporting enqueue (single and bulk),
  batched processing, pending count, and clearing of completed entries.
- **Embedder**: The component that turns a batch of texts into vectors. Treated as a
  dependency of processing; its specifics (model, dimensions) are out of scope here.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A practitioner can embed a 10,000-node graph by enqueue-then-batch
  without the enqueue step waiting on the embedding model.
- **SC-002**: Processing the same set of texts in batches completes in fewer model
  invocations than processing them one at a time (batch of size B uses about 1
  invocation per B items, not 1 per item).
- **SC-003**: After a queue run, at least 99% of successfully enqueued, well-formed
  entries are retrievable via semantic search.
- **SC-004**: An operator can determine remaining work (pending count) and reclaim
  space (clear completed) without inspecting internal storage.
- **SC-005**: A single malformed entry in a batch never causes more than that one
  entry to fail; the rest complete.
- **SC-006**: A consumer can adopt ivg's built-in queue for async embedding without
  reimplementing queue mechanics of their own.

## Assumptions

- **Single-model queue**: The queue embeds with one model/configuration at a time.
  Per-request model selection (primary vs sentence model) is explicitly deferred.
- **No bundled daemon**: ivg ships the queue primitives (enqueue / process-batch /
  pending-count / clear / start-background). A long-running poller/daemon process is
  the consumer's responsibility; this spec does not ship one.
- **Request identity**: Enqueue-by-node-id is keyed on the node id — one entry per
  node, and re-enqueuing the same node id overwrites that entry (last-writer-wins).
  Enqueue-by-free-text is not keyed — each enqueue creates a new entry with a
  generated request id and is not deduplicated.
- **Single processor**: The queue is processed by one processor at a time. Concurrent
  multi-processor processing is out of scope for this release; no cross-process claim
  or lock guarantee is provided. The supported deployment is a single poller.
- **Completed-entry retention**: DONE and ERROR entries persist until the caller
  explicitly clears completed entries. There is no automatic expiry; bounding queue
  growth is the operator's responsibility via the clear-completed operation.
- **Result storage**: Embedding results are stored in a form that accommodates the
  full vector dimension without truncation.
- **Graceful degradation matches house style**: Backend-absent behavior mirrors the
  existing engine convention (warn + safe default), consistent with other queue/IRIS
  calls.

## Out of Scope

- Per-request multi-model dual-dispatch (primary + sentence model per entry).
- A bundled long-running embedding daemon/poller process.
- GPU thread-pinning, torch tuning, or other model-runtime performance knobs.
- Migrating the existing external consumer to ivg's queue (separate repository; its
  daemon is richer and is not modified here).
- Changing the inline (synchronous) embedding paths; this feature adds the async queue
  path alongside them.

## Dependencies

- An existing embedding mechanism capable of turning a batch of texts into vectors.
- The existing semantic (vector) search used to validate that queued embeddings are
  discoverable (Story 1, FR-013).
- The existing engine ↔ database call seam used by other graph operations.
