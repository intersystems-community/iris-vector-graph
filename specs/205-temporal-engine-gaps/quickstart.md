# Quickstart: IVG Temporal Engine Gaps (Spec 205)

## Container

```bash
export IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972
scripts/enterprise-container.sh up
scripts/enterprise-container.sh tcp-deploy    # push ObjectScript to USER namespace
```

## Running tests

```bash
# Unit tests (no container needed)
pytest tests/unit/test_temporal_engine_gaps.py -v

# E2E tests (enterprise container required)
IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 \
  pytest tests/integration/test_temporal_engine_gaps_e2e.py -v
```

## A1 — Bounded purge

```python
from iris_vector_graph.engine import IRISGraphEngine

engine = IRISGraphEngine(conn)

# Mixed-unit graph: ms edges at ~1.8e12, sec edges at ~1.8e9
engine.create_edge_temporal("src", "METRIC_AT", "tgt", timestamp=1_600_000_000_000)  # ms
engine.create_edge_temporal("src", "CALLED_BY", "tgt", timestamp=1_600_000)          # sec

# Purge only the ms-range edges; sec-range edges survive
result = engine.purge_raw_before(
    ts_end=2_000_000_000_000,
    ts_start=100_000_000_000,   # floor at ~year 2001 in ms = ignores sec-range
)
print(result.deleted, result.skipped)
# deleted=1  (ms edge), skipped=1 (sec edge below ts_start)
```

## A2 — BulkInsert with suppressReverseIndex per item

```python
import json

edges = [
    {"s": "src1", "p": "METRIC_AT", "o": "tgt1", "ts": 1000, "w": 1.0, "sri": 1},
    {"s": "src2", "p": "CALLED_BY", "o": "tgt2", "ts": 2000, "w": 1.0},
]
# "sri":1 items → no ^KG("tin") write
engine._store._call_classmethod(
    "Graph.KG.TemporalIndex", "BulkInsert", json.dumps(edges)
)
```

## A3 — bulk_load_session auto_sync suppression

```python
with engine.bulk_load_session() as session:
    for batch in batches:
        # auto_sync=True (default) is suppressed inside the session.
        # BuildKG runs once at session exit, not per-batch.
        engine.bulk_create_edges(batch)  # no sync per batch
# One sync fires here at session exit.
```

## A6 — All-sources GetDistinctCount

```python
# Count distinct targets for PRECEDED_BY across ALL sources
count = engine.get_distinct_count(
    source="",           # empty = all sources
    predicate="PRECEDED_BY",
    ts_start=t0,
    ts_end=t1,
)
# Replaces: sum(engine.get_distinct_count(s, "PRECEDED_BY", t0, t1) for s in sources)
```

## Compile ObjectScript after changes

```bash
scripts/enterprise-container.sh tcp-deploy
# or using iris-agentic-dev MCP:
# iris_doc(mode="put", compile=True, file="iris_src/src/Graph/KG/TemporalIndex.cls")
```
