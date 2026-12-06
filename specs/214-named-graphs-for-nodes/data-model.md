<!-- markdownlint-disable MD013 -->

# Data Model: Named Graphs for Nodes

Phase 1 output. Based on spec.md Key Entities and research.md findings.

## Storage overview

| Store | Change | Notes |
| --- | --- | --- |
| `Graph_KG.nodes` | **New column + new PK** | `graph_id VARCHAR(256) %EXACT NOT NULL DEFAULT ''`; PK becomes `(node_id, graph_id)`; new `UNIQUE(node_id)` for FK compatibility |
| `Graph_KG.rdf_labels` | None | FK stays single-column on `node_id` |
| `Graph_KG.rdf_props` | None (migration removes `__graph` rows) | No schema change |
| `Graph_KG.rdf_edges` | None | Already has `graph_id`; UNIQUE stays `(s, p, o_id, graph_id)` |
| `Graph_KG.kg_NodeEmbeddings` | None | FK stays on `node_id`; embeddings are per-identifier |
| `^KG("out", graph, 0, s, p, o)` | **New layout** | Was `^KG("out", 0, s, p, o)`. `graph = ''` = default graph |
| `^KG("in", graph, 0, o, p, s)` | **New layout** | Symmetric |
| `^KG("deg", graph, s)` | **New layout** | Was `^KG("deg", s)` |
| `^KG("degp", graph, s, p)` | **New layout** | Was `^KG("degp", s, p)` |
| `^NKG` | No layout change | NKG internment is per-identifier; `InternNode` unchanged |

## Entities

### Node (with graph dimension)

```sql
CREATE TABLE Graph_KG.nodes (
    node_id  VARCHAR(256) %EXACT NOT NULL,
    graph_id VARCHAR(256) %EXACT NOT NULL DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT pk_nodes_graph PRIMARY KEY (node_id, graph_id),
    CONSTRAINT uq_nodes_nodeid UNIQUE (node_id)
)
```

- Default graph: `graph_id = ''` (empty string sentinel, never SQL NULL)
- Named graph: `graph_id = 'umls'`, `'go'`, `'snapshot:H4'`, etc.
- `UNIQUE(node_id)` keeps all five downstream FKs valid without change.
- `created_at` is per `(node_id, graph_id)` row.

### Default Graph

The graph all existing data belongs to. Stored as `graph_id = ''`. All existing callers that pass no `graph=` argument write to and read from the default graph. `IS NULL` in spec language maps to `= ''` in SQL.

### Named Graph

A non-empty string used as a `graph_id` qualifier for both nodes and relationships. A named graph "exists" as long as at least one node or relationship references it. There is no separate `graphs` table.

## Migration DDL (idempotent, runs in `ensure_indexes()`)

```python
def add_graph_id_to_nodes(cursor):
    # 1. Add column (no-op if already present)
    try:
        cursor.execute("ALTER TABLE Graph_KG.nodes ADD COLUMN graph_id VARCHAR(256) %EXACT NOT NULL DEFAULT ''")
    except Exception: pass
    # 2. Migrate __graph pseudo-properties
    cursor.execute("""
        UPDATE Graph_KG.nodes SET graph_id = p.val
        FROM Graph_KG.rdf_props p
        WHERE Graph_KG.nodes.node_id = p.s AND p."key" = '__graph'
        AND (Graph_KG.nodes.graph_id IS NULL OR Graph_KG.nodes.graph_id = '')
        AND p.val IS NOT NULL AND p.val <> ''
    """)
    cursor.execute("DELETE FROM Graph_KG.rdf_props WHERE \"key\" = '__graph'")
    # 3. Drop old PK and add compound PK + UNIQUE(node_id)
    #    (wrapped in Try/Catch; IRIS may not support PK DROP/ADD directly;
    #     if not possible, table recreation is required — see research.md R1)
    try:
        cursor.execute("ALTER TABLE Graph_KG.nodes DROP CONSTRAINT pk_nodes")
    except Exception: pass
    try:
        cursor.execute("ALTER TABLE Graph_KG.nodes ADD CONSTRAINT pk_nodes_graph PRIMARY KEY (node_id, graph_id)")
    except Exception: pass
    try:
        cursor.execute("ALTER TABLE Graph_KG.nodes ADD CONSTRAINT uq_nodes_nodeid UNIQUE (node_id)")
    except Exception: pass
```

If step 3 fails (IRIS DDL limitation per research.md R1), implement table recreation:

```sql
-- Recreate nodes with new schema
CREATE TABLE Graph_KG.nodes_new (
    node_id  VARCHAR(256) %EXACT NOT NULL,
    graph_id VARCHAR(256) %EXACT NOT NULL DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT pk_nodes_graph PRIMARY KEY (node_id, graph_id),
    CONSTRAINT uq_nodes_nodeid UNIQUE (node_id)
);
INSERT INTO Graph_KG.nodes_new SELECT node_id, '', created_at FROM Graph_KG.nodes;
-- Rename: IRIS supports RENAME TABLE? If not, recreate FKs on dependent tables.
```

The plan phase must verify which path IRIS supports and document it.

## ^KG adjacency layout (new)

```text
^KG("out", graph, 0, s, p, o) = weight    -- outbound edges, per named graph
^KG("in",  graph, 0, o, p, s) = weight    -- inbound edges, per named graph
^KG("deg", graph, s) = total_degree       -- per-graph total degree
^KG("degp", graph, s, p) = pred_degree    -- per-graph per-predicate degree
```

- `graph = ''` is the default graph (matches the `nodes.graph_id` sentinel).
- `graph = 'umls'` is a named graph.
- Kill list in `BuildKG` becomes: `Kill ^KG("label"), ^KG("prop"), ^KG("out"), ^KG("in"), ^KG("deg"), ^KG("degp")` — unchanged in text, but now kills the whole out/in tree including all graph subscripts. Correct.
- Merged-view reads iterate the full `^KG("out")` tree: `$Order(^KG("out", graph))` outer loop, `$Order(^KG("out", graph, 0, src))` inner. Graph-filtered reads use a fixed `graph` subscript.
- Temporal shadow: `TemporalIndex.InsertEdge` writes to `^KG("out", '', 0, s, p, o)` (default graph sentinel) for temporal edges not graph-scoped. Graph-scoped temporal inserts (when `graph=` supplied) write to `^KG("out", graph, 0, s, p, o)`.

## WriteAdjacency / DeleteAdjacency API change

```objectscript
// New signatures
ClassMethod WriteAdjacency(s As %String, p As %String, o As %String,
                            w As %String = "1.0", graph As %String = "")
ClassMethod DeleteAdjacency(s As %String, p As %String, o As %String,
                             graph As %String = "")
```

Default `graph = ''` preserves backward compatibility for all existing callers.

## delete_edge API change

```python
def delete_edge(self, source_id: str, predicate: str, target_id: str,
                graph: Optional[str] = None, all_graphs: bool = False) -> bool:
```

- `all_graphs=False, graph=None` → DELETE WHERE `s=? AND p=? AND o_id=? AND graph_id = ''` (default graph)
- `all_graphs=False, graph='g'` → DELETE WHERE `s=? AND p=? AND o_id=? AND graph_id = 'g'`
- `all_graphs=True` → DELETE WHERE `s=? AND p=? AND o_id=?` (old behaviour; opt-in)

## create_node API change

```python
def create_node(self, node_id: str, labels=None, properties=None,
                graph: Optional[str] = None) -> bool:
```

Existing signature unchanged. When `graph=None`, `graph_id` column is written as `''`. The `__graph` pseudo-property is **never written** after the migration (FR-019).

## Snapshot export list update

`_engine/snapshot.py:402` currently exports `[["out", 0], ["in", 0]]` as subscript prefixes. After the layout change, the full `^KG("out")` and `^KG("in")` trees must be exported (all graphs). Change to `[["out"], ["in"]]` so the prefix captures all graph subscripts.

## Validation rules

- `graph_id` must not be SQL NULL at storage level; use `''` for the default graph.
- `graph_id` must not contain the character `\x01` (reserved as an internal sentinel in historical specs).
- `create_node(node_id, graph=None)` stores `graph_id = ''`.
- `create_node(node_id, graph='')` is equivalent to `graph=None`.
- A `create_node` call for a `(node_id, graph_id)` pair that already exists returns `False` (FR-003 uniqueness).
