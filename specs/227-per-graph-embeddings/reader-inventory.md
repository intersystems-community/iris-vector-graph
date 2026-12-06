<!-- markdownlint-disable MD013 -->

# Reader inventory (FR-009)

Every call site that assumes `node_id` alone identifies a row, seeded from
[data-model.md](./data-model.md) §9 and extended by sweeping the tree for
`REFERENCES ... nodes(node_id)`, `WHERE node_id =`, `IN (SELECT node_id`, and the
`rdf_labels` / `rdf_props` reads that resolve a node's graph through `nodes`.

Each entry carries a verdict:

- **scope** — the site is wrong once one node ID lives in two graphs. It must take
  a graph, or derive one, before Phase 2 closes.
- **correct-unscoped** — the site is namespace-wide on purpose. Recorded so the
  same suspicion is not re-raised, and so a future reader does not "fix" it.
- **scoped** — was **scope**; the named task is complete and the site now carries a
  graph. Unit-verified against the generated SQL; the live-container gate for the
  storage layout is the E2E checkpoint of the phase that owns it, which is why a
  row can read **scoped** while that checkpoint is still open.

A verdict of **scope** is not a claim that the fix lands in this spec; the task
that owns it is named. Sites with no task named are Phase 8 sweep work.

## 1. Constraints — the re-key itself

| Site                                     | Assumption                                      | Verdict | Owner       |
| ---------------------------------------- | ----------------------------------------------- | ------- | ----------- |
| `iris_vector_graph/schema.py:61-65,:545` | `uq_nodes_nodeid UNIQUE (node_id)`              | scoped  | T015        |
| `iris_vector_graph/schema.py:71`         | `fk_labels_node ... REFERENCES nodes(node_id)`  | scoped  | T015 → T017 |
| `iris_vector_graph/schema.py:87`         | `fk_edges_source ... REFERENCES nodes(node_id)` | scoped  | T015 → T017 |
| `iris_vector_graph/schema.py:88`         | `fk_edges_dest ... REFERENCES nodes(node_id)`   | scoped  | T015 → T017 |
| `iris_vector_graph/schema.py:96`         | `fk_emb_node ... REFERENCES nodes(node_id)`     | scoped¹ | T015 → T018 |
| `iris_vector_graph/schema.py:103`        | `fk_emb_node_opt ... REFERENCES nodes(node_id)` | scoped¹ | T015 → T019 |

A composite FK must name the referenced columns in the referenced constraint's
order, `(graph_id, node_id)`, or IRIS refuses it with `SQLCODE -121` (research R1).

¹ The Python DDL half is done. The `Graph.KG.*` class-definition half of T018/T019 is
not written: there is no compile path from this tree to the enterprise container (see
the Phase 2 checkpoint), and landing ObjectScript that nothing has ever compiled would
put a verdict of **scoped** on a file no reader has checked.

## 2. Embeddings — the feature's own surface

| Site                                                   | Assumption                                                                                                                                                                       | Verdict | Owner |
| ------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------- | ----- |
| `iris_vector_graph/schema.py:996-1016`                 | `kg_KNN_VEC` body: no graph predicate, unscoped `rdf_labels` join                                                                                                                | scoped  | T030  |
| `iris_vector_graph/schema.py:922-959`                  | `get_procedures_sql_list(embedding_dimension=...)` inert                                                                                                                         | scope   | T072  |
| `iris_vector_graph/_engine/embeddings.py:173`          | `store_embedding` takes no graph                                                                                                                                                 | scoped  | T033  |
| `iris_vector_graph/_engine/embeddings.py:224`          | `store_embeddings` takes no graph                                                                                                                                                | scoped  | T033  |
| `iris_vector_graph/_engine/embeddings.py:318-325`      | `SELECT node_id FROM nodes {where}` then `SELECT id FROM kg_NodeEmbeddings` — the "already embedded" set is namespace-wide, so a node embedded in graph A is skipped for graph B | scoped  | T033  |
| `iris_vector_graph/_engine/vector.py:232`              | `kg_KNN_VEC` wrapper passes no graph                                                                                                                                             | scoped  | T031  |
| `iris_vector_graph/_engine/vector.py:567`              | `vector_search` client-side fallback                                                                                                                                             | scoped  | T032  |
| `iris_vector_graph/_engine/schema.py:582,:751-752`     | recorded width synced only for `altered_names`                                                                                                                                   | scoped  | T022  |
| `iris_src/src/Graph/KG/EmbedQueue.cls`                 | queue entry carried no graph, so the worker wrote every vector into the default graph; `_upsert_node_embedding` also still named the removed `id` column                         | scoped  | T035  |
| `iris_vector_graph/stores/iris_sql_store.py:1310-1314` | `hnsw_indexes(cursor, table_name)` — single owner of index honesty, one table at a time                                                                                          | scope   | T053  |

## 3. Erasure — deletes the other graph's rows

`iris_src/src/Graph/KG/Eraser.cls` used to resolve child rows through the node's
graph. That was correct while a node ID belonged to one graph. After the re-key the
subquery returns the shared node ID once per graph, so a `DELETE ... WHERE s IN
(...)` erases both graphs' children and reports a count that reads like success.
The `Statement` column below is the statement as it stood before T050.

| Site                                                 | Statement                                              | Verdict | Owner |
| ---------------------------------------------------- | ------------------------------------------------------ | ------- | ----- |
| `Eraser.cls:140-142`                                 | `DELETE rdf_labels WHERE s IN (SELECT node_id ...)`    | scoped² | T050  |
| `Eraser.cls:144-146`                                 | `DELETE rdf_props WHERE s IN (SELECT node_id ...)`     | scoped² | T050  |
| `Eraser.cls:152-154`                                 | `DELETE kg_NodeEmbeddings WHERE id IN (...)`           | scoped² | T050  |
| `Eraser.cls:156-158`                                 | `DELETE kg_NodeEmbeddings_optimized WHERE id IN (...)` | scoped² | T050  |
| `Eraser.cls:88-91`                                   | label collection cursor joined `nodes` for the graph   | scoped² | T050  |
| `^KG("prop", nodeId)`, `^KG("label", label, nodeId)` | killed by node ID, no graph subscript                  | scope   | —     |

All four deletes now predicate on the child table's own `graph_id`, `COALESCE`d on
both sides, and the label-collection cursor reads `rdf_labels.graph_id` rather than
joining `nodes` — fewer rows read, and no dependence on the node row still existing.
Routed `kg_emb_` tables are emptied inside the transaction and dropped after the
commit, the drop before its registry row; `Graph_KG.embedding_quarantine` is named
by neither erase path (T051, FR-039).

² Verdict from `tests/unit/test_227_erase_plan.py` (source text) and the guardrail
checklist only. The class has not been compiled: there is no compile path from this
tree to the enterprise container, the same limitation recorded for T018/T019 in §1.
The live gate is `tests/e2e/test_227_erase_isolation.py` (T049), which is written and
collects but has never run.

`Eraser.cls:180-184` (`rdf_reifications` via `rdf_edges.%ID`) is **correct-unscoped**:
it resolves through `rdf_edges.graph_id`, which is already real.

The `^KG("prop")` / `^KG("label")` row above is a **new finding, not fixed here**.
Neither global carries a graph subscript, so `EraseGraph` can only reach them through
the node IDs it is removing — and after the re-key those IDs can belong to two graphs,
so erasing A kills the shared node's `^KG("prop")` entries for B as well. Giving them
a graph subscript is storage work of the same class as spec 214's and is deliberately
out of 227: the alternative is widening this spec's blast radius mid-implementation.
Recorded here, and in a `KNOWN GAP` comment at the collection site, so the next reader
finds it before a customer does.

## 4. Existence checks that decide whether to write

The `WHERE NOT EXISTS (SELECT 1 FROM nodes WHERE node_id = ?)` guard is how a node
is created idempotently. Unqualified, it reports "already there" for a node that
exists only in *another* graph, and the insert is silently skipped — the node never
appears in the graph the caller asked for.

| Site                                          | Verdict          | Note                                                                             |
| --------------------------------------------- | ---------------- | -------------------------------------------------------------------------------- |
| `iris_vector_graph/schema.py:810`             | correct-unscoped | `"nodes"` variant is the no-graph form; it means the default graph               |
| `iris_vector_graph/schema.py:815`             | scoped           | `"nodes_with_graph"` — see below (T071)                                          |
| `iris_vector_graph/_engine/temporal.py:34`    | scoped           | temporal pointer-node upsert; both paths now share `_mirror_node`                |
| `iris_vector_graph/_engine/temporal.py:114`   | scoped           | `rdf_edges` mirror, single edge                                                  |
| `iris_vector_graph/_engine/temporal.py:221`   | scoped           | same, bulk path                                                                  |
| `iris_vector_graph/_engine/snapshot.py:263`   | scoped           | `_ensure_node` creates the node in the graph its edges are going into            |
| `iris_vector_graph/cypher/translator.py:3565` | correct-unscoped | already `AND graph_id = ?`                                                       |
| `iris_vector_graph/cypher/translator.py:3570` | correct-unscoped | already `AND COALESCE(graph_id, '') = ''`                                        |
| `iris_vector_graph/cypher/translator.py:3644` | correct-unscoped | already `AND graph_id = ?`                                                       |
| `iris_vector_graph/cypher/translator.py:3649` | correct-unscoped | already `AND COALESCE(graph_id, '') = ''`                                        |

`nodes_with_graph` was found still unscoped while closing T071 — the last of this
class, and the only one with a live caller: `bulk_create_nodes`
(`_engine/nodes_edges.py:1073`) is the single consumer of the template. Loading a
node ID into graph B that already existed in graph A matched the guard, skipped the
insert, and still returned the ID in `created`, so the caller was told about a node
that is not in the graph they asked for. Both halves of the fix are pinned by
`test_nodes_with_graph_guard_names_the_graph` and
`test_bulk_create_nodes_binds_the_graph_into_the_guard`: the template's guard now
carries `COALESCE(graph_id,'') = COALESCE(?,'')`, and the caller binds four
parameters instead of three. The parameter count is the trap — widening the SQL
without widening the list binds the graph into the wrong slot and IRIS accepts it.

## 5. Existence checks that gate an error

| Site                                            | Verdict | Note                                                                                                                                                                                                                                                     |
| ----------------------------------------------- | ------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `iris_vector_graph/_engine/nodes_edges.py:173`  | scoped  | `_assert_node_exists` — passes for a node in another graph, so an edge can be written against a node absent from its own graph. The composite FK from T017 then refuses the insert with `SQLCODE -121`, turning a clear `ValueError` into a driver error |
| `iris_vector_graph/_engine/nodes_edges.py:1533` | scope   | `nodes_exist(node_ids)` takes no graph, so its answer is namespace-wide. No production caller left — the edge paths go through `_assert_node_exists` — which is why it is still here                                                                     |
| `iris_vector_graph/_engine/nodes_edges.py:327`  | scope   | `get_nodes` probes whether a property-less, label-less node ID exists at all, to tell "empty node" from "absent node". Unscoped, it reports a node another graph owns                                                                                    |
| `iris_vector_graph/_engine/schema.py:328`       | scoped  | `node_exists(node_id, *, graph=None)` — one graph; `None` means the default graph, not every graph (T033)                                                                                                                                                |
| `api/gql/resolvers/query.py:79,:92`             | scope   | GraphQL `node(id:)` resolves a node with no graph                                                                                                                                                                                                        |
| `api/gql/resolvers/mutation.py:47,:123,:204`    | scope   | GraphQL create/update/delete existence checks                                                                                                                                                                                                            |
| `iris_src/src/Graph/KG/LedgerApply.cls:76`      | scope   | `SELECT 1 FROM nodes WHERE node_id = ?` before applying a revision                                                                                                                                                                                       |

## 6. Deletes keyed on `node_id` alone

| Site                                                 | Verdict | Note                                                                                                                            |
| ---------------------------------------------------- | ------- | ------------------------------------------------------------------------------------------------------------------------------- |
| `iris_vector_graph/_engine/nodes_edges.py:1341-1346` | scope   | reifier node delete                                                                                                             |
| `iris_vector_graph/_engine/nodes_edges.py:1351-1353` | scope   | `delete_node` removes `rdf_labels`, `rdf_props` and `nodes` by `s`/`node_id` alone — deletes the same entity out of every graph |
| `iris_vector_graph/_engine/schema.py:1486`           | scope   | reifier cleanup                                                                                                                 |
| `api/gql/resolvers/mutation.py:224`                  | scope   | GraphQL `deleteNode`                                                                                                            |
| `iris_src/src/Graph/KG/LedgerApply.cls:332`          | scope   | ledger revision delete                                                                                                          |

`delete_node` and `bulk_delete_nodes` accept no `graph`, so their namespace-wide
reach is the deliberate asymmetry §10 records for unscoped mutations, not an
oversight. What T071 changed inside them is the column: both named `id` on the
embedding tables, which matched nothing, so the vector outlived the node it belonged
to. They now delete on `node_id`, and the reach stays namespace-wide until one of
them gains a `graph` parameter — at which point the deletes underneath it must be
scoped in the same commit.

## 7. Namespace-wide enumerations — correct unscoped, recorded

These read every node in the namespace on purpose. They stay as they are; the
entry exists so the sweep is complete and so nobody adds a graph predicate that
would silently shrink a whole-namespace job.

| Site                                             | Why it is whole-namespace                                     |
| ------------------------------------------------ | ------------------------------------------------------------- | --- |
| `iris_vector_graph/bulk_loader.py:140`           | existing-node set for a bulk load, deduplicated by caller     |
| `iris_vector_graph/_engine/algorithms.py:133`    | PageRank / centrality over the whole graph store              |
| `iris_vector_graph/_engine/snapshot.py:1033`     | snapshot captures the namespace                               |
| `iris_vector_graph/stores/iris_sql_store.py:324` | `get_all_nodes()` is documented as namespace-wide             |
| `iris_vector_graph/ledger/replay.py:552`         | replay reconciles the namespace against the ledger            |
| `iris_src/src/Graph/KG/LedgerGenesis.cls:18`     | genesis revision covers every node                            |
| `iris_src/src/PageRankEmbedded.cls:15`           | pattern-filtered, not graph-filtered, by design               |
| `iris_vector_graph/_engine/nodes_edges.py:580`   | `node_ids_like(pattern)` — fixture cleanup, bulk-delete input |     |

## 8. Test infrastructure

| Site                        | Verdict | Note                                   |
| --------------------------- | ------- | -------------------------------------- |
| `tests/conftest.py:635-651` | scope   | `node_graph_reset` — see below         |
| `tests/e2e/conftest.py`     | done    | `Ivg227Env.wipe()` handles both (T004) |

`node_graph_reset` deletes `rdf_labels` / `rdf_props` via
`s IN (SELECT node_id FROM nodes WHERE COALESCE(graph_id,'') <> '')`. Once labels
and props carry their own `graph_id` (T016), a **default-graph** label on a node ID
that also exists in a named graph is deleted by a fixture whose docstring promises
to spare the default graph. Predicate on the child table's own `graph_id` instead.

## 9. Sweep completeness

- [x] `REFERENCES ... nodes(node_id)` — 5 hits, all in `schema.py`, all §1
- [x] `WHERE node_id =` / `WHERE node_id=` — 28 hits across `iris_vector_graph/`,
      `iris_src/`, `api/`; every one placed in §4, §5, §6 or §7
- [x] `IN (SELECT node_id` / `SELECT node_id FROM` — 16 hits; §3, §5, §7, §8
- [x] `rdf_labels` / `rdf_props` reads that resolve a graph through `nodes` — §3, §8
- [x] `scripts/migrations/migrate_to_nodepk.py` — the 2.x node-PK migration. Its
      two `REFERENCES` hits are log strings, not SQL. It predates named graphs and
      is not run by 4.0.0's migration path: **correct-unscoped, no change**
- [x] `id` as a column on an embedding table — 15 statements, §11. Not found by any
      of the five sweeps above, because they all searched for `node_id`

Counts are from the working tree on 2026-09-20. A new unqualified `node_id`
predicate on an embedding table is now caught by Gate 7 in
`tests/unit/test_spec_hygiene_gates.py` (T071); one on `nodes`, `rdf_labels` or
`rdf_props` still is not, so this section remains hand-kept for those tables.

## 10. The Cypher translator, and what it reaches

The sweep above searched for SQL written in Python. It missed the SQL Python
*generates*: `USE GRAPH 'A'` parsed, set `graph_context`, and then reached nothing.
Both halves are now scoped; both were found by dumping the generated statements,
not by reading the code.

| Path                                                            | Verdict | Note                                                                                                                                      |
| --------------------------------------------------------------- | ------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| `cypher/translator.py` reads (`_apply_graph_scope_to_reads`)    | done    | `nodes`, `rdf_labels`, `rdf_props`, `rdf_edges`; `COALESCE(x.graph_id,'') = COALESCE('<g>','')` per ADR-0003's nullable legacy column     |
| `cypher/translator.py` mutations (`TranslationContext.add_dml`) | done    | one central site so a DML statement added later cannot forget the graph; plain `graph_id = '<g>'`, since a named graph never matches NULL |
| `cypher/translator.py` DML subquery (`build_dml_subquery`)      | done    | the subquery chooses *which node IDs* the statement touches, so it needs the graph as much as the statement does                          |
| `_engine/nodes_edges.py` `create_node` child writes             | done    | labels and properties carried no `graph_id`, so a scoped create left the node in `graph` and its children in the default graph            |
| `_engine/nodes_edges.py` `bulk_create_nodes`                    | done    | now writes its per-node `graph` to the column; it previously wrote the `__graph` pseudo-property 214 replaced and 214's migration deletes |
| `GraphSchema.get_bulk_insert_sql`                               | done    | child templates gained `graph_id` and scoped guards; the `kg_NodeEmbeddings` template named the `id` column the re-key removed            |

Three decisions this section records rather than fixes:

- **Unscoped mutations keep 3.2.0 reach.** A statement with no `USE GRAPH` still
  spans every graph, matching the read side. Narrowing it to the default graph
  would silently stop deleting rows today's callers expect deleted — a worse
  failure than the one being fixed. The asymmetry is deliberate and is pinned by
  `test_an_unscoped_mutation_is_left_alone`.
- **Stage/CTE pipelines are out of scope.** A `WITH` stage projects the columns the
  next stage reads, and `graph_id` is not among them, so a predicate added
  downstream of a CTE has nothing to bind to. Scoping happens at the base-table
  read that feeds the CTE, which is where the graph is still visible.
- **Writers that accept no `graph` write the default graph, and their child
  deletes are namespace-wide.** `bulk_loader.py:166`,
  `stores/iris_sql_store.py:386/395/447-448`, `ledger/client.py:348-356`,
  `_engine/nodes_edges.py` `store_node`, `_engine/snapshot.py:291` and
  `_engine/schema.py:1578/1590` delete children with `WHERE s = ?`. Correct while
  they only ever write the default graph; a residual risk the moment one of them
  gains a `graph` parameter.

## 11. The column the re-key removed (T071)

The nine sections above all ask the same question: does this site name a graph? T071
asked a different one and found a larger class. The re-key did not only add
`graph_id`; it replaced `id VARCHAR(256) %EXACT PRIMARY KEY` with
`emb_rowid BIGINT IDENTITY` plus `UNIQUE (graph_id, node_id)`. Fifteen statements
still named `id`, and IRIS answers them:

```text
SELECT id, emb_rowid, node_id FROM Graph_KG.kg_NodeEmbeddings WHERE node_id='probe:1'
-> (1543, 1543, 'probe:1')      `id` resolves to the RowID
SELECT COUNT(*) FROM Graph_KG.kg_NodeEmbeddings WHERE id = 'probe:1'
-> 0                            zero rows, no error
INSERT INTO Graph_KG.kg_NodeEmbeddings (id, emb) VALUES (?, TO_VECTOR(...))
-> SQLCODE -108                 <'node_id' ... is a required field>
```

Measured on `ivg-iris-enterprise` (port 31972) on 2026-09-20, `emb` width 128. A
missing graph predicate returns too many rows, which shows up in a test. This
returns none, silently, and the writes fail inside `except Exception` handlers that
only increment a counter — so on a 4.0.0 install it broke `get_embedding` /
`get_embeddings`, `delete_node` / `bulk_delete_nodes` (the vector survived its node),
`attach_embeddings_to_table` (`force=False` skipped nothing; the INSERT then failed
into a `logger.warning`), `embed_nodes`, `missing_only` (selected every node),
`kg_SUBGRAPH(include_embeddings=True)` (empty map), `ivg.vector.search` (empty
result), `vector_distance` / `vector_similarity` (NULL score rather than an error),
and `save_snapshot` (exported RowIDs in the `node_id` field).

Gate 7 in `tests/unit/test_spec_hygiene_gates.py` now fails on a new one. Its own
first pattern missed the snapshot exporter, whose table name sat behind a
`{VECTOR_TABLE}` placeholder; the pattern matches placeholder expressions now, which
is the reason the gate is worth more than this list.

Two further defects surfaced while pinning the generated SQL:

- `cypher/parser.py` dropped `USE GRAPH` when a query began with `CALL`, so
  `USE GRAPH 'A' CALL ivg.vector.search(...)` searched every graph. The CALL branch
  now threads `graph_context` through.
- `ivg.retrieve`'s label filter referenced an alias absent from its own FROM clause,
  so any non-wildcard label raised an SQL error rather than filtering.

### Known gap: `kg_EdgeEmbeddings` has no `graph_id`

The edge embedding table is keyed `(s, p, o_id)` and carries no graph column at all,
so edge embeddings are namespace-wide by omission. Gate 7 excludes it by name
(`_EDGE_EMB`) rather than pretending otherwise. Adding the column is storage work of
the same class as §1's, and giving it a graph without also giving `rdf_edges`-keyed
readers one would buy nothing; it is deliberately out of 227 for the same reason as
the `^KG("prop")` / `^KG("label")` gap in §3. An edge embedding in a shared namespace
is reachable from any graph today.
