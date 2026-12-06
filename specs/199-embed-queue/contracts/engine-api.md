# Phase 1 Contract: Engine API + ObjectScript classmethods

## Python engine methods (`EmbeddingsMixin`, on `IRISGraphEngine`)

All Python methods call ObjectScript via the canonical seam
`iris_vector_graph.schema._call_classmethod(self.conn, "Graph.KG.EmbedQueue", <method>, *args)`.
All degrade gracefully (warn + safe default) when the backend is unavailable (FR-011).

### `enqueue_for_embedding(node_ids=None, texts=None, embedding_config="") -> int`

Enqueue work. Backward compatible: existing callers pass `node_ids` (list[str]) and get
node-keyed entries (FR-012). New: pass `texts` (list[str]) for free-text entries
(always-new). Returns the number of entries enqueued.

- node_ids → `BulkEnqueue(idsJson, embedding_config)` (node-keyed, overwrite)
- texts → `BulkEnqueueText(textsJson, embedding_config)` (free-text, always-new)
- Empty/None both → returns 0.

### `process_embed_queue(batch_size=100) -> dict`

Process up to `batch_size` PENDING entries in ONE embedder invocation. Returns
`{"processed": int, "errors": int}`.

Flow:
1. `claim = _call_classmethod(conn, "Graph.KG.EmbedQueue", "ClaimPendingBatch", batch_size)`
   → JSON `[{"reqId":..,"text":..,"node_id":..}, ...]`.
2. If empty → return `{"processed": 0, "errors": 0}`.
3. `vectors = self.embedder.encode([e["text"] for e in claim])` — ONE call (SC-002).
   (Resolve the embedder via the engine's configured embedder / auto-init path — the
   same path fixed in commit bd735b4. If no embedder available → each entry ERROR with
   that reason; return counts.)
4. Per entry: on success `SetResult(reqId, "DONE", vecStr)` and, if `node_id` non-empty,
   upsert into `kg_NodeEmbeddings`; on per-entry failure `SetResult(reqId, "ERROR", msg)`
   (FR-007 — one failure does not abort the batch).
5. Return processed/errors counts.

### `embed_queue_pending() -> int`

`PendingCount()` → count of PENDING entries (FR-008). 0 on empty or backend-absent.

### `clear_done() -> int`  *(NEW engine method)*

`ClearDone()` → removes DONE entries, leaves PENDING/ERROR intact (FR-009). Returns the
number cleared. 0 on backend-absent.

### `start_background_embedding(batch_size=100) -> str`

Unchanged behavior — `StartBackgroundTask(batch_size)` (FR-010). "" on backend-absent.

## ObjectScript classmethods (`Graph.KG.EmbedQueue`)

| Method | Signature | Behavior |
|--------|-----------|----------|
| `BulkEnqueue` | `(nodeIds:%DynamicArray, config:%String="") -> %Integer` | node-keyed PENDING entries; fills `text` from node display text; returns count. *(retained, enhanced to subscripted entry)* |
| `BulkEnqueueText` | `(texts:%DynamicArray, config:%String="") -> %Integer` | **NEW** — free-text PENDING entries, generated reqIds; returns count |
| `ClaimPendingBatch` | `(batchSize:%Integer=100) -> %String(JSON)` | **NEW** — first N PENDING entries as JSON `[{reqId,text,node_id}]` (plain scan, single-processor) |
| `SetResult` | `(reqId:%String, status:%String, payload:%String) -> %Status` | **NEW** — set status DONE (payload=result) or ERROR (payload=message) on an entry |
| `PendingCount` | `() -> %Integer` | count PENDING (tolerant of legacy lowercase) |
| `ClearDone` | `() -> %Integer` | remove DONE entries; leave PENDING/ERROR |
| `Enqueue` | `(nodeId, config="") -> %Status` | **retained** for back-compat (writes subscripted entry now) |
| `ProcessBatch` | `(batchSize=100, timeout=30) -> %String(JSON)` | **retained** — legacy native-`EMBEDDING()` per-row path for callers not using the Python batch path |
| `StartBackgroundTask` | `(batchSize=100) -> %String` | unchanged |

### Status canonicalization

Write UPPERCASE PENDING/DONE/ERROR. On read (`PendingCount`, `ClaimPendingBatch`) treat
legacy lowercase `pending`/`done`/`error` as equivalent (back-compat, R5).

## Error / edge behavior (cross-cutting)

- Empty queue processed → `{"processed":0,"errors":0}` (no error).
- Backend class missing → Python methods return safe defaults + log warning (FR-011);
  never raise to caller.
- Per-entry embedding failure → that entry ERROR, batch continues (FR-007).
- Re-enqueue node id → overwrites; re-enqueue text → new entry (FR-014).
