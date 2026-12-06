<!-- markdownlint-disable MD013 MD060 -->

# Spec 221 — upsert=True Must Update Weight on Existing Edge

**Feature Branch**: `221-upsert-weight-update`
**Created**: 2026-09-10
**Status**: US-1, US-2, US-3 implemented (US-3 2026-09-16); Phase 3 docs outstanding
**Priority**: P1 — silent data loss; workaround requires timestamp offset hacks
**Type**: Bug

---

## Problem Statement

`create_edge_temporal(source, predicate, target, timestamp=T, weight=W2, upsert=True)`
silently retains the old weight `W1` when an edge `(source, predicate, target, T)`
already exists. The write returns success, but the weight is never updated.

**Source evidence — `TemporalIndex.cls:54–55`**:

```objectscript
If mode = "" { Set mode = $Select(upsert: "skip", 1: "insert") }
If mode = "skip" && $Data(^KG("tout", timestamp, source, predicate, target)) { Return 1 }
```

`upsert=True` maps to `mode="skip"` and returns immediately when the key exists.
There is a `mode="update"` path (`:56–58`) that kills the stale edgeprop subtree, but
it is never reached when `upsert=True` is used through the Python API.

**Python caller path** — `temporal.py:40`:

```python
upsert: bool = False
...
result = self._store.write_temporal_edge(..., upsert=upsert, ...)
```

`write_temporal_edge()` passes `upsert` as the `upsert` parameter; the ObjectScript
side maps `upsert=True` → `mode="skip"` → silent no-op.

**Caller impact**: Any caller that re-ingests a metric sample at the same timestamp
(e.g., idempotent re-processing of OTLP batches) expects the latest value to win.
Current behavior silently keeps the first ingested value. Workaround: add +1ms offset
to the timestamp to force a new key, which leaves the old edge as a phantom.

---

## User Scenarios & Testing

### US-1 — Upsert updates weight

```python
engine.create_edge_temporal("s", "METRIC", "t", timestamp=1000, weight=0.5, upsert=True)
engine.create_edge_temporal("s", "METRIC", "t", timestamp=1000, weight=0.9, upsert=True)
edges = engine.get_edges_in_window("s", "METRIC", 0, 9999)
assert edges[0]["w"] == 0.9  # currently returns 0.5
```

**Acceptance criteria**:

1. When `upsert=True` and the edge `(source, predicate, target, timestamp)` exists,
   `^KG("tout")` and `^KG("tin")` are updated with the new weight.
2. Edge attrs (`^KG("edgeprop")`) are replaced with the new `attrs` value.
3. Bucket aggregates (`^KG("tagg")`) are updated: old weight subtracted, new added.
   (Alternatively: mark aggregate as stale; document behavior.)
4. `upsert=False` (default) continues to INSERT and fail/duplicate on collision.

### US-2 — mode="update" path reachable from Python

```python
engine.create_edge_temporal("s", "METRIC", "t", timestamp=1000, weight=0.5, mode="update")
engine.create_edge_temporal("s", "METRIC", "t", timestamp=1000, weight=0.9, mode="update")
edges = engine.get_edges_in_window("s", "METRIC", 0, 9999)
assert edges[0]["w"] == 0.9
```

**Acceptance criteria**:

1. `create_edge_temporal` and `IRISGraphStore.write_temporal_edge` expose `mode` parameter.
2. `mode="update"` writes the new weight even when the edge exists.

### US-3 — The batch path means the same thing as the single path (added 2026-09-16)

US-1 and US-2 landed on `InsertEdge` only. `BulkInsert` was never in scope, so the
same flag still means the opposite thing there — `TemporalIndex.cls:106`:

```objectscript
If upsert && $Data(^KG("tout", tGKey, ts, source, predicate, target)) { Continue }
```

`upsert=1` skips, which is exactly the pre-fix behaviour US-1 was filed against, and
`BulkInsert` has no `mode` parameter at all. `bulk_create_edges_temporal` accepts
`mode=` (`_engine/temporal.py:155`) and drops it on the floor: the parameter is in
the interface and reaches nothing.

```python
engine.bulk_create_edges_temporal(
    [{"s": "s", "p": "METRIC", "o": "t", "ts": 1000, "w": 0.9}], upsert=True)
# the edge at ts=1000 keeps w=0.5
```

**Acceptance criteria**:

1. `bulk_create_edges_temporal(upsert=True)` updates the weight of an existing
   `(s, p, o, ts)`, matching `create_edge_temporal(upsert=True)`.
2. Attrs are replaced, not merged: the stale `^KG("edgeprop")` subtree is killed
   first, as `InsertEdge` does.
3. `mode=` threads from `bulk_create_edges_temporal` through
   `bulk_write_temporal_edges` to `BulkInsert`, and an explicit `mode` overrides the
   legacy `upsert` boolean. `mode="skip"` restores the old skip behaviour for a
   caller that wants it.
4. `upsert=False` (default) behaviour unchanged.
5. Both entry points write the stores through one implementation, so the two cannot
   drift apart again.

---

## Functional Requirements

| ID      | Requirement |
| ------- | ----------- |
| FR-001  | Fix `TemporalIndex.InsertEdge`: when `upsert=True` and edge exists, behavior is `mode="update"` (overwrite weight+attrs), not `mode="skip"` (discard). |
| FR-002  | `TemporalIndex.cls:54`: change `$Select(upsert: "skip", 1: "insert")` to `$Select(upsert: "update", 1: "insert")`. |
| FR-003  | The `mode="update"` block (`:56–58`) already kills stale edgeprop — verify it also overwrites `^KG("tout")` value (it does via falling through to line `:52`). |
| FR-004  | Bucket aggregate update: when overwriting a weight, the old value must be subtracted from sum/count and new value added. Current `mode="update"` does NOT do this — document as known limitation or implement. |
| FR-005  | Unit test: `InsertEdge(upsert=True)` twice with different weights → second weight in `^KG("tout")`. |
| FR-006  | Integration test: `create_edge_temporal(upsert=True)` twice → `get_edges_in_window` returns second weight. |
| FR-007  | Backward compat: `upsert=False` (default) behavior unchanged. |
| FR-008  | `TemporalIndex.BulkInsert` resolves the effective mode the same way `InsertEdge` does: explicit `mode` wins, else `$Select(upsert: "update", 1: "insert")`. |
| FR-009  | `BulkInsert` gains `mode As %String = ""`; `bulk_write_temporal_edges` and `bulk_create_edges_temporal` pass `mode` through, including the per-edge fallback path. |
| FR-010  | One private `WriteStores()` writes the five temporal globals plus the adjacency shadow; `InsertEdge` and `BulkInsert` both call it. The duplicated bodies are what let FR-001 fix one path and leave the other. It returns 1 when the edge was written and 0 when `mode="skip"` found one already there, which is how `BulkInsert` counts. |
| FR-011  | The FR-004 aggregate caveat applies to the batch path identically: an updated weight does not adjust `^KG("tagg")`. Same known limitation, one place, documented once. |
| FR-012  | The per-edge fallback in `bulk_write_temporal_edges` passes `graph` as well as `mode`. It called `write_temporal_edge` positionally and stopped short of both, so a failed `BulkInsert` rewrote a named-graph batch into the default graph, insert-only, and reported every edge as written. |

---

## Implementation Notes

**Core fix** — `TemporalIndex.cls:54`, one character change:

```objectscript
// Before:
If mode = "" { Set mode = $Select(upsert: "skip", 1: "insert") }
// After:
If mode = "" { Set mode = $Select(upsert: "update", 1: "insert") }
```

**Bucket aggregate caveat**: The `mode="update"` path kills `^KG("edgeprop")` and
overwrites `^KG("tout")`, but does NOT adjust `^KG("tagg")` bucket aggregates. The
aggregate `count`/`sum`/`min`/`max` remain based on the original weight. For FR-004:
simplest fix is to document this; full fix requires reading old weight before kill,
computing delta, and updating each aggregate — significant ObjectScript change. Defer
to a follow-up spec if aggregate fidelity is required.

---

## Success Criteria

- `create_edge_temporal(upsert=True)` with a new weight: the new weight is returned
  by `get_edges_in_window()` — integration test passes.
- Default `upsert=False` behavior unchanged — no regression.
- Bucket aggregate caveat documented in docstring and USER_GUIDE.
