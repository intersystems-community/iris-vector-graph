# Implementation Plan — Spec 224: Temporal Ops in Changeset

## Clarification status

No [NEEDS CLARIFICATION] markers. Terminology consistent with CONTEXT.md. ADR-0002
compliance is explicit in FR-005. Spec ready for implementation.

## Prerequisite

Spec-223 must be deployed. `TemporalIndex.InsertEdge(pGraphId, source, ...)` must
accept `pGraphId As %String = ""` as first parameter.

## Tech stack

- **Python**: `iris_vector_graph/ledger/changeset.py` (new method + op dict)
- **ObjectScript**: `iris_src/src/Graph/KG/LedgerApply.cls` (new OpCreateTemporalEdge
  handler + dispatch entry)
- **Tests**: `tests/unit/test_224_temporal_changeset_unit.py`,
  `tests/integration/test_224_temporal_changeset_e2e.py` (live container)

## Architecture decisions (from grilling)

- Op dict: nested `tuple` (same as `create_rel`):
  `{"op": "create_temporal_edge", "tuple": {"s":..,"p":..,"o":..,"graph":..}, "ts":..,"weight":..,"attrs":..,"mode":..}`
- Default `mode="update"` (idempotent last-write-wins)
- `LedgerApply.OpCreateTemporalEdge` calls `##class(Graph.KG.TemporalIndex).InsertEdge(graphId, ts, s, p, o, w, attrsJSON, mode)` — seam respected, ADR-0002 compliant
- Temporal ops appear in revision diff record with `entity_kind="temporal_edge"`
- `engine.ledger.commit()` and `CommitResult` interfaces unchanged
- LedgerApply dispatch: add `ElseIf tKind = "create_temporal_edge"` entry to the existing If/ElseIf chain (lines 25-37)

## Research findings

LedgerApply dispatch chain is a flat If/ElseIf on `tKind` (lines 25-37 of
LedgerApply.cls). Adding `ElseIf tKind = "create_temporal_edge"` dispatches to a new
`OpCreateTemporalEdge` classmethod.

`Changeset.create_rel` (changeset.py) uses `_add({"op": "create_rel", "tuple": {...},
"quals": {...}})`. The temporal op follows the same pattern with `"ts"`, `"weight"`,
`"attrs"`, `"mode"` fields added.

## Phases

### Phase 1 — Python Changeset (unit gate)

Add `create_temporal_edge` method to `Changeset`. Unit tests verify the op dict shape
and that the method appends to `self.ops`. No container needed.

**Phase gate**: `pytest tests/unit/test_224_temporal_changeset_unit.py -v` — all pass.

### Phase 2 — ObjectScript LedgerApply (E2E gate)

Add `OpCreateTemporalEdge` handler to `LedgerApply.cls`. Add dispatch entry. Deploy
and compile. The handler unpacks the op dict, normalizes graphId, calls InsertEdge
inside the existing TSTART/TCOMMIT block (which is already owned by Ledger.Commit).

**E2E gate**: One Changeset with create_node + create_temporal_edge commits atomically.
Both visible. One revision. Diff includes temporal entry.

### Phase 3 — Docs

Update USER_GUIDE §Revision Ledger with `create_temporal_edge` usage example.
