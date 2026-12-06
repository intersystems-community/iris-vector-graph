# Phase 0 Research: Enhanced Embedding Queue

## R1 — Where does the batch embedding run: ObjectScript or Python?

**Decision**: ObjectScript owns the queue (entries + lifecycle in `^EmbedQueue`); Python
`process_embed_queue` performs the batched embedding using the engine's embedder.

**Rationale**: The spec (FR-005, SC-002) requires "all texts in a batch embedded in a
single model invocation." The model is a Python `SentenceTransformer`-style embedder
(`encode([...])`). ObjectScript cannot batch-invoke a Python model object cleanly, and
the legacy `ProcessBatch` uses native IRIS `EMBEDDING()` SQL one row at a time — which
does not batch and ties the queue to a SQL-side embedding config. The real-world
consumer (PartnerB `embed_daemon.py`) does exactly this split: a Python loop reads the
queue global, batches the texts, calls `encode(batch)`, writes results back. We adopt
that proven shape.

**Alternatives considered**:

- *All-ObjectScript with native `EMBEDDING()`*: keeps it server-side but cannot batch a
  Python model and forces a SQL embedding config; rejected (fails SC-002, narrows to
  IRIS-native embedding only).
- *All-Python queue (new global owned by Python)*: would duplicate the existing
  `^EmbedQueue` and break back-compat with the ObjectScript class; rejected (Principle
  II + V).

## R2 — Concurrency: atomic claim vs simple scan?

**Decision**: Simple `$Order` scan of PENDING entries; no atomic claim / PROCESSING
state. (Clarify Q1 → single-processor.)

**Rationale**: Single-processor is the supported deployment (spec Assumptions, FR-015).
Atomic claiming + a PROCESSING state is the "80% effort for marginal gain" already
deferred. A plain scan returning the first N pending entries is correct and simplest
(Principle V).

**Alternatives considered**: PROCESSING state reserved for future concurrent claim —
rejected for now (adds schema + read-mapping complexity with no current consumer).

## R3 — Entry identity / dedup

**Decision**: `reqId` = node_id for node-keyed enqueue (overwrite, one entry per node);
generated id (counter/`$Increment`) for free-text enqueue (always-new). (Clarify Q2.)

**Rationale**: Re-enqueuing a node means "re-embed this node" — one entry, last wins,
avoids duplicate node embeddings. Free text has no natural key, so each is distinct.
Preserves the existing node-id `Enqueue` semantics (back-compat, FR-012).

## R4 — Result storage form

**Decision**: Store the vector as a comma-joined float string in
`^EmbedQueue(reqId, "result")`; for node-keyed entries also write to
`kg_NodeEmbeddings` so vector search finds it (FR-013).

**Rationale**: Matches the consumer pattern and the existing `TO_VECTOR(?, ...)` insert
form. Inline string accommodates the full dimension; if a single global node exceeds
limits, IRIS handles long strings (and the dimension here, e.g. 384/768, is well within
bounds). Keeps the result retrievable from the entry (FR-002) AND discoverable in search
(FR-013).

## R5 — Status value normalization

**Decision**: Canonical statuses are UPPERCASE `PENDING` / `DONE` / `ERROR`. On read,
legacy lowercase (`pending`/`done`/`error` from the old class) is mapped to the
canonical form so old entries and new entries coexist.

**Rationale**: Spec uses uppercase; the consumer used uppercase; back-compat with the
old lowercase requires a tolerant read. Low cost, avoids a migration.

## R6 — Retention of completed entries

**Decision**: DONE/ERROR entries persist until `ClearDone` is called; no auto-expiry.
(Clarify Q3.) `ClearDone` removes DONE entries (and, per FR-009, leaves PENDING intact).

**Rationale**: Keeps the queue a simple primitive; operator owns retention via the
clear operation (Story 2). Auto-expiry/TTL is deferred machinery.

## R7 — Default batch size

**Decision**: 100 (unchanged from the existing method default).

**Rationale**: Matches current behavior; no reason to change. Documented in the
contract. Caller may override.

## R8 — Test seam discipline (lesson from the bug that triggered this work)

**Decision**: Unit tests patch the REAL seam `iris_vector_graph.schema._call_classmethod`
(module function) — never a phantom name with `mock.patch(..., create=True)`. The E2E
runs the actual path against a live container with a real (or deterministic stand-in)
embedder.

**Rationale**: The three bugs this feature grew out of survived precisely because unit
tests patched non-existent names via `create=True`, fabricating the missing symbol and
masking the defect. The new tests must fail if a seam name is wrong. The E2E is the
ultimate guard — it cannot be fooled by a mock.
