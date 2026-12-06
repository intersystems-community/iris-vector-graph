# Research: IVG Temporal Engine Gaps (Spec 205)

## A1 — PurgeRawBefore tsStart parameter

**Decision**: Add `tsStart As %Integer = 0` as second param to
`PurgeRawBefore`. Loop condition becomes `ts >= tsStart && ts < tsEnd`.
Return type changes from plain `%Integer` to `%String` encoding
`"{deleted}:{skipped}"`. Python wrapper splits on `:` and returns
`PurgeResult(deleted=int, skipped=int)` namedtuple.

**Rationale**: `tsStart=0` means all edges with `ts >= 0` qualify — byte-
identical to the v2.8.0 single-arg call since no real edge has ts < 0.
The two-value return costs one `$Piece` split in the Python wrapper; the
ObjectScript return type stays `%String` (no signature complexity).

**Alternatives considered**:

- Return a `%DynamicObject` — rejected: heavier serialization for a 2-field
  result; `%String` split is simpler and avoids JSON alloc per call.
- Add a separate `PurgeRawWindow(tsStart, tsEnd)` method — rejected: splits
  maintenance surface and forces callers to update call sites.

**Bucket guard for PurgeRawBefore (A4 intersection)**:
`PurgeRawBefore` does NOT kill `^KG("tagg")` at all — it only removes raw
edges (`^KG("tout"/"tin"/"edgeprop")`). Confirmed in current implementation
(line 308-336 of `TemporalIndex.cls`). No bucket guard needed in
`PurgeRawBefore`; A4 only applies to `PurgeBefore`.

---

## A2 — suppressReverseIndex in BulkInsert

**Decision**: Per-item `"sri"` key (integer `1` = suppress). No method-level
parameter on `BulkInsert` signature. Check `+item.%Get("sri")` inside the
loop; when truthy, skip `^KG("tin")` write for that item only.

**Rationale**: Per-item granularity matches the spec requirement. Adding a
method-level parameter would force all items to share the same suppression
state, breaking mixed-batch callers. Existing callers with no `"sri"` key get
`+item.%Get("sri") = 0` (ObjectScript `+""` = 0) — byte-identical behavior.

**Note**: Current code already has `Set suppR = +item.%Get("suppress_reverse")`
on line 66 of `TemporalIndex.cls`. Spec 205 standardizes on `"sri"` (same key
used by `InsertEdge`'s Python path). The existing `suppress_reverse` key
handling in `BulkInsert` is already partial — A2 just confirms and documents
it, and aligns Python `bulk_create_edges_temporal` to pass `"sri"` per-item
when `suppress_reverse_index=True`.

**Action**: Confirm BulkInsert reads `"sri"` (not `"suppress_reverse"`).
Update if needed. Update Python `bulk_write_temporal_edges` store method to
pass `"sri":1` in each item dict when `suppress_reverse_index=True`.

---

## A3 — _in_bulk_load flag

**Decision**: Add `_in_bulk_load: bool = False` attribute to
`IRISGraphEngine`. Set to `True` on `bulk_load_session` entry, `False` on
exit (in `finally`). In `bulk_create_edges` and `bulk_create_nodes`: if
`self._in_bulk_load` and `auto_sync=True`, downgrade to no-op +
`logging.debug("auto_sync suppressed inside bulk_load_session")`.

**Rationale**: Not thread-safe (single-engine, single-thread assumption per
spec assumption A3). The `_BulkLoadSession.add_edges` already forces
`auto_sync=False` for edges via `_BulkLoadSession.add_edges → bulk_ingest_edges(auto_sync=False)`.
The gap is that callers who call `engine.bulk_create_edges(batch)` directly
(not via session.add_edges) inside a `bulk_load_session` context do not get
suppression. The flag closes that gap.

**Session exit sync**: Session already calls `sync()` at teardown (line 80+
of nodes_edges.py). The `_in_bulk_load` flag is cleared before the teardown
sync so the teardown sync is not suppressed.

**Alternatives considered**:

- `RuntimeWarning` instead of no-op: overly disruptive; callers using natural
  `auto_sync=True` default will hit warnings on every batch. Debug log is
  quieter and still diagnosable.
- Thread-local flag: out of scope per spec.

---

## A4 — PurgeBefore bucket-boundary bug

**Decision**: Already fixed in v2.8.0 (`maxSafeBucket = (tsEnd \ tBucketDiv) - 1`
guard on line 271 of `TemporalIndex.cls`). Spec 205 confirms the fix is
present and adds regression tests to guard it.

**Action**: Write unit test and E2E test confirming mid-bucket `PurgeBefore`
leaves `^KG("tagg")` for the containing bucket intact. No code change needed
unless tests reveal the guard is absent or wrong.

**Confirmed**: Reading lines 270-301 — `maxSafeBucket` guard is in place.
Tests are the deliverable for A4.

---

## A5 — InternLabelSet retention and type contract

**Decision**: Documentation-only update to `TemporalIndex.cls` method
comments and Python docstrings. No code change.

- ObjectScript: add class-level XML comment above `InternLabelSet` and
  `PurgeRawBefore` stating `^KG("labelset")` is append-only and not touched
  by any purge.
- Python: update `intern_label_set` and `resolve_label_set` docstrings.
- Type fidelity is already correct: `InternLabelSet` uses `%GetTypeOf` to
  emit numbers, booleans, nulls as native JSON types (confirmed lines
  366-375 of `TemporalIndex.cls`).

**Action**: Add docstring/comment updates. Add E2E test verifying `{"port":1972}`
resolves as integer and that purge leaves labelset intact (already in spec 204
e2e test `test_purge_raw_before_does_not_touch_labelset` — spec 205 adds
the type-fidelity assertion).

---

## A6 — GetDistinctCount / QueryWindow source="" all-sources

**Decision**: `source=""` in `GetDistinctCount` iterates all
`(source, predicate)` pairs in the time window and merges HLL registers
element-wise. `QueryWindow` already handles `source=""` correctly (line 157:
`If source '= "" { If s '= source { Continue } }` — when source is "" the
condition is never entered, so all sources pass). Confirm and document.

**GetDistinctCount all-sources implementation**:
Current code at line 122: `For b = startBucket:1:endBucket` then
`$Get(^KG("tagg", b, source, predicate, "hll"))` — this requires a non-empty
source. For `source=""`, change to an inner `$Order` loop over all sources in
each bucket.

**HLL merge approach**: Same element-wise max of 16 registers already used in
the per-source path. Extend to outer loop: for each bucket, for each source
key, for each predicate key matching `predicate` filter, merge HLL registers
into `merged`. Same ~26% error rate.

**Alternatives considered**:

- New `GetDistinctCountAllSources(predicate, tsStart, tsEnd)` method — rejected:
  two methods for the same concept; `source=""` convention already set by
  `QueryWindowSources`.

---

## A7 — suppressReverseIndex QueryWindowInbound docstring

**Decision**: Add XML doc comment to `QueryWindowInbound` in ObjectScript and
update `get_edges_in_window(direction="in")` Python docstring. No code change.

**Text**: "Edges written with `suppressReverseIndex=1` (or `"sri":1` in batch
JSON) are not visible via this method. This is intentional: those edges write
only to `^KG("tout")` and have no `^KG("tin")` entry."

---

## Implementation Order (risk-first)

1. **A4** — confirm bucket guard tests pass (no code change, tests only)
2. **A1** — `PurgeRawBefore` tsStart + two-value return (ObjectScript + Python)
3. **A2** — BulkInsert `"sri"` key confirmation + Python bridge fix
4. **A3** — `_in_bulk_load` flag (Python only)
5. **A5** — docstrings/comments (ObjectScript + Python)
6. **A6** — `GetDistinctCount` source="" + `QueryWindow` confirm (ObjectScript + Python)
7. **A7** — docstrings (ObjectScript + Python)
