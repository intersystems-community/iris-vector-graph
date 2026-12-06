# Implementation Plan: Arno Rust Always-On (Spec 210)

**Branch**: `210-arno-rust-always-on` | **Date**: 2026-09-01 | **Spec**: [spec.md](spec.md)

## Summary

Fix `^||ArnoAccel` process-private global to `^ArnoAccel` in `ArnoAccel.cls`
(8 occurrences in `Load`, `IsAvailable`, `CallFn`) so the DLL handle is visible
to all IRIS worker processes. Add Python auto-reload guard in `iris_sql_store.py`
`_detect_arno()` and `_arno_call()` for post-IRIS-restart resilience. After fix,
`rust_callout: true` and Rust pagerank/wcc/cdlp/bfs fire on every call.

## Technical Context

**Language/Version**: ObjectScript (IRIS 2024.1+), Python 3.10+
**Primary Dependencies**: `intersystems-irispython` (Native API), `iris-devtester>=1.14.0`
**Files touched**:

- `iris_src/src/Graph/KG/ArnoAccel.cls` — 8 `^||ArnoAccel` → `^ArnoAccel` + store lib_path
- `iris_vector_graph/stores/iris_sql_store.py` — `_detect_arno()` + `_arno_call()` reload guards
**Testing**: `ivg-iris-enterprise` (port 31972); `arno_loaded_connection` fixture
**Performance**: `^ArnoAccel` lookup is O(1) — no regression
**Constraints**: No public API changes; `IVG_DISABLE_ARNO=1` still forces false

## Constitution Check

**Principle III (Test-First)**: ✅ Tests written before fixes — must FAIL on current code.
**Principle IV (IRIS Integration Tests)**: ✅ Enterprise container, `arno_loaded_connection` fixture.
**Principle V (Simplicity)**: ✅ ObjectScript: search-replace 8 tokens. Python: one helper + two call sites.
**Principle VI (Grounding)**: ✅ All changes verified against live source files. See `research.md`.

## Implementation Phases

### Phase 1: Tests (write-first, must FAIL)

**`tests/integration/test_arno_rust_always_on.py`**:

- `test_rust_callout_true_after_load` — after `arno_loaded_connection`, assert
  `_arno_capabilities["rust_callout"] is True`
- `test_rust_algorithms_nonempty` — assert `rust_algorithms` contains pagerank/wcc/cdlp/bfs
- `test_capabilities_from_fresh_connection` — open a second fresh native conn,
  call `NKGAccel.Capabilities()` without running `Load()` on it — assert
  `rust_callout: true` (because `^ArnoAccel("dllid")` persists after spec 208 load)
- `test_pagerank_uses_rust_path` — call `execute_pagerank`, assert non-empty rows
  AND `_arno_capabilities["rust_callout"]` is True
- `test_wcc_uses_rust_path` — call `execute_wcc` with Arno loaded, assert rows
  AND `rust_callout` True
- `test_cdlp_uses_rust_path` — same for `execute_cdlp`

**`tests/unit/test_arno_reload_guard.py`**:

- `test_detect_arno_reloads_when_unavailable` — mock `IsAvailable()` false first,
  `Load()` succeeds → `_detect_arno()` returns True
- `test_arno_call_reloads_when_unavailable` — mock `IsAvailable()` false,
  `Load()` succeeds → call proceeds; verify `Load()` was called
- `test_arno_call_raises_if_reload_fails` — mock `IsAvailable()` false,
  `Load()` returns 0 → `ArnoError` raised
- `test_disable_env_skips_reload` — `IVG_DISABLE_ARNO=1` → no Load() attempt

### Phase 2: ObjectScript fix

In `iris_src/src/Graph/KG/ArnoAccel.cls`, replace all 8 occurrences of
`^||ArnoAccel` with `^ArnoAccel`. Add `Set ^ArnoAccel("lib_path") = libPath`
after successful dllid write in `Load()`. Push to IRIS and compile via
`iris_doc(mode="put", compile=true)`.

### Phase 3: Python fix

In `iris_vector_graph/stores/iris_sql_store.py`:

Add `_reload_arno_if_needed(iris_obj)` private method:

```python
def _reload_arno_if_needed(self, iris_obj) -> bool:
    if bool(iris_obj.classMethodValue("Graph.KG.ArnoAccel", "IsAvailable")):
        return True
    lib_path = str(iris_obj.classMethodValue("Graph.KG.ArnoAccel", "GetLibPath"))
    if not lib_path:
        lib_path = os.environ.get("IVG_ARNO_LIB", "/usr/irissys/mgr/libarno_callout.so")
    ok = bool(iris_obj.classMethodValue("Graph.KG.ArnoAccel", "Load", lib_path))
    return ok
```

Add `GetLibPath()` classmethod to `ArnoAccel.cls` that returns
`$Get(^ArnoAccel("lib_path"), "")`.

Update `_detect_arno()`: after `Load()` attempts, call `_reload_arno_if_needed`.
Update `_arno_call()`: before `classMethodValue`, call `_reload_arno_if_needed`.

### Phase 4: Verify

Full E2E gate:

```bash
IVG_TEST_CONTAINER=ivg-iris-enterprise IVG_PORT=31972 \
    pytest tests/integration/test_arno_rust_always_on.py \
           tests/integration/test_arno_dispatch_bugs.py \
           tests/integration/test_arno_deploy.py \
           tests/unit/test_arno_reload_guard.py \
           -v --tb=short
```

Coverage target: ≥90% on `iris_vector_graph/stores/iris_sql_store.py` dispatch
and reload paths.

### Phase 5: Polish

- Version bump `2.13.0` → `2.14.0`
- CHANGELOG entry
- Commit

## Complexity Tracking

No constitution violations. All changes are targeted and independently verifiable.
