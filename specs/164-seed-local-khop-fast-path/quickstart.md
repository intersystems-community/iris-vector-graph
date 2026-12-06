# Quickstart: Seed-Local K-Hop Fast Path (Spec 164)

**Audience**: IVG users running 1-hop or 2-hop graph traversals via `engine.khop()` on the live `ivg-iris` (or `iris_vector_graph`) container.

**Prerequisites**:
- IVG ≥ 1.99.1 (to be released — `pip install --upgrade iris-vector-graph` after spec 164 lands)
- IRIS test container running: `scripts/test-container.sh up`
- A graph loaded with edges (`engine.bulk_ingest_edges(...)`)
- `^NKG` index built once: `engine.rebuild_nkg()` — required for the fast path; if absent, code falls back to `^KG` walk and emits a `RuntimeWarning` once per Python process

---

## 1. The fast path: 1-hop seed-local traversal

```python
import iris.dbapi as dbapi
from iris_vector_graph.engine import IRISGraphEngine

conn = dbapi.connect(hostname="localhost", port=1972,
                     namespace="USER", username="_SYSTEM", password="SYS")
engine = IRISGraphEngine(conn)

result = engine.khop(seed="alice", hops=1, max_nodes=100)
# {
#   "path": "seedlocal",
#   "rows": [
#     {"node_id": "bob",   "hops": 1},
#     {"node_id": "carol", "hops": 1},
#     ...
#   ]
# }

print(f"Path used: {result['path']}")
for row in result["rows"]:
    print(f"  {row['node_id']:30s} hops={row['hops']}")
```

**Expected latency** on a 50K-node fixture: **≤ 150µs median** (NFR-164-001).

---

## 2. 2-hop traversal with predicate filter

```python
# All nodes reachable from `alice` via MENTIONED_IN within 2 hops
result = engine.khop(
    seed="alice",
    hops=2,
    predicate="MENTIONED_IN",
    max_nodes=200,
)

hop1_nodes = [r["node_id"] for r in result["rows"] if r["hops"] == 1]
hop2_nodes = [r["node_id"] for r in result["rows"] if r["hops"] == 2]
print(f"1-hop: {len(hop1_nodes)} neighbors")
print(f"2-hop: {len(hop2_nodes)} neighbors")
```

**Expected latency**: ≤ 300µs median (NFR-164-002).

**Ordering**: rows are hops-ascending, then `^NKG` subscript order within each hop (per Q1 clarification).

---

## 3. Direct API (bypass routing) for benchmarking

```python
# Force the seedlocal path even if routing would have chosen Rust
result = engine.khop_seedlocal(
    seed="alice",
    hops=1,
    predicate="",        # all predicates, dedup-per-node
    max_results=0,       # unlimited (matches spec 163 top_k=0 convention)
)

# result["path"] == "seedlocal" (always, since you called the direct API)
```

---

## 4. Tuning the routing boundary

The spec defaults to `IVG_KHOP_SEEDLOCAL_MAX_HOPS=2` — `engine.khop()` routes
to the seed-local path for `hops <= 2` and to Rust `KHopNeighbors` for `hops >= 3`.

To override (rarely needed):

```bash
# Allow 3-hop seed-local on dense graphs:
export IVG_KHOP_SEEDLOCAL_MAX_HOPS=3

# Or in Python (per-engine override; useful for tests):
engine._khop_seedlocal_max_hops = 3
```

---

## 5. When `^NKG` is missing — graceful fallback

If you query before calling `engine.rebuild_nkg()`, the fast path detects the
missing index and falls back to walking `^KG` directly. **Functionally identical
result**, slightly slower, and you'll see one `RuntimeWarning` in stderr per
Python process:

```python
import warnings

with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    result = engine.khop("alice", hops=1)

# result["path"] == "kg_fallback"
# caught[0].message contains "^NKG missing for seed; using ^KG walk fallback"

# Build the index to switch to the fast path:
engine.rebuild_nkg()
result = engine.khop("alice", hops=1)
# result["path"] == "seedlocal"
```

The warning fires **exactly once per Python process** (FR-164-008 / Q3 clarification).
For tests that need to verify the warning fires repeatedly:

```python
from iris_vector_graph.stores._khop_state import reset_khop_warnings
reset_khop_warnings()
```

---

## 6. Cypher path (xfail-marked pending Bug S)

The Cypher procedure exists but currently fails via the SQL function path due
to **Bug S** (same blocker as spec 162's `ivg.degreeCentrality` and spec 163's
`ivg.leiden`). When Bug S is upstream-fixed, this works:

```cypher
CALL ivg.khopSeedLocal({seed: 'alice', hops: 1, maxResults: 10})
YIELD node, hops
RETURN node, hops
ORDER BY hops ASC;
```

Until then, use the Python API (`engine.khop()` / `engine.khop_seedlocal()`)
which bypasses the Bug S code path entirely.

---

## 7. Validation: did this spec actually deliver the speedup?

Run the perf regression test to confirm the NFR-164-001 / NFR-164-002 gates:

```bash
pytest tests/perf/test_khop_seedlocal_perf.py -v -s
```

Expected output:

```
test_khop_seedlocal_1hop  PASSED  (median 92µs, gate ≤150µs) ✓
test_khop_seedlocal_2hop  PASSED  (median 187µs, gate ≤300µs) ✓
```

Compare to the pre-spec baseline (Rust `KHopNeighbors`):

```
test_khop_rust_baseline   PASSED  (median 179µs)
```

Speedup: **179µs → 92µs = 1.95× faster** for the headline 1-hop case.
