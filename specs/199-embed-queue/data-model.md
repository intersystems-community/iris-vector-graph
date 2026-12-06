# Phase 1 Data Model: Enhanced Embedding Queue

## Storage: `^EmbedQueue` global (ObjectScript-owned)

Entries are keyed by `reqId` and stored as subscripted nodes (replacing the prior
single `$LB(config, status, queued_at)` packed form). Subscripted form makes per-field
read/write cheap and lets the entry carry text + result + error.

```text
^EmbedQueue(reqId, "status")     = "PENDING" | "DONE" | "ERROR"
^EmbedQueue(reqId, "text")       = <text to embed>            ; free-text or node display text
^EmbedQueue(reqId, "node_id")    = <node id> | ""            ; set for node-keyed entries
^EmbedQueue(reqId, "result")     = "<f1>,<f2>,...,<fN>" | ""  ; comma-joined vector, set on DONE
^EmbedQueue(reqId, "error")      = <message> | ""            ; set on ERROR
^EmbedQueue(reqId, "queued_at")  = <$ZDateTime ts>
```

### Field rules

| Field | Set at | Constraint |
|-------|--------|-----------|
| `reqId` | enqueue | node_id (node-keyed) or generated id `txt:<$Increment>` (free-text) |
| `status` | enqueue=PENDING; process=DONE/ERROR | one of PENDING/DONE/ERROR (uppercase canonical) |
| `text` | enqueue | non-empty for free-text entries; for node-keyed, may be filled from node display text at enqueue or process time |
| `node_id` | enqueue (node-keyed only) | empty string for free-text entries |
| `result` | process (success) | comma-joined floats; full embedding dimension; "" until DONE |
| `error` | process (failure) | human-readable message; "" unless ERROR |
| `queued_at` | enqueue | timestamp string |

### Identity / dedup (FR-014, Clarify Q2)

- **Node-keyed enqueue**: `reqId = node_id`. Re-enqueue overwrites the same subtree
  (last-writer-wins, one entry per node).
- **Free-text enqueue**: `reqId = "txt:" _ $Increment(^EmbedQueue("$seq"))` — a fresh id
  every time; never deduplicated.

### Lifecycle / state transitions (FR-003)

```text
            enqueue
              │
              ▼
          ┌────────┐   process (embed ok)    ┌──────┐   clear_done   (removed)
          │PENDING │ ──────────────────────▶ │ DONE │ ─────────────▶
          └────────┘                         └──────┘
              │  process (embed fails)
              ▼
          ┌────────┐
          │ ERROR  │   (persists; carries `error` message; not cleared by clear_done)
          └────────┘
```

- PENDING → DONE: embedding computed, `result` written; for node-keyed entries the
  vector is also written to `kg_NodeEmbeddings`.
- PENDING → ERROR: per-entry embedding failure; `error` set; other batch entries
  unaffected (FR-007).
- DONE → removed: only via `ClearDone` (FR-009, FR-016). PENDING and ERROR entries are
  left intact by `ClearDone`.
- No auto-expiry (FR-016, Clarify Q3).

### Counts

- **Pending count** (FR-008): number of entries with `status = PENDING`. ERROR and DONE
  are not counted as pending.

### Concurrency (FR-015, Clarify Q1)

Single-processor. `ClaimPendingBatch` is a plain ordered scan returning the first N
PENDING entries; no PROCESSING state, no lock. Concurrent processors are unsupported.

## Related existing schema (unchanged)

- `Graph_KG.kg_NodeEmbeddings (id, emb)` — node embeddings landed here for node-keyed
  entries so the existing vector search finds them (FR-013).
