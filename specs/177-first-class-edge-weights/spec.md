# Feature Specification: First-Class Edge Weights

**Feature Branch**: `177-first-class-edge-weights`
**Created**: 2026-05-30
**Status**: Draft
**Related**: RUBRIC.md (Principle 3 — the #1 audit offender)

---

## Motivation

The README documents the **only** way to set an edge weight as:

```python
engine._iris_obj().classMethodValue("Graph.KG.EdgeScan", "WriteAdjacency",
                                    src, pred, tgt, "5.2")
```

This forces a *Python* user to reach through a private accessor (`_iris_obj`)
and name an *internal* ObjectScript class (`Graph.KG.EdgeScan`) for a
first-class graph operation. `create_edge` itself hardcodes weight `"1.0"`
(engine.py:3007). This is the worst Principle-3 leak in the audit.

Note: this is plumbing leakage, not an IRIS strength. `IVG.CypherEngine` stays
public; `Graph.KG.EdgeScan` does not belong in a Python example.

---

## Clarifications

### 2026-05-30 — weight on create_edge + dedicated setter
Add `weight: float = 1.0` to `create_edge` (threaded into the existing
`WriteAdjacency` call, replacing the hardcoded "1.0"), plus a dedicated
`engine.set_edge_weight(source, predicate, target, weight)` for updating an
existing edge's weight without re-inserting.

### 2026-05-30 — bulk parity
`bulk_create_edges` edge dicts accept an optional `weight` key.

---

## Requirements

- **FR-177-001** `create_edge(source_id, predicate, target_id, weight=1.0, qualifiers=None, graph=None)`.
- **FR-177-002** `engine.set_edge_weight(source, predicate, target, weight) -> bool`.
- **FR-177-003** `bulk_create_edges` honors `weight` per edge dict (default 1.0).
- **FR-177-004** README "Weighted Shortest Path" rewritten to use `create_edge(..., weight=)` — no `_iris_obj`/`WriteAdjacency` in user docs.
- **FR-177-005** `Graph.KG.EdgeScan` remains internal; weight set via it under the hood.

---

## Acceptance Criteria (rubric-gated)

- **P3**: a user sets edge weights with a documented Python verb; no internal class name in examples.
- e2e (live `ivg-iris`): `create_edge(a,CALLS,b,weight=5.2)`; weighted `shortest_path` reflects 5.2; `set_edge_weight` updates it; weight participates in the BFS/Dijkstra cost.
- Grep gate: zero occurrences of `WriteAdjacency` or `_iris_obj()` in README.md / docs/USER_GUIDE.md.
