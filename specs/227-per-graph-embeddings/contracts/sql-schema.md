# Contract: SQL Schema and Stored Procedures (4.0.0)

**Spec**: [../spec.md](../spec.md) **Data model**:
[../data-model.md](../data-model.md) **Python surface**:
[python-api.md](./python-api.md)

The guarantees in spec 227 live in column declarations and constraints, not in
Python, so this file is as much a contract as the call surface. Every statement
here is in the form the live enterprise container accepted in Phase 0.

---

## 1. `Graph_KG.kg_KNN_VEC` — graph-scoped, one parameter fewer

**3.2.0** (`iris_vector_graph/schema.py:996-1016`):

```sql
CREATE OR REPLACE PROCEDURE Graph_KG.kg_KNN_VEC(
  IN queryInput VARCHAR(32000),
  IN k INT,
  IN labelFilter VARCHAR(128),
  IN embeddingConfig VARCHAR(128)      -- accepted and ignored
)
LANGUAGE SQL
BEGIN
  SELECT TOP :k n.id, VECTOR_COSINE(n.emb, TO_VECTOR(:queryInput, DOUBLE)) AS score
  FROM Graph_KG.kg_NodeEmbeddings n
  LEFT JOIN Graph_KG.rdf_labels L ON L.s = n.id
  WHERE (:labelFilter IS NULL OR :labelFilter = '' OR L.label = :labelFilter)
  ORDER BY score DESC;
END
```

**4.0.0**:

```sql
CREATE OR REPLACE PROCEDURE Graph_KG.kg_KNN_VEC(
  IN queryInput VARCHAR(32000),
  IN k INT,
  IN labelFilter VARCHAR(128),
  IN graphId VARCHAR(256)
)
LANGUAGE SQL
BEGIN
  -- TO_VECTOR stays unlengthened: a declared length makes IRIS pad or truncate the
  -- query and score the reshaped value instead of erroring. See ADR-0005.
  SELECT TOP :k n.node_id, VECTOR_COSINE(n.emb, TO_VECTOR(:queryInput, DOUBLE)) AS score
  FROM Graph_KG.kg_NodeEmbeddings n
  LEFT JOIN Graph_KG.rdf_labels L
    ON L.s = n.node_id
   AND COALESCE(L.graph_id, '') = COALESCE(:graphId, '')
  WHERE COALESCE(n.graph_id, '') = COALESCE(:graphId, '')
    AND (:labelFilter IS NULL OR :labelFilter = '' OR L.label = :labelFilter)
  ORDER BY score DESC;
END
```

Contract points:

- `embeddingConfig` is **gone**, not deprecated (FR-022). A four-argument call
  still compiles because `graphId` takes the slot, so the migration notes must
  say plainly that the fourth argument changed meaning — a caller passing a
  model name there would silently search a graph named after their model.
- `COALESCE` on both sides of the graph comparison, because IRIS embedded SQL
  binds an empty host variable as `NULL` and `graph_id = ''` would then match
  nothing (FR-005; see the `iris_embedded_sql_empty_host_var` gotcha).
- The label join carries the same graph predicate, so a label belonging to
  another graph's copy of the node cannot match (FR-035).
- This procedure serves the **default route only**; its `FROM` is fixed. A
  search against another route goes through `resolve_route` in Python and a
  generated statement of the same shape (research R5). Both must return
  identical scope for the same graph, which is what the Story 1 e2e asserts
  across all three paths.
- `n.id` becomes `n.node_id` when the embedding tables are re-keyed. Column
  rename is part of the breaking change and must appear in the changelog.

`kg_RRF_FUSE`'s four-argument call is removed with the parameter (FR-023).

---

## 2. Routed-table DDL — the template

Issued once per route, by `resolve_route(..., create=True)`:

```sql
CREATE TABLE Graph_KG.{route_table} (
  emb_rowid BIGINT IDENTITY PRIMARY KEY,
  graph_id  VARCHAR(256) %EXACT NOT NULL DEFAULT '',
  node_id   VARCHAR(256) %EXACT NOT NULL,
  emb       VECTOR(DOUBLE, {dimension}),
  metadata  VARCHAR(4000),
  CONSTRAINT uq_{route_table} UNIQUE (graph_id, node_id),
  CONSTRAINT fk_{route_table} FOREIGN KEY (graph_id, node_id)
    REFERENCES Graph_KG.nodes (graph_id, node_id)
);
CREATE INDEX idx_{route_table}_ann
  ON Graph_KG.{route_table} (emb) AS HNSW(Distance='Cosine');
```

- `{route_table}` = `kg_emb_` + first 16 hex of
  `sha256(graph_id || 0x00 || model_key)` (FR-012).
- `BIGINT IDENTITY PRIMARY KEY` is what makes the `CREATE INDEX ... AS HNSW`
  legal — measured, not assumed (research R2).
- The `CREATE INDEX` is attempted for every route. Success or the verbatim IRIS
  error goes into `embedding_registry.index_state` / `index_error` (FR-019). A
  refusal is not an error for the caller: the route works, the search scans.
- Identifier note: do not construct `{route_table}` with a readable
  graph-and-model concatenation. DDL strips underscores when deriving the class
  name and suffixes collisions, and the class name has a 220-character ceiling
  (research R4).

---

## 3. Index reporting

One read, one owner: `GraphSchema.hnsw_indexes(cursor, table_name)`, already the
single source used by both `SHOW INDEXES` and the store's `_hnsw_indexes`
(`iris_vector_graph/stores/iris_sql_store.py:1310-1314`).

```sql
SELECT parent, Name, TypeClass, Properties
FROM %Dictionary.CompiledIndex
WHERE parent = ?           -- the class, resolved via %Dictionary.CompiledClass
```

An index is HNSW when and only when `TypeClass = '%SQL.Index.HNSW'` (research
R3). No row is emitted because an index is expected (FR-020, SC-009).

Table → class resolution reads
`%Dictionary.CompiledClass.SqlTableName`/`SqlSchemaName`; it never reconstructs
a class name from a table name, because IRIS's derivation strips underscores and
de-duplicates with a numeric suffix.

Catalog probes filter `TABLE_SCHEMA = 'Graph_KG'` — IRIS auto-generates a
`SQLUser.*` compatibility view for DDL tables and an unfiltered probe sees both.

---

## 4. Constraint migration order

Not interchangeable. The dependent keys hold `uq_nodes_nodeid` in place.

```sql
-- 1. drop the five dependents
ALTER TABLE Graph_KG.rdf_labels         DROP CONSTRAINT fk_labels_node;
ALTER TABLE Graph_KG.rdf_edges          DROP CONSTRAINT fk_edges_source;
ALTER TABLE Graph_KG.rdf_edges          DROP CONSTRAINT fk_edges_dest;
ALTER TABLE Graph_KG.kg_NodeEmbeddings  DROP CONSTRAINT fk_emb_node;
ALTER TABLE Graph_KG.kg_NodeEmbeddings_optimized DROP CONSTRAINT fk_emb_node_opt;

-- 2. swap the unique constraint on nodes
ALTER TABLE Graph_KG.nodes DROP CONSTRAINT uq_nodes_nodeid;
ALTER TABLE Graph_KG.nodes ADD CONSTRAINT uq_nodes_graph_node
  UNIQUE (graph_id, node_id);

-- 3. give labels and props their graph column (see data-model.md §3)
--    ADD COLUMN → backfill → ALTER COLUMN NOT NULL → SET DEFAULT '' → re-key

-- 4. re-point every dependent at the composite key
ALTER TABLE Graph_KG.rdf_labels ADD CONSTRAINT fk_labels_node
  FOREIGN KEY (graph_id, s) REFERENCES Graph_KG.nodes (graph_id, node_id);
ALTER TABLE Graph_KG.rdf_edges ADD CONSTRAINT fk_edges_source
  FOREIGN KEY (graph_id, s) REFERENCES Graph_KG.nodes (graph_id, node_id);
ALTER TABLE Graph_KG.rdf_edges ADD CONSTRAINT fk_edges_dest
  FOREIGN KEY (graph_id, o_id) REFERENCES Graph_KG.nodes (graph_id, node_id);
-- embedding references are declared with each route's table (§2), and the two
-- default-route tables are rebuilt by the upgrade, so `fk_emb_node` and
-- `fk_emb_node_opt` come back in that CREATE TABLE rather than by ALTER here —
-- an ALTER at this point would run before the rows have a graph.
```

Hard rules, both measured:

- **`ALTER COLUMN` must not restate the type.** `ALTER COLUMN graph_id NOT NULL`
  is accepted; `ALTER COLUMN graph_id VARCHAR(256) %EXACT NOT NULL` is
  `SQLCODE -25`, and a restated type without `%EXACT` would silently drop the
  column to default collation (`tighten_graph_id_column`,
  `iris_vector_graph/schema.py:396-440`).
- **A composite foreign key names the referenced columns in the referenced
  constraint's order.** `uq_nodes_graph_node` is declared `(graph_id, node_id)`,
  so every reference reads `REFERENCES Graph_KG.nodes (graph_id, node_id)`.
  Violations are refused with `SQLCODE -121` (research R1).

`initialize_schema` must emit the same end state on a fresh install as the
migration produces on a 3.2.0 install. A test compares the two catalogs
column-for-column and constraint-for-constraint.

---

## 5. New tables

```sql
CREATE TABLE Graph_KG.embedding_quarantine (
  q_rowid        BIGINT IDENTITY PRIMARY KEY,
  node_id        VARCHAR(256) %EXACT NOT NULL,
  source_table   VARCHAR(256) NOT NULL,
  emb            VECTOR(DOUBLE),
  dimension      INTEGER NOT NULL,
  dtype          VARCHAR(16) NOT NULL,
  metadata       VARCHAR(4000),
  reason         VARCHAR(256) NOT NULL,
  quarantined_at TIMESTAMP NOT NULL
);
```

No graph column, no vector index, no search path (FR-039, FR-040). `emb` is
declared without a length so rows of differing widths coexist; `dimension`
records the width the column no longer states.

Registry additions (`Graph_KG.embedding_registry`, key unchanged):

```sql
ALTER TABLE Graph_KG.embedding_registry ADD COLUMN index_state VARCHAR(16);
ALTER TABLE Graph_KG.embedding_registry ADD COLUMN index_error VARCHAR(4000);
ALTER TABLE Graph_KG.embedding_registry ADD COLUMN recall_measured DOUBLE;
ALTER TABLE Graph_KG.embedding_registry ADD COLUMN recall_measured_at TIMESTAMP;
CREATE INDEX idx_registry_route
  ON Graph_KG.embedding_registry (graph_id, model_key);
```

---

## 6. Eraser

`Graph.KG.Eraser` stops selecting embeddings through `nodes`:

```sql
-- 3.2.0 (Eraser.cls:109-117) — wrong the moment a node ID lives in two graphs
DELETE FROM Graph_KG.kg_NodeEmbeddings
WHERE id IN (SELECT node_id FROM Graph_KG.nodes
             WHERE COALESCE(graph_id,'') = COALESCE(:tName,''))
```

4.0.0: read the routes for `:tName` from the registry, `DROP TABLE` each (the
index goes with it, research R3), delete those registry rows, then delete that
graph's `rdf_labels` and `rdf_props` rows by `graph_id`. Nothing is selected by
node ID alone (FR-017). Quarantined rows survive a graph erase — they belong to
no graph.

Before editing `Eraser.cls` or the embedding classes, call
`skill(action="describe")` for `objectscript-guardrails` and
`objectscript-review`, and push each edited `.cls` to IRIS with
`iris_doc(mode="put", compile=true)` — a local edit is not a deployed class.
