<!-- markdownlint-disable MD013 -->

# Tasks: Named Graphs for Nodes

**Input**: Design documents from `/specs/214-named-graphs-for-nodes/`
**Prerequisites**: plan.md, spec.md (5 stories, 19 FR, 7 SC), research.md (R1–R7 confirmed via p4), data-model.md, contracts/api-changes.md, quickstart.md
**Schema changes**: approved 2026-09-06 (plan.md Constitution Check). `nodes.graph_id` column + PK recreation + `^KG` global layout change.

**Tests**: Mandatory. Every phase writes unit tests first, then E2E/integration tests, then implementation. E2E tests are the phase gate. All integration tests run against `ivg-iris-enterprise` (host port 31972) via `iris_connection`; every new test file reads `os.environ.get("SKIP_IRIS_TESTS", "false")` and hardcodes no port. ObjectScript guardrails skill must be consulted before writing any `.cls`.

**Phase order** (from plan.md Phase 2 Handoff): Setup → Phase A (schema + drop_graph) → Phase B (^KG layout) → Phase C (delete_edge scoping) → Phase D (Cypher CREATE/MERGE) → Phase E (import_graph_ndjson + US1) → Phase F (compatibility) → Polish

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies)
- **[Story]**: Which user story (US1–US5)
- Include exact file paths in descriptions

## ObjectScript authoring rule (every `.cls` task)

Before editing any `.cls`: call `skill(action="describe")` for `objectscript-guardrails` and `objectscript-review`. Conventions: params `pName`, locals `tName`, `Set tSC = $$$OK` first, `Quit tSC` last, `$$$ISERR/$$$ERROR`, no `$GET` on object properties, `varchar(N)` not `text`, intra-class calls use `..Method()`. Deploy: `scripts/enterprise-container.sh tcp-deploy`. All transaction methods: `Try/Catch` with `TROLLBACK` on every failure path.

---

## Phase 1: Setup

**Purpose**: Verify infrastructure, scaffold test files, record ObjectScript checklist.

- [X] T001 Verify infrastructure per Principle VI: `docker ps | grep ivg-iris-enterprise` confirms running; `grep IVG_TEST_CONTAINER tests/conftest.py` shows `ivg-iris-enterprise` default; `grep '^version' pyproject.toml` shows `2.16.0`; `grep 'schema_prefix' iris_vector_graph/engine.py` shows `Graph_KG`
- [X] T002 [P] Run `skill(action="describe")` for `objectscript-guardrails` and `objectscript-review`; paste checklist summary into `specs/214-named-graphs-for-nodes/research.md` under new heading "R8 — ObjectScript checklist 2026-09-06"
- [X] T003 [P] Create test scaffolds with `SKIP_IRIS_TESTS` default `"false"` and module docstrings: `tests/unit/test_214_named_graphs.py`, `tests/integration/test_214_schema_migration.py`, `tests/integration/test_214_node_graph_dim.py`, `tests/integration/test_214_delete_edge_scoped.py`, `tests/integration/test_214_adjacency_graph.py`, `tests/integration/test_214_cypher_create_graph.py`, `tests/integration/test_214_import_ndjson_graph.py`, `tests/integration/test_214_drop_graph.py`
- [X] T004 [P] Add `node_graph_reset` function-scoped fixture to `tests/conftest.py` that kills all `graph_id != ''` rows from `nodes`, `rdf_edges`, `rdf_labels`, `rdf_props` and calls the existing `iris_master_cleanup`, for isolation of named-graph integration tests

---

## Phase 2: Foundational — Schema Migration (Phase A)

**Purpose**: Add `graph_id` column to `nodes`, run `__graph` data migration, recreate table with new PK + `UNIQUE(node_id)`, extend `drop_graph` to delete nodes. No user story can be exercised until `initialize_schema()` completes the migration and `create_node(graph='g')` writes the sentinel correctly.

**⚠️ CRITICAL**: Schema-change approval already recorded in plan.md. No user story work begins until T022 (E2E gate) passes.

### Unit tests — Phase A (write first, must fail)

- [X] T005 [P] Unit tests in `tests/unit/test_214_named_graphs.py::TestSchemaMigration`: `create_node` with `graph=None` writes `graph_id=''`; `create_node` with `graph='g'` writes `graph_id='g'`; `create_node` with `graph=''` is equivalent to `graph=None`; `__graph` pseudo-property is never written after migration; `initialize_schema()` migration function `add_graph_id_to_nodes` is idempotent (mock cursor returns "already has" errors); no reserved characters in sentinel
- [X] T006 [P] Unit tests in `tests/unit/test_214_named_graphs.py::TestDropGraphExtended`: `drop_graph('g')` executes DELETE in FK-safe order (labels before nodes, props before nodes, nodes last); returns combined count; `drop_graph` with no matching graph returns 0; `drop_graph` does not touch default-graph rows

### E2E/integration tests — Phase A (write first, must fail)

- [X] T007 [P] Integration tests in `tests/integration/test_214_schema_migration.py`: `initialize_schema()` adds `graph_id` column to `nodes` if absent; existing rows get `graph_id=''`; `__graph` rows in `rdf_props` are migrated and deleted; `UNIQUE(node_id)` constraint exists; `PRIMARY KEY(node_id, graph_id)` constraint exists; running `initialize_schema()` twice produces identical result; default-graph reads still work (`create_node('n')` then `SELECT node_id FROM Graph_KG.nodes WHERE node_id=?` returns one row)
- [X] T008 [P] Integration tests in `tests/integration/test_214_drop_graph.py`: `create_node('a', graph='g')`, `create_edge('a', 'R', 'a', graph='g')`, `drop_graph('g')` removes all three (node, label? edge); `nodes` and `rdf_edges` default graph unchanged; `drop_graph` on non-existent graph returns 0 and raises no error

### Implementation — Phase A

- [X] T009 Add migration function `add_graph_id_to_nodes(cursor)` to `iris_vector_graph/schema.py`: **(1)** `ALTER TABLE Graph_KG.nodes ADD COLUMN graph_id VARCHAR(256) %EXACT NOT NULL DEFAULT ''` — DDL auto-commits in IRIS; swallow "already has" error. **(2–3)** Inside one DML transaction: `UPDATE Graph_KG.nodes SET graph_id = p.val FROM Graph_KG.rdf_props p WHERE ...` then `DELETE FROM Graph_KG.rdf_props WHERE "key" = '__graph'`; commit. **(4–7)** Inside a second transaction: `CREATE TABLE Graph_KG.nodes_new (..., PRIMARY KEY (node_id, graph_id), CONSTRAINT uq_nodes_nodeid UNIQUE (node_id))`; `INSERT INTO nodes_new SELECT node_id, graph_id, created_at FROM nodes`; `DROP TABLE nodes`; attempt `RENAME TABLE Graph_KG.nodes_new TO nodes` — if IRIS does not support RENAME, drop/recreate the five FK constraints (`rdf_labels.fk_labels_node`, `rdf_edges.fk_edges_source`, `rdf_edges.fk_edges_dest`, `kg_NodeEmbeddings.fk_emb_node`, `kg_NodeEmbeddings_optimized.fk_emb_node_opt`) on the renamed table; verify with `SELECT COUNT(*) FROM Graph_KG.nodes`. Guard steps 4–7 with an existence check for the compound PK before running; rollback the second transaction on any error.
- [X] T010 Wire `add_graph_id_to_nodes` into `iris_vector_graph/schema.py::ensure_indexes()` after the existing `update_spo_unique_constraint` call; return migration counts in the `ensure_indexes()` dict
- [X] T011 Update `iris_vector_graph/schema.py::get_base_schema_sql()` `nodes` table DDL to include `graph_id VARCHAR(256) %EXACT NOT NULL DEFAULT ''`, PK `(node_id, graph_id)`, and `CONSTRAINT uq_nodes_nodeid UNIQUE (node_id)` for fresh installs
- [X] T012 Update `iris_vector_graph/_engine/nodes_edges.py::create_node()`: write `graph_id = graph or ''` to the `INSERT INTO Graph_KG.nodes (node_id, graph_id)` statement; remove the `__graph` pseudo-property write (FR-019)
- [X] T013 Update `iris_vector_graph/_engine/nodes_edges.py::drop_graph()`: extend to also DELETE `rdf_labels WHERE s IN (SELECT node_id FROM nodes WHERE graph_id=?)`, then `rdf_props WHERE s IN (...)`, then `kg_NodeEmbeddings WHERE id IN (...)`, then `rdf_edges WHERE graph_id=?`, then `nodes WHERE graph_id=?`; return combined deleted count; wrap in transaction
- [X] T014 Update `iris_vector_graph/schema.py` bulk-insert node template for `bulk_create_nodes` to include `graph_id`; update the corresponding `WHERE NOT EXISTS` guard to use `(node_id, graph_id)` as the unique key
- [X] T015 Deploy updated Python and re-run phase gate: `scripts/enterprise-container.sh tcp-deploy`; run `tests/integration/test_214_schema_migration.py` and `tests/integration/test_214_drop_graph.py` until green

**Checkpoint — Phase A**: `initialize_schema()` migration passes idempotency test; `create_node(graph='g')` stores `graph_id='g'`; `drop_graph` deletes nodes.

---

## Phase 3: Foundational — ^KG Layout (Phase B)

**Purpose**: Change `^KG("out", 0, s, p, o)` → `^KG("out", graph, 0, s, p, o)` across 14 ObjectScript classes and 3 Python files. This is the largest mechanical change in the spec. The `BuildKG`/`BuildNKG` rebuild must iterate the graph subscript correctly and the merged-view must still work.

**⚠️ CRITICAL**: 14 ObjectScript classes touched. Run the guardrails skill before each. Arno cache must be invalidated (NKG version bump). Temporal shadow writes the `''` sentinel. A missed site silently returns wrong adjacency — the grep tasks below are mandatory.

### Unit tests — Phase B (write first, must fail)

- [X] T016 [P] Unit tests in `tests/unit/test_214_named_graphs.py::TestAdjacencyLayout`: with a mocked `iris_obj`, `WriteAdjacency('a','R','b','1.0', 'g')` calls `Set ^KG("out", 'g', 0, 'a', 'R', 'b')` (verify via mock subscriber or string check); `WriteAdjacency('a','R','b','1.0', '')` writes to `''` subscript; `DeleteAdjacency('a','R','b', 'g')` kills the `'g'` subscript entry; Python `create_edge('a','R','b', graph='g')` passes `'g'` as graph to `WriteAdjacency`; `create_edge('a','R','b')` passes `''`

### E2E/integration tests — Phase B (write first, must fail)

- [X] T017 [P] Integration tests in `tests/integration/test_214_adjacency_graph.py`: create edges in `umls` and `go` graphs sharing node identifiers; after `engine.sync()`, `degree_centrality(graph='umls')` equals manual edge count in umls only; `degree_centrality()` (no graph filter) = sum of both; `get_edges_in_window` or simple BFS scoped to `umls` returns only umls edges; merged-view BFS returns all; `BuildKG` followed by `BuildNKG` preserves per-graph counts; Arno NKG version is bumped after `BuildNKG`

### Implementation — Phase B

- [X] T018 Before any `.cls` edits: run `skill(action="describe")` for `objectscript-guardrails`; confirm checklist from T002 is current
- [X] T019 Update `iris_src/src/Graph/KG/EdgeScan.cls`: add `graph As %String = ""` param to `WriteAdjacency`, `DeleteAdjacency`, `BulkDeleteAdjacency`; change all `^KG("out", 0, ...)` writes to `^KG("out", graph, 0, ...)`; change all `^KG("in", 0, ...)` writes to `^KG("in", graph, 0, ...)`; change `$Increment ^KG("deg", s)` to `$Increment ^KG("deg", graph, s)`; change `$Increment ^KG("degp", s, p)` to `$Increment ^KG("degp", graph, s, p)`; update `DeleteAdjacency` `Kill` targets accordingly; update `MatchEdges` `$Order` chains to accept optional graph subscript (default `''` for merged view iterating all)
- [X] T020 Update `iris_src/src/Graph/KG/TraversalBuild.cls` `BuildKG`: change all `$Order ^KG("out", 0, ...)` to `$Order ^KG("out", graph, 0, ...)` with outer graph loop; change `Set ^KG("out", 0, ...)` writes to `Set ^KG("out", graph, 0, ...)`; same for `"in"`, `"deg"`, `"degp"`; update `Kill ^KG("deg")` to `Kill ^KG("deg")` (unchanged — kills full subtree, correct); update `BuildNKG` `$Order` chains; `$Increment ^NKG("$meta","version")` (bump to invalidate Arno cache); update `BackfillDegp` and `Build2HopStats` $Order chains
- [X] T021 [P] Update `iris_src/src/Graph/KG/TraversalBFS.cls` all `$Order`/`$Get` on `^KG("out", 0, ...)`/`^KG("in", 0, ...)` to use graph subscript; add optional `graph As %String = ""` param to public BFS methods; when `graph=''` iterate all graph subscripts (merged view); when non-empty use fixed subscript
- [X] T022 [P] Update `iris_src/src/Graph/KG/TraversalPaths.cls` — all 10 `$Order`/`$Get` sites on `^KG("out", 0, ...)`/`^KG("in", 0, ...)` to use graph subscript (same pattern as T021)
- [X] T023 [P] Update `iris_src/src/Graph/KG/TraversalKHop.cls` — all 18 `$Order` sites; add graph param to public KHop methods
- [X] T024 [P] Update `iris_src/src/Graph/KG/PageRank.cls` — 4 `$Order` sites
- [X] T025 [P] Update `iris_src/src/Graph/KG/Centrality.cls` — 7 `$Order` sites
- [X] T026 [P] Update `iris_src/src/Graph/KG/Algorithms.cls` — 10 `$Order` sites
- [X] T027 [P] Update `iris_src/src/Graph/KG/Subgraph.cls` — 7 `$Order`/`$Get` sites
- [X] T028 [P] Update `iris_src/src/Graph/KG/GraphIndex.cls` `InsertIndex`/`DeleteIndex`/`UpdateIndex` (undeployed but must stay consistent) — 4 write sites and 2 kill sites
- [X] T029 Update `iris_src/src/Graph/KG/TemporalIndex.cls` `InsertEdge` and `BulkInsert`: change `Set ^KG("out", 0, source, predicate, target)` to `Set ^KG("out", '', 0, source, predicate, target)` (default graph sentinel `''`); same for `^KG("in", ...)` and `^KG("deg", ...)`. When `graph=` is supplied to `InsertEdge`, write to that graph subscript.
- [X] T030 Update `iris_src/src/Graph/KG/LedgerApply.cls` (spec 213): change all `^KG("out", 0, ...)` and `^KG("in", 0, ...)` writes (lines ~452-453, ~500-501) to call `WriteAdjacency` with the graph param from the operation context
- [X] T031 Run grep verification across all ObjectScript: `grep -n '"out", 0\|"in", 0\|"deg", s\|"degp", s' iris_src/src/Graph/KG/*.cls`; must return zero hits after all edits above. Fix any remaining occurrences.
- [X] T032 Update `iris_vector_graph/_engine/nodes_edges.py`: pass `graph or ''` as the graph argument to `WriteAdjacency`, `DeleteAdjacency`, and `BulkDeleteAdjacency` call sites; update `create_edge` to pass graph to `WriteAdjacency`
- [X] T033 Update `iris_vector_graph/stores/lazy_kg.py`: change all `nextSubscript(False, "^KG", "out", 0, ...)` and `"^KG", "in", 0, ...` calls to insert the graph subscript before `0`; add a `graph: str = ""` parameter to all public methods that iterate adjacency; empty string = merged view (iterate all graph subscripts via outer loop); non-empty = fixed graph
- [X] T034 Update `iris_vector_graph/stores/arno_bridge.py`: change all `nextSubscript(False, "^KG", "out", 0, ...)` and `"^KG", "in", 0, ...` calls to insert graph subscript; update all hard-coded `^KG("out",0,...)` strings in embedded ObjectScript literals to `^KG("out",graph,0,...)`; run grep to verify: `grep -n '"out",0\|"in",0\|"out", 0\|"in", 0' iris_vector_graph/stores/arno_bridge.py` must return zero hits after edits
- [X] T035 [P] Update `iris_vector_graph/_engine/admin.py`: change Native API calls that read `^KG("out")` to include the graph subscript; update `isDefined` and `get`/`orderAll` calls
- [X] T036 [P] Update `iris_vector_graph/_engine/snapshot.py:402`: change `[["out", 0], ["in", 0]]` to `[["out"], ["in"]]` so all graph subscripts are exported
- [X] T037 Deploy and compile: `scripts/enterprise-container.sh tcp-deploy`; fix compile errors; run grep assertions from T031 and T034 against live container to confirm layout is correct
- [X] T038 Run Phase B E2E gate: `tests/integration/test_214_adjacency_graph.py` until green; also re-run `tests/integration/test_214_schema_migration.py` and `tests/integration/test_214_drop_graph.py` to confirm no regressions

**Checkpoint — Phase B**: Per-graph adjacency, degree, BFS, and centrality correct; merged-view traversal unchanged; Arno version bumped.

---

## Phase 4: User Story 2 — Graph-Scoped Edge Deletion (Priority: P1)

**Goal**: `delete_edge(s, p, o)` deletes only the default-graph row; `delete_edge(s, p, o, graph='g')` deletes only graph `g`; `delete_edge(s, p, o, all_graphs=True)` restores old cross-graph deletion.

**Independent Test**: Create `(A)-[R]->(B)` in both `umls` and `go`; call `delete_edge(A, R, B, graph='umls')`; assert `umls` row gone and `go` row present.

### Unit tests — Phase 4 (write first, must fail)

- [X] T039 [P] [US2] Unit tests in `tests/unit/test_214_named_graphs.py::TestDeleteEdgeScoping`: `delete_edge(s, p, o)` generates `WHERE ... AND graph_id = ''`; `delete_edge(s, p, o, graph='g')` generates `WHERE ... AND graph_id = 'g'`; `delete_edge(s, p, o, all_graphs=True)` generates `WHERE s=? AND p=? AND o_id=?` with no graph filter; `all_graphs=False, graph='g'` with no matching row returns `False`

### E2E/integration tests — Phase 4 (write first, must fail)

- [X] T040 [P] [US2] Integration tests in `tests/integration/test_214_delete_edge_scoped.py` for US2 scenarios 1–4: two edges same triple different graphs; `delete_edge(A, R, B, graph='umls')` removes only umls; `delete_edge(A, R, B)` on default-graph edge works (backward compat); `delete_edge(A, R, B, all_graphs=True)` removes both; adjacency index consistent after each deletion

### Implementation — Phase 4

- [X] T041 [US2] Update `iris_vector_graph/_engine/nodes_edges.py::delete_edge()`: add `graph: Optional[str] = None` and `all_graphs: bool = False` params; when `all_graphs=True` use old WHERE clause; when `graph` is not None use `AND graph_id = ?` with `graph`; when both False/None use `AND graph_id = ''` (default graph); pass graph to `DeleteAdjacency`; update docstring with migration note
- [X] T042 [US2] Update `iris_vector_graph/store_protocol.py` and `iris_vector_graph/stores/iris_sql_store.py::delete_edges()` to accept and pass through the new params; log a migration warning when `delete_edge(s,p,o)` would have deleted rows in non-default graphs (help callers find code that needs `all_graphs=True`)
- [X] T042a [US2] Verify `iris_vector_graph/stores/iris_sql_store.py::write_nodes()`: the INSERT uses `graph_id` column — confirm it writes `''` for default-graph nodes and passes the supplied `graph_id` when `graph=` is given; if no graph param exists on `write_nodes`, add it with default `''` to satisfy FR-017
- [X] T043 [US2] Run Phase 4 E2E gate: `tests/integration/test_214_delete_edge_scoped.py` until green

**Checkpoint — US2 complete.** Graph-scoped deletion works; cross-graph deletion opt-in with `all_graphs=True`.

---

## Phase 5: User Story 3 — Graph-Aware Adjacency Index (Priority: P1)

**Goal**: BFS, centrality, and algorithms scoped by `graph=` parameter return only that graph's edges. Graph-filtered `degree_centrality(graph='umls')` equals manual count. This is the E2E validation of Phase B.

**Independent Test**: After Phase B, run `degree_centrality(graph='umls')` with edges in two graphs; assert result equals umls-only count.

### Unit tests — Phase 5 (write first, must fail)

- [X] T044 [P] [US3] Unit tests in `tests/unit/test_214_named_graphs.py::TestGraphAwareAlgorithms` with mocked adjacency: `degree_centrality(graph='umls')` passes graph filter to the underlying `_iris_obj` call; merged-view call (no graph) uses outer `$Order` over all graphs; `BuildKG` and `BuildNKG` write per-graph subscripts

### E2E/integration tests — Phase 5 (write first, must fail)

- [X] T045 [P] [US3] Integration tests in `tests/integration/test_214_adjacency_graph.py::TestGraphAwareAlgorithms`: `degree_centrality(graph='umls')` returns result matching manual count; `degree_centrality()` returns merged count; same for `betweenness_centrality`; BFS path query scoped to `umls` finds only umls edges; `drop_graph('umls')` followed by `sync()` removes umls from index; merged-view traversal still correct after drop

### Implementation — Phase 5

- [X] T046 [US3] Wire the `graph` parameter from Python algorithm methods (`degree_centrality`, `betweenness_centrality`, `closeness_centrality`, `eigenvector_centrality`, `leiden_community`, BFS methods) in `iris_vector_graph/_engine/algorithms.py` and `iris_vector_graph/stores/iris_sql_store.py` through to the ObjectScript class method calls; ObjectScript methods already accept the graph param from Phase B
- [X] T047 [US3] Run Phase 5 E2E gate: `tests/integration/test_214_adjacency_graph.py` full suite until green

**Checkpoint — US3 complete.** Multi-tenant graph isolation works for all traversal and algorithm operations.

---

## Phase 6: User Story 4 — Cypher CREATE and MERGE Target Named Graphs (Priority: P2)

**Goal**: `USE GRAPH 'staging' CREATE (n:Device {node_id:'x'})` inserts `graph_id='staging'`; `MERGE` matches in graph scope; CREATE edge in graph context gets `graph_id`. New graph-scoped direction-symmetry gate test passes.

**Independent Test**: `USE GRAPH 'staging' CREATE (n:Device {node_id:'sensor-1'})`; assert `nodes` row has `graph_id='staging'` and no default-graph row.

### Unit tests — Phase 6 (write first, must fail)

- [X] T048 [P] [US4] Unit tests in `tests/unit/test_214_named_graphs.py::TestCypherGraphTargeting`: `_create_node_literal` with non-empty `context.graph_context` emits `INSERT INTO Graph_KG.nodes (node_id, graph_id)` with the graph value; `_create_node_literal` with no context emits `INSERT INTO Graph_KG.nodes (node_id, graph_id)` with `''`; `translate_merge_clause` with graph context adds `graph_id = ?` to the NOT EXISTS guard; CREATE edge with graph context includes `graph_id` in the INSERT

### E2E/integration tests — Phase 6 (write first, must fail)

- [X] T049 [P] [US4] Integration tests in `tests/integration/test_214_cypher_create_graph.py` for US4 scenarios 1–4: `USE GRAPH 'staging' CREATE (n:D {node_id:'x'})` stores `graph_id='staging'`; default-graph CREATE stores `graph_id=''`; `MERGE` in graph scope matches in scope; `MERGE` in graph scope does not match a node in a different graph; CREATE edge in `USE GRAPH 'g'` stores `graph_id='g'`
- [X] T050 [P] [US4] New Principle VII graph-scoped direction-symmetry test in `tests/integration/test_214_cypher_create_graph.py::test_214_direction_symmetry_graph_scope`: create edges only in graph `g`; assert `USE GRAPH 'g' MATCH (a)-[:R]->(b) RETURN a.node_id, b.node_id` equals `USE GRAPH 'g' MATCH (b)<-[:R]-(a) RETURN a.node_id, b.node_id` against a live database with edges in both `g` and the default graph

### Implementation — Phase 6

- [X] T051 [US4] Update `iris_vector_graph/cypher/translator.py::_create_node_literal` (`translator.py:3501`): change `INSERT INTO Graph_KG.nodes (node_id)` to `INSERT INTO Graph_KG.nodes (node_id, graph_id)`; add `context.graph_context or ''` as the second bound parameter; update the NOT EXISTS guard to also check `graph_id = ?`
- [X] T052 [US4] Update `iris_vector_graph/cypher/translator.py::_create_node_from_alias` (`translator.py:3573`): same injection as T051 for the alias-based CREATE path
- [X] T053 [US4] Update `iris_vector_graph/cypher/translator.py::translate_merge_clause` and `_merge_pattern_existence_sql` (`translator.py:4097–4148`): add `graph_id = ?` condition to the NOT EXISTS guard when `context.graph_context` is set; add `graph_id` to the merge INSERT
- [X] T054 [US4] Update the Cypher CREATE edge paths in `iris_vector_graph/cypher/translator.py` (`translator.py:3690–3695, 3734`): include `graph_id` in the `INSERT INTO rdf_edges` when `context.graph_context` is set; use `''` when no context (existing behaviour)
- [X] T055 [US4] Run Phase 6 E2E gate: `tests/integration/test_214_cypher_create_graph.py` until green (including T050 direction-symmetry test); Principle VII satisfied

**Checkpoint — US4 complete.** Cypher DML writes to named graphs; Principle VII gate passes.

---

## Phase 7: User Story 1 — Materialize a Ledger Reconstruction into a Named Graph (Priority: P1)

**Goal**: `import_graph_ndjson(path, graph='snapshot:H4')` imports all nodes and edges from a spec-213 reconstruction NDJSON with the given `graph_id`; the default view is unchanged; `drop_graph('snapshot:H4')` cleans up.

**Independent Test**: Export a reconstruction to NDJSON, import with `graph='snapshot:H4'`, assert node count matches reconstruction's `GraphState`.

### Unit tests — Phase 7 (write first, must fail)

- [X] T056 [P] [US1] Unit tests in `tests/unit/test_214_named_graphs.py::TestImportNdjsonGraph`: `import_graph_ndjson(path, graph='g')` creates nodes with `graph_id='g'`; `import_graph_ndjson(path)` (no graph) creates nodes with `graph_id=''`; `type:"node"` and `type:"rel"` lines (spec 213 format) are both handled; `stmt_id` field in rel lines is accepted and ignored

### E2E/integration tests — Phase 7 (write first, must fail)

- [X] T057 [P] [US1] Integration tests in `tests/integration/test_214_import_ndjson_graph.py` for US1 scenarios 1–4: export reconstruction NDJSON, `import_graph_ndjson(path, graph='snapshot:H1')` creates correct node/edge count; `USE GRAPH 'snapshot:H1' MATCH (n) RETURN count(n)` equals expected; default graph unchanged; `drop_graph('snapshot:H1')` removes only the snapshot graph; `verify()` (ledger) reports ledger head unchanged

### Implementation — Phase 7

- [X] T058 [US1] Update `iris_vector_graph/_engine/nodes_edges.py::import_graph_ndjson()` (via `_engine/snapshot.py` call): add `graph: Optional[str] = None` parameter; when set, pass `graph` to every `create_node` and `create_edge` call within the import loop
- [X] T059 [US1] Run Phase 7 E2E gate: `tests/integration/test_214_import_ndjson_graph.py` until green

**Checkpoint — US1 complete (MVP boundary)**. Spec-213 reconstruction can be materialized into a named graph.

---

## Phase 8: User Story 5 — Existing Callers Observe No Change (Priority: P1)

**Goal**: Full existing test suite passes with no changes after `initialize_schema()` migration; SC-005 timing within 5%.

**Independent Test**: Run the entire existing unit and integration suite; compare pass rate and median runtime to pre-214 baseline.

### E2E/integration tests — Phase 8 (write first, must fail)

- [X] T060 [P] [US5] Integration tests in `tests/integration/test_214_node_graph_dim.py::TestBackwardCompatibility`: `create_node('n1')` (no graph) followed by `SELECT node_id, graph_id FROM Graph_KG.nodes WHERE node_id=?` returns `graph_id=''`; `execute_cypher("MATCH (n {node_id:'n1'}) RETURN n")` returns the node; bulk-create / bulk-delete with no graph param behaves identically to pre-214; `create_edge` with no graph writes `graph_id=NULL` on the edge row (unchanged); `delete_edge(s,p,o)` on a default-graph edge works

### Implementation — Phase 8

- [X] T061 [US5] Run the full existing unit suite with no test changes: `.venv/bin/pytest tests/unit/ -q --ignore=tests/unit/test_api_security.py --ignore=tests/unit/test_bolt_relationship_encoding.py --ignore=tests/unit/test_bolt_server.py --ignore=tests/unit/test_fhir_event_sidecar.py --ignore=tests/unit/test_module_coverage.py --ignore=tests/unit/tck/`; record baseline median runtime in `specs/214-named-graphs-for-nodes/plan.md` Risks; target within 5% of pre-214 baseline (SC-005)
- [X] T062 [US5] Run the full existing integration suite (excluding known driver-segfault files): `.venv/bin/pytest tests/integration/ -q --ignore=tests/integration/test_cypher_multi_type.py --ignore=tests/integration/test_cypher_rd.py`; any new failures are regressions and must be fixed before proceeding
- [X] T063 [US5] Run Phase 8 E2E gate: `tests/integration/test_214_node_graph_dim.py::TestBackwardCompatibility` until green

**Checkpoint — US5 complete.** Existing callers unaffected; compatibility regression test passes.

---

## Phase 9: Polish, Docs, Release

**Purpose**: Version bump, CHANGELOG, admin guide, schema doc, git commit.

- [X] T063a Measure SC-007 performance: for each of `create_node(graph='g')`, `delete_edge(A, R, B, graph='g')`, and `import_graph_ndjson(path, graph='g')`, run 20 iterations at equivalent row counts and compare against the no-graph counterpart; assert each is within 2× the no-graph median latency (SC-007); record results in `specs/214-named-graphs-for-nodes/plan.md` Performance Results section
- [X] T064 [P] Add `CHANGELOG.md` v2.17.0 entry: node graph dimension (FR-001–005), `delete_edge` `all_graphs=` param (FR-006/007, one breaking change), extended `drop_graph` (FR-008), `^KG` graph subscript layout (FR-009–011), Cypher CREATE/MERGE graph injection (FR-012–014), `import_graph_ndjson` `graph=` param (FR-015–016); note schema-change approval; note p4 confirmation that `DROP PRIMARY KEY` is unsupported → table recreation path. Bump `pyproject.toml` version to `2.17.0`; include a CHANGELOG note that `BulkLoader` remains a BYPASS path: its `%NOINDEX %NOCHECK` writes do not receive a `graph_id` column and callers must call `sync()` afterward; lint + prettier
- [X] T065 [P] Update `docs/ADMIN_GUIDE.md` §8 Backup & Restore: add `graph_id` column to the nodes description; note that `drop_graph` now deletes nodes too; add migration note about `__graph` pseudo-property rows; lint + prettier
- [X] T066 [P] Update `docs/architecture/ACTUAL_SCHEMA.md`: update nodes DDL to show `graph_id` and new PK; update `^KG` layout section to show `^KG("out", graph, 0, s, p, o)`; lint + prettier
- [X] T067 [P] Update `docs/architecture/ARCHITECTURE.md` if the "nodes are global" statement exists there; change to "nodes have a graph dimension; default graph uses empty-string sentinel"; lint + prettier
- [X] T068 Add the Principle VII direction-symmetry gate confirmation to `tests/integration/test_cypher_advanced.py` docstring: note that spec-214 adds a graph-scoped variant in `test_214_cypher_create_graph.py`; verify the existing `test_integration_direction_symmetry_optional_match` still passes
- [X] T069 Run two-phase coverage: (1) `.venv/bin/python -m coverage run --source=iris_vector_graph -m pytest tests/unit/ [same ignores as T061] -q -p no:warnings`; (2) `.venv/bin/python -m coverage run --append --source=iris_vector_graph -m pytest tests/integration/ -q -p no:warnings --ignore=tests/integration/test_cypher_multi_type.py --ignore=tests/integration/test_cypher_rd.py`; (3) `.venv/bin/python -m coverage report --fail-under=89`; fix if below 89%
- [X] T070 Walk `PRE_RELEASE_CHECKLIST.md` §1–§8; record sign-off table for v2.17.0; commit on branch `214-named-graphs-for-nodes` with message `feat(nodes): v2.17.0 — named-graph dimension for nodes, graph-scoped delete_edge, ^KG layout, Cypher CREATE/MERGE graph targeting (spec 214)` (no AI attribution; do not push)

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: No dependencies.
- **Phase A (Schema, T005–T015)**: Depends on Setup. Gates Phase B, C, D, E. **No user story phase can begin until T015 (E2E gate) passes.**
- **Phase B (^KG layout, T016–T038)**: Depends on Phase A. Gates Phase F (compatibility).
- **Phase C (delete_edge, T039–T043)**: Depends on Phase A. Can run in parallel with Phase B after Phase A gate passes.
- **Phase D (Cypher, T048–T055)**: Depends on Phase A. Can run in parallel with B and C.
- **Phase E (import + US1, T056–T059)**: Depends on Phase A and D (Cypher CREATE needed for quickstart).
- **Phase F (compatibility, T060–T063)**: Depends on Phases B, C, D, E all complete.
- **Polish (T064–T070)**: Depends on Phase F.

### User Story → Phase Mapping

| Story | Priority | Phase | Gate |
| --- | --- | --- | --- |
| US2 Graph-scoped deletion | P1 | Phase 4 (C) | T043 |
| US3 Graph-aware adjacency | P1 | Phase 5 (B E2E) | T047 |
| US4 Cypher CREATE/MERGE | P2 | Phase 6 (D) | T055 |
| US1 Reconstruction materialization | P1 | Phase 7 (E) | T059 |
| US5 Backward compatibility | P1 | Phase 8 (F) | T063 |

US2, US3, US4, US1 all depend on Phase A. US3 is the E2E validation of Phase B. US5 validates the whole stack.

### Parallel Opportunities

- T005, T006, T007, T008 (Phase A unit+E2E writing): fully parallel.
- T019–T030 (ObjectScript class edits): T021–T028 can run in parallel once T019 (EdgeScan new signature) is done; T020 (TraversalBuild) depends on T019 signature.
- T033, T034, T035, T036 (Python file edits): all parallel after T019 gives the graph parameter.
- T039–T040 (Phase C unit+E2E writing): parallel with Phase B implementation.
- T048–T050 (Phase D unit+E2E writing): parallel with Phase B and C.
- T064–T068 (Polish doc tasks): all parallel.

---

## Parallel Example: Phase B ObjectScript

```bash
# These run in parallel after T019 (EdgeScan new signature) is deployed:
Task T021: "Update iris_src/src/Graph/KG/TraversalBFS.cls"
Task T022: "Update iris_src/src/Graph/KG/TraversalPaths.cls"
Task T023: "Update iris_src/src/Graph/KG/TraversalKHop.cls"
Task T024: "Update iris_src/src/Graph/KG/PageRank.cls"
Task T025: "Update iris_src/src/Graph/KG/Centrality.cls"
Task T026: "Update iris_src/src/Graph/KG/Algorithms.cls"
Task T027: "Update iris_src/src/Graph/KG/Subgraph.cls"
```

---

## Implementation Strategy

### MVP First (US2 + US5 = correctness fix + no regression)

1. Setup (Phase 1) → Schema + drop_graph (Phase A) → delete_edge scoping (Phase C) → compatibility (Phase F).
2. This fixes the data-safety bug (US2) and confirms nothing breaks. Deliverable without the adjacency layout change.

### Full Delivery Order

1. Setup → Phase A → Phase B (^KG) → Phase C (delete_edge) → Phase D (Cypher) → Phase E (import) → Phase F (compat) → Polish.

### Notes

- The `^KG` layout change (Phase B, T018–T037) is the highest-risk mechanical change. Do T031 (grep verification) before T037 (deploy). Run the adjacency E2E test immediately after deploy.
- The `arno_bridge.py` embedded ObjectScript strings (T034) must be updated as Python code, not just in the ObjectScript deploy. Grep T034 is mandatory.
- The `delete_edge` breaking change (T041) is documented in T064 (CHANGELOG). Consider adding a log-level warning (not an error) in T042 when the default-graph path finds no row but named-graph rows exist — this helps callers identify code that needs `all_graphs=True`.
- Do not push to remote until Tom explicitly says so.
