# Plan: Spec 167 — ivg_build_graph_json_os

**Branch**: 167-graph-json-os | **Date**: 2026-05-29  
**Target**: v1.99.3 (bundled with spec 166)

## Files

- `iris_vector_graph/schema.py` — add 2 SQL functions: `ivg_graph_json_build`, `ivg_graph_json_chunk`
- `iris_vector_graph/stores/arno_bridge.py` — add `build_graph_json_serverside()`
- `iris_vector_graph/stores/iris_sql_store.py` — update 4 `_*_lazykg` methods
- `tests/unit/test_graph_json_os_unit.py` — 1 unit test
- `tests/e2e/test_graph_json_os_e2e.py` — 2 e2e tests

## Constitution: PASS

- ✅ Additive functions, backward-compatible fallbacks
- ✅ Tests first
- ✅ ~120 LOC total
