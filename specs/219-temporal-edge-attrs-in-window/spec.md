# Spec 219 — Temporal Edge Attrs in QueryWindow Results

**Feature Branch**: `219-temporal-edge-attrs-in-window`
**Created**: 2026-09-10
**Status**: Draft
**Priority**: P2 — workaround exists (get_edge_attrs per edge) but is expensive
**Type**: Doc gap + enhancement option

---

## Problem Statement

`get_edges_in_window()` returns dicts with keys `{s, p, o, ts, w}` (plus long-form
aliases). Edge attributes written via `create_edge_temporal(attrs={"latency_ms": "237"})`
are stored in `^KG("edgeprop", ts, source, predicate, target, key) = val` but are
**never returned** by `QueryWindow` or the Python wrapper.

**Source evidence:**

`TemporalIndex.cls:203` — QueryWindow builds JSON row as:
```objectscript
Set result = result _ "{""s"":...""w"":" _ ..jsonNum(w) _ "}"
```
No edgeprop fields. `^KG("edgeprop")` is a separate subtree populated on InsertEdge
(`:85–89`) but never read during QueryWindow.

`temporal.py:165–175` — `get_edges_in_window()` maps IVGResult rows; the result
columns are only those 5 fields.

**Caller impact**: Callers must call `get_edge_attrs(ts, source, predicate, target)` for
each edge to retrieve attrs — O(N) round-trips for a window of N edges. Discovered by
inspection; no documentation mentions this limitation.

**Available workaround**: `engine.get_edge_attrs(ts, s, p, o)` returns the attrs dict
for a single edge. For bulk use: iterate `get_edges_in_window()` and call
`get_edge_attrs` per edge.

---

## User Scenarios & Testing

### US-1 — Include attrs inline (preferred enhancement)

```python
engine.create_edge_temporal("svc-auth", "CALLS", "svc-db", timestamp=1000,
                             attrs={"latency_ms": "237", "status": "ok"})
edges = engine.get_edges_in_window("svc-auth", "CALLS", 0, 9999)
assert edges[0].get("attrs") == {"latency_ms": "237", "status": "ok"}
```

**Acceptance criteria (Option A — include attrs in QueryWindow)**:
1. QueryWindow JSON row includes `"attrs": {...}` when edgeprop subtree is non-empty.
2. Empty attrs omitted (`"attrs"` key absent) when no edgeprop for that edge.
3. `get_edges_in_window()` returns `attrs` key in each row dict.
4. No breaking change to existing callers that ignore the `attrs` key.

### US-2 — Document the limitation (Option B — doc-only)

```python
# Documented: attrs are not returned by get_edges_in_window; use get_edge_attrs
edge = edges[0]
attrs = engine.get_edge_attrs(edge["ts"], edge["s"], edge["p"], edge["o"])
```

**Acceptance criteria (Option B)**:
1. `get_edges_in_window()` docstring explicitly states attrs are not included.
2. `docs/USER_GUIDE.md` §Temporal Graph has a note: "to retrieve attrs, call
   `get_edge_attrs(ts, source, predicate, target)` per edge."
3. `get_edge_attrs()` docstring improved to be the clear API entry point.

---

## Functional Requirements

| ID      | Requirement |
| ------- | ----------- |
| FR-001  | Choose Option A (include attrs) or Option B (doc-only). Option A is preferred for dense callers; Option B is safe and unblocking immediately. |
| FR-002  | **Option A**: `TemporalIndex.QueryWindow` reads `^KG("edgeprop", ts, s, p, o)` and appends `"attrs":{...}` to each JSON row. Empty attrs → attrs omitted. |
| FR-003  | **Option A**: `get_edges_in_window()` returns `attrs` key in row dicts. |
| FR-004  | **Option B**: `get_edges_in_window()` docstring states: "Edge attributes (written via `attrs=`) are not included. Call `get_edge_attrs(ts, s, p, o)` per edge." |
| FR-005  | Either option: unit test for Option B (docstring content); integration test for Option A (attrs round-trip). |

---

## Implementation Notes

**Option A — ObjectScript change (TemporalIndex.cls ~line 203)**:

After fetching `w` in the For loop inside QueryWindow, read edgeprop and append:
```objectscript
Set attrJson = ""
Set ak = ""
For {
    Set ak = $Order(^KG("edgeprop", ts, s, p, o, ak), 1, av)
    Quit:ak=""
    Set attrJson = attrJson _ $Select(attrJson="":"", 1:",") _ """" _ ..jsonEsc(ak) _ """:""" _ ..jsonEsc(av) _ """"
}
Set row = ... _ $Select(attrJson="":"", 1: ",""attrs"":{" _ attrJson _ "}")
```

This adds a `^KG("edgeprop")` lookup per edge — acceptable for low-cardinality attr
sets; may be expensive for windows of 10K+ edges with many attrs. Consider making
`include_attrs: bool = False` a parameter to opt in.

**Option B** — docstring edits only, no ObjectScript change.

---

## Success Criteria

- Option A: `get_edges_in_window()` integration test passes — attrs round-trip verified.
- Option B: docstring and USER_GUIDE updated; no code change.
- Whichever option: callers no longer need to reverse-engineer the limitation.
