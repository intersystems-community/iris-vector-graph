# Plan: Spec 166 — Shared LazyKG Instance

**Branch**: 166-shared-lazy-kg | **Date**: 2026-05-29  
**Target**: v1.99.3 (bundled with spec 167)

## Summary

Add `IRISGraphEngine._shared_lkg` + `_get_shared_lkg()` + `_invalidate_shared_lkg()`. Thread all 8 LazyKG-backed store methods to accept optional `lkg` parameter. Pass shared instance from engine dispatch. Invalidate on `rebuild_kg()` and `bulk_ingest_edges()`.

## Files

- `iris_vector_graph/engine.py` — add `_shared_lkg`, `_get_shared_lkg()`, `_invalidate_shared_lkg()`, wire dispatch methods, call invalidate in `rebuild_kg()` + `bulk_ingest_edges()`
- `iris_vector_graph/stores/iris_sql_store.py` — add `lkg=None` param to 8 methods
- `tests/unit/test_shared_lkg_unit.py` — 2 unit tests
- `tests/e2e/test_shared_lkg_e2e.py` — 2 e2e tests

## Constitution Check

- ✅ Principle I: Pure Python library change
- ✅ Principle II: Backward-compatible (`lkg=None` defaults)
- ✅ Principle III: Tests first
- ✅ Principle IV: E2E via `iris_connection` fixture
- ✅ Principle V: ~50 LOC total
- ✅ Principle VI: Container `ivg-iris` on `localhost:11973`

## Status

- 2026-05-29: Plan written. Ready for tasks.
