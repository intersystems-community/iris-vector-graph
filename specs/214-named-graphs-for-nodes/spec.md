<!-- markdownlint-disable MD013 -->

# Feature Specification: Named Graphs for Nodes

**Feature Branch**: `214-named-graphs-for-nodes`
**Created**: 2026-09-06
**Status**: Draft
**Input**: User description: "Spec 214 — named graphs for nodes (iris-vector-graph repo)"

## Overview

Spec 053 made "nodes are global, relationships are graph-scoped" a deliberate decision. That design works for most single-tenant workloads but creates four concrete problems identified during the spec 213 implementation:

1. **No ledger reconstruction target**: Spec 213 deferred FR-037 in-database materialization because `nodes` has no `graph_id` column. A reconstruction NDJSON cannot be imported into a named graph without one.
2. **`delete_edge()` is graph-blind**: The method deletes every row matching `(s, p, o_id)` regardless of `graph_id`, silently removing edges from all named graphs when only one was intended.
3. **Adjacency interning ignores `graph_id`**: The integer adjacency index (`^NKG`) interns nodes without a graph dimension, so an edge `A→B` in graph `umls` and an edge `A→B` in graph `go` collapse to a single entry. Multi-tenant BFS and centrality give wrong answers.
4. **Cypher CREATE cannot target a named graph**: The translator never populates `graph_id` on new edges even when `USE GRAPH` is in scope, so every `CREATE` lands in the default (NULL) graph regardless of the graph context.

This feature resolves all four by giving nodes a real graph dimension, keeping the default graph exactly as it is today, and adding a `graph=` parameter to `delete_edge`.

### Scope statement

- Nodes gain an optional graph dimension. A node with no graph lives in the **default graph** (NULL graph_id). A node with a graph lives in that named graph. Both exist simultaneously in `Graph_KG.nodes`.
- Relationships gain no new schema column (they already have `graph_id`).
- The spec 213 ledger records are not rewritten; the reconstruction export format (type/node/rel NDJSON from FR-037) becomes the import path for materialization into a named graph.
- Existing callers that never pass `graph=` observe no behavioural change.

## Clarifications

### Session 2026-09-06

Pre-resolved from codebase inspection (spec 213 Clarification Q1, Assumption A1, spec 053 decisions). No user questions needed.

- Q: Does a node exist in exactly one graph or can it be in multiple? → A: A node identifier may exist independently in the default graph and in one or more named graphs, as spec 213 Clarification Q1 specifies. Node identity in the default graph is the node identifier alone. Node identity in a named graph is `(node_id, graph)`. These are independent entities; creating `pump-7` in graph `umls` does not conflict with `pump-7` in the default graph.
- Q: Does the spec 053 "nodes are global" rule change? → A: Yes, exactly as described in spec 213's deferred FR-037a. Spec 053 made nodes global as a simplification; this spec replaces that emulation with a first-class dimension. The `__graph` pseudo-property rows in `rdf_props` are migrated to the new column.
- Q: What is the migration strategy for `__graph` pseudo-property rows? → A: `initialize_schema()` migration adds the `graph_id` column to `nodes`, copies `__graph` values from `rdf_props` to `nodes.graph_id`, and deletes the `__graph` rows from `rdf_props`. Existing deployments get a one-time idempotent migration on next `initialize_schema()`.
- Q: How is the default graph represented in storage to enforce the uniqueness
  constraint without SQL NULL ambiguity? → A: Internally the default graph is
  stored as the empty string `''` in `nodes.graph_id`; the public API still
  accepts `None`/`NULL` for the default graph. A plain `UNIQUE(node_id,
  graph_id)` constraint then enforces the rule correctly. The `IS NULL` guard
  in the spec means the stored `''` sentinel.
- Q: Should labels and properties be global per identifier or graph-scoped?
  → A: Global per identifier. `rdf_labels` and `rdf_props` remain keyed by
  `node_id` alone; all graphs sharing an identifier share its labels and
  properties. No schema change to those tables. This is a deliberate design
  choice: labels describe what the node *is*, not which graph it appears in.
- Q: Should `kg_NodeEmbeddings` become graph-scoped (Assumption A9)? → A: No.
  Embeddings remain keyed by `node_id` alone; all named graphs sharing an
  identifier share its embedding row. `kg_NodeEmbeddings.graph_id` is out of
  scope. The plan MUST document this as a deliberate choice with the FK note.
- Q: What convention replaces the pre-214 cross-graph deletion behaviour?
  → A: A dedicated `all_graphs=False` keyword argument. Signature becomes
  `delete_edge(source, predicate, target, graph=None, all_graphs=False)`.
  `all_graphs=True` restores the old delete-across-all-graphs behaviour;
  `graph=None` (default) scopes to the default graph `''`. No sentinel string
  is needed and no graph name can collide.
- Q: Should `^KG("out"/"in"/"deg")` gain a graph dimension or be left
  as-is? → A: Add a graph subscript. New layout: `^KG("out", graph, 0, s, p, o)`
  where the default graph uses `''`. Named-graph traversal scans one subscript;
  merged-view traversal iterates all. The existing shard subscript (0) remains.
  Arno adjacency format changes and requires a new version bump and re-test.
  This is a schema change to globals and requires explicit approval per the
  constitution (same gate as the `nodes.graph_id` column).
- Q: Do the adjacency globals `^KG("out"/"in"/"deg")` need a graph dimension? → A: Yes — see Q2 in this session. The layout `^KG("out", graph, 0, s, p, o)` was chosen.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Materialize a Ledger Reconstruction into a Named Graph (Priority: P1)

A data scientist runs a spec-213 reconstruction to obtain the governed graph as it stood at revision H4, then imports it into a named graph `snapshot:H4` so they can query both the live graph and the historical snapshot simultaneously without altering the materialized view.

**Why this priority**: This was the entire reason spec 213's FR-037 materialization target was deferred to this spec. It is the primary user-visible capability unlocked by adding a node graph dimension.

**Independent Test**: Run a spec-213 `export_reconstruction(revision_id, path)`, import the NDJSON into a named graph, then run a Cypher `MATCH (n) WHERE graph = 'snapshot:H4' RETURN count(n)` and assert it equals the revision's node count.

**Acceptance Scenarios**:

1. **Given** a spec-213 ledger reconstruction NDJSON at revision H4, **When** `engine.import_graph_ndjson(path, graph='snapshot:H4')` is called, **Then** every node in the file exists in graph `snapshot:H4`, every relationship in the file has `graph_id = 'snapshot:H4'`, the default-graph nodes and relationships are unchanged, and the ledger head is unchanged.
2. **Given** node `pump-7` already exists in the default graph, **When** the same identifier is imported into graph `snapshot:H4`, **Then** both coexist independently; deleting one does not affect the other.
3. **Given** a reconstruction materialized into `snapshot:H4`, **When** `USE GRAPH 'snapshot:H4' MATCH (a)-[r]->(b) RETURN a, r, b` is executed, **Then** only nodes and relationships from that graph are returned.
4. **Given** `drop_graph('snapshot:H4')` is called, **Then** all nodes and relationships scoped to `snapshot:H4` are removed and the default graph is unchanged.

---

### User Story 2 - Graph-Scoped Edge Deletion (Priority: P1)

A multi-tenant application stores relationship data from two data sources in `graph='umls'` and `graph='go'`. An operator needs to remove a specific UMLS relationship without affecting the Gene Ontology edge with the same triple.

**Why this priority**: The current `delete_edge()` is a data-safety bug. Fixing it is a correctness requirement regardless of everything else in this spec.

**Independent Test**: Create `(A)-[R]->(B)` in graph `umls` and `(A)-[R]->(B)` in graph `go`. Call `delete_edge(A, R, B, graph='umls')`. Assert the `umls` row is gone and the `go` row is present.

**Acceptance Scenarios**:

1. **Given** edges `(A)-[R]->(B)` in both `umls` and `go`, **When** `delete_edge(A, R, B, graph='umls')` is called, **Then** exactly the `umls` row is deleted and the `go` row is unchanged.
2. **Given** edge `(A)-[R]->(B)` only in `umls`, **When** `delete_edge(A, R, B)` is called (no graph), **Then** the single matching row is deleted (backward compatible: one row, one deletion).
3. **Given** edges in both graphs, **When** `delete_edge(A, R, B)` is called with no graph, **Then** it deletes only the row whose `graph_id = ''` (the default graph sentinel per FR-003), leaving named-graph rows untouched. If no default-graph row exists, the call returns `False` without affecting named-graph rows.
4. **Given** a spec-213 ledger changeset that includes a `delete_relationship` operation, **When** the relationship was created in a named graph, **Then** the delete is scoped to that graph's row via the statement identity resolved by the ledger.

---

### User Story 3 - Graph-Aware Adjacency Index (Priority: P1)

A multi-tenant platform runs betweenness centrality on `graph='umls'` independently of `graph='go'`. Today both graphs collapse into one `^NKG` entry for each node, so centrality mixes the two datasets.

**Why this priority**: This is a silent wrong-answer bug. Centrality, BFS, PPR, and k-core all give incorrect results when two graphs share node identifiers and the index ignores graph scope.

**Independent Test**: Create `(A)-[R1]->(B)` in `umls` and `(A)-[R2]->(B)` in `go`. Run `engine.degree_centrality(graph='umls')`. Assert `A`'s degree is 1, not 2.

**Acceptance Scenarios**:

1. **Given** edges in two named graphs sharing nodes, **When** any traversal or algorithm is run with a graph filter, **Then** the results reflect only that graph's edges.
2. **Given** `BuildNKG()` or `BuildKG()` runs after edges exist in multiple named graphs, **Then** the interned adjacency index entries are keyed by `(node, graph)` and do not merge across graphs.
3. **Given** no graph filter is specified on a traversal, **Then** all graphs contribute to the result (the existing merged-view behaviour is preserved).
4. **Given** a named graph is dropped, **Then** its entries are removed from the adjacency index without affecting other graphs.

---

### User Story 4 - Cypher CREATE and MERGE Target Named Graphs (Priority: P2)

A developer uses `USE GRAPH 'staging'` then `CREATE (n:Device {node_id:'sensor-1'})` to create a node that belongs to the staging graph. Today the `CREATE` ignores the graph context and creates in the default graph.

**Why this priority**: The fix is narrower than the node schema change (translator only, not schema), but it is blocked by the node graph dimension; both land in the same spec.

**Independent Test**: `USE GRAPH 'staging' CREATE (n:Device {node_id:'sensor-1'})`. Assert `nodes` contains a row with `node_id='sensor-1'` and `graph_id='staging'`, and the default graph has no `sensor-1` row.

**Acceptance Scenarios**:

1. **Given** `USE GRAPH 'staging'` in scope, **When** `CREATE (n:Device {node_id:'x'})` is executed, **Then** the node is created with `graph_id='staging'`.
2. **Given** `USE GRAPH 'staging'` in scope, **When** `CREATE (a)-[r:FEEDS]->(b)` is executed where `a` and `b` exist in `staging`, **Then** the relationship is created with `graph_id='staging'`.
3. **Given** `USE GRAPH 'staging'` in scope, **When** `MERGE (n:Device {node_id:'x'})` is executed and `x` does not exist in `staging`, **Then** it is created in `staging`; if `x` already exists in `staging`, the existing node is matched.
4. **Given** no `USE GRAPH` context, **When** `CREATE (n)` is executed, **Then** the node is created in the default graph (no behavioural change).

---

### User Story 5 - Existing Callers Observe No Change (Priority: P1)

Every existing test, application, and script that never passes `graph=` continues to work identically with the same results, the same performance, and no migration step required beyond `initialize_schema()` running the one-time `__graph` migration.

**Why this priority**: Compatibility-First is a constitutional principle. Node and edge APIs that don't mention a graph must behave exactly as before.

**Independent Test**: Run the entire existing unit and integration suite with no graph-related changes to test code. All tests that passed before must still pass.

**Acceptance Scenarios**:

1. **Given** a call to `create_node('n1', labels=['L'], properties={'k':'v'})` with no `graph=`, **Then** the node has `graph_id = ''` (default graph sentinel per FR-003), labels are in `rdf_labels`, properties are in `rdf_props`, and no `__graph` pseudo-property is written.
2. **Given** `initialize_schema()` runs on a database that contains `__graph` rows in `rdf_props`, **Then** those rows are migrated to `nodes.graph_id` and deleted from `rdf_props`, and the count of nodes with a non-NULL `graph_id` equals the count of migrated rows.
3. **Given** a Cypher query with no `USE GRAPH`, **Then** results are identical to the prior release.
4. **Given** the full existing test suite runs after schema migration, **Then** the existing test pass rate is unchanged.
5. **Given** `delete_edge(A, R, B)` is called on a default-graph edge (as today), **Then** behaviour is unchanged.

---

### Edge Cases

- **Same node identifier in two graphs**: `create_node('n', graph='g1')` and `create_node('n', graph='g2')` are two independent entities; neither conflicts with a default-graph node `n`.
- **Node in a named graph has no relationships in that graph**: Permitted; an isolated node is valid.
- **`drop_graph(g)` races with a Cypher query on `g`**: The drop should take a brief exclusive lock on the graph's rows; concurrent queries return partial results or not-found, not corrupt data.
- **Migration: `__graph` value in `rdf_props` but node does not exist in `nodes`**: A dangling `__graph` prop (orphan from a prior bug) is logged and skipped during migration; it does not cause migration failure.
- **Migration on a graph with zero `__graph` rows**: No-op; `initialize_schema()` is idempotent.
- **`create_node` with `graph=` on a node_id that already exists in the default graph**: Creates a new graph-scoped row; does not update the default-graph row (they are independent, not upserts of each other).
- **BulkLoader path**: The `BulkLoader` class writes `%NOINDEX` and bypasses Python APIs. Its `graph_id` handling must be updated; if not, it remains a BYPASS path (like today) and requires `sync()` afterward.
- **Embeddings FK**: `kg_NodeEmbeddings` has a FK to `nodes(node_id)`. An embedding belongs to a node identifier globally, not per-graph. This is unchanged; the plan must confirm the FK semantics remain correct when `node_id` appears in multiple graphs.
- **Reconstruction import is not a ledger commit**: `import_graph_ndjson(path, graph='snapshot:H4')` is a legacy write, not a changeset. On a strict-mode ledger it is blocked. On a default-mode ledger it is an unrecorded write visible to `verify()`.

## Requirements *(mandatory)*

### Functional Requirements

#### Node graph dimension

- **FR-001**: The system MUST add a nullable `graph_id` column to `Graph_KG.nodes` so that a node identifier may coexist independently in the default graph (NULL) and in one or more named graphs (non-NULL).
- **FR-002**: The `create_node(node_id, …, graph=None)` API MUST store the node with the supplied `graph_id`. When `graph=None` (the default), behaviour is identical to the current release.
- **FR-003**: Node identity in the default graph is the node identifier with
  `graph_id` stored as the empty string `''` internally; the public API uses
  `None`/`NULL` to mean the default graph. Node identity in a named graph is
  `(node_id, graph_id)` with a non-empty string. A plain
  `UNIQUE(node_id, graph_id)` constraint MUST enforce uniqueness across both.
  `initialize_schema()` MUST store `''` as the sentinel (not SQL NULL) so the
  existing IRIS `%EXACT` collation rules apply correctly.
- **FR-004**: All existing foreign keys that reference `nodes(node_id)` MUST continue to work. No dependent table (`rdf_labels`, `rdf_props`, `rdf_edges`, `kg_NodeEmbeddings`) changes its schema in this release unless the plan identifies a correctness requirement.
- **FR-005**: `initialize_schema()` MUST include an idempotent migration that (a) adds the `graph_id` column if absent, (b) populates `nodes.graph_id` from any `rdf_props.__graph` rows for matching node identifiers, (c) deletes the migrated `__graph` rows from `rdf_props`, and (d) logs a count of migrated and skipped rows.

#### Graph-scoped edge deletion

- **FR-006**: `delete_edge(source_id, predicate, target_id, graph=None, all_graphs=False)`
  MUST accept an optional `graph` parameter and an `all_graphs` flag. When
  `all_graphs=True`, every row matching `(s, p, o_id)` across all graphs is
  deleted (restoring pre-214 behaviour; for callers that explicitly opt in).
  When `all_graphs=False` (default) and `graph=None`, only the row with
  `graph_id = ''` (the default graph) is deleted. When `all_graphs=False` and
  `graph='g'`, only the row with `graph_id = 'g'` is deleted.
- **FR-007**: Callers that relied on the old cross-graph deletion behaviour must
  explicitly pass `all_graphs=True`. This is a documented breaking change:
  any existing call `delete_edge(s, p, o)` that intended cross-graph deletion
  must be updated to `delete_edge(s, p, o, all_graphs=True)`. The migration
  guide MUST list this change with a before/after example.
- **FR-008**: `drop_graph(graph_id)` MUST delete all nodes, labels, props, edges, and embeddings scoped to `graph_id`. After `drop_graph`, no row with that `graph_id` remains in any table.

#### Graph-aware adjacency index

- **FR-009**: The interned adjacency index MUST key entries by `(node_id, graph_id)` so that a node in graph `umls` and the same node identifier in graph `go` have independent degree counters, adjacency lists, and traversal entries.
- **FR-010**: All traversal and algorithm operations that accept a `graph` filter MUST restrict the adjacency index lookup to that graph. Operations with no graph filter MUST continue to merge all graphs.
- **FR-011**: `BuildKG` and `BuildNKG` MUST be updated to write adjacency
  entries under the graph subscript: `^KG("out", graph, 0, s, p, o)` where
  `graph` is `''` for the default graph. Merged-view reads iterate all graph
  subscripts. Graph-filtered reads scan only the named subscript. `BuildKG`
  MUST kill only the subscripts it rebuilds (not a bare `Kill ^KG`) so the
  spec 206 data-loss fix remains intact. The Arno adjacency version MUST be
  bumped so cached adjacency from prior runs is invalidated.

#### Cypher CREATE and MERGE graph targeting

- **FR-012**: When a `USE GRAPH` context is active, Cypher `CREATE (n)` and `MERGE (n)` MUST create or match nodes with the context's `graph_id`.
- **FR-013**: When a `USE GRAPH` context is active, Cypher `CREATE (a)-[r]->(b)` MUST create the relationship with the context's `graph_id` (existing behaviour for edges; this spec fixes nodes to match).
- **FR-014**: `MERGE` existence checking MUST include `graph_id` when a graph context is active, so `MERGE (n:L {k:'v'}) IN GRAPH 'g'` does not match a node with the same pattern in a different graph.

#### Reconstruction materialization

- **FR-015**: `import_graph_ndjson(path, graph=None)` MUST accept a `graph` parameter. When supplied, all imported nodes are created with that `graph_id` and all imported relationships are created with that `graph_id`.
- **FR-016**: A spec-213 reconstruction NDJSON (type `"node"` / `"rel"` lines) imported with `graph='g'` MUST produce the same structural graph in graph `g` as was reconstructed from the ledger, with labels, properties, qualifiers, and named-graph membership preserved.

#### Compatibility

- **FR-017**: All existing public APIs that do not accept a `graph` parameter MUST behave identically to the prior release. No silent behaviour changes.
- **FR-018**: The Cypher direction-symmetry gate (Principle VII) MUST be re-run with a graph-scoped pattern after any translator change in this spec, because graph filtering changes the JOIN shape.
- **FR-019**: A `__graph` pseudo-property written by a pre-214 `create_node(graph='g')` call MUST be readable as `nodes.graph_id = 'g'` after migration, and the `rdf_props` row MUST be removed.

### Key Entities *(include if feature involves data)*

- **Node (with graph dimension)**: `node_id VARCHAR(256)`, `graph_id VARCHAR(256) %EXACT NOT NULL DEFAULT ''`, `created_at TIMESTAMP`.
  Primary key (and UNIQUE): `(node_id, graph_id)`. The default graph is stored as `''`; named graphs use a non-empty string.
  All existing single-column `node_id` lookups for the default graph add `AND graph_id = ''`; callers that never pass a graph are unaffected because the default is applied automatically.
- **Named Graph**: A string identifier shared by nodes and relationships. NULL = default graph. Non-NULL = named graph. A graph exists as long as at least one node or relationship references it.
- **Default Graph**: The graph all existing data belongs to. Stored as `graph_id = ''` (empty string sentinel, never SQL NULL — see FR-003 and Clarification Q1). Unchanged by this spec unless the caller explicitly supplies `graph=`.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001 Correctness — graph-scoped deletion**: `delete_edge(A, R, B, graph='g1')` with edges in both `g1` and `g2` removes exactly one row and leaves the other intact, verified in an E2E test against a live database. Zero cross-graph side effects in 1,000 randomised trials.
- **SC-002 Correctness — adjacency index**: After `BuildKG`/`BuildNKG`, `degree_centrality(graph='umls')` returns the same result as manually counting the edges in `umls` only. No graph isolation failures across 50 test scenarios covering shared node identifiers.
- **SC-003 Correctness — reconstruction materialization**: A spec-213 reconstruction NDJSON for a 1,000-node / 5,000-relationship graph imported into graph `snapshot:H4` produces `nodes` and `rdf_edges` counts and contents identical to the reconstruction's `GraphState`, verified by `canonical_tables` comparison.
- **SC-004 Cypher targeting**: `USE GRAPH 'staging' CREATE (n:D {node_id:'x'})` stores the node with `graph_id='staging'` and no row in the default graph, confirmed against a live database.
- **SC-005 Backward compatibility**: The entire existing unit and integration test suite passes without modification after `initialize_schema()` migration, with median runtime within 5% of the pre-214 baseline.
- **SC-006 Migration**: `initialize_schema()` on a database with N `__graph` prop rows migrates exactly N rows to `nodes.graph_id`, deletes N rows from `rdf_props`, and is idempotent (running it twice produces the same result).
- **SC-007 Performance**: `create_node(graph='g')`, `delete_edge(A, R, B, graph='g')`, and `import_graph_ndjson(path, graph='g')` each complete within 2× the latency of their no-graph counterparts at equivalent row counts.

## Assumptions

Facts from the spec 213 codebase inspection and spec 053 recorded decisions that ground this spec.

**A1 — Current node schema has no `graph_id`** (`schema.py:55-58`). Node graph membership is emulated via `rdf_props.__graph` written by `create_node(graph=…)` at `nodes_edges.py:664-665`. The `rdf_labels`, `rdf_props`, `kg_NodeEmbeddings` tables have FK to `nodes(node_id)` — not to `(node_id, graph_id)` — so adding a graph dimension to `nodes` changes the PK without touching dependent FKs, as long as the default-graph row for each `node_id` continues to exist.

**A2 — delete_edge ignores graph** (`nodes_edges.py:790-796`): the WHERE clause is `s=? AND p=? AND o_id=?` with no `graph_id` filter, deleting all matching rows across all graphs.

**A3 — NKG interning ignores graph_id** (spec 213 Assumption A3, `_engine/admin.py:363-364`): `InternNode`/`InternLabel` in `GraphIndex.cls` use only the node identifier; `graph_id` is not a subscript in `^NKG(-1,…)`. This causes degree and adjacency to be wrong for multi-graph queries.

**A4 — Cypher CREATE never writes graph_id to new edges** (`translator.py:3688-3697`): even with `USE GRAPH` active, `CREATE (a)-[r]->(b)` emits `INSERT INTO Graph_KG.rdf_edges (s,p,o_id[,qualifiers])` with no `graph_id`. Nodes get no `graph_id` either. `USE GRAPH` only adds WHERE filters to reads (`translator.py:2521-2539`).

**A5 — Spec 053 decision**: "NULL = default graph, nodes are global, edges are graph-scoped". This spec explicitly reverses the "nodes are global" half. The "edges are graph-scoped" half is unchanged; only the scoping of nodes is new.

**A6 — Constitutional constraints**: Any change to the Cypher translator or a SQL-generating `_engine/` mixin triggers the Principle VII direction-symmetry gate. The schema change requires explicit approval (constitution Additional Constraints). Both gates must be satisfied before implementation.

**A7 — Spec 213 ledger records store statement identities as opaque decimal strings** keyed to the `(s, p, o, graph)` tuple at creation time. Adding a `graph_id` to nodes does not change those tuples, so ledger records require no rewrite.

**A8 — BulkLoader is a BYPASS path** (`bulk_loader.py`): it uses `%NOINDEX %NOCHECK` and does not call Python APIs. Its handling of `graph_id` for nodes is undefined today; this spec does not require changing BulkLoader behaviour but must document it as a BYPASS.

**A9 — `kg_NodeEmbeddings` FK is keyed on `node_id` alone (resolved, Clarification
  Q4)**: an embedding belongs to a node identifier globally. All named graphs sharing
  an identifier share its embedding row. `kg_NodeEmbeddings` is not graph-scoped
  in this release; per-graph embeddings are a future extension point.

## Dependencies

- Spec 212 (namespace-aware engine, v2.15.0): uses `IRISGraphStore` with namespace; graph dimension adds a column, not a namespace concern.
- Spec 213 (revision ledger, v2.16.0): FR-037 reconstruction export format is the input for US1 materialization (FR-015, FR-016).
- Spec 053 (named graphs, shipped): established the `graph_id` column on `rdf_edges` and the `USE GRAPH` syntax. This spec extends the same pattern to nodes.
- Constitution Principle VII: translator changes require a direction-symmetry gate. Schema change requires approval.

## Out of Scope

- Versioning or retention of named graphs.
- Graph-level access control (who can read or write a specific graph).
- Cypher `GRAPH` keyword for read-side multi-graph queries beyond what `USE GRAPH` already supports.
- Making `rdf_labels` or `rdf_props` graph-scoped (labels and properties remain per-node-id, shared across all graphs the node appears in, unless the plan finds a correctness need).
- Making `kg_NodeEmbeddings` graph-scoped. Embeddings are per-identifier,
  shared across all graphs; this is a deliberate choice (see Clarification Q4 and Assumption A9).
- Temporal edges and the temporal adjacency shadow: they have no node graph dimension and are unchanged.
- Distributed multi-primary graph ordering.
- Branches or versioning of named graphs.
