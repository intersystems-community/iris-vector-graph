# Quickstart: Enhanced Embedding Queue

Async, batched embedding for a graph — enqueue text, process in batches, search.

## The user-shaped flow (User Story 1)

```python
from iris_vector_graph.engine import IRISGraphEngine

# Engine with an embedder configured (or auto-init path). embedding_dimension matches
# your model (e.g. 384 for all-MiniLM-L6-v2).
engine = IRISGraphEngine(conn, embedding_dimension=384)

# 1. Bulk-load a graph (nodes created elsewhere) ...
#    then enqueue their text for embedding — returns immediately, does NOT block on the model.
n = engine.enqueue_for_embedding(node_ids=["gene:BRCA1", "gene:TP53", "drug:olaparib"])
assert n == 3

# 2. A worker processes the queue in batches — ONE model call per batch.
#    Call repeatedly (e.g. from a poller) until pending == 0.
while engine.embed_queue_pending() > 0:
    report = engine.process_embed_queue(batch_size=100)
    print(report)  # {"processed": 3, "errors": 0}

# 3. Embeddings have landed — semantic search now finds the nodes.
hits = engine.vector_search("tumor suppressor gene", k=5)
assert any(h["id"] == "gene:TP53" for h in hits)
```

## Free-text entries (not tied to an existing node)

```python
# Enqueue arbitrary text (always creates new entries — no dedup).
engine.enqueue_for_embedding(texts=["BRCA1 is a tumor suppressor", "olaparib is a PARP inhibitor"])
engine.process_embed_queue(batch_size=100)
# Results are stored inline on the queue entries.
```

## Operating the queue (User Story 2)

```python
engine.embed_queue_pending()   # how many PENDING entries remain
engine.clear_done()            # remove completed entries (PENDING/ERROR left intact)
```

## Failure isolation (User Story 3)

If one entry's text fails to embed, only that entry is marked ERROR (with a message);
the rest of the batch completes. ERROR entries are NOT counted as pending and are NOT
removed by `clear_done()` — inspect and re-enqueue them as needed.

## Notes

- **Single processor**: run one poller. Concurrent processors are unsupported in this
  release.
- **No bundled daemon**: ivg gives you the primitives; you run the loop (a simple
  `while pending: process` poller, or wire `start_background_embedding()` for an
  IRIS-side task).
- **Backward compatible**: existing `enqueue_for_embedding(node_ids=[...])` works
  exactly as before.
- **Live tests**: the E2E for this feature runs against `ivg-iris-enterprise`
  (port 31972) on multi-core machines: `IVG_TEST_CONTAINER=ivg-iris-enterprise
  IVG_PORT=31972 pytest tests/integration/test_embed_queue_e2e.py`.
