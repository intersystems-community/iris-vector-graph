# Feature Specification: Named Graph + Snapshot Bugfixes

**Feature Branch**: `189-named-graph-snapshot-bugfixes`  
**Created**: 2026-06-01  
**Status**: Draft  
**Context**: Spec 188 reduced failures from 57 to 7. This spec fixes the remaining 7 with verified root causes. The remaining issues are concrete, short bugs — no new architecture needed.

---

## Root Causes (all verified empirically on `ivg-iris` 2026-06-01)

### RC-A — `snapshot restore` drops all `rdf_edges` (2 tests)

**Failing**: `test_save_restore_roundtrip`, `test_snapshot_includes_globals_for_bfs`

**Root cause**: `_insert_row` in `SnapshotMixin.restore_snapshot` does not strip the `id` column (the IRIS RowID / auto-increment) before INSERT. `rdf_edges` has `id` as a RowID column — you cannot INSERT an explicit value into it (`SQLCODE -111: Cannot INSERT into Default Only RowID`). Every `rdf_edges` restore attempt silently returns 0 rows.

**Verified**: snapshot saves `{'id': 4296, 's': '...', ...}`. Restore tries `INSERT INTO rdf_edges (id, s, ...)` → fails. Result: `restored_tables: {'Graph_KG.rdf_edges': 0}`.

**Fix location**: `iris_vector_graph/_engine/snapshot.py` — in the loop that calls `_insert_row`, strip `id` from the row dict when the table is `Graph_KG.rdf_edges`. One line.

### RC-B — `create_edge_temporal(graph=g)` writes 0 edges to `rdf_edges` (2 tests)

**Failing**: `test_create_edge_temporal_graph_id`, `test_bulk_create_edges_temporal_graph_id`

**Root cause**: `temporal.py:create_edge_temporal` tries to INSERT into `rdf_edges` with `graph_id`, but silently fails because the nodes (`a2`, `b2`) aren't in `Graph_KG.nodes` at the time the `rdf_edges` INSERT runs (FK constraint). However, verification showed `node a2 in nodes table: 1` — so the nodes ARE there. The real failure: `rdf_edges with graph_id: 0` even after `create_edge_temporal returned: True`.

**Deeper investigation needed** (T002): check whether the `rdf_edges` INSERT in `temporal.py` is hitting an exception that's swallowed by `except Exception: pass`. The `graph_id` column exists and direct INSERT works, so the FK or another constraint must be blocking it. May be a `qualifiers` NOT NULL constraint or the edge already exists via `rdf_edges` from the temporal `write_temporal_edge` call and the second INSERT hits a PK conflict.

**Fix location**: `iris_vector_graph/_engine/temporal.py` — debug the `except Exception: pass` around the `rdf_edges` INSERT; log the actual error; fix the constraint issue.

### RC-C — `import_rdf` treats RDF string as file path (1 test)

**Failing**: `test_import_rdf_graph_id_written`

**Root cause**: `SnapshotMixin.import_rdf(content, format="turtle")` passes `content` directly to `rdflib.Graph().parse(content, format=format)`. When `content` is a raw RDF string (not a file path), `rdflib.parse()` tries to open it as a file URI — e.g. `file://<workspace>/@prefix ex: <http:/...` — and fails. The API should accept raw RDF string content.

**Verified**: error message `does not look like a valid URI` is the rdflib string-vs-path confusion.

**Fix**: use `rdflib.Graph().parse(data=content, format=format)` for string content, or detect whether `content` looks like a file path vs raw RDF.

**Fix location**: `iris_vector_graph/_engine/snapshot.py:import_rdf` — one-line change to `parse(data=content, ...)`.

### RC-D — `bulk_create_edges(graph=g)` SQLCODE -29: `graph_id` not in SQL projection (1 test)

**Failing**: `test_bulk_create_edges_graph_id`

**Root cause**: `Graph.KG.Edge.cls` fails to compile (pre-existing `GraphIdxInsertIndex` / `GraphIdxDeleteIndex` missing methods — these are SQL trigger methods that were removed or never existed). This causes the SQL class `Graph.KG.rdfedges` to compile from an older version that doesn't have `graph_id`. Even though the DDL table has `graph_id`, the IRIS SQL engine uses the **compiled class** for INSERT column resolution, and that class doesn't include `graph_id`.

**Evidence**: direct SQL `INSERT INTO Graph_KG.rdf_edges (s,p,o_id,graph_id) VALUES (...)` works fine. But `bulk_create_edges` generates `INSERT INTO Graph_KG.rdf_edges (s,p,o_id,graph_id)` via the compiled class path, which fails with SQLCODE -29.

**Root fix**: fix `Graph.KG.Edge.cls` so it compiles without errors (the `GraphIdx*` trigger methods need to exist). These methods are used by the SQL class indexing mechanism.

**Alternative fix** (simpler, avoids touching Edge.cls): modify `bulk_create_edges` to use a `DROP TABLE IF / CREATE TABLE` refresh cycle, or use a direct SQL INSERT that bypasses the compiled class projection.

**Fix location**: `iris_src/src/Graph/KG/Edge.cls` — add stub `GraphIdxInsertIndex`, `GraphIdxDeleteIndex`, `GraphIdxUpdateIndex`, `GraphIdxPurgeIndex`, `GraphIdxSortBeginIndex`, `GraphIdxSortEndIndex` ClassMethods. OR change `bulk_create_edges` to use parameterized SQL that bypasses the compiled class.

---

## Scope

### In scope (fix all 7 remaining failures)
- RC-A: snapshot restore RowID strip — `snapshot.py`
- RC-B: `create_edge_temporal(graph=)` — `temporal.py`
- RC-C: `import_rdf` string content — `snapshot.py`
- RC-D: `bulk_create_edges(graph=)` — `Edge.cls` or `nodes_edges.py`

### Out of scope
- Snapshot BFS-after-restore (`test_snapshot_includes_globals_for_bfs`) only fails because RC-A makes the restore have 0 edges → BFS finds nothing. Fix RC-A first; this test may auto-fix.
- `test_use_graph_no_cross_graph_leak` — **verified working** in direct testing (`USE GRAPH` returns correct results when `create_edge(graph=...)` is used). This test may have a setup/ordering issue — investigate in T006.

---

## Requirements

- **FR-189.1**: `restore_snapshot` MUST strip the `id` RowID column from `rdf_edges` rows before INSERT. Other tables with auto-ID columns (if any) MUST be identified and handled the same way.
- **FR-189.2**: `create_edge_temporal(graph=g)` MUST write an `rdf_edges` row with `graph_id=g` when `graph` is specified, such that `USE GRAPH g MATCH (...) RETURN ...` finds the edge.
- **FR-189.3**: `import_rdf(content, format=...)` MUST accept raw RDF string content (not just file paths). Both file path and string content MUST work.
- **FR-189.4**: `bulk_create_edges(edges, graph=g)` MUST succeed without SQLCODE -29. The `graph_id` column MUST be written.
- **NFR-189.1**: All fixes verified on a clean fresh `ivg-iris` container (port 21972) via `pytest tests/unit -q`.
- **NFR-189.2**: No existing passing tests may regress. Target: 0 failures in these 7 tests; total suite ≤ 0 failures in the fixed tests.

## Success Criteria

- **SC-1**: `pytest tests/unit/test_named_graphs.py tests/unit/test_snapshot.py -q` → all 13 pass.
- **SC-2**: `pytest tests/unit -q` → ≤ 0 failures in the 7 previously-failing tests.
- **SC-3**: `import_rdf(turtle_string)` with raw RDF string produces `edges > 0`.
- **SC-4**: `restore_snapshot` after `save_snapshot` + delete → `rdf_edges` count matches original.
