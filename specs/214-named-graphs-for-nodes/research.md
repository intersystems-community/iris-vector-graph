<!-- markdownlint-disable MD013 -->

# Research: Named Graphs for Nodes

**Phase 0 output for** `/speckit.plan` on branch `214-named-graphs-for-nodes` (2026-09-06).
Every finding is grounded in code inspection of `main` at the time of spec 213 completion (`ad5c801`).

## R1 — IRIS SQL schema migration for the nodes PK change

**Decision**: The `nodes` table must be recreated, not altered in place. A `UNIQUE(node_id)` constraint is added at the same time to keep the five existing single-column FKs valid.

**Findings (from schema/BuildKG research agent)**:

1. `ALTER TABLE ... ADD COLUMN` on a live table works in IRIS SQL. The existing `add_graph_id_column` migration at `schema.py:364-374` does exactly this for `rdf_edges`. A `NOT NULL DEFAULT ''` variant is supported.
2. IRIS SQL does **not** support `ALTER TABLE ... DROP PRIMARY KEY` or `ALTER TABLE ... ADD PRIMARY KEY`. The only successful constraint-alter examples in this codebase are for FK and UNIQUE (e.g., `update_spo_unique_constraint` at `schema.py:322-335`). PK replacement on `nodes` requires table recreation.
3. The five single-column FKs (`rdf_labels`, `rdf_props` via implied s-column, `rdf_edges.s`, `rdf_edges.o_id`, `kg_NodeEmbeddings.id`) all reference `Graph_KG.nodes(node_id)`. After the PK becomes `(node_id, graph_id)`, these FKs remain valid **only** if `node_id` retains its own `UNIQUE` constraint. The plan MUST add `CONSTRAINT uq_nodes_nodeid UNIQUE (node_id)` to the recreated table so all five FKs continue to work with no changes to dependent tables.
4. `initialize_schema()` swallows "already exists" errors for `CREATE TABLE` statements, so existing tables are not touched by the base DDL pass. The migration path runs through `ensure_indexes()`. The `nodes` table PK change requires a new named migration function (parallel to `add_graph_id_column` for `rdf_edges`) that recreates the table, copies data, and re-establishes the constraints.

**Migration sequence (plan must implement)**:

1. `ALTER TABLE Graph_KG.nodes ADD COLUMN graph_id VARCHAR(256) %EXACT NOT NULL DEFAULT ''` — adds the column with sentinel default.
2. `UPDATE Graph_KG.nodes SET graph_id = COALESCE((SELECT val FROM Graph_KG.rdf_props WHERE s = node_id AND "key" = '__graph'), '')` — migrates `__graph` pseudo-property values.
3. `DELETE FROM Graph_KG.rdf_props WHERE "key" = '__graph'` — removes the pseudo-property rows.
4. Recreate the table with the new PK and `UNIQUE(node_id)`. Because FKs in IRIS are stored as index-level metadata on the referencing table, existing FK constraints on dependent tables remain syntactically valid after the referenced PK changes, provided the `UNIQUE(node_id)` constraint satisfies the FK requirement.
5. Create `Graph_KG.nodes_new` with the new schema (new PK + `UNIQUE(node_id)`);
   `INSERT INTO nodes_new SELECT node_id, '', created_at FROM nodes`;
   drop `nodes`; rename `nodes_new` → `nodes` (or recreate FKs if RENAME is unsupported).
   All steps after (1) should run inside a single IRIS transaction.
   **Updated 2026-09-06**: a search of the internal IRIS SQL unit tests
   found zero tests for `DROP PRIMARY KEY` or `DROP CONSTRAINT <pk>`. Table recreation
   is the **only confirmed safe path**. The `ADD PRIMARY KEY` DDL verb works on a
   table without a PK (DPV2619 test), but there is no supported path to drop an
   existing PK in place.

The `ensure_indexes()` pattern is idempotent (swallows "already has" errors), so the migration must be guarded with an existence check (e.g., check for `graph_id` column on `nodes` before running).

**Alternatives considered**:

- Add `graph_id` to the existing `nodes` table as a new column and keep `node_id` as the sole PK, using a computed unique key `(node_id, graph_id)` as a secondary index. Rejected: gives no uniqueness guarantee for the per-graph node identity; FK semantics are cleaner with `node_id` as a stable unique anchor.

## R2 — ^KG("out", graph, 0, s, p, o) layout change blast radius

**Decision**: The `^KG("out", 0, s, p, o)` → `^KG("out", graph, 0, s, p, o)` layout change touches every layer of the adjacency stack. The plan must update all of them before any integration test can pass.

**Affected code (research agent enumeration)**:

*ObjectScript writes (must change subscript from `0` to `graph` arg):*

- `TraversalBuild.cls:51-52` (BuildKG main loop)
- `EdgeScan.cls:98-99` (WriteAdjacency)
- `EdgeScan.cls:119-120, 211-212` (DeleteAdjacency, BulkDeleteAdjacency)
- `GraphIndex.cls:69-70, 154-155` (InsertIndex, DeleteIndex — undeployed but must be consistent)
- `TemporalIndex.cls:28-29, 79-80` (temporal shadow)
- `LedgerApply.cls:452-453, 500-501` (spec 213)

*ObjectScript reads/iterations (must add graph subscript to $Order chains):*

- `TraversalBuild.cls` — 15+ $Order sites including BuildNKG, BackfillDegp, Build2HopStats
- `TraversalBFS.cls` — 9 $Order/$Get sites
- `TraversalPaths.cls` — 10 sites
- `TraversalKHop.cls` — 18 sites
- `PageRank.cls` — 4 sites
- `Centrality.cls` — 7 sites
- `Algorithms.cls` — 10 sites
- `Subgraph.cls` — 7 sites
- `EdgeScan.MatchEdges` — multiple $Order sites

*Python writes (must pass graph to WriteAdjacency):*

- `iris_vector_graph/_engine/nodes_edges.py` — `create_edge`, `delete_edge`, `BulkDeleteAdjacency` calls

*Python reads (must include graph subscript in Native API calls):*

- `iris_vector_graph/stores/lazy_kg.py` — 16+ `nextSubscript` calls on `"KG", "out", 0, ...` and `"KG", "in", 0, ...`
- `iris_vector_graph/stores/arno_bridge.py` — 20+ `nextSubscript` calls plus embedded ObjectScript strings referencing `^KG("out",0,...)`
- `iris_vector_graph/_engine/admin.py` — 4 Native API calls
- `iris_vector_graph/_engine/snapshot.py:402` — `[["out", 0], ["in", 0]]` subscript prefix list

*Kill list in BuildKG* must be updated: `Kill ^KG("out")` currently kills all graph subscripts, which is the desired behaviour after the layout change (equivalent scope). Verify this during implementation.

**Critical: Arno adjacency cache**. `NKGAccelLoader` caches adjacency keyed on `^NKG("$meta","version")`. After the `^KG` layout change, any existing Arno cache will be stale. The plan must bump the NKG version in BuildKG so cached adjacency is invalidated on first use.

**Simpler alternative** (considered, rejected): Keep `^KG("out", 0, s, p, o)` as the merged/default-graph view and add `^KG.G("out", graph, s, p, o)` as a parallel structure for named graphs. Rejected because: (a) every traversal algorithm now has two possible call paths; (b) the `^KG` kill list in BuildKG would miss the parallel global; (c) spec 213's `LedgerApply.cls` already writes `^KG("out", 0, s, p, o)` and would need a parallel write too.

**Note on ^KG("deg") and ^KG("degp")**:

Degree counters are keyed by `s` alone today. After the layout change they must be keyed by `(graph, s)` to give per-graph degree. This is the same scope of change as the out/in subscripts. All sites writing `$Increment ^KG("deg", s)` and `$Increment ^KG("degp", s, p)` must add a graph dimension.

## R3 — Cypher translator CREATE/MERGE graph injection

**Decision**: The translator currently writes neither `graph_id` on nodes nor on edges during `CREATE`/`MERGE`. Both need to be added when `context.graph_context` is non-empty. Two injection points:

1. **`_create_node_literal`** (`translator.py:3501`): `INSERT INTO nodes (node_id)` must become `INSERT INTO nodes (node_id, graph_id)` with the graph_context value (or `''` for the default graph). The `context.graph_context` variable is available at `translator.py:2878`.
2. **`_create_node_from_alias`** (`translator.py:3573`): similar extension.
3. **`translate_merge_clause`** (`translator.py:4097–4148`): the `_merge_pattern_existence_sql` NOT EXISTS check must include a `graph_id = ?` condition when graph context is active; the INSERT must include `graph_id`.
4. **CREATE edge path** (`translator.py:3690–3695, 3734`): `INSERT INTO rdf_edges (s, p, o_id)` must include `graph_id` when graph context is active. This already works at the Python API level (`create_edge(graph=...)`) but has never been wired through the Cypher path.

**Graph context availability**: `context.graph_context` is set before any clause handler runs (`translator.py:2878`), so all four injection points can read it.

**Principle VII gate**: The direction-symmetry test (`test_integration_direction_symmetry_optional_match`) asserts that bound-target OPTIONAL MATCH forms return identical rows. It does not involve `USE GRAPH`. The translator changes add a WHERE/INSERT column when `graph_context` is set; with no graph context active (the test's setup), the code path is untouched. The gate will pass without modification. A **new graph-specific direction-symmetry test** must be added: `USE GRAPH 'g' MATCH (a)-[:R]->(b)` and `USE GRAPH 'g' MATCH (b)<-[:R]-(a)` must return identical results. This is the P214-specific gate.

## R4 — drop_graph node deletion gap

**Decision**: `drop_graph` must be extended to also delete nodes (and cascade to labels, props) when spec 214 adds `graph_id` to `nodes`.

**Current** (`nodes_edges.py:825-839`): touches only `rdf_edges WHERE graph_id = ?`. Nodes with that graph_id are left in place.

**Required after spec 214**: Add in the same method (inside one transaction):

```sql
DELETE FROM Graph_KG.rdf_labels WHERE s IN (SELECT node_id FROM Graph_KG.nodes WHERE graph_id = ?)
DELETE FROM Graph_KG.rdf_props  WHERE s IN (SELECT node_id FROM Graph_KG.nodes WHERE graph_id = ?)
DELETE FROM Graph_KG.kg_NodeEmbeddings WHERE id IN (SELECT node_id FROM Graph_KG.nodes WHERE graph_id = ?)
DELETE FROM Graph_KG.nodes WHERE graph_id = ?
```

Note: `rdf_props` does not have an FK to `nodes`; the subselect is advisory. `rdf_labels` has an FK so the `nodes` delete must come after it. The ordering above is safe.

## R5 — WriteAdjacency / EdgeScan API extension

**Decision**: `Graph.KG.EdgeScan.WriteAdjacency(s, p, o, w)` must gain a `graph` parameter so callers can write to the correct subscript. Default `graph = ''` preserves backward compatibility.

New signature: `ClassMethod WriteAdjacency(s As %String, p As %String, o As %String, w As %String = "1.0", graph As %String = "")`.

Every caller in Python (`create_edge`, `LedgerApply.cls`) passes the graph. The merged-view reads in all traversal algorithms iterate the full `^KG("out")` subscript tree (unchanged behaviour when no graph filter is applied).

## R6 — Snapshot export list

`_engine/snapshot.py:402` passes `[["out", 0], ["in", 0]]` as subscript prefixes for `^KG`. After the layout change, the prefix becomes `[[]]` (export the whole `^KG("out")` tree) or `[["out"], ["in"]]`. The plan must update this to export all graph subscripts.

## R7 — Test container and fixtures

Primary container: `ivg-iris-enterprise` (host port 31972), default in `tests/conftest.py:12`. Constitution v1.2.0 governs. All integration tests use `iris_connection` fixture. Principle VII direction-symmetry test at `tests/integration/test_cypher_advanced.py::test_integration_direction_symmetry_optional_match` must pass after translator changes; a new graph-scoped variant must be added.

## R8 — ObjectScript checklist (recorded 2026-09-06)

Hard gate applied to every `.cls` in this feature:

- No `Quit value` inside For/While/Try — use `Return value`
- Postfix `Quit:cond=""` — NO spaces in condition, alone on its own line
- `$IsObject` check after every `%OpenId` before touching properties
- SQL table names: last dot is schema separator (`Graph_KG.nodes`, not `Graph.KG.nodes`); `<>` not `'=` inside SQL strings; `%INLIST` SQL-only
- `SQLCODE = 0` is success; check explicitly
- Left-to-right arithmetic: parenthesize everything
- Empty `$List` is `""`, not `$ListBuild()`
- `%Status`: `$$$OK`, `$$$ISERR`, `$$$ThrowOnError`; never return `$$$OK` after catching
- Transactions: `If $TLevel > 0 { TROLLBACK }` before any early exit; never `Return` inside open TSTART
- Never edit `Storage Default { ... }` by hand; compiler auto-maps
