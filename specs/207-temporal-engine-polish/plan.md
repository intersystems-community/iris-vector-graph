# Implementation Plan: IVG Temporal Engine Polish

**Branch**: `207-temporal-engine-polish` | **Date**: 2026-09-01 | **Spec**: [spec.md](spec.md)

## Summary

Four targeted additions across three priority groups. A13: add `mode` param to
`InsertEdge` for correct re-scrape. A11: fix `bulk_delete_nodes` failure
visibility + dynamic chunking. A10: add `BulkDeleteAdjacency` to EdgeScan.
A8.1/A8.2: promote `TemporalIndexMS` to public + fix `GetVelocity`/`FindBursts`
`now_ts` parameter.

## Technical Context

**Language/Version**: Python 3.10+ (3.13 verified), ObjectScript (IRIS 2024.1+)
**Primary Dependencies**: `intersystems-irispython` (DBAPI + native), `pytest>=7.4`
**Storage**: `^KG` globals, `Graph_KG.*` SQL tables
**Testing**: `pytest` — unit (no container) + E2E against `ivg-iris-enterprise`
**Target Platform**: IRIS 2024.1+ / HealthShare enterprise NoPWS (2026.3.0AI)
**Constraints**: A13 additive; A11 changes return type (soft compat via `__int__`);
A10 additive; A8.1 documentation+label change only; A8.2 additive parameter

## Constitution Check

- [x] Named container `ivg-iris-enterprise` managed by `scripts/enterprise-container.sh`
- [x] E2E test phase covering all four items
- [x] `SKIP_IRIS_TESTS` defaults to `"false"` in new test files
- [x] IRIS ports resolved via env var, not hardcoded

## Project Structure

### Documentation (this feature)

```text
specs/207-temporal-engine-polish/
  spec.md
  plan.md          <- this file
  research.md
  data-model.md
  quickstart.md
  tasks.md
```

### Source files touched

```text
iris_src/src/Graph/KG/TemporalIndex.cls     A13: InsertEdge mode param
                                            A8.2: GetVelocity/FindBursts nowTs
iris_src/src/Graph/KG/TemporalIndexMS.cls   A8.1: remove "test only" restriction
iris_src/src/Graph/KG/EdgeScan.cls          A10: BulkDeleteAdjacency
iris_vector_graph/_engine/temporal.py       A13: create_edge_temporal mode
                                            A8.1: create_edge_temporal_ms
                                            A8.2: get_edge_velocity now_ts
iris_vector_graph/_engine/nodes_edges.py    A11: bulk_delete_nodes return + chunking
tests/unit/test_temporal_engine_polish.py   new unit test file
tests/integration/test_temporal_engine_polish_e2e.py  new E2E test file
CHANGELOG.md
```

---

## Phase 0: Research

All findings are in `research.md`. Key decisions:

### A13 — InsertEdge mode

`InsertEdge` current signature (line 12 of `TemporalIndex.cls`):

```objectscript
ClassMethod InsertEdge(source, predicate, target, timestamp, weight,
    attrsJSON, upsert As %Boolean = 0, suppressReverseIndex) As %Status
```

Add `mode As %String = ""` as the last parameter before (or after)
`suppressReverseIndex`. When `mode = ""`, use existing `upsert` boolean logic.
`mode = "skip"` → early return if `$Data(^KG("tout",...))`.
`mode = "update"` → always write tout + Kill edgeprop subtree + rewrite.
`mode = "insert"` → write tout unconditionally (same as upsert=0).

Python store: `write_temporal_edge()` in `iris_sql_store.py` passes `mode` as
arg 9 to `InsertEdge`.

### A11 — DeleteResult + dynamic chunking

```python
class DeleteResult(NamedTuple):
    deleted: int
    failed: int

    def __int__(self) -> int:
        return self.deleted

    def __bool__(self) -> bool:
        return self.deleted > 0
```

Dynamic batch size:

```python
_IRIS_MAX_STMT = 16_384  # conservative; actual ~32KB

def _batch_size_for(ids: list[str]) -> int:
    if not ids:
        return 200
    avg_len = sum(len(i) for i in ids[:20]) / min(20, len(ids))
    return max(10, int(_IRIS_MAX_STMT // (avg_len + 3)))
```

### A10 — BulkDeleteAdjacency

```objectscript
ClassMethod BulkDeleteAdjacency(nodeIdsJSON As %String) As %Integer
{
    Set arr = ##class(%DynamicArray).%FromJSON(nodeIdsJSON)
    Set count = 0
    Set iter = arr.%GetIterator()
    While iter.%GetNext(.idx, .nodeId) {
        If nodeId = "" { Continue }
        Kill ^KG("out", 0, nodeId)
        Kill ^KG("in",  0, nodeId)
        Kill ^KG("deg", nodeId)
        Set count = count + 1
    }
    Quit count
}
```

Python wrapper `bulk_delete_adjacency(node_ids)` on `NodesEdgesMixin`.

### A8.1 — TemporalIndexMS promotion

Remove the "test only / never call from production" doc comment from
`TemporalIndexMS.cls`. No code change needed — the class already works.

### A8.2 — GetVelocity/FindBursts now_ts

```objectscript
ClassMethod GetVelocity(nodeId As %String, windowSec As %Integer = 300,
    nowTs As %Integer = 0) As %Integer
{
    Set now = $Select(nowTs > 0: nowTs,
        1: ##class(%SYSTEM.SQL).DATEDIFF("ss","1970-01-01 00:00:00",
                                          $ZDateTime($ZTimeStamp,3,1)))
    Set tBucketDiv = $Select(..#TSUNIT="ms": ..#BUCKETMS, 1: ..#BUCKET)
    ...
```

Same pattern for `FindBursts`.

---

## Phase 1: Design & Contracts

### data-model.md

No schema changes. See `data-model.md` for global touch points.

### contracts

No HTTP/SQL contract changes. New Python methods:

- `engine.create_edge_temporal(..., mode="")` — extends existing
- `engine.bulk_delete_nodes(ids) -> DeleteResult` — return type change
- `engine.bulk_delete_adjacency(ids) -> int` — new
- `engine.create_edge_temporal_ms(...)` — new (delegates to TemporalIndexMS)
- `engine.get_edge_velocity(node, window, now_ts=0)` — extends existing

---

## Implementation Strategy

### Phase ordering

1. **A11** first — changes to `bulk_delete_nodes`, fully Python, independent.
2. **A13** second — `InsertEdge` mode param, ObjectScript + Python wrapper.
3. **A10** third — `BulkDeleteAdjacency`, new ObjectScript + Python wrapper.
4. **A8.2** fourth — `GetVelocity`/`FindBursts` `nowTs`, ObjectScript only.
5. **A8.1** last — `TemporalIndexMS` promotion, doc-only change.

### Test strategy

**Unit (no container)**:

- A11: mock cursor; assert `DeleteResult` returned; inject exception on batch 2
  and assert `failed > 0`; assert no SQLCODE -202 for long IDs via chunk calc.
- A13: mock `classMethodVoid`; assert `mode` arg passed correctly.
- A10: mock `classMethodValue`; assert wrapper passes JSON array.
- A8.2: mock `classMethodValue`; assert `now_ts` forwarded.

**E2E (ivg-iris-enterprise)**:

- A11: insert nodes, call `bulk_delete_nodes`, verify `DeleteResult`.
- A13: insert edge, re-insert with `mode="update"`, verify attrs overwritten.
- A10: build adjacency, call `bulk_delete_adjacency`, verify no stale entries.
- A8.2: insert ms-precision edges, call `get_edge_velocity` with `now_ts`,
  verify non-zero count.
