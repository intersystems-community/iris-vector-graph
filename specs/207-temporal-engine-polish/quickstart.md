# Quickstart: IVG Temporal Engine Polish (207)

## A13 — Correct re-scrape with mode="update"

```python
# Insert original edge
engine.create_edge_temporal("node_a", "BILLED_AT", "node_b",
    timestamp=1_700_000_000, attrs={"amount": 10})

# Re-scrape: old upsert=True silently skipped; upsert=False left stale attrs.
# Now: mode="update" overwrites timestamp + attrs completely.
engine.create_edge_temporal("node_a", "BILLED_AT", "node_b",
    timestamp=1_700_000_001, mode="update", attrs={"amount": 20})
# Result: attrs == {"amount": 20}, ts == 1_700_000_001 — no stale fields.

# Backward compat: old boolean calls unchanged
engine.create_edge_temporal("node_a", "BILLED_AT", "node_b",
    timestamp=1_700_000_002, upsert=True)   # same as mode="skip"
engine.create_edge_temporal("node_a", "BILLED_AT", "node_b",
    timestamp=1_700_000_003, upsert=False)  # same as mode="insert"
```

## A11 — bulk_delete_nodes with failure visibility

```python
from iris_vector_graph._engine.nodes_edges import DeleteResult

result = engine.bulk_delete_nodes(node_ids)

# New: result is a DeleteResult namedtuple
print(f"deleted={result.deleted}, failed={result.failed}")

# Backward compat: int(result) == result.deleted
if result > 0:
    print("some nodes deleted")

# Automatic chunking — no SQLCODE -202 for long IDs:
long_id_nodes = [f"very_long_node_id_{i}_{'x' * 50}" for i in range(1000)]
result = engine.bulk_delete_nodes(long_id_nodes)  # no error
```

## A10 — BulkDeleteAdjacency

```python
import json

# After SQL-side bulk_delete_nodes, clean up ^KG adjacency too:
node_ids = ["node_a", "node_b", "node_c"]
n = engine.bulk_delete_adjacency(node_ids)
print(f"Removed {n} nodes from adjacency index")

# BFS from surviving nodes no longer visits deleted nodes:
result = engine.execute_cypher(
    "MATCH (n)-[:REL*1..2]->(m) WHERE n.id=$src RETURN m.id",
    {"src": "node_d"}
)
# node_a, node_b, node_c will not appear in results
```

## A8.1/A8.2 — ms-mode and GetVelocity fix

```python
import time

# A8.1: ms-mode is now a supported public API (no subclassing needed)
# Use TemporalIndexMS directly or pass temporal_class to the engine:
engine.create_edge_temporal_ms("node_a", "METRIC", "node_b",
    timestamp=int(time.time() * 1000))  # ms epoch

# A8.2: GetVelocity/FindBursts now accept now_ts for ms mode
now_ms = int(time.time() * 1000)
velocity = engine.get_edge_velocity_ms("node_a", window_ms=300_000, now_ts=now_ms)
print(f"edges in last 5 minutes: {velocity}")
```
