# Tasks: Named Graph + Snapshot Bugfixes (Spec 189)

Ordered by dependency. All verified on `ivg-iris` port 21972 clean container.

## Phase 1: Quick wins (RC-A, RC-C) — each is a 1-3 line fix

- [ ] T001 **RC-A fix: strip `id` RowID in snapshot restore** — in `iris_vector_graph/_engine/snapshot.py`, inside the `restore_snapshot` loop that calls `_insert_row`, add: `if table_name == "Graph_KG.rdf_edges": row = {k:v for k,v in row.items() if k.lower() != "id"}` before building the INSERT. Verify: also check other tables for RowID columns (only `rdf_edges` has `ID` as RowID — others use natural PKs). File: `iris_vector_graph/_engine/snapshot.py`.
- [ ] T002 **RC-C fix: import_rdf string content** — in `SnapshotMixin.import_rdf`, change `G.parse(content, format=format)` to `G.parse(data=content, format=format)` for string content. Add detection: if `content` doesn't look like a file path (doesn't start with `/` or `file://` or end with a file extension), use `data=content`. File: `iris_vector_graph/_engine/snapshot.py`.
- [ ] T003 **Verify RC-A + RC-C**: run `pytest tests/unit/test_snapshot.py -q` — all 5 should pass (including `test_save_restore_roundtrip` and `test_snapshot_includes_globals_for_bfs`). Also run `pytest tests/unit/test_named_graphs.py::TestNamedGraphsE2E::test_import_rdf_graph_id_written -q`.

## Phase 2: RC-B — temporal graph_id debug and fix

- [ ] T004 **Diagnose RC-B**: add logging to the `except Exception: pass` in `temporal.py:create_edge_temporal` where it inserts into `rdf_edges`. Print the actual exception. Run `pytest tests/unit/test_named_graphs.py::TestNamedGraphsE2E::test_create_edge_temporal_graph_id -xvs` to capture the exception.
- [ ] T005 **Fix RC-B**: based on the actual exception from T004, fix the `rdf_edges` INSERT. Known constraints on `rdf_edges`: `ID` (RowID, auto), `s` (NOT NULL), `p` (NOT NULL), `o_id` (NOT NULL), `qualifiers` (nullable), `graph_id` (nullable). The INSERT in `temporal.py` specifies `(s, p, o_id, graph_id)` — this should work. If the exception is FK (nodes not found), check that `create_node` is being called before the edge insert. If it's a uniqueness violation (edge already inserted by `write_temporal_edge`), use `WHERE NOT EXISTS`. File: `iris_vector_graph/_engine/temporal.py`.
- [ ] T006 **Verify RC-B**: run `pytest tests/unit/test_named_graphs.py::TestNamedGraphsE2E::test_create_edge_temporal_graph_id tests/unit/test_named_graphs.py::TestNamedGraphsE2E::test_bulk_create_edges_temporal_graph_id -q` — both should pass.

## Phase 3: RC-D — bulk_create_edges graph_id (Graph.KG.Edge.cls)

- [ ] T007 **Diagnose RC-D precisely**: check what `bulk_create_edges` actually calls. In `nodes_edges.py`, trace the `graph` parameter through `bulk_create_edges`. Does it call `create_edge(graph=g)` per edge, or a batch SQL? Find the exact INSERT statement that fails with SQLCODE -29.
- [ ] T008 **Option A (preferred): fix Graph.KG.Edge.cls** — add stub `Private` ClassMethods for the 6 missing `GraphIdx*` methods so the class compiles. These are SQL trigger hooks called by IRIS during INSERT/DELETE/UPDATE on the table class. Stub: `ClassMethod GraphIdxInsertIndex(id As %String, s As %String, p As %String, o As %String, q As %String) [Private] { Quit }` (same for Delete, Update, Purge, SortBegin, SortEnd). Recompile: `scripts/test-container.sh compile Graph.KG.Edge`. Verify the compiled class now has `graph_id` in its SQL projection: `SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME='rdf_edges'`.
- [ ] T009 **Option B fallback (if A doesn't work)**: change `bulk_create_edges` in `nodes_edges.py` to write `graph_id` via a raw parameterized UPDATE after the batch INSERT: `UPDATE Graph_KG.rdf_edges SET graph_id=? WHERE s IN (...) AND graph_id IS NULL`. Only use if T008 fails.
- [ ] T010 **Verify RC-D**: run `pytest tests/unit/test_named_graphs.py::TestNamedGraphsE2E::test_bulk_create_edges_graph_id -q`.

## Phase 4: Verify USE GRAPH cross-graph test

- [ ] T011 **Investigate `test_use_graph_no_cross_graph_leak`**: direct testing showed `USE GRAPH` returns correct results. Run the test with `-xvs` and check whether it's a setup/ordering issue or a real bug. This may auto-fix once RC-B and RC-D are done.

## Phase 5: Final validation

- [ ] T012 **Full named_graphs suite**: `pytest tests/unit/test_named_graphs.py tests/unit/test_snapshot.py -q` — all 13 pass (SC-1).
- [ ] T013 **Full unit suite**: `pytest tests/unit --tb=no -q` — SC-2: 0 failures in the 7 previously-failing tests; total failures ≤ 5 errors (Arno Community Edition) + any newly-discovered pre-existing gaps.
- [ ] T014 **Commit + changelog**: commit all fixes; add `189-named-graph-snapshot-bugfixes` entry to `AGENTS.md ## Recent Changes`.

## Acceptance gate
T003 + T006 + T010 + T012 green. Total unit suite ≤ 5 errors (pre-existing Arno) + 0 new failures.
