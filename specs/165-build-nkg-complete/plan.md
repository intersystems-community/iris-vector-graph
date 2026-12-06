# Implementation Plan: BuildNKGComplete — 7 Round-Trips → 1

**Branch**: `165-build-nkg-complete` | **Date**: 2026-05-29 | **Spec**: `specs/165-build-nkg-complete/spec.md`
**Predecessor**: spec 164 (established the path-prefix discriminated-return pattern)
**Target**: v1.99.2 patch

## Summary

Add `Graph.KG.Traversal.BuildNKGComplete(libPath)` ObjectScript ClassMethod that executes all 5 NKG-rebuild steps server-side (arno probe + BuildNKG or BuildNKGRust + Build2HopStats + Build2HopExactStats + InvalidateAdjCache), returning a discriminated prefix string. Update `engine.rebuild_nkg()` to call this single method instead of 5 sequential IRIS round-trips. **7 round-trips → 1** (2 detect-arno + 5 build calls eliminated). Zero new infrastructure; pure batching.

## Technical Context

**Language**: ObjectScript on IRIS 2025.1+; Python 3.11+
**Modified files**: `iris_src/src/Graph/KG/Traversal.cls` + `iris_vector_graph/engine.py`
**New files**: `tests/unit/test_rebuild_nkg_complete_unit.py` + `tests/e2e/test_rebuild_nkg_complete_e2e.py`
**Container**: `ivg-iris` running on `localhost:11973` via `IVG_TEST_PORT=11973`
**Pattern reference**: spec 164 `KHopNeighborsSeedLocal` SEEDLOCAL:/KGFALLBACK: prefix

## Constitution Check

- **Principle I (Library-First)**: ✅ Feature lives in `Graph.KG.Traversal.cls` + `engine.py`
- **Principle II (Compatibility-First)**: ✅ Additive ClassMethod + routing change with fallback
- **Principle III (Test-First)**: ✅ Unit tests written before implementation
- **Principle IV (IRIS e2e)**: ✅ Container tests via `iris_connection` fixture, no hardcoded ports
- **Principle V (Simplicity)**: ✅ ~40 LOC ObjectScript + ~25 LOC Python
- **Principle VI (Grounding)**: ⚠️ Container name tension documented in spec 164 research.md; same resolution applies

## Project Structure

```text
iris_src/src/Graph/KG/Traversal.cls   MODIFIED: add BuildNKGComplete() ~40 LOC
iris_vector_graph/engine.py            MODIFIED: rebuild_nkg() routing update ~25 LOC
tests/unit/test_rebuild_nkg_complete_unit.py   NEW: 2 mock-based unit tests
tests/e2e/test_rebuild_nkg_complete_e2e.py     NEW: 3 e2e tests
```

## Phase 0: Research — No Unknowns

No NEEDS CLARIFICATION items — all decisions made in spec clarifications session.

**Key decisions locked:**
- R1: `BuildNKGComplete` on `Graph.KG.Traversal` (not new class)
- R2: Returns discriminated prefix `"RUST:<ec>:<nc>"` / `"OS:<ec>:<nc>"` / `"ERROR:<msg>"`
- R3: `$NKG("$meta","nodeCount")` — check if BuildNKG sets this; if not, compute from `$Get(^NKG("$meta","edgeCount"), 0)` only (nodeCount via `$Increment` of $NI subscript count)
- R4: `_arno_available` cache: `True` on RUST:, `False` on OS:, no separate `_detect_arno()` call

## Phase 1: Design & Contracts

### data-model.md (inline — spec is small)

**Reads**: `^NKG("$meta", "edgeCount")` (existing), `^NKG("$meta", "nodeCount")` (new — set by BuildNKGComplete after BuildNKG completes)
**Writes**: None beyond existing BuildNKG + stats writes
**New state**: None

### ObjectScript contract

```objectscript
ClassMethod BuildNKGComplete(libPath As %String = "/usr/irissys/mgr/libarno_callout.so") As %String
Returns: "RUST:<edgeCount>:<nodeCount>" | "OS:<edgeCount>:<nodeCount>" | "ERROR:<message>"
```

### Python contract

```python
engine.rebuild_nkg() -> dict
Returns: {"path": "rust"|"objectscript"|"fallback", "edge_count": int, "node_count": int}
Was: bool
Backward-compatible: both old `True` and new `{"path": "rust", ...}` are truthy
```

## Re-check Constitution Post-Design: PASS

All 6 principles met. No new tensions introduced.

## Status

- 2026-05-29: Plan written. Ready for /speckit.tasks.
