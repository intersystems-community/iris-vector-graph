# Phase 1 Data Model: Per-Graph Embedding Configuration

**Spec**: [spec.md](./spec.md) **Research**: [research.md](./research.md)
**Date**: 2026-09-19

Every DDL fragment below is written in the form the live enterprise container
accepted during Phase 0. `%EXACT` collation on `graph_id` and `node_id` is not
decoration: graph keys must compare exactly, and `ALTER COLUMN` cannot restate a
type to add it later (R6).

---

## 1. Entities

| Entity                 | Physical home                                   | Identified by                                  | New in 227                |
| ---------------------- | ----------------------------------------------- | ---------------------------------------------- | ------------------------- |
| Graph                  | `Graph_KG.nodes.graph_id` (no table of its own) | string; `''` is the default graph              | no                        |
| Node                   | `Graph_KG.nodes`                                | `(graph_id, node_id)`                          | uniqueness changes        |
| Label                  | `Graph_KG.rdf_labels`                           | `(graph_id, s, label)`                         | gains `graph_id`          |
| Property               | `Graph_KG.rdf_props`                            | `(graph_id, s, key)`                           | gains `graph_id`          |
| Route                  | `Graph_KG.embedding_registry`                   | `(table_name, graph_id)`                       | `graph_id` becomes real   |
| Routed embedding table | `Graph_KG.kg_emb_<hash>` (one per route)        | integer identity; unique `(graph_id, node_id)` | yes                       |
| Quarantined vector     | `Graph_KG.embedding_quarantine`                 | integer identity                               | yes                       |
| Queue entry            | `^EmbedQueue(reqId, ...)`                       | `reqId`                                        | gains a `graph` subscript |

---

## 2. `Graph_KG.nodes` — uniqueness moves to the pair

Today (`iris_vector_graph/schema.py:61-65`):

```sql
graph_id  VARCHAR(256) %EXACT NOT NULL DEFAULT '',
CONSTRAINT pk_nodes_graph PRIMARY KEY (node_id, graph_id),
CONSTRAINT uq_nodes_nodeid UNIQUE (node_id)          -- removed by 227
```

After:

```sql
CONSTRAINT pk_nodes_graph PRIMARY KEY (node_id, graph_id),
CONSTRAINT uq_nodes_graph_node UNIQUE (graph_id, node_id)
```

The primary key already covers the pair; the new `UNIQUE (graph_id, node_id)` is
declared in that column order because it is the target of every foreign key
below, and a composite reference must name the columns in the referenced
constraint's order (R1).

`uq_nodes_nodeid` is an ordinary named index, not the IdKey (R6), so it drops in
place:

```sql
ALTER TABLE Graph_KG.nodes DROP CONSTRAINT uq_nodes_nodeid;
ALTER TABLE Graph_KG.nodes ADD CONSTRAINT uq_nodes_graph_node
  UNIQUE (graph_id, node_id);
```

Satisfies FR-007. **Migration order matters**: the five dependent foreign keys
must be dropped before `uq_nodes_nodeid` can be, and re-added after the new
unique constraint exists.

### The five dependent foreign keys (FR-008)

| Constraint        | Table                         | Was                       | Becomes                                          |
| ----------------- | ----------------------------- | ------------------------- | ------------------------------------------------ |
| `fk_labels_node`  | `rdf_labels`                  | `(s) → nodes(node_id)`    | `(graph_id, s) → nodes(graph_id, node_id)`       |
| `fk_edges_source` | `rdf_edges`                   | `(s) → nodes(node_id)`    | `(graph_id, s) → nodes(graph_id, node_id)`       |
| `fk_edges_dest`   | `rdf_edges`                   | `(o_id) → nodes(node_id)` | `(graph_id, o_id) → nodes(graph_id, node_id)`    |
| `fk_emb_node`     | `kg_NodeEmbeddings`           | `(id) → nodes(node_id)`   | `(graph_id, node_id) → nodes(graph_id, node_id)` |
| `fk_emb_node_opt` | `kg_NodeEmbeddings_optimized` | `(id) → nodes(node_id)`   | `(graph_id, node_id) → nodes(graph_id, node_id)` |

`rdf_edges` already carries `graph_id` (`schema.py:385-388`), so its two keys
need no new column. `rdf_props` has no foreign key today and gains none.

Every routed embedding table declares the same composite reference, which is why
a route cannot hold a node that does not exist in its graph.

---

## 3. `Graph_KG.rdf_labels` and `Graph_KG.rdf_props` — graph-scoped

New shape:

```sql
CREATE TABLE Graph_KG.rdf_labels (
  graph_id VARCHAR(256) %EXACT NOT NULL DEFAULT '',
  s        VARCHAR(256) %EXACT NOT NULL,
  label    VARCHAR(255) NOT NULL,
  CONSTRAINT pk_labels PRIMARY KEY (graph_id, s, label),
  CONSTRAINT fk_labels_node FOREIGN KEY (graph_id, s)
    REFERENCES Graph_KG.nodes (graph_id, node_id)
);

CREATE TABLE Graph_KG.rdf_props (
  graph_id VARCHAR(256) %EXACT NOT NULL DEFAULT '',
  s        VARCHAR(256) %EXACT NOT NULL,
  key      VARCHAR(255) NOT NULL,
  value    VARCHAR(4000),
  CONSTRAINT pk_props PRIMARY KEY (graph_id, s, key)
);
```

In-place alteration, in this order (measured in R6, rows preserved):

```sql
ALTER TABLE Graph_KG.rdf_labels ADD COLUMN graph_id VARCHAR(256) %EXACT NULL;
UPDATE Graph_KG.rdf_labels l SET graph_id =
  (SELECT MIN(n.graph_id) FROM Graph_KG.nodes n WHERE n.node_id = l.s);
-- rows with 0 or >1 candidate graphs are quarantined, not defaulted (FR-036)
ALTER TABLE Graph_KG.rdf_labels ALTER COLUMN graph_id NOT NULL;   -- no type!
ALTER TABLE Graph_KG.rdf_labels ALTER COLUMN graph_id SET DEFAULT '';
ALTER TABLE Graph_KG.rdf_labels DROP CONSTRAINT pk_labels;
ALTER TABLE Graph_KG.rdf_labels ADD CONSTRAINT pk_labels
  PRIMARY KEY (graph_id, s, label);
```

The `ALTER COLUMN` form deliberately omits `VARCHAR(256) %EXACT` — restating the
type is rejected (`SQLCODE -25`) and, per `tighten_graph_id_column`
(`iris_vector_graph/schema.py:396-440`), a restated type would drop the column
back to default collation.

Satisfies FR-034, FR-035 (the `kg_KNN_VEC` label join gains
`AND l.graph_id = :graph`), FR-036.

---

## 4. Routed embedding table

One per `(graph_id, model_key)` route. Name:
`kg_emb_<16 hex of sha256(graph_id || 0x00 || model_key)>` (R4).

```sql
CREATE TABLE Graph_KG.kg_emb_3f2a1c9e0b4d5e6f (
  emb_rowid BIGINT IDENTITY PRIMARY KEY,          -- integer IdKey → ANN legal
  graph_id  VARCHAR(256) %EXACT NOT NULL DEFAULT '',
  node_id   VARCHAR(256) %EXACT NOT NULL,
  emb       VECTOR(DOUBLE, 384),                  -- width from the route
  metadata  VARCHAR(4000),
  CONSTRAINT uq_kg_emb_3f2a1c9e0b4d5e6f UNIQUE (graph_id, node_id),
  CONSTRAINT fk_kg_emb_3f2a1c9e0b4d5e6f FOREIGN KEY (graph_id, node_id)
    REFERENCES Graph_KG.nodes (graph_id, node_id)
);

CREATE INDEX idx_kg_emb_3f2a1c9e0b4d5e6f_ann
  ON Graph_KG.kg_emb_3f2a1c9e0b4d5e6f (emb) AS HNSW(Distance='Cosine');
```

Facts that shape this (all measured):

- `BIGINT IDENTITY PRIMARY KEY` is what makes the HNSW index legal; a `VARCHAR`
  primary key on a DDL table is also acceptable because DDL keeps the RowID as
  IdKey, but the explicit identity column states the intent and is what FR-018
  asks for.
- `graph_id` is present even though a route holds one graph (FR-037). It is what
  the composite foreign key references, what the migration writes, and what
  makes a stray cross-graph row impossible rather than merely unexpected.
- One width per table, declared (FR-016). A wrong-width write is refused by the
  column; the engine also refuses it earlier with the route's recorded dimension
  so the caller gets a stated reason instead of a driver list error (R8).
- `DROP TABLE` takes the index with it, so erasing a route is one statement
  (FR-017, R3).

The two existing tables remain routes (FR-015). They are re-keyed to this shape
by the migration; their `SqlTableName` values (`kg_NodeEmbeddings`,
`kg_NodeEmbeddings_optimized`) are preserved so existing SQL keeps resolving,
and the registry records them as the route for the graph and model they already
held.

---

## 5. `Graph_KG.embedding_registry` — now the routing table

Existing shape (`iris_vector_graph/_engine/schema.py:58-69`), unchanged in its
key:

```sql
table_name      VARCHAR(256) NOT NULL,
graph_id        VARCHAR(256) NOT NULL DEFAULT '',
mechanism       VARCHAR(32),
model_key       VARCHAR(256),
declared_config VARCHAR(4000),
dimension       INTEGER,
dtype           VARCHAR(16),
state           VARCHAR(16),
set_at          TIMESTAMP,
CONSTRAINT pk_embedding_registry PRIMARY KEY (table_name, graph_id)
```

227 adds:

| Column / index                                  | Purpose                                               | Requirement |
| ----------------------------------------------- | ----------------------------------------------------- | ----------- |
| `idx_registry_route` on `(graph_id, model_key)` | the reverse lookup `(graph, model) → table_name`      | FR-011      |
| `index_state VARCHAR(16)`                       | `present`, `absent`, `refused`                        | FR-019      |
| `index_error VARCHAR(4000)`                     | the IRIS error text when an index attempt was refused | FR-019      |
| `recall_measured DOUBLE`                        | recall of this route's scoped search vs an exact scan | FR-021      |
| `recall_measured_at TIMESTAMP`                  | when that number was produced                         | FR-021      |

`graph_id` stops being reserved: a route row carries the graph it serves. Rows
written before the upgrade (`graph_id = ''`, `state` in `adopted`/`claimed`) are
rewritten by the migration to name the graph their table's rows were placed in
(FR-026).

### Invariants

- `(graph_id, model_key)` → at most one `table_name`. Enforced by the reverse
  index plus a uniqueness check in the engine; a duplicate means a concurrency
  bug, not a valid state (FR-014).
- `dimension` must equal the routed table's declared column width. Reconciled
  for **every** embedding table at schema initialisation, not only tables the
  current call altered — which is the fix for the `for name in altered_names`
  narrowing at `_engine/schema.py:751-752` (FR-031).
- `index_state = 'present'` only if `%Dictionary.CompiledIndex.TypeClass` says
  so (FR-020, R3). Nothing is reported because it is expected.

---

## 6. `Graph_KG.embedding_quarantine` — new

One table, outside every route, never searched (FR-039, FR-040).

```sql
CREATE TABLE Graph_KG.embedding_quarantine (
  q_rowid      BIGINT IDENTITY PRIMARY KEY,
  node_id      VARCHAR(256) %EXACT NOT NULL,
  source_table VARCHAR(256) NOT NULL,
  emb          VECTOR(DOUBLE),        -- unlengthened: holds any width (ADR-0005)
  dimension    INTEGER NOT NULL,
  dtype        VARCHAR(16) NOT NULL,
  metadata     VARCHAR(4000),
  reason       VARCHAR(256) NOT NULL, -- ambiguous_graph | no_node | resolver_declined
  quarantined_at TIMESTAMP NOT NULL
);
```

- No `graph_id`. A quarantined row has no graph; that is why it is here.
- `emb` is declared without a length so rows of different widths coexist.
  `dimension` records the width the row actually has, since the column no longer
  states it.
- No vector index, and no read path in the engine takes this table as a search
  target. Reachable only by plain SQL and by the placement operation.
- `reason` is a closed set so a report can group by it (FR-030).

**Exit transition** — the only way a row leaves (FR-040):

```text
place(q_rowid, graph, model_key)
  → resolve route for (graph, model_key)   [must already exist]
  → refuse unless route.dimension == row.dimension and route.dtype == row.dtype
  → refuse unless (graph, node_id) exists in Graph_KG.nodes
  → INSERT into the routed table, then DELETE from quarantine, one transaction
```

A refusal leaves the row in place. There is no bulk drain and no implicit
placement.

---

## 7. `^EmbedQueue` — a graph subscript

Today (`iris_src/src/Graph/KG/EmbedQueue.cls:38`, `:75`, `:103`, `:137`):

```text
^EmbedQueue(reqId, "text" | "status" | "result" | "error" | "node_id" | "config")
```

227 adds `^EmbedQueue(reqId, "graph")`, written on enqueue, returned by claim
and status, and used as the write target when the vector comes back (FR-006).

Pre-upgrade entries have no `"graph"` subscript. `$GET` on the subscript with a
default of `""` places them in the default graph; an entry whose node does not
exist in the default graph is failed with a stated reason rather than placed by
inference (spec Edge Cases).

---

## 8. State transitions

### Route

```text
                 first write to (graph, model)
      (none) ──────────────────────────────────▶ created
                                                   │ CREATE TABLE + registry row
                                                   ▼
                                          index attempted
                                       ┌───────────┴───────────┐
                              succeeded│                       │refused
                                       ▼                       ▼
                              index_state=present      index_state=refused
                                                       index_error=<IRIS text>
                                       └───────────┬───────────┘
                                                   │ erase graph
                                                   ▼
                                          DROP TABLE + registry row deleted
```

A read of a route in state `(none)` returns empty and creates nothing (FR-013).

### Vector, during migration

```text
                       node's graph determinable
  unscoped row ───────────────────────────────────▶ placed in that graph
        │
        │ ambiguous (node_id in >1 graph) or no node row
        ▼
   offered to resolver ──accepted──▶ placed in the named graph
        │
        │ declined / no resolver
        ▼
   embedding_quarantine ──explicit operator placement──▶ placed
```

Nothing moves from quarantine to a graph without an operator naming the graph
and the model, and nothing is deleted at any step (FR-026, FR-027, FR-028).

---

## 9. Reader inventory (FR-009)

The call sites that assume one row per `node_id`, to be swept and checked off as
a tracked artifact during implementation. Known entries from Phase 0 reading:

| Location                                           | Assumption                                                                                                          |
| -------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| `iris_src/src/Graph/KG/Eraser.cls:109-117`         | `id IN (SELECT node_id FROM nodes WHERE graph...)` — erases both graphs' vectors once a node ID is shared (fact 10) |
| `iris_vector_graph/schema.py:996-1016`             | `kg_KNN_VEC` body: no graph predicate, unscoped `rdf_labels` join                                                   |
| `iris_vector_graph/_engine/embeddings.py:173,:224` | `store_embedding` / `store_embeddings`: no graph                                                                    |
| `iris_vector_graph/_engine/vector.py:232,:567`     | `kg_KNN_VEC` wrapper and `vector_search`                                                                            |
| `iris_vector_graph/_engine/schema.py:582,:751-752` | recorded-width sync limited to `altered_names`                                                                      |

The sweep is not complete until every `REFERENCES Graph_KG.nodes(node_id)` and
every `WHERE node_id =` without a graph predicate has been visited and either
scoped or explicitly recorded as correct unscoped.
