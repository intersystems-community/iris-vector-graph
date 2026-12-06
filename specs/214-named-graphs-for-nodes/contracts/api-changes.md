<!-- markdownlint-disable MD013 -->

# Contract: Python API Changes — Named Graphs for Nodes

All changes are **additive with backward-compatible defaults**. No existing call signature breaks unless the caller relied on the old cross-graph deletion behaviour of `delete_edge`.

## 1. `create_node` — unchanged signature

```python
engine.create_node(
    node_id: str,
    labels: Optional[List[str]] = None,
    properties: Optional[Dict[str, Any]] = None,
    graph: Optional[str] = None,          # existing param
) -> bool
```

- `graph=None` (default): stores `graph_id = ''` (default graph). No `__graph` pseudo-property written (FR-019).
- `graph='g'`: stores `graph_id = 'g'`.
- Returns `True` on success, `False` if `(node_id, graph_id)` already exists.

## 2. `delete_edge` — new `all_graphs` parameter

```python
engine.delete_edge(
    source_id: str,
    predicate: str,
    target_id: str,
    graph: Optional[str] = None,          # new: scopes deletion to one graph
    all_graphs: bool = False,             # new: if True, delete across all graphs
) -> bool
```

**Breaking change**: `delete_edge(s, p, o)` without any new arguments now deletes **only** the default-graph row. Pre-214 it deleted all matching rows regardless of graph. Callers that relied on cross-graph deletion must add `all_graphs=True`.

## 3. `drop_graph` — extended to delete nodes

```python
engine.drop_graph(graph_id: str) -> int   # signature unchanged
```

After spec 214, `drop_graph('g')` deletes:

1. `rdf_labels WHERE s IN (nodes with graph_id='g')`
2. `rdf_props WHERE s IN (nodes with graph_id='g')`
3. `kg_NodeEmbeddings WHERE id IN (nodes with graph_id='g')`
4. `rdf_edges WHERE graph_id='g'`
5. `nodes WHERE graph_id='g'`

Returns the count of deleted `nodes` + `rdf_edges` rows combined (updated from today's edge-only count).

## 4. `import_graph_ndjson` — new `graph` parameter

```python
engine.import_graph_ndjson(
    path: str,
    upsert_nodes: bool = True,
    batch_size: int = 10_000,
    graph: Optional[str] = None,          # new: scope all imports to this graph
) -> dict
```

- `graph=None` (default): imports into the default graph (backward compatible).
- `graph='snapshot:H4'`: all nodes and edges from the file receive `graph_id='snapshot:H4'`.
- `stmt_id` fields in the NDJSON (spec 213 reconstruction format) are accepted and ignored for the purposes of this method.

## 5. Cypher `USE GRAPH` context — CREATE / MERGE now write graph_id

No API change. The `USE GRAPH 'g'` prefix already parses into `cypher_query.graph_context`. After spec 214:

- `CREATE (n:L {node_id:'x'})` under `USE GRAPH 'g'` inserts `node_id='x', graph_id='g'`.
- `MERGE (n:L {node_id:'x'})` under `USE GRAPH 'g'` matches/creates in graph `g`.
- `CREATE (a)-[:R]->(b)` under `USE GRAPH 'g'` inserts `graph_id='g'` on the edge (fixing the existing bug).
- `MATCH` queries with no `USE GRAPH` continue to return the merged view across all graphs.

## 6. Principle VII gate additions

**Existing gate** (unchanged): `test_integration_direction_symmetry_optional_match` — direction-symmetry for bound-target OPTIONAL MATCH with no graph context. Must still pass.

**New gate (spec 214)**: A new test must verify:

```cypher
USE GRAPH 'g' MATCH (a)-[:R]->(b) RETURN a.node_id, b.node_id
```

returns the same rows as:

```cypher
USE GRAPH 'g' MATCH (b)<-[:R]-(a) RETURN a.node_id, b.node_id
```

against a live database with edges in both graph `g` and the default graph.

## 7. Migration — `initialize_schema()`

After spec 214 `initialize_schema()` is idempotent and performs the following migration on first call against a pre-214 database:

1. Adds `graph_id VARCHAR(256) %EXACT NOT NULL DEFAULT ''` to `Graph_KG.nodes`.
2. Migrates `rdf_props.__graph` rows to `nodes.graph_id`.
3. Deletes migrated `rdf_props.__graph` rows.
4. Establishes `UNIQUE(node_id)` constraint.
5. Establishes compound PK `(node_id, graph_id)` (table recreation if needed).
6. Logs count of migrated rows.

Returns a dict with migration status keys matching the existing `initialize_schema()` return pattern.
