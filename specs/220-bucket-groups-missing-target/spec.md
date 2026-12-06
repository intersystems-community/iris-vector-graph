# Spec 220 — get_bucket_groups Missing Target Field

**Feature Branch**: `220-bucket-groups-missing-target`
**Created**: 2026-09-10
**Status**: Draft
**Priority**: P2 — workaround exists (get_bucket_group_targets + per-target aggregation)
**Type**: Bug / Doc gap

---

## Problem Statement

`get_bucket_groups(predicate="SEGMENT_BASELINE")` returns per-(source, predicate)
aggregates with no `target` field:

```python
# Current output
[{"source": "acme|prod", "predicate": "SEGMENT_BASELINE",
  "count": 3, "sum": 2.7, "avg": 0.9, "min": 0.8, "max": 1.0}]
```

When multiple targets share the same (source, predicate) pair — e.g., three different
metric segments `seg-latency`, `seg-error-rate`, `seg-saturation` — the aggregated
`sum`/`avg`/`min`/`max` values are meaningless and cannot be disaggregated per target.

**Source evidence:**

`TemporalIndex.cls` `GetBucketGroups` (line ~573): iterates
`^KG("tagg", bucket, source, predicate, ...)` — this global has no target subscript.
The `^KG("tagg")` global is keyed `(bucket, source, predicate, metric)` not
`(bucket, source, predicate, target, metric)`.

`get_bucket_groups()` docstring (`temporal.py:261`) lists return keys as `source,
predicate, count, sum, avg, min, max` — no mention of target.

**Root cause**: `^KG("tagg")` aggregates are written per-(source, predicate) in
`InsertEdge` (`:61–70`), not per-(source, predicate, target). Target information is
lost at write time.

**Workaround**: Use `get_bucket_group_targets(source, predicate, ts_start, ts_end)`
to get distinct targets, then call `get_edges_in_window()` per target and aggregate
in Python. This exists (`temporal.py:295`) but is undocumented relative to the
bucket-groups API.

---

## User Scenarios & Testing

### US-1 — Per-target bucket statistics (enhancement)

```python
groups = engine.get_bucket_groups("METRIC", ts_start, ts_end)
for g in groups:
    assert "target" in g  # currently absent
    print(g["source"], g["target"], g["avg"])
```

**Acceptance criteria (Option A — add target dimension)**:
1. `^KG("tagg")` stores aggregates per `(bucket, source, predicate, target)`.
2. `InsertEdge` increments `^KG("tagg", bucket, source, predicate, target, metric)`.
3. `GetBucketGroups` returns `target` field in each result row.
4. `get_bucket_groups()` return dict includes `target` key.
5. Breaking change: existing callers using bucket groups must handle new `target` key.

### US-2 — Document limitation + workaround (Option B — doc-only)

**Acceptance criteria (Option B)**:
1. `get_bucket_groups()` docstring states: "Aggregates are per (source, predicate)
   only — target is not available. When per-target statistics are needed, use
   `get_bucket_group_targets()` + `get_edges_in_window()` and aggregate in Python."
2. `docs/USER_GUIDE.md` §Temporal Graph documents the workaround pattern.

---

## Functional Requirements

| ID      | Requirement |
| ------- | ----------- |
| FR-001  | **Option A**: `^KG("tagg")` global layout change to include `target` subscript — breaking change requiring `rebuild_kg()`. |
| FR-002  | **Option A**: `InsertEdge` and `BulkInsert` write aggregates to `^KG("tagg", bucket, source, predicate, target, metric)`. |
| FR-003  | **Option A**: `GetBucketGroups` includes `target` in JSON output. |
| FR-004  | **Option B**: `get_bucket_groups()` and `get_bucket_group_targets()` docstrings updated. |
| FR-005  | **Option B**: USER_GUIDE §Temporal Graph shows workaround. |
| FR-006  | Either option: unit test asserting either the new `target` key (A) or the docstring content (B). |

---

## Implementation Notes

**Option A** is a breaking schema change. `^KG("tagg")` must be rebuilt after any
deployment. `Purge()` and `PurgeBucketRange()` must be updated to match the new key
shape. High effort; recommend Option B for the immediate release and schedule Option A
as a separate major-version migration spec.

**Option B** — two docstring edits + USER_GUIDE section. Safe and unblocking.

---

## Success Criteria

- Option A: integration test — per-target aggregates distinguishable after write.
- Option B: docstring present; USER_GUIDE workaround example correct.
- Recommendation: ship Option B in 2.18.x; schedule Option A for 2.19.0 with migration.
