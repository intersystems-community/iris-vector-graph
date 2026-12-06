# Feature Specification: Per-Graph Embedding Configuration

**Feature Branch**: `227-per-graph-embeddings`\
**Created**: 2026-09-19\
**Status**: Draft\
**Target release**: 4.0.0 (breaking; nothing in this spec ships before all of it
does)\
**Relates to**: Spec 199 (embed queue), Spec 212 (namespace-aware engine), Spec
214 (named graphs for nodes), Spec 223 (graph-scoped temporal storage), Spec 226
(embedding identity contract), ADR-0005

---

## Overview

A named graph cannot carry its own embedding model, and a nearest-neighbour
search cannot be confined to one graph. Both failures have the same cause:
embeddings were built as a namespace-wide resource and never learned that graphs
exist.

Two separate defects sit inside that:

**The read path leaks.** No embedding write or read takes a graph. In a
namespace holding two graphs, `kg_KNN_VEC` scans every vector in the table and
returns the closest ones regardless of which graph owns them. This is the same
class of leak that spec 223 fixed for temporal edges and spec 214 fixed for node
adjacency — the last unscoped storage path in the engine.

**One model per namespace.** `CONSTRAINT uq_nodes_nodeid UNIQUE (node_id)` means
a node ID exists in exactly one graph, so one entity cannot hold two vectors.
Above that, one `emb` column carries one declared width, so two graphs at
different widths cannot share a table at all. Running two embedding models today
means running two namespaces.

Spec 226 shipped the foundation in 3.2.0: `Graph_KG.embedding_registry` is keyed
`(table_name, graph_id)` with `graph_id` reserved, always `''`, and read as
nothing. This feature makes `graph_id` mean what the key already implies, and
turns the registry into the routing table that decides which physical table a
`(graph, model)` pair writes to.

**This is not a tenant-isolation feature.** A client-supplied graph ID is
collision avoidance. Nothing here authenticates a caller or stops a caller from
naming a graph that is not theirs. See Non-goals.

---

## Clarifications

### Session 2026-09-19

- Q: How far does dropping `uq_nodes_nodeid` reach into the label and property
  tables? → A: Add `graph_id` to `rdf_labels` and `rdf_props`, re-key them
  `(graph_id, s, label)` and `(graph_id, s, key)`, and re-point their foreign
  keys at `(graph_id, node_id)`. 227 grows to cover labels and properties.
- Q: Is a routed table per `(graph, model)`, or one table per model with
  `graph_id` as a column inside it? → A: One table per `(graph, model)`. A
  routed table holds exactly one graph, so a scoped search needs no graph
  predicate over its index and recall is exact rather than post-filtered. Table
  and index count grows with graphs × models, and the inventory must report it.
- Q: Does the generic table-and-column vector search count inside FR-003's
  "every read and search path"? → A: Yes. It accepts a graph, and aimed at a
  routed embedding table it must be scoped — an unscoped call against a route is
  refused rather than widened. Aimed at a table that is not an embedding route
  it behaves as it does today.
- Q: What shape is the quarantine? → A: One dedicated quarantine table outside
  every routed table, carrying node ID, source table, vector, width, dtype,
  reason and timestamp. Never searched; rows leave it only by an explicit
  operator placement that enforces the target route's identity and width.
- Q: At what scale must the routed layout be verified? → A: Dozens — 50 graphs ×
  2 models, 100 routed tables. That is the tested ceiling and it is documented
  as such; beyond it behaviour is unmeasured rather than promised.

---

## Established facts

Nothing below is inferred from a roadmap. Each is read out of the tree at
`5edcabc` (3.2.0) or measured in spec 226 and pinned by a test.

1. **Neither embedding table has a `graph_id` column.**
   `Graph_KG.kg_NodeEmbeddings` and `kg_NodeEmbeddings_optimized` are
   `id VARCHAR(256) %EXACT PRIMARY KEY`,
   `emb VECTOR(DOUBLE, {embedding_dimension})`,
   `metadata %Library.DynamicObject`, with a foreign key to
   `Graph_KG.nodes(node_id)` (`iris_vector_graph/schema.py:92` and `:99`).

2. **No embedding path takes a graph.** `store_embedding`
   (`iris_vector_graph/_engine/embeddings.py:173`), `store_embeddings` (`:224`),
   `kg_KNN_VEC` (`iris_vector_graph/_engine/vector.py:232`) and `vector_search`
   (`iris_vector_graph/_engine/vector.py:567`) have no graph parameter, and the
   four SQL variants inside `kg_KNN_VEC` carry no graph predicate. Neither does
   the stored procedure body (`iris_vector_graph/schema.py:1010-1014`): it
   selects from `kg_NodeEmbeddings`, `LEFT JOIN`s `rdf_labels`, and filters on
   the label only.

3. **`uq_nodes_nodeid` is load-bearing for five foreign keys.** `Graph_KG.nodes`
   already has `CONSTRAINT pk_nodes_graph PRIMARY KEY (node_id, graph_id)`
   (`iris_vector_graph/schema.py:63`); `uq_nodes_nodeid UNIQUE (node_id)` at
   `:64` sits on top of it and is what `fk_labels_node`, `fk_edges_source`,
   `fk_edges_dest`, `fk_emb_node` and `fk_emb_node_opt` reference. Every one of
   those declares `REFERENCES Graph_KG.nodes(node_id)` — a single-column
   reference that a composite unique key cannot satisfy.

4. **A declared vector width is enforced at INSERT.** `VECTOR(DOUBLE, 4)`
   rejects both a 2-element and a 7-element vector with `SQLCODE -104` (measured
   in spec 226). One column therefore cannot hold two widths, so per-graph
   widths cannot be a filter over a shared table — they need separate physical
   tables.

5. **An ANN index cannot exist on either embedding table as keyed today.**
   Creating one is refused (`docs/OPERATIONS.md:65-74`):

   ```text
   ERROR #7222: %SQL.Index ANN indices are only supported when the IDKEY
                is based on a single positive integer attribute
   ```

   Both classes declare `Index IDKEY On id [ IdKey ]` with `id As %String`.
   Adding `graph_id` to that key makes it composite and leaves it just as
   ineligible. Vector search is a `VECTOR_COSINE` scan, linear in the number of
   embeddings.

6. **`SHOW INDEXES` now reports only indexes that exist.** Before 3.2.0 it
   emitted an `hnsw_node_embeddings` row unconditionally, `ONLINE` or
   `BUILDING`, with no index behind it (`docs/OPERATIONS.md:76`).

7. **Two parameters are accepted and ignored.** `kg_KNN_VEC`'s
   `IN embeddingConfig VARCHAR(128)` is documented in place as removed in 4.0.0
   together with `kg_RRF_FUSE`'s four-argument call
   (`iris_vector_graph/schema.py:1000-1003`).
   `get_procedures_sql_list(embedding_dimension=...)` raises a
   `DeprecationWarning` and changes nothing
   (`iris_vector_graph/schema.py:922-959`).

8. **The registry already reserves the key this feature needs.**
   `pk_embedding_registry PRIMARY KEY (table_name, graph_id)`,
   `graph_id VARCHAR(256) NOT NULL DEFAULT ''`
   (`iris_vector_graph/_engine/schema.py:58-69`). Scoped rows can be written
   without altering the table.

9. **A recorded width can go stale.** `_sync_recorded_dimension`
   (`iris_vector_graph/_engine/schema.py:582`) is called only for tables the
   current `_migrate_vector_dimensions` call altered
   (`for name in altered_names`, `iris_vector_graph/_engine/schema.py:751-752`),
   so a column altered by another writer leaves the registry describing the old
   width.

10. **The eraser scopes embeddings through the node table.** `Graph.KG.Eraser`
    deletes embeddings with

    ```sql
    WHERE id IN (SELECT node_id FROM Graph_KG.nodes
      WHERE COALESCE(graph_id,'') = COALESCE(:tName,''))
    ```

    (`iris_src/src/Graph/KG/Eraser.cls:109-117`). That is correct only while a
    node ID belongs to one graph; it erases both graphs' vectors the moment it
    does not.

11. **The embed queue records a config but not a graph.**
    `^EmbedQueue(reqId, "config")` is written on enqueue and returned by claim
    and status (`iris_src/src/Graph/KG/EmbedQueue.cls:38`, `:75`, `:103`,
    `:137`). There is no graph subscript.

12. **Labels and properties have no graph column.** `Graph_KG.rdf_labels` is
    keyed `pk_labels PRIMARY KEY (s, label)` with
    `fk_labels_node FOREIGN KEY (s) REFERENCES Graph_KG.nodes(node_id)`, and
    `Graph_KG.rdf_props` is keyed `pk_props PRIMARY KEY (s, key)`
    (`iris_vector_graph/schema.py:67-79`). Only `nodes` and `rdf_edges` carry
    `graph_id` (`iris_vector_graph/schema.py:61`, `:385-388`). Both tables are
    correct today only because a node ID belongs to one graph. The label filter
    inside `kg_KNN_VEC` reads `rdf_labels` through that assumption
    (`iris_vector_graph/schema.py:996-1016`), so a scoped search built on
    unscoped labels can return a right-graph node matched by another graph's
    label.

### The fact that cuts against the requested scope

Item 5 says an HNSW index is impossible on a `%String`-keyed embedding table,
and routing does not change that by itself. "One HNSW index per routed table" is
therefore achievable only if routed tables are keyed differently from the two
tables that exist today: a single positive integer `IdKey` with
`(graph_id, node_id)` as a separate unique constraint. This spec requires that
shape for routed tables, and requires the index attempt to be made and its
outcome recorded rather than assumed (FR-018, FR-019). If IRIS still refuses on
a given build, the honest report from fact 6 is what surfaces it, and search
falls back to the scan it uses today — a performance outcome, not a correctness
one.

---

## User Scenarios & Testing

These stories are a development and verification order, not a shipping order.
The release gate is all five green; a partial landing leaves the schema
half-migrated and is worse than 3.2.0.

### User Story 1 — A search stays inside its graph (Priority: P1)

An operator with two graphs in one namespace runs a nearest-neighbour search
against one of them and gets neighbours from that graph only. Vectors belonging
to the other graph are not scored, not ranked, and not returned, whether the
search goes through the stored procedure, the engine method, or the client-side
fallback.

**Why this priority**: It is the live defect. Everything else in this spec is
capability; this is a wrong answer being returned today.

**Independent Test**: Against `ivg-iris-enterprise`, create the same node ID in
graphs A and B with different vectors, search A, and confirm only A's node comes
back — then confirm it for B. Delivers value alone: correct results in a shared
namespace.

**Acceptance Scenarios**:

1. **Given** graphs A and B each hold 5 embedded nodes, **When** a KNN for graph
   A asks for `k=10`, **Then** at most 5 rows return and every row belongs to A.
2. **Given** the same state, **When** the caller passes no graph, **Then** the
   search runs against the default graph and returns nothing belonging to A or
   B.
3. **Given** the server-side procedure is unavailable and the client-side
   fallback runs, **When** the same search is issued, **Then** the result set is
   identical in scope.
4. **Given** a caller authorised for nothing in particular, **When** they change
   the graph argument to `B`, **Then** they receive B's rows — and the
   documentation states that this is expected, because a graph ID is not an
   authorisation boundary.

---

### User Story 2 — One node, two graphs, two models (Priority: P2)

The same entity ID can carry a different vector in each graph, produced by a
different model, at a different width. A write into graph A with a 384-wide
model and a write into graph B with a 768-wide model both succeed, and each
graph's recorded identity names its own model.

**Why this priority**: It is the capability the feature is named for, and it is
what forces the breaking change. It depends on Story 1's scoping being real.

**Independent Test**: Store `node:1` in graph A at width 384 under model `m-a`,
and `node:1` in graph B at width 768 under model `m-b`; read both back and read
both registry rows.

**Acceptance Scenarios**:

1. **Given** graph A records model `m-a` at width 384, **When** a writer stores
   a 768-wide vector for graph A, **Then** it is refused with
   `EmbeddingIdentityConflict` naming graph A — and graph B's 768-wide writes
   keep working.
2. **Given** both graphs hold `node:1`, **When** graph A's vector is read,
   **Then** it is A's vector, and reading B's returns B's.
3. **Given** a query vector of graph A's width, **When** it is searched against
   graph B, **Then** the operation errors on the width difference rather than
   scoring a padded or truncated vector (ADR-0005).

---

### User Story 3 — Erasing a graph leaves its neighbour intact (Priority: P2)

Erasing graph A removes A's vectors, A's routed table contents, and A's registry
rows, and leaves graph B's vectors, routed table, index and registry row
untouched and searchable.

**Why this priority**: Deletion that crosses graphs is data loss, and it is the
failure mode fact 10 guarantees the moment Story 2 lands.

**Independent Test**: Populate A and B with the same node IDs, erase A, then run
B's searches and compare them to a snapshot taken before the erase.

**Acceptance Scenarios**:

1. **Given** A and B hold `node:1`, **When** graph A is erased, **Then**
   `node:1` is absent from A and present in B with its original vector.
2. **Given** A's erase completes, **When** the registry is read, **Then** A's
   rows are gone and B's row is unchanged, including its `set_at`.
3. **Given** the whole-namespace erase path is used instead, **When** it
   completes, **Then** every routed table is emptied and every registry row
   removed.

---

### User Story 4 — An operator can see how embeddings are laid out (Priority: P3)

An operator can list, per graph, which model that graph uses, which physical
table holds its vectors, how wide they are, how many rows there are, and whether
a vector index exists on that table. The index answer is read from the class
dictionary, never synthesized.

**Why this priority**: Routing turns one table into N. Without an inventory, an
operator cannot tell a missing route from an empty graph, and the 3.2.0 honesty
fix regresses by omission.

**Independent Test**: With three graphs on two models, read the inventory and
check every row against the tables and indexes that actually exist.

**Acceptance Scenarios**:

1. **Given** three graphs across two models, **When** the inventory is read,
   **Then** there is one row per `(graph, model)` naming its routed table,
   width, dtype and row count.
2. **Given** no ANN index exists on a routed table, **When** the inventory is
   read, **Then** no index is reported for it and the recorded reason for the
   absence is available.
3. **Given** a graph has no embeddings yet, **When** the inventory is read,
   **Then** it appears with no route rather than being silently missing.

---

### User Story 5 — A 3.2.0 install upgrades without losing a vector (Priority: P1)

An operator upgrading a populated 3.2.0 installation runs the migration and
afterwards every vector is either placed in a graph or held in quarantine where
it can still be read and resolved. Nothing is deleted, and nothing is assigned
to a graph the data does not support.

**Why this priority**: Tied with Story 1. This spec drops a unique constraint
and re-keys the embedding tables; an upgrade that guesses wrong silently mixes
two tenants' vectors, which is exactly the failure the feature exists to
prevent.

**Independent Test**: Build a 3.2.0-shaped installation at a real old tag,
populate it — including a vector whose node exists in two graphs after the
constraint is dropped — migrate, and account for every row.

**Acceptance Scenarios**:

1. **Given** a single-graph 3.2.0 installation, **When** the migration runs,
   **Then** every vector lands in that graph, the registry row is rewritten to
   it, and searches return what they returned before.
2. **Given** a vector whose node ID matches nodes in two graphs, **When** the
   migration runs, **Then** the row is quarantined, reported by count and ID,
   and no graph claims it.
3. **Given** a resolver callback is supplied, **When** the migration runs,
   **Then** ambiguous rows are offered to it, and rows it declines are
   quarantined rather than defaulted.
4. **Given** a migration is interrupted, **When** it is re-run, **Then** it
   completes from where it stopped and produces the same placement, with no
   duplicated rows.

---

### Edge Cases

- A graph asks for a model with no routed table yet: the first write creates the
  route; a read finds no route and returns an empty result, never another
  graph's table.
- Two writers create the same route concurrently: one creation wins, both writes
  land, no duplicate table.
- A graph ID that cannot be part of a table name (long, non-ASCII, punctuation):
  the routed table name is derived deterministically and stays inside IRIS's
  identifier limits without colliding with another `(graph, model)` pair.
- A writer names no model at all: the undeclared identity of spec 226 applies
  per graph — width enforced, model not compared — and it routes to that graph's
  single undeclared table.
- Many graphs share one model: each still gets its own routed table and index.
  The layout trades table count for exact per-graph recall, and the inventory
  reports the count so the growth is visible rather than discovered.
- A caller aims the generic vector search helper at a routed embedding table and
  supplies no graph: the call is refused with a stated reason. It does not scan
  the route, and it does not quietly become a default-graph search.
- A quarantined row's model is later identified: the operator moves it into the
  matching route, and the move is refused if its width disagrees with that
  route's column. A quarantined row never becomes searchable by sitting still.
- A graph holds two models at the same width: two routes, two tables, no
  sharing. Same width is the dangerous case spec 226 was written for, and it
  stays dangerous.
- `graph_id = ''` is the default graph, not a wildcard. No scoped read ever
  widens to an unscoped scan on miss.
- The embed queue holds entries enqueued before the upgrade, carrying a config
  and no graph: they complete into the default graph, or are failed with a
  stated reason, never written to a graph inferred from the node ID.
- A routed table's column is altered by another writer: the registry's recorded
  width is reconciled against the column declaration rather than trusted.
- Reads of `Graph_KG.nodes` that assumed one row per `node_id` now see several:
  every such reader is found and scoped, including the label and edge foreign
  keys.
- A search filters on a label that only the other graph's copy of the node
  carries: the result is empty. The filter never reaches across graphs to find a
  match.
- The same node ID carries different labels in two graphs: each graph's label
  read returns its own set, and neither read sees the union.

---

## Requirements

### Functional Requirements

#### Graph scope on the embedding paths

- **FR-001**: Both node embedding tables MUST carry a `graph_id` whose default
  is the empty string, and MUST NOT allow a row whose graph is unknown.
- **FR-002**: Every embedding write path MUST accept a graph, MUST default it to
  the default graph when omitted, and MUST record it on the row.
- **FR-003**: Every embedding read and search path — stored procedure, engine
  method, and the client-side fallback — MUST constrain results to one graph.
- **FR-004**: A scoped lookup that finds nothing MUST return nothing. It MUST
  NOT widen to an unscoped scan, and MUST NOT fall back to the default graph.
- **FR-005**: The default graph MUST be the empty string, matching the
  convention established by specs 214 and 223, and MUST be matched in a way that
  survives IRIS embedded SQL binding an empty host variable as `NULL`.
- **FR-006**: The embed queue MUST record the graph an entry was enqueued for,
  MUST return it with the entry, and MUST write the resulting vector into that
  graph.
- **FR-041**: The generic vector search helper that takes a table and column
  name MUST accept a graph. Aimed at a routed embedding table it MUST be scoped,
  and an unscoped call against a route MUST be refused with a stated reason
  rather than widened to the whole table. Aimed at a table that is not an
  embedding route it keeps its current behaviour, and the documentation states
  which case a caller is in.

#### The unique constraint and its dependents

- **FR-007**: `Graph_KG.nodes` MUST no longer constrain `node_id` to be unique
  on its own; uniqueness MUST be `(graph_id, node_id)`.
- **FR-008**: Every foreign key that references `nodes(node_id)` MUST be
  redefined against the composite `(graph_id, node_id)` key. None may be
  silently dropped and none may be replaced by an application-level check alone.
  This covers the label, both edge endpoint, and both embedding references.
- **FR-009**: Every reader that assumes one row per `node_id` MUST be identified
  and scoped. An inventory of those call sites MUST exist and MUST be checked
  off.
- **FR-010**: With two graphs holding the same node ID, label, property, edge
  and embedding reads MUST each return only their own graph's rows.
- **FR-034**: Label and property storage MUST carry a graph, and their
  uniqueness MUST include it, so a node ID present in two graphs holds a
  separate label set and a separate property set per graph.
- **FR-035**: A label-filtered search MUST match only labels recorded in the
  graph being searched. A label that exists solely in another graph MUST NOT
  match.
- **FR-036**: The migration MUST place each existing label and property row in
  the graph of its node, and MUST quarantine rows whose graph is ambiguous under
  the same rule as vectors (FR-027, FR-028).

#### Routing

- **FR-011**: The engine MUST route each `(graph, model)` pair to one physical
  embedding table, and MUST resolve that route from the registry rather than
  from client state.
- **FR-037**: A routed table MUST hold vectors for exactly one graph. No routed
  table may be shared between graphs, so a scoped search over a routed table
  MUST NOT need a graph predicate to be correct.
- **FR-038**: The inventory of FR-020 MUST report the number of routed tables
  and indexes, because both grow with the number of graphs multiplied by the
  number of models, and an operator MUST be able to see that growth before it
  becomes a problem.
- **FR-042**: The routed layout MUST be verified at 50 graphs across 2 models —
  100 routed tables — and the documentation MUST state that figure as the tested
  ceiling rather than implying an unbounded one.
- **FR-039**: Quarantined rows MUST live outside every routed table, in one
  dedicated place, and MUST retain enough of their original state — node ID,
  source table, vector, width, dtype, and the reason they were quarantined — for
  an operator to place them later.
- **FR-040**: The quarantine MUST NOT be reachable by any search path, and
  moving a row out of it into a route MUST be an explicit operator action that
  enforces the route's identity and width like any other write.
- **FR-012**: Routed table names MUST be derived deterministically from
  `(graph, model)`, MUST be stable across processes and restarts, and MUST be
  valid IRIS identifiers for any graph ID and model key the engine accepts.
- **FR-013**: A write to an unrouted `(graph, model)` MUST create the route and
  its table before writing; a read of an unrouted pair MUST return empty without
  creating anything.
- **FR-014**: Route creation MUST be safe under concurrency: one table, one
  registry row, no lost write.
- **FR-015**: The existing `kg_NodeEmbeddings` and `kg_NodeEmbeddings_optimized`
  tables MUST remain the route for the graph and model they held before the
  upgrade, so an unchanged single-graph installation keeps its data in place.
- **FR-016**: Each routed table MUST declare its own vector width, and the
  recorded identity for that route MUST agree with the column declaration.
- **FR-017**: Erasing a graph MUST empty and remove that graph's routes without
  touching another graph's rows, tables, indexes or registry entries, and MUST
  NOT rely on node ID uniqueness to decide what to delete.

#### Indexes and honest reporting

- **FR-018**: Routed tables MUST be keyed so that a vector index is permitted —
  a single positive integer identity, with `(graph_id, node_id)` enforced
  separately.
- **FR-019**: The system MUST attempt one vector index per routed table, MUST
  record whether the attempt succeeded and, on refusal, the error reported by
  IRIS.
- **FR-020**: Index reporting MUST name only indexes present in the class
  dictionary. No index may be reported because one is expected.
- **FR-021**: The recall of a scoped search MUST be measured against an exact
  scan on the same data, per routed table, and the measurement MUST be recorded.
  Post-filtering an approximate index by graph changes recall; the spec does not
  accept an assumption in place of a number.

#### Removals

- **FR-022**: The ignored `embeddingConfig` parameter MUST be gone from the
  stored procedure. Model selection MUST be expressed by the route, not by a
  parameter the procedure ignores.
- **FR-023**: The `kg_RRF_FUSE` four-argument call that exists to match that
  parameter MUST be removed with it.
- **FR-024**: `get_procedures_sql_list`'s `embedding_dimension` parameter MUST
  be removed, and `TO_VECTOR` MUST stay unlengthened (ADR-0005).
- **FR-025**: Removals MUST be listed in the changelog as breaking, with the
  replacement named for each.

#### Migration

- **FR-026**: A migration MUST move a populated 3.2.0 installation to the new
  layout without deleting a vector.
- **FR-027**: A vector whose graph is determinable MUST be placed in that graph.
  A vector whose graph is ambiguous or unrecoverable MUST be quarantined,
  readable after the migration, and reported by count and identifier.
- **FR-028**: The migration MUST accept a resolver for ambiguous rows and MUST
  quarantine whatever the resolver declines. It MUST NOT assign an ambiguous row
  to the default graph.
- **FR-029**: The migration MUST be re-runnable after interruption and MUST
  produce the same placement without duplicating rows.
- **FR-030**: The migration MUST report, per graph and per route, rows moved,
  rows quarantined, tables created, and indexes created or refused.
- **FR-031**: A recorded width MUST be reconciled against its column declaration
  for every embedding table on schema initialisation, not only for tables the
  current call altered.

#### Documentation

- **FR-032**: Documentation MUST state that a graph ID is collision avoidance
  and not an authorisation boundary, next to every API that accepts one.
- **FR-033**: The upgrade path, the quarantine, and the routed-table naming MUST
  be documented before release, including how an operator finds and resolves
  quarantined rows.

### Key Entities

- **Graph**: a named subset of the knowledge graph. Identified by a string; the
  empty string is the default graph. Now the owner of embeddings as well as
  nodes and edges.
- **Model key**: what a writer states about the model that produced a vector.
  Already defined by spec 226; here it becomes half of a route key.
- **Route**: the mapping from `(graph, model key)` to one physical embedding
  table, its width, its dtype, and its index state. Lives in the embedding
  registry, whose primary key already anticipates it.
- **Routed embedding table**: a physical table holding the vectors of exactly
  one route. Keyed on an integer identity so an index is permitted; unique on
  `(graph_id, node_id)`.
- **Quarantine**: one dedicated table holding vectors whose graph could not be
  established during migration, together with where each came from, its width,
  its dtype, and why it is there. Readable with plain SQL, never searched, and
  never silently drained into a graph. It sits outside the routes because a
  routed table holds one graph's rows only (FR-037).

---

## Success Criteria

### Measurable Outcomes

- **SC-001**: In a namespace holding two graphs with identical node IDs, 100% of
  nearest-neighbour results belong to the graph that was searched, across the
  stored procedure, the engine method and the client-side fallback.
- **SC-002**: One entity can hold vectors from two models at two different
  widths in two graphs, and each graph reports its own model and width.
- **SC-003**: Erasing one graph leaves the other graph's search results
  byte-identical to a snapshot taken before the erase.
- **SC-004**: A caller who supplies no graph reaches only the default graph, in
  every embedding path, with zero paths found unscoped by audit.
- **SC-005**: A query vector of the wrong width for a route produces an error,
  never a score.
- **SC-006**: Upgrading a populated 3.2.0 installation accounts for 100% of
  pre-upgrade vectors as placed or quarantined, with zero deleted and zero
  placed by guess.
- **SC-007**: Recall of each routed table's scoped search is measured against an
  exact scan and published per route; no recall claim appears without a
  measurement behind it.
- **SC-008**: An operator can answer "which model does this graph use, where do
  its vectors live, and is there an index" from one inventory read.
- **SC-009**: Every index reported by the system exists in the class dictionary;
  the count of synthesized index rows is zero.
- **SC-010**: The scoped search's latency on a single-graph installation is
  within 10% of the 3.2.0 scan on the same data, so a single-tenant user pays
  nothing for the scope.
- **SC-011**: With one node ID labelled differently in two graphs, a
  label-filtered search returns zero rows matched through the other graph's
  label, and each graph's label and property reads return only its own rows.
- **SC-012**: An installation holding 50 graphs across 2 models — 100 routed
  tables — creates every route, indexes or honestly refuses each one, answers a
  scoped search from each of a sample of graphs with only that graph's
  neighbours, and reports the whole layout in one inventory read. The tested
  ceiling and the measured cost of reaching it are published.

---

## Assumptions

- **Default graph is the empty string.** Set by specs 214 and 223; this feature
  follows it rather than introducing a second convention.
- **One graph per routed table.** Routing is keyed `(graph, model)`, so a
  graph's vectors are physically separate and a scoped search is a search of
  that graph's own table. The cost is table and index count: one per
  `(graph, model)` pair in use.
- **Dozens of graphs, not thousands.** The layout is verified at 50 graphs
  across 2 models and documented as tested to there. A namespace holding
  thousands of graphs is outside what this feature measures, and the
  shared-namespace SaaS case needs the tenant context that Non-goals excludes
  anyway.
- **The registry is the routing table.** Its key is already
  `(table_name, graph_id)` and it already holds `model_key`, so routing needs an
  index for the reverse lookup, not a new table.
- **Ambiguity defaults to quarantine.** A vector is assigned to the default
  graph only when the installation has exactly one graph and the placement is
  therefore not a guess. Everything else is quarantined or resolved by callback.
- **Routed tables are re-keyed on an integer identity.** Required by FR-018 for
  an index to be legal at all; the `(graph_id, node_id)` pair remains the
  logical key and is enforced by a unique constraint.
- **The two existing tables keep their data.** The upgrade re-keys and scopes
  them in place as the route for what they already held, so a single-graph
  install does not copy its vectors anywhere.
- **`kg_EdgeEmbeddings` is in scope for scoping but not for routing.** It is
  keyed `(s, p, o_id)` and its graph comes from `rdf_edges`, which already
  carries `graph_id`. Per-model routing for edge embeddings is not part of this
  feature.
- **Enterprise container only.** Every guarantee here is in the storage layout
  and the column declarations, so verification runs against
  `ivg-iris-enterprise` (port 31972). Community Edition's single server
  connection cannot host these tests.
- **Old-tag fixtures.** Story 5 builds its 3.2.0 installation from the real
  released tag rather than a hand-written approximation, consistent with the
  upgrade-fidelity approach of spec 225.

---

## Non-goals

- **An authenticated tenant execution context.** No `engine.graph_scope(...)`,
  no session-immutable graph, no privileged cross-graph API. A graph ID stays
  client-supplied, and the documentation says so (FR-032). Shared-namespace
  multi-tenancy needs that context on top of this feature; it is a separate
  spec.
- **Choosing or running embedding models.** The engine records and enforces what
  a writer declares. It does not download, host, or select a model.
- **Automatic re-embedding.** Changing a graph's model does not re-embed its
  nodes.
- **Per-graph text or BM25 indexes.** Only vector embeddings are in scope.
- **An HNSW guarantee.** FR-018 and FR-019 make an index legal and its outcome
  honest. Whether a given IRIS build accepts it is measured, not promised.

---

## Breaking changes (4.0.0)

1. `uq_nodes_nodeid UNIQUE (node_id)` is replaced by
   `UNIQUE (graph_id, node_id)`; the five foreign keys that referenced the
   single-column key are redefined.
2. Both node embedding tables gain `graph_id`, are re-keyed on an integer
   identity, and become routes rather than the single home for all vectors.
3. `rdf_labels` and `rdf_props` gain `graph_id` and are re-keyed on
   `(graph_id, s, label)` and `(graph_id, s, key)`. A label or property now
   belongs to a node in a graph, not to a node ID in the namespace, and a
   label-filtered search sees only the searched graph's labels.
4. `kg_KNN_VEC` loses its `embeddingConfig` parameter; `kg_RRF_FUSE`'s
   four-argument call is removed.
5. `get_procedures_sql_list`'s `embedding_dimension` parameter is removed.
6. Embedding writes and searches take a graph. Callers that relied on a
   namespace-wide search now reach the default graph only.
7. A populated installation requires the migration in Story 5; there is no
   in-place compatibility mode.
