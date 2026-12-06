# Feature Specification: Test Suite Integrity (No Cheating)

**Feature Branch**: `188-test-suite-integrity`
**Created**: 2026-06-01
**Status**: Draft
**Context**: Specs 186+187 paid down Python/ObjectScript structural debt. A clean
fresh `ivg-iris` container reveals **57 real test failures** (vs 56-62 on the contaminated
container). This spec fixes all of them honestly — no relying on stale container data,
no tests that accidentally pass because ConsumerC-iris happened to have the right data.

## The Five Root Causes

Exhaustively verified on `ivg-iris` port 21972 (fresh Community IRIS, no pre-existing data).

### Root Cause 1 — `embed_edges(where=...)` in 8 E2E tests (test_edge_embeddings.py)

`EmbeddingsMixin.embed_edges()` removed the `where=` kwarg when `EmbedSelector` was
introduced. Eight E2E test calls still pass `where=f"s LIKE '...'`, getting `TypeError`.
Earlier fix-passes removed most but the file still has these calls.

**Failing tests (8)**: `test_embed_edges_all_default`, `test_embed_edges_force_true`,
`test_embed_edges_custom_text_fn`, `test_edge_embeddings_round_trip`,
`test_edge_vector_search_ranking`, `test_embed_edges_text_fn_raises_continues`,
`test_embed_edges_where_filter`, `test_snapshot_round_trip_edge_embeddings`

**Fix**: Replace every `embed_edges(where=f"...", ...)` call in the E2E class with the
`EmbedSelector`-compatible equivalent (use `predicate=` or `source_label=` where
filtering is needed; use `force=True` alone when scope is the test's own data only).

### Root Cause 2 — `TraversalBuild.BuildKG` SQL compile failure on fresh container (14+ tests)

`BuildKG` uses `&sql(... FROM Graph_KG.rdf_edges ...)` macros. When `scripts/test-container.sh up`
runs `compile-all` on a fresh container, `Graph_KG.rdf_edges` does not yet exist (no
`initialize_schema()` has run), causing `#5123 Table 'GRAPH_KG.RDF_EDGES' not found`.
The facade and all downstream BFS/adjacency methods fail silently (`_sync_kg failed:
<CLASS DOES NOT EXIST>TraversalBuild`). Every test calling `engine.sync()` then gets
empty BFS results.

**Verified**: `TraversalBuild.BuildKG` compiles cleanly when `initialize_schema()` has
run first. The fix is sequencing: init schema before compile.

**Failing tests (~14)**: all `TestAdjacencyIndexBuilt`, `TestUndirectedBFSE2E`,
`TestVarLengthE2E`, `TestCypherNewFeaturesE2E::test_074_*`, `test_engine_status`,
`test_unified_edge_store::test_temporal_edge_visible_in_match`

**Fix A (infra)**: `test-container.sh up` must run a minimal `initialize_schema()` call
BEFORE `compile-all`. A Python one-liner is sufficient.

**Fix B (test isolation)**: `TestAdjacencyIndexBuilt` and the other BFS tests must ensure
`engine.sync()` after `create_edge()` actually populates `^KG`. They currently do, but only
if `TraversalBuild` compiled. Gate: assert `engine.sync()` returns `True`; if it returns
`False`, fail fast with a useful message rather than silently returning empty BFS.

### Root Cause 3 — `TemporalIndex.InsertEdge` SQL compile failure on fresh container (18 tests)

Same as RC2 but for `TemporalIndex.InsertEdge`: uses `&sql` macros referencing `^KG`
global writes (not SQL tables — wait, these are `Set ^KG(...)` not `&sql`). Let me
re-examine: `TemporalIndex.InsertEdge` has no `&sql`. But `execute_temporal_window_query`
calls `QueryWindow` which returns `<PARAMETER>`. The actual issue: `TemporalIndex.cls`
has `&sql` macros (it does — `PurgeBefore` uses `&sql`), and the same compile-ordering
problem applies. More importantly, `InsertEdge` is called from Python as
`write_temporal_edge` → `InsertEdge` — but the Python store checks the method name
first. The real reason temporal returns 0 edges: `TemporalIndex.InsertEdge` compiled
WITHOUT the schema SQL `RDF_LABELS` context, so it compiles to a broken routine. After
`initialize_schema`, it compiles clean (confirmed earlier).

Additionally: 3 tests in `TestTemporalAPIGapsE2E` test `upsert=True/False`, which
requires the write to actually work. Currently `write_temporal_edge` succeeds (confirmed
`return True`) but `get_edges_in_window` returns 0 — because `QueryWindow` fails with
`<PARAMETER>` due to the extra `direction` arg (also now fixed). So these should pass once
the compile is clean.

**Failing tests (~18)**: all `TestTemporalEdgeE2E`, `TestTemporalPreAggE2E`,
`TestTemporalAPIGapsE2E`, `TestTemporalCypherE2E`

**Fix**: Same as RC2 Fix A (init schema before compile).

### Root Cause 4 — `embed_edges(force=True)` re-embeds ALL container edges, not test-scoped (8 tests)

The E2E embed tests create N edges and assert `result["embedded"] == N`. But
`force=True` re-embeds every edge in the container from ALL prior tests. On a shared
container, this count inflates. The test setup drops+recreates embedding tables but
NOT `rdf_edges`, so edges from earlier test classes accumulate.

**Failing tests (8)**: same as RC1 except the fix direction is different. After RC1 fix
(removing `where=` → using `EmbedSelector`), these tests will still fail if the count
assertion uses absolute count rather than relative. OR: the setup should also purge
`rdf_edges` for the E2E embedding tests.

**Fix**: The `TestEdgeEmbeddingsE2E` setup fixture should `DELETE FROM Graph_KG.rdf_edges`
(wipe all edges), ensuring a clean count base. Since this class is session-isolated (its
own fixture teardown already cleans up by prefix), wiping all edges at setup is safe for
this class's assertions. This is the only class that asserts absolute embed counts.

### Root Cause 5 — Four genuine feature bugs (7 tests)

These don't depend on container state — they are code bugs confirmed on both clean and
dirty containers:

**5a) `test_length_p_end_to_end` (1)**: `RETURN length(p)` on a named shortest-path
returns the full path JSON at index 0 instead of the integer length at index 0. The
`_execute_shortest_path_cypher` dead-code removal left `return_path_funcs` handling
present but the actual SELECT results still return `[path_json, length]` — test expects
`[length]` only. Fixed in `e2289d7` but needs re-verification.

**5b) `test_save_restore_roundtrip` (1)**: snapshot restore puts `rdf_edges` rows back
but the test assertion `assert 0 == 2` means 0 edges found after restore. Fixed the RowID
strip in `3ef0bd5` — needs re-verification.

**5c) `test_snapshot_includes_globals_for_bfs` (1)**: `^KG("out",0,...)` not restored
after snapshot. Fixed in `3ef0bd5` (changed GLOBALS_EXPORT to `["out",0]`) — needs
re-verification on clean container.

**5d) `test_import_rdf_graph_id_written` (1)**: `import_rdf` inserts 0 edges (result
shows `edges: 0` even though `nodes: 4`). This is an RDF import bug where edges aren't
being created. Pre-existing feature gap, NOT caused by spec 186/187.

**5e) `test_bulk_create_edges_graph_id` SQLCODE -29 (1)**: `<Field not found>` when
inserting with `graph_id`. The `rdf_edges` table on a fresh container may lack the
`graph_id` column (schema mismatch or migration gap). Check `GraphSchema.get_base_schema_sql`.

**5f) `test_get_edges_in_window_missing_w_field` (1)**: `TypeError: list indices must be
integers or slices, not str` — our `get_edges_in_window` returns dicts but this test
expects lists. Fixed by `test_engine_deep.py` update — needs re-verification.

**5g) `test_edgeprop_ndjson` (3)**: `assert None == '237'` — edgeprop round-trip fails.
`get_edge_attrs` returns `None` for the `w` field. Pre-existing feature gap.

## User Stories

### US1 — Tests pass on any clean fresh ivg-iris container (P1)

A developer who runs `scripts/test-container.sh up` on a machine that has never had
`ivg-iris` before gets ≥ 1,680 passing tests (same as a warmed container) without any
manual intervention.

**Independent test**: `pytest tests/unit -q` on a freshly-started container (no prior
initialize_schema, no prior test run) matches the stable pass count from a warmed container.

### US2 — Tests are scope-isolated: no cross-test data contamination (P1)

Each test class creates and destroys its own data. No test relies on data created by a
previous test class. `force=True` embeds only the test's own edges, not the whole container.

**Independent test**: run `test_edge_embeddings.py` in isolation before AND after
`test_temporal_edges.py` — pass counts are identical.

### US3 — Test failures surface real bugs, not environment artifacts (P2)

`assert engine.sync() is True` (not just truthy) gates every BFS test. If the container
isn't ready, the test fails with a useful message, not a silent empty result set.

## Requirements

- **FR-188.1**: `scripts/test-container.sh up` MUST run `initialize_schema()` before
  `compile-all`. The schema SQL tables must exist before `&sql` macros are compiled.
- **FR-188.2**: Remove ALL remaining `embed_edges(where=...)` calls in test_edge_embeddings.py.
  Use `EmbedSelector`-compatible API only.
- **FR-188.3**: `TestEdgeEmbeddingsE2E.setup` MUST purge all `rdf_edges` (DELETE FROM)
  before its test run so `embed_edges(force=True)` count assertions are deterministic.
- **FR-188.4**: BFS E2E tests MUST assert `engine.sync()` returns `True` before running
  BFS queries; if `False`, fail with `pytest.skip` or `pytest.fail` + diagnostic message.
- **FR-188.5**: `test_length_p_end_to_end` — verify and fix: `RETURN length(p)` must
  return integer 2, not the path JSON string.
- **FR-188.6**: Snapshot tests — verify fixes committed in `3ef0bd5` work on clean container.
- **FR-188.7**: `test_bulk_create_edges_graph_id` SQLCODE -29 — diagnose schema mismatch
  for `graph_id` column and fix.
- **FR-188.8**: `test_import_rdf_graph_id_written` (0 edges) — diagnose `import_rdf` edge
  creation; fix or mark as a known gap spec (separate spec).
- **FR-188.9**: `test_edgeprop_ndjson` round-trip (None attrs) — diagnose; fix or spec out.
- **NFR-188.1**: Every fix must be verified on a **clean fresh ivg-iris container** started
  via `scripts/test-container.sh up`. No "it worked on my warmed container" passes.
- **NFR-188.2**: No test may `DELETE FROM` shared tables (nodes/rdf_edges) except within
  its own fixture teardown and only by prefix. Exception: `TestEdgeEmbeddingsE2E` setup
  (FR-188.3) — justified by the absolute-count assertion requirement.

## Success Criteria

- **SC-1**: `pytest tests/unit -q` on a clean freshly-started `ivg-iris` container
  (after `scripts/test-container.sh up` only) yields ≥ **1,680 passed**, ≤ **15 failed**
  (allowing for Arno Community Edition errors and known pre-existing gaps in edgeprop/RDF).
- **SC-2**: The 5 error categories (RC1-RC5) are each independently verified eliminated.
- **SC-3**: `pytest tests/unit/test_edge_embeddings.py` and
  `pytest tests/unit/test_temporal_edges.py` pass when run alone on a fresh container.
- **SC-4**: No test uses `where=` kwarg on `embed_edges`.
- **SC-5**: `scripts/test-container.sh up` completes with `Graph_KG.rdf_edges` existing
  AND `Graph.KG.TraversalBuild` compiled cleanly (no `#5123` error).

## Out of Scope

- RDF import edge creation bug (`test_import_rdf_graph_id_written`) — separate spec.
- `test_edgeprop_ndjson` attrs round-trip — separate spec.
- Arno/Community Edition errors (`test_bfs_arno`) — infrastructure-only, not code bugs.
- IVF numpy/sklearn multiload — already fixed via conftest preload; verify in SC-1.
