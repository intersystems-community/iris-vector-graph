# Spec 208: Arno Deployment Flow + Codepath Tests

**Version**: 1.0.0
**Status**: Accepted
**Priority**: P1 — deployment correctness, no test exists for the load path

## Context

`libarno_callout.so` is a pre-built ARM64 Rust shared library (4.8 MB) committed to
`docker/enterprise/`. It is copied into the running container via
`scripts/enterprise-container.sh tcp-load-arno`, then loaded into IRIS memory via
`Graph.KG.ArnoAccel.Load()` and `Graph.KG.NKGAccelLoader.Load()`.

The existing `tests/integration/test_arno_store_layer.py` assumes the `.so` is already
loaded. No test exercises the actual deployment load path or the Python detection path
that gates algorithm dispatch.

## User Stories

### US1 [P1] — Deploy path exercised from test

As a developer running `pytest tests/integration/test_arno_deploy.py`, I can confirm
that:
1. Before loading: `arno_available(conn)` returns False and algorithms fall back to
   ObjectScript.
2. `tcp-load-arno` (or the equivalent Python inline) copies the `.so` into the
   container and calls `ArnoAccel.Load("/tmp/libarno_callout.so")`.
3. After loading: `arno_available(conn)` returns True (fresh connection, probe cache
   cleared).
4. `_detect_arno()` on a fresh `IRISGraphStore` returns True and
   `_arno_capabilities["rust_callout"]` is True.

Acceptance: test passes end-to-end on `ivg-iris-enterprise`.

### US2 [P1] — All algorithm paths via loaded Arno

After deploy, every Arno algorithm dispatch path executes against the real `.so`, not
ObjectScript fallback:
- BFS via `NKGAccelTraversal.BFSJson` (BFS engine fast-path at `iris_sql_store.py:454`)
- PPR via `ArnoAccel.PPRJson` (dispatch at `:616`)
- PageRank via `ArnoAccel.PageRankGlobalJson` (dispatch at `:630`)
- WCC via `ArnoAccel.WCCJson` (dispatch at `:644`)
- CDLP via `ArnoAccel.CDLPJson` (dispatch at `:661`)

Acceptance: each returns a non-error JSON result on a 15-node ring graph.

### US3 [P1] — BuildNKGRust path in sync()

`engine.sync()` triggers `_sync_nkg()`. When arno is loaded and `rust_callout=True`,
the `BuildNKGRust` branch at `schema.py:505–518` runs successfully (no fallback to
`BuildNKG`). When arno is absent (IVG_DISABLE_ARNO=1), sync falls back to
ObjectScript `BuildNKG`.

Acceptance: both branches covered in integration test with assertion on log output or
return value.

### US4 [P1] — Graceful fallback when .so absent

With `IVG_DISABLE_ARNO=1` set against the enterprise container:
- `arno_available()` returns False.
- `_detect_arno()` returns False (or True with `rust_callout=False`).
- BFS, PPR, PageRank, WCC, CDLP all execute via the ObjectScript fallback.
- No exception propagates to the caller.

Acceptance: test sets env var, executes each algorithm, asserts result is non-error.

### US5 [P2] — arno_bridge adjacency helpers

`arno_bridge.py` `build_kg_adjacency_json` and `build_kg_adjacency_chunked` /
`_build_kg_adjacency_serverside` are invoked against a real graph in the enterprise
container and return parseable results.

Acceptance: both `_json` and `_chunked` paths return non-empty output on a 10-node graph.

## Functional Requirements

1. A new `tests/integration/test_arno_deploy.py` file covers US1–US4.
2. A new `tests/integration/test_arno_adjacency_helpers.py` covers US5.
3. All tests use the `arno_iris_connection` fixture (enterprise, port 31972) and
   `arno_master_cleanup`.
4. Tests auto-skip when `arno_iris_connection` fixture is unavailable (community-only machine).
5. The deploy-path test explicitly:
   - Clears probe cache via `clear_probe_cache()` before and after load.
   - Loads `.so` from `docker/enterprise/libarno_callout.so` via Python inline (same
     logic as `tcp-load-arno` subcommand).
   - Calls `ArnoAccel.Load("/tmp/libarno_tcp.so")` and
     `NKGAccelLoader.Load("/tmp/libarno_tcp.so")` via `classMethodValue`.
6. `IVG_DISABLE_ARNO=1` behavior tested without needing to unload the `.so` (env var
   takes precedence in `arno_available()`).

## Non-Functional Requirements

- Tests must pass in < 60s total on enterprise container.
- No new production code changes — test-only spec.
- `.so` path defaults to `docker/enterprise/libarno_callout.so` in test fixtures; env
  var `IVG_ARNO_SO_PATH` overrides.

## Out of Scope

- Rust source build or cross-compilation.
- Windows/x86 `.so` variants.
- Load path via `scripts/enterprise-container.sh` shell invocation (we test the
  equivalent Python inline logic directly).

## Success Criteria

1. `pytest tests/integration/test_arno_deploy.py -x` passes on enterprise.
2. `pytest tests/integration/test_arno_adjacency_helpers.py -x` passes on enterprise.
3. Both test files auto-skip cleanly on a machine with no enterprise container.
4. No existing tests regress.
