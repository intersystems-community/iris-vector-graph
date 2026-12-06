# Plan — Spec 219: Temporal Edge Attrs in QueryWindow (Option B)

## Stack
- Python docstring: `temporal.py` `get_edges_in_window()`
- USER_GUIDE §Temporal Graph

## Decision: Option B (doc-only) for 2.18.x
Option A (ObjectScript change) deferred — O(N) edgeprop lookups per window edge
needs profiling first. Ship Option B now.

## Phases
### Phase 1 — Docstring update + USER_GUIDE (unit test: verify docstring content)
