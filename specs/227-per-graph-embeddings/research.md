# Phase 0 Research: Per-Graph Embedding Configuration

**Spec**: [spec.md](./spec.md) **Date**: 2026-09-19 **Measured against**:
`ivg-iris-enterprise` (`irishealth:2026.3.0AI.113.0`, port 31972, namespace
`USER`), scratch schema `IVG227`, dropped after each probe.

Every decision below is backed by a statement that was actually run. Where a
measurement contradicts what the repository documents, the measurement wins and
the contradiction is called out.

---

## R1 — Can a foreign key reference a composite `(graph_id, node_id)` key?

**Decision**: Yes. Every foreign key currently pointing at `nodes(node_id)` is
redefined as a two-column reference against a `UNIQUE (graph_id, node_id)`
constraint. No application-level substitute is needed.

**Measurement**:

```sql
CREATE TABLE IVG227.parent_uq (
  node_id VARCHAR(256) %EXACT NOT NULL,
  graph_id VARCHAR(256) %EXACT NOT NULL DEFAULT '',
  CONSTRAINT pk_p PRIMARY KEY (node_id, graph_id),
  CONSTRAINT uq_p UNIQUE (graph_id, node_id));
CREATE TABLE IVG227.child_fk (
  s VARCHAR(256) %EXACT NOT NULL,
  graph_id VARCHAR(256) %EXACT NOT NULL DEFAULT '',
  label VARCHAR(255) NOT NULL,
  CONSTRAINT pk_c PRIMARY KEY (graph_id, s, label),
  CONSTRAINT fk_c FOREIGN KEY (graph_id, s)
    REFERENCES IVG227.parent_uq (graph_id, node_id));
```

Both accepted. A child row whose `(graph_id, s)` pair has no parent is refused:

```text
SQLCODE -121: FOREIGN KEY constraint failed referential check upon INSERT
%msg: Table 'IVG227.child_fk', Foreign Key Constraint 'fk_c',
      Field(s) GRAPH_ID,S failed referential integrity check
```

**Rationale**: FR-008 requires the references be redefined, not dropped. They
can be.

**Alternatives rejected**: dropping the foreign keys and enforcing membership in
Python (loses the database-level guarantee that made the old constraint worth
having); leaving `uq_nodes_nodeid` in place (defeats the feature).

---

## R2 — Is an ANN (HNSW) index actually impossible?

**Decision**: It is impossible only for the two embedding tables *as their
committed classes define them*. A table created by DDL accepts an HNSW index on
this build, today, with data in it. Routed tables are therefore created by DDL
(or by a class with an integer IdKey), and FR-018's re-key is achievable rather
than aspirational.

**Measurement**: the live table refuses, exactly as `docs/OPERATIONS.md:65-74`
records:

```text
CREATE INDEX ivg227_probe_hnsw ON Graph_KG.kg_NodeEmbeddings (emb)
  AS HNSW(Distance='Cosine')
→ ERROR #7222: %SQL.Index ANN indices are only supported when the IDKEY is
  based on a single positive integer attribute
  > ERROR #5030: An error occurred while compiling class
    'Graph.KG.kgNodeEmbeddings'
```

The cause is the committed class file, not the DDL:

```objectscript
// iris_src/src/Graph/KG/kgNodeEmbeddings.cls
Property id As %String(COLLATION = "EXACT", MAXLEN = 256) [ Required, ... ];
Index IDKEY On id [ IdKey, PrimaryKey, Unique ];
```

A DDL-created table gets the system RowID as its IdKey and keeps the declared
primary key as an ordinary index, so the ANN restriction is satisfied:

```text
%Dictionary.CompiledIndex for a DDL table with a VARCHAR primary key
  ('IVG227.strkeyvec', 'IDKEY',          IDKEY=1, Properties=NULL)
  ('IVG227.strkeyvec', 'STRKEYVECPKEY1', IDKEY=0, Properties='id')
→ CREATE INDEX ... AS HNSW(Distance='Cosine')   accepted
```

Confirmed end to end on a populated table: 20 vectors inserted, HNSW index
created, then a graph-scoped KNN returned ranked rows.

```text
[OK ] CREATE HNSW index on populated DDL table
[OK ] scoped KNN: (('n10', 1), ('n11', 0.99693720566991073), ('n9', 0.99693720566991050))
```

**Consequence for the spec**: established fact 5 stays true as written — it is
about the tables as keyed today — but the "no HNSW guarantee" hedge in Non-goals
is more pessimistic than the build requires. The plan promises the index for
routed tables and keeps the honest-report path (FR-019, FR-020) for builds that
refuse.

**Alternatives rejected**: keeping the `%String` IdKey and living without an
index (leaves search linear forever, for no benefit); an `IVFFlat`-only path
(still available, but no longer the only option).

---

## R3 — How is an index reported honestly?

**Decision**: Read `%Dictionary.CompiledIndex.TypeClass`. An HNSW index reports
`%SQL.Index.HNSW`; ordinary indexes report `NULL`. That is the discriminator the
3.2.0 inventory needs per routed table.

**Measurement**:

```text
('IVG227.vec', 'hnswvec', '%SQL.Index.HNSW', 'emb')
('IVG227.vec', 'uqvec',   NULL,              'graphid,nodeid')
('IVG227.vec', 'IDKEY',   NULL,              NULL)
```

`DROP TABLE` removes the index with the table, so erasing a route needs no
separate index teardown (FR-017).

---

## R4 — Routed table naming under IRIS's identifier rules

**Decision**: A routed table name is
`kg_emb_<16 hex chars of sha256(graph_id || 0x00 || model_key)>`, recorded in
the registry alongside the `(graph_id, model_key)` pair it was derived from.
Lookups go through the registry row, never through re-deriving a name from a
class name. The class a table projects to is read from
`%Dictionary.CompiledClass.SqlTableName`, never guessed.

**Measurement** — two independent reasons not to build the name out of the graph
ID and model key directly:

1. **The class name has a 220-character ceiling.** A 180-character table name is
   accepted; 220 fails with
   `ERROR #5096: Classname '...' is longer than 220 characters`. A graph ID is
   `VARCHAR(256)` and a model key can be long, so a readable concatenation can
   exceed the limit.
2. **DDL strips underscores when it derives the class name, and de-duplicates
   with a numeric suffix.**

   ```text
   table a_b_c    → class IVG227.abc
   table abc      → class IVG227.abc0
   table g_1__m_2 → class IVG227.g1m2
   ```

   So two distinct routed table names can collide on class name, and the winner
   silently gets a suffix. A hash keeps the derivation injective in practice and
   keeps the length fixed; reading the class from the catalog keeps the
   inventory correct regardless of what IRIS named it.

**Rationale**: FR-012 requires a deterministic, stable, always-valid name. A
fixed-width hash satisfies all three; a readable name satisfies none of them for
the general case.

**Alternatives rejected**: sanitised readable names (`kg_emb_<graph>_<model>`) —
fails the length ceiling and the underscore-stripping collision; sequential
route numbers (stable but not derivable, so two processes can disagree without
the registry, and the registry is already the arbiter).

---

## R5 — Where does routing happen: SQL procedure or Python?

**Decision**: The `(graph, model) → table` resolution happens in Python
(`_engine`), which then executes a scoped `SELECT` against the resolved table.
`Graph_KG.kg_KNN_VEC` keeps a fixed `FROM` and gains a `graph` parameter, so it
remains correct for the default route; a call that needs another route goes
through the engine.

**Measurement**: a SQL-language procedure cannot parameterise its `FROM`, and
the DDL route into ObjectScript is not a drop-in:

```text
CREATE PROCEDURE IVG227.dyn_knn(IN tbl VARCHAR(256), IN k INT)
  LANGUAGE OBJECTSCRIPT BEGIN ... END
→ SQLCODE -46: Required method missing in ObjectScript query body: EXECUTE
```

A dynamic-`FROM` procedure therefore means a class-defined `%Query` with
`EXECUTE`/`FETCH`/`CLOSE` in `iris_src`, or one generated procedure per routed
table. Both are more moving parts than resolving the name one layer up.

**Rationale**: Principle V. The route is data in the registry; reading data and
building one statement is what the engine already does for every other scoped
path.

**Alternatives rejected**: one stored procedure per routed table (100 procedures
at the tested ceiling, each needing the same body kept in sync); a
`%Query`-based dynamic procedure (viable, and the right answer if a SQL-only
consumer ever needs cross-route search — recorded here, not built).

---

## R6 — Can the label and property tables be re-keyed in place?

**Decision**: Yes. `ALTER TABLE ... ADD COLUMN graph_id` → backfill →
`DROP CONSTRAINT` the old primary key → `ADD CONSTRAINT` the composite one, with
rows preserved. No copy-and-rename is needed.

**Measurement**, on a populated labels-shaped table:

```text
[OK ] ADD COLUMN graph_id NULL (populated table)
[OK ] backfill graph_id = ''
[OK ] DROP CONSTRAINT pk_lbl
[OK ] ADD composite PRIMARY KEY (graph_id, s, label)
        rows surviving: 3
```

`nodes`, `rdf_labels` and `rdf_props` are all DDL-created on the live container
— their `IDKEY` is the system RowID and the declared primary key is an ordinary
index:

```text
('Graph.KG.nodes',     'IDKEY',          IDKEY=1, Properties=NULL)
('Graph.KG.nodes',     'pknodesgraph',   IDKEY=0, 'nodeid,graphid')
('Graph.KG.nodes',     'uqnodesnodeid',  IDKEY=0, 'nodeid')
('Graph.KG.rdflabels', 'pklabels',       IDKEY=0, 's,label')
('Graph.KG.rdfprops',  'pkprops',        IDKEY=0, 's,key')
```

So `uq_nodes_nodeid` is an ordinary unique index and drops cleanly; neither
primary key is load-bearing as an IdKey.

**The one syntax constraint**: `ALTER COLUMN` must not restate the type.
`ALTER COLUMN graph_id VARCHAR(256) %EXACT NOT NULL` is rejected
(`SQLCODE -25`); the form already used by `tighten_graph_id_column`
(`iris_vector_graph/schema.py:396-440`) — `ALTER COLUMN graph_id NOT NULL`
followed by `SET DEFAULT ''` — is the one to reuse, because restating the type
would silently drop `%EXACT` collation and graph keys would stop comparing
exactly.

**Alternatives rejected**: create-copy-rename (needed only if a primary key were
the IdKey, which it is not); leaving labels and properties namespace-wide
(settled against in the clarify session).

---

## R7 — What does the 100-table ceiling cost?

**Decision**: The tested ceiling of 50 graphs × 2 models is cheap enough to
verify in CI against the enterprise container. No design change needed for it.

**Measurement**: 100 routed tables, each with an identity key, a `graph_id`, a
`node_id`, a `VECTOR(DOUBLE, 8)` column and a unique constraint:

```text
created 100/100 tables in 5.9s (0.059s each)
dropped in 1.2s
```

Index creation is extra and is measured per route by the recall harness rather
than assumed.

---

## R8 — How does a wrong-width vector actually fail?

**Decision**: Keep FR-016's identity check in Python *and* rely on the column
declaration. Do not promise a specific SQLCODE in a test; assert that the write
is refused and that no row lands.

**Measurement**: inserting a 7-element vector into `VECTOR(DOUBLE, 4)` through
the DB-API `TO_VECTOR(?, DOUBLE)` bind fails in the driver before IRIS reports
an SQLCODE:

```text
<LIST ERROR> Incorrect list format, unsupported type for IRISList;
Details: type detected : 114
```

Spec 226 measured `SQLCODE -104` for the same violation through a different bind
shape. Both are refusals; the surfaced error depends on the path. A test that
pins `-104` would be pinning the bind shape, not the guarantee.

---

## R9 — The two existing tables are class-defined, and that is the migration

**Decision**: The 4.0.0 migration replaces
`iris_src/src/Graph/KG/kgNodeEmbeddings.cls` and `kgNodeEmbeddingsoptimized.cls`
with definitions whose IdKey is an integer and whose logical key is
`(graph_id, node_id)`, keeping the data. Everything else in the schema is DDL
and alters in place (R6).

**Measurement**:

```text
Graph.KG.kgNodeEmbeddings           → kg_NodeEmbeddings
Graph.KG.kgNodeEmbeddingsoptimized  → kg_NodeEmbeddings_optimized
Graph.KG.kgEdgeEmbeddings           → kg_EdgeEmbeddings
IDKEY on both node tables: Properties = 'id'   (id As %String)
```

A class whose IdKey changes cannot be recompiled over its data; the migration is
therefore: create the new-shaped table, copy rows with their graph, swap the
`SqlTableName`, drop the old extent. That is the one place in this feature where
data physically moves, and it is what FR-026 and FR-029 have to survive being
interrupted in.

**Alternatives rejected**: leaving the two classes alone and making every route
a new table (an unchanged single-graph install would then never get an index,
contradicting FR-015's promise that it keeps working as-is, only better).

---

## R10 — Which container, and which port

**Decision**: `ivg-iris-enterprise`, port 31972, resolved from `IVG_PORT`.

**Grounding (Principle VI)**: `tests/conftest.py:162` reads `IVG_PORT`
defaulting to `31972`; the constitution names `ivg-iris-enterprise` the primary
test container and disables `ivg-iris` (MaxServerConn=1). Note a stale
authoritative source: `docker-compose.yml:14` still declares
`container_name: iris_vector_graph` on an `iris-community:latest-em` image that
is not running and is not what any test attaches to. This plan follows
`tests/conftest.py` and the constitution, and flags the compose file as needing
a separate correction — not as part of this feature.

---

## Open items carried into Phase 1

- The FR-009 reader inventory is a Phase 1 deliverable (`data-model.md` lists
  the tables; the call-site sweep lands in `tasks.md` as an explicit task with a
  checklist artifact).
- Recall per routed table (FR-021, SC-007) is a measurement the implementation
  produces; the harness shape is designed in Phase 1, the numbers are produced
  during implementation.
